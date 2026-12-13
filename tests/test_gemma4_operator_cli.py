"""CPU command integration; no model loading, providers or execution of tools."""

import hashlib
import json
from pathlib import Path

import pytest

from scripts.academy import gemma_conversation_compare as conversations
from venom_core.services.gemma4_operator import cli

PROFILE = Path(__file__).resolve().parents[1] / "config/gemma4_operator_profile.json"


@pytest.fixture(autouse=True)
def approved_material_root(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMMA_OPERATOR_DATA_ROOT", str(tmp_path))


def test_plan_declares_remote_gates_and_does_not_import_gpu(capsys):
    assert cli.main(["plan", "--profile", str(PROFILE)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["profile"]["model"] == "google/gemma-4-12B-it"
    assert result["training_started"] is False
    assert result["model_loaded"] is False
    assert result["activation_authorized"] is False
    assert all(s["status"] == "DEFERRED_REMOTE" for s in result["remote_gates"])


def test_bolt_smoke_command_dispatches_reviewed_profile(tmp_path, monkeypatch, capsys):
    from venom_core.services.gemma4_operator import preparation
    from venom_core.services.gemma4_operator.profile import BOLT_MODEL

    profile = tmp_path / "bolt-profile.json"
    profile.write_text(
        (
            Path(__file__).resolve().parents[1]
            / "config/bolt_bf16_operator_profile.json"
        ).read_text()
    )
    calls = {}

    def prepare(
        encoded, selected_profile, destination, *, snapshot, run_id, max_seconds
    ):
        calls.update(
            encoded=encoded,
            profile=selected_profile,
            destination=destination,
            snapshot=snapshot,
            run_id=run_id,
            max_seconds=max_seconds,
        )
        return {"status": "SMOKE_PACKAGE_PREPARED"}

    monkeypatch.setattr(preparation, "prepare_bolt_smoke", prepare)
    receipt = tmp_path / "receipt.json"
    args = [
        "prepare-bolt-smoke",
        "--profile",
        str(profile),
        "--input",
        str(tmp_path / "encoded.json"),
        "--snapshot",
        str(tmp_path / "snapshot"),
        "--destination",
        str(tmp_path / "smoke"),
        "--run-id",
        "bolt-smoke",
        "--max-seconds",
        "1200",
        "--output",
        str(receipt),
    ]

    assert cli.main(args) == 0
    assert calls["profile"].model == BOLT_MODEL
    assert calls["run_id"] == "bolt-smoke"
    assert calls["max_seconds"] == 1200
    assert json.loads(receipt.read_text())["status"] == "SMOKE_PACKAGE_PREPARED"
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_published_plan_is_immutable(tmp_path, capsys):
    output = tmp_path / "plan.json"
    args = ["plan", "--profile", str(PROFILE), "--output", str(output)]
    assert cli.main(args) == 0
    before = output.read_bytes()
    capsys.readouterr()
    assert cli.main(args) == 1
    assert output.read_bytes() == before
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_invalid_material_never_creates_output(tmp_path, capsys):
    source = tmp_path / "splits.json"
    source.write_text("{broken")
    output = tmp_path / "material.json"
    assert (
        cli.main(["prepare-material", "--input", str(source), "--output", str(output)])
        == 1
    )
    assert not output.exists()
    assert json.loads(capsys.readouterr().out)["ok"] is False


@pytest.mark.parametrize("data", [[], {}, {"trials": []}])
def test_comparison_requires_trials_and_identities(tmp_path, capsys, data):
    source = tmp_path / "trials.json"
    source.write_text(json.dumps(data))
    assert cli.main(["compare", "--input", str(source)]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_input_is_bounded_before_parsing(tmp_path, monkeypatch):
    source = tmp_path / "large.json"
    source.write_text("{}")
    monkeypatch.setattr(cli, "MAX_INPUT_BYTES", 1)
    with pytest.raises(ValueError, match="too_large"):
        cli.read_document(source)


def test_missing_snapshot_fails_without_claiming_qualification(tmp_path, capsys):
    assert (
        cli.main(
            ["verify-snapshot", "--profile", str(PROFILE), "--snapshot", str(tmp_path)]
        )
        == 1
    )
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_readiness_mismatch_is_a_nonzero_result(tmp_path, capsys):
    from venom_core.services.gemma4_operator.profile import GemmaProfile
    from venom_core.services.gemma4_operator.runtime import expected_identity

    profile = GemmaProfile.load(PROFILE)
    request = {
        "precision": "nf4",
        "backend": "transformers",
        "backend_version": "test-1",
        "artifact_sha256": "a" * 64,
    }
    identity = expected_identity(profile, request)
    identity["precision"] = "bf16"
    source, observed = tmp_path / "request.json", tmp_path / "observed.json"
    source.write_text(json.dumps(request))
    observed.write_text(json.dumps({"identity": identity}))
    assert (
        cli.main(
            [
                "readiness",
                "--profile",
                str(PROFILE),
                "--request",
                str(source),
                "--observed",
                str(observed),
            ]
        )
        == 2
    )
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "MISMATCH"
    assert result["activation_ready"] is False


def test_failed_evidence_output_never_reports_ok(tmp_path, capsys):
    output = tmp_path / "mismatch.json"
    cli.publish(output, {"status": "MISMATCH", "activation_ready": False})
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is False
    assert receipt["exit_code"] == 2
    assert json.loads(output.read_text())["status"] == "MISMATCH"


def test_incomplete_comparison_retains_evidence_and_exits_nonzero(
    tmp_path, capsys, monkeypatch
):
    output = tmp_path / "incomplete.json"
    monkeypatch.setattr(cli, "dispatch", lambda args: {"comparison_complete": False})
    assert cli.main(["plan", "--output", str(output)]) == 3
    assert json.loads(output.read_text())["comparison_complete"] is False
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_deep_json_is_a_structured_error(tmp_path, capsys):
    source = tmp_path / "deep.json"
    source.write_text("[" * 5000 + "0" + "]" * 5000)
    assert cli.main(["compare", "--input", str(source)]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_recursion_during_validation_is_a_structured_error(monkeypatch, capsys):
    def exhausted(args):
        raise RecursionError("validator depth exceeded")

    monkeypatch.setattr(cli, "dispatch", exhausted)
    assert cli.main(["plan"]) == 1
    assert (
        json.loads(capsys.readouterr().out)["error"] == "gemma_input_nesting_exceeded"
    )


def test_input_outside_approved_root_is_rejected(tmp_path):
    outside = tmp_path.parent / "gemma-private-document.json"
    outside.write_text('{"private": true}')
    with pytest.raises(ValueError, match="outside_approved"):
        cli.read_document(outside)


def test_output_traversal_cannot_create_file(tmp_path):
    outside = tmp_path / ".." / "gemma-escape-evidence.json"
    with pytest.raises(ValueError, match="outside_approved"):
        cli.publish(outside, {"status": "PREPARED"})
    assert not outside.exists()


def test_symlink_parent_cannot_bypass_root(tmp_path):
    outside = tmp_path.parent / "gemma-other-source"
    outside.mkdir(exist_ok=True)
    source = outside / "data.json"
    source.write_text("{}")
    linked = tmp_path / "linked"
    linked.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        cli.read_document(linked / "data.json")


def test_profile_cannot_read_external_file(tmp_path):
    from venom_core.services.gemma4_operator.profile import GemmaProfile

    outside = tmp_path.parent / "gemma-external-profile.json"
    outside.write_text(PROFILE.read_text())
    with pytest.raises(ValueError, match="outside_approved"):
        GemmaProfile.load(outside)


def test_non_json_output_is_rejected(tmp_path):
    output = tmp_path / "arbitrary.py"
    with pytest.raises(ValueError, match="json_path"):
        cli.publish(output, {"status": "PREPARED"})


def test_operator_root_must_be_absolute(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMMA_OPERATOR_DATA_ROOT", "relative-root")
    source = tmp_path / "input.json"
    source.write_text("{}")
    with pytest.raises(ValueError, match="must_be_absolute"):
        cli.read_document(source)


def test_write_failure_does_not_publish_partial_evidence(tmp_path, monkeypatch):
    def no_space(fd):
        raise OSError("no space left")

    monkeypatch.setattr(cli.os, "fsync", no_space)
    output = tmp_path / "complete.json"
    with pytest.raises(OSError, match="space"):
        cli.publish(output, {"status": "PREPARED"})
    assert not output.exists()
    assert list(tmp_path.iterdir()) == []


def test_concurrent_output_is_not_replaced(tmp_path, monkeypatch):
    def occupied(source, target):
        target.write_text("previous evidence")
        raise FileExistsError("concurrent output")

    monkeypatch.setattr(cli.os, "link", occupied)
    output = tmp_path / "race.json"
    with pytest.raises(FileExistsError):
        cli.publish(output, {"status": "PREPARED"})
    assert output.read_text() == "previous evidence"
    assert list(tmp_path.iterdir()) == [output]


def test_compare_configuration_mismatch_exits_two(tmp_path, capsys):
    common = {
        "model": "google/gemma-4-12B-it",
        "revision": "a" * 40,
        "requested_precision": "nf4",
        "effective_precision": "nf4",
        "runtime_backend": "transformers",
        "runtime_version": "1.0",
        "context": 4096,
        "max_new_tokens": 192,
        "seed": 17,
        "concurrency": 4,
        "tools_sha256": "b" * 64,
        "evaluator_sha256": "c" * 64,
        "benchmark_sha256": "d" * 64,
        "tokenizer_sha256": "e" * 64,
        "template_sha256": "f" * 64,
    }
    arms = {
        "base": common,
        "adapter": common
        | {
            "adapter_sha256": "1" * 64,
            "runtime_version": "2.0",
        },
    }
    source = tmp_path / "different.json"
    source.write_text(json.dumps({"identities": arms, "trials": []}))
    assert cli.main(["compare", "--input", str(source)]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "MISMATCH"


def test_missing_optional_dependency_is_structured(monkeypatch, capsys):
    def unavailable(args):
        raise RuntimeError(
            "gemma_schema_dependency_missing: install requirements-gemma4-operator-control.txt"
        )

    monkeypatch.setattr(cli, "dispatch", unavailable)
    assert cli.main(["plan"]) == 1
    assert (
        "requirements-gemma4-operator-control.txt"
        in json.loads(capsys.readouterr().out)["error"]
    )


def test_freeze_command_preserves_source_and_excludes_holdout(tmp_path, capsys):
    def row(split):
        return {
            "record_id": split,
            "problem_group": split,
            "split": split,
            "language": "pl",
            "training_allowed": split == "train",
            "messages": [
                {"role": "user", "content": split},
                {"role": "assistant", "content": "Checked"},
            ],
            "tools": [],
        }

    source, output = tmp_path / "splits.json", tmp_path / "release.json"
    source.write_text(
        json.dumps({s: [row(s)] for s in ("train", "validation", "holdout")})
    )
    before = source.read_bytes()
    assert (
        cli.main(
            [
                "freeze-material",
                "--input",
                str(source),
                "--profile",
                str(PROFILE),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    report = json.loads(output.read_text())
    assert set(report["training_payload"]["records"]) == {"train", "validation"}
    assert report["evaluation_reserve"]["included_in_training_payload"] is False
    assert source.read_bytes() == before
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_bundled_reference_command_is_not_a_model_evaluation(capsys):
    manifest = PROFILE.parent / "gemma4_operator_benchmark/manifest.json"
    assert cli.main(["qualify-cases", "--manifest", str(manifest)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "REFERENCE_PASS"
    assert report["model_evaluated"] is False


def test_reference_failure_keeps_report_and_exits_nonzero(
    tmp_path, monkeypatch, capsys
):
    output = tmp_path / "failed-reference.json"
    monkeypatch.setattr(cli, "dispatch", lambda args: {"status": "REFERENCE_FAIL"})
    assert cli.main(["plan", "--output", str(output)]) == 3
    assert json.loads(output.read_text())["status"] == "REFERENCE_FAIL"
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_unreviewed_experience_exits_four_without_exporting_private_text(
    tmp_path, capsys
):
    source, output = tmp_path / "task.json", tmp_path / "experience.json"
    source.write_text(json.dumps({"id": "task", "content": "private question"}))
    assert (
        cli.main(["export-experience", "--task", str(source), "--output", str(output)])
        == 4
    )
    report = json.loads(output.read_text())
    assert report["status"] == "REJECTED"
    assert "record" not in report
    assert "private question" not in output.read_text()
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_reviewed_experience_reads_and_binds_separate_evidence(tmp_path, capsys):
    import hashlib

    from venom_core.services.gemma4_operator.material import digest

    task_id = "cf60c67f-bc57-4ce4-aac3-b0f05032b5bc"
    trajectory = {
        "messages": [
            {"role": "user", "content": "Inspect web"},
            {"role": "assistant", "content": "Web is running."},
        ],
        "tools": [],
    }
    trace = {
        "schema_version": 1,
        "task_id": task_id,
        "execution_status": "completed",
        "capture_complete": True,
        **trajectory,
        "experience_export": "requires_review",
        "supervised_assistant_indices": [1],
        "context_only_assistant_indices": [],
    }
    task = {
        "id": task_id,
        "status": "COMPLETED",
        "content": "Inspect web",
        "result": "Web is running.",
        "context_history": {"gemma4_operator": trace},
    }
    trajectory_hash = digest(trajectory)
    evidence = json.dumps(
        {
            "schema_version": 1,
            "task_id": task_id,
            "trajectory_sha256": trajectory_hash,
            "kind": "independent_replay",
            "status": "passed",
            "verifier": "sandbox/replay",
            "checks": [{"name": "service_status_matches_observation", "passed": True}],
        }
    ).encode()
    receipt = {
        "schema_version": 1,
        "task_id": task_id,
        "source_task_sha256": digest(task),
        "training_consent": True,
        "environment_revision": "a" * 40,
        "record_id": "experience-web",
        "problem_group": "web-incident-1",
        "language": "pl",
        "redaction": {
            "status": "reviewed",
            "source_trajectory_sha256": trajectory_hash,
            "trajectory": trajectory,
        },
        "review": {
            "status": "approved",
            "reviewer": "operator",
            "trajectory_sha256": trajectory_hash,
            "selected_assistant_indices": [1],
        },
        "verification": {
            "status": "passed",
            "verifier": "sandbox/replay",
            "trajectory_sha256": trajectory_hash,
            "evidence_sha256": hashlib.sha256(evidence).hexdigest(),
        },
    }
    task_file, receipt_file = tmp_path / "task.json", tmp_path / "receipt.json"
    proof_file, output = tmp_path / "proof.json", tmp_path / "experience.json"
    task_file.write_text(json.dumps(task))
    receipt_file.write_text(json.dumps(receipt))
    proof_file.write_bytes(evidence)
    assert (
        cli.main(
            [
                "export-experience",
                "--task",
                str(task_file),
                "--receipt",
                str(receipt_file),
                "--evidence",
                str(proof_file),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    report = json.loads(output.read_text())
    assert report["status"] == "ELIGIBLE"
    assert report["record"]["supervised_assistant_indices"] == [1]
    assert json.loads(capsys.readouterr().out)["ok"] is True


@pytest.mark.parametrize("inside_destination", [False, True])
def test_self_publishing_output_errors_do_not_create_artifacts(
    tmp_path, monkeypatch, capsys, inside_destination
):
    destination = tmp_path / "new-corpus"
    output = (
        destination / "manifest.json"
        if inside_destination
        else tmp_path / "existing.json"
    )
    if not inside_destination:
        output.write_text("previous proof")
    dispatched = []

    def create_artifacts(args):
        dispatched.append(args.command)
        destination.mkdir()
        return {"status": "PREPARED"}

    monkeypatch.setattr(cli, "dispatch", create_artifacts)
    result = cli.main(
        [
            "prepare-corpus",
            "--source-root",
            str(tmp_path),
            "--destination",
            str(destination),
            "--output",
            str(output),
        ]
    )
    assert result == 1
    assert dispatched == []
    assert not destination.exists()
    assert json.loads(capsys.readouterr().out)["ok"] is False
    if not inside_destination:
        assert output.read_text() == "previous proof"


@pytest.mark.parametrize("missing", ["--precision", "--max-updates", "--max-seconds"])
def test_session_requires_explicit_method_and_update_time_budgets(
    tmp_path, capsys, missing
):
    explicit = {
        "--profile": str(PROFILE),
        "--precision": "nf4",
        "--max-updates": "125",
        "--max-seconds": "3600",
    }
    explicit.pop(missing)
    args = [
        "prepare-session",
        "--source-root",
        str(tmp_path),
        "--input",
        str(tmp_path / "encoded.json"),
        "--binding",
        str(tmp_path / "binding.json"),
        "--snapshot",
        str(tmp_path),
        "--destination",
        str(tmp_path / "session"),
        "--run-id",
        "planned",
    ]
    for flag, value in explicit.items():
        args.extend((flag, value))
    command_parser = cli.parser()
    with pytest.raises(SystemExit) as error:
        command_parser.parse_args(args)
    assert error.value.code == 2
    message = capsys.readouterr().err.rsplit("error: ", 1)[-1].strip()
    assert message == f"the following arguments are required: {missing}"


def test_session_cli_passes_frozen_evaluation_manifest_file(
    tmp_path, monkeypatch, capsys
):
    from venom_core.services.gemma4_operator import preparation

    encoded, binding, evaluation = [
        tmp_path / name for name in ("encoded.json", "binding.json", "manifest.json")
    ]
    for path in (encoded, binding, evaluation):
        path.write_text("{}")
    source_result = tmp_path / "old-result"
    source_result.mkdir()
    observed = {}

    def prepare(*args, **kwargs):
        observed.update(kwargs)
        return {"status": "SESSION_PACKAGE_PREPARED"}

    monkeypatch.setattr(preparation, "prepare_session", prepare)
    result = cli.main(
        [
            "prepare-session",
            "--profile",
            str(PROFILE),
            "--source-root",
            str(tmp_path),
            "--input",
            str(encoded),
            "--binding",
            str(binding),
            "--snapshot",
            str(tmp_path),
            "--destination",
            str(tmp_path / "session"),
            "--evaluation-cases",
            str(evaluation),
            "--continue-from",
            str(source_result),
            "--precision",
            "nf4",
            "--run-id",
            "e4b-qlora",
            "--max-updates",
            "125",
            "--max-seconds",
            "3600",
        ]
    )
    assert result == 0
    assert observed["evaluation_cases"] == evaluation
    assert observed["max_updates"] == 125
    assert observed["continue_from"] == source_result
    assert json.loads(capsys.readouterr().out)["status"] == "SESSION_PACKAGE_PREPARED"


@pytest.fixture
def sealed_conversations(tmp_path):
    panel = tmp_path / "panel.json"
    cases = [
        {"id": name, "turns": ["Pierwsza tura", "Druga tura"]} for name in ("A", "B")
    ]
    panel.write_text(json.dumps(cases), encoding="utf-8")
    rubric = tmp_path / "rubric.md"
    rubric.write_text("Kryteria oceny", encoding="utf-8")
    profile = {
        "panel": conversations.read_panel(panel)[1],
        "rubric": hashlib.sha256(rubric.read_bytes()).hexdigest(),
        "system": "Base instruction",
        "context": 1024,
        "max_new_tokens": 128,
        "seed": 42,
        "do_sample": False,
        "evaluator": "a" * 64,
        "worker": "b" * 64,
        "weights": {
            "model": "google/gemma-4-12B-it",
            "revision": "c" * 40,
            "files": {
                name: {"sha256": "d" * 64}
                for name in (
                    "model.safetensors",
                    "generation_config.json",
                    "config.json",
                    "chat_template.jinja",
                    "tokenizer.json",
                    "tokenizer_config.json",
                )
            },
        },
        "runtime": {
            name: "1" for name in ("torch", "transformers", "bitsandbytes", "peft")
        },
        "python": "CPython",
        "gpu": "RTX",
    }
    folders, articles = {}, {}
    for arm in ("base", "adapter"):
        folder = tmp_path / arm
        folder.mkdir()
        identity = {"arm": arm, "profile": profile}
        if arm == "adapter":
            identity.update(
                {
                    "archive": "e" * 64,
                    "adapter": {
                        "step": 45,
                        "fingerprint": "a" * 64,
                        "files": {
                            "adapter_config.json": "e" * 64,
                            "adapter_model.safetensors": "f" * 64,
                            "chat_template.jinja": "d" * 64,
                            "tokenizer.json": "d" * 64,
                        },
                    },
                    "train": {
                        "model": profile["weights"]["model"],
                        "revision": profile["weights"]["revision"],
                        "limits": {"max_updates": 45},
                        "data_sha256": "a" * 64,
                        "encoding_sha256": "b" * 64,
                        "code_sha256": "c" * 64,
                    },
                }
            )
            identity["profile"] = {**profile, "preflight": {"candidate": "f" * 64}}
        seal = conversations.fingerprint(identity)
        conversations.atomic_json(folder / "identity.json", identity)
        records = []
        for case in cases:
            turns = [
                {"user": text, "answer": f"{arm} {i}", "cutoff": False}
                for i, text in enumerate(case["turns"])
            ]
            row = {
                "id": case["id"],
                "identity": seal,
                "turns": turns,
                "sha256": conversations.fingerprint(turns),
            }
            records.append(row)
            conversations.atomic_json(folder / f"{case['id']}.json", row)
        conversations.atomic_json(
            folder / "complete.json",
            {
                "identity": seal,
                "conversations": 2,
                "turns": 4,
                "sha256": conversations.fingerprint(records),
                "diagnostic_only": True,
            },
        )
        folders[arm], articles[arm] = folder, records
    return panel, rubric, cases, folders, articles


def test_conversation_reuse_recovers_partial_base(sealed_conversations, tmp_path):
    panel, _, _, folders, _ = sealed_conversations
    base = folders["base"]
    identity = folders["adapter"] / "identity.json"
    target = tmp_path / "next" / "base"
    original_receipt = conversations.read(base / "complete.json")
    original_b = conversations.read(base / "B.json")
    (base / "complete.json").unlink()
    (base / "B.json").unlink()

    first = conversations.reuse_base(panel, base, identity, target)
    assert first["pending_generation"] == ["B"]
    assert first["copied"] == ["A"] and not first["sealed"]
    assert not (target / "complete.json").exists()
    conversations.atomic_json(base / "B.json", original_b)
    conversations.atomic_json(base / "complete.json", original_receipt)

    resumed = conversations.reuse_base(panel, base, identity, target)
    assert resumed["pending_generation"] == []
    assert resumed["copied"] == ["B"] and resumed["sealed"]
    assert conversations.read(target / "complete.json") == original_receipt
    assert conversations.reuse_base(panel, base, identity, target)["copied"] == []


@pytest.mark.parametrize("changed", ["system", "worker", "panel", "case"])
def test_conversation_reuse_rejects_changed_evidence(
    sealed_conversations, tmp_path, changed
):
    panel, _, _, folders, _ = sealed_conversations
    base, identity_path = folders["base"], folders["adapter"] / "identity.json"
    if changed == "panel":
        panel.write_bytes(panel.read_bytes() + b"\n")
    elif changed == "case":
        row = conversations.read(base / "A.json")
        row["turns"][0]["answer"] = "changed"
        conversations.atomic_json(base / "A.json", row)
    else:
        identity = conversations.read(identity_path)
        identity["profile"][changed] = "f" * 64
        conversations.atomic_json(identity_path, identity)
    with pytest.raises(ValueError, match="differs|differ|changed"):
        conversations.reuse_base(panel, base, identity_path, tmp_path / "unsafe")
    assert not (tmp_path / "unsafe").exists()


def test_conversation_reuse_rejects_non_object_weights_files(
    sealed_conversations, tmp_path
):
    panel, _, _, folders, _ = sealed_conversations
    identity_path = folders["adapter"] / "identity.json"
    identity = conversations.read(identity_path)
    identity["profile"]["weights"]["files"] = []
    conversations.atomic_json(identity_path, identity)

    with pytest.raises(ValueError, match="invalid Gemma snapshot evidence"):
        conversations.reuse_base(
            panel, folders["base"], identity_path, tmp_path / "out"
        )


def test_conversation_compare_validates_review_and_reports_retention(
    sealed_conversations,
    tmp_path,
    capsys,
):
    panel, rubric, cases, folders, _ = sealed_conversations
    packet_dir = tmp_path / "packet"
    blind = packet_dir / "reviewer.json"
    key = packet_dir / "key.json"
    review = tmp_path / "review.json"
    output = tmp_path / "comparison.json"
    rubric.write_text("Zaktualizowana rubryka", encoding="utf-8")
    blind_args = [
        "blind",
        "--panel",
        str(panel),
        "--base",
        str(folders["base"]),
        "--adapter",
        str(folders["adapter"]),
        "--rubric",
        str(rubric),
        "--output",
        str(packet_dir),
    ]
    assert conversations.main(blind_args) == 0
    key_data = conversations.read(key)
    packet = conversations.read(blind)
    assert conversations.main(blind_args) == 0
    assert conversations.read(key) == key_data
    assert conversations.read(blind) == packet
    grades = []
    for case, (first, second) in zip(cases, [("11", "10"), ("01", "11")], strict=True):
        marks = {"adapter": first, "base": second}
        grades.append(
            {
                "id": case["id"],
                "grades": [
                    {"pass": marks[label], "critical": [], "reason": "Kryterium"}
                    for label in key_data["mapping"][case["id"]]
                ],
            }
        )
    submission = {"bundle_id": packet["bundle_id"], "grades": grades}
    conversations.atomic_json(review, submission)
    args = [
        "compare",
        "--panel",
        str(panel),
        "--base",
        str(folders["base"]),
        "--adapter",
        str(folders["adapter"]),
        "--blind",
        str(blind),
        "--key",
        str(key),
        "--review",
        str(review),
        "--rubric",
        str(rubric),
        "--output",
        str(output),
    ]
    assert conversations.main(args) == 0
    assert conversations.main(args) == 0
    saved = conversations.read(output)
    assert saved["deltas"]["base"]["adapter"] == {
        "first": -1,
        "final": 1,
        "full": 0,
        "turns": 0,
        "gains": ["A"],
        "losses": ["B"],
    }
    assert saved["activation_authorized"] is False
    assert saved["bundle_id"] == packet["bundle_id"]

    second_packet = tmp_path / "second-packet"
    assert conversations.main([*blind_args[:-1], str(second_packet)]) == 0
    other_args = args.copy()
    other_args[other_args.index("--blind") + 1] = str(second_packet / "reviewer.json")
    other_args[other_args.index("--key") + 1] = str(second_packet / "key.json")
    with pytest.raises(SystemExit) as exc:
        conversations.main(other_args)
    assert exc.value.code == 2 and "Review bundle differs" in capsys.readouterr().err

    grade = grades[0]["grades"][0]
    for field, malformed in (
        ("pass", {"0": 0, "1": 1}),
        ("reason", 42),
        ("critical", ""),
    ):
        original = grade[field]
        grade[field] = malformed
        conversations.atomic_json(review, submission)
        with pytest.raises(SystemExit) as exc:
            conversations.main(args)
        assert exc.value.code == 2
        assert "Invalid or unresolved grade" in capsys.readouterr().err
        grade[field] = original
    conversations.atomic_json(review, submission)

    packet["cases"][0]["answers"][0][0]["text"] = "unreviewed text"
    conversations.atomic_json(blind, packet)
    with pytest.raises(SystemExit) as exc:
        conversations.main(args)
    assert exc.value.code == 2 and "Review answers differ" in capsys.readouterr().err
    assert conversations.read(output) == saved
