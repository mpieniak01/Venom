"""Optional live model analysis for Inspector model-introspection flows."""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, TypeGuard
from uuid import UUID, uuid4

from venom_core.api.schemas.llm_simple import SimpleChatRequest
from venom_core.services.llm_simple_payload_service import token_usage_from_telemetry
from venom_core.services.llm_simple_service import stream_simple_chat
from venom_core.services.model_introspection_activation_path_service import (
    build_activation_path_payload,
    build_mlp_activation_payload,
)
from venom_core.services.model_introspection_attention_service import (
    build_attention_payload,
)
from venom_core.services.model_introspection_logit_lens_service import (
    build_logit_lens_payload,
)
from venom_core.services.model_introspection_operator_trends_service import (
    record_operator_run,
)
from venom_core.services.model_introspection_probe_service import (
    ProbeRunContext,
    probe_run_context,
)
from venom_core.services.model_introspection_rag_focus_service import (
    build_rag_focus_payload,
)
from venom_core.services.model_introspection_saliency_service import (
    build_saliency_payload,
)
from venom_core.services.model_introspection_service import (
    build_model_introspection_snapshot,
    extract_model_drift_issue,
)
from venom_core.services.runtime_dependencies import get_request_tracer
from venom_core.services.runtime_switch_telemetry import emit_runtime_model_event
from venom_core.utils.logger import get_logger
from venom_core.utils.runtime_names import is_multi_runtime

logger = get_logger(__name__)
_ANALYSIS_STREAM_FAILED = "analysis stream failed"
_INCOMPLETE_STREAM = "analysis stream ended before the done event"
_TIMELINE_LABEL_SNAPSHOT_CAPTURED = "Snapshot captured"
_TIMELINE_LABEL_PROMPT_PREPARED = "Prompt prepared"
_TIMELINE_LABEL_STREAM_OPENED = "Stream opened"
_TIMELINE_LABEL_FIRST_CONTENT_CHUNK = "First content chunk"
_TIMELINE_LABEL_RESPONSE_ASSEMBLED = "Response assembled"
_TIMELINE_LABEL_SNAPSHOT_REFRESHED = "Snapshot refreshed"
_TIMELINE_LABEL_LOGIT_LENS = "Logit lens probe"
_TIMELINE_LABEL_ATTENTION = "Attention probe"
_TIMELINE_LABEL_SALIENCY = "Saliency probe"
_TIMELINE_DETAIL_LIVE_ANALYSIS_DISABLED = "Live analysis disabled"
_TIMELINE_DETAIL_AWAITING_STREAMED_CONTENT = "Awaiting streamed content"
_TIMELINE_DETAIL_AWAITING_RESPONSE_ASSEMBLY = "Awaiting response assembly"
_STREAM_DELAYED_THRESHOLD_MS = 1000.0
_STREAM_BUFFERED_WINDOW_MS = 250.0
_TRAFFIC_CONTROL_DEGRADED_ERROR = "Traffic control is in degraded mode"
_MODEL_DRIFT_DETECTED_ERROR = "MODEL_DRIFT_DETECTED"
_DEGRADED_POLICY_BLOCK = "DEGRADED_POLICY_BLOCK"
_DEGRADED_CIRCUIT_OPEN = "DEGRADED_CIRCUIT_OPEN"
_DEGRADED_ENDPOINT_UNREACHABLE = "DEGRADED_ENDPOINT_UNREACHABLE"
_NO_TRANSITION_DELTA_MESSAGE = "No transition delta captured for this layer."


def _iter_sse_events(chunk_text: str) -> list[tuple[str, str]]:
    events: list[tuple[str, str]] = []
    for block in chunk_text.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip() or "message"
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        events.append((event_name, "\n".join(data_lines)))
    return events


def _drain_sse_events(buffer: str) -> tuple[list[tuple[str, str]], str]:
    buffer = buffer.replace("\r\n", "\n").replace("\r", "\n")
    events: list[tuple[str, str]] = []
    blocks = buffer.split("\n\n")
    tail = blocks.pop() if blocks else ""
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        events.extend(_iter_sse_events(block + "\n\n"))
    return events, tail


def parse_sse_events(chunk_text: str) -> list[tuple[str, str]]:
    """Public SSE parsing helper used by tests and probes."""
    events, _ = _drain_sse_events(f"{chunk_text}\n\n")
    return events


