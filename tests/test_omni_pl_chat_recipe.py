"""Offline contracts for the isolated, configurable Omni worker."""

import json
import re
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.academy import omni_pl_chat_audit as mixture
from scripts.academy import omni_pl_chat_evaluate as evaluator
from scripts.academy import omni_pl_chat_masks as masks
from scripts.academy import omni_pl_chat_p1 as trainer
from scripts.academy.omni_pl_chat_adapter import (
    ADAPTER_CONFIG,
    ADAPTER_WEIGHTS,
    verify_initial_adapter,
)
from scripts.academy.omni_pl_chat_data import read_jsonl, sha256, write_jsonl
from scripts.academy.omni_pl_chat_evaluate import (
    blind_mapping,
    validate_dev_cases,
    verify_adapter,
)
from scripts.academy.omni_pl_chat_masks import SNAPSHOT_PIN
from scripts.academy.omni_pl_chat_p1 import (
    CHECKPOINT_FILES,
    _checkpoint_hashes,
    _load_adapter_tensors,
    _module_inventory,
    _resume_checkpoint,
    _token_trainer_type,
    _write_json,
)
from scripts.academy.omni_pl_chat_recipe import (
    LANGUAGE_TARGET_MODULES,
    P13_LANGUAGE_SELECTOR,
    load_recipe,
    validate_recipe,
)


def test_recipe_overrides_keep_defaults_and_canonicalize_targets(tmp_path):
    path = tmp_path / "recipe.json"
    path.write_text(
        json.dumps(
            {
                "rank": 8,
                "target_modules": ["v_proj", "q_proj"],
                "steps": 5,
                "learning_rate": 0.0001,
                "gradient_accumulation_steps": 4,
            }
        ),
        encoding="utf-8",
    )
    recipe = load_recipe(path)
    assert recipe["rank"] == 8
    assert recipe["alpha"] == 8
    assert recipe["loss_mode"] == "model_default"
    assert recipe["gradient_checkpointing"] is False
    assert recipe["gpu_allocator_reserve_mib"] == 1000
    assert recipe["gpu_step_min_free_mib"] == 600
    assert recipe["target_modules"] == ["q_proj", "v_proj"]
    assert recipe["steps"] == 5
    assert recipe["gradient_accumulation_steps"] == 4
    assert recipe["learning_rate"] == 0.0001


def test_wider_language_targets_canonicalize_without_recipe_changes():
    control = validate_recipe({})
    wide = validate_recipe({"target_modules": list(reversed(LANGUAGE_TARGET_MODULES))})
    assert wide.pop("target_modules") == list(LANGUAGE_TARGET_MODULES)
    assert control.pop("target_modules") == ["q_proj", "v_proj"]
    assert wide == control


def test_gradient_checkpointing_is_explicit_and_boolean():
    enabled = validate_recipe({"gradient_checkpointing": True})
    assert enabled["gradient_checkpointing"] is True
    with pytest.raises(ValueError, match="gradient_checkpointing must be a boolean"):
        validate_recipe({"gradient_checkpointing": "true"})


def test_gpu_headroom_is_bounded_and_step_limit_stays_below_reserve():
    widened = validate_recipe(
        {"gpu_allocator_reserve_mib": 768, "gpu_step_min_free_mib": 384}
    )
    assert (widened["gpu_allocator_reserve_mib"], widened["gpu_step_min_free_mib"]) == (
        768,
        384,
    )
    with pytest.raises(ValueError, match="gpu_allocator_reserve_mib"):
        validate_recipe({"gpu_allocator_reserve_mib": 0})
    with pytest.raises(ValueError, match="GPU step minimum"):
        validate_recipe(
            {"gpu_allocator_reserve_mib": 768, "gpu_step_min_free_mib": 768}
        )


def test_token_loss_accumulation_matches_one_pooled_batch():
    import torch
    from torch import nn

    from scripts.academy.omni_pl_chat_p1 import _collate

    class TinyOmni(nn.Module):
        def __init__(self):
            super().__init__()
            self.weight = nn.Parameter(torch.tensor(0.25))

        def forward(self, input_ids, attention_mask, labels):
            prediction = self.weight * input_ids[:, :-1].float()
            target = labels[:, 1:].clamp_min(0).float()
            mask = labels[:, 1:] != -100
            text_loss = ((prediction - target).square() * mask).sum() / mask.sum()
            return SimpleNamespace(loss=text_loss, text_loss=text_loss, audio_loss=None)

    rows = [
        {"input_ids": [0, 2, 3], "labels": [-100, 1, 2], "attention_mask": [1] * 3},
        {
            "input_ids": [0, 4, 5, 6],
            "labels": [-100, 3, 4, 5],
            "attention_mask": [1] * 4,
        },
    ]
    batches = [_collate([row], 0) for row in rows]
    model = TinyOmni()

    class TrainerBase:
        def __init__(self):
            self.args = SimpleNamespace(world_size=1, n_gpu=0)

    trainer = _token_trainer_type(TrainerBase)()
    total = trainer._get_num_items_in_batch(batches, torch.device("cpu"))
    assert int(total) == 5
    assert trainer.loss_is_scaled_for_ga
    for batch in batches:
        trainer.compute_loss(model, batch, num_items_in_batch=total).backward()
    actual_gradient = model.weight.grad.detach().clone()

    reference_model = TinyOmni()
    pooled = _collate(rows, 0)
    reference_model(**pooled).loss.backward()
    torch.testing.assert_close(actual_gradient.cpu(), reference_model.weight.grad)


