"""Detached Granite coordinator; each model stage runs in a fresh child."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path

from venom_core.services.gemma4_operator.training import (
    CONTINUATION_HASH,
    CONTINUATION_RECEIPT,
)
from venom_core.services.granite_operator.cli import qualification, require_offline
from venom_core.services.granite_operator.contract import (
    TrainingProfile,
    file_digest,
    inside,
    require_qualification,
    write_json,
)

from .bundles import validate_identity
from .host import binding, is_functiongemma_model, is_gemma_model, load_host
from .paths import operator_path
from .worker_support import normalized, preflight

_QUALIFICATION_FILENAME = "qualification.json"
_RECEIPT_FILENAME = "receipt.json"
_STATUS_FILENAME = "status.json"


def require_interpreter(host: dict) -> None:
    """Model execution uses the ABI-qualified environment, not the SSH runtime."""
    if (
        sys.version_info[:3] != (3, 14, 8)
        or Path(sys.executable).absolute() != Path(host["worker_python"]).absolute()
    ):
        raise ValueError("remote_training_requires_qualified_py314_worker_interpreter")


def interrupted(_signum, _frame):
    """Unwind and reap workers before releasing the host ledger."""
    raise InterruptedError("remote_training_stop_requested")


def _relay_available(stream) -> None:
    """Relay a finite snapshot of the stage log into the supervisor stream."""
    remaining = os.fstat(stream.fileno()).st_size - stream.tell()
    while remaining > 0:
        data = stream.read(min(65536, remaining))
        if not data:
            break
        sys.stdout.write(data.decode(errors="replace"))
        sys.stdout.flush()
        remaining -= len(data)


def _wait_stage(child, timeout, log_path, offset):
    deadline = time.monotonic() + timeout
    with log_path.open("rb") as stream:
        stream.seek(offset)
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(child.args, timeout)
                try:
                    return child.wait(timeout=min(0.2, remaining))
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise
                finally:
                    _relay_available(stream)
        except BaseException:
            child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=10)
            raise
        finally:
            _relay_available(stream)


def _model_backend(model: object) -> tuple[str, str]:
    if is_functiongemma_model(model):
        return "venom_core.services.functiongemma.worker", "functiongemma-training"
    if is_gemma_model(model):
        return "venom_core.services.gemma4_operator.training_worker", "gemma-training"
    return "venom_core.services.granite_operator.worker", "granite-training"


def run_stage(host, request, result, *, run_id, timeout, children):
    """Fixed reviewed worker only; retain the GPU lease fd in all descendants."""
    name = request["stage"]
    print(
        json.dumps({"event": "remote_training_stage", "phase": "loading"}), flush=True
    )
    path = result / (name + ".request.json")
    write_json(path, request)
    environment = {
        **os.environ,
        "VENOM_GRANITE_ADMISSION_DB": host["admission_db"],
        "VENOM_GRANITE_RUN_ID": run_id,
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "VENOM_GEMMA_LOCAL_NF4": "1" if host.get("execution") == "local" else "0",
        "PYTHONPATH": host["code_root"],
    }
    lock_fd = int(os.environ["REMOTE_TRAINING_GPU_LOCK_FD"])
    argv = [
        "setpriv",
        "--pdeathsig",
        "TERM",
        "--",
        host["worker_python"],
        "-m",
        _model_backend(request["profile"].get("model"))[0],
        str(path),
    ]
    log_path = result / "logs/training.log"
    with log_path.open("ab") as log:
        offset = log.tell()
        child = subprocess.Popen(
            argv,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
            pass_fds=(lock_fd,),
        )
        children.append(child)
        code = _wait_stage(child, timeout, log_path, offset)
    if code:
        raise RuntimeError("remote_training_stage_failed:" + name)
    print(
        json.dumps({"event": "remote_training_stage", "phase": "stage_complete"}),
        flush=True,
    )
    return json.loads((Path(request["output"]) / "metrics.json").read_text())


def _stage_qualification(
    identity: dict, final: dict, first: dict, hashes: dict
) -> dict:
    if is_gemma_model(identity.get("model")):
        from venom_core.services.gemma4_operator.training import (
            qualification as gemma_qualification,
        )

        return gemma_qualification(final, first, hashes)
    return qualification(final, first, hashes)


def _require_stage_qualification(
    identity: dict, receipt: dict, fingerprint: str
) -> None:
    if is_functiongemma_model(identity.get("model")):
        from venom_core.services.functiongemma.execution import require_proof

        require_proof(receipt, fingerprint)
        return
    if is_gemma_model(identity.get("model")):
        from venom_core.services.gemma4_operator.training import (
            require_qualification as gemma_require,
        )

        gemma_require(receipt, fingerprint)
        return
    require_qualification(receipt, fingerprint)


def proof_for(run_root: Path, host: dict, identity: dict) -> Path:
    """Reuse only this run's still-valid native smoke artifacts on this host."""
    proof = json.loads((run_root / "qualification-proof.json").read_text())
    if proof["binding"] != binding(host, identity):
        raise ValueError("remote_training_new_host_qualification_required")
    path = inside(run_root, proof["qualification"])
    receipt = json.loads(path.read_text())
    if (
        json.loads((path.parent / _STATUS_FILENAME).read_text()).get("state")
        != "succeeded"
    ):
        raise ValueError("remote_training_qualification_attempt_failed")
    _require_stage_qualification(identity, receipt, receipt.get("fingerprint"))
    for name, checksum in receipt["artifacts"].items():
        if file_digest(inside(path.parent, name)) != checksum:
            raise ValueError("remote_training_qualification_changed")
    return path


