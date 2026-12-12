"""Build quality records from Academy's sealed evidence without loading weights."""

from __future__ import annotations

import hashlib
import json
from importlib.metadata import distributions
from pathlib import Path
from typing import Any

from scripts.academy.omni_pl_chat_data import MAX_DEV_TASK_LENGTH
from scripts.academy.omni_pl_chat_masks import SNAPSHOT_PIN
from venom_core.services.remote_training.paths import operator_path

from . import semantic_judge_dispatch
from .adapters import resolve_adapter
from .calibration import scorer_protocol, validate_calibration
from .checkpoint_evaluation import (
    BLIND_MAPPING,
    read_generation,
    step_directory,
    verify_generation_pair,
)
from .evidence import ADAPTER_FILES, calibrated_judgments, review_data, sealed_report
from .grounded_claims import UNCERTAIN
from .profiles import (
    MAX_JSON_BYTES,
    digest,
    load_profile,
    parse_rows,
    read_json,
    recipe_for,
    resolve_input,
    stable_hash,
)
from .quality import QualityStore, quality_record_view
from .quality_schema import QualityRecord

HISTORY_PREFIX = "history:"
_ENGINE_PACKAGES = ("torch", "transformers", "peft")
_DEFAULT_LOSS = "trainer_default"
_MANIFEST_NAME = "manifest.json"
_PROTOCOL_FIELDS = (
    "revision",
    "max_prompt_tokens",
    "max_new_tokens",
    "seed",
    "engine",
    "template",
    "generation_mode",
    "do_sample",
    "enable_thinking",
)


def _verified_bytes(path: Path, expected: str) -> bytes:
    with operator_path(path).open("rb") as stream:
        payload = stream.read(MAX_JSON_BYTES + 1)
    if len(payload) > MAX_JSON_BYTES or hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError("experiment_quality_evidence_changed")
    return payload


def _verified_json(path: Path, expected: str) -> Any:
    return json.loads(_verified_bytes(path, expected))


def _dev_categories(path: Path, expected: str) -> dict[str, str]:
    items = (
        json.loads(line)
        for line in _verified_bytes(path, expected).splitlines()
        if line.strip()
    )
    categories = {}
    for case in items:
        record_id = case["record_id"]
        if case["split"] != "dev" or record_id in categories:
            raise ValueError("experiment_quality_dev_invalid")
        task = case["task"]
        if (
            not isinstance(task, str)
            or len(task) > MAX_DEV_TASK_LENGTH
            or not task.strip()
            or task == "total"
        ):
            raise ValueError("experiment_quality_dev_invalid")
        categories[record_id] = task
    if not categories:
        raise ValueError("experiment_quality_dev_invalid")
    return categories


def _profile_runtime(venv: Path) -> dict:
    sites = [str(path) for path in venv.glob("lib/python*/site-packages")]
    engine = {}
    for name in _ENGINE_PACKAGES:
        candidates = list(distributions(name=name, path=sites))
        if len(candidates) != 1 or not candidates[0].version:
            raise ValueError("campaign_quality_runtime_unverified")
        engine[name] = candidates[0].version
    return {"evaluation_engine": engine, "loss": _DEFAULT_LOSS}


def profile_context(
    experiments: Any,
    profile_id: str,
    review_mode: str,
    *,
    include_runtime: bool = False,
) -> dict:
    profile, _ = load_profile(experiments.root, profile_id)
    categories = _dev_categories(
        resolve_input(experiments.root, profile.dev), profile.dev_sha256
    )
    context = {
        "identity": {
            "model": profile.model,
            "base_sha256": digest(SNAPSHOT_PIN),
            "dataset_sha256": profile.dev_sha256,
        },
        "case_categories": categories,
        "review_mode": review_mode,
        "train_sha256": profile.train_sha256,
    }
    if include_runtime:
        context["runtime"] = _profile_runtime(
            resolve_input(experiments.root, profile.training_venv)
        )
    return context