def _sampling_rows():
    return [
        {
            "input_ids": [0, *([1] * (i + 1))],
            "labels": [-100, *([1] * (i + 1))],
            "attention_mask": [1] * (i + 2),
            "sampling_pool": "fresh" if i < 5 else "replay",
            "sampling_index": i,
        }
        for i in range(16)
    ]


def test_balanced_recipe_opt_in_preserves_historical_recipes():
    assert "sampling" not in validate_recipe({})
    with pytest.raises(ValueError, match="unsupported sampling"):
        validate_recipe({"sampling": "random-4+4"})
    with pytest.raises(ValueError, match="eight records"):
        validate_recipe({"sampling": "balanced_fresh_replay"})
    recipe = validate_recipe(
        {
            "sampling": "balanced_fresh_replay",
            "microbatch": 2,
            "gradient_accumulation_steps": 4,
        }
    )
    assert recipe["sampling"] == "balanced_fresh_replay"


def test_balanced_preflight_checks_exact_schedule_budget(monkeypatch, tmp_path):
    from transformers import AutoTokenizer

    source = tmp_path / "train.jsonl"
    encoded = _sampling_rows()
    entries = [{"sampling_pool": r["sampling_pool"], "split": "train"} for r in encoded]
    write_jsonl(source, entries)
    monkeypatch.setattr(
        trainer, "verify_snapshot", lambda *args, **kwargs: {"revision": "test"}
    )
    monkeypatch.setattr(trainer, "validate_splits", lambda *args: None)
    monkeypatch.setattr(
        AutoTokenizer, "from_pretrained", lambda *args, **kwargs: object()
    )
    (tmp_path / "chat_template.jinja").write_text("template", encoding="utf-8")
    prepared = iter(
        [{k: r[k] for k in ("input_ids", "labels", "attention_mask")} for r in encoded]
    )
    monkeypatch.setattr(trainer, "masked_example", lambda *args: next(prepared))
    recipe = validate_recipe(
        {
            "sampling": "balanced_fresh_replay",
            "gradient_accumulation_steps": 8,
            "steps": 8,
        }
    )
    sampler, plan = trainer._balanced_setup(encoded, recipe)
    tokens = plan[-1].cumulative_tokens
    assert tokens < 16 * 8 * 8
    _, _, result, observations = trainer._prepare_inputs(
        tmp_path,
        source,
        {**recipe, "max_supervised_tokens": tokens},
        legacy=False,
        preflight=True,
    )
    assert result == encoded
    assert observations["planned_supervised_tokens"] == tokens
    assert observations["sampling_updates_per_epoch"] == sampler.updates_per_epoch
    with pytest.raises(ValueError, match="token budget at update 8"):
        sampler.plan(list(range(1, 17)), 8, tokens - 1)
    with pytest.raises(ValueError, match="at least four"):
        trainer._BalancedSampler(["fresh", "replay"], 42)
    with pytest.raises(ValueError, match="sampling_pool"):
        trainer._BalancedSampler(["fresh", None], 42)


@pytest.mark.parametrize("loss_mode", ["model_default", "supervised_token"])
def test_balanced_dataloader_measures_epochs_and_resumes_without_training(
    tmp_path, loss_mode
):
    import torch
    from transformers import Trainer, TrainingArguments

    accelerate = pytest.importorskip("accelerate")
    cpu = torch.device("cpu")
    rows = _sampling_rows()
    recipe = validate_recipe(
        {
            "sampling": "balanced_fresh_replay",
            "microbatch": 2,
            "gradient_accumulation_steps": 4,
            "steps": 9,
            "loss_mode": loss_mode,
        }
    )

    def prepare():
        sampler, plan = trainer._balanced_setup(rows, recipe)
        args = TrainingArguments(
            output_dir=str(tmp_path),
            use_cpu=True,
            max_steps=recipe["steps"],
            per_device_train_batch_size=2,
            gradient_accumulation_steps=4,
            remove_unused_columns=False,
            seed=42,
            report_to="none",
        )
        base = Trainer if loss_mode == "model_default" else _token_trainer_type(Trainer)
        cls = trainer._balanced_trainer_type(base, sampler, plan)
        return (
            cls(
                model=torch.nn.Linear(1, 1),
                args=args,
                train_dataset=rows,
                data_collator=lambda batch: trainer._collate(batch, 0),
            ),
            sampler,
            plan,
        )

    def consume(worker, stream, expected):
        batches, num_items = worker.get_batch_samples(stream, 4, cpu)
        assert all("sampling_indices" not in batch for batch in batches)
        assert sum(
            int(trainer._supervised_token_count(b["labels"])) for b in batches
        ) == sum(len(rows[i]["labels"]) - 1 for i in expected.indices)
        assert len(set(expected.indices)) == 8
        assert [rows[i]["sampling_pool"] for i in expected.indices] == [
            "fresh",
            "replay",
        ] * 4
        if loss_mode == "supervised_token":
            assert int(num_items) == expected.fresh_tokens + expected.replay_tokens
        worker.state.global_step += 1
        worker.log({"loss": 0.1})
        assert {
            k: worker.state.log_history[-1][k] for k in expected.metrics()
        } == expected.metrics()

    worker, sampler, plan = prepare()
    assert sampler.updates_per_epoch == 3
    worker.log({"train_runtime": 0.0})
    loader = worker.get_train_dataloader()
    for epoch in range(3):
        loader.set_epoch(epoch)
        stream = iter(loader)
        for expected in plan[3 * epoch : 3 * (epoch + 1)]:
            consume(worker, stream, expected)
        assert next(stream, None) is None
    assert worker.optimizer is None

    resumed, _, _ = prepare()
    resumed.state.global_step = 4
    # Transformers 5.22.2 wraps the resumed loader before setting its epoch.
    loader = accelerate.skip_first_batches(resumed.get_train_dataloader(), 4)
    loader.set_epoch(1)
    underlying_sampler = getattr(loader.batch_sampler, "batch_sampler", None)
    if hasattr(underlying_sampler, "set_epoch"):
        underlying_sampler.set_epoch(1)
    stream = iter(loader)
    for expected in plan[4:6]:
        consume(resumed, stream, expected)
    assert resumed.state.global_step == 6
    assert resumed.get_batch_samples(stream, 4, cpu) == ([], None)
    assert resumed.state.global_step == 6

    corrupt, _, _ = prepare()
    batches = [
        trainer._collate([rows[i] for i in plan[0].indices[start : start + 2]], 0)
        for start in range(0, 8, 2)
    ]
    batches[0]["sampling_indices"] = batches[0]["sampling_indices"].flip(0)
    stream = iter(batches)
    with pytest.raises(RuntimeError, match="sample order differs at update 1"):
        corrupt.get_batch_samples(stream, 4, cpu)

    batches = [
        trainer._collate([rows[i] for i in plan[0].indices[start : start + 2]], 0)
        for start in range(0, 8, 2)
    ]
    batches[0]["labels"][0, 1] = -100
    stream = iter(batches)
    with pytest.raises(RuntimeError, match="token counts differ at update 1"):
        corrupt.get_batch_samples(stream, 4, cpu)