def _validate_worker_environment(host_root: Path, host: dict, result: Path) -> None:
    require_interpreter(host)
    if host.get("execution") == "local":
        from .local_host import readiness

        if not readiness(host_root)["ready"]:
            raise ValueError("remote_training_local_host_not_ready")
    require_offline()
    if shutil.disk_usage(result).free < 10 * 1024**3:
        raise ValueError("remote_training_free_disk_insufficient")
    from .remote_env import runtime_receipt

    environment_check = runtime_receipt(Path(host["code_root"]))
    if not environment_check["ok"]:
        write_json(result / "environment.json", environment_check)
        raise ValueError("remote_training_environment_unqualified")


def _run_smoke_stages(
    request: dict,
    run_root: Path,
    result: Path,
    identity: dict,
    fingerprint: str,
    stage_call: Callable[..., dict],
) -> tuple[dict, Path]:
    checkpoint = request.get("checkpoint")
    if checkpoint:
        previous = inside(run_root, str(Path(checkpoint) / _RECEIPT_FILENAME)).parent
        step = json.loads((previous / _RECEIPT_FILENAME).read_text())["step"]
        if step != 16 or previous.parent.name != "smoke-first":
            raise ValueError("remote_training_smoke_resume_requires_first_checkpoint")
        first = json.loads((previous.parent / "metrics.json").read_text())
        (result / "stages").mkdir(exist_ok=True)
        shutil.copytree(previous.parent, result / "stages/smoke-first")
    else:
        first = stage_call("smoke-first", 16)
    final = stage_call("smoke-resume", 4, result / "stages/smoke-first/checkpoint")
    hashes = {
        str(path.relative_to(result)): file_digest(path)
        for path in (result / "stages").rglob("*")
        if path.is_file()
    }
    receipt = _stage_qualification(identity, final, first, hashes)
    write_json(result / _QUALIFICATION_FILENAME, receipt)
    _require_stage_qualification(identity, receipt, final["fingerprint"])
    qualified = result / _QUALIFICATION_FILENAME
    write_json(
        run_root / "qualification-proof.json",
        {
            "binding": fingerprint,
            "qualification": str(qualified.relative_to(run_root)),
        },
    )
    last_stage = result / "stages/smoke-resume"
    return final, last_stage


def _training_updates(request: dict, identity: dict) -> int:
    from .milestones import target_update

    maximum = identity["limits"]["max_updates"]
    updates = (
        target_update(
            request["manifest"], request["stage"], request.get("until_update")
        )
        or maximum
    )
    if type(updates) is not int or not 1 <= updates <= 256:
        raise ValueError("remote_training_update_budget_invalid")
    if type(maximum) is not int or not updates <= maximum <= 256:
        raise ValueError("remote_training_update_budget_invalid")
    return updates