def evaluation_identity(
    generation: dict, calibration_sha256: str | None, *, calibration: dict | None = None
) -> dict:
    """Bind the scorer and actual inference protocol, including library versions."""
    return {
        "model": generation["model_repo"],
        "base_sha256": generation["snapshot_manifest_sha256"],
        "dataset_sha256": generation["data_sha256"],
        "protocol_sha256": stable_hash(
            {
                "scorer": scorer_protocol(calibration),
                "calibration_sha256": calibration_sha256,
                **{key: generation[key] for key in _PROTOCOL_FIELDS},
                **(
                    {"dialogue_protocol": generation["dialogue_protocol"]}
                    if "dialogue_protocol" in generation
                    else {}
                ),
            }
        ),
    }


def evaluated_cases(
    report: dict,
    categories: dict[str, str],
    grades: list[dict],
    mapping: dict,
) -> dict:
    checkpoint = f"checkpoint-{report['checkpoint']['step']}"
    critical = {}
    for grade in grades:
        record_id = grade["record_id"]
        variant = mapping[record_id][grade["label"]]
        critical[record_id, variant] = grade["critical_error"]
    verdicts = report["verdicts"]
    if any(set(verdicts[role]) != set(categories) for role in ("base", "candidate")):
        raise ValueError("experiment_quality_coverage_invalid")
    return {
        case_id: {
            "category": category,
            "base": {
                "usable": verdicts["base"][case_id]["usable"] == 1,
                **(
                    {"passed": verdicts["base"][case_id]["passed"] == 1}
                    if "passed" in verdicts["base"][case_id]
                    else {}
                ),
                "critical": critical[case_id, "base"],
            },
            "candidate": {
                "usable": verdicts["candidate"][case_id]["usable"] == 1,
                **(
                    {"passed": verdicts["candidate"][case_id]["passed"] == 1}
                    if "passed" in verdicts["candidate"][case_id]
                    else {}
                ),
                "critical": critical[case_id, checkpoint],
            },
        }
        for case_id, category in categories.items()
    }


def _verified_native_result(
    directory: Path, state: dict, run_id: str, checkpoint_step: int | None
) -> tuple[Path, dict, str]:
    if checkpoint_step is None:
        generation = directory / f"evaluation-{state['attempt']}"
        result_dir = directory
    else:
        if checkpoint_step not in state.get("checkpoint_steps", ()):
            raise ValueError("experiment_checkpoint_invalid")
        generation = step_directory(directory, checkpoint_step)
        result_dir = generation
    result_sha = read_json(result_dir / "result-seal.json")["result_sha256"]
    report = _verified_json(result_dir / "result.json", result_sha)
    if checkpoint_step is None and "checkpoint_evaluations" in report:
        raise ValueError("experiment_checkpoint_step_required")
    if report["run_id"] != run_id or report.get("historical"):
        raise ValueError("experiment_quality_result_incomplete")
    if checkpoint_step is not None and report["checkpoint"]["step"] != checkpoint_step:
        raise ValueError("experiment_quality_result_incomplete")
    return generation, report, result_sha


