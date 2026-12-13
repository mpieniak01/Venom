"""Validate saved calibration of the exact blinded Gemma reviewer."""

from __future__ import annotations

import hashlib
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from scripts.academy import gemma_conversation_compare as compare
from scripts.academy import gemma_remote_review as reviewer
from scripts.academy.gemma_conversation_compare import fingerprint, read
from venom_core.services.remote_training.paths import operator_path

_SHA = re.compile(r"[0-9a-f]{64}")
_EVIDENCE_FIELDS = {
    "panel_sha256",
    "rubric_sha256",
    "reviewer_sha256",
    "case_families",
    "reference",
    "review",
    "review_proof",
}
_PROOF_FIELDS = {
    "bundle_id",
    "review_sha256",
    "rubric_sha256",
    "reviewer_sha256",
    "manifest_sha256",
    "receipts_sha256",
    "family_map_sha256",
    "independent_review_sha256",
    "cost_usd",
}


def is_sha(value: object) -> bool:
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def reviewer_sha256() -> str:
    return fingerprint(
        {
            "model": reviewer.MODEL,
            "provider": reviewer.PROVIDER,
            "route": reviewer.ROUTE,
            "prompt": reviewer.PROMPT,
            "schema": reviewer.Review.model_json_schema(),
            "max_completion_tokens": reviewer.TOKENS,
        }
    )


def _usd(value: object) -> Decimal:
    try:
        result = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError("review_cost_invalid") from error
    if not result.is_finite() or result < 0:
        raise ValueError("review_cost_invalid")
    return result


def bind_review(
    packet: dict,
    rubric_path: Path,
    review_dir: Path,
    *,
    blind_key: dict | None = None,
    blind_intent: dict | None = None,
    panel_path: Path | None = None,
    independent_review: dict | None = None,
) -> dict:
    """Rebuild the blinded review and, when available, bind the private arm key."""
    if not isinstance(packet, dict):
        raise ValueError("review_packet_invalid")
    rubric_file = operator_path(rubric_path)
    rubric_bytes = rubric_file.read_bytes()
    rubric_sha = hashlib.sha256(rubric_bytes).hexdigest()
    rubric = rubric_bytes.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    bundle = packet.get("bundle_id")
    cases = packet.get("cases")
    if not is_sha(bundle) or not isinstance(cases, list) or not cases:
        raise ValueError("review_packet_invalid")
    families = {
        case["id"]: case["family_id"] for case in cases if case.get("family_id")
    }
    panel_families = panel_cases_sha = None
    if blind_intent is not None or panel_path is not None:
        panel_families, panel_cases_sha = _calibration_panel(
            panel_path, blind_intent, families, cases
        )
    jobs = [reviewer.request(case, rubric) for case in cases]
    manifest = read(review_dir / "manifest.json")
    if manifest.get("packet") != reviewer.digest(packet) or manifest.get(
        "requests"
    ) != reviewer.digest(jobs):
        raise ValueError("review_manifest_differs")
    cache = manifest.get("cache_root")
    if cache is not None and not isinstance(cache, str):
        raise ValueError("review_cache_binding_invalid")
    payer = reviewer.digest(str(operator_path(review_dir)))
    receipts, rows, spent = {}, [], Decimal(0)
    for case, job in zip(cases, jobs, strict=True):
        token = reviewer.digest(job)
        row = read(review_dir / f"{token}.json")
        if (
            row.get("state") != "received"
            or row.get("model") != reviewer.MODEL
            or row.get("provider") != reviewer.PROVIDER
            or row.get("finish") != "stop"
            or not isinstance(row.get("content"), str)
            or not isinstance(row.get("id"), str)
            or not row["id"].strip()
        ):
            raise ValueError("review_receipt_unconfirmed")
        cost = _usd(row.get("cost"))
        if cost > reviewer.reserve(job):
            raise ValueError("review_cost_exceeds_reservation")
        rows.append(reviewer.grades(case, row["content"]))
        if token not in receipts:
            if cache is None:
                receipts[token] = fingerprint(row)
                spent += cost
            else:
                entry_path = (
                    Path(cache)
                    / "receipts"
                    / (reviewer.digest([reviewer.runtime.ENDPOINT, token]) + ".json")
                )
                entry = read(entry_path)
                entry_body = {
                    key: value for key, value in entry.items() if key != "sha256"
                }
                if (
                    set(entry_body) != {"request", "payer", "receipt"}
                    or entry.get("sha256") != reviewer.digest(entry_body)
                    or entry_body["request"] != token
                    or entry_body["receipt"] != row
                    or not is_sha(entry_body["payer"])
                ):
                    raise ValueError("review_cache_receipt_differs")
                receipts[token] = fingerprint(entry)
                if entry_body["payer"] == payer:
                    spent += cost
    saved = read(review_dir / "review.json")
    if saved != {"bundle_id": bundle, "grades": rows}:
        raise ValueError("saved_review_differs_from_receipts")
    _blind_grades(saved)
    progress = read(review_dir / "progress.json")
    cost = _usd(progress.get("usd"))
    if (
        progress.get("cases") != len(cases)
        or progress.get("requests") != len(receipts)
        or cost != spent
        or cost > _usd(manifest.get("budget"))
    ):
        raise ValueError("review_receipt_cost_differs")
    proof = {
        "bundle_id": bundle,
        "review_sha256": fingerprint(saved),
        "rubric_sha256": rubric_sha,
        "reviewer_sha256": reviewer_sha256(),
        "manifest_sha256": fingerprint(manifest),
        "receipts_sha256": fingerprint(receipts),
        "family_map_sha256": fingerprint(families),
        "independent_review_sha256": fingerprint(independent_review),
        "cost_usd": str(cost),
    }
    unblinding = None
    if blind_key is not None:
        _unblind(saved, blind_key)
        unblinding = {"key": blind_key, "review": saved}
    if blind_intent is not None:
        if unblinding is None:
            raise ValueError("campaign_review_key_missing")
        _verify_review_intent(blind_intent, blind_key, saved, rubric_sha)
        unblinding["intent"] = blind_intent
        unblinding["panel_families"] = panel_families
        unblinding["panel_cases_sha256"] = panel_cases_sha
    if unblinding is not None:
        proof["unblinding_sha256"] = fingerprint(unblinding)
    receipt = {**proof, "binding_sha256": fingerprint(proof)}
    if unblinding is not None:
        receipt["unblinding"] = unblinding
    if independent_review is not None:
        receipt["independent_review"] = independent_review
    return receipt


