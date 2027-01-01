"""Regression tests for native multi_runtime probes and vocabulary IDs."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from services.multi_runtime.introspection import extract_logits_top, run_native_probe


class _FakeTokenizer:
    def convert_ids_to_tokens(self, token_ids):
        return [f"TOK_{token_id}" for token_id in token_ids]


def test_extract_logits_top_decodes_vocab_token_ids() -> None:
    torch = pytest.importorskip("torch")
    logits = torch.tensor([0.1, 2.0, 1.5, -0.4], dtype=torch.float32)
    result = extract_logits_top(
        logits_vector=logits,
        top_k=3,
        tokenizer=_FakeTokenizer(),
    )

    assert len(result) == 3
    assert result[0]["token_index"] == 1
    assert result[0]["token"] == "TOK_1"
    assert result[1]["token_index"] == 2
    assert result[1]["token"] == "TOK_2"
    assert result[0]["probability"] == pytest.approx(logits.softmax(dim=-1)[1].item())
    assert sum(item["probability"] for item in result) < 1.0


@pytest.fixture
def tiny_gemma():
    torch = pytest.importorskip("torch")
    transformers = pytest.importorskip("transformers")
    config_class = getattr(transformers, "Gemma4TextConfig", None)
    model_class = getattr(transformers, "Gemma4ForCausalLM", None)
    if config_class is None or model_class is None:
        pytest.skip("Installed Transformers does not include Gemma4")
    with torch.random.fork_rng():
        torch.manual_seed(7)
        config = config_class(
            vocab_size=32,
            hidden_size=16,
            intermediate_size=32,
            num_hidden_layers=2,
            num_attention_heads=2,
            num_key_value_heads=1,
            head_dim=8,
            max_position_embeddings=128,
            vocab_size_per_layer_input=32,
            hidden_size_per_layer_input=4,
            layer_types=["sliding_attention", "full_attention"],
            sliding_window=16,
            final_logit_softcapping=3.0,
        )
        model = model_class(config).eval()
    return model


def _probe(model, mode, **kwargs):
    params = {
        "model": model,
        "processor": SimpleNamespace(tokenizer=_FakeTokenizer()),
        "mode": mode,
        "requested_layers": [1, 2],
        "prompt": "analysis",
        "top_k": 3,
        "max_layers": 8,
        "max_heads": 2,
        "max_tokens": 20,
        "width": 8,
        "input_token_ids": [2, 3, 4],
        "output_token_ids": [5, 6],
        "target_output_token_index": 1,
    }
    params.update(kwargs)
    return run_native_probe(**params)


def test_native_hidden_and_attention_hooks_use_correct_block_indices(tiny_gemma):
    model = tiny_gemma
    original_backend = model.model.config._attn_implementation
    hidden, _, _ = _probe(model, "hidden")
    assert [row["layer"] for row in hidden["layers"]] == [1, 2]
    for layer in hidden["layers"]:
        assert len(layer["hidden_slice"]) == 8
        assert len(layer["mlp_slice"]) == 8
        assert len(layer["residual_slice"]) == 8
        assert layer["mlp_slice"] != layer["residual_slice"]
    assert hidden["tokenization"]["tokens_preview"] == [
        "TOK_2",
        "TOK_3",
        "TOK_4",
        "TOK_5",
    ]

    attention, _, _ = _probe(model, "attention")
    assert [row["layer"] for row in attention["layers"]] == [1, 2]
    for layer in attention["layers"]:
        assert [head["head"] for head in layer["heads"]] == [0, 1]
        assert layer["heads"][0]["links"] != layer["heads"][1]["links"]
        for head in layer["heads"]:
            assert all(link["from_index"] == 3 for link in head["links"])
            assert 0.0 <= sum(link["weight"] for link in head["links"]) <= 1.00001
    assert model.model.config._attn_implementation == original_backend
    selected, _, _ = _probe(model, "attention", requested_heads=[1])
    assert [row["heads"][0]["head"] for row in selected["layers"]] == [1, 1]
    with pytest.raises(RuntimeError, match="attention_head_out_of_range"):
        _probe(model, "attention", requested_heads=[2])
    assert model.model.config._attn_implementation == original_backend


def test_native_final_logit_lens_matches_model_distribution(tiny_gemma):
    torch = pytest.importorskip("torch")
    model = tiny_gemma
    lens, _, _ = _probe(model, "logits")
    last_layer = lens["layers"][-1]
    with torch.no_grad():
        actual = (
            model(
                input_ids=torch.tensor([[2, 3, 4, 5]]),
                use_cache=False,
                logits_to_keep=1,
            )
            .logits[0, -1]
            .float()
        )
    assert len(last_layer["logits_top"]) == 3
    for item in last_layer["logits_top"]:
        assert item["score"] == pytest.approx(
            float(actual[item["token_index"]]), abs=1e-5
        )
        assert item["probability"] == pytest.approx(
            float(actual.softmax(dim=-1)[item["token_index"]]), rel=1e-5
        )


def test_native_saliency_uses_actual_generated_target_and_ple_gradients(tiny_gemma):
    model = tiny_gemma
    parameter_flags = [parameter.requires_grad for parameter in model.parameters()]
    saliency, _, truncated = _probe(model, "saliency")
    assert not truncated
    assert saliency["target_selection_mode"] == "generated_token_position"
    assert saliency["target_output_token_id"] == 6
    assert saliency["target_output_token_rank_index"] is None
    assert saliency["embedding_stream_count"] == 2
    assert max(weight["weight"] for weight in saliency["token_weights"]) > 0.0
    assert [
        parameter.requires_grad for parameter in model.parameters()
    ] == parameter_flags
    assert not model.model.embed_tokens._forward_hooks
    assert not model.model.embed_tokens_per_layer._forward_hooks


def test_native_replay_exposes_context_truncation_and_invalid_target(tiny_gemma):
    hidden, limits, truncated = _probe(
        tiny_gemma, "hidden", requested_layers=[99, 2], max_tokens=2
    )
    assert truncated
    assert hidden["tokenization"]["tokens_preview"] == ["TOK_4", "TOK_5"]
    assert "unsupported_layers" in limits
    assert hidden["tokenization"]["source"] == "generation"
    with pytest.raises(RuntimeError, match="generated_token_index_out_of_range"):
        _probe(tiny_gemma, "saliency", target_output_token_index=10)


@pytest.mark.asyncio
async def test_probe_endpoint_binds_exact_generation_to_active_model(monkeypatch):
    import asyncio

    from services.multi_runtime import introspection, main

    engine = SimpleNamespace(
        model_id="google/gemma-4-E2B-it",
        model=object(),
        processor=object(),
        is_loaded=lambda: True,
    )
    daemon = SimpleNamespace(
        active_engine=lambda: engine,
        status=lambda: {
            "params": {"enable_thinking": True},
            "target_model": engine.model_id,
        },
    )
    lock = asyncio.Lock()
    monkeypatch.setattr(main, "get_daemon", lambda: daemon)
    monkeypatch.setattr(main, "_PROBE_ENABLED", True)
    monkeypatch.setattr(main, "_PROBE_TIMEOUT_SECONDS", 2)
    monkeypatch.setattr(main, "_PROBE_SEMAPHORE", asyncio.Semaphore(1))
    monkeypatch.setattr(main, "_lifecycle_lock", lock)
    monkeypatch.setattr(main, "_respond_inflight_requests", 0)
    captured = {}

    def fake_probe(**kwargs):
        assert lock.locked()
        captured.update(kwargs)
        return {"layers": [{"layer": 2}]}, [], False

    monkeypatch.setattr(introspection, "run_native_probe", fake_probe)
    request = main.IntrospectionProbeRequest(
        prompt="test",
        mode="attention",
        layer_selection=[2],
        head_selection=[1],
        input_token_ids=[2, 3],
        output_token_ids=[4, 5],
        target_output_token_index=1,
        model=engine.model_id,
    )
    response = await main.introspection_probe(request)
    assert response["status"] == "ok"
    assert response["runtime_label"] == engine.model_id
    assert captured["input_token_ids"] == [2, 3]
    assert captured["output_token_ids"] == [4, 5]
    assert captured["requested_heads"] == [1]
    assert captured["enable_thinking"] is True
    assert captured["target_output_token_index"] == 1
    assert not lock.locked()

    request.model = "another-model"
    mismatch = await main.introspection_probe(request)
    assert mismatch["code"] == "probe_model_changed"
    assert mismatch["status"] == "probe_unavailable"
    assert not lock.locked()


@pytest.mark.asyncio
async def test_probe_timeout_keeps_lifecycle_lock_until_worker_cleanup(monkeypatch):
    import asyncio
    import threading

    from services.multi_runtime import introspection, main

    engine = SimpleNamespace(
        model_id="google/gemma-4-E2B-it",
        model=object(),
        processor=object(),
        is_loaded=lambda: True,
    )
    daemon = SimpleNamespace(
        active_engine=lambda: engine,
        status=lambda: {"target_model": engine.model_id},
    )
    lock = asyncio.Lock()
    release_worker = threading.Event()
    entered_worker = threading.Event()
    monkeypatch.setattr(main, "get_daemon", lambda: daemon)
    monkeypatch.setattr(main, "_PROBE_ENABLED", True)
    monkeypatch.setattr(main, "_PROBE_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr(main, "_PROBE_SEMAPHORE", asyncio.Semaphore(1))
    monkeypatch.setattr(main, "_lifecycle_lock", lock)
    monkeypatch.setattr(main, "_respond_inflight_requests", 0)

    def fake_probe(**kwargs):
        entered_worker.set()
        if not release_worker.wait(2):
            raise RuntimeError("test cleanup was not released")
        assert kwargs["cancel_event"].is_set()
        raise RuntimeError("probe_cancelled")

    monkeypatch.setattr(introspection, "run_native_probe", fake_probe)
    try:
        result = await main.introspection_probe(
            main.IntrospectionProbeRequest(prompt="test")
        )
        assert entered_worker.is_set()
        assert result["code"] == "probe_timeout"
        assert lock.locked()
    finally:
        release_worker.set()
    await asyncio.wait_for(lock.acquire(), timeout=2)
    lock.release()