def native_record(
    experiments: Any, run_id: str, checkpoint_step: int | None = None
) -> dict:
    """Read a completed native run using its result seal and bound inputs."""
    directory = experiments.run_dir(run_id)
    state = read_json(directory / "state.json")
    if experiments._child_alive(state):
        raise ValueError("experiment_quality_result_incomplete")
    generation, report, result_sha = _verified_native_result(
        directory, state, run_id, checkpoint_step
    )
    manifest = read_json(directory / _MANIFEST_NAME)
    if stable_hash(manifest) != report["manifest_sha256"]:
        raise ValueError("experiment_quality_evidence_changed")
    profile = manifest["profile"]
    seal = _verified_json(
        generation / "generation-seal.json", report["generation_sha256"]
    )
    generated = _verified_json(generation / _MANIFEST_NAME, seal[_MANIFEST_NAME])
    mapping = _verified_json(generation / "unblind.json", seal["unblind.json"])
    for name in ("blind.jsonl", "raw.jsonl"):
        if digest(generation / name) != seal[name]:
            raise ValueError("experiment_quality_evidence_changed")
    grades = _verified_json(generation / "judgments.json", report["judgment_sha256"])
    categories = _dev_categories(
        resolve_input(experiments.root, profile["dev"]), report["dev_sha256"]
    )
    calibration = (
        profile["calibration_sha256"] if manifest["calibration"] is not None else None
    )
    identity = evaluation_identity(
        generated, calibration, calibration=manifest["calibration"]
    )
    if (
        identity["dataset_sha256"] != profile["dev_sha256"]
        or identity["model"] != profile["model"]
    ):
        raise ValueError("experiment_quality_evidence_changed")
    record = QualityRecord.model_validate(
        {
            "record_id": run_id,
            "split": "dev",
            "identity": identity,
            "source": {
                "identity": run_id
                if checkpoint_step is None
                else f"checkpoint:{run_id}:{checkpoint_step}",
                "sha256": result_sha,
                "kind": "academy",
            },
            "cases": evaluated_cases(report, categories, grades, mapping),
            "candidate_sha256": report["checkpoint"].get("sha256"),
            "train_sha256": profile["train_sha256"],
            "recipe": manifest["recipe"],
            "runtime": {
                "evaluation_engine": generated["engine"],
                "loss": _DEFAULT_LOSS,
            },
        }
    )
    return quality_record_view(record)


def frozen_evaluation_identity(
    experiments: Any, profile_id: str, review_mode: str
) -> dict:
    """Compute the same identity using the installed training runtime before planning."""
    from scripts.academy.omni_pl_chat_evaluate import (
        GENERATION_SEED,
        MAX_NEW_TOKENS,
        MAX_PROMPT_TOKENS,
    )

    profile, _ = load_profile(experiments.root, profile_id)
    runtime = _profile_runtime(resolve_input(experiments.root, profile.training_venv))
    pin = read_json(SNAPSHOT_PIN)
    calibration_sha = profile.calibration_sha256 if review_mode == "automatic" else None
    calibration = (
        _verified_json(
            experiments.root / "profiles" / f"{profile_id}.calibration.json",
            calibration_sha,
        )
        if calibration_sha is not None
        else None
    )
    return evaluation_identity(
        {
            "model_repo": profile.model,
            "snapshot_manifest_sha256": digest(SNAPSHOT_PIN),
            "data_sha256": profile.dev_sha256,
            "revision": pin["revision"],
            "max_prompt_tokens": MAX_PROMPT_TOKENS,
            "max_new_tokens": MAX_NEW_TOKENS,
            "seed": GENERATION_SEED,
            "engine": runtime["evaluation_engine"],
            "template": "vendor",
            "generation_mode": "text",
            "dialogue_protocol": "own-history-v1",
            "do_sample": False,
            "enable_thinking": False,
        },
        calibration_sha,
        calibration=calibration,
    )


def _parent_judgments(
    calibration: dict,
    bundle: dict,
    judgments_path: Path | None,
    *,
    allow_cutoff: bool = False,
) -> list[dict]:
    if not semantic_judge_dispatch.is_semantic(calibration):
        if judgments_path is not None:
            raise ValueError("campaign_parent_exact_judgments_unexpected")
        return calibrated_judgments(calibration, bundle)
    if judgments_path is None:
        raise ValueError("campaign_parent_semantic_judgments_required")
    judgments = _verified_json(judgments_path, digest(judgments_path))
    if not isinstance(judgments, list):
        raise ValueError("campaign_parent_semantic_judgments_invalid")
    grades = {(grade["record_id"], grade["label"]): grade for grade in judgments}
    expected = {
        (row["case"]["record_id"], label)
        for row in bundle["answers"]
        for label in row["answers"]
    }
    if len(grades) != len(judgments) or grades.keys() != expected:
        raise ValueError("campaign_parent_semantic_judgments_invalid")
    pin = semantic_judge_dispatch.qualification(calibration)
    for row in bundle["answers"]:
        case = row["case"]
        case_id = case["record_id"]
        for label, answer in row["answers"].items():
            grade = grades[case_id, label]
            semantic_judge_dispatch.verify_review_receipt(
                pin, calibration["cases"][case_id], case, answer, grade
            )
            cutoff = answer.get("error") is None and answer.get("finish") == "length"
            if grade["reason"] == UNCERTAIN and not (allow_cutoff and cutoff):
                raise ValueError("campaign_parent_semantic_judgments_incomplete")
    return judgments