def _serialize_sse_event(event_name: str, data: Any) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _parse_json_dict(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _extract_content_text(payload: str) -> str:
    if not payload:
        return ""
    parsed = _parse_json_dict(payload)
    return str(parsed.get("text") or "")


def _estimate_text_tokens(text: str) -> int:
    stripped = text.strip()
    if not stripped:
        return 0
    return max(len(stripped.split()), len(stripped) // 4)


def _consume_sse_events(
    *,
    drained_events: list[tuple[str, str]],
    events: list[str],
    content_parts: list[str],
    chunk_count: int,
    first_content_at_ms: float | None,
    chunk_at_ms: float,
    content_event_times_ms: list[float] | None = None,
    telemetry_packets: list[dict[str, Any]] | None = None,
) -> tuple[int, float | None]:
    for event_name, payload in drained_events:
        chunk_count, first_content_at_ms = _consume_single_sse_event(
            event_name=event_name,
            payload=payload,
            events=events,
            content_parts=content_parts,
            chunk_count=chunk_count,
            first_content_at_ms=first_content_at_ms,
            chunk_at_ms=chunk_at_ms,
            content_event_times_ms=content_event_times_ms,
            telemetry_packets=telemetry_packets,
        )
    return chunk_count, first_content_at_ms


def _consume_single_sse_event(
    *,
    event_name: str,
    payload: str,
    events: list[str],
    content_parts: list[str],
    chunk_count: int,
    first_content_at_ms: float | None,
    chunk_at_ms: float,
    content_event_times_ms: list[float] | None,
    telemetry_packets: list[dict[str, Any]] | None,
) -> tuple[int, float | None]:
    events.append(event_name)
    _append_telemetry_packet_if_present(
        event_name=event_name,
        payload=payload,
        telemetry_packets=telemetry_packets,
    )
    _raise_error_event_if_needed(event_name=event_name, payload=payload)
    if event_name != "content":
        return chunk_count, first_content_at_ms
    return _append_content_event(
        payload=payload,
        content_parts=content_parts,
        chunk_count=chunk_count,
        first_content_at_ms=first_content_at_ms,
        chunk_at_ms=chunk_at_ms,
        content_event_times_ms=content_event_times_ms,
    )


def _append_telemetry_packet_if_present(
    *,
    event_name: str,
    payload: str,
    telemetry_packets: list[dict[str, Any]] | None,
) -> None:
    if event_name not in {"telemetry", "done"} or telemetry_packets is None:
        return
    parsed_telemetry = _parse_json_dict(payload)
    if event_name == "done":
        usage = parsed_telemetry.get("usage")
        if isinstance(usage, dict):
            telemetry_packets.append({"kind": "usage", "usage": usage})
    elif parsed_telemetry:
        telemetry_packets.append(parsed_telemetry)


def _raise_error_event_if_needed(*, event_name: str, payload: str) -> None:
    if event_name != "error":
        return
    parsed_error = _parse_json_dict(payload)
    message = str(
        parsed_error.get("message")
        or parsed_error.get("code")
        or payload
        or _ANALYSIS_STREAM_FAILED
    )
    raise RuntimeError(message)


def _append_content_event(
    *,
    payload: str,
    content_parts: list[str],
    chunk_count: int,
    first_content_at_ms: float | None,
    chunk_at_ms: float,
    content_event_times_ms: list[float] | None,
) -> tuple[int, float | None]:
    text = _extract_content_text(payload)
    if not text:
        return chunk_count, first_content_at_ms
    content_parts.append(text)
    chunk_count += 1
    if content_event_times_ms is not None:
        content_event_times_ms.append(chunk_at_ms)
    if first_content_at_ms is None:
        first_content_at_ms = chunk_at_ms
    return chunk_count, first_content_at_ms


def _parse_request_id(raw_request_id: Any) -> UUID | None:
    if raw_request_id is None:
        return None
    try:
        return UUID(str(raw_request_id).strip())
    except ValueError:
        return None


def _get_response_header(response: Any, header_name: str) -> Any:
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return None
    return getter(header_name)


def _parse_trace_step_details(step: Any) -> dict[str, Any]:
    details = getattr(step, "details", None)
    payload: dict[str, Any] = {
        "component": getattr(step, "component", None),
        "action": getattr(step, "action", None),
        "status": getattr(step, "status", None),
        "details": details,
    }
    action = str(getattr(step, "action", "") or "")
    if not isinstance(details, str):
        return payload
    _enrich_trace_payload(action=action, details=details, payload=payload)
    return payload


def _enrich_trace_payload(
    *, action: str, details: str, payload: dict[str, Any]
) -> None:
    if action == "response":
        parsed = _parse_json_dict(details)
        payload.update(
            {
                "chunks": parsed.get("chunks"),
                "total_ms": parsed.get("total_ms"),
                "chars": parsed.get("chars"),
                "truncated": parsed.get("truncated"),
            }
        )
        return
    if action == "first_chunk":
        payload["elapsed_ms"] = _extract_elapsed_ms(details)
        return
    if action == "context_preview":
        parsed = _parse_json_dict(details)
        payload["prompt_context_truncated"] = parsed.get("prompt_context_truncated")
        payload["hidden_prompts_count"] = parsed.get("hidden_prompts_count")
        return
    if action == "prompt_trim":
        payload["prompt_trimmed"] = True


def _extract_elapsed_ms(details: str) -> float | None:
    for fragment in details.split():
        if not fragment.startswith("elapsed_ms="):
            continue
        try:
            return float(fragment.split("=", 1)[1])
        except ValueError:
            return None
    return None


def _summarize_request_trace(request_id: UUID | None) -> dict[str, Any] | None:
    if request_id is None:
        return None
    request_tracer = get_request_tracer()
    if request_tracer is None:
        return None
    trace = request_tracer.get_trace(request_id)
    if trace is None:
        return None

    steps = [_parse_trace_step_details(step) for step in trace.steps]
    response_step = next(
        (step for step in steps if step.get("action") == "response"), {}
    )
    first_chunk_step = next(
        (step for step in steps if step.get("action") == "first_chunk"),
        {},
    )
    context_preview_step = next(
        (step for step in steps if step.get("action") == "context_preview"),
        {},
    )
    prompt_trimmed = any(step.get("action") == "prompt_trim" for step in steps)
    response_chars = response_step.get("chars")
    total_ms = response_step.get("total_ms")
    response_chunks = response_step.get("chunks")
    chars_per_second = None
    if (
        isinstance(response_chars, int)
        and isinstance(total_ms, (int, float))
        and total_ms > 0
    ):
        chars_per_second = round((response_chars / total_ms) * 1000.0, 2)

    return {
        "request_id": str(trace.request_id),
        "status": str(getattr(trace.status, "value", trace.status)),
        "step_count": len(steps),
        "trace_step_count": len(steps),
        "steps": steps,
        "first_chunk_ms": first_chunk_step.get("elapsed_ms"),
        "response_chunks": response_chunks,
        "response_chars": response_chars,
        "total_ms": total_ms,
        "chars_per_second": chars_per_second,
        "response_truncated": response_step.get("truncated"),
        "prompt_trimmed": prompt_trimmed,
        "context_preview_truncated": context_preview_step.get(
            "prompt_context_truncated"
        ),
        "hidden_prompts_count": context_preview_step.get("hidden_prompts_count"),
        "adapter_applied": trace.adapter_applied,
        "adapter_id": trace.adapter_id,
    }


def _extract_context_preview_text(process_trace: dict[str, Any] | None) -> str:
    if not isinstance(process_trace, dict):
        return ""
    steps = process_trace.get("steps")
    if not isinstance(steps, list):
        return ""
    for step in steps:
        if not isinstance(step, dict):
            continue
        if str(step.get("action") or "") != "context_preview":
            continue
        details = step.get("details")
        if not isinstance(details, str):
            continue
        parsed = _parse_json_dict(details)
        preview = parsed.get("prompt_context_preview")
        if isinstance(preview, str):
            return preview
    return ""


def _extract_system_prompt_text(context_preview: str) -> str:
    if not context_preview:
        return ""
    normalized = context_preview.strip()
    if not normalized:
        return ""
    upper_preview = normalized.upper()
    system_index = upper_preview.find("SYSTEM:")
    if system_index < 0:
        return ""
    after_system = normalized[system_index + len("SYSTEM:") :]
    user_index = after_system.upper().find("USER:")
    if user_index >= 0:
        return after_system[:user_index].strip()
    return after_system.strip()


def _split_answer_fragments(answer_text: str) -> list[str]:
    normalized = answer_text.strip()
    if not normalized:
        return []
    fragments = [
        part.strip() for part in re.split(r"(?<=[.!?])\s+", normalized) if part.strip()
    ]
    return fragments


def _compute_percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    bounded = max(0.0, min(100.0, percentile))
    raw_index = (len(ordered) - 1) * (bounded / 100.0)
    lower = int(raw_index)
    upper = min(lower + 1, len(ordered) - 1)
    weight = raw_index - lower
    value = ordered[lower] * (1.0 - weight) + ordered[upper] * weight
    return round(value, 2)


def _classify_stream_quality(
    *,
    chunk_count: int,
    first_content_at_ms: float | None,
    elapsed_ms: float,
) -> str:
    if chunk_count <= 0:
        return "no_content"
    if chunk_count > 1:
        return "live_streaming"
    if (
        first_content_at_ms is not None
        and first_content_at_ms >= _STREAM_DELAYED_THRESHOLD_MS
    ):
        return "single_chunk_delayed"
    if (
        first_content_at_ms is not None
        and (elapsed_ms - first_content_at_ms) <= _STREAM_BUFFERED_WINDOW_MS
    ):
        return "buffered_delivery"
    return "single_chunk"


def _token_metrics(
    stream_payload: dict[str, Any],
    logit_lens: dict[str, Any],
    *,
    request_ready_at_ms: float,
    response_done_at_ms: float,
    buffered: bool,
) -> dict[str, Any]:
    """Prefer upstream usage. Never count chunks or a truncated logprob sample."""
    usage: dict[str, int] = next(
        (
            token_usage_from_telemetry(packet["usage"])
            for packet in stream_payload.get("telemetry", [])
            if packet.get("kind") == "usage" and isinstance(packet.get("usage"), dict)
        ),
        {},
    )
    count = usage.get("completion_tokens")
    source = "upstream" if count is not None else None
    probabilities = logit_lens.get("token_probabilities")
    if (
        count is None
        and probabilities
        and "".join(item["token"] for item in probabilities)
        == stream_payload.get("response_text")
    ):
        count = len(probabilities)
        source = "logprobs"
    duration_ms = response_done_at_ms - request_ready_at_ms
    first_content = stream_payload.get("first_content_at_ms")
    return {
        "completion_tokens": count,
        "prompt_tokens": usage.get("prompt_tokens"),
        "token_count_source": source,
        "tokens_per_second": round(1000 * count / duration_ms, 2)
        if count is not None and duration_ms > 0
        else None,
        "first_token_ms": round(first_content - request_ready_at_ms, 2)
        if not buffered
        and first_content is not None
        and first_content >= request_ready_at_ms
        else None,
    }


def _build_stream_profile(
    *,
    request_ready_at_ms: float,
    response_received_at_ms: float,
    elapsed_ms: float,
    chunk_count: int,
    events: list[str],
    first_content_at_ms: float | None,
    content_event_times_ms: list[float],
    response_text: str,
) -> dict[str, Any]:
    intervals_ms: list[float] = []
    for previous, current in zip(content_event_times_ms, content_event_times_ms[1:]):
        intervals_ms.append(round(current - previous, 2))
    chars = len(response_text)
    chars_per_second = (
        round((chars / elapsed_ms) * 1000.0, 2) if elapsed_ms > 0 else None
    )
    return {
        "time_to_stream_open_ms": round(
            response_received_at_ms - request_ready_at_ms, 2
        ),
        "time_to_first_byte_ms": round(
            response_received_at_ms - request_ready_at_ms, 2
        ),
        "time_to_first_byte_estimated": True,
        "time_to_first_byte_source": "estimated_stream_open",
        "time_to_first_content_ms": (
            round(first_content_at_ms, 2)
            if isinstance(first_content_at_ms, (int, float))
            else None
        ),
        "time_to_response_done_ms": round(elapsed_ms, 2),
        "chunk_count": chunk_count,
        "event_count": len(events),
        "chunk_intervals_ms": intervals_ms,
        "chunk_interval_p50_ms": _compute_percentile(intervals_ms, 50.0),
        "chunk_interval_p95_ms": _compute_percentile(intervals_ms, 95.0),
        "chars_per_second": chars_per_second,
        "stream_quality": _classify_stream_quality(
            chunk_count=chunk_count,
            first_content_at_ms=first_content_at_ms,
            elapsed_ms=elapsed_ms,
        ),
    }


def _build_input_profile(
    *,
    prompt: str,
    process_trace: dict[str, Any] | None,
) -> dict[str, Any]:
    context_preview = _extract_context_preview_text(process_trace)
    system_prompt = _extract_system_prompt_text(context_preview)
    return {
        "prompt_chars": len(prompt),
        "prompt_tokens_est": _estimate_text_tokens(prompt),
        "context_tokens_est": _estimate_text_tokens(context_preview),
        "system_tokens_est": _estimate_text_tokens(system_prompt),
        "context_preview_available": bool(context_preview),
        "prompt_trimmed": bool(process_trace.get("prompt_trimmed"))
        if isinstance(process_trace, dict)
        else False,
        "context_preview_truncated": (
            bool(process_trace.get("context_preview_truncated"))
            if isinstance(process_trace, dict)
            else False
        ),
        "hidden_prompts_count": (
            int(process_trace.get("hidden_prompts_count") or 0)
            if isinstance(process_trace, dict)
            else 0
        ),
    }


def _build_generation_profile(
    *,
    max_tokens: int | None,
    temperature: float | None,
    top_p: float | None,
    process_trace: dict[str, Any] | None,
) -> dict[str, Any]:
    adapter_applied = (
        process_trace.get("adapter_applied")
        if isinstance(process_trace, dict)
        else None
    )
    adapter_id = (
        process_trace.get("adapter_id") if isinstance(process_trace, dict) else None
    )
    if adapter_applied is True or adapter_id:
        fallback_signal = "used"
    elif adapter_applied is False:
        fallback_signal = "none"
    else:
        fallback_signal = "unknown"
    return {
        "max_tokens": max_tokens,
        "temperature": temperature,
        "top_p": top_p,
        "top_p_requested": top_p,
        "top_p_applied": None,
        "top_p_source": "request",
        "top_p_status": "requested_only"
        if isinstance(top_p, (int, float))
        else "unavailable",
        "adapter_applied": adapter_applied,
        "adapter_id": adapter_id,
        "fallback_signal": fallback_signal,
    }


def _build_evidence_coverage_profile(
    *,
    response_text: str,
    rag_focus: dict[str, Any],
) -> dict[str, Any]:
    fragments = _split_answer_fragments(response_text)
    links = rag_focus.get("answer_evidence_links")
    links_list = links if isinstance(links, list) else []
    linked_fragments = len(links_list)
    fragments_total = len(fragments)
    coverage_percent = (
        round((linked_fragments / fragments_total) * 100.0, 2)
        if fragments_total > 0
        else 0.0
    )
    orphan_fragments = max(0, fragments_total - linked_fragments)
    return {
        "fragments_total": fragments_total,
        "fragments_linked": linked_fragments,
        "coverage_percent": coverage_percent,
        "orphan_fragments": orphan_fragments,
    }


def _build_rag_profile(
    *,
    rag_focus: dict[str, Any],
) -> dict[str, Any]:
    entities = rag_focus.get("entities")
    evidence_edges = rag_focus.get("evidence_edges")
    active_entity_ids = rag_focus.get("active_entity_ids")
    return {
        "source": str(rag_focus.get("source") or "graph_fallback"),
        "entities_count": len(entities) if isinstance(entities, list) else 0,
        "evidence_edges_count": (
            len(evidence_edges) if isinstance(evidence_edges, list) else 0
        ),
        "active_entities_count": (
            len(active_entity_ids) if isinstance(active_entity_ids, list) else 0
        ),
        "grounding_score": rag_focus.get("grounding_score"),
    }


def _build_logit_profile(
    *,
    logit_lens: dict[str, Any],
) -> dict[str, Any]:
    checkpoints = logit_lens.get("checkpoints")
    interpretability = logit_lens.get("interpretability")
    interpretability_dict = (
        interpretability if isinstance(interpretability, dict) else {}
    )
    return {
        "source": str(logit_lens.get("source") or "probe_unavailable"),
        "status": str(logit_lens.get("status") or "probe_unavailable"),
        "checkpoints_count": len(checkpoints) if isinstance(checkpoints, list) else 0,
        "interpretable": bool(interpretability_dict.get("interpretable")),
        "confidence_band": str(
            interpretability_dict.get("confidence_band") or "unknown"
        ),
        "token_noise_ratio": float(
            interpretability_dict.get("token_noise_ratio") or 0.0
        ),
    }


def _format_float(value: Any, digits: int = 3) -> str:
    if not isinstance(value, (int, float)):
        return "n/a"
    return f"{float(value):.{digits}f}"


def _first_architecture_node(
    node_list: list[dict[str, Any]],
    role: str,
) -> dict[str, Any] | None:
    for item in node_list:
        if item.get("role") == role:
            return item
    return None


def _architecture_edge_labels(
    edge_list: list[dict[str, Any]],
    from_id: str,
    to_id: str,
) -> list[str]:
    return [
        str(edge.get("label") or f"{from_id} → {to_id}")
        for edge in edge_list
        if edge.get("from") == from_id and edge.get("to") == to_id
    ]


def _build_mlp_architecture_block(
    node_list: list[dict[str, Any]],
    edge_list: list[dict[str, Any]],
) -> dict[str, Any] | None:
    mlp_node = _first_architecture_node(node_list, "mlp")
    if mlp_node is None:
        return None
    mlp_id = str(mlp_node.get("id") or "mlp")
    residual_node = _first_architecture_node(node_list, "residual")
    residual_id = (
        str(residual_node.get("id") or "residual") if residual_node else "residual"
    )
    return {
        "kind": "mlp",
        "label": str(mlp_node.get("label") or "Response synthesis"),
        "summary": "MLP synthesizes hidden state into the residual path.",
        "detail": f"Source node {mlp_id} is the native architecture synthesis block.",
        "impact": "This block converts internal state into response-oriented synthesis.",
        "evidence": [
            *_architecture_edge_labels(edge_list, "layer", mlp_id)[:2],
            *_architecture_edge_labels(edge_list, mlp_id, residual_id)[:2],
        ],
    }


def _build_residual_architecture_block(
    node_list: list[dict[str, Any]],
    edge_list: list[dict[str, Any]],
) -> dict[str, Any] | None:
    residual_node = _first_architecture_node(node_list, "residual")
    if residual_node is None:
        return None
    residual_id = str(residual_node.get("id") or "residual")
    incoming = [
        str(edge.get("label") or f"{edge.get('from')} → {residual_id}")
        for edge in edge_list
        if edge.get("to") == residual_id
    ][:2]
    return {
        "kind": "residual",
        "label": str(residual_node.get("label") or "Reuse path"),
        "summary": "Residual merge keeps the active path reusable before decode.",
        "detail": f"Source node {residual_id} merges probe and synthesis paths.",
        "impact": "Residual flow keeps accumulated state available for the final decode.",
        "evidence": [
            *incoming,
            *_architecture_edge_labels(edge_list, residual_id, "output")[:2],
        ],
    }


def _build_architecture_blocks_payload(
    architecture_graph: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not isinstance(architecture_graph, dict):
        return []
    nodes = architecture_graph.get("nodes")
    edges = architecture_graph.get("edges")
    node_list = [
        item
        for item in (nodes if isinstance(nodes, list) else [])
        if isinstance(item, dict)
    ]
    edge_list = [
        item
        for item in (edges if isinstance(edges, list) else [])
        if isinstance(item, dict)
    ]
    blocks = [
        _build_mlp_architecture_block(node_list, edge_list),
        _build_residual_architecture_block(node_list, edge_list),
    ]
    return [block for block in blocks if block]


def _build_layer_response_linkage_payload(
    *,
    layer_id: int,
    layer_label: str,
    signals: list[dict[str, Any]],
    response_text: str,
    rag_focus: dict[str, Any],
    evidence_coverage: dict[str, Any],
) -> dict[str, Any]:
    fragments = _split_answer_fragments(response_text)
    answer_evidence_links_raw = rag_focus.get("answer_evidence_links")
    answer_evidence_links = (
        [
            str(link["fragment"])
            for link in answer_evidence_links_raw
            if isinstance(link, dict) and link.get("fragment") in fragments
        ]
        if isinstance(answer_evidence_links_raw, list)
        else []
    )
    linked_fragment_count = min(len(answer_evidence_links), len(fragments))
    coverage_percent = float(evidence_coverage.get("coverage_percent") or 0.0)
    dominant_signal_labels = [signal["label"] for signal in signals[:3]]
    linked_fragments = answer_evidence_links[:linked_fragment_count]
    summary = (
        f"{linked_fragment_count}/{len(fragments)} response fragment(s) are evidence-linked."
        if fragments
        else "No response fragments were captured for linkage."
    )
    if dominant_signal_labels:
        summary = f"{summary} Dominant signals: {', '.join(dominant_signal_labels)}."
    impact = (
        "These response fragments overlap with retrieved labels. No layer attribution was measured."
        if linked_fragment_count > 0
        else "This layer provides internal signals, but no response linkage was captured."
    )
    evidence = [
        f"coverage {coverage_percent:.2f}%",
        f"fragments {linked_fragment_count}/{len(fragments)}",
        *dominant_signal_labels[:3],
        *answer_evidence_links[:3],
    ]
    return {
        "status": "linked" if linked_fragment_count > 0 else "partial",
        "layer_id": layer_id,
        "layer_label": layer_label,
        "coverage_percent": coverage_percent,
        "fragment_count": len(fragments),
        "linked_fragment_count": linked_fragment_count,
        "linked_fragments": linked_fragments,
        "evidence_links": answer_evidence_links[:5],
        "dominant_signals": dominant_signal_labels,
        "summary": summary,
        "impact": impact,
        "evidence": evidence,
    }


def _collect_layer_ids(
    *,
    checkpoints: list[dict[str, Any]],
    attention_layers: list[dict[str, Any]],
    activation_layers: list[dict[str, Any]],
    mlp_activation: dict[str, Any] | None,
) -> tuple[list[int], list[int], int | None, list[int]]:
    checkpoint_layers = sorted(
        {
            int(layer_id)
            for checkpoint in checkpoints
            if isinstance(layer_id := checkpoint.get("layer"), int)
        }
    )
    attention_layer_ids = sorted(
        {
            int(layer_id)
            for layer in attention_layers
            if isinstance(layer_id := layer.get("layer"), int)
        }
    )
    saliency_anchor_layer = checkpoint_layers[-1] if checkpoint_layers else None
    if saliency_anchor_layer is None and attention_layer_ids:
        saliency_anchor_layer = attention_layer_ids[-1]
    activation_layer_ids = sorted(
        {
            int(layer_id)
            for layer in activation_layers
            if isinstance(layer_id := layer.get("layer"), int)
        }
    )
    mlp_layer_ids: list[int] = []
    if isinstance(mlp_activation, dict):
        mlp_layer = mlp_activation.get("mlp_layer")
        residual_layer = mlp_activation.get("residual_layer")
        for candidate in (mlp_layer, residual_layer):
            if isinstance(candidate, dict) and isinstance(candidate.get("layer"), int):
                mlp_layer_ids.append(int(candidate["layer"]))

    layer_id_candidates = [
        *checkpoint_layers,
        *attention_layer_ids,
        *activation_layer_ids,
        *mlp_layer_ids,
    ]
    if saliency_anchor_layer is not None:
        layer_id_candidates.append(saliency_anchor_layer)
    layer_ids = sorted(set(layer_id_candidates))
    return checkpoint_layers, attention_layer_ids, saliency_anchor_layer, layer_ids


def _build_layer_index(
    items: list[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    indexed: dict[int, dict[str, Any]] = {}
    for item in items:
        layer_id = item.get("layer")
        if isinstance(layer_id, int):
            indexed[layer_id] = item
    return indexed


def _is_probe_payload_available(payload: dict[str, Any] | None) -> bool:
    if not isinstance(payload, dict):
        return False
    status = str(payload.get("status") or "probe_unavailable")
    return status == "ok"


def _resolve_layer_internals_probe_status(
    *,
    logit_lens: dict[str, Any],
    hidden_state: dict[str, Any],
    attention: dict[str, Any],
) -> tuple[str, str]:
    probe_sources = [
        ("logit_lens", logit_lens),
        ("hidden_state", hidden_state),
        ("attention", attention),
    ]
    available_sources: list[str] = []
    for fallback_label, payload in probe_sources:
        if payload.get("source") == "probe_lite" or not _is_probe_payload_available(
            payload
        ):
            continue
        source_label = str(payload.get("source") or fallback_label).strip()
        available_sources.append(source_label or fallback_label)
    if not available_sources:
        return "probe_unavailable", "probe_unavailable"
    unique_sources = list(dict.fromkeys(available_sources))
    return ", ".join(unique_sources), "available"


def _build_checkpoint_layer_parts(
    *,
    layer_id: int,
    checkpoint: dict[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(checkpoint, dict):
        return {
            "signals": [],
            "evidence": [],
            "blocks": [],
            "state_delta": _NO_TRANSITION_DELTA_MESSAGE,
            "status": "observed",
        }

    top_k_raw = checkpoint.get("top_k")
    top_k_list = top_k_raw if isinstance(top_k_raw, list) else []
    top_token = str(checkpoint.get("top_token") or "n/a")
    confidence = checkpoint.get("confidence")
    checkpoint_percent = checkpoint.get("percent")
    changed = bool(checkpoint.get("changed"))
    checkpoint_label = f"checkpoint {checkpoint_percent}%"
    checkpoint_evidence = [
        f"{entry.get('token', '?')} ({_format_float(entry.get('score'))})"
        for entry in top_k_list[:3]
        if isinstance(entry, dict)
    ]
    signal = {
        "source": "logit_lens",
        "label": checkpoint_label,
        "detail": (
            f"top token {top_token}; confidence {_format_float(confidence, 2)}; "
            f"changed {'yes' if changed else 'no'}"
        ),
        "evidence": checkpoint_evidence,
    }
    block = {
        "kind": "logit_lens",
        "label": checkpoint_label,
        "summary": f"Top token {top_token} at checkpoint {checkpoint_percent}%.",
        "detail": (
            f"Confidence {_format_float(confidence, 2)}; "
            f"{'changed token path' if changed else 'stable token path'}."
        ),
        "impact": (
            "This checkpoint marks a structural change in the prediction path."
            if changed
            else "This checkpoint preserves the current prediction path."
        ),
        "evidence": checkpoint_evidence,
    }
    state_delta = (
        f"Prediction path shifts toward {top_token} at checkpoint {checkpoint_percent}%."
        if changed
        else f"Prediction path stays centered on {top_token} at checkpoint {checkpoint_percent}%."
    )
    evidence = [
        f"{checkpoint_label} layer {layer_id}: {top_token} ({_format_float(confidence, 2)})",
        *checkpoint_evidence,
    ]
    return {
        "signals": [signal],
        "evidence": evidence,
        "blocks": [block],
        "state_delta": state_delta,
        "status": "changed" if changed else "stable",
    }


def _build_attention_layer_parts(
    *,
    layer_id: int,
    attention_layer: dict[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(attention_layer, dict):
        return {
            "signals": [],
            "evidence": [],
            "blocks": [],
            "state_delta": None,
            "status": None,
        }

    heads_raw = attention_layer.get("heads")
    head_list = heads_raw if isinstance(heads_raw, list) else []
    head_entries: list[dict[str, Any]] = []
    link_samples: list[str] = []
    for head in head_list[:2]:
        if not isinstance(head, dict):
            continue
        links_raw = head.get("top_links")
        link_list = links_raw if isinstance(links_raw, list) else []
        head_entries.append(
            {
                "head": int(head.get("head") or 0),
                "summary": f"{len(link_list)} link(s)",
                "detail": "Strong attention links from this head.",
                "evidence": [
                    f"{link.get('from_token', '?')} → {link.get('to_token', '?')} ({_format_float(link.get('weight'))})"
                    for link in link_list[:4]
                    if isinstance(link, dict)
                ],
            }
        )
        for link in link_list[:2]:
            if not isinstance(link, dict):
                continue
            link_samples.append(
                f"head {head.get('head', '?')}: {link.get('from_token', '?')} → {link.get('to_token', '?')} ({_format_float(link.get('weight'))})"
            )

    link_total = sum(
        len(head.get("top_links") or []) for head in head_list if isinstance(head, dict)
    )
    summary = f"{len(head_list)} head(s) and {link_total} link(s) reshape the active representation."
    return {
        "signals": [
            {
                "source": "attention",
                "label": f"attention layer {layer_id}",
                "detail": f"{len(head_list)} head(s) with {link_total} link(s)",
                "evidence": link_samples[:4],
            }
        ],
        "evidence": [
            f"attention layer {layer_id}: {len(head_list)} head(s)",
            *link_samples[:4],
        ],
        "blocks": [
            {
                "kind": "attention",
                "label": f"attention layer {layer_id}",
                "summary": summary,
                "detail": "Attention exposes the strongest links between the current tokens.",
                "impact": "Attention shifts how the layer reads the current context.",
                "heads": head_entries,
                "evidence": link_samples[:4],
            }
        ],
        "state_delta": f"Attention reshapes the active representation across {len(head_list)} head(s).",
        "status": "inspection",
    }


def _build_saliency_layer_parts(
    *,
    layer_id: int,
    saliency_anchor_layer: int | None,
    saliency: dict[str, Any],
    token_weights: list[dict[str, Any]],
) -> dict[str, Any]:
    if saliency_anchor_layer is None or layer_id != saliency_anchor_layer:
        return {
            "signals": [],
            "evidence": [],
            "blocks": [],
            "state_delta": None,
            "status": None,
        }
    saliency_method = str(saliency.get("method") or "unknown")
    target_token = str(saliency.get("target_output_token") or "n/a")
    token_weight_samples = [
        f"{entry.get('token', '?')} ({_format_float(entry.get('weight'))})"
        for entry in token_weights[:5]
        if isinstance(entry, dict)
    ]
    return {
        "signals": [
            {
                "source": "saliency",
                "label": f"saliency target {target_token}",
                "detail": (
                    f"method {saliency_method}; {len(token_weights)} weighted token(s)"
                ),
                "evidence": token_weight_samples,
            }
        ],
        "evidence": [
            f"saliency target {target_token} via {saliency_method}",
            *token_weight_samples,
        ],
        "blocks": [
            {
                "kind": "saliency",
                "label": f"saliency target {target_token}",
                "summary": f"Saliency is anchored to {target_token} via {saliency_method}.",
                "detail": f"{len(token_weights)} weighted token(s) highlight the target path.",
                "impact": "Saliency makes the strongest supporting tokens visible.",
                "evidence": token_weight_samples,
            }
        ],
        "state_delta": f"Saliency concentrates the explanation around {target_token}.",
        "status": "inspection",
    }


def _merge_layer_status(current_status: str, incoming_status: str | None) -> str:
    if incoming_status is None:
        return current_status
    if current_status == "observed":
        return incoming_status
    return current_status


def _build_layer_summary(
    signals: list[dict[str, Any]],
    blocks: list[dict[str, Any]],
) -> str:
    summary_parts = [signal["detail"] for signal in signals[:3]]
    summary = (
        "; ".join(summary_parts)
        if summary_parts
        else "No probe data captured for this layer."
    )
    if blocks:
        return f"{summary} | {len(blocks)} block(s) resolved."
    return summary


def _resolve_layer_state_delta(
    *,
    checkpoint_state_delta: str,
    attention_state_delta: str | None,
    saliency_state_delta: str | None,
) -> str:
    if checkpoint_state_delta != _NO_TRANSITION_DELTA_MESSAGE:
        return checkpoint_state_delta
    if isinstance(attention_state_delta, str):
        return attention_state_delta
    if isinstance(saliency_state_delta, str):
        return saliency_state_delta
    return checkpoint_state_delta


def _build_layer_entry_payload(
    *,
    layer_id: int,
    checkpoint_parts: dict[str, Any],
    attention_parts: dict[str, Any],
    saliency_parts: dict[str, Any],
    response_text: str,
    rag_focus: dict[str, Any],
    evidence_coverage: dict[str, Any],
) -> dict[str, Any]:
    signals = [
        *checkpoint_parts["signals"],
        *attention_parts["signals"],
        *saliency_parts["signals"],
    ]
    evidence = [
        *checkpoint_parts["evidence"],
        *attention_parts["evidence"],
        *saliency_parts["evidence"],
    ]
    blocks = [
        *checkpoint_parts["blocks"],
        *attention_parts["blocks"],
        *saliency_parts["blocks"],
    ]
    status = checkpoint_parts["status"]
    status = _merge_layer_status(status, attention_parts["status"])
    status = _merge_layer_status(status, saliency_parts["status"])
    state_delta = _resolve_layer_state_delta(
        checkpoint_state_delta=checkpoint_parts["state_delta"],
        attention_state_delta=attention_parts["state_delta"],
        saliency_state_delta=saliency_parts["state_delta"],
    )
    response_linkage = _build_layer_response_linkage_payload(
        layer_id=layer_id,
        layer_label=f"Layer {layer_id}",
        signals=signals,
        response_text=response_text,
        rag_focus=rag_focus,
        evidence_coverage=evidence_coverage,
    )
    return {
        "id": f"layer_{layer_id}",
        "layer": layer_id,
        "label": f"Layer {layer_id}",
        "status": status,
        "summary": _build_layer_summary(signals, blocks),
        "state_delta": state_delta,
        "blocks": blocks,
        "signals": signals,
        "response_linkage": response_linkage,
        "evidence": evidence[:8],
    }


def _build_layer_internals_notes(
    *,
    process_steps_count: int,
    timeline_step_count: int,
    saliency_anchor_layer: int | None,
) -> list[str]:
    notes = [
        "Source data comes from logit_lens.checkpoints, attention.layers and saliency.token_weights.",
        "Hidden-state activation path is sourced separately from hidden.hidden_slice.",
        f"Process trace steps: {process_steps_count}",
        f"Timeline steps: {timeline_step_count}",
    ]
    if saliency_anchor_layer is not None:
        notes.append(
            f"Saliency is anchored to layer {saliency_anchor_layer} because the payload does not carry an explicit hidden-layer index."
        )
    return notes


def _build_layer_internals_summary_payload(
    *,
    layers: list[dict[str, Any]],
    architecture_blocks: list[dict[str, Any]],
    activation_summary: dict[str, Any],
    activation_layers: list[dict[str, Any]],
    activation_transitions: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    attention_layers: list[dict[str, Any]],
    token_weights: list[dict[str, Any]],
    process_steps_count: int,
    timeline_step_count: int,
) -> dict[str, Any]:
    return {
        "layer_count": len(layers),
        "block_count": sum(len(layer.get("blocks") or []) for layer in layers),
        "architecture_block_count": len(architecture_blocks),
        "activation_layer_count": int(
            activation_summary.get("selected_layer_count") or len(activation_layers)
        ),
        "activation_transition_count": int(
            activation_summary.get("transition_count") or len(activation_transitions)
        ),
        "checkpoint_count": len(checkpoints),
        "attention_layer_count": len(attention_layers),
        "saliency_token_count": len(token_weights),
        "process_step_count": process_steps_count,
        "timeline_step_count": timeline_step_count,
    }


def _build_layer_internals_payload(
    *,
    process_trace: dict[str, Any] | None,
    analysis_timeline: list[dict[str, Any]],
    hidden_state: dict[str, Any],
    logit_lens: dict[str, Any],
    attention: dict[str, Any],
    saliency: dict[str, Any],
    architecture_graph: dict[str, Any] | None,
    rag_focus: dict[str, Any],
    evidence_coverage: dict[str, Any],
    response_text: str,
    mlp_activation: dict[str, Any] | None,
) -> dict[str, Any]:
    # Ollama checkpoints represent positions in the answer, not network layers.
    checkpoints_raw = (
        []
        if logit_lens.get("source") == "probe_lite"
        else logit_lens.get("checkpoints")
    )
    attention_layers_raw = attention.get("layers")
    token_weights_raw = saliency.get("token_weights")
    checkpoints = [
        item
        for item in (checkpoints_raw if isinstance(checkpoints_raw, list) else [])
        if isinstance(item, dict)
    ]
    attention_layers = [
        item
        for item in (
            attention_layers_raw if isinstance(attention_layers_raw, list) else []
        )
        if isinstance(item, dict)
    ]
    token_weights = [
        item
        for item in (token_weights_raw if isinstance(token_weights_raw, list) else [])
        if isinstance(item, dict)
    ]
    activation_layers_raw = hidden_state.get("layers")
    activation_layers = [
        item
        for item in (
            activation_layers_raw if isinstance(activation_layers_raw, list) else []
        )
        if isinstance(item, dict)
    ]
    (
        _checkpoint_layers,
        _attention_layer_ids,
        saliency_anchor_layer,
        layer_ids,
    ) = _collect_layer_ids(
        checkpoints=checkpoints,
        attention_layers=attention_layers,
        activation_layers=activation_layers,
        mlp_activation=mlp_activation,
    )
    checkpoint_by_layer = _build_layer_index(checkpoints)
    attention_by_layer = _build_layer_index(attention_layers)

    process_steps = (
        process_trace.get("step_count") if isinstance(process_trace, dict) else None
    )
    process_steps_count = int(process_steps or 0)
    timeline_step_count = len(analysis_timeline)
    architecture_blocks = _build_architecture_blocks_payload(architecture_graph)
    activation_transitions_raw = hidden_state.get("transitions")
    activation_transitions = [
        item
        for item in (
            activation_transitions_raw
            if isinstance(activation_transitions_raw, list)
            else []
        )
        if isinstance(item, dict)
    ]
    activation_summary_raw = hidden_state.get("summary")
    activation_summary = (
        activation_summary_raw if isinstance(activation_summary_raw, dict) else {}
    )
    layers: list[dict[str, Any]] = []

    for layer_id in layer_ids:
        checkpoint_parts = _build_checkpoint_layer_parts(
            layer_id=layer_id,
            checkpoint=checkpoint_by_layer.get(layer_id),
        )
        attention_parts = _build_attention_layer_parts(
            layer_id=layer_id,
            attention_layer=attention_by_layer.get(layer_id),
        )
        saliency_parts = _build_saliency_layer_parts(
            layer_id=layer_id,
            saliency_anchor_layer=saliency_anchor_layer,
            saliency=saliency,
            token_weights=token_weights,
        )
        layers.append(
            _build_layer_entry_payload(
                layer_id=layer_id,
                checkpoint_parts=checkpoint_parts,
                attention_parts=attention_parts,
                saliency_parts=saliency_parts,
                response_text=response_text,
                rag_focus=rag_focus,
                evidence_coverage=evidence_coverage,
            )
        )

    notes = [
        *_build_layer_internals_notes(
            process_steps_count=process_steps_count,
            timeline_step_count=timeline_step_count,
            saliency_anchor_layer=saliency_anchor_layer,
        )
    ]

    combined_source, combined_status = _resolve_layer_internals_probe_status(
        logit_lens=logit_lens,
        hidden_state=hidden_state,
        attention=attention,
    )

    return {
        "source": combined_source,
        "status": combined_status,
        "mode": "probe_runtime",
        "summary": _build_layer_internals_summary_payload(
            layers=layers,
            architecture_blocks=architecture_blocks,
            activation_summary=activation_summary,
            activation_layers=activation_layers,
            activation_transitions=activation_transitions,
            checkpoints=checkpoints,
            attention_layers=attention_layers,
            token_weights=token_weights,
            process_steps_count=process_steps_count,
            timeline_step_count=timeline_step_count,
        ),
        "layers": layers,
        "architecture_blocks": architecture_blocks,
        "activation_path": hidden_state,
        "mlp_activation": mlp_activation,
        "notes": notes,
    }


def _build_operator_reason_codes(
    *,
    rag_source: str,
    coverage_percent: float,
    logit_source: str,
    proxy_active: bool,
    stream_quality: str,
    token_noise_ratio: float,
) -> list[str]:
    coverage_code = "R2_COVERAGE_LOW"
    if coverage_percent >= 70.0:
        coverage_code = "R2_COVERAGE_HIGH"
    elif coverage_percent >= 40.0:
        coverage_code = "R2_COVERAGE_MEDIUM"

    stream_code = "R4_STREAM_DEGRADED"
    if stream_quality in {"live_streaming", "single_chunk"}:
        stream_code = "R4_STREAM_OK"
    elif stream_quality == "single_chunk_delayed":
        stream_code = "R4_STREAM_DELAYED"

    noise_code = "R5_LOGIT_NOISE_LOW"
    if token_noise_ratio >= 0.7:
        noise_code = "R5_LOGIT_NOISE_HIGH"
    elif token_noise_ratio >= 0.35:
        noise_code = "R5_LOGIT_NOISE_MEDIUM"

    probe_code = "R3_PROBE_FALLBACK"
    if logit_source in {"probe_runtime", "probe_lite"}:
        probe_code = "R3_PROBE_PROXY" if proxy_active else "R3_PROBE_RUNTIME"

    return [
        "R1_RUNTIME_TRACE" if rag_source == "runtime_trace" else "R1_GRAPH_FALLBACK",
        coverage_code,
        probe_code,
        stream_code,
        noise_code,
    ]


def _resolve_operator_verdict(
    *,
    rag_source: str,
    coverage_percent: float,
    grounding_score: Any,
) -> tuple[str, str]:
    grounded = (
        rag_source == "runtime_trace"
        and coverage_percent >= 60.0
        and isinstance(grounding_score, (int, float))
        and float(grounding_score) >= 0.55
    )
    weakly_grounded = rag_source == "runtime_trace" and coverage_percent > 0
    if grounded:
        return ("grounded", "high" if coverage_percent >= 75 else "medium")
    if weakly_grounded:
        return ("weakly_grounded", "medium")
    return ("ungrounded", "low")


def _build_operator_conclusion_payload(
    *,
    rag_focus: dict[str, Any],
    logit_lens: dict[str, Any],
    evidence_coverage: dict[str, Any],
    stream_profile: dict[str, Any],
    analysis_capabilities: dict[str, Any],
) -> dict[str, Any]:
    rag_source = str(rag_focus.get("source") or "graph_fallback")
    logit_source = str(logit_lens.get("source") or "probe_unavailable")
    grounding_score = rag_focus.get("grounding_score")
    coverage_percent = float(evidence_coverage.get("coverage_percent") or 0.0)
    stream_quality = str(stream_profile.get("stream_quality") or "no_content")
    interpretability = logit_lens.get("interpretability")
    interpretability_dict = (
        interpretability if isinstance(interpretability, dict) else {}
    )
    token_noise_ratio = float(interpretability_dict.get("token_noise_ratio") or 0.0)
    proxy_active = bool(analysis_capabilities.get("proxy_active"))
    reason_codes = _build_operator_reason_codes(
        rag_source=rag_source,
        coverage_percent=coverage_percent,
        logit_source=logit_source,
        proxy_active=proxy_active,
        stream_quality=stream_quality,
        token_noise_ratio=token_noise_ratio,
    )
    verdict, confidence = _resolve_operator_verdict(
        rag_source=rag_source,
        coverage_percent=coverage_percent,
        grounding_score=grounding_score,
    )

    partial = (
        rag_source != "runtime_trace" or logit_source != "probe_runtime" or proxy_active
    )
    if proxy_active and logit_source in {"probe_runtime", "probe_lite"}:
        internals_quality = "proxy_probe"
    elif logit_source == "probe_runtime":
        internals_quality = "runtime_probe"
    else:
        internals_quality = "fallback_probe"

    return {
        "verdict": verdict,
        "confidence_tier": confidence,
        "partial": partial,
        "reason_codes": reason_codes,
        "stream_quality": stream_quality,
        "internals_quality": internals_quality,
        "evidence_coverage_percent": coverage_percent,
        "token_noise_ratio": round(token_noise_ratio, 4),
    }


def _capability_from_probe_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    source = str((payload or {}).get("source") or "probe_unavailable")
    status = str((payload or {}).get("status") or "probe_unavailable")
    available = source in {"probe_runtime", "probe_lite"} and status == "ok"
    raw_code = (payload or {}).get("code")
    code = str(raw_code).strip() if isinstance(raw_code, str) else ""
    proxy = source == "probe_lite" or bool(code and "_proxy_" in code)
    native = bool(available and not proxy)
    reason = code or ("ok" if available else "probe_unavailable")
    availability_class = _resolve_availability_class(
        native=native,
        available=available,
        proxy=proxy,
        status=status,
        reason=reason,
    )
    return {
        "available": available,
        "native": native,
        "proxy": proxy,
        "source": source,
        "status": status,
        "reason": reason,
        "availability_class": availability_class,
    }


def _is_probe_failure_reason(reason: str) -> bool:
    return reason in {
        "probe_failed",
        "failed",
        "runtime_error",
        "probe_transport_error",
    } or reason.startswith("probe_timeout")


def _resolve_availability_class(
    *,
    native: bool,
    available: bool,
    proxy: bool,
    status: str,
    reason: str,
) -> str:
    if native:
        return "native_ok"
    if available and proxy:
        return "proxy_ok"
    if status == "failed" or _is_probe_failure_reason(reason):
        return "failed"
    return "unavailable"


def _build_probe_limits_payload(limits: dict[str, Any]) -> dict[str, Any]:
    return {
        "timeout_seconds": float(limits.get("timeout_seconds") or 0.0),
        "max_attempts": int(limits.get("max_attempts") or 0),
        "max_top_k": int(limits.get("max_top_k") or 0),
        "max_layer_count": int(limits.get("max_layer_count") or 0),
        "max_head_count": int(limits.get("max_head_count") or 0),
        "max_prompt_tokens": int(limits.get("max_prompt_tokens") or 0),
    }


def _resolve_internals_verdict(
    *,
    available_count: int,
    native_available_count: int,
    total_count: int,
) -> str:
    if native_available_count == total_count:
        return "full"
    if available_count > 0:
        return "partial"
    return "fallback_only"


def _build_analysis_capabilities_payload(
    *,
    hidden_state: dict[str, Any] | None,
    attention: dict[str, Any] | None,
    saliency: dict[str, Any] | None,
    logit_lens: dict[str, Any] | None,
    probe_health: dict[str, Any] | None,
) -> dict[str, Any]:
    hidden_state_capability = _capability_from_probe_payload(hidden_state)
    attention_capability = _capability_from_probe_payload(attention)
    saliency_capability = _capability_from_probe_payload(saliency)
    logit_lens_capability = _capability_from_probe_payload(logit_lens)
    available_count = sum(
        1
        for capability in (
            hidden_state_capability,
            attention_capability,
            saliency_capability,
            logit_lens_capability,
        )
        if capability["available"]
    )
    native_available_count = sum(
        1
        for capability in (
            hidden_state_capability,
            attention_capability,
            saliency_capability,
            logit_lens_capability,
        )
        if capability.get("native")
    )
    proxy_active = any(
        bool(capability.get("proxy"))
        for capability in (
            hidden_state_capability,
            attention_capability,
            saliency_capability,
            logit_lens_capability,
        )
    )
    total_count = 4
    probe_health_dict = probe_health if isinstance(probe_health, dict) else {}
    limits = probe_health_dict.get("limits")
    limits_dict = limits if isinstance(limits, dict) else {}
    internals_verdict = _resolve_internals_verdict(
        available_count=available_count,
        native_available_count=native_available_count,
        total_count=total_count,
    )
    introspection_level = "none"
    if native_available_count == total_count:
        introspection_level = "full"
    elif available_count > 0:
        introspection_level = "lite"
    return {
        "hidden_state": hidden_state_capability,
        "attention": attention_capability,
        "saliency": saliency_capability,
        "logit_lens": logit_lens_capability,
        "available_count": available_count,
        "native_available_count": native_available_count,
        "total_count": total_count,
        "proxy_active": proxy_active,
        "probe_profile": str(probe_health_dict.get("profile") or "unknown"),
        "probe_enabled": bool(probe_health_dict.get("enabled")),
        "probe_healthy": bool(probe_health_dict.get("healthy")),
        "probe_status": str(probe_health_dict.get("status") or "unknown"),
        "runtime_supported": bool(probe_health_dict.get("runtime_supported")),
        "endpoint_configured": bool(probe_health_dict.get("endpoint_configured")),
        "model_whitelisted": bool(probe_health_dict.get("model_whitelisted")),
        "limits": _build_probe_limits_payload(limits_dict),
        "internals_verdict": internals_verdict,
        "introspection_level": introspection_level,
    }


def _record_run_trends(
    *,
    process_trace: dict[str, Any] | None,
    rag_profile: dict[str, Any],
    logit_profile: dict[str, Any],
    stream_profile: dict[str, Any],
    evidence_coverage: dict[str, Any],
    mlp_activation: dict[str, Any] | None = None,
    settings: Any = None,
) -> dict[str, Any] | None:
    request_id = ""
    if isinstance(process_trace, dict):
        request_id = str(process_trace.get("request_id") or "").strip()
    if not request_id:
        request_id = f"run-{int(time.time() * 1000)}-{uuid4().hex[:8]}"
    coverage_raw = evidence_coverage.get("coverage_percent")
    first_content_raw = stream_profile.get("time_to_first_content_ms")
    token_noise_raw = logit_profile.get("token_noise_ratio")
    coverage_percent = (
        float(coverage_raw) if isinstance(coverage_raw, (int, float)) else None
    )
    first_content_ms = (
        float(first_content_raw)
        if isinstance(first_content_raw, (int, float))
        else None
    )
    token_noise_ratio = (
        float(token_noise_raw) if isinstance(token_noise_raw, (int, float)) else None
    )

    mlp_l2 = None
    residual_l2 = None
    delta_l2 = None
    cosine_similarity = None
    if isinstance(mlp_activation, dict):
        tensor_activation = mlp_activation.get("tensor_activation")
        if isinstance(tensor_activation, dict):
            norms = tensor_activation.get("norms")
            if isinstance(norms, dict):
                mlp_l2 = norms.get("mlp_l2")
                residual_l2 = norms.get("residual_l2")
                delta_l2 = norms.get("delta_l2")
                cosine_similarity = norms.get("cosine_similarity")

    return record_operator_run(
        request_id=request_id,
        rag_source=str(rag_profile.get("source") or "graph_fallback"),
        probe_source=str(logit_profile.get("source") or "probe_unavailable"),
        stream_quality=str(stream_profile.get("stream_quality") or "unknown"),
        coverage_percent=coverage_percent,
        first_content_ms=first_content_ms,
        token_noise_ratio=token_noise_ratio,
        mlp_l2=mlp_l2,
        residual_l2=residual_l2,
        delta_l2=delta_l2,
        cosine_similarity=cosine_similarity,
        settings=settings,
    )


async def _record_run_trends_async(
    *,
    process_trace: dict[str, Any] | None,
    rag_profile: dict[str, Any],
    logit_profile: dict[str, Any],
    stream_profile: dict[str, Any],
    evidence_coverage: dict[str, Any],
    mlp_activation: dict[str, Any] | None = None,
    settings: Any = None,
) -> dict[str, Any] | None:
    return await asyncio.to_thread(
        _record_run_trends,
        process_trace=process_trace,
        rag_profile=rag_profile,
        logit_profile=logit_profile,
        stream_profile=stream_profile,
        evidence_coverage=evidence_coverage,
        mlp_activation=mlp_activation,
        settings=settings,
    )


def _build_skipped_analysis_result(
    prompt: str, runtime: dict[str, Any]
) -> dict[str, Any]:
    timeline: list[dict[str, Any]] = [
        {
            "id": "snapshot_before",
            "label": _TIMELINE_LABEL_SNAPSHOT_CAPTURED,
            "status": "done",
            "detail": runtime["label"],
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 0,
        },
        {
            "id": "request_ready",
            "label": _TIMELINE_LABEL_PROMPT_PREPARED,
            "status": "done",
            "detail": prompt,
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 10,
        },
        {
            "id": "stream_opened",
            "label": _TIMELINE_LABEL_STREAM_OPENED,
            "status": "skipped",
            "detail": _TIMELINE_DETAIL_LIVE_ANALYSIS_DISABLED,
            "reason_code": "live_analysis_disabled",
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 20,
        },
        {
            "id": "first_chunk",
            "label": _TIMELINE_LABEL_FIRST_CONTENT_CHUNK,
            "status": "skipped",
            "detail": _TIMELINE_DETAIL_LIVE_ANALYSIS_DISABLED,
            "reason_code": "live_analysis_disabled",
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 40,
        },
        {
            "id": "response_finalized",
            "label": _TIMELINE_LABEL_RESPONSE_ASSEMBLED,
            "status": "skipped",
            "detail": _TIMELINE_DETAIL_LIVE_ANALYSIS_DISABLED,
            "reason_code": "live_analysis_disabled",
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 85,
        },
        {
            "id": "logit_lens_probe",
            "label": _TIMELINE_LABEL_LOGIT_LENS,
            "status": "skipped",
            "detail": "probe_unavailable",
            "reason_code": "live_analysis_disabled",
            "path": "internals_path",
            "at_ms": 0.0,
            "progress": 90,
        },
        {
            "id": "attention_probe",
            "label": _TIMELINE_LABEL_ATTENTION,
            "status": "skipped",
            "detail": "attention_unavailable",
            "reason_code": "live_analysis_disabled",
            "path": "internals_path",
            "at_ms": 0.0,
            "progress": 93,
        },
        {
            "id": "saliency_probe",
            "label": _TIMELINE_LABEL_SALIENCY,
            "status": "skipped",
            "detail": "saliency_unavailable",
            "reason_code": "live_analysis_disabled",
            "path": "internals_path",
            "at_ms": 0.0,
            "progress": 96,
        },
        {
            "id": "snapshot_after",
            "label": _TIMELINE_LABEL_SNAPSHOT_REFRESHED,
            "status": "skipped",
            "detail": _TIMELINE_DETAIL_LIVE_ANALYSIS_DISABLED,
            "reason_code": "live_analysis_disabled",
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 100,
        },
    ]
    return {
        "analysis_enabled": False,
        "status": "skipped",
        "skipped_reason": "live_analysis_disabled",
        "analysis": {
            "prompt": prompt,
            "response": "",
            "chunk_count": 0,
            "events": [],
            "timeline_step_count": len(timeline),
            "timeline": timeline,
            "elapsed_ms": 0.0,
            "provider": runtime["provider"],
            "model": runtime["model"],
            "runtime_label": runtime["label"],
        },
    }


def _build_degraded_mode_skipped_result(
    *,
    prompt: str,
    runtime: dict[str, Any],
    request_ready_at_ms: float,
    elapsed_ms: float,
    error_code: str = _DEGRADED_POLICY_BLOCK,
    detail: str = "Traffic control degraded mode active",
) -> dict[str, Any]:
    timeline: list[dict[str, Any]] = [
        {
            "id": "snapshot_before",
            "label": _TIMELINE_LABEL_SNAPSHOT_CAPTURED,
            "status": "done",
            "detail": runtime["label"],
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 0,
        },
        {
            "id": "request_ready",
            "label": _TIMELINE_LABEL_PROMPT_PREPARED,
            "status": "done",
            "detail": prompt,
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 10,
        },
        {
            "id": "stream_opened",
            "label": _TIMELINE_LABEL_STREAM_OPENED,
            "status": "skipped",
            "detail": detail,
            "reason_code": error_code,
            "path": "answer_path",
            "at_ms": elapsed_ms,
            "progress": 20,
        },
        {
            "id": "first_chunk",
            "label": _TIMELINE_LABEL_FIRST_CONTENT_CHUNK,
            "status": "skipped",
            "detail": detail,
            "reason_code": error_code,
            "path": "answer_path",
            "at_ms": elapsed_ms,
            "progress": 40,
        },
        {
            "id": "response_finalized",
            "label": _TIMELINE_LABEL_RESPONSE_ASSEMBLED,
            "status": "skipped",
            "detail": detail,
            "reason_code": error_code,
            "path": "answer_path",
            "at_ms": elapsed_ms,
            "progress": 85,
        },
        {
            "id": "logit_lens_probe",
            "label": _TIMELINE_LABEL_LOGIT_LENS,
            "status": "skipped",
            "detail": "probe_unavailable",
            "reason_code": error_code,
            "path": "internals_path",
            "at_ms": elapsed_ms,
            "progress": 90,
        },
        {
            "id": "attention_probe",
            "label": _TIMELINE_LABEL_ATTENTION,
            "status": "skipped",
            "detail": "attention_unavailable",
            "reason_code": error_code,
            "path": "internals_path",
            "at_ms": elapsed_ms,
            "progress": 93,
        },
        {
            "id": "saliency_probe",
            "label": _TIMELINE_LABEL_SALIENCY,
            "status": "skipped",
            "detail": "saliency_unavailable",
            "reason_code": error_code,
            "path": "internals_path",
            "at_ms": elapsed_ms,
            "progress": 96,
        },
        {
            "id": "snapshot_after",
            "label": _TIMELINE_LABEL_SNAPSHOT_REFRESHED,
            "status": "skipped",
            "detail": detail,
            "reason_code": error_code,
            "path": "answer_path",
            "at_ms": elapsed_ms,
            "progress": 100,
        },
    ]
    return {
        "analysis_enabled": True,
        "status": "skipped",
        "skipped_reason": "traffic_control_degraded_mode",
        "snapshot_after": None,
        "analysis": {
            "prompt": prompt,
            "response": "",
            "chunk_count": 0,
            "events": ["skipped"],
            "timeline_step_count": len(timeline),
            "timeline": timeline,
            "elapsed_ms": elapsed_ms,
            "provider": runtime["provider"],
            "model": runtime["model"],
            "runtime_label": runtime["label"],
            "request_ready_ms": request_ready_at_ms,
            "response_received_ms": request_ready_at_ms,
            "snapshot_after_ms": None,
            "process": None,
            "error": _TRAFFIC_CONTROL_DEGRADED_ERROR,
            "error_code": error_code,
        },
    }


def _build_model_drift_skipped_result(
    *,
    prompt: str,
    runtime: dict[str, Any],
    request_ready_at_ms: float,
    drift_issue: dict[str, Any],
) -> dict[str, Any]:
    issue_text = str(drift_issue.get("issue") or "Model drift detected").strip()
    runtime_active_model_id = drift_issue.get("runtime_active_model_id")
    daemon_target_model = drift_issue.get("daemon_target_model")
    detail_suffix = ""
    if runtime_active_model_id or daemon_target_model:
        detail_suffix = (
            f" (runtime_active_model_id={runtime_active_model_id or 'n/a'}, "
            f"daemon_target_model={daemon_target_model or 'n/a'})"
        )
    emit_runtime_model_event(
        "runtime_model_mismatch_detected",
        source="introspection_preflight",
        runtime=str(runtime.get("provider") or ""),
        runtime_active_model_id=runtime_active_model_id or "n/a",
        daemon_target_model=daemon_target_model or "n/a",
    )
    detail = f"{issue_text}{detail_suffix}"
    timeline: list[dict[str, Any]] = [
        {
            "id": "snapshot_before",
            "label": _TIMELINE_LABEL_SNAPSHOT_CAPTURED,
            "status": "done",
            "detail": runtime["label"],
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 0,
        },
        {
            "id": "request_ready",
            "label": _TIMELINE_LABEL_PROMPT_PREPARED,
            "status": "done",
            "detail": prompt,
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 10,
        },
        {
            "id": "stream_opened",
            "label": _TIMELINE_LABEL_STREAM_OPENED,
            "status": "skipped",
            "detail": detail,
            "reason_code": "model_drift_detected",
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 20,
        },
        {
            "id": "first_chunk",
            "label": _TIMELINE_LABEL_FIRST_CONTENT_CHUNK,
            "status": "skipped",
            "detail": detail,
            "reason_code": "model_drift_detected",
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 40,
        },
        {
            "id": "response_finalized",
            "label": _TIMELINE_LABEL_RESPONSE_ASSEMBLED,
            "status": "skipped",
            "detail": detail,
            "reason_code": "model_drift_detected",
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 85,
        },
        {
            "id": "logit_lens_probe",
            "label": _TIMELINE_LABEL_LOGIT_LENS,
            "status": "skipped",
            "detail": "probe_unavailable",
            "reason_code": "model_drift_detected",
            "path": "internals_path",
            "at_ms": request_ready_at_ms,
            "progress": 90,
        },
        {
            "id": "attention_probe",
            "label": _TIMELINE_LABEL_ATTENTION,
            "status": "skipped",
            "detail": "attention_unavailable",
            "reason_code": "model_drift_detected",
            "path": "internals_path",
            "at_ms": request_ready_at_ms,
            "progress": 93,
        },
        {
            "id": "saliency_probe",
            "label": _TIMELINE_LABEL_SALIENCY,
            "status": "skipped",
            "detail": "saliency_unavailable",
            "reason_code": "model_drift_detected",
            "path": "internals_path",
            "at_ms": request_ready_at_ms,
            "progress": 96,
        },
        {
            "id": "snapshot_after",
            "label": _TIMELINE_LABEL_SNAPSHOT_REFRESHED,
            "status": "skipped",
            "detail": detail,
            "reason_code": "model_drift_detected",
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 100,
        },
    ]
    return {
        "analysis_enabled": True,
        "status": "skipped",
        "skipped_reason": "model_drift_detected",
        "snapshot_after": None,
        "analysis": {
            "prompt": prompt,
            "response": "",
            "chunk_count": 0,
            "events": ["skipped"],
            "timeline_step_count": len(timeline),
            "timeline": timeline,
            "elapsed_ms": request_ready_at_ms,
            "provider": runtime["provider"],
            "model": runtime["model"],
            "runtime_label": runtime["label"],
            "request_ready_ms": request_ready_at_ms,
            "response_received_ms": request_ready_at_ms,
            "snapshot_after_ms": None,
            "process": None,
            "error": _MODEL_DRIFT_DETECTED_ERROR,
            "error_code": _MODEL_DRIFT_DETECTED_ERROR,
            "runtime_active_model_id": runtime_active_model_id,
            "daemon_target_model": daemon_target_model,
        },
    }


def _resolve_degraded_error_details(error: Exception) -> tuple[str, str] | None:
    message = str(error or "").strip()
    normalized = message.lower()
    if not normalized:
        return None
    if "circuit breaker open" in normalized:
        return _DEGRADED_CIRCUIT_OPEN, message
    if (
        "traffic control is in degraded mode" in normalized
        or "degraded mode active" in normalized
        or "global outbound request cap exceeded" in normalized
        or "rate limit exceeded" in normalized
    ):
        return _DEGRADED_POLICY_BLOCK, message
    if (
        "connect error" in normalized
        or "connection refused" in normalized
        or "name or service not known" in normalized
        or "timed out" in normalized
    ):
        return _DEGRADED_ENDPOINT_UNREACHABLE, message
    return None


def _build_running_analysis_result(
    *,
    prompt: str,
    runtime: dict[str, Any],
    request_ready_at_ms: float,
) -> dict[str, Any]:
    timeline: list[dict[str, Any]] = [
        {
            "id": "snapshot_before",
            "label": _TIMELINE_LABEL_SNAPSHOT_CAPTURED,
            "status": "done",
            "detail": runtime["label"],
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 0,
        },
        {
            "id": "request_ready",
            "label": _TIMELINE_LABEL_PROMPT_PREPARED,
            "status": "done",
            "detail": prompt,
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 10,
        },
        {
            "id": "stream_opened",
            "label": _TIMELINE_LABEL_STREAM_OPENED,
            "status": "running",
            "detail": _TIMELINE_DETAIL_AWAITING_STREAMED_CONTENT,
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 20,
        },
        {
            "id": "first_chunk",
            "label": _TIMELINE_LABEL_FIRST_CONTENT_CHUNK,
            "status": "pending",
            "detail": _TIMELINE_DETAIL_AWAITING_STREAMED_CONTENT,
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 40,
        },
        {
            "id": "response_finalized",
            "label": _TIMELINE_LABEL_RESPONSE_ASSEMBLED,
            "status": "pending",
            "detail": _TIMELINE_DETAIL_AWAITING_STREAMED_CONTENT,
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 85,
        },
        {
            "id": "logit_lens_probe",
            "label": _TIMELINE_LABEL_LOGIT_LENS,
            "status": "pending",
            "detail": _TIMELINE_DETAIL_AWAITING_RESPONSE_ASSEMBLY,
            "path": "internals_path",
            "at_ms": request_ready_at_ms,
            "progress": 90,
        },
        {
            "id": "attention_probe",
            "label": _TIMELINE_LABEL_ATTENTION,
            "status": "pending",
            "detail": _TIMELINE_DETAIL_AWAITING_RESPONSE_ASSEMBLY,
            "path": "internals_path",
            "at_ms": request_ready_at_ms,
            "progress": 93,
        },
        {
            "id": "saliency_probe",
            "label": _TIMELINE_LABEL_SALIENCY,
            "status": "pending",
            "detail": _TIMELINE_DETAIL_AWAITING_RESPONSE_ASSEMBLY,
            "path": "internals_path",
            "at_ms": request_ready_at_ms,
            "progress": 96,
        },
        {
            "id": "snapshot_after",
            "label": _TIMELINE_LABEL_SNAPSHOT_REFRESHED,
            "status": "pending",
            "detail": _TIMELINE_DETAIL_AWAITING_RESPONSE_ASSEMBLY,
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 100,
        },
    ]
    return {
        "analysis_enabled": True,
        "status": "running",
        "snapshot_after": None,
        "analysis": {
            "prompt": prompt,
            "response": "",
            "chunk_count": 0,
            "events": [],
            "timeline_step_count": len(timeline),
            "timeline": timeline,
            "elapsed_ms": 0.0,
            "provider": runtime["provider"],
            "model": runtime["model"],
            "runtime_label": runtime["label"],
            "request_ready_ms": request_ready_at_ms,
            "response_received_ms": None,
            "snapshot_after_ms": None,
        },
    }


def _build_failed_analysis_result(
    *,
    prompt: str,
    runtime: dict[str, Any],
    events: list[str],
    chunk_count: int,
    response_text: str,
    request_ready_at_ms: float,
    response_received_at_ms: float,
    elapsed_ms: float,
    error_message: str,
) -> dict[str, Any]:
    timeline: list[dict[str, Any]] = [
        {
            "id": "snapshot_before",
            "label": _TIMELINE_LABEL_SNAPSHOT_CAPTURED,
            "status": "done",
            "detail": runtime["label"],
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 0,
        },
        {
            "id": "request_ready",
            "label": _TIMELINE_LABEL_PROMPT_PREPARED,
            "status": "done",
            "detail": prompt,
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 10,
        },
        {
            "id": "stream_opened",
            "label": _TIMELINE_LABEL_STREAM_OPENED,
            "status": "done",
            "detail": f"{len(events)} event(s) observed",
            "path": "answer_path",
            "at_ms": response_received_at_ms,
            "progress": 20,
        },
        {
            "id": "first_chunk",
            "label": _TIMELINE_LABEL_FIRST_CONTENT_CHUNK,
            "status": "done" if chunk_count > 0 else "skipped",
            "detail": f"{chunk_count} chunk(s) total"
            if chunk_count > 0
            else "No content chunk",
            "reason_code": None if chunk_count > 0 else "no_first_chunk",
            "path": "answer_path",
            "at_ms": response_received_at_ms,
            "progress": 40,
        },
        {
            "id": "response_finalized",
            "label": _TIMELINE_LABEL_RESPONSE_ASSEMBLED,
            "status": "failed",
            "detail": error_message,
            "reason_code": "analysis_failed",
            "path": "answer_path",
            "at_ms": elapsed_ms,
            "progress": 85,
        },
        {
            "id": "logit_lens_probe",
            "label": _TIMELINE_LABEL_LOGIT_LENS,
            "status": "skipped",
            "detail": "probe_unavailable",
            "reason_code": "analysis_failed",
            "path": "internals_path",
            "at_ms": elapsed_ms,
            "progress": 90,
        },
        {
            "id": "attention_probe",
            "label": _TIMELINE_LABEL_ATTENTION,
            "status": "skipped",
            "detail": "attention_unavailable",
            "reason_code": "analysis_failed",
            "path": "internals_path",
            "at_ms": elapsed_ms,
            "progress": 93,
        },
        {
            "id": "saliency_probe",
            "label": _TIMELINE_LABEL_SALIENCY,
            "status": "skipped",
            "detail": "saliency_unavailable",
            "reason_code": "analysis_failed",
            "path": "internals_path",
            "at_ms": elapsed_ms,
            "progress": 96,
        },
        {
            "id": "snapshot_after",
            "label": _TIMELINE_LABEL_SNAPSHOT_REFRESHED,
            "status": "skipped",
            "detail": error_message,
            "reason_code": "analysis_failed",
            "path": "answer_path",
            "at_ms": elapsed_ms,
            "progress": 100,
        },
    ]
    return {
        "analysis_enabled": True,
        "status": "failed",
        "snapshot_after": None,
        "analysis": {
            "prompt": prompt,
            "response": response_text,
            "chunk_count": chunk_count,
            "events": events,
            "timeline_step_count": len(timeline),
            "timeline": timeline,
            "elapsed_ms": elapsed_ms,
            "provider": runtime["provider"],
            "model": runtime["model"],
            "runtime_label": runtime["label"],
            "request_ready_ms": request_ready_at_ms,
            "response_received_ms": response_received_at_ms,
            "snapshot_after_ms": None,
            "process": None,
            "error": error_message,
        },
    }


def _build_stream_bootstrap_exception_result(
    *,
    exc: Exception,
    prompt: str,
    runtime: dict[str, Any],
    request_ready_at_ms: float,
    elapsed_ms: float,
) -> tuple[str | None, dict[str, Any]]:
    degraded_details = _resolve_degraded_error_details(exc)
    if degraded_details is not None:
        error_code, detail = degraded_details
        return None, _build_degraded_mode_skipped_result(
            prompt=prompt,
            runtime=runtime,
            request_ready_at_ms=request_ready_at_ms,
            elapsed_ms=elapsed_ms,
            error_code=error_code,
            detail=detail,
        )

    logger.exception("Model introspection analysis stream bootstrap failed")
    error_message = str(exc) or _ANALYSIS_STREAM_FAILED
    return error_message, _build_failed_analysis_result(
        prompt=prompt,
        runtime=runtime,
        events=["error"],
        chunk_count=0,
        response_text="",
        request_ready_at_ms=request_ready_at_ms,
        response_received_at_ms=request_ready_at_ms,
        elapsed_ms=elapsed_ms,
        error_message=error_message,
    )


def _build_stream_consumption_exception_result(
    *,
    exc: Exception,
    prompt: str,
    runtime: dict[str, Any],
    request_ready_at_ms: float,
    response_received_at_ms: float,
    elapsed_ms: float,
    events: list[str],
    chunk_count: int,
    response_text: str,
) -> tuple[str | None, dict[str, Any]]:
    degraded_details = _resolve_degraded_error_details(exc)
    if degraded_details is not None:
        error_code, detail = degraded_details
        return None, _build_degraded_mode_skipped_result(
            prompt=prompt,
            runtime=runtime,
            request_ready_at_ms=request_ready_at_ms,
            elapsed_ms=elapsed_ms,
            error_code=error_code,
            detail=detail,
        )

    logger.exception("Model introspection analysis stream failed")
    error_message = str(exc) or _ANALYSIS_STREAM_FAILED
    return error_message, _build_failed_analysis_result(
        prompt=prompt,
        runtime=runtime,
        events=events + ["error"],
        chunk_count=chunk_count,
        response_text=response_text,
        request_ready_at_ms=request_ready_at_ms,
        response_received_at_ms=response_received_at_ms,
        elapsed_ms=elapsed_ms,
        error_message=error_message,
    )


async def _collect_streaming_response(response: Any) -> dict[str, Any]:
    content_parts: list[str] = []
    events: list[str] = []
    chunk_count = 0
    first_content_at_ms: float | None = None
    content_event_times_ms: list[float] = []
    telemetry_packets: list[dict[str, Any]] = []
    stream_started_at = time.perf_counter()

    body_iterator = getattr(response, "body_iterator", None)
    if body_iterator is None:
        status_code = getattr(response, "status_code", "unknown")
        raise RuntimeError(
            f"analysis stream response does not expose body iterator (status={status_code})"
        )

    raw_chunks: list[str] = []
    sse_tail = ""
    async for chunk in body_iterator:
        chunk_at_ms = (time.perf_counter() - stream_started_at) * 1000.0
        chunk_text = (
            chunk.decode("utf-8", errors="replace")
            if isinstance(chunk, bytes)
            else str(chunk)
        )
        raw_chunks.append(chunk_text)
        drained_events, sse_tail = _drain_sse_events(sse_tail + chunk_text)
        chunk_count, first_content_at_ms = _consume_sse_events(
            drained_events=drained_events,
            events=events,
            content_parts=content_parts,
            chunk_count=chunk_count,
            first_content_at_ms=first_content_at_ms,
            chunk_at_ms=chunk_at_ms,
            content_event_times_ms=content_event_times_ms,
            telemetry_packets=telemetry_packets,
        )

    if sse_tail.strip():
        drained_events, _ = _drain_sse_events(sse_tail + "\n\n")
        chunk_count, first_content_at_ms = _consume_sse_events(
            drained_events=drained_events,
            events=events,
            content_parts=content_parts,
            chunk_count=chunk_count,
            first_content_at_ms=first_content_at_ms,
            chunk_at_ms=(time.perf_counter() - stream_started_at) * 1000.0,
            content_event_times_ms=content_event_times_ms,
            telemetry_packets=telemetry_packets,
        )

    if "done" not in events:
        raise RuntimeError(_INCOMPLETE_STREAM)
    return {
        "response_text": "".join(content_parts),
        "chunk_count": chunk_count,
        "events": events,
        "raw_chunks": raw_chunks,
        "first_content_at_ms": first_content_at_ms,
        "content_event_times_ms": content_event_times_ms,
        "telemetry": telemetry_packets,
    }


def _ollama_lite_probe_unavailable_payload(runtime: dict[str, Any]) -> dict[str, Any]:
    return {
        "source": "probe_unavailable",
        "status": "probe_unavailable",
        "code": "ollama_logprobs_unavailable",
        "message": "Token-level logprobs are unavailable for this run",
        "runtime_label": runtime.get("label"),
        "checkpoints": [],
        "signals": {
            "early_unstable": False,
            "late_stabilized": False,
            "low_confidence_path": False,
        },
        "interpretability": {
            "interpretable": False,
            "confidence_band": "unknown",
            "token_noise_ratio": 1.0,
            "readable_top_tokens": 0,
            "total_top_tokens": 0,
        },
        "diagnostics": {},
    }


def _build_ollama_lite_logit_lens_payload(
    *,
    prompt: str,
    runtime: dict[str, Any],
    stream_payload: dict[str, Any],
) -> dict[str, Any]:
    logprobs_packet = _resolve_ollama_logprobs_packet(stream_payload)
    if logprobs_packet is None:
        return _ollama_lite_probe_unavailable_payload(runtime)
    normalized_tokens = _normalize_ollama_logprobs_tokens(logprobs_packet)
    if not normalized_tokens:
        return _ollama_lite_probe_unavailable_payload(runtime)
    token_count = len(normalized_tokens)
    checkpoints, probabilities = _build_ollama_checkpoint_series(normalized_tokens)
    avg_prob = _average_probability(probabilities)
    confidence_band = _resolve_confidence_band(avg_prob)
    return {
        "source": "probe_lite",
        "status": "ok",
        "code": "ollama_logprobs_lite",
        "message": "Token-level logprobs from ollama non-stream chat completion",
        "runtime_label": runtime.get("label"),
        "input_tokens": prompt.split(),
        "output_tokens": [
            str(item.get("token") or "") for item in normalized_tokens[:64]
        ],
        "raw_input_tokens": prompt.split(),
        "raw_output_tokens": [
            str(item.get("token") or "") for item in normalized_tokens[:64]
        ],
        "checkpoints": checkpoints,
        "token_probabilities": [
            {
                "token": item["token"],
                "probability": math.exp(item["logprob"]),
                "alternatives": [
                    {"token": alt["token"], "probability": math.exp(alt["score"])}
                    for alt in item["top_k"]
                    if alt["token"] != item["token"]
                ],
            }
            for item in normalized_tokens
        ],
        "signals": {
            "early_unstable": bool(probabilities and probabilities[0] < 0.4),
            "late_stabilized": bool(
                len(probabilities) >= 2 and probabilities[-1] >= probabilities[0]
            ),
            "low_confidence_path": avg_prob < 0.45,
        },
        "interpretability": {
            "interpretable": True,
            "confidence_band": confidence_band,
            "token_noise_ratio": max(0.0, min(1.0, 1.0 - avg_prob)),
            "readable_top_tokens": len(checkpoints),
            "total_top_tokens": len(checkpoints),
        },
        "diagnostics": {
            "token_count": token_count,
            "checkpoints_count": len(checkpoints),
            "avg_top1_prob": round(avg_prob, 4),
        },
    }


def _resolve_ollama_logprobs_packet(
    stream_payload: dict[str, Any],
) -> dict[str, Any] | None:
    telemetry_raw = stream_payload.get("telemetry")
    telemetry_packets = telemetry_raw if isinstance(telemetry_raw, list) else []
    content = [
        item
        for packet in telemetry_packets
        if isinstance(packet, dict)
        and packet.get("kind") == "logprobs"
        and isinstance(packet.get("content"), list)
        for item in packet["content"]
    ]
    return {"kind": "logprobs", "content": content} if content else None


def _normalize_ollama_logprobs_tokens(
    logprobs_packet: dict[str, Any],
) -> list[dict[str, Any]]:
    content_raw = logprobs_packet.get("content")
    content = content_raw if isinstance(content_raw, list) else []
    normalized: list[dict[str, Any]] = []
    for item in content:
        normalized_item = _normalize_ollama_logprobs_token(item)
        if normalized_item is not None:
            normalized.append(normalized_item)
    return normalized


def _valid_logprob(value: object) -> TypeGuard[float | int]:
    # Providers use -9999 for a missing probability.
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and -9999 < value <= 0
    )


def _normalize_ollama_logprobs_token(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    raw_logprob = item.get("logprob")
    if not _valid_logprob(raw_logprob) or (
        not item.get("token") and not isinstance(item.get("token_id"), int)
    ):
        return None
    result = {
        "token": str(item.get("token") or ""),
        "logprob": float(raw_logprob),
        "top_k": _normalize_ollama_logprobs_top_k(item.get("top_logprobs")),
    }
    if isinstance(item.get("token_id"), int):
        result["token_id"] = item["token_id"]
    if isinstance(item.get("special_token"), bool):
        result["special_token"] = item["special_token"]
    return result


def _normalize_ollama_logprobs_top_k(top_raw: Any) -> list[dict[str, Any]]:
    top_items = top_raw if isinstance(top_raw, list) else []
    normalized: list[dict[str, Any]] = []
    for top_item in top_items:
        normalized_item = _normalize_ollama_top_k_item(top_item)
        if normalized_item is not None:
            normalized.append(normalized_item)
    return normalized


def _normalize_ollama_top_k_item(top_item: Any) -> dict[str, Any] | None:
    if not isinstance(top_item, dict):
        return None
    top_logprob = top_item.get("logprob")
    if not _valid_logprob(top_logprob) or not top_item.get("token"):
        return None
    return {"token": str(top_item.get("token") or ""), "score": float(top_logprob)}


def _build_ollama_checkpoint_series(
    normalized_tokens: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[float]]:
    token_count = len(normalized_tokens)
    checkpoint_indices = sorted(
        {0, token_count // 3, (2 * token_count) // 3, token_count - 1}
    )
    checkpoints: list[dict[str, Any]] = []
    probabilities: list[float] = []
    previous_token: str | None = None
    for idx, token_index in enumerate(checkpoint_indices):
        item = normalized_tokens[token_index]
        raw_logprob = float(item["logprob"])
        confidence = math.exp(raw_logprob)
        probabilities.append(confidence)
        token = str(item["token"])
        checkpoints.append(
            {
                "id": f"cp_{idx}",
                "percent": round((token_index / max(1, token_count - 1)) * 100),
                "layer": -1,
                "top_k": item.get("top_k") or [],
                "top_token": token,
                "confidence": confidence,
                "changed": previous_token is not None and token != previous_token,
            }
        )
        previous_token = token
    return checkpoints, probabilities


def _average_probability(probabilities: list[float]) -> float:
    return (sum(probabilities) / len(probabilities)) if probabilities else 0.0


def _resolve_confidence_band(avg_prob: float) -> str:
    if avg_prob >= 0.75:
        return "high"
    if avg_prob >= 0.5:
        return "medium"
    return "low"


def _build_logit_lens_timeline_step(
    *,
    logit_lens: dict[str, Any],
    at_ms: float,
) -> dict[str, Any]:
    diagnostics = logit_lens.get("diagnostics")
    diagnostics_dict = diagnostics if isinstance(diagnostics, dict) else {}
    elapsed_ms = diagnostics_dict.get("elapsed_ms")
    status = str(logit_lens.get("status") or "probe_unavailable")
    code = str(logit_lens.get("code") or "probe_unavailable")
    checkpoints = logit_lens.get("checkpoints")
    checkpoint_count = len(checkpoints) if isinstance(checkpoints, list) else 0
    message = str(logit_lens.get("message") or "").strip()
    if status == "ok":
        detail = (
            f"{checkpoint_count} checkpoint(s) · {elapsed_ms:.1f} ms"
            if isinstance(elapsed_ms, (int, float))
            else f"{checkpoint_count} checkpoint(s)"
        )
        step_status = "done"
    elif _is_probe_failure_status_or_code(status=status, code=code):
        detail = f"{message} ({code})" if message else code
        step_status = "failed"
    else:
        detail = f"{message} ({code})" if message else code
        step_status = "skipped"
    return {
        "id": "logit_lens_probe",
        "label": _TIMELINE_LABEL_LOGIT_LENS,
        "status": step_status,
        "detail": detail,
        "reason_code": None if step_status == "done" else code,
        "path": "internals_path",
        "at_ms": at_ms,
        "progress": 90,
    }


def _is_probe_failure_status_or_code(*, status: str, code: str) -> bool:
    normalized_status = str(status or "").strip().lower()
    normalized_code = str(code or "").strip().lower()
    if normalized_status == "failed":
        return True
    if normalized_code in {
        "probe_failed",
        "runtime_error",
        "probe_transport_error",
    }:
        return True
    return normalized_code.startswith("probe_timeout")


def _build_probe_timeline_step(
    *,
    step_id: str,
    step_label: str,
    payload: dict[str, Any],
    at_ms: float,
    progress: int = 95,
) -> dict[str, Any]:
    diagnostics = payload.get("diagnostics")
    diagnostics_dict = diagnostics if isinstance(diagnostics, dict) else {}
    elapsed_ms = diagnostics_dict.get("elapsed_ms")
    status = str(payload.get("status") or "probe_unavailable")
    code = str(payload.get("code") or "probe_unavailable")
    message = str(payload.get("message") or "").strip()
    if status == "ok":
        detail = (
            f"ok · {elapsed_ms:.1f} ms"
            if isinstance(elapsed_ms, (int, float))
            else "ok"
        )
        step_status = "done"
    elif _is_probe_failure_status_or_code(status=status, code=code):
        detail = f"{message} ({code})" if message else code
        step_status = "failed"
    else:
        detail = f"{message} ({code})" if message else code
        step_status = "skipped"
    return {
        "id": step_id,
        "label": step_label,
        "status": step_status,
        "detail": detail,
        "reason_code": None if step_status == "done" else code,
        "path": "internals_path",
        "at_ms": at_ms,
        "progress": progress,
    }


async def _collect_logit_lens_payload_safe(
    *,
    prompt: str,
    response_text: str,
) -> dict[str, Any]:
    try:
        return await build_logit_lens_payload(
            prompt=prompt,
            response_text=response_text,
        )
    except (RuntimeError, ValueError, TypeError):
        logger.exception("Model introspection logit lens probe failed")
        return {
            "source": "probe_unavailable",
            "status": "probe_unavailable",
            "code": "probe_failed",
            "message": "Probe is unavailable for this run",
            "runtime_label": None,
            "input_tokens": [],
            "output_tokens": [],
            "checkpoints": [],
            "signals": {
                "early_unstable": False,
                "late_stabilized": False,
                "low_confidence_path": False,
            },
            "interpretability": {
                "interpretable": False,
                "confidence_band": "unknown",
                "token_noise_ratio": 1.0,
                "readable_top_tokens": 0,
                "total_top_tokens": 0,
            },
            "diagnostics": {},
        }


def _build_rag_focus_fallback(
    *,
    prompt: str,
) -> dict[str, Any]:
    return {
        "source": "graph_fallback",
        "query": prompt,
        "entities": [],
        "evidence_edges": [],
        "active_entity_ids": [],
        "grounding_score": None,
        "answer_evidence_links": [],
    }


def _collect_rag_focus_payload_safe(
    *,
    prompt: str,
    snapshot: dict[str, Any],
    process_trace: dict[str, Any] | None,
    response_text: str,
) -> dict[str, Any]:
    try:
        return build_rag_focus_payload(
            prompt=prompt,
            snapshot=snapshot,
            process_trace=process_trace,
            response_text=response_text,
        )
    except (RuntimeError, ValueError, TypeError):
        logger.exception("Model introspection rag focus extraction failed")
        return _build_rag_focus_fallback(
            prompt=prompt,
        )


async def _collect_attention_payload_safe(
    *,
    prompt: str,
) -> dict[str, Any]:
    try:
        return await build_attention_payload(prompt=prompt)
    except (RuntimeError, ValueError, TypeError):
        logger.exception("Model introspection attention probe failed")
        return {
            "source": "probe_unavailable",
            "status": "probe_unavailable",
            "code": "attention_unavailable",
            "message": "Attention probe unavailable",
            "runtime_label": None,
            "tokens": [],
            "layers": [],
            "diagnostics": {},
        }


async def _collect_activation_path_payload_safe(
    *,
    prompt: str,
    architecture_graph: dict[str, Any] | None,
) -> dict[str, Any]:
    try:
        return await build_activation_path_payload(
            prompt=prompt,
            architecture_graph=architecture_graph,
        )
    except (RuntimeError, ValueError, TypeError):
        logger.exception("Model introspection activation path probe failed")
        return {
            "source": "probe_unavailable",
            "status": "probe_unavailable",
            "code": "hidden_state_unavailable",
            "message": "Activation path probe unavailable",
            "runtime_label": None,
            "selected_layers": [],
            "layers": [],
            "transitions": [],
            "summary": {
                "selected_layer_count": 0,
                "transition_count": 0,
                "focus_layer": None,
                "max_delta_norm": 0.0,
                "average_norm": 0.0,
            },
            "notes": [],
        }


async def _collect_mlp_activation_payload_safe(
    *,
    prompt: str,
    architecture_graph: dict[str, Any] | None,
    settings: Any = None,
) -> dict[str, Any]:
    try:
        return await build_mlp_activation_payload(
            prompt=prompt,
            architecture_graph=architecture_graph,
            settings=settings,
        )
    except (RuntimeError, ValueError, TypeError):
        logger.exception("Model introspection MLP activation probe failed")
        return {
            "source": "probe_unavailable",
            "status": "probe_unavailable",
            "code": "mlp_activation_unavailable",
            "message": "MLP activation probe unavailable",
            "runtime_label": None,
            "selected_layers": [],
            "mlp_layer": None,
            "residual_layer": None,
            "transition": None,
            "summary": {
                "selected_layer_count": 0,
                "focus_layer": None,
                "residual_layer": None,
                "hidden_dimension_count": 0,
                "max_delta_norm": 0.0,
                "average_norm": 0.0,
                "transition_summary": None,
                "transition_impact": None,
            },
            "notes": [],
        }


async def _collect_saliency_payload_safe(
    *,
    prompt: str,
    response_text: str,
) -> dict[str, Any]:
    try:
        return await build_saliency_payload(
            prompt=prompt,
            response_text=response_text,
        )
    except (RuntimeError, ValueError, TypeError):
        logger.exception("Model introspection saliency probe failed")
        return {
            "source": "probe_unavailable",
            "status": "probe_unavailable",
            "code": "saliency_unavailable",
            "message": "Saliency probe unavailable",
            "runtime_label": None,
            "method": None,
            "target_output_token_index": None,
            "target_output_token": None,
            "token_weights": [],
            "diagnostics": {},
        }


def _build_analysis_timeline(
    *,
    prompt: str,
    runtime: dict[str, Any],
    stream_payload: dict[str, Any],
    elapsed_ms: float,
    request_ready_at_ms: float,
    response_received_at_ms: float,
    snapshot_after_at_ms: float | None,
    logit_lens_step: dict[str, Any] | None = None,
    attention_step: dict[str, Any] | None = None,
    saliency_step: dict[str, Any] | None = None,
    refreshed_snapshot: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    timeline: list[dict[str, Any]] = [
        {
            "id": "snapshot_before",
            "label": _TIMELINE_LABEL_SNAPSHOT_CAPTURED,
            "status": "done",
            "detail": runtime["label"],
            "path": "answer_path",
            "at_ms": 0.0,
            "progress": 0,
        },
        {
            "id": "request_ready",
            "label": _TIMELINE_LABEL_PROMPT_PREPARED,
            "status": "done",
            "detail": prompt,
            "path": "answer_path",
            "at_ms": request_ready_at_ms,
            "progress": 10,
        },
        {
            "id": "stream_opened",
            "label": _TIMELINE_LABEL_STREAM_OPENED,
            "status": "done",
            "detail": f"{len(stream_payload.get('events', []))} event(s) observed",
            "path": "answer_path",
            "at_ms": response_received_at_ms,
            "progress": 20,
        },
    ]

    if stream_payload.get("first_content_at_ms") is not None:
        timeline.append(
            {
                "id": "first_chunk",
                "label": _TIMELINE_LABEL_FIRST_CONTENT_CHUNK,
                "status": "done",
                "detail": f"{stream_payload.get('chunk_count', 0)} chunk(s) total",
                "path": "answer_path",
                "at_ms": float(stream_payload.get("first_content_at_ms") or 0.0),
                "progress": 40,
            }
        )

    timeline.append(
        {
            "id": "response_finalized",
            "label": _TIMELINE_LABEL_RESPONSE_ASSEMBLED,
            "status": "done",
            "detail": f"{len(stream_payload.get('response_text', ''))} chars",
            "path": "answer_path",
            "at_ms": stream_payload.get("response_done_at_ms", elapsed_ms),
            "progress": 85,
        }
    )

    if logit_lens_step is not None:
        timeline.append(logit_lens_step)
    if attention_step is not None:
        timeline.append(attention_step)
    if saliency_step is not None:
        timeline.append(saliency_step)

    if refreshed_snapshot is not None:
        timeline.append(
            {
                "id": "snapshot_after",
                "label": _TIMELINE_LABEL_SNAPSHOT_REFRESHED,
                "status": "done",
                "detail": f"{len(refreshed_snapshot.get('available_packages', []))} packages available",
                "path": "answer_path",
                "at_ms": float(snapshot_after_at_ms or elapsed_ms),
                "progress": 100,
            }
        )

    return timeline


@dataclass(slots=True)
class _CompletedAnalysisPayloadContext:
    prompt: str
    stream_payload: dict[str, Any]
    chunk_count: int
    events: list[str]
    analysis_timeline: list[dict[str, Any]]
    elapsed_ms: float
    runtime: dict[str, Any]
    request_ready_at_ms: float
    response_received_at_ms: float
    snapshot_after_at_ms: float
    process_trace: dict[str, Any] | None
    rag_focus: dict[str, Any]
    hidden_state: dict[str, Any]
    attention: dict[str, Any]
    saliency: dict[str, Any]
    rag_profile: dict[str, Any]
    logit_lens: dict[str, Any]
    logit_profile: dict[str, Any]
    input_profile: dict[str, Any]
    generation_profile: dict[str, Any]
    stream_profile: dict[str, Any]
    evidence_coverage: dict[str, Any]
    operator_conclusion: dict[str, Any]
    analysis_capabilities: dict[str, Any]
    layer_internals: dict[str, Any] | None
    architecture_blocks: list[dict[str, Any]] | None
    mlp_activation: dict[str, Any] | None
    run_trends: dict[str, Any] | None


@dataclass(slots=True)
class _FinalizeCompletedAnalysisArgs:
    prompt: str
    snapshot: dict[str, Any]
    runtime: dict[str, Any]
    stream_payload: dict[str, Any]
    request_id: UUID | None
    flow_started_at: float
    request_ready_at_ms: float
    response_received_at_ms: float
    max_tokens: int | None
    temperature: float | None
    top_p: float | None
    hidden_state: dict[str, Any]
    logit_lens: dict[str, Any]
    attention: dict[str, Any]
    saliency: dict[str, Any]
    architecture_graph: dict[str, Any] | None = None
    model_manager: Any = None
    settings: Any = None


def _build_completed_analysis_payload(
    context: _CompletedAnalysisPayloadContext,
) -> dict[str, Any]:
    return {
        "prompt": context.prompt,
        "response": context.stream_payload["response_text"],
        "chunk_count": context.chunk_count,
        "events": context.events,
        "timeline_step_count": len(context.analysis_timeline),
        "timeline": context.analysis_timeline,
        "elapsed_ms": context.elapsed_ms,
        "provider": context.runtime["provider"],
        "model": context.runtime["model"],
        "runtime_label": context.runtime["label"],
        "request_ready_ms": context.request_ready_at_ms,
        "response_received_ms": context.response_received_at_ms,
        "snapshot_after_ms": context.snapshot_after_at_ms,
        "process": context.process_trace,
        "rag_focus": context.rag_focus,
        "hidden_state": context.hidden_state,
        "attention": context.attention,
        "saliency": context.saliency,
        "rag_profile": context.rag_profile,
        "logit_lens": context.logit_lens,
        "logit_profile": context.logit_profile,
        "input_profile": context.input_profile,
        "generation_profile": context.generation_profile,
        "stream_profile": context.stream_profile,
        "evidence_coverage": context.evidence_coverage,
        "operator_conclusion": context.operator_conclusion,
        "analysis_capabilities": context.analysis_capabilities,
        "layer_internals": context.layer_internals,
        "architecture_blocks": context.architecture_blocks,
        "mlp_activation": context.mlp_activation,
        "introspection_level": str(
            context.analysis_capabilities.get("introspection_level") or "none"
        ),
        "run_trends": context.run_trends,
    }


async def _finalize_completed_analysis(
    args: _FinalizeCompletedAnalysisArgs,
) -> tuple[dict[str, Any], dict[str, Any], float]:
    elapsed_ms = (time.perf_counter() - args.flow_started_at) * 1000.0
    probe_steps_at_ms = elapsed_ms
    logit_lens_step = _build_logit_lens_timeline_step(
        logit_lens=args.logit_lens,
        at_ms=probe_steps_at_ms,
    )
    attention_step = _build_probe_timeline_step(
        step_id="attention_probe",
        step_label=_TIMELINE_LABEL_ATTENTION,
        payload=args.attention,
        at_ms=probe_steps_at_ms,
        progress=93,
    )
    saliency_step = _build_probe_timeline_step(
        step_id="saliency_probe",
        step_label=_TIMELINE_LABEL_SALIENCY,
        payload=args.saliency,
        at_ms=probe_steps_at_ms,
        progress=96,
    )
    try:
        refreshed_snapshot = await build_model_introspection_snapshot(
            model_manager=args.model_manager, settings=args.settings
        )
        snapshot_after_at_ms = (time.perf_counter() - args.flow_started_at) * 1000.0
    except Exception:
        logger.exception("Model introspection snapshot refresh failed")
        refreshed_snapshot = args.snapshot
        snapshot_after_at_ms = None
    process_trace = _summarize_request_trace(args.request_id)
    response_text = str(args.stream_payload.get("response_text") or "")
    rag_focus = _collect_rag_focus_payload_safe(
        prompt=args.prompt,
        snapshot=args.snapshot,
        process_trace=process_trace,
        response_text=response_text,
    )
    input_profile = _build_input_profile(
        prompt=args.prompt, process_trace=process_trace
    )
    generation_profile = _build_generation_profile(
        max_tokens=args.max_tokens,
        temperature=args.temperature,
        top_p=args.top_p,
        process_trace=process_trace,
    )
    response_done_at_ms = args.stream_payload["response_done_at_ms"]
    stream_profile = _build_stream_profile(
        request_ready_at_ms=args.request_ready_at_ms,
        response_received_at_ms=args.response_received_at_ms,
        elapsed_ms=response_done_at_ms,
        chunk_count=int(args.stream_payload.get("chunk_count") or 0),
        events=list(args.stream_payload.get("events") or []),
        first_content_at_ms=(
            float(args.stream_payload["first_content_at_ms"])
            if isinstance(args.stream_payload.get("first_content_at_ms"), (int, float))
            else None
        ),
        content_event_times_ms=list(
            args.stream_payload.get("content_event_times_ms") or []
        ),
        response_text=response_text,
    )
    stream_profile.update(
        _token_metrics(
            args.stream_payload,
            args.logit_lens,
            request_ready_at_ms=args.request_ready_at_ms,
            response_done_at_ms=response_done_at_ms,
            buffered=_is_ollama_runtime(args.runtime),
        )
    )
    evidence_coverage = _build_evidence_coverage_profile(
        response_text=response_text,
        rag_focus=rag_focus,
    )
    rag_profile = _build_rag_profile(rag_focus=rag_focus)
    logit_profile = _build_logit_profile(logit_lens=args.logit_lens)
    architecture_graph = args.snapshot.get("architecture_graph")
    hidden_state = args.hidden_state
    context = _make_probe_run_context(
        args.runtime, args.stream_payload, architecture_graph
    )
    context_token = probe_run_context.set(context)
    try:
        mlp_activation = await _collect_mlp_activation_payload_safe(
            prompt=args.prompt,
            architecture_graph=architecture_graph
            if isinstance(architecture_graph, dict)
            else None,
            settings=args.settings,
        )
    finally:
        probe_run_context.reset(context_token)
    analysis_capabilities = _build_analysis_capabilities_payload(
        hidden_state=hidden_state,
        attention=args.attention,
        saliency=args.saliency,
        logit_lens=args.logit_lens,
        probe_health=refreshed_snapshot.get("probe"),
    )
    architecture_blocks = _build_architecture_blocks_payload(architecture_graph)
    operator_conclusion = _build_operator_conclusion_payload(
        rag_focus=rag_focus,
        logit_lens=args.logit_lens,
        evidence_coverage=evidence_coverage,
        stream_profile=stream_profile,
        analysis_capabilities=analysis_capabilities,
    )
    try:
        run_trends = await _record_run_trends_async(
            process_trace=process_trace,
            rag_profile=rag_profile,
            logit_profile=logit_profile,
            stream_profile=stream_profile,
            evidence_coverage=evidence_coverage,
            mlp_activation=mlp_activation,
            settings=args.settings,
        )
    except Exception:
        logger.exception("Model introspection run trends persistence failed")
        run_trends = None
    analysis_timeline = _build_analysis_timeline(
        prompt=args.prompt,
        runtime=args.runtime,
        stream_payload=args.stream_payload,
        elapsed_ms=elapsed_ms,
        request_ready_at_ms=args.request_ready_at_ms,
        response_received_at_ms=args.response_received_at_ms,
        snapshot_after_at_ms=snapshot_after_at_ms,
        logit_lens_step=logit_lens_step,
        attention_step=attention_step,
        saliency_step=saliency_step,
        refreshed_snapshot=refreshed_snapshot,
    )
    layer_internals = _build_layer_internals_payload(
        process_trace=process_trace,
        analysis_timeline=analysis_timeline,
        hidden_state=hidden_state,
        logit_lens=args.logit_lens,
        attention=args.attention,
        saliency=args.saliency,
        architecture_graph=architecture_graph
        if isinstance(architecture_graph, dict)
        else None,
        rag_focus=rag_focus,
        evidence_coverage=evidence_coverage,
        response_text=response_text,
        mlp_activation=mlp_activation,
    )
    elapsed_ms = (time.perf_counter() - args.flow_started_at) * 1000.0
    payload = _build_completed_analysis_payload(
        _CompletedAnalysisPayloadContext(
            prompt=args.prompt,
            stream_payload=args.stream_payload,
            chunk_count=int(args.stream_payload.get("chunk_count") or 0),
            events=list(args.stream_payload.get("events") or []),
            analysis_timeline=analysis_timeline,
            elapsed_ms=elapsed_ms,
            runtime=args.runtime,
            request_ready_at_ms=args.request_ready_at_ms,
            response_received_at_ms=args.response_received_at_ms,
            snapshot_after_at_ms=(
                snapshot_after_at_ms
                if isinstance(snapshot_after_at_ms, (int, float))
                else elapsed_ms
            ),
            process_trace=process_trace,
            rag_focus=rag_focus,
            hidden_state=hidden_state,
            attention=args.attention,
            saliency=args.saliency,
            rag_profile=rag_profile,
            logit_lens=args.logit_lens,
            logit_profile=logit_profile,
            input_profile=input_profile,
            generation_profile=generation_profile,
            stream_profile=stream_profile,
            evidence_coverage=evidence_coverage,
            operator_conclusion=operator_conclusion,
            analysis_capabilities=analysis_capabilities,
            layer_internals=layer_internals,
            architecture_blocks=architecture_blocks,
            mlp_activation=mlp_activation,
            run_trends=run_trends,
        )
    )
    effective_snapshot_after_at_ms = (
        float(snapshot_after_at_ms)
        if isinstance(snapshot_after_at_ms, (int, float))
        else elapsed_ms
    )
    return payload, refreshed_snapshot, effective_snapshot_after_at_ms


@dataclass(frozen=True)
class _LiveAnalysisBootstrap:
    flow_started_at: float
    snapshot: dict[str, Any]
    runtime: dict[str, Any]
    request_ready_at_ms: float
    request: SimpleChatRequest
    ollama_lite_mode: bool


async def _prepare_live_analysis_bootstrap(
    *,
    prompt: str,
    live_analysis_enabled: bool,
    max_tokens: int | None,
    temperature: float | None,
    top_p: float | None,
    model_manager: Any,
    settings: Any,
) -> _LiveAnalysisBootstrap | dict[str, Any]:
    flow_started_at = time.perf_counter()
    snapshot = await build_model_introspection_snapshot(
        model_manager=model_manager,
        settings=settings,
    )
    runtime = snapshot["runtime"]
    if not live_analysis_enabled:
        return {
            "kind": "skipped",
            "payload": _build_skipped_analysis_result(prompt, runtime),
            "snapshot": snapshot,
        }
    if not prompt.strip():
        raise ValueError("prompt cannot be empty")
    drift_issue = extract_model_drift_issue(snapshot.get("runtime_drift"))
    if drift_issue is not None:
        request_ready_at_ms = (time.perf_counter() - flow_started_at) * 1000.0
        return {
            "kind": "drift",
            "payload": _build_model_drift_skipped_result(
                prompt=prompt,
                runtime=runtime,
                request_ready_at_ms=request_ready_at_ms,
                drift_issue=drift_issue,
            ),
            "snapshot": snapshot,
        }

    request_ready_at_ms = (time.perf_counter() - flow_started_at) * 1000.0
    ollama_lite_mode = _is_ollama_runtime(runtime)
    request = _build_live_analysis_request(
        prompt=prompt,
        runtime=runtime,
        max_tokens=max_tokens,
        temperature=temperature,
        top_p=top_p,
        ollama_lite_mode=ollama_lite_mode,
    )
    return _LiveAnalysisBootstrap(
        flow_started_at=flow_started_at,
        snapshot=snapshot,
        runtime=runtime,
        request_ready_at_ms=request_ready_at_ms,
        request=request,
        ollama_lite_mode=ollama_lite_mode,
    )


def _is_ollama_runtime(runtime: dict[str, Any]) -> bool:
    runtime_provider = str(runtime.get("provider") or "").strip().lower()
    return runtime_provider == "ollama"


def _build_live_analysis_request(
    *,
    prompt: str,
    runtime: dict[str, Any],
    max_tokens: int | None,
    temperature: float | None,
    top_p: float | None,
    ollama_lite_mode: bool,
) -> SimpleChatRequest:
    request = SimpleChatRequest(
        content=prompt,
        model=runtime["model"],
        expected_runtime_id=runtime.get("runtime_id"),
        expected_config_hash=runtime.get("config_hash"),
        max_tokens=max_tokens,
        temperature=temperature,
        top_p=top_p,
        stream=False
        if ollama_lite_mode
        else (True if is_multi_runtime(runtime.get("provider")) else None),
        logprobs=True
        if ollama_lite_mode or is_multi_runtime(runtime.get("provider"))
        else None,
        top_logprobs=3
        if ollama_lite_mode or is_multi_runtime(runtime.get("provider"))
        else None,
    )
    request._introspection_exact_model = True
    return request


def _make_probe_run_context(
    runtime: dict[str, Any],
    stream_payload: dict[str, Any],
    architecture_graph: dict[str, Any] | None,
) -> ProbeRunContext | None:
    if not is_multi_runtime(runtime.get("provider")):
        return None
    generation = next(
        (
            packet
            for packet in stream_payload.get("telemetry", [])
            if isinstance(packet, dict) and packet.get("kind") == "generation"
        ),
        {},
    )
    model = str(generation.get("model") or runtime.get("model") or "")
    expected = str(runtime.get("model") or "")
    if model.lower() != expected.lower():
        raise ValueError("runtime_identity_changed")
    summary = (architecture_graph or {}).get("summary") or {}
    options = stream_payload.get("probe_options") or {}
    return ProbeRunContext(
        model=model,
        input_ids=generation.get("input_token_ids"),
        output_ids=generation.get("output_token_ids"),
        layer_count=summary.get("layer_count"),
        selected_layer=options.get("probe_layer"),
        selected_head=options.get("probe_head"),
        target=options.get("target_output_token_index") or 0,
    )


def _generation_identity_changed(
    runtime: dict[str, Any], payload: dict[str, Any]
) -> bool:
    try:
        _make_probe_run_context(runtime, payload, None)
    except ValueError as exc:
        if str(exc) == "runtime_identity_changed":
            return True
        raise
    return False


def _is_identity_error(exc: Exception) -> bool:
    return (
        getattr(exc, "detail", None) == "runtime_identity_changed"
        or str(exc) == "runtime_identity_changed"
    )


def _attach_generated_token_probabilities(
    logit_lens: dict[str, Any], stream_payload: dict[str, Any]
) -> None:
    packet = _resolve_ollama_logprobs_packet(stream_payload)
    if packet is None:
        return
    tokens = _normalize_ollama_logprobs_tokens(packet)
    if not tokens:
        return
    logit_lens["token_probabilities"] = [
        {
            "token": item["token"],
            "token_id": item.get("token_id"),
            "special_token": item.get("special_token", False),
            "probability": math.exp(item["logprob"]),
            "alternatives": [
                {"token": alt["token"], "probability": math.exp(alt["score"])}
                for alt in item["top_k"]
                if alt["token"] != item["token"]
            ],
        }
        for item in tokens
    ]
    generation = next(
        (
            packet
            for packet in stream_payload.get("telemetry", [])
            if isinstance(packet, dict) and packet.get("kind") == "generation"
        ),
        {},
    )
    logit_lens["generation_model"] = generation.get("model")
    logit_lens["token_probability_source"] = "generation_logprobs"
    logit_lens["token_ids_match_generation"] = [
        item.get("token_id") for item in tokens
    ] == generation.get("output_token_ids")
    logit_lens["output_tokens"] = [item["token"] for item in tokens]
    logit_lens["raw_output_tokens"] = logit_lens["output_tokens"]


async def _collect_probe_payloads(
    *,
    prompt: str,
    runtime: dict[str, Any],
    stream_payload: dict[str, Any],
    response_text: str,
    architecture_graph: dict[str, Any] | None,
    ollama_lite_mode: bool,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    if ollama_lite_mode:
        logit_lens = _build_ollama_lite_logit_lens_payload(
            prompt=prompt,
            runtime=runtime,
            stream_payload=stream_payload,
        )
        hidden_state, attention, saliency = await asyncio.gather(
            _collect_activation_path_payload_safe(
                prompt=prompt,
                architecture_graph=architecture_graph,
            ),
            _collect_attention_payload_safe(prompt=prompt),
            _collect_saliency_payload_safe(prompt=prompt, response_text=response_text),
        )
        return hidden_state, logit_lens, attention, saliency
    context = _make_probe_run_context(runtime, stream_payload, architecture_graph)
    context_token = probe_run_context.set(context)
    try:
        hidden_state, logit_lens, attention, saliency = await asyncio.gather(
            _collect_activation_path_payload_safe(
                prompt=prompt,
                architecture_graph=architecture_graph,
            ),
            _collect_logit_lens_payload_safe(
                prompt=prompt, response_text=response_text
            ),
            _collect_attention_payload_safe(prompt=prompt),
            _collect_saliency_payload_safe(prompt=prompt, response_text=response_text),
        )
    finally:
        probe_run_context.reset(context_token)
    if context is not None:
        _attach_generated_token_probabilities(logit_lens, stream_payload)
    return hidden_state, logit_lens, attention, saliency


async def stream_model_introspection_analysis(
    *,
    prompt: str,
    live_analysis_enabled: bool = False,
    max_tokens: int | None = 128,
    temperature: float | None = 0.2,
    top_p: float | None = None,
    probe_layer: int | None = None,
    probe_head: int | None = None,
    target_output_token_index: int | None = None,
    model_manager: Any = None,
    settings: Any = None,
) -> AsyncIterator[str]:
    """Stream introspection analysis as SSE, including live model chunks."""
    bootstrap = await _prepare_live_analysis_bootstrap(
        prompt=prompt,
        live_analysis_enabled=live_analysis_enabled,
        max_tokens=max_tokens,
        temperature=temperature,
        top_p=top_p,
        model_manager=model_manager,
        settings=settings,
    )
    if isinstance(bootstrap, dict):
        skipped_result = dict(bootstrap["payload"])
        yield _serialize_sse_event("analysis_start", skipped_result)
        yield _serialize_sse_event("analysis_done", skipped_result)
        return

    flow_started_at = bootstrap.flow_started_at
    snapshot = bootstrap.snapshot
    runtime = bootstrap.runtime
    request_ready_at_ms = bootstrap.request_ready_at_ms
    request = bootstrap.request
    ollama_lite_mode = bootstrap.ollama_lite_mode
    running_result = _build_running_analysis_result(
        prompt=prompt,
        runtime=runtime,
        request_ready_at_ms=request_ready_at_ms,
    )
    try:
        response = await stream_simple_chat(request)
        request_id = _parse_request_id(_get_response_header(response, "X-Request-Id"))
        response_received_at_ms = (time.perf_counter() - flow_started_at) * 1000.0
    except Exception as exc:
        elapsed_seconds = time.perf_counter() - flow_started_at
        elapsed_ms = elapsed_seconds * 1000.0
        error_message, done_payload = _build_stream_bootstrap_exception_result(
            exc=exc,
            prompt=prompt,
            runtime=runtime,
            request_ready_at_ms=request_ready_at_ms,
            elapsed_ms=elapsed_ms,
        )
        if error_message is not None:
            yield _serialize_sse_event(
                "error",
                {
                    "code": "runtime_identity_changed"
                    if _is_identity_error(exc)
                    else "analysis_stream_failed",
                    "message": error_message,
                },
            )
        else:
            yield _serialize_sse_event(
                "analysis_start",
                running_result,
            )
        yield _serialize_sse_event("analysis_done", done_payload)
        return

    yield _serialize_sse_event("analysis_start", running_result)

    content_parts: list[str] = []
    events: list[str] = []
    chunk_count = 0
    first_content_at_ms: float | None = None
    content_event_times_ms: list[float] = []
    telemetry_packets: list[dict[str, Any]] = []
    sse_tail = ""

    body_iterator = getattr(response, "body_iterator", None)
    if body_iterator is None:
        elapsed_seconds = time.perf_counter() - flow_started_at
        elapsed_ms = elapsed_seconds * 1000.0
        error_message = "analysis stream response does not expose a body iterator"
        yield _serialize_sse_event(
            "error",
            {"code": "analysis_stream_failed", "message": error_message},
        )
        yield _serialize_sse_event(
            "analysis_done",
            _build_failed_analysis_result(
                prompt=prompt,
                runtime=runtime,
                events=events + ["error"],
                chunk_count=chunk_count,
                response_text="".join(content_parts),
                request_ready_at_ms=request_ready_at_ms,
                response_received_at_ms=response_received_at_ms,
                elapsed_ms=elapsed_ms,
                error_message=error_message,
            ),
        )
        return

    try:
        async for chunk in body_iterator:
            chunk_at_ms = (time.perf_counter() - flow_started_at) * 1000.0
            chunk_text = (
                chunk.decode("utf-8", errors="replace")
                if isinstance(chunk, bytes)
                else str(chunk)
            )
            drained_events, sse_tail = _drain_sse_events(sse_tail + chunk_text)
            chunk_count, first_content_at_ms = _consume_sse_events(
                drained_events=drained_events,
                events=events,
                content_parts=content_parts,
                chunk_count=chunk_count,
                first_content_at_ms=first_content_at_ms,
                chunk_at_ms=chunk_at_ms,
                content_event_times_ms=content_event_times_ms,
                telemetry_packets=telemetry_packets,
            )
            yield chunk_text

        if sse_tail.strip():
            yield "\n\n"
            drained_events, _ = _drain_sse_events(sse_tail + "\n\n")
            chunk_count, first_content_at_ms = _consume_sse_events(
                drained_events=drained_events,
                events=events,
                content_parts=content_parts,
                chunk_count=chunk_count,
                first_content_at_ms=first_content_at_ms,
                chunk_at_ms=(time.perf_counter() - flow_started_at) * 1000.0,
                content_event_times_ms=content_event_times_ms,
                telemetry_packets=telemetry_packets,
            )
        if "done" not in events:
            raise RuntimeError(_INCOMPLETE_STREAM)
    except (asyncio.CancelledError, GeneratorExit):
        close = getattr(body_iterator, "aclose", None)
        if callable(close):
            await close()
        raise
    except Exception as exc:
        elapsed_seconds = time.perf_counter() - flow_started_at
        elapsed_ms = elapsed_seconds * 1000.0
        error_message, done_payload = _build_stream_consumption_exception_result(
            exc=exc,
            prompt=prompt,
            runtime=runtime,
            request_ready_at_ms=request_ready_at_ms,
            response_received_at_ms=response_received_at_ms,
            elapsed_ms=elapsed_ms,
            events=events,
            chunk_count=chunk_count,
            response_text="".join(content_parts),
        )
        if error_message is not None:
            yield _serialize_sse_event(
                "error",
                {
                    "code": "runtime_identity_changed"
                    if _is_identity_error(exc)
                    else "analysis_stream_failed",
                    "message": error_message,
                },
            )
        yield _serialize_sse_event("analysis_done", done_payload)
        return

    response_text = "".join(content_parts)
    stream_payload = {
        "response_done_at_ms": (time.perf_counter() - flow_started_at) * 1000.0,
        "response_text": response_text,
        "chunk_count": chunk_count,
        "events": events,
        "first_content_at_ms": first_content_at_ms,
        "content_event_times_ms": content_event_times_ms,
        "telemetry": telemetry_packets,
    }
    stream_payload["probe_options"] = {
        "probe_layer": probe_layer,
        "probe_head": probe_head,
        "target_output_token_index": target_output_token_index,
    }
    if _generation_identity_changed(runtime, stream_payload):
        error_message = "runtime_identity_changed"
        yield _serialize_sse_event(
            "error", {"code": error_message, "message": error_message}
        )
        yield _serialize_sse_event(
            "analysis_done",
            _build_failed_analysis_result(
                prompt=prompt,
                runtime=runtime,
                events=events + ["error"],
                chunk_count=chunk_count,
                response_text=response_text,
                request_ready_at_ms=request_ready_at_ms,
                response_received_at_ms=response_received_at_ms,
                elapsed_ms=stream_payload["response_done_at_ms"],
                error_message=error_message,
            ),
        )
        return
    hidden_state, logit_lens, attention, saliency = await _collect_probe_payloads(
        prompt=prompt,
        runtime=runtime,
        stream_payload=stream_payload,
        response_text=response_text,
        architecture_graph=snapshot.get("architecture_graph")
        if isinstance(snapshot.get("architecture_graph"), dict)
        else None,
        ollama_lite_mode=ollama_lite_mode,
    )
    (
        analysis_payload,
        refreshed_snapshot,
        _snapshot_after_at_ms,
    ) = await _finalize_completed_analysis(
        _FinalizeCompletedAnalysisArgs(
            prompt=prompt,
            snapshot=snapshot,
            runtime=runtime,
            stream_payload=stream_payload,
            request_id=request_id,
            flow_started_at=flow_started_at,
            request_ready_at_ms=request_ready_at_ms,
            response_received_at_ms=response_received_at_ms,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            hidden_state=hidden_state,
            logit_lens=logit_lens,
            attention=attention,
            saliency=saliency,
            model_manager=model_manager,
            settings=settings,
        )
    )
    final_result = {
        "analysis_enabled": True,
        "status": "completed",
        "snapshot": snapshot,
        "snapshot_after": refreshed_snapshot,
        "analysis": analysis_payload,
    }
    yield _serialize_sse_event("analysis_done", final_result)


async def analyze_model_with_optional_live_run(
    *,
    prompt: str,
    live_analysis_enabled: bool = False,
    max_tokens: int | None = 128,
    temperature: float | None = 0.2,
    top_p: float | None = None,
    probe_layer: int | None = None,
    probe_head: int | None = None,
    target_output_token_index: int | None = None,
    model_manager: Any = None,
    settings: Any = None,
) -> dict[str, Any]:
    """Build snapshot and optionally execute the active model for a prompt."""
    bootstrap = await _prepare_live_analysis_bootstrap(
        prompt=prompt,
        live_analysis_enabled=live_analysis_enabled,
        max_tokens=max_tokens,
        temperature=temperature,
        top_p=top_p,
        model_manager=model_manager,
        settings=settings,
    )
    if isinstance(bootstrap, dict):
        skipped_result = dict(bootstrap["payload"])
        skipped_result["snapshot"] = bootstrap["snapshot"]
        return skipped_result

    flow_started_at = bootstrap.flow_started_at
    snapshot = bootstrap.snapshot
    runtime = bootstrap.runtime
    request_ready_at_ms = bootstrap.request_ready_at_ms
    request = bootstrap.request
    ollama_lite_mode = bootstrap.ollama_lite_mode
    result: dict[str, Any] = {
        "analysis_enabled": True,
        "status": "running",
        "snapshot": snapshot,
        "analysis": None,
    }
    try:
        response = await stream_simple_chat(request)
    except Exception as exc:
        if _is_identity_error(exc):
            failed = _build_failed_analysis_result(
                prompt=prompt,
                runtime=runtime,
                events=["error"],
                chunk_count=0,
                response_text="",
                request_ready_at_ms=request_ready_at_ms,
                response_received_at_ms=request_ready_at_ms,
                elapsed_ms=(time.perf_counter() - flow_started_at) * 1000.0,
                error_message="runtime_identity_changed",
            )
            failed["snapshot"] = snapshot
            return failed
        degraded_details = _resolve_degraded_error_details(exc)
        if degraded_details is not None:
            error_code, detail = degraded_details
            elapsed_seconds = time.perf_counter() - flow_started_at
            elapsed_ms = elapsed_seconds * 1000.0
            skipped_result = _build_degraded_mode_skipped_result(
                prompt=prompt,
                runtime=runtime,
                request_ready_at_ms=request_ready_at_ms,
                elapsed_ms=elapsed_ms,
                error_code=error_code,
                detail=detail,
            )
            skipped_result["snapshot"] = snapshot
            return skipped_result
        raise
    request_id = _parse_request_id(_get_response_header(response, "X-Request-Id"))
    response_received_at_ms = (time.perf_counter() - flow_started_at) * 1000.0
    try:
        stream_payload = await _collect_streaming_response(response)
    except Exception as exc:
        if _is_identity_error(exc):
            failed = _build_failed_analysis_result(
                prompt=prompt,
                runtime=runtime,
                events=["error"],
                chunk_count=0,
                response_text="",
                request_ready_at_ms=request_ready_at_ms,
                response_received_at_ms=response_received_at_ms,
                elapsed_ms=(time.perf_counter() - flow_started_at) * 1000.0,
                error_message="runtime_identity_changed",
            )
            failed["snapshot"] = snapshot
            return failed
        degraded_details = _resolve_degraded_error_details(exc)
        if degraded_details is not None:
            error_code, detail = degraded_details
            elapsed_seconds = time.perf_counter() - flow_started_at
            elapsed_ms = elapsed_seconds * 1000.0
            skipped_result = _build_degraded_mode_skipped_result(
                prompt=prompt,
                runtime=runtime,
                request_ready_at_ms=request_ready_at_ms,
                elapsed_ms=elapsed_ms,
                error_code=error_code,
                detail=detail,
            )
            skipped_result["snapshot"] = snapshot
            return skipped_result
        raise
    stream_payload["response_done_at_ms"] = (
        time.perf_counter() - flow_started_at
    ) * 1000.0
    # The non-forwarding collector times events relative to opening the response.
    if stream_payload.get("first_content_at_ms") is not None:
        stream_payload["first_content_at_ms"] += response_received_at_ms
    response_text = str(stream_payload.get("response_text") or "")
    stream_payload["probe_options"] = {
        "probe_layer": probe_layer,
        "probe_head": probe_head,
        "target_output_token_index": target_output_token_index,
    }
    if _generation_identity_changed(runtime, stream_payload):
        failed = _build_failed_analysis_result(
            prompt=prompt,
            runtime=runtime,
            events=list(stream_payload.get("events") or []) + ["error"],
            chunk_count=int(stream_payload.get("chunk_count") or 0),
            response_text=response_text,
            request_ready_at_ms=request_ready_at_ms,
            response_received_at_ms=response_received_at_ms,
            elapsed_ms=stream_payload["response_done_at_ms"],
            error_message="runtime_identity_changed",
        )
        failed["snapshot"] = snapshot
        return failed
    hidden_state, logit_lens, attention, saliency = await _collect_probe_payloads(
        prompt=prompt,
        runtime=runtime,
        stream_payload=stream_payload,
        response_text=response_text,
        architecture_graph=snapshot.get("architecture_graph")
        if isinstance(snapshot.get("architecture_graph"), dict)
        else None,
        ollama_lite_mode=ollama_lite_mode,
    )
    (
        analysis_payload,
        refreshed_snapshot,
        _snapshot_after_at_ms,
    ) = await _finalize_completed_analysis(
        _FinalizeCompletedAnalysisArgs(
            prompt=prompt,
            snapshot=snapshot,
            runtime=runtime,
            stream_payload=stream_payload,
            request_id=request_id,
            flow_started_at=flow_started_at,
            request_ready_at_ms=request_ready_at_ms,
            response_received_at_ms=response_received_at_ms,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            hidden_state=hidden_state,
            logit_lens=logit_lens,
            attention=attention,
            saliency=saliency,
            model_manager=model_manager,
            settings=settings,
        )
    )
    result.update(
        {
            "status": "completed",
            "snapshot_after": refreshed_snapshot,
            "analysis": analysis_payload,
        }
    )
    return result