def _run_training_stages(
    request: dict,
    run_root: Path,
    result: Path,
    identity: dict,
    qualified: Path | None,
    stage_call: Callable[..., dict],
) -> tuple[dict, Path, int]:
    updates = _training_updates(request, identity)
    checkpoint = request.get("checkpoint")
    if checkpoint:
        checkpoint = inside(run_root, str(Path(checkpoint) / _RECEIPT_FILENAME)).parent
        steps = json.loads((checkpoint / _RECEIPT_FILENAME).read_text())["step"]
        if type(steps) is not int or steps < 1 or updates <= steps:
            raise ValueError("remote_training_checkpoint_budget_exhausted")
    else:
        source = None
        first_stage = "train-first"
        steps = 0
        if CONTINUATION_HASH in identity:
            source = run_root / "input" / CONTINUATION_RECEIPT
            steps = json.loads(source.read_text())["step"]
            if type(steps) is not int or not 1 <= steps < updates:
                raise ValueError("remote_training_checkpoint_budget_exhausted")
            source = source.parent
            first_stage = "continue"
        count = min(12, updates - steps)
        final = stage_call(first_stage, count, source)
        steps += count
        last_stage = result / "stages" / first_stage
        checkpoint = last_stage / "checkpoint"
    first_resume = True
    while steps < updates:
        count = min(128, updates - steps)
        label = "train-resume" if first_resume else f"train-resume-{steps + count:04d}"
        final = stage_call("train-resume", count, checkpoint, label=label)
        last_stage = result / "stages" / label
        checkpoint = last_stage / "checkpoint"
        steps += count
        first_resume = False
    if qualified is None:
        raise ValueError("remote_training_smoke_required")
    shutil.copyfile(qualified, result / _QUALIFICATION_FILENAME)
    return final, last_stage, updates


def _remaining_stage_budget(timeout: float, started: float) -> float:
    remaining = timeout - (time.monotonic() - started)
    if remaining <= 0:
        raise TimeoutError("remote_training_budget_exhausted")
    return remaining


def _native_stage_runner(
    run: Callable[..., dict], timeout: float, started: float
) -> Callable[[dict], dict]:
    def stage_call(body: dict) -> dict:
        return run(body, timeout=_remaining_stage_budget(timeout, started))

    return stage_call


def _standard_stage_runner(
    run: Callable[..., dict],
    timeout: float,
    started: float,
    *,
    result: Path,
    input_root: Path,
    profile: TrainingProfile,
    snapshot: str,
    dataset: str,
    qualified: Path | None,
    continuation_hash: str | None,
) -> Callable[..., dict]:
    def stage_call(name, updates, checkpoint=None, *, label=None):
        remaining = _remaining_stage_budget(timeout, started)
        body = {
            "stage": name,
            "updates": updates,
            "checkpoint": str(checkpoint) if checkpoint else None,
            "profile": profile.identity(),
            "data_root": str(input_root),
            "manifest": str(input_root / "data-manifest.json"),
            "snapshot": snapshot,
            "output": str(result / "stages" / (label or name)),
            "dataset": dataset,
            "qualification": str(qualified) if qualified else None,
        }
        if continuation_hash is not None:
            body[CONTINUATION_HASH] = continuation_hash
        return run(body, timeout=remaining)

    return stage_call


def _add_candidate_step(
    last_stage: Path, updates: int, identity: dict, final: dict
) -> None:
    actual = json.loads((last_stage / "checkpoint/receipt.json").read_text())["step"]
    if actual != updates:
        raise ValueError("remote_training_candidate_step_mismatch")
    final["candidate_step"] = actual
    final["planned_max_updates"] = identity["limits"]["max_updates"]


def _verified_continuation(
    input_root: Path, expected_manifest: dict, identity: dict
) -> str | None:
    from .bundles import verify_directory

    manifest = json.loads((input_root / ".bundle-manifest.json").read_text())
    if manifest != expected_manifest:
        raise ValueError("remote_training_input_changed")
    verify_directory(input_root, manifest)
    continuation_hash = identity.get(CONTINUATION_HASH)
    source = manifest.get("files", {}).get(CONTINUATION_RECEIPT)
    if (continuation_hash is not None or source is not None) and (
        not is_gemma_model(identity["model"])
        or source is None
        or continuation_hash != source["sha256"]
    ):
        raise ValueError("remote_training_continuation_input_mismatch")
    return continuation_hash


