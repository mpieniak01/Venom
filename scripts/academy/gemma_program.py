"""Plan a Gemma improvement campaign from sealed Studio and corpus evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from scripts.academy.gemma_conversation_compare import is_family_id, read, read_panel
from scripts.academy.gemma_review_qualification import grade
from venom_core.services.gemma4_operator.data_release import build_release
from venom_core.services.gemma4_operator.encoding import validate_encoded_release
from venom_core.services.gemma4_operator.material import digest
from venom_core.services.gemma4_operator.profile import MODEL, GemmaProfile
from venom_core.services.gemma4_operator.training import (
    CONTINUATION_HASH,
    CONTINUATION_RECEIPT,
    recipe_from_identity,
)
from venom_core.services.granite_operator.sampling import FamilyEpochOrder
from venom_core.services.remote_training.bundles import sha256
from venom_core.services.remote_training.lifecycle import atomic_json, file_lock
from venom_core.services.remote_training.paths import operator_path

_GROUPS = {"D": "dialog", "S": "stan", "R": "redakcja", "F": "narzędzia"}
_PROOFS = (
    "panel.jsonl",
    "protocol.json",
    "review-DR.json",
    "review-SF.json",
    "answers.jsonl",
)


def _rows(raw: bytes) -> list[dict]:
    return [json.loads(line) for line in raw.splitlines()]


def _pinned_json(path: Path) -> tuple[dict, str]:
    raw = operator_path(path).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def recommend(studio: Path) -> dict:
    """Rank observed families while keeping tool and runtime defects separate."""
    gate, gate_sha = _pinned_json(studio / "gate.json")
    material = {name: operator_path(studio / name).read_bytes() for name in _PROOFS}
    proofs = {name: hashlib.sha256(raw).hexdigest() for name, raw in material.items()}
    if (
        any(gate["proofs"].get(name) != seal for name, seal in proofs.items())
        or gate["disputes"]
    ):
        raise ValueError("studio_evidence_unresolved")
    protocol = json.loads(material["protocol.json"])
    if (
        protocol["panel_sha256"] != proofs["panel.jsonl"]
        or protocol["studio_normal"] is not True
    ):
        raise ValueError("studio_profile_mismatch")
    cases = _rows(material["panel.jsonl"])
    assessments = json.loads(material["review-DR.json"]) + json.loads(
        material["review-SF.json"]
    )
    marks = {item["case"]: grade(item) for item in assessments}
    answers = _rows(material["answers.jsonl"])
    turns = {(item["case"], item["turn"]): item for item in answers}
    required = {
        (case["case_id"], i) for case in cases for i in range(1, len(case["turns"]) + 1)
    }
    if (
        set(marks) != {case["case_id"] for case in cases}
        or len(cases) != len(assessments)
        or len(marks) != len(cases)
        or turns.keys() != required
        or len(answers) != len(required)
        or any(uncertain for _, _, uncertain in marks.values())
    ):
        raise ValueError("studio_evidence_incomplete")
    passed = Counter(dict.fromkeys(_GROUPS, 0))
    opportunities = {group: set() for group in _GROUPS}
    before_final = {group: set() for group in _GROUPS}
    handoff = Counter()
    for case in cases:
        key, family = case["case_id"], case["family_id"]
        group = key[0]
        bits, _, _ = marks[key]
        if (
            _GROUPS.get(group) != case["group"]
            or not is_family_id(family)
            or len(bits) != len(case["turns"])
        ):
            raise ValueError("studio_case_invalid")
        if "0" not in bits:
            passed[group] += 1
            continue
        if group == "F":
            handoff["tools_and_grounding"] += 1
            continue
        cutoffs = [
            i
            for i in range(1, len(bits) + 1)
            if any(
                event.get("kind") == "done"
                and event["body"].get("finish_reason") in {"length", "max_tokens"}
                for event in turns[key, i]["events"]
            )
            or "Odpowiedź przekroczyła limit długości." in turns[key, i]["text"]
        ]
        if cutoffs:
            handoff["truncated_conversations"] += 1
            continue
        opportunities[group].add(family)
        if "0" in bits[:-1]:
            before_final[group].add(family)
    critical = {key: list(flagged) for key, (_, flagged, _) in marks.items() if flagged}
    if (
        passed != gate["groups"]
        or sum(passed.values()) != gate["cases"]
        or sum(bits.count("1") for bits, _, _ in marks.values()) != gate["turns"]
        or critical != gate["critical"]
    ):
        raise ValueError("studio_verdict_differs")
    order = sorted(
        "DSR",
        key=lambda group: (
            -len(opportunities[group]),
            -len(before_final[group]),
            group,
        ),
    )
    focus = _GROUPS[order[0]] if opportunities[order[0]] else None
    return {
        "schema_version": 1,
        "kind": "gemma_program_focus",
        "studio_gate_sha256": gate_sha,
        "proofs": proofs,
        "studio_models": protocol["models"],
        "studio_digests": protocol["digests"],
        "focus": focus,
        "lost_families": {
            _GROUPS[g]: len(families)
            for g, families in opportunities.items()
            if g != "F"
        },
        "lost_before_final": {
            _GROUPS[g]: len(families)
            for g, families in before_final.items()
            if g != "F"
        },
        "product_review": dict(handoff),
        "ttft_ms": gate["unrounded_ms"],
        "ttft_pass": gate["timing"],
        "studio_status": gate["status"],
    }


def _trajectory(turns: list[str]) -> str:
    """Compare the full user history across sources, ignoring case and numeric variants."""
    return digest(
        [
            " ".join(
                re.sub(
                    r"\d+", "#", unicodedata.normalize("NFKC", text).casefold()
                ).split()
            )
            for text in turns
        ]
    )


def _audit_splits(
    training: list[dict], validation: list[dict], panels: dict[str, list[dict]]
) -> dict:
    buckets = {
        "train": [
            (
                r["problem_group"],
                [turn["content"] for turn in r["messages"] if turn["role"] == "user"],
            )
            for r in training
        ],
        "validation": [
            (
                r["problem_group"],
                [turn["content"] for turn in r["messages"] if turn["role"] == "user"],
            )
            for r in validation
        ],
        **{
            split: [(case["family_id"], case["turns"]) for case in cases]
            for split, cases in panels.items()
        },
    }
    owner, prompts = {}, {}
    counts = {}
    for split, rows in buckets.items():
        families = set()
        for family, turns in rows:
            if not is_family_id(family):
                raise ValueError("program_family_missing")
            signature = _trajectory(turns)
            if (
                owner.setdefault(family, split) != split
                or prompts.setdefault(signature, split) != split
            ):
                raise ValueError("program_split_overlap")
            families.add(family)
        counts[split] = len(families)
    return counts


def _exposure(rows: list[dict], steps: int, accumulation: int, seed: int) -> dict:
    order = FamilyEpochOrder([row["problem_group"] for row in rows], seed)
    presentations = steps * accumulation
    weights = [sum(label != -100 for label in row["labels"]) for row in rows]
    exposure = Counter(order.index(i) for i in range(presentations))
    return {
        "updates": steps,
        "presentations": presentations,
        "families": len({rows[i]["problem_group"] for i in exposure}),
        "supervised_tokens": sum(weights[i] * seen for i, seen in exposure.items()),
    }


def load_arm(
    source: Path, encoded_path: Path, profile: GemmaProfile
) -> tuple[dict, dict, dict[str, str]]:
    source_rows, source_sha = _pinned_json(source)
    encoded, encoded_sha = _pinned_json(encoded_path)
    release = build_release(source_rows, profile)
    rows = validate_encoded_release(encoded, profile)
    canonical = release["training_payload"]["records"]
    if (
        release["release_sha256"] != encoded["source_release_sha256"]
        or release["training_payload"]["records_sha256"]
        != encoded["source_records_sha256"]
        or any(
            len(canonical[split]) != len(rows[split])
            or any(
                expected["record_id"] != row["record_id"]
                or expected["problem_group"] != row["problem_group"]
                or digest(expected) != row["source_record_sha256"]
                for expected, row in zip(canonical[split], rows[split], strict=True)
            )
            for split in canonical
        )
    ):
        raise ValueError("program_encoded_material_mismatch")
    return (
        canonical,
        rows,
        {
            "source_sha256": source_sha,
            "encoded_sha256": encoded_sha,
            "encoding_identity": encoded["encoded_release_sha256"],
        },
    )


def prepare(spec: dict) -> dict:
    """Preflight one matched comparison before the provisioner can spend on it."""
    profile = GemmaProfile.load(Path(spec["profile"]))
    parent = spec["control"]["parent"]
    if (
        profile.model != MODEL
        or not isinstance(parent, str)
        or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", parent)
        or parent != spec["candidate"]["parent"]
    ):
        raise ValueError("program_parent_mismatch")
    steps, accumulation, seed = (
        spec[key] for key in ("updates", "accumulation", "seed")
    )
    if (
        type(steps) is not int
        or not 1 <= steps <= 256
        or type(accumulation) is not int
        or not 1 <= accumulation <= 256
    ):
        raise ValueError("program_exposure_invalid")
    difference_limit = Decimal(str(spec["max_supervised_token_difference"]))
    if not difference_limit.is_finite() or not 0 <= difference_limit < 1:
        raise ValueError("program_exposure_tolerance_invalid")
    focus, focus_sha = _pinned_json(Path(spec["focus"]))
    if focus.get("kind") != "gemma_program_focus" or not focus.get("focus"):
        raise ValueError("program_focus_missing")
    panels, seals, split_keys = {}, {}, {}
    for split in ("dev", "confirmation", "final"):
        panels[split], seals[split] = read_panel(Path(spec[split]))
    report, inputs, material = {}, {}, {}
    for arm in ("control", "candidate"):
        cfg = spec[arm]
        source, encoded_path = Path(cfg["source"]), Path(cfg["encoded"])
        records, encoded, inputs[arm] = load_arm(source, encoded_path, profile)
        split_keys[arm] = _audit_splits(records["train"], records["validation"], panels)
        material[arm] = records
        report[arm] = _exposure(encoded["train"], steps, accumulation, seed)
    if material["control"]["validation"] != material["candidate"]["validation"]:
        raise ValueError("program_validation_differs")
    if material["control"]["train"] == material["candidate"]["train"]:
        raise ValueError("program_candidate_unchanged")
    tokens = [report[arm]["supervised_tokens"] for arm in ("control", "candidate")]
    delta = Decimal(abs(tokens[0] - tokens[1])) / max(tokens)
    if delta > difference_limit:
        raise ValueError("program_supervised_exposure_differs")
    return {
        "schema_version": 1,
        "kind": "gemma_program_pair",
        "focus": focus["focus"],
        "focus_sha256": focus_sha,
        "model": profile.identity(),
        "parent": parent,
        "seed": seed,
        "accumulation": accumulation,
        "inputs": inputs,
        "family_counts": split_keys,
        "panel_sha256": seals,
        "exposure": report,
        "supervised_token_relative_difference": str(delta),
        "holdout_available_to_training": False,
        "next_stage": "remote_preflight",
    }


def bind_arm(
    pair: dict, arm: str, manifest: dict, bundle: Path, dev_panel: Path
) -> None:
    """Check the planned training dose and data against the actual remote request."""
    if pair.get("kind") != "gemma_program_pair" or arm not in {"control", "candidate"}:
        raise ValueError("program_arm_invalid")
    identity = manifest["identity"]
    continuation = identity.get(CONTINUATION_HASH)
    with ZipFile(operator_path(bundle)) as archive:
        recipe = recipe_from_identity(json.loads(archive.read("payload/profile.json")))
        start = (
            json.loads(archive.read("payload/" + CONTINUATION_RECEIPT))["step"]
            if continuation
            else 0
        )
    if (
        identity["model"] != pair["model"]["model"]
        or identity["revision"] != pair["model"]["revision"]
        or (continuation or identity["revision"]) != pair["parent"]
        or identity["encoding_sha256"] != pair["inputs"][arm]["encoding_identity"]
        or identity["limits"]["max_updates"] - start != pair["exposure"][arm]["updates"]
        or recipe.seed != pair["seed"]
        or recipe.accumulation != pair["accumulation"]
        or recipe.row_order != FamilyEpochOrder.policy
        or sha256(dev_panel) != pair["panel_sha256"]["dev"]
    ):
        raise ValueError("program_remote_job_differs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--studio", type=Path)
    source.add_argument("--spec", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = operator_path(args.output)
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with file_lock(output.with_suffix(output.suffix + ".lock")):
        result = recommend(args.studio) if args.studio else prepare(read(args.spec))
        if output.exists():
            if read(output) != result:
                raise ValueError("program_plan_changed")
        else:
            atomic_json(output, result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
