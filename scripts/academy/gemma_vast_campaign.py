"""One dedicated, already qualified Vast VM per Gemma training and blind DEV job."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import time
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from scripts.academy import gemma_conversation_compare as panel
from scripts.academy import gemma_remote_review as reviewer
from scripts.academy.gemma_vast_lease import check_prepared, qualify
from venom_core.services.gemma4_operator.profile import MODEL, REVISION
from venom_core.services.gemma4_operator.training import require_qualification
from venom_core.services.remote_training.artifacts import verify_result_bundle
from venom_core.services.remote_training.bundles import sha256, verify_bundle
from venom_core.services.remote_training.client import RemoteClient
from venom_core.services.remote_training.lifecycle import (
    ACTIVE,
    TERMINAL,
    atomic_json,
    file_lock,
)
from venom_core.services.remote_training.transport import (
    ACTIONS,
    MAX_RPC_BYTES,
    TransportError,
    decode_reply,
    execute_ssh,
)
from venom_core.services.training_experiments.remote_text_vast import (
    _CLEANUP_RESERVE_SECONDS,
    VastTextRental,
)

# Reserve space for the remote worker's checkpoint file hashes and step.
_RECEIPT_RPC_RESERVE = 16 * 1024


def _rpc_bytes(payload, *, reserve=0):
    raw = json.dumps(payload, allow_nan=False).encode()
    if len(raw) + reserve > MAX_RPC_BYTES:
        raise ValueError("rpc_size")
    return raw


class Host:
    def __init__(self, prefix, host, deadline, collection_reserve):
        self.collection_reserve = collection_reserve
        self.prefix = prefix
        self.host = host
        self.deadline = deadline
        self.collecting = False

    def remaining(self):
        seconds = int(self.deadline - time.monotonic())
        if seconds <= 0:
            raise TimeoutError("vast_cleanup_reserve")
        return seconds

    def work_remaining(self):
        seconds = self.remaining() - self.collection_reserve
        if seconds <= 0:
            raise TimeoutError("vast_collection_reserve")
        return seconds

    def call(self, module, args, payload, timeout, limit, *, work=False):
        raw = _rpc_bytes(payload)
        cmd = shlex.join([self.host["python"], "-m", module, *args])
        command = "cd -- " + shlex.quote(self.host["repo"]) + " && exec " + cmd
        remaining = self.work_remaining() if work else self.remaining()
        return execute_ssh([*self.prefix, command], raw, min(timeout, remaining), limit)

    def request(self, action, payload):
        if action not in ACTIONS:
            raise ValueError("rpc_action")
        timeout = 90
        work = action in {"start", "upload", "prepare"} or (
            action == "status" and not self.collecting
        )
        if action == "start":
            payload = {**payload, "timeout_seconds": self.work_remaining()}
        elif not work and action in {"stop", "status"}:
            # Leave room for a terminal status and the archive transfer.
            timeout = min(timeout, max(1, self.remaining() // 3))
        return decode_reply(
            *self.call(
                "venom_core.services.remote_training.remote",
                ["--root", self.host["root"], action],
                payload,
                timeout,
                MAX_RPC_BYTES,
                work=work,
            )
        )

    def generate(self, payload):
        code, raw = self.call(
            "scripts.academy.gemma_vast_generate",
            [self.host["root"]],
            payload,
            self.remaining() if payload["recover_only"] else self.work_remaining(),
            16 * 1024**2,
            work=not payload["recover_only"],
        )
        if code:
            raise TransportError(
                "remote_generation_failed", retryable=payload["recover_only"]
            )
        try:
            return json.loads(raw)
        except ValueError:
            raise TransportError("remote_generation_invalid") from None


def _assert_stage(state, run, stage, attempt):
    if (
        state["run_id"] != run
        or type(state["attempt"]) is not int
        or state["attempt"] != attempt
        or state["stage"] != stage
        or state.get("checkpoint") is not None
        or state.get("until_update") is not None
    ):
        raise RuntimeError("attempt_changed")


def _verified_archive(transfer, manifest, output, stage, attempt):
    run = manifest["run_id"]
    archive = output / (stage + ".zip")
    if not archive.exists():
        transfer.collect(run, archive, include_checkpoint=True, attempt=attempt)
    result = verify_result_bundle(
        archive, expected_run_id=run, expected_identity=manifest["identity"]
    )
    if result["supervisor"]["attempt"] != attempt:
        raise ValueError("archive_attempt_mismatch")
    evidence = {"archive": sha256(archive), "result": result}
    # Failure archives are useful for diagnosis but cannot start DEV.
    if not result["complete"] or result["status"] != "succeeded":
        atomic_json(output / (stage + "-incomplete.json"), evidence)
        raise ValueError("archive_incomplete")
    with ZipFile(archive) as z:
        proof = json.loads(z.read("payload/qualification.json"))
        require_qualification(proof, proof["fingerprint"])
        receipt = json.loads(z.read("payload/checkpoint/receipt.json"))
    if (
        stage == "train"
        and receipt["step"] != manifest["identity"]["limits"]["max_updates"]
    ):
        raise ValueError("training_incomplete")
    evidence["receipt"] = receipt
    _pin(output / (stage + "-verified.json"), evidence)
    return receipt


def _pin(path, data):
    if path.exists():
        if panel.read(path) != data:
            raise ValueError("campaign_evidence_changed")
        return
    atomic_json(path, data)


def _observe_rpc(host, client, run, *, manifest=None):
    if not getattr(host, "collecting", False):
        try:
            if manifest is None:
                return client.status(run)
            host.work_remaining()
            return client.prepare(manifest)
        except (TimeoutError, TransportError):
            if host.remaining() > host.collection_reserve:
                raise
            host.collecting = True
    # In the collection window prepare could create a previously absent run.
    # Check the full JobStore.prepare digest, including the bundle's own seal.
    state = client.status(run)
    if manifest is not None:
        raw = json.dumps(manifest, sort_keys=True, allow_nan=False).encode()
        if state.get("manifest_sha256") != hashlib.sha256(raw).hexdigest():
            raise ValueError("remote_training_run_identity_changed")
    return state


def _observe(host, client, run, stage, attempt, output):
    stopping = False
    while True:
        status = _observe_rpc(host, client, run)
        _assert_stage(status, run, stage, attempt)
        atomic_json(output / (stage + "-status.json"), status)
        if status["status"] in TERMINAL:
            return status
        if status["status"] not in ACTIVE:
            raise RuntimeError("remote_stage_unknown")
        if not stopping and host.remaining() <= host.collection_reserve:
            # Leave time to seal and collect a terminal failure, never retry training.
            client.stop(run)
            stopping = True
        if stopping:
            time.sleep(min(2, host.remaining()))
        else:
            time.sleep(min(10, max(0, host.remaining() - host.collection_reserve)))


def train(host, manifest, bundle, output):
    """Resume only the exact attempt authorized here, never submit the same intent twice."""
    client = RemoteClient(host, attempts=1, chunk_bytes=1024**2)
    transfer = RemoteClient(host, attempts=3, chunk_bytes=1024**2)
    run = manifest["run_id"]
    # prepare is idempotent and verifies the entire remote manifest hash.
    current = _observe_rpc(host, transfer, run, manifest=manifest)
    if current["run_id"] != run or current["attempt"] not in (0, 1, 2):
        raise RuntimeError("run_id_already_used")
    if not current["attempt"]:
        _assert_stage(current, run, None, 0)
        if current["status"] != "prepared" or (output / "smoke-intent.json").exists():
            raise RuntimeError("unconfirmed_start")
        host.work_remaining()
        transfer.upload(run, bundle)
    for attempt, stage in enumerate(("smoke", "train"), 1):
        intent = output / (stage + "-intent.json")
        identity = {
            "run_id": run,
            "stage": stage,
            "attempt": attempt,
            "manifest": panel.fingerprint(manifest),
        }
        if current["attempt"] < attempt:
            if intent.exists():
                raise RuntimeError("unconfirmed_start")
            host.work_remaining()
            atomic_json(intent, identity)
            try:
                initial = client.start(run, stage=stage)
            except TransportError:
                # The SSH reply may have been lost after the supervisor started.
                initial = _observe_rpc(host, transfer, run)
            _assert_stage(initial, run, stage, attempt)
            atomic_json(output / (stage + "-start.json"), initial)
            current = initial
        elif not intent.exists() or panel.read(intent) != identity:
            raise RuntimeError("run_id_already_used")
        if current["attempt"] > attempt:
            # Train could only have been authorized after smoke verification.
            if not (output / "smoke-verified.json").exists():
                raise RuntimeError("missing_smoke_evidence")
        else:
            _assert_stage(current, run, stage, attempt)
            current = _observe(host, transfer, run, stage, attempt, output)
        receipt = _verified_archive(transfer, manifest, output, stage, attempt)
        if current["attempt"] == attempt and current["status"] != "succeeded":
            raise RuntimeError("remote_stage_failed")
    return attempt, receipt


def _generation_reply(host, payload, output):
    _rpc_bytes({**payload, "recover_only": False})
    intent = output / "generation-intent.json"
    recover = intent.exists()
    _pin(intent, {"request_sha256": panel.fingerprint(payload)})
    saved = output / "generation-reply.json"
    if saved.exists():
        envelope = panel.read(saved)
    else:
        try:
            envelope = host.generate({**payload, "recover_only": recover})
        except TransportError:
            if recover:
                raise
            envelope = host.generate({**payload, "recover_only": True})
    if (
        not isinstance(envelope, dict)
        or envelope.get("request_sha256") != panel.fingerprint(payload)
        or envelope["sha256"] != panel.fingerprint(envelope["data"])
    ):
        raise ValueError("generation_evidence_mismatch")
    if envelope.get("complete") is not True:
        atomic_json(output / "generation-partial.json", envelope)
        raise RuntimeError("incomplete_remote_generations")
    _pin(saved, envelope)
    return envelope["data"]


def _dev_request(cfg, manifest, cases, weights, receipt, attempt):
    return {
        **{k: cfg[k] for k in ("system", "context", "max_new_tokens", "seed")},
        "questions": [case["turns"] for case in cases],
        "weights": weights,
        "receipt": receipt,
        "run_id": manifest["run_id"],
        "attempt": attempt,
    }


def collect_dev(host, manifest, attempt, receipt, cfg, output):
    validate(cfg, require_review=False)
    cases, panel_hash = panel.read_panel(Path(cfg["panel"]))
    weights = panel.read(Path(cfg["weights"]))
    request = _dev_request(cfg, manifest, cases, weights, receipt, attempt)
    config = {k: request[k] for k in ("system", "context", "max_new_tokens", "seed")}
    data = _generation_reply(host, request, output)
    _pin(output / "generations.json", data)
    profile = {
        **config,
        "panel": panel_hash,
        "weights": weights,
        "do_sample": False,
        **{k: data[k] for k in ("runtime", "gpu", "python", "evaluator", "worker")},
    }
    if profile["evaluator"] != sha256(
        Path("scripts/academy/gemma_vast_generate.py")
    ) or profile["worker"] != sha256(
        Path("venom_core/services/gemma4_operator/training_worker.py")
    ):
        raise ValueError("generation_code_mismatch")
    for arm in ("base", "candidate"):
        folder = output / arm
        folder.mkdir(mode=0o700, exist_ok=True)
        meta = {"profile": profile, "arm": arm}
        if arm == "candidate":
            meta.update(
                train=manifest["identity"],
                adapter=receipt,
                archive=sha256(output / "train.zip"),
            )
        _pin(folder / "identity.json", meta)
        seal = panel.fingerprint(meta)
        rows = []
        for case, turns in zip(cases, data[arm], strict=True):
            row = {
                "id": case["id"],
                "turns": turns,
                "sha256": panel.fingerprint(turns),
                "identity": seal,
            }
            _pin(folder / (case["id"] + ".json"), row)
            rows.append(row)
        _pin(
            folder / "complete.json",
            {
                "identity": seal,
                "sha256": panel.fingerprint(rows),
                "conversations": len(cases),
                "turns": sum(len(c["turns"]) for c in cases),
                "diagnostic_only": True,
            },
        )

        # Apply the same row, cutoff, identity and adapter checks used by PR1
        # while the VM is still available.
        panel.inspect_arm(folder, cases, panel_hash, base=arm == "base")


def review(cfg, output):
    from scripts.academy.gemma_review_qualification import bind_review

    validate(cfg)
    base = output / "base"
    adapters = [output / "candidate"]
    blind = output / "blind"
    source, rubric = Path(cfg["panel"]), Path(cfg["rubric"])
    panel.prepare_blind(source, base, adapters, rubric, blind)
    packet = panel.read(blind / "reviewer.json")
    reviewer.run(
        packet,
        rubric.read_text(),
        output / "review",
        Decimal(cfg["review_usd"]),
        **(
            {"cache_root": Path(cfg["review_cache_root"])}
            if cfg.get("review_cache_root")
            else {}
        ),
    )
    result = panel.compare(
        source,
        base,
        adapters,
        blind / "reviewer.json",
        blind / "key.json",
        output / "review" / "review.json",
        rubric,
    )
    bound = bind_review(
        packet, rubric, output / "review", blind_key=panel.read(blind / "key.json")
    )
    if any(bound[k] != result[k] for k in ("bundle_id", "review_sha256")):
        raise ValueError("review_binding_mismatch")
    _pin(output / "campaign-review.json", bound)
    atomic_json(output / "comparison.json", result)


def _closed(output):
    path = output / "cleanup.json"
    return path.exists() and panel.read(path).get("state") == "destroyed"


def _needs_billing(output):
    path = output / "billing.json"
    return not path.exists() or panel.read(path).get("billing_status") in {
        "unavailable",
        "pending",
        "partial",
    }


def _refresh_cost(rental, binding, output, *, force=False):
    if not _closed(output) or panel.read(output / "release-intent.json") != binding:
        raise ValueError("confirmed_cleanup_required")
    if not force and not _needs_billing(output):
        return
    path = output / "billing.json"
    result = rental.cost(**binding)
    if result.get("billed_microusd") is None and path.exists():
        if panel.read(path).get("billed_microusd") is not None:
            # Missing charges are not a correction, even if the last amount was zero.
            atomic_json(
                output / "billing-last-failed.json",
                {
                    "binding": binding,
                    "checked_at_unix": time.time(),
                    "result": result,
                },
            )
            return
    atomic_json(path, result)


def refresh_billing(output, *, force=True):
    """Read charges only. This entry point can never request a provider mutation."""
    with file_lock(output / "release.lock"):
        owner = _release_owner(output)
        if not owner:
            raise ValueError("confirmed_cleanup_required")
        binding = owner["binding"]
        _refresh_cost(VastTextRental.from_settings(), binding, output, force=force)


def release(rental, binding, output):
    # The independent timer can race the normal collector. Never take its
    # campaign lock, serialize just the final cleanup and cost confirmation.
    with file_lock(output / "release.lock"):
        _pin(output / "release-intent.json", binding)
        if not _closed(output):
            _release_locked(rental, binding, output)
        _refresh_cost(rental, binding, output)


def _release_locked(rental, binding, output):
    for attempt in range(6):
        result = rental.cleanup(**binding)
        atomic_json(output / "cleanup.json", result)
        if result["state"] == "destroyed":
            return
        if attempt == 5 and result.get("intervention_required"):
            # Never replay an ambiguous DELETE. The operator must reconcile
            # this exact instance with Vast. --cleanup-only rechecks absence.
            raise RuntimeError(
                f"vast_cleanup_intervention_required:{result['instance_id']}"
            )
        if attempt < 5:
            time.sleep(10)
    raise RuntimeError("vast_cleanup_pending")


def _inputs(cfg):
    optional = tuple(
        key for key in ("qualification", "plan_receipt", "program_pair") if cfg.get(key)
    )
    return ("bundle", "panel", "weights", "rubric") + optional


def _plan_from_receipt(cfg):
    receipt = panel.read(Path(cfg["plan_receipt"]))
    binding = receipt["binding"]
    if (
        receipt["schema_version"] != 1
        or binding["campaign_id"] != cfg["campaign_id"]
        or ("plan_id" in cfg and cfg["plan_id"] != receipt["plan_id"])
        or Decimal(cfg["max_cost_microusd"]) > Decimal(binding["max_total_usd"]) * 10**6
    ):
        raise ValueError("rental_plan_receipt_mismatch")
    return receipt


def _collection_reserve(cfg, cleanup):
    if type(cfg["seconds"]) is not int:
        raise ValueError("invalid_campaign_duration")
    work = cfg["seconds"] - cleanup
    reserve = cfg.get("collection_reserve_seconds", min(120, max(1, work // 5)))
    if type(reserve) is not int or not 0 < reserve < work:
        raise ValueError("collection_reserve_invalid")
    return reserve


def validate(cfg, *, require_review=True):
    _collection_reserve(cfg, _CLEANUP_RESERVE_SECONDS)
    for name in _inputs(cfg):
        if sha256(Path(cfg[name])) != cfg[name + "_sha256"]:
            raise ValueError("input_changed_" + name)
    if cfg.get("plan_receipt"):
        receipt = _plan_from_receipt(cfg)
        if (
            cfg["plan_sha256"] != receipt["plan_sha256"]
            or cfg["plan_id"] != receipt["plan_id"]
        ):
            raise ValueError("rental_plan_receipt_mismatch")
    manifest = verify_bundle(Path(cfg["bundle"]))
    identity = manifest["identity"]
    if (
        manifest["kind"] != "input"
        or identity["model"] != MODEL
        or identity["revision"] != REVISION
        or cfg["remote_release"] is not True
        or cfg["destroy_after_collection"] is not True
    ):
        raise ValueError("remote_release_required")
    cases, _ = panel.read_panel(Path(cfg["panel"]))
    if cfg.get("program_pair"):
        from scripts.academy.gemma_program import bind_arm

        bind_arm(
            panel.read(Path(cfg["program_pair"])),
            cfg.get("program_arm", "candidate"),
            manifest,
            Path(cfg["bundle"]),
            Path(cfg["panel"]),
        )
    if (
        not all(c.get("criteria") for c in cases)
        or not cfg["system"].strip()
        or not 0 < cfg["max_new_tokens"] < cfg["context"]
        or cfg["seed"] < 0
        or not Path(cfg["rubric"]).read_text().strip()
    ):
        raise ValueError("invalid_dev_configuration")
    weights = panel.read(Path(cfg["weights"]))
    if (
        weights["model"] != MODEL
        or weights["revision"] != REVISION
        or not set(panel._WEIGHTS) <= weights["files"].keys()
    ):
        raise ValueError("snapshot_identity")
    request = _dev_request(cfg, manifest, cases, weights, {}, 2)
    _rpc_bytes({**request, "recover_only": False}, reserve=_RECEIPT_RPC_RESERVE)
    if cfg.get("qualification"):
        qualification = panel.read(Path(cfg["qualification"]))
        if not isinstance(qualification, dict) or "campaign_review" in qualification:
            raise ValueError("unexpected_prebound_campaign_review")
    if require_review and (
        not 0
        < Decimal(cfg["review_usd"])
        <= Decimal(str(reviewer.runtime.SETTINGS.OPENROUTER_CONVERSATION_LIMIT_USD))
    ):
        raise ValueError("review_budget")
    if require_review and (
        not reviewer.runtime.cloud_allowed()
        or not reviewer.runtime.is_enabled()
        or not reviewer.runtime.credential()
    ):
        raise ValueError("review_unavailable")
    return manifest


def _quote(rental, cfg, binding, seconds):
    quote = rental.validate(
        **binding,
        max_seconds=seconds,
        max_cost_microusd=cfg["max_cost_microusd"],
    )
    plan = rental._plan(cfg["plan_id"])
    if (
        plan.finish_policy != "destroy"
        or quote["commit"] != cfg["commit"]
        or (cfg.get("plan_receipt") and cfg["plan_sha256"] != plan.checksum)
    ):
        raise ValueError("dedicated_vm_required")
    return quote


def _owned_host(rental, cfg, ownership):
    binding = ownership["binding"]
    quote = ownership["quote"]
    left = ownership["deadline_unix"] - time.time()
    if not quote["cleanup_reserve_seconds"] < left <= cfg["seconds"]:
        raise TimeoutError("vast_cleanup_reserve")
    deadline = time.monotonic() + left - quote["cleanup_reserve_seconds"]
    if "prepared_host" in cfg:
        check_prepared(rental, cfg)
    lease = rental.acquire(**binding)
    seconds = int(ownership["deadline_unix"] - time.time())
    if not quote["cleanup_reserve_seconds"] < seconds <= cfg["seconds"]:
        raise TimeoutError("vast_cleanup_reserve")
    observed = _quote(rental, cfg, binding, seconds)
    for k in ("instance_id", "commit", "repo", "root", "python"):
        if quote[k] != lease[k] or quote[k] != observed[k]:
            raise RuntimeError("lease_changed")
    if observed["cleanup_reserve_seconds"] != quote["cleanup_reserve_seconds"]:
        raise ValueError("cleanup_reserve_changed")
    return Host(
        rental.ssh_prefix(**binding),
        lease,
        deadline,
        ownership["collection_reserve_seconds"],
    )


def _issue_decision(cfg, output):
    from scripts.academy.gemma_campaign_decision import decide

    qualification = None
    if cfg.get("qualification"):
        path = Path(cfg["qualification"])
        if sha256(path) != cfg["qualification_sha256"]:
            raise ValueError("input_changed_qualification")
        qualification = panel.read(path)
        if "campaign_review" in qualification:
            raise ValueError("unexpected_prebound_campaign_review")
        if (output / "campaign-review.json").exists():
            qualification["campaign_review"] = panel.read(
                output / "campaign-review.json"
            )
    result = panel.read(output / "comparison.json")
    decision = decide(result, "candidate", qualification)
    owner = panel.read(output / "ownership.json")
    atomic_json(
        output / "decision.json",
        {
            "campaign_id": cfg["campaign_id"],
            "job_sha256": panel.fingerprint(cfg),
            "run_id": owner.get("run_id"),
            "decision": decision,
        },
    )


def _collect_remote(host, manifest, cfg, output):
    # Retry only bounded transport failures on this exact host and deadline.
    # Durable intents turn repeated non-idempotent operations into reads.
    for retry in range(3):
        try:
            attempt, receipt = train(host, manifest, Path(cfg["bundle"]), output)
            collect_dev(host, manifest, attempt, receipt, cfg, output)
            return attempt
        except TransportError as exc:
            if not exc.retryable or retry == 2:
                raise
            delay = min(2**retry, host.remaining() - 1)
            if delay <= 0:
                raise
            atomic_json(
                output / f"transport-recovery-{retry + 1}.json",
                {"run_id": manifest["run_id"], "remaining_seconds": host.remaining()},
            )
            time.sleep(delay)
    raise AssertionError("unreachable")


def _adopt(rental, cfg, binding, output, deadline):
    # Publish the timer's lookup data before the journal grants permission.
    # This marker alone never authorizes a provider operation.
    admission = output / "adoption.json"
    if admission.exists():
        prior = panel.read(admission)
        if prior["job_sha256"] != panel.fingerprint(cfg) or prior["binding"] != binding:
            raise ValueError("job_changed")
        deadline = prior["deadline_unix"]
    _pin(
        admission,
        {
            "binding": binding,
            "plan_sha256": cfg["plan_sha256"],
            "job_sha256": panel.fingerprint(cfg),
            "deadline_unix": deadline,
            "quote": {
                "instance_id": cfg["prepared_host"]["instance_id"],
                "commit": cfg["commit"],
                "cleanup_reserve_seconds": _CLEANUP_RESERVE_SECONDS,
            },
        },
    )
    # The rental checks the dedicated plan and exact running assignment
    # under the journal lock. SSH trust is checked later by qualify().
    rental.authorize_prepared_cleanup(
        **binding,
        plan_sha256=cfg["plan_sha256"],
        instance_id=cfg["prepared_host"]["instance_id"],
        commit=cfg["commit"],
    )
    remaining = deadline - time.time()
    if (
        output / "release-intent.json"
    ).exists() or not _CLEANUP_RESERVE_SECONDS < remaining <= cfg["seconds"]:
        watchdog(output, cleanup_only=True)
        raise TimeoutError("vast_cleanup_reserve")
    return deadline


def _ownership(rental, cfg, binding, output):
    marker = output / "ownership.json"
    if marker.exists():
        owner = panel.read(marker)
        if owner["job_sha256"] != panel.fingerprint(cfg) or owner["binding"] != binding:
            raise ValueError("job_changed")
        return owner
    manifest = validate(cfg)
    seconds = cfg["seconds"]
    deadline = time.time() + seconds
    if "prepared_host" in cfg:
        deadline = _adopt(rental, cfg, binding, output, deadline)
    try:
        if "prepared_host" in cfg:
            qualify(rental, cfg, binding)
            seconds = int(deadline - time.time())
        quote = _quote(rental, cfg, binding, seconds)
        owner = {
            "job_sha256": panel.fingerprint(cfg),
            "quote": quote,
            "binding": binding,
            "deadline_unix": deadline,
            "run_id": manifest["run_id"],
            "collection_reserve_seconds": _collection_reserve(
                cfg, quote["cleanup_reserve_seconds"]
            ),
        }
        if "prepared_host" in cfg:
            owner["plan_sha256"] = cfg["plan_sha256"]
        atomic_json(marker, owner)
        return owner
    except Exception:
        if "prepared_host" in cfg:
            watchdog(output, cleanup_only=True)
        raise


def _collect_owned(rental, cfg, owner, output):
    if (
        "deadline_unix" not in owner
        or (output / "release-intent.json").exists()
        or (output / "cleanup.json").exists()
        or (output / "dev-collected.json").exists()
    ):
        return
    manifest = validate(cfg, require_review=False)
    if manifest["run_id"] != owner["run_id"]:
        raise ValueError("run_changed")
    host = _owned_host(rental, cfg, owner)
    attempt = _collect_remote(host, manifest, cfg, output)
    atomic_json(
        output / "dev-collected.json",
        {
            "run_id": owner["run_id"],
            "attempt": attempt,
            "archive": sha256(output / "train.zip"),
            "generations": sha256(output / "generations.json"),
        },
    )


def _finish_review(cfg, owner, output):
    # Legacy runs can still recover their completed comparison. Never submit
    # a paid review of a partial, failed or merely prepared run.
    if not (output / "comparison.json").exists():
        if not (output / "dev-collected.json").exists() and (
            "deadline_unix" in owner
            or not (output / "candidate/complete.json").exists()
        ):
            raise RuntimeError("remote_evidence_incomplete")
        if (output / "dev-collected.json").exists():
            dev = panel.read(output / "dev-collected.json")
            if (
                dev["run_id"] != owner["run_id"]
                or dev["archive"] != sha256(output / "train.zip")
                or dev["generations"] != sha256(output / "generations.json")
            ):
                raise ValueError("collected_evidence_changed")
        review(cfg, output)
    if not (output / "decision.json").exists():
        _issue_decision(cfg, output)


def run(cfg, output, cleanup_only):
    if cleanup_only:
        watchdog(output, cleanup_only=True)
        return
    rental = VastTextRental.from_settings()
    binding = {k: cfg[k] for k in ("plan_id", "campaign_id")}
    owner = _ownership(rental, cfg, binding, output)
    if _closed(output):
        if _needs_billing(output):
            refresh_billing(output, force=False)
    else:
        try:
            _collect_owned(rental, cfg, owner, output)
        finally:
            release(rental, binding, output)
    _finish_review(cfg, owner, output)


def _release_owner(output):
    marker = output / "ownership.json"
    if not marker.exists():
        marker = output / "adoption.json"
    return panel.read(marker) if marker.exists() else None


def watchdog(output, *, cleanup_only=False):
    """Independently enforce the hard deadline, even if the campaign lock is held."""
    owner = _release_owner(output)
    if not owner or _closed(output):
        return
    if not cleanup_only and not (output / "release-intent.json").exists():
        if "deadline_unix" not in owner:
            return  # Legacy jobs rely on their service stop hook.
        cutoff = owner["deadline_unix"] - owner["quote"]["cleanup_reserve_seconds"]
        if time.time() < cutoff:
            return
    rental = VastTextRental.from_settings()
    binding = owner["binding"]
    if "deadline_unix" in owner:
        _verify_release_owner(rental, owner, binding)
    release(rental, binding, output)


def _verify_release_owner(rental, owner, binding):
    plan = rental._plan(binding["plan_id"])
    if "plan_sha256" in owner:
        if plan.checksum != owner["plan_sha256"]:
            raise ValueError("watchdog_binding_changed")
        receipt = rental.release_authority(
            plan, binding["campaign_id"], require_pin=True
        )
    else:
        receipt = rental._receipt(plan, binding["campaign_id"])
    if (
        plan.finish_policy != "destroy"
        or receipt["instance_id"] != owner["quote"]["instance_id"]
        or receipt["commit"] != owner["quote"]["commit"]
    ):
        raise ValueError("watchdog_binding_changed")


def preflight(cfg):
    """Read-only preflight of a sealed job. No network, GPU or provider mutation."""
    manifest = validate(cfg)
    rental = VastTextRental.from_settings()
    if "prepared_host" in cfg:
        check_prepared(rental, cfg)
        state = "sandbox_qualification_required"
    else:
        _quote(
            rental, cfg, {k: cfg[k] for k in ("plan_id", "campaign_id")}, cfg["seconds"]
        )
        state = "qualified"
    return dict(
        campaign_id=cfg["campaign_id"],
        run_id=manifest["run_id"],
        job_sha256=panel.fingerprint(cfg),
        state=state,
    )


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cleanup-only", action="store_true")
    mode.add_argument(
        "--refresh-billing",
        action="store_true",
        help="Recheck provider charges after confirmed VM closure",
    )
    mode.add_argument(
        "--watchdog",
        action="store_true",
        help="Enforce the existing lease deadline independently of campaign.lock",
    )
    mode.add_argument(
        "--preflight",
        action="store_true",
        help="Check the sealed job and the local Vast journal only",
    )
    mode.add_argument(
        "--seal",
        action="store_true",
        help="Pin released files from request.json without starting a VM",
    )
    args = parser.parse_args()
    output = args.directory.resolve(strict=True)
    if args.refresh_billing:
        refresh_billing(output)
        return
    if args.watchdog:
        watchdog(output)
        return
    if args.preflight:
        print(json.dumps(preflight(panel.read(output / "job.json"))))
        return
    with file_lock(output / "campaign.lock", blocking=False):
        if args.cleanup_only:
            watchdog(output, cleanup_only=True)
            return
        if args.seal:
            if (output / "job.json").exists() or (output / "ownership.json").exists():
                raise ValueError("job_already_sealed")
            cfg = panel.read(output / "request.json")
            if cfg.get("plan_receipt"):
                receipt = _plan_from_receipt(cfg)
                cfg.update(
                    plan_id=receipt["plan_id"], plan_sha256=receipt["plan_sha256"]
                )
            for name in _inputs(cfg):
                cfg[name + "_sha256"] = sha256(Path(cfg[name]))
            validate(cfg)
            if "prepared_host" in cfg:
                check_prepared(VastTextRental.from_settings(), cfg)
            atomic_json(output / "job.json", cfg)
            return
        run(panel.read(output / "job.json"), output, False)


if __name__ == "__main__":
    main()
