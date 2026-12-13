"""Publish 0A receipts from complete, calibrated semantic evaluation evidence."""

from collections.abc import Callable
from pathlib import Path

from scripts.academy.omni_pl_chat_data import read_jsonl

from . import quality_native, semantic_judge_dispatch
from .checkpoint_evaluation import read_generation
from .conversation_blind import (
    _apply_review_evidence,
    _blind_turn,
    _case_index,
    _find_adapter,
    verify_development_generations,
)
from .conversation_review import _validate_panel, payload_sha, register_review
from .evidence import review_data
from .grounded_claims import UNCERTAIN
from .profiles import digest, load_profile, read_json, resolve_input, stable_hash

_UNBLIND = "unblind.json"
_IDENTITY_FIELDS = ("model", "weights_sha256", "config_sha256", "snapshot_sha256")


def require_semantic_calibration(calibration: dict) -> None:
    if not semantic_judge_dispatch.is_semantic(calibration):
        raise ValueError("conversation_review_semantic_calibration_required")
    semantic_judge_dispatch.qualification(calibration)


def _automatic_cases(cases: list[dict]) -> None:
    if any(case.get("operator_criteria") for case in cases):
        raise ValueError("conversation_review_automatic_operator_required")


def freeze_development(experiments, plan: dict) -> None:
    root = experiments.root
    review = plan["conversation_review"]
    auto = review["automatic"]
    profile = _qualified_profile(root, plan)
    dataset = resolve_input(root, profile.dev)
    if digest(dataset) != profile.dev_sha256:
        raise ValueError("conversation_review_dataset_binding_invalid")
    panel = read_json(resolve_input(root, auto["dev_panel"]))
    if payload_sha(panel) != review["panel_sha256"]:
        raise ValueError("conversation_review_panel_binding_invalid")
    cases = read_jsonl(dataset)
    _validate_panel("dev", panel)
    _case_index(cases, panel)
    _automatic_cases(cases)
    parent = resolve_input(root, auto["parent_generation"])
    _, seal = read_generation(parent)
    reference = quality_native.get_record(
        experiments, plan["quality_policy"]["parent_reference_record_id"]
    )
    if stable_hash(seal) != reference["source"]["sha256"]:
        raise ValueError("conversation_review_parent_generation_unbound")
    judgments_file = resolve_input(root, auto["parent_judgments"])
    judgments_sha256 = digest(judgments_file)
    grades = quality_native._verified_json(judgments_file, judgments_sha256)
    if stable_hash(grades) != reference["source"].get("judgments_sha256"):
        raise ValueError("conversation_review_parent_judgments_unbound")
    auto["parent_judgments_sha256"] = judgments_sha256


def validate_final_data(data: Path, calibration: dict) -> None:
    require_semantic_calibration(calibration)
    cases = read_jsonl(data)
    panel = final_panel(cases)
    _validate_panel("final", panel)
    _case_index(cases, panel)
    _automatic_cases(cases)


def _qualified_profile(root: Path, plan: dict):
    profile, identity = load_profile(root, plan["profile_id"])
    if identity != plan["profile_identity"]:
        raise ValueError("campaign_profile_changed")
    calibration_file = root / "profiles" / f"{plan['profile_id']}.calibration.json"
    if digest(calibration_file) != profile.calibration_sha256:
        raise ValueError("campaign_profile_changed")
    require_semantic_calibration(read_json(calibration_file))
    return profile


def _answers(bundle: dict) -> dict:
    return {row["case"]["record_id"]: row["answers"] for row in bundle["answers"]}


def _answer_verdict(case: dict, label: str, answer: dict, grade: dict) -> dict:
    if case.get("operator_criteria"):
        raise ValueError("conversation_review_automatic_operator_required")
    cutoff = answer.get("error") is None and answer.get("finish") == "length"
    if grade["reason"] == UNCERTAIN and not cutoff:
        raise ValueError("conversation_review_automatic_unresolved")
    complete = answer.get("error") is None and answer.get("finish") == "stop"
    valid = complete and grade["polish_ok"] and grade["natural_ok"]
    expected = {item["id"] for item in case["criteria"]}
    if (
        grade["criteria"].keys() != expected
        or type(grade["critical_error"]) is not bool
    ):
        raise ValueError("conversation_review_automatic_grade_invalid")
    verdict = {
        "criteria": {
            key: value if valid else False for key, value in grade["criteria"].items()
        },
        "critical": grade["critical_error"],
    }
    if complete:
        row = _blind_turn(case, list(expected), {label: answer}, allow_cutoff=False)
        verdict = _apply_review_evidence(
            verdict, row["criteria"], row["answers"][label]
        )
    return verdict


def aggregate_arm(
    panel: dict, bundle: dict, tags: dict, grades: list, tag: str
) -> dict:
    cases = bundle["cases"]
    index = _case_index(cases, panel)
    by_id = {case["record_id"]: case for case in cases}
    answers = _answers(bundle)
    decided = {(grade["record_id"], grade["label"]): grade for grade in grades}
    if len(decided) != len(grades):
        raise ValueError("conversation_review_automatic_duplicate_grade")
    arm: dict = {}
    for (conversation, turn), record in index.items():
        labels = [label for label, variant in tags[record].items() if variant == tag]
        if len(labels) != 1:
            raise ValueError("conversation_review_generation_adapter_mismatch")
        label = labels[0]
        grade = decided[record, label]
        answer = answers[record][label]
        case = by_id[record]
        arm.setdefault(conversation, {})[turn] = _answer_verdict(
            case, label, answer, grade
        )
    return arm


