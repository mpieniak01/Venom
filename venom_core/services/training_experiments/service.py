"""Durable single-run control shared by the CLI, Academy and campaigns."""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts.academy.omni_pl_chat_scoring import aggregate
from venom_core.core.environment_policy import ensure_data_mutation_allowed
from venom_core.services.remote_training.lifecycle import (
    atomic_json,
    file_lock,
    group_alive,
    identity_alive,
    process_identity,
)
from venom_core.services.remote_training.paths import operator_path

from .adapters import list_adapters, resolve_adapter, verify_adapter_entry
from .calibration import validate_calibration
from .checkpoint_evaluation import (
    GENERATION_SEAL,
    RESULT_SEAL,
    inspect_steps,
    read_generation,
    review_step,
    sealed_step,
    step_directory,
    step_statuses,
    validate_steps,
    verify_baseline,
)
from .data_audit import AuditError, verify_data_audit
from .evidence import (
    historical_report,
    inspect_checkpoint,
    latest_checkpoint,
    review_data,
    sealed_report,
)
from .grounded_claims import UNCERTAIN
from .profiles import (
    Profile,
    check_inputs,
    digest,
    load_profile,
    read_json,
    recipe_for,
    resolve_input,
    rows,
    stable_hash,
)
from .quality import QualityStore
from .store import RunStore

_MANIFEST_FILENAME = "manifest.json"
_RESULT_SEAL_FILENAME = "result-seal.json"
_RESULT_FILENAME = "result.json"

REPO = Path(__file__).resolve().parents[3]
ACTIVE = frozenset({"queued", "running"})
RETRYABLE = frozenset({"failed", "stopped", "timed_out"})
PUBLIC = (
    "run_id",
    "profile_id",
    "profile_identity",
    "campaign_id",
    "status",
    "stage",
    "created_at",
    "updated_at",
    "attempt",
    "recipe",
    "checkpoint_step",
    "error",
    "elapsed_seconds",
    "report",
    "stop_requested",
)


def launch_worker(root: Path, run_id: str, attempt: int) -> dict:
    child = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "venom_core.services.training_experiments.worker",
            str(root),
            run_id,
            str(attempt),
        ],
        cwd=REPO,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    identity = process_identity(child.pid)
    if identity is None:
        raise RuntimeError("experiment_worker_start_unconfirmed")
    return identity