def test_language_inventory_excludes_other_modalities():
    from torch import nn

    model = nn.Module()
    model.model = nn.Module()
    model.model.language_model = nn.Module()
    model.model.language_model.layers = nn.ModuleList([nn.Module()])
    model.model.language_model.layers[0].q_proj = nn.Linear(2, 3)
    model.model.language_model.layers[0].w1 = nn.Linear(3, 4)
    model.model.vision_model = nn.Module()
    model.model.vision_model.q_proj = nn.Linear(2, 3)

    inventory = _module_inventory(
        model, re.compile(r"model\.language_model\..*\.(q_proj|w1)")
    )
    assert [
        (item["name"], item["group"], item["weight_shape"]) for item in inventory
    ] == [
        ("model.language_model.layers.0.q_proj", "attention", [3, 2]),
        ("model.language_model.layers.0.w1", "mlp", [4, 3]),
    ]
    assert sum(item["weight_parameters"] for item in inventory) == 18


@pytest.mark.parametrize(
    "recipe",
    [
        {"target_modules": ["q_proj", "lm_head"]},
        {"target_modules": [".*"]},
        {"target_modules": P13_LANGUAGE_SELECTOR},
        {"target_modules": ["q_proj", "q_proj"]},
        {"loss_mode": "unknown"},
        {"rank": True},
        {"rank": 65},
        {"learning_rate": float("nan")},
        {"save_every": 9},
        {"warmup_steps": 8},
        {"seed": -1},
        {"train_sha256": "not a digest"},
        {"max_supervised_tokens": 0},
        {"gradient_accumulation_steps": 100},
        {"lr_scheduler_type": "custom"},
        {"output_dir": "/somewhere"},
    ],
)
def test_invalid_recipe_fails_before_model_loading(recipe):
    with pytest.raises(ValueError):
        validate_recipe(recipe)


def _checkpoint(root: Path, step: int) -> Path:
    path = root / f"checkpoint-{step}"
    path.mkdir()
    for name in CHECKPOINT_FILES:
        (path / name).write_text("fixture", encoding="utf-8")
    (path / "trainer_state.json").write_text(
        json.dumps({"global_step": step}), encoding="utf-8"
    )
    _write_json(path / "hashes.json", _checkpoint_hashes(path))
    return path