def _write_receipt(
    root: Path,
    review_id: str,
    mode: str,
    binding: dict,
    panel: dict,
    p13: dict,
    candidate: dict,
    evidence: dict,
    *,
    judge: str | None,
    check: Callable[[], float] | None = None,
) -> dict:
    remote = bool(judge and judge.startswith("semantic-openrouter-"))
    return register_review(
        root,
        review_id,
        mode=mode,
        panel=panel,
        p13=p13,
        candidate=candidate,
        binding=binding,
        p13_identity=binding["p13_identity"],
        candidate_identity=binding["candidate_identity"],
        reviewer_id="academy-openrouter-semantic"
        if remote
        else "academy-local-semantic",
        reviewer_note=(
            "Complete OpenRouter calibrated judgments for paired native generations."
            if remote
            else "Complete local calibrated judgments for paired native generations."
        ),
        blind_review_sha256=stable_hash(evidence),
        check=check,
    )


def publish_dev(service, state: dict, pending: dict) -> dict:
    plan = state["plan"]
    auto = plan["conversation_review"]["automatic"]
    root = service.experiments.root
    profile = _qualified_profile(root, plan)
    calibration_file = root / "profiles" / f"{plan['profile_id']}.calibration.json"
    calibration = quality_native._verified_json(
        calibration_file, profile.calibration_sha256
    )
    binding = pending["conversation_review_binding"]
    panel = read_json(resolve_input(root, auto["dev_panel"]))
    parent = resolve_input(root, auto["parent_generation"])
    parent_grades = resolve_input(root, auto["parent_judgments"])
    if digest(parent_grades) != auto["parent_judgments_sha256"]:
        raise ValueError("conversation_review_automatic_judgments_changed")
    candidate = (
        service.experiments.run_dir(binding["run_id"])
        / "checkpoint-evaluations"
        / str(binding["step"])
    )
    dataset = resolve_input(root, profile.dev)
    verify_development_generations(pending, panel, dataset, parent, candidate)
    report = quality_native._verified_json(
        candidate / "result.json", binding["checkpoint_result_sha256"]
    )
    scored = quality_native._verified_json(
        candidate / "judgments.json", report["judgment_sha256"]
    )
    parent_bundle, candidate_bundle = (
        review_data(parent, dataset),
        review_data(candidate, dataset),
    )
    parent_decisions = quality_native._parent_judgments(
        calibration, parent_bundle, parent_grades
    )
    candidate_decisions = quality_native._parent_judgments(
        calibration, candidate_bundle, candidate / "judgments.json", allow_cutoff=True
    )
    if (
        scored != candidate_decisions
        or digest(parent_grades) != auto["parent_judgments_sha256"]
    ):
        raise ValueError("conversation_review_automatic_judgments_changed")
    parent_mapping = read_json(parent / _UNBLIND)
    candidate_mapping = read_json(candidate / _UNBLIND)
    parent_tag = _find_adapter(
        read_json(parent / "manifest.json"), binding["p13_identity"]
    )
    candidate_tag = f"checkpoint-{binding['step']}"
    return _write_receipt(
        service.directory(state["campaign_id"]),
        pending["conversation_review_id"],
        "dev",
        binding,
        panel,
        aggregate_arm(
            panel, parent_bundle, parent_mapping, parent_decisions, parent_tag
        ),
        aggregate_arm(
            panel, candidate_bundle, candidate_mapping, scored, candidate_tag
        ),
        {
            "parent": stable_hash(parent_decisions),
            "candidate": report["judgment_sha256"],
        },
        judge=calibration["judge"],
    )


def final_panel(cases: list[dict]) -> dict:
    panel: dict = {}
    for case in cases:
        dialogue = case["dialogue"]
        conversation = panel.setdefault(
            dialogue["id"], {"group": case["review_group"], "turns": {}}
        )
        turn = f"T{dialogue['turn_index']:02}"
        if turn in conversation["turns"]:
            raise ValueError("conversation_review_panel_mapping_invalid")
        conversation["turns"][turn] = [
            criterion["id"] for criterion in case["criteria"]
        ]
    return panel


def publish_final(
    root: Path,
    review_id: str,
    binding: dict,
    adapter: dict,
    generation: Path,
    bundle: dict,
    grades: list,
    parent_tag: str,
    *,
    judge: str | None = None,
    check: Callable[[], float] | None = None,
) -> dict:
    panel = final_panel(bundle["cases"])
    mapping = read_json(generation / _UNBLIND)
    parent = binding["parent"]["entry"]
    review_binding = {
        "qualification": binding,
        "p13_identity": {key: parent[key] for key in _IDENTITY_FIELDS},
        "candidate_identity": {key: adapter[key] for key in _IDENTITY_FIELDS},
    }
    return _write_receipt(
        root,
        review_id,
        "final",
        review_binding,
        panel,
        aggregate_arm(panel, bundle, mapping, grades, parent_tag),
        aggregate_arm(panel, bundle, mapping, grades, f"checkpoint-{binding['step']}"),
        {
            "generation": digest(generation / "generation-seal.json"),
            "judgments": stable_hash(grades),
        },
        judge=judge,
        check=check,
    )
