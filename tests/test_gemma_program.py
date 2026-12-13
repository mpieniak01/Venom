import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from scripts.academy import gemma_program as program
from venom_core.services.gemma4_operator.profile import MODEL


def write(path: Path, value) -> str:
    path.write_text(json.dumps(value), encoding="utf-8")
    return str(path)


def test_select_model_gap_from_sealed_studio_and_route_tool_issues(tmp_path):
    outcomes = [
        ("D1", "dialog", "011", True),
        ("S1", "stan", "111", False),
        ("R1", "redakcja", "101", False),
        ("R2", "redakcja", "110", False),
        ("F1", "narzędzia", "110", False),
    ]
    panel = tmp_path / "panel.jsonl"
    answers = tmp_path / "answers.jsonl"
    panel.write_text(
        "".join(
            json.dumps(
                {
                    "group": group,
                    "case_id": key,
                    "family_id": group + key,
                    "turns": ["a", "b", "c"],
                }
            )
            + "\n"
            for key, group, _, _ in outcomes
        )
    )
    answers.write_text(
        "".join(
            json.dumps(
                {
                    "case": key,
                    "turn": t,
                    "text": "a",
                    "events": [
                        {
                            "kind": "done",
                            "body": {
                                "finish_reason": "length"
                                if cutoff and t == 1
                                else "stop"
                            },
                        }
                    ],
                }
            )
            + "\n"
            for key, _, _, cutoff in outcomes
            for t in (1, 2, 3)
        )
    )
    for group in ("DR", "SF"):
        write(
            tmp_path / f"review-{group}.json",
            [
                {"case": k, "pass": bits, "critical": []}
                for k, _, bits, _ in outcomes
                if k[0] in group
            ],
        )
    write(
        tmp_path / "protocol.json",
        {
            "panel_sha256": program.sha256(panel),
            "studio_normal": True,
            "models": {"12B": "gemma"},
            "digests": {"12B": "model-digest"},
        },
    )
    write(
        tmp_path / "gate.json",
        {
            "proofs": {
                name: program.sha256(tmp_path / name) for name in program._PROOFS
            },
            "disputes": [],
            "groups": {"D": 0, "S": 1, "R": 0, "F": 0},
            "cases": 1,
            "turns": 11,
            "critical": {},
            "timing": False,
            "status": "STOP",
            "unrounded_ms": {"median": 638.7, "p90": 1000},
        },
    )
    gate = tmp_path / "gate.json"
    original_gate_sha = program.sha256(gate)
    read_bytes = Path.read_bytes

    def change_file_after_read(path):
        content = read_bytes(path)
        if path == gate:
            path.write_bytes(content + bytes([10]))
        return content

    with patch.object(Path, "read_bytes", change_file_after_read):
        result = program.recommend(tmp_path)
    assert result["studio_gate_sha256"] == original_gate_sha
    assert program.sha256(gate) != original_gate_sha
    assert result["focus"] == "redakcja"
    assert result["lost_before_final"]["redakcja"] == 1
    assert result["product_review"] == {
        "truncated_conversations": 1,
        "tools_and_grounding": 1,
    }
    panel.write_text(panel.read_text() + "\n")
    with pytest.raises(ValueError, match="studio_evidence_unresolved"):
        program.recommend(tmp_path)