def _calibration_panel(panel_path, intent, packet_families, packet_cases):
    if panel_path is None or not isinstance(intent, dict):
        raise ValueError("qualification_panel_source_missing")
    cases, panel_hash = compare.read_panel(panel_path)
    if panel_hash != intent.get("panel_sha256"):
        raise ValueError("qualification_panel_source_differs")
    families = {case["id"]: case.get("family_id") for case in cases}
    if (
        len(families) != len(packet_cases)
        or not all(compare.is_family_id(family) for family in families.values())
        or families != packet_families
    ):
        raise ValueError("qualification_panel_families_differ")
    panel_inputs = fingerprint(
        {case["id"]: reviewer.case_inputs(case) for case in cases}
    )
    packet_inputs = fingerprint(
        {case["id"]: reviewer.case_inputs(case) for case in packet_cases}
    )
    if panel_inputs != packet_inputs:
        raise ValueError("qualification_panel_cases_differ")
    return families, panel_inputs


def check_review_proof(
    proof: object,
    *,
    bundle_id: str,
    review_sha256: str,
    rubric_sha256: str,
    case_families: dict | None = None,
) -> str:
    if not isinstance(proof, dict):
        raise ValueError("campaign_review_unbound")
    fields = _PROOF_FIELDS | ({"unblinding_sha256"} if "unblinding" in proof else set())
    if (
        not fields <= proof.keys()
        or not all(is_sha(proof[key]) for key in fields - {"cost_usd"})
        or proof.get("binding_sha256")
        != fingerprint({key: proof[key] for key in fields})
        or (
            "unblinding" in proof
            and proof["unblinding_sha256"] != fingerprint(proof["unblinding"])
        )
        or proof["bundle_id"] != bundle_id
        or proof["review_sha256"] != review_sha256
        or proof["rubric_sha256"] != rubric_sha256
        or proof["reviewer_sha256"] != reviewer_sha256()
        or proof["independent_review_sha256"]
        != fingerprint(proof.get("independent_review"))
        or (
            case_families is not None
            and proof["family_map_sha256"] != fingerprint(case_families)
        )
    ):
        raise ValueError("campaign_review_unbound")
    return str(_usd(proof["cost_usd"]))