class ExperimentService:
    def __init__(
        self,
        root: Path,
        *,
        launcher: Callable[[Path, str, int], dict] = launch_worker,
    ) -> None:
        self.store = RunStore(root)
        self.root = self.store.root
        self.launcher = launcher

    def run_dir(self, run_id: str) -> Path:
        return self.store.directory(run_id)

    def run_lock(self, run_id: str):
        return file_lock(operator_path(self.run_dir(run_id) / ".state.lock"))

    def _calibration(self, profile_id: str, profile: Profile) -> dict | None:
        if profile.calibration_sha256 is None:
            return None
        path = self.root / "profiles" / f"{profile_id}.calibration.json"
        if digest(path) != profile.calibration_sha256:
            raise ValueError("experiment_calibration_changed")
        calibration = read_json(path)
        if digest(path) != profile.calibration_sha256:
            raise ValueError("experiment_calibration_changed")
        cases = (
            rows(resolve_input(self.root, profile.dev))
            if isinstance(calibration, dict) and calibration.get("judge") != "exact-v1"
            else None
        )
        validate_calibration(calibration, profile.dev_sha256, cases)
        return calibration

    def _validated(
        self, profile_id: str, recipe: dict | None
    ) -> tuple[Profile, dict, dict | None]:
        profile, identity = load_profile(self.root, profile_id)
        overrides = dict(recipe or {})
        has_adapter = "initial_adapter_id" in overrides
        adapter_id = overrides.pop("initial_adapter_id", None)
        parameters = recipe_for(profile, overrides)
        calibration = self._calibration(profile_id, profile)
        info = {
            "profile_id": profile_id,
            "identity": identity,
            "recipe": parameters,
            "automatic_review": calibration is not None,
            "workload": {
                "updates": parameters["steps"],
                "tokens": min(
                    parameters["steps"]
                    * parameters["max_tokens"]
                    * parameters["microbatch"]
                    * parameters["gradient_accumulation_steps"],
                    parameters.get("max_supervised_tokens") or sys.maxsize,
                ),
            },
        }
        if has_adapter:
            _, info["initial_adapter"] = resolve_adapter(
                self.root, adapter_id, parameters
            )
        return profile, info, calibration

    def data_audit(self, profile_id: str) -> dict | None:
        profile, _, _ = self._validated(profile_id, None)
        return self._audit_summary(profile_id, profile, recipe_for(profile, None))

    def _audit_summary(
        self, profile_id: str, profile: Profile, recipe: dict
    ) -> dict | None:
        try:
            return verify_data_audit(self.root, profile_id, profile, recipe)
        except AuditError as exc:
            return {"status": "blocked", "error": str(exc), **exc.summary}

    def adapters(self) -> list[dict]:
        return list_adapters(self.root)

    def profiles(self) -> list[dict]:
        result = []
        for path in sorted((self.root / "profiles").glob("*.json")):
            if "." in path.stem:
                continue
            try:
                profile, info, _ = self._validated(path.stem, None)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
            audit = self._audit_summary(path.stem, profile, info["recipe"])
            if audit is not None:
                info["data_audit"] = audit
            result.append(
                {
                    "id": path.stem,
                    "label": profile.label,
                    "model": profile.model,
                    "dataset": profile.dataset,
                    **info,
                }
            )
        return result

    def validate(self, profile_id: str, recipe: dict | None = None) -> dict:
        profile, info, _ = self._validated(profile_id, recipe)
        audit = verify_data_audit(self.root, profile_id, profile, info["recipe"])
        if audit is not None:
            info["data_audit"] = audit
        check_inputs(self.root, profile)
        return info

    def _manifest(self, run_id: str) -> dict:
        return read_json(self.run_dir(run_id) / _MANIFEST_FILENAME)

    def _checkpoint(self, run_id: str, *, resume: bool = False):
        return latest_checkpoint(self.run_dir(run_id) / "training", resume=resume)

    def _check_report(self, run_id: str) -> dict | None:
        directory = self.run_dir(run_id)
        seal_path = directory / _RESULT_SEAL_FILENAME
        if not seal_path.is_file():
            return None
        seal = read_json(seal_path)
        path = directory / _RESULT_FILENAME
        if digest(path) != seal["result_sha256"]:
            raise ValueError("experiment_result_changed")
        return read_json(path)

    @staticmethod
    def _orphaned(state: dict) -> bool:
        return state["status"] in ACTIVE and not identity_alive(state.get("supervisor"))

    @staticmethod
    def _child_alive(state: dict) -> bool:
        child = state.get("child")
        return bool(child and group_alive(child["process_group"]))

    def _external_review_fields(self, state: dict, status: str) -> dict:
        """Expose external dispositions alongside an outstanding native review."""
        if status != "awaiting_review":
            return {}
        run_id = state["run_id"]
        records, _ = QualityStore(self.root).list()
        links = [
            record
            for record in records
            if (record.get("reviewed_run") or {}).get("run_id") == run_id
            and record["outcome"] is not None
        ]
        if not links:
            return {}
        generation = self.run_dir(run_id) / f"evaluation-{state['attempt']}"
        try:
            seal = read_json(generation / GENERATION_SEAL)
            manifest = read_json(generation / _MANIFEST_FILENAME)
            manifest_sha256 = seal[_MANIFEST_FILENAME]
            files = ("blind.jsonl", "raw.jsonl", "unblind.json")
            if (
                any(digest(generation / name) != seal[name] for name in files)
                or digest(generation / _MANIFEST_FILENAME) != manifest_sha256
                or any(manifest["outputs"][name] != seal[name] for name in files)
            ):
                return {}
            model = manifest["models"][f"checkpoint-{state['checkpoint_step']}"]
            checkpoint_sha256 = model["adapter_model.safetensors"]
        except (OSError, ValueError, KeyError, TypeError):
            return {}
        matches = [
            record
            for record in links
            if record["reviewed_run"]["generation_manifest_sha256"] == manifest_sha256
            and record["reviewed_run"]["checkpoint_sha256"]
            == checkpoint_sha256
            == state.get("checkpoint_sha256")
        ]
        if len(matches) != 1:
            return {}
        record = matches[0]
        return {
            "external_review": {
                "record_id": f"history:{record['record_id']}",
                "outcome": record["outcome"],
            }
        }

    def _checkpoint_fields(self, state: dict, result: dict) -> None:
        run_id = state["run_id"]
        can_retry = result["status"] in RETRYABLE and not self._child_alive(state)
        checkpoint = (
            self._checkpoint(run_id) if result["status"] not in ACTIVE else None
        )
        result["checkpoint_step"] = (
            checkpoint[1]["step"] if checkpoint else state.get("checkpoint_step")
        )
        result["resources_active"] = self._child_alive(state) or (
            state["status"] in ACTIVE and identity_alive(state.get("supervisor"))
        )
        resume_checkpoint = self._checkpoint(run_id, resume=True) if can_retry else None
        result["resume_available"] = bool(
            resume_checkpoint
            and resume_checkpoint[1]["step"] < state["recipe"]["steps"]
        )
        result["evaluation_available"] = bool(can_retry and checkpoint)
        if can_retry and checkpoint is not None and "checkpoint_steps" in state:
            result["evaluation_available"] = (
                checkpoint[1]["step"] == state["recipe"]["steps"]
            )

    def _view(self, state: dict) -> dict:
        run_id = state["run_id"]
        result: dict[str, Any] = {key: state.get(key) for key in PUBLIC}
        for key in ("initial_adapter", "data_audit"):
            if key in state:
                result[key] = state[key]
        if self._orphaned(state):
            result.update(status="failed", error="experiment_supervisor_exited")
        committed = self._check_report(run_id)
        if committed is not None and not self._child_alive(state):
            result.update(status="succeeded", stage="done", error=None)
            result["report"] = {"summaries": committed["summaries"]}
        self._checkpoint_fields(state, result)
        operator_controls = state.get("campaign_id") is None
        result["actions"] = {
            "stop": operator_controls
            and result["status"] in ACTIVE | {"awaiting_review"},
            "resume": operator_controls and result["resume_available"],
            "evaluate": operator_controls and result["evaluation_available"],
            "review": result["status"] == "awaiting_review",
        }
        if "checkpoint_steps" in state:
            steps = state["checkpoint_steps"]
            directory = self.run_dir(run_id)
            result["checkpoint_steps"] = steps
            result["checkpoint_evaluations"] = step_statuses(
                directory, steps, result["status"]
            )
            if result["actions"]["review"]:
                result["review_checkpoint_step"] = review_step(directory, steps)
        result.update(self._external_review_fields(state, result["status"]))
        if state["status"] in ACTIVE:
            result["elapsed_seconds"] = state["elapsed_before"] + max(
                0, time.time() - state["attempt_started_at"]
            )
        return result

    def status(self, run_id: str) -> dict:
        # State publication is atomic. Read-only callers never create a lock or index.
        return self._view(self.store.read(run_id))

    def list_runs(self) -> list[dict]:
        return [self.status(run_id) for run_id in self.store.ids()]

    def _save(self, state: dict) -> None:
        state["updated_at"] = time.time()
        self.store.save(state)

    def _enqueue(
        self,
        state: dict,
        *,
        stage: str,
        mode: str,
        max_seconds: int | None,
    ) -> dict:
        run_id = state["run_id"]
        profile = Profile.model_validate(self._manifest(run_id)["profile"])
        limit = (
            profile.max_seconds
            if max_seconds is None
            else min(max_seconds, profile.max_seconds)
        )
        if limit < 1:
            raise ValueError("experiment_budget_exhausted")
        state.update(
            status="queued",
            stage=stage,
            mode=mode,
            attempt=state["attempt"] + 1,
            attempt_started_at=time.time(),
            elapsed_before=state["elapsed_seconds"],
            max_seconds=limit,
            stop_requested=False,
            supervisor=None,
            child=None,
            error=None,
        )
        self._save(state)
        try:
            state["supervisor"] = self.launcher(self.root, run_id, state["attempt"])
        except (OSError, RuntimeError):
            state.update(status="failed", error="experiment_worker_launch_failed")
        self._save(state)
        return self._view(state)

    @staticmethod
    def _select_calibration(calibration: dict | None, mode: str | None) -> dict | None:
        if mode == "manual":
            return None
        if mode == "automatic" and calibration is None:
            raise ValueError("experiment_evaluator_unqualified")
        if mode not in {None, "automatic"}:
            raise ValueError("experiment_review_mode_invalid")
        return calibration

    def start(
        self,
        profile_id: str,
        run_id: str,
        recipe: dict | None = None,
        *,
        max_seconds: int | None = None,
        campaign_id: str | None = None,
        expected_identity: str | None = None,
        review_mode: str | None = None,
        expected_initial_adapter: dict | None = None,
        checkpoint_steps: list[int] | None = None,
    ) -> dict:
        ensure_data_mutation_allowed("academy_experiment_start")
        profile, info, calibration = self._validated(profile_id, recipe)
        calibration = self._select_calibration(calibration, review_mode)
        if expected_identity is not None and expected_identity != info["identity"]:
            raise ValueError("experiment_profile_changed")
        initial_adapter = info.get("initial_adapter")
        if initial_adapter != expected_initial_adapter and campaign_id is not None:
            raise ValueError("experiment_initial_adapter_changed")
        audit = verify_data_audit(self.root, profile_id, profile, info["recipe"])
        directory = self.run_dir(run_id)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        manifest = {
            "schema_version": 1,
            "run_id": run_id,
            "campaign_id": campaign_id,
            "profile_id": profile_id,
            "profile_identity": info["identity"],
            "profile": profile.model_dump(
                exclude={"data_audit"} if profile.data_audit is None else set()
            ),
            "recipe": info["recipe"],
            "calibration": calibration,
        }
        if initial_adapter is not None:
            manifest["initial_adapter"] = initial_adapter
        if audit is not None:
            manifest["data_audit"] = audit
        if checkpoint_steps is not None:
            validate_steps(checkpoint_steps, info["recipe"])
            manifest["checkpoint_steps"] = checkpoint_steps
        return self._create_run(manifest, profile, directory, max_seconds)

    def _create_run(
        self, manifest: dict, profile: Profile, directory: Path, max_seconds: int | None
    ) -> dict:
        run_id = manifest["run_id"]
        with self.run_lock(run_id):
            if (directory / _MANIFEST_FILENAME).exists():
                if self._manifest(run_id) != manifest:
                    raise ValueError("experiment_run_identity_conflict")
                if (directory / "state.json").exists():
                    return self.status(run_id)
            check_inputs(self.root, profile)
            atomic_json(directory / _MANIFEST_FILENAME, manifest)
            atomic_json(directory / "recipe.json", manifest["recipe"])
            now = time.time()
            state = {
                "schema_version": 1,
                "run_id": run_id,
                "profile_id": manifest["profile_id"],
                "profile_identity": manifest["profile_identity"],
                "campaign_id": manifest["campaign_id"],
                "manifest_sha256": stable_hash(manifest),
                "recipe": manifest["recipe"],
                "created_at": now,
                "attempt": 0,
                "elapsed_seconds": 0.0,
            }
            for key in ("initial_adapter", "data_audit", "checkpoint_steps"):
                if key in manifest:
                    state[key] = manifest[key]
            return self._enqueue(
                state, stage="train", mode="control", max_seconds=max_seconds
            )

    def _retry(
        self,
        run_id: str,
        *,
        stage: str,
        mode: str,
        max_seconds: int | None,
        campaign_id: str | None,
    ) -> dict:
        ensure_data_mutation_allowed("academy_experiment_retry")
        with self.run_lock(run_id):
            state = self.store.read(run_id)
            self._require_run_owner(state, campaign_id)
            view = self._view(state)
            if view["status"] not in RETRYABLE or self._child_alive(state):
                raise ValueError("experiment_retry_not_allowed")
            checkpoint = self._checkpoint(run_id, resume=mode == "resume")
            if (
                checkpoint is None
                or not view[
                    "resume_available" if mode == "resume" else "evaluation_available"
                ]
            ):
                raise ValueError("experiment_checkpoint_unavailable")
            manifest = self._manifest(run_id)
            profile = Profile.model_validate(manifest["profile"])
            check_inputs(self.root, profile)
            if mode == "resume":
                self.verify_run_data_audit(manifest)
                if "initial_adapter" in manifest:
                    verify_adapter_entry(
                        self.root, manifest["initial_adapter"], manifest["recipe"]
                    )
            if self._orphaned(state):
                state["elapsed_seconds"] = view["elapsed_seconds"]
            return self._enqueue(state, stage=stage, mode=mode, max_seconds=max_seconds)

    def verify_run_data_audit(self, manifest: dict) -> None:
        profile = Profile.model_validate(manifest["profile"])
        current = verify_data_audit(
            self.root, manifest["profile_id"], profile, manifest["recipe"]
        )
        if current != manifest.get("data_audit"):
            raise AuditError("changed")

    @staticmethod
    def _require_run_owner(state: dict, campaign_id: str | None) -> None:
        if state.get("campaign_id") != campaign_id:
            raise ValueError("experiment_campaign_controls_run")

    def resume(
        self,
        run_id: str,
        *,
        max_seconds: int | None = None,
        campaign_id: str | None = None,
    ) -> dict:
        return self._retry(
            run_id,
            stage="train",
            mode="resume",
            max_seconds=max_seconds,
            campaign_id=campaign_id,
        )

    def evaluate(
        self,
        run_id: str,
        *,
        max_seconds: int | None = None,
        campaign_id: str | None = None,
    ) -> dict:
        return self._retry(
            run_id,
            stage="generate",
            mode="evaluate",
            max_seconds=max_seconds,
            campaign_id=campaign_id,
        )

    def stop(self, run_id: str, *, campaign_id: str | None = None) -> dict:
        ensure_data_mutation_allowed("academy_experiment_stop")
        with self.run_lock(run_id):
            state = self.store.read(run_id)
            self._require_run_owner(state, campaign_id)
            if state["status"] in ACTIVE:
                state["stop_requested"] = True
            elif state["status"] == "awaiting_review":
                state.update(status="stopped", error="experiment_review_stopped")
            self._save(state)
            return self._view(state)

    def free_storage_bytes(self, profile_id: str) -> int:
        profile, _ = load_profile(self.root, profile_id)
        paths = [self.root]
        if profile.backing_volume is not None:
            paths.append(resolve_input(self.root, profile.backing_volume))
        return min(shutil.disk_usage(path).free for path in paths)

    def logs(self, run_id: str) -> dict:
        state = self.store.read(run_id)
        path = operator_path(self.run_dir(run_id) / f"attempt-{state['attempt']}.log")
        if not path.is_file():
            return {"logs": ""}
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 65536))
            return {"logs": stream.read(65536).decode("utf-8", errors="replace")}

    def _review_inputs(
        self, state: dict, *, checkpoint_step: int | None = None
    ) -> tuple[Path, Path]:
        run_id = state["run_id"]
        profile = Profile.model_validate(self._manifest(run_id)["profile"])
        dev = resolve_input(self.root, profile.dev)
        directory = self.run_dir(run_id)
        if checkpoint_step is not None:
            generation = step_directory(directory, checkpoint_step)
            manifest, _ = read_generation(generation)
            if manifest["data_sha256"] != profile.dev_sha256:
                raise ValueError("experiment_evidence_changed")
        else:
            generation = directory / f"evaluation-{state['attempt']}"
        seal = read_json(generation / GENERATION_SEAL)
        if digest(dev) != profile.dev_sha256 or any(
            digest(generation / name) != seal[name]
            for name in ("blind.jsonl", "unblind.json")
        ):
            raise ValueError("experiment_evidence_changed")
        return generation, dev

    def review(self, run_id: str) -> dict:
        state = self.store.read(run_id)
        if state["status"] != "awaiting_review":
            raise ValueError("experiment_review_not_available")
        steps = state.get("checkpoint_steps")
        if steps is None:
            return review_data(*self._review_inputs(state))
        step = review_step(self.run_dir(run_id), steps)
        return {
            "checkpoint_step": step,
            **review_data(*self._review_inputs(state, checkpoint_step=step)),
        }

    def _reviewed_checkpoint(
        self, state: dict, generation: Path, checkpoint_step: int | None
    ) -> dict:
        directory = self.run_dir(state["run_id"])
        training = directory / "training"
        if checkpoint_step is None:
            checkpoint = inspect_checkpoint(
                training / f"checkpoint-{state['checkpoint_step']}"
            )
            if checkpoint["sha256"] != state["checkpoint_sha256"]:
                raise ValueError("experiment_checkpoint_changed")
            return checkpoint

        tag = f"checkpoint-{checkpoint_step}"
        inputs = read_json(directory / "checkpoint-inputs.json")[tag]
        manifest, _ = read_generation(generation)
        if (
            manifest["models"][tag] != inputs
            or inspect_steps(training, [checkpoint_step])[tag] != inputs
        ):
            raise ValueError("experiment_checkpoint_changed")
        return inspect_checkpoint(training / tag)

    def _commit(
        self,
        state: dict,
        judgments: list[dict[str, Any]],
        *,
        checkpoint_step: int | None = None,
    ) -> None:
        run_id = state["run_id"]
        directory = self.run_dir(run_id)
        generation, dev = self._review_inputs(state, checkpoint_step=checkpoint_step)
        checkpoint = self._reviewed_checkpoint(state, generation, checkpoint_step)
        bundle = review_data(generation, dev)
        aggregate(bundle["cases"], bundle["answers"], judgments)
        if checkpoint_step is not None:
            verify_baseline(
                directory, state["checkpoint_steps"], checkpoint_step, judgments
            )
        verdict_file = generation / "judgments.json"
        if verdict_file.exists():
            if read_json(verdict_file) != judgments:
                raise ValueError("experiment_judgments_sealed")
        else:
            atomic_json(verdict_file, judgments)
        result = sealed_report(generation, dev, judgments, checkpoint)
        result.update(
            run_id=run_id,
            profile_identity=state["profile_identity"],
            manifest_sha256=state["manifest_sha256"],
            dev_sha256=digest(dev),
            judgment_sha256=digest(verdict_file),
            generation_sha256=digest(generation / GENERATION_SEAL),
        )
        provenance = {"initial_adapter", "data_audit"} & state.keys()
        manifest = self._manifest(run_id)
        if stable_hash(manifest) != state["manifest_sha256"]:
            raise ValueError("experiment_manifest_changed")
        if provenance:
            result.update({key: manifest[key] for key in provenance})
        judge = (manifest.get("calibration") or {}).get("judge", "exact-v1")
        if judge != "exact-v1":
            result["calibration_judge"] = judge
            result["unverifiable_answers"] = sum(
                grade["reason"] == UNCERTAIN for grade in judgments
            )
        if checkpoint_step is None:
            self._publish_result(directory, result)
            self._finish_review(state)
        else:
            self._publish_checkpoint_result(generation, result)
            self._finish_checkpoint_review(state)

    def _publish_checkpoint_result(self, generation: Path, result: dict) -> None:
        if (generation / RESULT_SEAL).is_file():
            existing, _ = sealed_step(generation)
            if existing != result:
                raise ValueError("experiment_result_changed")
            return
        self._publish_result(generation, result)

    @staticmethod
    def _publish_result(directory: Path, result: dict) -> None:
        atomic_json(directory / _RESULT_FILENAME, result)
        atomic_json(
            directory / _RESULT_SEAL_FILENAME,
            {"result_sha256": digest(directory / _RESULT_FILENAME)},
        )

    def _finish_review(self, state: dict) -> None:
        state.update(status="succeeded", stage="done", error=None)
        self._save(state)

    def _finish_checkpoint_review(self, state: dict) -> None:
        directory = self.run_dir(state["run_id"])
        steps = state["checkpoint_steps"]
        statuses = step_statuses(directory, steps, state["status"])
        if any(item["status"] != "succeeded" for item in statuses):
            return
        results = [sealed_step(step_directory(directory, step))[0] for step in steps]
        anchor = results[-1]
        self._publish_result(
            directory,
            {
                **anchor,
                "checkpoint_evaluations": statuses,
                "artifacts": [item["artifacts"][0] for item in results],
            },
        )
        self._finish_review(state)

    def submit(
        self, run_id: str, judgments: list[dict], *, checkpoint_step: int | None = None
    ) -> dict:
        ensure_data_mutation_allowed("academy_experiment_submit")
        with self.run_lock(run_id):
            state = self.store.read(run_id)
            steps = state.get("checkpoint_steps")
            committed = self._check_report(run_id)
            if steps is not None:
                if committed is not None or checkpoint_step != review_step(
                    self.run_dir(run_id), steps
                ):
                    raise ValueError("experiment_checkpoint_review_changed")
            elif checkpoint_step is not None:
                raise ValueError("experiment_checkpoint_review_changed")
            elif committed is not None:
                return self._view(state)
            if state["status"] != "awaiting_review":
                raise ValueError("experiment_review_not_available")
            self._commit(state, judgments, checkpoint_step=checkpoint_step)
            return self._view(state)

    def import_results(self, run_id: str, source: Path) -> dict:
        ensure_data_mutation_allowed("academy_experiment_import")
        fingerprint = digest(source)
        result = historical_report(read_json(source), fingerprint)
        if digest(source) != fingerprint:
            raise ValueError("experiment_historical_source_changed")
        directory = self.run_dir(run_id)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.run_lock(run_id):
            if (directory / _MANIFEST_FILENAME).exists():
                raise ValueError("experiment_run_identity_conflict")
            existing = self._check_report(run_id)
            if existing is not None and existing.get("source_sha256") != fingerprint:
                raise ValueError("experiment_run_identity_conflict")
            if existing is None:
                atomic_json(directory / _RESULT_FILENAME, {**result, "run_id": run_id})
                atomic_json(
                    directory / _RESULT_SEAL_FILENAME,
                    {"result_sha256": digest(directory / _RESULT_FILENAME)},
                )
            if not (directory / "state.json").exists():
                now = time.time()
                self._save(
                    {
                        "schema_version": 1,
                        "run_id": run_id,
                        "profile_id": "historical",
                        "profile_identity": fingerprint,
                        "status": "succeeded",
                        "stage": "done",
                        "created_at": now,
                        "attempt": 0,
                        "recipe": {},
                        "elapsed_seconds": 0.0,
                        "checkpoint_step": result["checkpoint"]["step"],
                    }
                )
            return self.status(run_id)

    def report(self, run_id: str) -> dict:
        result = self._check_report(run_id)
        if result is None:
            raise FileNotFoundError("experiment_result_missing")
        if result.get("historical"):
            return result
        self._add_artifact_availability(run_id, result["artifacts"])
        return result

    def checkpoint_report(self, run_id: str, step: int) -> tuple[dict, str]:
        state = self.store.read(run_id)
        if step not in state.get("checkpoint_steps", ()):
            raise ValueError("experiment_checkpoint_invalid")
        result, digest_value = sealed_step(step_directory(self.run_dir(run_id), step))
        self._add_artifact_availability(run_id, result["artifacts"])
        return result, digest_value

    def _add_artifact_availability(self, run_id: str, artifacts: list[dict]) -> None:
        for artifact in artifacts:
            checkpoint = (
                self.run_dir(run_id) / "training" / f"checkpoint-{artifact['step']}"
            )
            try:
                artifact["available"] = (
                    inspect_checkpoint(checkpoint)["sha256"] == artifact["sha256"]
                )
            except (OSError, ValueError, KeyError, TypeError):
                artifact["available"] = False
