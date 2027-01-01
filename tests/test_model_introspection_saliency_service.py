"""Tests for model introspection saliency payload shaping service."""

from __future__ import annotations

import pytest

from venom_core.services import model_introspection_saliency_service as service


@pytest.mark.asyncio
async def test_build_saliency_payload_returns_runtime_probe_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_probe(**_kwargs):
        return {
            "status": "ok",
            "runtime_label": "gemma · multi_runtime @ localhost:8014",
            "probe": {
                "method": "integrated_gradients",
                "target_output_token_index": 0,
                "target_output_token": "Słońce",
                "token_weights": [
                    {"token": "Słońce", "token_index": 2, "weight": 0.85},
                    {"token": "to", "token_index": 3, "weight": 0.41},
                ],
            },
            "diagnostics": {"elapsed_ms": 21.0},
        }

    monkeypatch.setattr(service, "run_model_introspection_probe", _fake_probe)
    payload = await service.build_saliency_payload(
        prompt="Co to jest slonce?",
        response_text="Slonce to gwiazda.",
    )

    assert payload["status"] == "ok"
    assert payload["source"] == "probe_runtime"
    assert payload["method"] == "integrated_gradients"
    assert payload["target_output_token"] == "Słońce"
    assert payload["token_weights"][0]["weight"] == 0.85


@pytest.mark.asyncio
async def test_build_saliency_payload_maps_unavailable_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_probe(**_kwargs):
        return {
            "status": "probe_unavailable",
            "code": "saliency_unavailable",
            "message": "probe unavailable",
            "runtime_label": "runtime",
            "diagnostics": {},
        }

    monkeypatch.setattr(service, "run_model_introspection_probe", _fake_probe)
    payload = await service.build_saliency_payload(prompt="q", response_text="")

    assert payload["source"] == "probe_unavailable"
    assert payload["status"] == "probe_unavailable"
    assert payload["code"] == "saliency_unavailable"
    assert payload["token_weights"] == []


@pytest.mark.asyncio
async def test_build_saliency_payload_falls_back_to_attention_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_probe(**kwargs):
        if kwargs.get("mode") == "saliency":
            return {
                "status": "probe_unavailable",
                "code": "saliency_unavailable",
                "message": "saliency unavailable",
                "runtime_label": "runtime",
                "diagnostics": {},
            }
        return {
            "status": "ok",
            "runtime_label": "runtime",
            "probe": {
                "layers": [
                    {
                        "layer": 31,
                        "attention_top": [
                            {"token": "▁Słońce", "token_index": 0, "score": 0.85},
                            {"token": "▁to", "token_index": 1, "score": 0.41},
                        ],
                    }
                ]
            },
            "diagnostics": {"elapsed_ms": 21.0},
        }

    monkeypatch.setattr(service, "run_model_introspection_probe", _fake_probe)
    payload = await service.build_saliency_payload(
        prompt="q", response_text="Słońce to gwiazda."
    )

    assert payload["status"] == "ok"
    assert payload["code"] == "saliency_proxy_attention"
    assert payload["method"] == "attention_proxy"
    assert payload["token_weights"][0]["token"] == "Słońce"


@pytest.mark.asyncio
async def test_attention_proxy_accepts_native_head_links(monkeypatch):
    calls = []

    async def probe(**kwargs):
        calls.append(kwargs["mode"])
        if kwargs["mode"] == "saliency":
            return {"status": "probe_unavailable", "diagnostics": {}}
        assert kwargs["mode"] == "attention"
        return {
            "status": "ok",
            "probe": {
                "tokenization": {"tokens_preview": ["▁Alpha", "▁beta", "▁query"]},
                "layers": [
                    {
                        "layer": 31,
                        "heads": [
                            {
                                "head": 0,
                                "links": [
                                    {"from_index": 2, "to_index": 0, "weight": 0.8},
                                    {"from_index": 2, "to_index": 1, "weight": 0.2},
                                ],
                            },
                            {
                                "head": 1,
                                "links": [
                                    {"from_index": 2, "to_index": 0, "weight": 0.4},
                                    {"from_index": 2, "to_index": 99, "weight": 1.0},
                                ],
                            },
                        ],
                    }
                ],
            },
        }

    monkeypatch.setattr(service, "run_model_introspection_probe", probe)
    result = await service.build_saliency_payload(prompt="q", response_text="answer")
    assert calls == ["saliency", "saliency", "attention"]
    assert result["method"] == "attention_proxy"
    assert result["token_weights"] == [
        {"token": "Alpha", "token_index": 0, "weight": 0.6},
        {"token": "beta", "token_index": 1, "weight": 0.2},
    ]
    assert result["diagnostics"]["attention_aggregation"] == "mean_observed_heads"