def register_parent_reference(
    experiments: Any,
    profile_id: str,
    adapter_id: str,
    generation: Path,
    checkpoint_step: int,
    record_id: str,
    *,
    judgments_path: Path | None = None,
) -> dict:
    """Register a sealed parent evaluation without rerunning inference."""
    if type(checkpoint_step) is not int or not 1 <= checkpoint_step <= 10000:
        raise ValueError("experiment_checkpoint_invalid")
    profile, _ = load_profile(experiments.root, profile_id)
    calibration_sha = profile.calibration_sha256
    if calibration_sha is None:
        raise ValueError("campaign_parent_exact_calibration_required")
    calibration = _verified_json(
        experiments.root / "profiles" / f"{profile_id}.calibration.json",
        calibration_sha,
    )
    _, adapter = resolve_adapter(
        experiments.root, adapter_id, recipe_for(profile, None)
    )
    dev = resolve_input(experiments.root, profile.dev)
    cases = parse_rows(_verified_bytes(dev, profile.dev_sha256).decode("utf-8"))
    validate_calibration(calibration, profile.dev_sha256, cases)
    categories = _dev_categories(dev, profile.dev_sha256)
    hashes = dict(
        zip(
            ADAPTER_FILES,
            (adapter["config_sha256"], adapter["weights_sha256"]),
            strict=True,
        )
    )
    tag = f"checkpoint-{checkpoint_step}"
    generated, seal = verify_generation_pair(
        generation, cases, {"base": {"base": True}, tag: hashes}
    )
    identity = evaluation_identity(generated, calibration_sha, calibration=calibration)
    if identity != frozen_evaluation_identity(experiments, profile_id, "automatic"):
        raise ValueError("campaign_quality_identity_changed")
    bundle = review_data(generation, dev)
    grades = _parent_judgments(calibration, bundle, judgments_path)
    report = sealed_report(
        generation,
        dev,
        grades,
        {"step": checkpoint_step, "sha256": adapter["weights_sha256"]},
        include_critical_case_ids=True,
    )
    mapping = read_json(generation / BLIND_MAPPING)
    if (
        read_generation(generation) != (generated, seal)
        or digest(dev) != profile.dev_sha256
    ):
        raise ValueError("experiment_quality_evidence_changed")
    return QualityStore(experiments.root).import_record(
        {
            "record_id": record_id,
            "split": "dev",
            "identity": identity,
            "source": {
                "identity": f"parent:{adapter_id}:{checkpoint_step}",
                "sha256": stable_hash(seal),
                "kind": "academy",
                "judgments_sha256": stable_hash(grades) if judgments_path else None,
            },
            "cases": evaluated_cases(report, categories, grades, mapping),
            "candidate_sha256": adapter["weights_sha256"],
            "candidate_config_sha256": adapter["config_sha256"],
        }
    )


def get_record(experiments: Any, record_id: str) -> dict:
    if record_id.startswith(HISTORY_PREFIX):
        return QualityStore(experiments.root).get(
            record_id.removeprefix(HISTORY_PREFIX)
        )
    if record_id.startswith("checkpoint:"):
        _, run_id, step = record_id.split(":")
        return native_record(experiments, run_id, int(step))
    return native_record(experiments, record_id)