def test_resume_uses_latest_sealed_step_and_rejects_tampering(tmp_path):
    _checkpoint(tmp_path, 2)
    current = _checkpoint(tmp_path, 4)
    (tmp_path / "checkpoint-6").mkdir()
    assert _resume_checkpoint(tmp_path, 8) == current
    with pytest.raises(ValueError, match="step budget"):
        _resume_checkpoint(tmp_path, 3)
    with pytest.raises(ValueError, match="step budget"):
        _resume_checkpoint(tmp_path, 4)
    (current / "optimizer.pt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="saved receipt"):
        _resume_checkpoint(tmp_path, 8)


def test_pruned_optimizer_keeps_adapter_evaluable_but_blocks_resume(tmp_path):
    path = _checkpoint(tmp_path, 2)
    (path / "optimizer.pt").unlink()
    assert verify_adapter(path)["adapter_model.safetensors"] == sha256(
        path / "adapter_model.safetensors"
    )
    with pytest.raises(ValueError, match="missing verified training state"):
        _resume_checkpoint(tmp_path, 8)
    (path / "adapter_model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="saved receipt"):
        verify_adapter(path)


def test_evaluation_detects_adapter_loaded_with_wrong_values(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    safetensors = pytest.importorskip("safetensors.torch")
    tensor_name = "layer.lora_B.weight"
    loaded = {tensor_name: torch.tensor([[2.0]])}
    peft = SimpleNamespace(
        get_peft_model_state_dict=Mock(return_value=loaded),
    )
    monkeypatch.setitem(sys.modules, "peft", peft)
    safetensors.save_file(loaded, tmp_path / ADAPTER_WEIGHTS)
    model = object()
    assert evaluator._verify_loaded_adapter(model, "checkpoint-145", tmp_path) == 1
    peft.get_peft_model_state_dict.assert_called_once_with(
        model, adapter_name="checkpoint-145"
    )
    loaded[tensor_name] = torch.zeros_like(loaded[tensor_name])
    with pytest.raises(ValueError, match="loaded adapter tensor differs"):
        evaluator._verify_loaded_adapter(model, "checkpoint-145", tmp_path)


def test_receipt_cannot_be_partially_published_or_replaced(tmp_path):
    path = tmp_path / "receipt.json"
    with pytest.raises(ValueError):
        _write_json(path, {"score": float("nan")})
    assert not path.exists()
    _write_json(path, {"score": 1})
    with pytest.raises(FileExistsError):
        _write_json(path, {"score": 2})
    assert json.loads(path.read_text()) == {"score": 1}
    assert list(tmp_path.iterdir()) == [path]


def _dev_case():
    return {
        "record_id": "dev-1",
        "group_id": "dev-group-1",
        "language": "pl",
        "split": "dev",
        "task": "natural",
        "messages": [{"role": "user", "content": "Podaj nazwę miesiąca."}],
        "criteria": [
            {"id": "answer", "kind": "content", "description": "Nazwa miesiąca."},
        ],
    }


def test_evaluation_requires_dev_and_a_defined_content_rubric():
    case = _dev_case()
    validate_dev_cases([case])
    overlong = {**case, "task": "a" * 129}
    with pytest.raises(ValueError, match="requires a task name"):
        validate_dev_cases([overlong])
    with pytest.raises(ValueError, match="only the dev split"):
        validate_dev_cases([{**case, "split": "pilot"}])
    with pytest.raises(ValueError, match="requires a content criterion"):
        validate_dev_cases(
            [
                {
                    **case,
                    "criteria": [
                        {"id": "format", "kind": "format", "description": "Text"}
                    ],
                }
            ]
        )
    with pytest.raises(ValueError, match="invalid rubric criterion"):
        validate_dev_cases([{**case, "criteria": case["criteria"] * 2}])


def test_blinding_requires_comparable_distinct_variants():
    cases = [_dev_case()]
    variants = ["base", "checkpoint-2"]
    mapping = blind_mapping(cases, variants)
    assert mapping == blind_mapping(cases, variants)
    assert set(mapping["dev-1"]) == {"A", "B"}
    assert set(mapping["dev-1"].values()) == set(variants)
    for labels in (
        ["checkpoint-1", "checkpoint-2"],
        ["base", "base"],
        ["base", "../x"],
    ):
        with pytest.raises(ValueError, match="distinct checkpoint labels"):
            blind_mapping(cases, labels)


def test_generation_resumes_only_missing_predictions_and_blinds_complete_result(
    tmp_path, monkeypatch
):
    first = _dev_case()
    second = {**first, "record_id": "dev-2", "group_id": "dev-group-2"}
    cases = [first, second]
    variants = ["base", "checkpoint-2"]
    mapping = {
        "dev-1": {"B": "base", "A": "checkpoint-2"},
        "dev-2": {"A": "base", "B": "checkpoint-2"},
    }
    identity = {"dev": "dev-hash", "base": "base-hash", "adapter": "adapter-hash"}
    progress = evaluator.GenerationProgress(tmp_path, identity, mapping)
    backbone = SimpleNamespace(can_use_lfm3_conv=lambda: True)
    base = SimpleNamespace(
        model=SimpleNamespace(language_model=object()),
        generation_config=SimpleNamespace(eos_token_id=99),
        config=SimpleNamespace(text_end_token_id=100),
    )
    model = Mock()
    model.disable_adapter.side_effect = nullcontext
    monkeypatch.setitem(
        sys.modules, "torch", SimpleNamespace(inference_mode=nullcontext)
    )
    monkeypatch.setattr(evaluator, "import_module", lambda _: backbone)
    cached = {"response": {"text": "cached", "finish": "stop", "error": None}}
    fresh = {"response": {"text": "fresh", "finish": "stop", "error": None}}
    interrupted = Mock(side_effect=[cached, TimeoutError])
    monkeypatch.setattr(evaluator, "_predict", interrupted)
    with pytest.raises(TimeoutError):
        evaluator._generate(progress, base, model, None, cases, variants)
    assert not (tmp_path / "blind.jsonl").exists()

    resumed = evaluator.GenerationProgress(tmp_path, identity, mapping)
    assert resumed.reused == 1
    assert resumed.missing(cases, "base") == [second]
    predict = Mock(return_value=fresh)
    monkeypatch.setattr(evaluator, "_predict", predict)
    evaluator._generate(resumed, base, model, None, cases, variants)
    assert predict.call_count == 3
    resumed.publish(tmp_path, cases, variants)

    raw = read_jsonl(tmp_path / "raw.jsonl")
    assert [(row["case"], row["model"]) for row in raw] == [
        (case["record_id"], tag) for tag in variants for case in cases
    ]
    assert raw[0]["response"] == cached["response"]
    blind = read_jsonl(tmp_path / "blind.jsonl")
    assert [row["case"] for row in blind] == cases
    for row in blind:
        assert set(row) == {"case", "answers"}
        assert list(row["answers"]) == ["A", "B"]
    assert blind[0]["answers"]["B"] == cached["response"]


def test_generation_progress_requires_same_identity_and_valid_seal(tmp_path):
    cases = [_dev_case()]
    mapping = blind_mapping(cases, ["base", "checkpoint-2"])
    identity = {"dev": "dev-hash", "protocol": "protocol-hash"}
    progress = evaluator.GenerationProgress(tmp_path, identity, mapping)
    progress.save(("dev-1", "base"), {"response": {"text": "original"}})
    changed = evaluator.GenerationProgress(
        tmp_path, {**identity, "protocol": "changed"}, mapping
    )
    assert changed.reused == 0
    assert changed.missing(cases, "base") == cases

    receipt = next(progress.directory.glob("*.json"))
    data = json.loads(receipt.read_text())
    data["row"]["response"]["text"] = "altered"
    receipt.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="differs from its seal"):
        evaluator.GenerationProgress(tmp_path, identity, mapping)


def _initial_adapter_fixture(root: Path, **changes):
    pin = json.loads(SNAPSHOT_PIN.read_text())
    config = {
        "base_model_name_or_path": "/inputs/model",
        "bias": "none",
        "lora_alpha": 8,
        "lora_dropout": 0.05,
        "peft_type": "LORA",
        "r": 4,
        "target_modules": P13_LANGUAGE_SELECTOR,
        "task_type": "CAUSAL_LM",
        **changes,
    }
    (root / ADAPTER_CONFIG).write_text(json.dumps(config), encoding="utf-8")
    (root / ADAPTER_WEIGHTS).write_bytes(b"fixture weights")
    receipt = {
        "schema_version": 1,
        "adapter_id": "p13-145",
        "model": pin["repo"],
        "revision": pin["revision"],
        "snapshot_sha256": sha256(SNAPSHOT_PIN),
        "config_sha256": sha256(root / ADAPTER_CONFIG),
        "weights_sha256": sha256(root / ADAPTER_WEIGHTS),
    }
    recipe = validate_recipe(
        {
            "target_modules": list(LANGUAGE_TARGET_MODULES),
            "dropout": 0.05,
        }
    )
    return receipt, recipe


def test_initial_adapter_binds_both_files_to_pinned_base(tmp_path):
    receipt, recipe = _initial_adapter_fixture(tmp_path)
    assert verify_initial_adapter(tmp_path, receipt, recipe)["r"] == 4
    wrong_base = {**receipt, "snapshot_sha256": "0" * 64}
    with pytest.raises(ValueError, match="identity_invalid"):
        verify_initial_adapter(tmp_path, wrong_base, recipe)
    with pytest.raises(ValueError, match="recipe_mismatch"):
        verify_initial_adapter(tmp_path, receipt, {**recipe, "alpha": 9})
    outside = tmp_path / "outside.safetensors"
    outside.write_bytes((tmp_path / ADAPTER_WEIGHTS).read_bytes())
    (tmp_path / ADAPTER_WEIGHTS).unlink()
    (tmp_path / ADAPTER_WEIGHTS).symlink_to(outside)
    with pytest.raises(ValueError, match="file_invalid"):
        verify_initial_adapter(tmp_path, receipt, recipe)
    (tmp_path / ADAPTER_WEIGHTS).unlink()
    (tmp_path / ADAPTER_WEIGHTS).write_bytes(b"changed")
    with pytest.raises(ValueError, match="adapter_changed"):
        verify_initial_adapter(tmp_path, receipt, recipe)


@pytest.mark.parametrize(
    "changes,error",
    [
        ({"use_dora": True}, "config_unsupported"),
        ({"modules_to_save": ["audio_head"]}, "config_unsupported"),
        ({"unrecognized_variant": True}, "config_unsupported"),
        ({"target_modules": ["q_proj", "v_proj"]}, "modules_mismatch"),
        (
            {"target_modules": P13_LANGUAGE_SELECTOR.replace("w3", "audio")},
            "modules_mismatch",
        ),
        (
            {"target_modules": P13_LANGUAGE_SELECTOR.replace("w3", "w2")},
            "modules_mismatch",
        ),
        ({"base_model_name_or_path": "/unverified/snapshot"}, "recipe_mismatch"),
        ({"revision": "unpinned"}, "recipe_mismatch"),
        ({"lora_dropout": 0.0}, "recipe_mismatch"),
    ],
)
def test_initial_adapter_rejects_unsupported_config(tmp_path, changes, error):
    receipt, recipe = _initial_adapter_fixture(tmp_path, **changes)
    with pytest.raises(ValueError, match=error):
        verify_initial_adapter(tmp_path, receipt, recipe)


def test_initial_adapter_checks_complete_state_shapes_values_and_actual_load(
    tmp_path, monkeypatch
):
    torch = pytest.importorskip("torch")
    peft = pytest.importorskip("peft")
    safe = pytest.importorskip("safetensors.torch")
    base = torch.nn.Sequential(torch.nn.Linear(8, 8, bias=False))
    model = peft.get_peft_model(
        base, peft.LoraConfig(r=2, lora_alpha=8, target_modules=["0"])
    )
    original = peft.get_peft_model_state_dict(model)
    keys = sorted(original)
    expected = {
        name: torch.full_like(original[name], idx + 1.0)
        for idx, name in enumerate(keys)
    }
    weights = tmp_path / ADAPTER_WEIGHTS
    safe.save_file(expected, weights)
    assert _load_adapter_tensors(model, weights) == len(expected)
    loaded = peft.get_peft_model_state_dict(model)
    assert all(torch.equal(loaded[name], tensor) for name, tensor in expected.items())

    cases = (
        ({keys[0]: expected[keys[0]]}, "names_mismatch"),
        ({**expected, keys[0]: torch.zeros((1,))}, "shape_or_dtype"),
        (
            {
                **expected,
                keys[0]: torch.zeros_like(expected[keys[0]], dtype=torch.int32),
            },
            "shape_or_dtype",
        ),
        (
            {**expected, keys[0]: torch.full_like(expected[keys[0]], float("nan"))},
            "nonfinite",
        ),
    )
    for tensors, reason in cases:
        safe.save_file(tensors, weights)
        with pytest.raises(ValueError, match=reason):
            _load_adapter_tensors(model, weights)

    monkeypatch.setattr(peft, "set_peft_model_state_dict", Mock())
    safe.save_file({name: tensor + 1 for name, tensor in expected.items()}, weights)
    with pytest.raises(ValueError, match="load_mismatch"):
        _load_adapter_tensors(model, weights)


def _audit_inputs(root: Path):
    def train_row(case_id, messages):
        return {
            "record_id": case_id,
            "group_id": case_id,
            "split": "train",
            "language": "pl",
            "task": "uninformative-profile-tag",
            "messages": messages,
            "supervision": [len(messages) - 1],
            "quality_status": "accepted",
            "source_repo": "fixture",
            "source_revision": "v1",
            "source_record_id": case_id,
            "license": "fixture",
            "review_note": "checked",
        }

    dev = _dev_case()
    duplicate_conversation = [
        {"role": "system", "content": "Instrukcja."},
        {"role": "user", "content": "  ＰＯＤＡＪ nazwę miesiąca."},
        {"role": "assistant", "content": "Marzec."},
    ]
    train = [
        train_row("train-1", duplicate_conversation),
        train_row("train-2", duplicate_conversation),
        train_row(
            "train-3",
            [
                {"role": "user", "content": "Wymyśl pytanie."},
                {"role": "assistant", "content": "Podaj nazwę miesiąca."},
                {"role": "user", "content": "Podaj rok."},
                {"role": "assistant", "content": "2026."},
            ],
        ),
    ]
    taxonomy = {
        "schema_version": 1,
        "records": {
            "train-1": {"group": "replay", "skill": "update"},
            "train-2": {"group": "fresh", "skill": "update"},
            "train-3": {"group": "fresh", "skill": "dialogue"},
        },
    }
    train_path, dev_path, taxonomy_path = (
        root / name for name in ("train", "dev", "taxonomy")
    )
    write_jsonl(train_path, train)
    write_jsonl(dev_path, [dev])
    _write_json(taxonomy_path, taxonomy)
    return train_path, dev_path, taxonomy_path


def _mask_fixture(monkeypatch):
    class Tokenizer:
        @staticmethod
        def from_pretrained(*args, **kwargs):
            assert kwargs["local_files_only"]
            assert not kwargs["trust_remote_code"]
            return object()

    pin = json.loads(SNAPSHOT_PIN.read_text())
    monkeypatch.setitem(
        sys.modules, "transformers", SimpleNamespace(AutoTokenizer=Tokenizer)
    )
    monkeypatch.setattr(masks, "verify_snapshot", lambda _snapshot: pin)
    monkeypatch.setattr(masks, "version", lambda _package: "fixture")

    def fixture_mask(tokenizer, template, row, max_tokens):
        assert template == "template"
        assert max_tokens == 128
        n = int(row["record_id"][-1])
        return {
            "input_ids": [1] * (8 + n),
            "labels": [-100] * 8 + [1] * n,
        }

    monkeypatch.setattr(masks, "masked_example", fixture_mask)


def test_mixture_audit_counts_masks_separately_from_label_and_reports_exact_matches(
    tmp_path, monkeypatch
):
    _mask_fixture(monkeypatch)
    (tmp_path / "chat_template.jinja").write_text("template", encoding="utf-8")
    paths = _audit_inputs(tmp_path)
    report = mixture.build_audit(tmp_path, *paths, 128)
    assert report == mixture.build_audit(tmp_path, *paths, 128)
    assert report["totals"] == {
        "records": 3,
        "supervised_tokens": 6,
        "input_tokens": 30,
        "max_input_tokens": 11,
        "max_supervised_tokens": 3,
    }
    assert report["groups"]["replay"]["supervised_tokens"] == 1
    assert report["groups"]["fresh"]["supervised_tokens"] == 5
    assert report["skills"]["dialogue"]["replay"]["records"] == 0
    assert report["skills"]["update"]["fresh"]["records"] == 1
    assert report["leakage"] == {
        "normalization": "nfkc_casefold_whitespace_v1",
        "supervised_prefix_matches": 1,
        "final_user_matches": 1,
        "duplicate_train_records": 1,
    }
    without_user_match = read_jsonl(paths[0])[-1:]
    isolated = mixture.leakage_counts(without_user_match, read_jsonl(paths[1]))
    assert isolated["final_user_matches"] == isolated["supervised_prefix_matches"] == 0
    assert report["taxonomy_sha256"] == sha256(paths[-1])
    assert set(report["tokenization"]) == {
        "template_sha256",
        "tokenizer_sha256",
        "tokenizer_config_sha256",
        "model_config_sha256",
        "transformers",
        "tokenizers",
        "max_tokens",
    }
    serialized = json.dumps(report)
    assert all(value not in serialized for value in ("Marzec", "train-1", "dev-1"))


@pytest.mark.parametrize(
    "fault, message",
    [
        ("missing", "label exactly"),
        ("invalid-skill", "skill slug"),
        ("duplicate-json-key", "duplicate keys"),
        ("holdout", "only the dev split"),
        ("identity-overlap", "disjoint record and group IDs"),
    ],
)
def test_mixture_audit_fails_before_tokenizing_invalid_sources(
    tmp_path, monkeypatch, fault, message
):
    train_path, dev_path, taxonomy_path = _audit_inputs(tmp_path)
    forbidden = Mock()
    monkeypatch.setattr(mixture, "audit", forbidden)
    if fault == "holdout":
        dev_path.write_text(
            dev_path.read_text().replace('"dev"', '"pilot"'), encoding="utf-8"
        )
    elif fault == "identity-overlap":
        dev_path.write_text(
            dev_path.read_text().replace("dev-group-1", "train-1"), encoding="utf-8"
        )
    else:
        sidecar = json.loads(taxonomy_path.read_text())
        if fault == "missing":
            sidecar["records"].pop("train-1")
        elif fault == "invalid-skill":
            sidecar["records"]["train-1"]["skill"] = "This may be private text"
        else:
            record = json.dumps(sidecar["records"]["train-1"])
            taxonomy_path.write_text(
                '{"schema_version":1,"records":{"train-1":'
                + record
                + ',"train-1":'
                + record
                + "}}",
                encoding="utf-8",
            )
        if fault != "duplicate-json-key":
            taxonomy_path.write_text(json.dumps(sidecar), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        mixture.build_audit(tmp_path, train_path, dev_path, taxonomy_path, 128)
    forbidden.assert_not_called()


def test_mixture_audit_rejects_excess_distinct_skills_before_tokenization(
    tmp_path, monkeypatch
):
    train_path, dev_path, taxonomy_path = _audit_inputs(tmp_path)
    train_row = read_jsonl(train_path)[0]
    record_ids = [f"train-{i}" for i in range(mixture.MAX_AUDIT_SKILLS + 1)]
    labels = {
        key: {"group": "replay", "skill": f"skill-{i}"}
        for i, key in enumerate(record_ids)
    }
    train_path.unlink()
    write_jsonl(train_path, [{**train_row, "record_id": key} for key in record_ids])
    taxonomy = {"schema_version": 1, "records": labels}

    mask_audit = Mock()
    monkeypatch.setattr(mixture, "audit", mask_audit)
    taxonomy_path.write_text(json.dumps(taxonomy), encoding="utf-8")
    with pytest.raises(ValueError, match="at most 128 skills"):
        mixture.build_audit(tmp_path, train_path, dev_path, taxonomy_path, 128)
    mask_audit.assert_not_called()

    labels[record_ids[-1]]["skill"] = labels[record_ids[0]]["skill"]
    taxonomy_path.write_text(json.dumps(taxonomy), encoding="utf-8")
    assert mixture.read_taxonomy(taxonomy_path, set(record_ids)) == labels


def test_mixture_audit_rejects_sources_changed_after_masking(tmp_path, monkeypatch):
    _mask_fixture(monkeypatch)
    (tmp_path / "chat_template.jinja").write_text("template", encoding="utf-8")
    paths = _audit_inputs(tmp_path)
    real_audit = mixture.audit

    def tamper(*args):
        result = real_audit(*args)
        paths[-1].write_text("changed", encoding="utf-8")
        return result

    monkeypatch.setattr(mixture, "audit", tamper)
    with pytest.raises(ValueError, match="changed during"):
        mixture.build_audit(tmp_path, *paths, 128)


def test_preflight_receipt_exposes_actual_mask_totals(monkeypatch):
    monkeypatch.setattr(trainer, "_verify_boundary", Mock())
    monkeypatch.setattr(trainer, "version", lambda package: "fixture")
    observed = {"records": 2, "supervised_tokens": 3, "train_sha256": "fixture"}
    encoded = [
        {"input_ids": [0, 1, 2], "labels": [-100, 1, 2]},
        {"input_ids": [0, 1], "labels": [-100, 1]},
    ]
    monkeypatch.setattr(
        trainer,
        "_prepare_inputs",
        lambda *args, **kwargs: (
            {"repo": "Omni", "revision": "fixture"},
            None,
            encoded,
            observed,
        ),
    )
    publish = Mock()
    monkeypatch.setattr(trainer, "_write_json", publish)
    trainer.run("preflight")
    _, report = publish.call_args.args
    assert report["input_tokens"] == 5
    assert report["max_input_tokens"] == 3
    assert report["max_supervised_tokens"] == 2
    assert {name: report[name] for name in observed} == observed


def _dialogue_cases():
    return [
        {
            **_dev_case(),
            "record_id": f"turn-{index}",
            "group_id": "one-dialogue",
            "dialogue": {"id": "conversation", "turn_index": index},
            "messages": [{"role": "user", "content": f"Pytanie {index}"}],
        }
        for index in range(1, 5)
    ]


def test_dialogue_validation_requires_complete_own_history_chain():
    cases = _dialogue_cases()
    validate_dev_cases(cases)
    for broken in (cases[:3], [cases[1], cases[0], *cases[2:]]):
        with pytest.raises(ValueError, match="dialogue"):
            validate_dev_cases(broken)
    cases[1]["messages"] = [
        {"role": "user", "content": "Gotowy prompt"},
        {"role": "assistant", "content": "Wzorcowa odpowiedź"},
        {"role": "user", "content": "Kolejne pytanie"},
    ]
    with pytest.raises(ValueError, match="current user"):
        validate_dev_cases(cases)


def test_dialogue_retry_preserves_each_arms_actual_responses(tmp_path, monkeypatch):
    from scripts.academy.omni_pl_chat_dialogue import answer_context

    cases = _dialogue_cases()
    variants = ["base", "checkpoint-2"]
    mapping = blind_mapping(cases, variants)
    identity = {"protocol": "own-history-v1"}
    progress = evaluator.GenerationProgress(tmp_path, identity, mapping)
    base = SimpleNamespace(
        model=SimpleNamespace(language_model=object()),
        generation_config=SimpleNamespace(eos_token_id=99),
        config=SimpleNamespace(text_end_token_id=100),
    )
    model = Mock()
    model.disable_adapter.side_effect = nullcontext
    monkeypatch.setitem(
        sys.modules, "torch", SimpleNamespace(inference_mode=nullcontext)
    )
    monkeypatch.setattr(
        evaluator,
        "import_module",
        lambda _: SimpleNamespace(can_use_lfm3_conv=lambda: True),
    )

    def prediction(text):
        return {"response": {"text": text, "finish": "stop", "error": None}}

    monkeypatch.setattr(
        evaluator,
        "_predict",
        Mock(side_effect=[prediction("Moja błędna odpowiedź"), TimeoutError]),
    )
    with pytest.raises(TimeoutError):
        evaluator._generate(progress, base, model, None, cases, variants)
    resumed = evaluator.GenerationProgress(tmp_path, identity, mapping)
    predict = Mock(side_effect=[prediction(f"Odpowiedź {i}") for i in range(7)])
    monkeypatch.setattr(evaluator, "_predict", predict)
    evaluator._generate(resumed, base, model, None, cases, variants)
    assert predict.call_count == 7
    assert predict.call_args_list[0].args[2][1]["content"] == "Moja błędna odpowiedź"
    assert predict.call_args_list[3].args[2] == cases[0]["messages"]
    assert predict.call_args_list[4].args[2][1]["content"] == "Odpowiedź 3"
    resumed.publish(tmp_path, cases, variants)
    blind = read_jsonl(tmp_path / "blind.jsonl")
    label = next(label for label, tag in mapping["turn-2"].items() if tag == "base")
    answer = blind[1]["answers"][label]
    assert answer_context(cases[1], answer)[1]["content"] == "Moja błędna odpowiedź"
    with pytest.raises(ValueError, match="verified history"):
        answer_context(cases[1], {**answer, "history_sha256": "wrong"})
    # Re-sealing a later turn cannot hide a changed predecessor.
    cached = resumed.rows["turn-1", "base"]
    resumed.rows["turn-1", "base"] = {
        **cached,
        "response": prediction("changed")["response"],
    }
    with pytest.raises(ValueError, match="predecessors"):
        resumed.publish(tmp_path / "other", cases, variants)


def test_own_history_survives_reblinding_and_reaches_semantic_reviewer():
    from scripts.academy.omni_pl_chat_dialogue import DialogueHistory, blind_answer
    from venom_core.services.training_experiments.local_semantic_judge import _material

    cases = _dialogue_cases()
    state = DialogueHistory()
    first = {
        "case": "turn-1",
        "model": "base",
        "label": "A",
        "response": {
            "text": "Moje poprzednie ustalenie",
            "finish": "stop",
            "error": None,
        },
        **state.context(cases[0]),
    }
    state.remember(cases[0], first, state.context(cases[0]))
    context = state.context(cases[1])
    second = {
        "response": {"text": "Wynik po korekcie", "finish": "stop", "error": None},
        **context,
    }
    answer = blind_answer(second)
    packet = _material({}, cases[1], answer)
    assert packet["messages"][1]["content"] == "Moje poprzednie ustalenie"
    reblinded = DialogueHistory()
    reblinded.remember(cases[0], {**first, "label": "B"}, reblinded.context(cases[0]))
    assert reblinded.context(cases[1]) == context
    with pytest.raises(ValueError, match="verified history"):
        _material({}, cases[1], second["response"])