@pytest.mark.asyncio
async def test_build_saliency_payload_falls_back_to_logits_proxy_when_attention_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_probe(**kwargs):
        mode = kwargs.get("mode")
        if mode == "saliency":
            return {
                "status": "probe_unavailable",
                "code": "saliency_unavailable",
                "message": "saliency unavailable",
                "runtime_label": "runtime",
                "diagnostics": {},
            }
        if mode == "attention":
            return {
                "status": "probe_unavailable",
                "code": "attention_unavailable",
                "message": "attention unavailable",
                "runtime_label": "runtime",
                "diagnostics": {},
            }
        return {
            "status": "ok",
            "runtime_label": "runtime",
            "probe": {
                "layers": [
                    {
                        "layer": 31,
                        "logits_top": [
                            {"token": "▁Słońce", "token_index": 0, "score": 0.85},
                            {"token": "▁to", "token_index": 1, "score": 0.41},
                        ],
                    }
                ]
            },
            "diagnostics": {"elapsed_ms": 13.0},
        }

    monkeypatch.setattr(service, "run_model_introspection_probe", _fake_probe)
    payload = await service.build_saliency_payload(
        prompt="q", response_text="Słońce to gwiazda."
    )

    assert payload["status"] == "ok"
    assert payload["code"] == "saliency_proxy_logits"
    assert payload["method"] == "logits_proxy"
    assert payload["token_weights"][0]["token"] == "Słońce"


@pytest.mark.asyncio
async def test_build_saliency_payload_returns_invalid_probe_shape_when_probe_is_not_dict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_probe(**_kwargs):
        return {
            "status": "ok",
            "runtime_label": "runtime",
            "probe": ["invalid-shape"],
            "diagnostics": {"elapsed_ms": 5.0},
        }

    monkeypatch.setattr(service, "run_model_introspection_probe", _fake_probe)
    payload = await service.build_saliency_payload(prompt="q", response_text="Słońce")

    assert payload["status"] == "failed"
    assert payload["code"] == "invalid_probe_shape"


@pytest.mark.asyncio
async def test_build_saliency_payload_returns_unavailable_when_token_weights_and_proxies_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_probe(**kwargs):
        mode = kwargs.get("mode")
        if mode == "saliency":
            return {
                "status": "ok",
                "runtime_label": "runtime",
                "probe": {"token_weights": []},
                "diagnostics": {"elapsed_ms": 5.0},
            }
        if mode == "attention":
            return {
                "status": "probe_unavailable",
                "code": "attention_unavailable",
                "probe": None,
                "diagnostics": {},
            }
        return {
            "status": "probe_unavailable",
            "code": "probe_unavailable",
            "probe": None,
            "diagnostics": {},
        }

    monkeypatch.setattr(service, "run_model_introspection_probe", _fake_probe)
    payload = await service.build_saliency_payload(prompt="q", response_text="Słońce")

    assert payload["status"] == "probe_unavailable"
    assert payload["code"] == "saliency_unavailable"


@pytest.mark.asyncio
async def test_build_saliency_payload_recovers_native_with_relaxed_layers_before_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, list[int]]] = []

    async def _fake_probe(**kwargs):
        mode = kwargs.get("mode")
        layers = kwargs.get("layer_selection")
        calls.append((str(mode), list(layers or [])))
        if mode == "saliency" and layers:
            return {
                "status": "probe_unavailable",
                "code": "saliency_unavailable",
                "message": "strict layers unavailable",
                "runtime_label": "runtime",
                "diagnostics": {},
            }
        if mode == "saliency" and not layers:
            return {
                "status": "ok",
                "runtime_label": "runtime",
                "probe": {
                    "method": "integrated_gradients",
                    "target_output_token_index": 0,
                    "target_output_token": "Słońce",
                    "token_weights": [
                        {"token": "▁Słońce", "token_index": 0, "weight": 0.9}
                    ],
                },
                "diagnostics": {"elapsed_ms": 11.0},
            }
        raise AssertionError(f"unexpected probe call: {kwargs}")

    monkeypatch.setattr(service, "run_model_introspection_probe", _fake_probe)
    payload = await service.build_saliency_payload(
        prompt="q",
        response_text="Słońce to gwiazda",
    )

    assert payload["status"] == "ok"
    assert payload["code"] is None
    assert payload["token_weights"]
    assert payload["diagnostics"]["native_retry"] is True
    assert ("saliency", []) in calls


@pytest.mark.asyncio
async def test_build_saliency_payload_uses_requested_target_token_when_probe_missing_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_probe(**_kwargs):
        return {
            "status": "ok",
            "runtime_label": "runtime",
            "probe": {
                "method": "integrated_gradients",
                "target_output_token_index": -4,
                "token_weights": [
                    {"token": "▁Słońce", "token_index": 0, "weight": 0.9}
                ],
            },
            "diagnostics": {},
        }

    monkeypatch.setattr(service, "run_model_introspection_probe", _fake_probe)
    payload = await service.build_saliency_payload(
        prompt="q",
        response_text="Słońce to gwiazda",
    )

    assert payload["target_output_token_index"] == 0
    assert payload["target_output_token"] == "Słońce"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["attention", "logits"])
async def test_saliency_proxy_preserves_actual_target(monkeypatch, mode):
    async def probe(**kwargs):
        return {
            "status": "ok",
            "probe": {
                "target_output_token_index": 3,
                "target_output_token": "▁actual",
                "target_output_token_id": 42,
                "target_selection_mode": "explicit",
                "layers": [
                    {
                        "attention_top": [{"token": "a", "token_index": 0, "score": 1}],
                        "logits_top": [{"token": "a", "token_index": 0, "score": 1}],
                    }
                ],
            },
        }

    monkeypatch.setattr(service, "run_model_introspection_probe", probe)
    fn = getattr(service, f"_build_saliency_proxy_from_{mode}")
    result = await fn(
        prompt="q", runtime_label=None, diagnostics={}, requested_target_token="first"
    )
    assert result["target_output_token_index"] == 3
    assert result["target_output_token"] == "actual"
    assert result["target_output_token_id"] == 42