def grade(value: object) -> tuple[str, tuple[int, ...], bool]:
    if not isinstance(value, dict):
        raise ValueError("invalid_grade")
    marks, critical = value.get("pass"), value.get("critical")
    unresolved = value.get("unresolved", False)
    if (
        not isinstance(marks, str)
        or not marks
        or set(marks) - {"0", "1"}
        or not isinstance(critical, list)
        or type(unresolved) is not bool
        or any(
            type(turn) is not int
            or not 1 <= turn <= len(marks)
            or marks[turn - 1] != "0"
            for turn in critical
        )
        or len(critical) != len(set(critical))
    ):
        raise ValueError("invalid_grade")
    return marks, tuple(sorted(critical)), unresolved


def _blind_grades(value: object) -> tuple[str, dict[str, list]]:
    if not isinstance(value, dict) or not is_sha(value.get("bundle_id")):
        raise ValueError("invalid_calibration_bundle")
    rows = value.get("grades")
    if not isinstance(rows, list) or not rows:
        raise ValueError("invalid_calibration_rows")
    cases: dict[str, list] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid_calibration_row")
        case, grades = row.get("id"), row.get("grades")
        if (
            not isinstance(case, str)
            or not case
            or case in cases
            or not isinstance(grades, list)
            or not grades
        ):
            raise ValueError("invalid_calibration_row")
        cases[case] = [grade(value) for value in grades]
    return value["bundle_id"], cases


def _unblind(saved: dict, blind_key: object) -> dict:
    _, graded = _blind_grades(saved)
    if not isinstance(blind_key, dict) or not is_sha(blind_key.get("salt")):
        raise ValueError("campaign_review_key_invalid")
    mapping = blind_key.get("mapping")
    if not isinstance(mapping, dict) or mapping.keys() != graded.keys():
        raise ValueError("campaign_review_key_invalid")
    arms: set[str] = set()
    marks: dict[str, dict] = {}
    for case, values in graded.items():
        labels = mapping[case]
        if (
            not isinstance(labels, list)
            or len(labels) != len(values)
            or any(not isinstance(label, str) or not label for label in labels)
            or len(set(labels)) != len(labels)
            or (arms and set(labels) != arms)
        ):
            raise ValueError("campaign_review_key_invalid")
        arms.update(labels)
        for label, item in zip(labels, values, strict=True):
            marks.setdefault(label, {})[case] = item
    return marks


def _verify_review_intent(intent: object, key: object, saved: dict, rubric: str) -> str:
    if (
        not isinstance(intent, dict)
        or set(intent) != {"panel_sha256", "rubric_sha256", "generation_seals"}
        or not is_sha(intent["panel_sha256"])
        or intent["rubric_sha256"] != rubric
        or not isinstance(intent["generation_seals"], dict)
        or not all(is_sha(value) for value in intent["generation_seals"].values())
    ):
        raise ValueError("qualification_panel_source_invalid")
    if (
        intent["generation_seals"].keys() != _unblind(saved, key).keys()
        or compare._bundle_id(intent, key) != saved["bundle_id"]
    ):
        raise ValueError("qualification_panel_source_differs")
    return intent["panel_sha256"]


def verify_unblinding(proof: dict, comparison: dict) -> None:
    unblinding = proof.get("unblinding")
    if not isinstance(unblinding, dict):
        raise ValueError("campaign_review_key_missing")
    key = unblinding.get("key")
    seals = comparison.get("generation_seals")
    arms = comparison.get("arms")
    if (
        not isinstance(key, dict)
        or key.get("base") != comparison.get("base")
        or not isinstance(seals, dict)
        or not isinstance(arms, dict)
        or seals.keys() != arms.keys()
        or any(
            not isinstance(result, dict) or not isinstance(result.get("cases"), dict)
            for result in arms.values()
        )
        or not is_sha(comparison.get("panel_sha256"))
        or not all(is_sha(value) for value in seals.values())
    ):
        raise ValueError("campaign_review_key_invalid")
    bundle = compare._bundle_id(
        compare._review_intent(
            comparison["panel_sha256"], comparison["rubric_sha256"], seals
        ),
        key,
    )
    if bundle != proof["bundle_id"]:
        raise ValueError("campaign_review_bundle_differs")
    saved = unblinding.get("review")
    if fingerprint(saved) != proof["review_sha256"]:
        raise ValueError("campaign_review_replay_differs")
    vectors = {
        arm: {case: grade(row) for case, row in result["cases"].items()}
        for arm, result in arms.items()
    }
    if vectors != _unblind(saved, key):
        raise ValueError("campaign_review_unblinding_differs")


