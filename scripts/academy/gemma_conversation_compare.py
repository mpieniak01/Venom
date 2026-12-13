"""Reuse sealed Gemma NF4 conversations and compare reviewed adapter answers."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from random import SystemRandom
from secrets import token_hex

from venom_core.services.remote_training.lifecycle import atomic_json, file_lock
from venom_core.services.remote_training.paths import operator_path

# Review guidance and training packages do not affect base generation.
_REVIEW_FIELDS = {"gates", "rubric", "preflight"}
_PROFILE_FIELDS = {
    "panel",
    "system",
    "context",
    "max_new_tokens",
    "seed",
    "do_sample",
    "evaluator",
    "worker",
    "weights",
    "runtime",
    "python",
    "gpu",
}
_ADAPTER_FIELDS = {"adapter", "archive", "train"}
_HASH = re.compile(r"[0-9a-f]{64}")
_CASE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
_WEIGHTS = (
    "model.safetensors",
    "generation_config.json",
    "config.json",
    "chat_template.jinja",
    "tokenizer.json",
    "tokenizer_config.json",
)


def fingerprint(value) -> str:
    # Preserve the canonical encoding used by the sealed NF4 evaluator.
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def read(path: Path):
    return json.loads(operator_path(path).read_bytes())


def is_family_id(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 160 and value == value.strip()


def read_panel(path: Path) -> tuple[list[dict], str]:
    raw = operator_path(path).read_bytes()
    cases = json.loads(raw)
    if not isinstance(cases, list) or not cases:
        raise ValueError("Expected a non-empty panel")
    ids = set()
    for index, case in enumerate(cases, 1):
        if not isinstance(case, dict):
            raise ValueError(f"Invalid panel case at position {index}")
        name, turns = case.get("id"), case.get("turns")
        if (
            not isinstance(name, str)
            or not _CASE.fullmatch(name)
            or name in ids
            or name in {"identity", "complete"}
        ):
            raise ValueError("Invalid or duplicate case ID")
        if (
            not isinstance(turns, list)
            or not turns
            or not all(isinstance(t, str) and t.strip() for t in turns)
        ):
            raise ValueError(f"Invalid panel inputs for {name}")
        if "family_id" in case and not is_family_id(case["family_id"]):
            raise ValueError(f"Invalid panel family for {name}")
        ids.add(name)
    return cases, hashlib.sha256(raw).hexdigest()


def _profile(identity: dict, panel_hash: str) -> dict:
    profile = identity["profile"]
    if not isinstance(profile, dict) or not _PROFILE_FIELDS <= profile.keys():
        raise ValueError("Incomplete generation profile")
    if profile["panel"] != panel_hash:
        raise ValueError("Panel fingerprint differs")
    for field in ("evaluator", "worker"):
        if not _HASH.fullmatch(profile[field]):
            raise ValueError(f"Invalid {field} fingerprint")
    weights = profile["weights"]
    files = weights["files"]
    if (
        weights["model"] != "google/gemma-4-12B-it"
        or not re.fullmatch(r"[a-f0-9]{40}", weights["revision"])
        or not isinstance(files, dict)
        or not all(
            isinstance(files.get(name), dict)
            and _HASH.fullmatch(files[name].get("sha256", ""))
            for name in _WEIGHTS
        )
    ):
        raise ValueError("Missing or invalid Gemma snapshot evidence")
    if (
        not isinstance(profile["system"], str)
        or not profile["system"].strip()
        or not isinstance(profile["runtime"], dict)
        or not {"torch", "transformers", "bitsandbytes", "peft"}
        <= profile["runtime"].keys()
        or any(
            type(profile[k]) is not int or profile[k] < 1
            for k in ("context", "max_new_tokens")
        )
        or type(profile["seed"]) is not int
        or profile["seed"] < 0
        or profile["do_sample"] is not False
        or any(
            not isinstance(profile[k], str) or not profile[k].strip()
            for k in ("python", "gpu")
        )
    ):
        raise ValueError("Invalid deterministic NF4 runtime profile")
    return {k: v for k, v in profile.items() if k not in _REVIEW_FIELDS}


def _adapter_binding(identity: dict) -> dict:
    if (
        not _ADAPTER_FIELDS <= identity.keys()
        or identity["arm"] == "base"
        or not _HASH.fullmatch(identity["archive"])
    ):
        raise ValueError("Expected sealed adapter metadata")
    training = identity["train"]
    weights = identity["profile"]["weights"]
    adapter = identity["adapter"]
    files = adapter["files"]
    if (
        any(training[k] != weights[k] for k in ("model", "revision"))
        or not all(
            _HASH.fullmatch(training[k])
            for k in ("data_sha256", "encoding_sha256", "code_sha256")
        )
        or not _HASH.fullmatch(adapter["fingerprint"])
        or type(adapter["step"]) is not int
        or not 1 <= adapter["step"] <= training["limits"]["max_updates"]
        or not all(
            _HASH.fullmatch(files[k])
            for k in ("adapter_config.json", "adapter_model.safetensors")
        )
        or any(
            files[k] != weights["files"][k]["sha256"]
            for k in ("chat_template.jinja", "tokenizer.json")
        )
    ):
        raise ValueError("Adapter training evidence differs from the base snapshot")
    return {
        "archive_sha256": identity["archive"],
        "checkpoint_step": adapter["step"],
        "checkpoint_fingerprint": adapter["fingerprint"],
        "weights_sha256": files["adapter_model.safetensors"],
        "data_sha256": training["data_sha256"],
        "encoding_sha256": training["encoding_sha256"],
        "code_sha256": training["code_sha256"],
    }


def _completed_turn(turn: object) -> bool:
    if not isinstance(turn, dict):
        return False
    answer, cutoff = turn.get("answer"), turn.get("cutoff")
    return (
        isinstance(answer, str)
        and type(cutoff) is bool
        and (bool(answer.strip()) or cutoff)
        and turn.get("status", "completed") in {"completed", "COMPLETED"}
        and turn.get("error") is None
        and turn.get("transport_error") is None
    )


def inspect_arm(folder: Path, cases: list[dict], panel_hash: str, *, base: bool):
    identity = read(folder / "identity.json")
    configuration = _profile(identity, panel_hash)
    if base:
        if identity.keys() != {"profile", "arm"} or identity["arm"] != "base":
            raise ValueError("Expected a base generation without an adapter")
    else:
        _adapter_binding(identity)
    seal = fingerprint(identity)
    rows = {}
    pending = []
    for case in cases:
        name = case["id"]
        path = operator_path(folder / f"{name}.json")
        if not path.exists():
            pending.append(name)
            continue
        row = read(path)
        turns = row["turns"]
        if (
            row["id"] != name
            or row["identity"] != seal
            or row["sha256"] != fingerprint(turns)
            or not isinstance(turns, list)
            or not all(_completed_turn(t) for t in turns)
            or [t.get("user") for t in turns] != case["turns"]
        ):
            raise ValueError(f"Incomplete or changed generation for {name}")
        rows[name] = row
    receipt = None
    target = operator_path(folder / "complete.json")
    if target.exists():
        receipt = read(target)
        if (
            pending
            or receipt["identity"] != seal
            or (
                receipt["sha256"] != fingerprint(list(rows.values()))
                or receipt["conversations"] != len(cases)
                or receipt["turns"] != sum(len(c["turns"]) for c in cases)
                or receipt.get("diagnostic_only") is not True
            )
        ):
            raise ValueError("Completion receipt differs from case evidence")
    return identity, configuration, rows, pending, receipt


def _match(base_config: dict, adapter_config: dict) -> None:
    if base_config != adapter_config:
        fields = sorted(
            k
            for k in base_config.keys() | adapter_config.keys()
            if base_config.get(k) != adapter_config.get(k)
        )
        raise ValueError("Generation profiles differ: " + ", ".join(fields))


def reuse_base(panel: Path, source: Path, expected: Path, target: Path) -> dict:
    """Copy compatible base rows into a resumable destination on CPU."""
    cases, panel_hash = read_panel(panel)
    identity, configuration, rows, pending, receipt = inspect_arm(
        source, cases, panel_hash, base=True
    )
    _match(configuration, _profile(read(expected), panel_hash))
    target = operator_path(target)
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity_path = operator_path(target / "identity.json")
    with file_lock(target / ".reuse.lock"):
        if identity_path.exists():
            existing, _, saved, _, existing_receipt = inspect_arm(
                target, cases, panel_hash, base=True
            )
            if existing != identity or any(
                saved[k] != rows[k] for k in saved.keys() & rows.keys()
            ):
                raise ValueError("Destination has different base evidence")
        else:
            if any(target.glob("*.json")):
                raise ValueError("Destination contains unbound generations")
            atomic_json(identity_path, identity)
            saved, existing_receipt = {}, None
        added = sorted(rows.keys() - saved.keys())
        for name in added:
            atomic_json(target / f"{name}.json", rows[name])
        if receipt is not None and existing_receipt is None:
            atomic_json(target / "complete.json", receipt)
        _, _, final, remaining, verified = inspect_arm(
            target, cases, panel_hash, base=True
        )
    return {
        "base_rows": len(final),
        "copied": added,
        "source_pending": pending,
        "pending_generation": remaining,
        "sealed": verified is not None,
        "profile_sha256": fingerprint(configuration),
        "activation_authorized": False,
    }


def _grades(case: dict, hidden: dict, grades: list, labels: list, rows: dict) -> dict:
    name = case["id"]
    if (
        len(labels) != len(rows)
        or set(labels) != rows.keys()
        or len(grades) != len(labels)
        or len(hidden["answers"]) != len(labels)
        or any(hidden[k] != v for k, v in case.items())
    ):
        raise ValueError(f"Invalid blind review for {name}")
    result = {}
    for i, label in enumerate(labels):
        outputs = _visible(rows[label][name])
        if outputs != hidden["answers"][i]:
            raise ValueError(f"Review answers differ for {name}")
        grade = grades[i]
        marks, critical, reason = grade["pass"], grade["critical"], grade["reason"]
        if (
            not isinstance(marks, str)
            or len(marks) != len(outputs)
            or set(marks) - {"0", "1"}
            or type(grade.get("unresolved", False)) is not bool
            or any(
                turn["truncated"] and mark != "0"
                for turn, mark in zip(outputs, marks, strict=True)
            )
            or not isinstance(reason, str)
            or not reason.strip()
            or not isinstance(critical, list)
            or len(set(critical)) != len(critical)
            or any(
                type(t) is not int or not 1 <= t <= len(marks) or marks[t - 1] != "0"
                for t in critical
            )
        ):
            raise ValueError(f"Invalid or unresolved grade for {name}")
        result[label] = grade
    return result


def _summary(cases: dict) -> dict:
    resolved = {
        name: grade["pass"]
        for name, grade in cases.items()
        if not grade.get("unresolved")
    }
    full = [name for name, marks in resolved.items() if "0" not in marks]
    return {
        "full": len(full),
        "passed": full,
        "turns": sum(bits.count("1") for bits in resolved.values()),
        "first": sum(bits[0] == "1" for bits in resolved.values()),
        "final": sum(bits[-1] == "1" for bits in resolved.values()),
        "critical": {
            name: sorted(grade["critical"])
            for name, grade in cases.items()
            if grade["critical"]
        },
    }


def _delta(reference: dict, result: dict) -> dict:
    uncertain = {
        case
        for arm in (reference, result)
        for case, grade in arm["cases"].items()
        if grade.get("unresolved")
    }
    if uncertain:
        reference, result = (
            _summary(
                {
                    case: grade
                    for case, grade in arm["cases"].items()
                    if case not in uncertain
                }
            )
            for arm in (reference, result)
        )
    return {
        **{
            name: result[name] - reference[name]
            for name in ("full", "turns", "first", "final")
        },
        "gains": sorted(set(result["passed"]) - set(reference["passed"])),
        "losses": sorted(set(reference["passed"]) - set(result["passed"])),
    }


def _matched_arms(cases, panel_hash, base, adapters):
    rows, seals, bindings = {}, {}, {}
    configuration = None
    for folder, is_base in [(base, True), *((path, False) for path in adapters)]:
        identity, profile, records, pending, receipt = inspect_arm(
            folder, cases, panel_hash, base=is_base
        )
        if configuration is None:
            configuration = profile
        else:
            _match(configuration, profile)
        if pending or receipt is None:
            raise ValueError("Comparison requires complete sealed generation evidence")
        if folder.name in rows:
            raise ValueError("Duplicate arm label")
        rows[folder.name], seals[folder.name] = records, receipt["sha256"]
        if not is_base:
            bindings[folder.name] = _adapter_binding(identity)
    return rows, seals, bindings, configuration


def _visible(row: dict) -> list:
    return [{"text": t["answer"], "truncated": t["cutoff"]} for t in row["turns"]]


def _review_intent(panel_hash: str, rubric_hash: str, seals: dict) -> dict:
    return {
        "panel_sha256": panel_hash,
        "rubric_sha256": rubric_hash,
        "generation_seals": seals,
    }


def _bundle_id(intent: dict, key: dict) -> str:
    if not _HASH.fullmatch(key["salt"]):
        raise ValueError("Invalid blind key salt")
    return fingerprint({"intent": intent, "key": key})


def prepare_blind(
    panel: Path, base: Path, adapters: list[Path], rubric: Path, target: Path
) -> None:
    cases, panel_hash = read_panel(panel)
    rubric_hash = hashlib.sha256(operator_path(rubric).read_bytes()).hexdigest()
    rows, seals, _, _ = _matched_arms(cases, panel_hash, base, adapters)
    target = operator_path(target)
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    intent = _review_intent(panel_hash, rubric_hash, seals)
    with file_lock(target / ".review.lock"):
        manifest_path = operator_path(target / "manifest.json")
        key_path = operator_path(target / "key.json")
        reviewer_path = operator_path(target / "reviewer.json")
        if manifest_path.exists():
            if read(manifest_path) != intent:
                raise ValueError("Existing review uses different evidence")
        else:
            if key_path.exists() or reviewer_path.exists():
                raise ValueError("Existing review lacks a manifest")
            atomic_json(manifest_path, intent)
        if key_path.exists():
            key_data = read(key_path)
        else:
            random = SystemRandom()
            key_data = {
                "salt": token_hex(32),
                "base": base.name,
                "mapping": {
                    c["id"]: random.sample(list(rows), len(rows)) for c in cases
                },
            }
            atomic_json(key_path, key_data)
        mapping = key_data["mapping"]
        if key_data.get("base", base.name) != base.name:
            raise ValueError("Blind key identifies a different base arm")
        if set(mapping) != {c["id"] for c in cases} or any(
            len(labels) != len(rows) or set(labels) != rows.keys()
            for labels in mapping.values()
        ):
            raise ValueError("Invalid existing blind key")
        packet = {
            "bundle_id": _bundle_id(intent, key_data),
            "cases": [
                {
                    **case,
                    "answers": [
                        _visible(rows[label][case["id"]])
                        for label in mapping[case["id"]]
                    ],
                }
                for case in cases
            ],
        }
        if reviewer_path.exists():
            if read(reviewer_path) != packet:
                raise ValueError("Existing reviewer packet differs")
        else:
            atomic_json(reviewer_path, packet)


def compare(
    panel: Path,
    base: Path,
    adapters: list[Path],
    blind: Path,
    key: Path,
    review: Path,
    rubric: Path,
) -> dict:
    cases, panel_hash = read_panel(panel)
    rubric_hash = hashlib.sha256(operator_path(rubric).read_bytes()).hexdigest()
    rows, seals, bindings, configuration = _matched_arms(
        cases, panel_hash, base, adapters
    )
    key_data, packet, submission = read(key), read(blind), read(review)
    if key_data.get("base", base.name) != base.name:
        raise ValueError("Blind key identifies a different base arm")
    bundle_id = _bundle_id(_review_intent(panel_hash, rubric_hash, seals), key_data)
    if packet["bundle_id"] != bundle_id or submission["bundle_id"] != bundle_id:
        raise ValueError("Review bundle differs from the packet and key")
    keys, blinded, reviewed = key_data["mapping"], packet["cases"], submission["grades"]
    marks = {arm: {} for arm in rows}
    if (
        set(keys) != {case["id"] for case in cases}
        or len(blinded) != len(cases)
        or len(reviewed) != len(cases)
    ):
        raise ValueError("Incomplete review inputs")
    for case, hidden, grade in zip(cases, blinded, reviewed, strict=True):
        name = case["id"]
        if grade["id"] != name:
            raise ValueError("Review order differs from frozen panel")
        for arm, result in _grades(
            case, hidden, grade["grades"], keys[name], rows
        ).items():
            marks[arm][name] = result
    summary = {
        arm: {**_summary(results), "cases": results} for arm, results in marks.items()
    }
    deltas = {}
    for reference_arm, reference in summary.items():
        deltas[reference_arm] = {
            arm: _delta(reference, result)
            for arm, result in summary.items()
            if arm != reference_arm
        }
    return {
        "status": "diagnostic_only",
        "panel_sha256": panel_hash,
        "rubric_sha256": rubric_hash,
        "base": base.name,
        "arms": summary,
        "deltas": deltas,
        "generation_seals": seals,
        "adapter_bindings": bindings,
        "generation_profile_sha256": fingerprint(configuration),
        "bundle_id": bundle_id,
        "review_sha256": fingerprint(submission),
        **(
            {"case_families": {case["id"]: case["family_id"] for case in cases}}
            if all("family_id" in case for case in cases)
            else {}
        ),
        "activation_authorized": False,
    }


def _same_comparison(existing: object, result: dict) -> bool:
    if not isinstance(existing, dict) or not isinstance(existing.get("arms"), dict):
        return False
    arms = {}
    for name, arm in existing["arms"].items():
        if not isinstance(arm, dict) or not isinstance(arm.get("critical"), dict):
            return False
        critical = {}
        for case, turns in arm["critical"].items():
            if not isinstance(turns, list) or not all(
                type(turn) is int for turn in turns
            ):
                return False
            critical[case] = sorted(turns)
        arms[name] = {**arm, "critical": critical}
    return fingerprint({**existing, "arms": arms}) == fingerprint(result)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    reuse = sub.add_parser("reuse-base")
    for flag in ("panel", "source", "expected", "target"):
        reuse.add_argument("--" + flag, required=True, type=Path)
    blind = sub.add_parser("blind")
    for flag in ("panel", "base", "rubric", "output"):
        blind.add_argument("--" + flag, required=True, type=Path)
    blind.add_argument("--adapter", required=True, action="append", type=Path)
    paired = sub.add_parser("compare")
    for flag in ("panel", "base", "blind", "key", "review", "rubric"):
        paired.add_argument("--" + flag, required=True, type=Path)
    paired.add_argument("--adapter", required=True, action="append", type=Path)
    paired.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "reuse-base":
            result = reuse_base(args.panel, args.source, args.expected, args.target)
            print(json.dumps(result, ensure_ascii=False))
        elif args.action == "blind":
            prepare_blind(args.panel, args.base, args.adapter, args.rubric, args.output)
            print(args.output / "reviewer.json")
        else:
            target = operator_path(args.output)
            result = compare(
                args.panel,
                args.base,
                args.adapter,
                args.blind,
                args.key,
                args.review,
                args.rubric,
            )
            with file_lock(target.with_suffix(target.suffix + ".lock")):
                if target.exists():
                    if not _same_comparison(read(target), result):
                        raise ValueError("Existing comparison uses different evidence")
                else:
                    atomic_json(target, result)
            print(target)
    except (OSError, KeyError, TypeError, IndexError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