def execute(request: dict) -> dict:
    """Qualification, controlled updates and resume preserve the native G01 contract."""
    host_root = operator_path(request["host_root"])
    run_root = operator_path(request["run_root"])
    attempt = operator_path(request["attempt_root"])
    if not run_root.is_relative_to(host_root / "runs") or not attempt.is_relative_to(
        run_root / "attempts"
    ):
        raise ValueError("remote_training_request_paths_invalid")
    host = load_host(host_root)
    result = attempt / "result"
    result.mkdir(mode=0o700)
    (result / "logs").mkdir()
    identity = request["manifest"]["identity"]
    validate_identity(identity)
    run_id = request["run_id"]
    write_json(result / "identity.json", identity)
    write_json(
        result / _STATUS_FILENAME, {"state": "failed", "run_id": run_id, "exit_code": 1}
    )
    started = time.monotonic()
    children: list[subprocess.Popen] = []
    lease = None
    try:
        _validate_worker_environment(host_root, host, result)
        input_root = run_root / "input"
        continuation_hash = _verified_continuation(
            input_root, request["manifest"], identity
        )
        profile, document = preflight(host, input_root, identity)
        for name, value in [
            ("profile.json", profile.identity()),
            ("data-manifest.json", document),
        ]:
            write_json(result / name, value)
        fingerprint = binding(host, identity)
        write_json(
            result / "environment.json",
            {
                "host_binding": fingerprint,
                "host_id": host["host_id"],
                "python": sys.version,
                "qualified": False,
            },
        )
        stage = request["stage"]
        qualified = None if stage == "smoke" else proof_for(run_root, host, identity)
        timeout = request["timeout_seconds"]
        if timeout > identity["limits"]["max_seconds"]:
            raise ValueError("remote_training_time_budget_invalid")
        from venom_core.services.runtime_admission import RuntimeAdmission

        engine = _model_backend(identity["model"])[1]
        lease = RuntimeAdmission(Path(host["admission_db"]), enabled=True).acquire(
            owner=engine,
            run_id=run_id,
            engine=engine,
            model=profile.model,
        )
        run = partial(run_stage, host, result=result, run_id=run_id, children=children)
        with lease.operation(
            kind="lifecycle",
            confirm_quiescent=lambda: all(
                child.poll() is not None for child in children
            ),
        ):
            if is_functiongemma_model(identity["model"]):
                from venom_core.services.functiongemma.execution import coordinate

                return coordinate(
                    request,
                    host,
                    run_root,
                    result,
                    profile,
                    fingerprint,
                    stage_call=_native_stage_runner(run, timeout, started),
                    proof_loader=proof_for,
                )

            stage_call = _standard_stage_runner(
                run,
                timeout,
                started,
                result=result,
                input_root=input_root,
                profile=profile,
                snapshot=host["snapshot"],
                dataset=identity["dataset"],
                qualified=qualified,
                continuation_hash=continuation_hash,
            )
            if stage == "smoke":
                final, last_stage = _run_smoke_stages(
                    request, run_root, result, identity, fingerprint, stage_call
                )
            else:
                final, last_stage, updates = _run_training_stages(
                    request, run_root, result, identity, qualified, stage_call
                )
        environment = json.loads((last_stage / "identity.json").read_text())
        environment.update(
            host_binding=fingerprint, host_id=host["host_id"], qualified=True
        )
        if stage == "train":
            _add_candidate_step(last_stage, updates, identity, final)
        final["wall_seconds"] = time.monotonic() - started
        final["cost"] = {"status": "not_measured", "source": None, "period": None}
        normalized(
            result,
            last_stage,
            identity,
            profile.identity(),
            document,
            final,
            environment,
            run_id=run_id,
        )
        return {"status": "PASS", "result": str(result)}
    except BaseException as exc:
        write_json(
            result / _STATUS_FILENAME,
            {
                "state": "stopped" if isinstance(exc, InterruptedError) else "failed",
                "run_id": run_id,
                "exit_code": 1,
                "error_type": type(exc).__name__,
            },
        )
        raise
    finally:
        if lease and all(child.poll() is not None for child in children):
            lease.release()


def main():
    if len(sys.argv) != 2:
        raise SystemExit(2)
    signal.signal(signal.SIGTERM, interrupted)
    request_path = operator_path(sys.argv[1])
    if request_path.name != "request.json":
        raise ValueError("remote_training_request_path_invalid")
    request = json.loads(request_path.read_text())
    execute(request)


if __name__ == "__main__":
    main()