def _calibration(evidence: object) -> dict:
    if not isinstance(evidence, dict) or set(evidence) != _EVIDENCE_FIELDS:
        raise ValueError("invalid_qualification_evidence")
    if not all(is_sha(evidence[key]) for key in ("panel_sha256", "rubric_sha256")):
        raise ValueError("invalid_qualification_fingerprint")
    if evidence["reviewer_sha256"] != reviewer_sha256():
        raise ValueError("qualification_reviewer_differs")
    anchor, reference = _blind_grades(evidence["reference"])
    other, observed = _blind_grades(evidence["review"])
    check_review_proof(
        evidence["review_proof"],
        bundle_id=other,
        review_sha256=fingerprint(evidence["review"]),
        rubric_sha256=evidence["rubric_sha256"],
        case_families=evidence["case_families"],
    )
    unblinding = evidence["review_proof"].get("unblinding")
    if not isinstance(unblinding, dict) or "intent" not in unblinding:
        raise ValueError("qualification_panel_source_missing")
    panel = _verify_review_intent(
        unblinding["intent"],
        unblinding.get("key"),
        evidence["review"],
        evidence["rubric_sha256"],
    )
    if panel != evidence["panel_sha256"]:
        raise ValueError("qualification_panel_source_differs")
    families = evidence["case_families"]
    if "panel_families" not in unblinding or not is_sha(
        unblinding.get("panel_cases_sha256")
    ):
        raise ValueError("qualification_panel_source_missing")
    if families != unblinding["panel_families"]:
        raise ValueError("qualification_panel_families_differ")
    if (
        anchor != other
        or reference.keys() != observed.keys()
        or not isinstance(families, dict)
        or families.keys() != reference.keys()
        or not all(compare.is_family_id(value) for value in families.values())
    ):
        raise ValueError("qualification_panels_differ")
    if len(set(families.values())) < 2:
        raise ValueError("qualification_lacks_independent_families")

    positive, negative, critical_turns = 0, 0, 0
    full_disagreements, critical_disagreements, uncertain = [], [], []
    for case, expected in reference.items():
        if len(expected) != len(observed[case]):
            raise ValueError("qualification_variants_differ")
        for (ref, critical, ref_uncertain), (act, flagged, act_uncertain) in zip(
            expected, observed[case], strict=True
        ):
            if len(ref) != len(act):
                raise ValueError("qualification_turns_differ")
            full = "0" not in ref
            positive += full
            negative += not full
            critical_turns += len(critical)
            if full != ("0" not in act):
                full_disagreements.append(case)
            if critical != flagged:
                critical_disagreements.append(case)
            if ref_uncertain or act_uncertain:
                uncertain.append(case)
    issues = []
    if not positive or not negative or not critical_turns:
        issues.append("qualification_missing_contrast_or_critical_examples")
    if uncertain:
        issues.append("qualification_uncertain")
    if full_disagreements:
        issues.append("qualification_conversation_disagreement")
    if critical_disagreements:
        issues.append("qualification_critical_disagreement")
    return {
        "qualified": not issues,
        "reasons": issues,
        "families": len(set(families.values())),
        "positive": positive,
        "negative": negative,
        "critical_turns": critical_turns,
        "conversation_disagreement_cases": sorted(set(full_disagreements)),
        "critical_disagreement_cases": sorted(set(critical_disagreements)),
    }


def register(evidence: dict) -> dict:
    """Seal both the gold comparison and the independent review for later reuse."""
    return {
        "schema_version": 1,
        "qualification_sha256": fingerprint(evidence),
        "evidence": evidence,
        "assessment": _calibration(evidence),
    }


def verify(qualification: object, comparison: dict) -> dict:
    if not isinstance(qualification, dict) or qualification.get("schema_version") != 1:
        raise ValueError("review_qualification_missing")
    expected = register(qualification.get("evidence"))
    if any(qualification.get(k) != v for k, v in expected.items()):
        raise ValueError("review_qualification_changed")
    evidence = expected["evidence"]
    if evidence["rubric_sha256"] != comparison.get("rubric_sha256"):
        raise ValueError("review_qualification_rubric_differs")
    if evidence["panel_sha256"] == comparison.get("panel_sha256"):
        raise ValueError("review_qualification_panel_overlap")
    campaign_families = comparison.get("case_families", {})
    if not isinstance(campaign_families, dict) or not all(
        compare.is_family_id(value) for value in campaign_families.values()
    ):
        raise ValueError("comparison_families_invalid")
    if set(campaign_families.values()).intersection(evidence["case_families"].values()):
        raise ValueError("review_qualification_family_overlap")
    return expected["assessment"]