def test_pair_separates_final_and_uses_real_sampler_exposure(tmp_path, monkeypatch):
    def row(family, user, labels=(31,)):
        return {
            "problem_group": family,
            "messages": [{"role": "user", "content": user}],
            "labels": labels,
        }

    def mock_arm(source, encoded_path, profile):
        del profile
        train = {
            "control.json": [
                row("room", "Zarezerwuj salę 10"),
                row("near", "Wskaż dojazd"),
            ],
            "candidate.json": [
                row("room", "Zarezerwuj salę 10"),
                row("letter", "Napisz zawiadomienie"),
            ],
        }[source.name]
        return (
            {"train": train, "validation": [row("validation", "Dodaj dopisek")]},
            {"train": train},
            {
                "encoding_identity": "1" * 64,
                "source_sha256": program.sha256(source),
                "encoded_sha256": program.sha256(encoded_path),
            },
        )

    for file in (
        "control.json",
        "candidate.json",
        "control-encoded.json",
        "candidate-encoded.json",
    ):
        write(tmp_path / file, {})
    panels = {}
    for split, content in {
        "dev": "Zmień harmonogram",
        "confirmation": "Pokaż ograniczenie",
        "final": "Podsumuj przelew",
    }.items():
        panels[split] = write(
            tmp_path / f"{split}.json",
            [{"id": split, "family_id": split, "turns": [content]}],
        )
    spec = {
        **panels,
        "updates": 2,
        "accumulation": 1,
        "seed": 17,
        "max_supervised_token_difference": 0,
        "focus": write(
            tmp_path / "focus.json",
            {"kind": "gemma_program_focus", "focus": "redakcja"},
        ),
        "profile": str(tmp_path / "gemma-profile.json"),
        **{
            arm: {
                "source": str(tmp_path / f"{arm}.json"),
                "encoded": str(tmp_path / f"{arm}-encoded.json"),
                "parent": "a" * 40,
            }
            for arm in ("control", "candidate")
        },
    }
    monkeypatch.setattr(
        program.GemmaProfile,
        "load",
        lambda _: SimpleNamespace(model=MODEL, identity=lambda: {"model": MODEL}),
    )
    monkeypatch.setattr(program, "load_arm", mock_arm)
    result = program.prepare(spec)
    assert result["exposure"]["control"]["supervised_tokens"] == 2
    assert result["exposure"]["candidate"] == result["exposure"]["control"]
    assert result["panel_sha256"]["final"] == program.sha256(Path(panels["final"]))
    assert "Podsumuj przelew" not in repr(result)
    with (
        patch.object(
            program,
            "_exposure",
            side_effect=[{"supervised_tokens": 100}, {"supervised_tokens": 121}],
        ),
        pytest.raises(ValueError, match="program_supervised_exposure_differs"),
    ):
        program.prepare(spec)
    write(
        Path(panels["final"]),
        [{"id": "other", "family_id": "new", "turns": ["zarezerwuj salę 25"]}],
    )
    with pytest.raises(ValueError, match="program_split_overlap"):
        program.prepare(spec)


def test_program_cannot_be_submitted_with_another_dose_or_panel(tmp_path, monkeypatch):
    manifest = {
        "identity": {
            "model": MODEL,
            "revision": "a" * 40,
            "encoding_sha256": "b" * 64,
            "limits": {"max_updates": 21},
        }
    }
    archive = tmp_path / "input.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("payload/profile.json", "{}")
    monkeypatch.setattr(
        program,
        "recipe_from_identity",
        lambda _: SimpleNamespace(
            seed=7,
            accumulation=2,
            row_order=program.FamilyEpochOrder.policy,
        ),
    )
    panel = tmp_path / "dev.json"
    write(panel, [])
    pair = {
        "kind": "gemma_program_pair",
        "model": {"model": MODEL, "revision": "a" * 40},
        "parent": "a" * 40,
        "seed": 7,
        "accumulation": 2,
        "inputs": {"candidate": {"encoding_identity": "b" * 64}},
        "exposure": {"candidate": {"updates": 21}},
        "panel_sha256": {"dev": program.sha256(panel)},
    }
    program.bind_arm(pair, "candidate", manifest, archive, panel)
    manifest["identity"]["limits"]["max_updates"] = 20
    with pytest.raises(ValueError, match="program_remote_job_differs"):
        program.bind_arm(pair, "candidate", manifest, archive, panel)
    manifest["identity"]["limits"]["max_updates"] = 21
    write(panel, [{"id": "changed"}])
    with pytest.raises(ValueError, match="program_remote_job_differs"):
        program.bind_arm(pair, "candidate", manifest, archive, panel)
