"""Saliency payload shaping for model introspection analysis."""

from __future__ import annotations

from typing import Any

from venom_core.services.model_introspection_probe_service import (
    probe_run_context,
    resolve_probe_layers,
    run_model_introspection_probe,
)

_SALIENCY_LAYER_SELECTION = [31]
_SALIENCY_TOP_K = 16
_SALIENCY_TARGET_OUTPUT_TOKEN_INDEX = 0


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_token(token: Any) -> str:
    value = str(token or "")
    if value.startswith("▁"):
        value = value[1:]
    value = value.strip()
    return value or "?"


def _resolve_target_token(
    *,
    probe_target_token: Any,
    requested_target_token: str | None,
) -> str | None:
    if probe_target_token is not None:
        return _normalize_token(probe_target_token)
    if requested_target_token:
        return _normalize_token(requested_target_token)
    return None


def _normalize_token_weights(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    normalized: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        token_index = item.get("token_index")
        weight = _safe_float(item.get("weight"))
        if not isinstance(token_index, int) or weight is None:
            continue
        normalized.append(
            {
                "token": _normalize_token(item.get("token")),
                "token_index": token_index,
                "weight": round(weight, 6),
            }
        )
    normalized.sort(key=lambda entry: abs(entry["weight"]), reverse=True)
    return normalized


def _build_unavailable_saliency_payload(
    *,
    status: str,
    code: str | None,
    message: str | None,
    runtime_label: str | None,
    diagnostics: dict[str, Any],
) -> dict[str, Any]:
    return {
        "source": "probe_unavailable",
        "status": status,
        "code": code,
        "message": message,
        "runtime_label": runtime_label,
        "method": None,
        "target_output_token_index": None,
        "target_output_token": None,
        "token_weights": [],
        "diagnostics": diagnostics,
    }


def _build_native_saliency_payload(
    *,
    runtime_label: str | None,
    diagnostics: dict[str, Any],
    method: str,
    target_output_token_index: int,
    target_output_token: str | None,
    target_selection_mode: str | None = None,
    target_output_token_id: int | None = None,
    token_weights: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "source": "probe_runtime",
        "status": "ok",
        "code": None,
        "message": "Saliency payload ready",
        "runtime_label": runtime_label,
        "method": method,
        "target_output_token_index": target_output_token_index,
        "target_output_token": target_output_token,
        "target_selection_mode": target_selection_mode,
        "target_output_token_id": target_output_token_id,
        "token_weights": token_weights,
        "diagnostics": diagnostics,
    }


def _attention_head_observations(
    heads: list[Any], token_count: int
) -> dict[int, list[float]]:
    observations: dict[int, list[float]] = {}
    for head in heads:
        links = head.get("links") if isinstance(head, dict) else None
        if not isinstance(links, list):
            continue
        for link in links:
            if not isinstance(link, dict) or link.get("from_index") != token_count - 1:
                continue
            index = link.get("to_index")
            weight = _safe_float(link.get("weight"))
            if (
                isinstance(index, int)
                and not isinstance(index, bool)
                and 0 <= index < token_count
                and weight is not None
            ):
                observations.setdefault(index, []).append(weight)
    return observations


def _attention_head_token_weights(
    probe: dict[str, Any], layer: dict[str, Any]
) -> list[dict[str, Any]]:
    tokenization = probe.get("tokenization")
    tokens = (
        tokenization.get("tokens_preview") if isinstance(tokenization, dict) else None
    )
    heads = layer.get("heads")
    if not isinstance(tokens, list) or not tokens or not isinstance(heads, list):
        return []
    # Each head reports only its top links; average the observations for each token.
    observations = _attention_head_observations(heads, len(tokens))
    return _normalize_token_weights(
        [
            {
                "token": tokens[index],
                "token_index": index,
                "weight": sum(weights) / len(weights),
            }
            for index, weights in observations.items()
        ]
    )


async def _build_saliency_proxy_from_attention(
    *,
    prompt: str,
    runtime_label: str | None,
    diagnostics: dict[str, Any],
    requested_target_token: str | None,
) -> dict[str, Any] | None:
    probe_payload = await run_model_introspection_probe(
        prompt=prompt,
        mode="attention",
        layer_selection=resolve_probe_layers(_SALIENCY_LAYER_SELECTION, "saliency"),
        top_k=_SALIENCY_TOP_K,
    )
    if str(probe_payload.get("status") or "probe_unavailable") != "ok":
        return None
    probe = probe_payload.get("probe")
    if not isinstance(probe, dict):
        return None
    raw_layers = probe.get("layers")
    if not isinstance(raw_layers, list) or not raw_layers:
        return None
    last_layer = raw_layers[-1]
    if not isinstance(last_layer, dict):
        return None
    attention_top = last_layer.get("attention_top")
    token_weights = _normalize_token_weights(
        [
            {
                "token": item.get("token"),
                "token_index": item.get("token_index"),
                "weight": item.get("score"),
            }
            for item in attention_top
        ]
        if isinstance(attention_top, list)
        else []
    )
    if not token_weights:
        token_weights = _attention_head_token_weights(probe, last_layer)
        if token_weights:
            diagnostics = {
                **diagnostics,
                "attention_aggregation": "mean_observed_heads",
            }
    if not token_weights:
        return None
    proxy_diagnostics = dict(diagnostics)
    proxy_diagnostics["proxy_from_mode"] = "attention"
    return {
        "source": "probe_runtime",
        "status": "ok",
        "code": "saliency_proxy_attention",
        "message": "Saliency payload approximated from attention probe",
        "runtime_label": runtime_label,
        "method": "attention_proxy",
        "target_output_token_index": probe.get(
            "target_output_token_index",
            probe_run_context.get().target
            if probe_run_context.get()
            else _SALIENCY_TARGET_OUTPUT_TOKEN_INDEX,
        ),
        "target_output_token_id": probe.get("target_output_token_id"),
        "target_selection_mode": probe.get("target_selection_mode"),
        "target_output_token": _resolve_target_token(
            probe_target_token=probe.get("target_output_token"),
            requested_target_token=requested_target_token
            if not probe_run_context.get() or probe_run_context.get().target == 0
            else None,
        ),
        "token_weights": token_weights,
        "diagnostics": proxy_diagnostics,
    }


async def _build_saliency_proxy_from_logits(
    *,
    prompt: str,
    runtime_label: str | None,
    diagnostics: dict[str, Any],
    requested_target_token: str | None,
) -> dict[str, Any] | None:
    probe_payload = await run_model_introspection_probe(
        prompt=prompt,
        mode="logits",
        layer_selection=resolve_probe_layers(_SALIENCY_LAYER_SELECTION, "saliency"),
        top_k=_SALIENCY_TOP_K,
    )
    if str(probe_payload.get("status") or "probe_unavailable") != "ok":
        return None
    probe = probe_payload.get("probe")
    if not isinstance(probe, dict):
        return None
    raw_layers = probe.get("layers")
    if not isinstance(raw_layers, list) or not raw_layers:
        return None
    last_layer = raw_layers[-1]
    if not isinstance(last_layer, dict):
        return None
    logits_top = last_layer.get("logits_top")
    token_weights = _normalize_token_weights(
        [
            {
                "token": item.get("token"),
                "token_index": item.get("token_index"),
                "weight": item.get("score"),
            }
            for item in logits_top
        ]
        if isinstance(logits_top, list)
        else []
    )
    if not token_weights:
        return None
    proxy_diagnostics = dict(diagnostics)
    proxy_diagnostics["proxy_from_mode"] = "logits"
    return {
        "source": "probe_runtime",
        "status": "ok",
        "code": "saliency_proxy_logits",
        "message": "Saliency payload approximated from logits probe",
        "runtime_label": runtime_label,
        "method": "logits_proxy",
        "target_output_token_index": probe.get(
            "target_output_token_index",
            probe_run_context.get().target
            if probe_run_context.get()
            else _SALIENCY_TARGET_OUTPUT_TOKEN_INDEX,
        ),
        "target_output_token_id": probe.get("target_output_token_id"),
        "target_selection_mode": probe.get("target_selection_mode"),
        "target_output_token": _resolve_target_token(
            probe_target_token=probe.get("target_output_token"),
            requested_target_token=requested_target_token
            if not probe_run_context.get() or probe_run_context.get().target == 0
            else None,
        ),
        "token_weights": token_weights,
        "diagnostics": proxy_diagnostics,
    }


async def _resolve_saliency_proxy_payload(
    *,
    prompt: str,
    runtime_label: str | None,
    diagnostics: dict[str, Any],
    requested_target_token: str | None,
) -> dict[str, Any] | None:
    proxy_payload = await _build_saliency_proxy_from_attention(
        prompt=prompt,
        runtime_label=runtime_label,
        diagnostics=diagnostics,
        requested_target_token=requested_target_token,
    )
    if proxy_payload is not None:
        return proxy_payload
    return await _build_saliency_proxy_from_logits(
        prompt=prompt,
        runtime_label=runtime_label,
        diagnostics=diagnostics,
        requested_target_token=requested_target_token,
    )


async def _resolve_saliency_proxy_or_unavailable(
    *,
    prompt: str,
    runtime_label: str | None,
    diagnostics: dict[str, Any],
    status: str,
    code: str,
    message: str,
    requested_target_token: str | None,
) -> dict[str, Any]:
    proxy_payload = await _resolve_saliency_proxy_payload(
        prompt=prompt,
        runtime_label=runtime_label,
        diagnostics=diagnostics,
        requested_target_token=requested_target_token,
    )
    if proxy_payload is not None:
        return proxy_payload
    return _build_unavailable_saliency_payload(
        status=status,
        code=code,
        message=message,
        runtime_label=runtime_label,
        diagnostics=diagnostics,
    )


async def _retry_native_saliency_payload(
    *,
    prompt: str,
    runtime_label: str | None,
    diagnostics: dict[str, Any],
    requested_target_token: str | None,
) -> dict[str, Any] | None:
    probe_payload = await run_model_introspection_probe(
        prompt=prompt,
        mode="saliency",
        layer_selection=[],
        top_k=_SALIENCY_TOP_K,
        target_output_token_index=_SALIENCY_TARGET_OUTPUT_TOKEN_INDEX,
    )
    if str(probe_payload.get("status") or "probe_unavailable") != "ok":
        return None
    probe = probe_payload.get("probe")
    if not isinstance(probe, dict):
        return None
    token_weights = _normalize_token_weights(probe.get("token_weights"))
    if not token_weights:
        return None
    target_index_raw = probe.get("target_output_token_index")
    target_index = (
        int(target_index_raw)
        if isinstance(target_index_raw, int) and target_index_raw >= 0
        else _SALIENCY_TARGET_OUTPUT_TOKEN_INDEX
    )
    target_token = _resolve_target_token(
        probe_target_token=probe.get("target_output_token"),
        requested_target_token=requested_target_token,
    )
    retry_diagnostics = dict(diagnostics)
    retry_diagnostics["native_retry"] = True
    retry_diagnostics["native_retry_layer_selection"] = []
    return _build_native_saliency_payload(
        runtime_label=runtime_label,
        diagnostics=retry_diagnostics,
        method=str(probe.get("method") or "integrated_gradients"),
        target_output_token_index=target_index,
        target_output_token=target_token,
        target_selection_mode=probe.get("target_selection_mode"),
        target_output_token_id=probe.get("target_output_token_id"),
        token_weights=token_weights,
    )


async def _recover_saliency_payload(
    *,
    prompt: str,
    runtime_label: str | None,
    diagnostics: dict[str, Any],
    status: str,
    code: str,
    message: str,
    requested_target_token: str | None,
) -> dict[str, Any]:
    native_retry_payload = await _retry_native_saliency_payload(
        prompt=prompt,
        runtime_label=runtime_label,
        diagnostics=diagnostics,
        requested_target_token=requested_target_token,
    )
    if native_retry_payload is not None:
        return native_retry_payload
    return await _resolve_saliency_proxy_or_unavailable(
        prompt=prompt,
        runtime_label=runtime_label,
        diagnostics=diagnostics,
        status=status,
        code=code,
        message=message,
        requested_target_token=requested_target_token,
    )


async def build_saliency_payload(
    *,
    prompt: str,
    response_text: str,
) -> dict[str, Any]:
    target_output_token = response_text.split()[0] if response_text.strip() else None
    probe_payload = await run_model_introspection_probe(
        prompt=prompt,
        mode="saliency",
        layer_selection=resolve_probe_layers(_SALIENCY_LAYER_SELECTION, "saliency"),
        top_k=_SALIENCY_TOP_K,
    )
    status = str(probe_payload.get("status") or "probe_unavailable")
    diagnostics_raw = probe_payload.get("diagnostics")
    diagnostics = diagnostics_raw if isinstance(diagnostics_raw, dict) else {}
    runtime_label = probe_payload.get("runtime_label")
    runtime_label_str = str(runtime_label) if runtime_label else None

    if status != "ok":
        return await _recover_saliency_payload(
            prompt=prompt,
            runtime_label=runtime_label_str,
            diagnostics=diagnostics,
            status=status,
            code=str(probe_payload.get("code") or "saliency_unavailable"),
            message=str(probe_payload.get("message") or "Saliency probe unavailable"),
            requested_target_token=target_output_token,
        )

    probe = probe_payload.get("probe")
    if not isinstance(probe, dict):
        return _build_unavailable_saliency_payload(
            status="failed",
            code="invalid_probe_shape",
            message="Probe payload has invalid shape",
            runtime_label=runtime_label_str,
            diagnostics=diagnostics,
        )

    token_weights = _normalize_token_weights(probe.get("token_weights"))
    if not token_weights:
        return await _recover_saliency_payload(
            prompt=prompt,
            runtime_label=runtime_label_str,
            diagnostics=diagnostics,
            status="probe_unavailable",
            code="saliency_unavailable",
            message="Saliency payload is unavailable for selected output token",
            requested_target_token=target_output_token,
        )

    target_index_raw = probe.get("target_output_token_index")
    target_index = (
        int(target_index_raw)
        if isinstance(target_index_raw, int) and target_index_raw >= 0
        else _SALIENCY_TARGET_OUTPUT_TOKEN_INDEX
    )
    target_token = probe.get("target_output_token")
    target_token_str = _resolve_target_token(
        probe_target_token=target_token,
        requested_target_token=target_output_token,
    )

    return _build_native_saliency_payload(
        runtime_label=runtime_label_str,
        diagnostics=diagnostics,
        method=str(probe.get("method") or "integrated_gradients"),
        target_output_token_index=target_index,
        target_output_token=target_token_str,
        target_selection_mode=probe.get("target_selection_mode"),
        target_output_token_id=probe.get("target_output_token_id"),
        token_weights=token_weights,
    )
