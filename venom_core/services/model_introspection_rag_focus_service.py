"""RAG focus payload shaping for model introspection analysis."""

from __future__ import annotations

import json
import re
from typing import Any

_MAX_ENTITIES = 8
_MAX_EDGES = 12
_MAX_ANSWER_LINKS = 4


def _parse_json_dict(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _normalize_entity(entity: Any) -> dict[str, Any] | None:
    if not isinstance(entity, dict):
        return None
    entity_id = entity.get("id")
    label = entity.get("label")
    if not entity_id or not label:
        return None
    return {
        "id": str(entity_id),
        "label": str(label),
        "kind": str(entity.get("kind") or "entity"),
        "active": bool(entity.get("active", False)),
    }


def _normalize_edge(edge: Any) -> dict[str, Any] | None:
    if not isinstance(edge, dict):
        return None
    edge_from = edge.get("from")
    edge_to = edge.get("to")
    if not edge_from or not edge_to:
        return None
    return {
        "from": str(edge_from),
        "to": str(edge_to),
        "label": str(edge.get("label") or "evidence"),
        "active": bool(edge.get("active", False)),
    }


def _assign_edge_ids(edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for index, edge in enumerate(edges[:_MAX_EDGES]):
        with_id = dict(edge)
        with_id["id"] = str(edge.get("id") or f"edge:{index + 1}")
        normalized.append(with_id)
    return normalized


def _iter_step_payloads(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for step in steps:
        details = step.get("details")
        if isinstance(details, str):
            payloads.append(_parse_json_dict(details))
    return payloads


def _collect_entities_from_payload(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    normalized_entities: list[dict[str, Any]] = []
    for key in ("entities", "retrieval_entities", "grounded_entities"):
        raw_entities = parsed.get(key)
        if not isinstance(raw_entities, list):
            continue
        for entity in raw_entities:
            normalized = _normalize_entity(entity)
            if normalized is not None:
                normalized_entities.append(normalized)
    return normalized_entities


def _extract_entities_from_trace_steps(
    steps: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    entities: list[dict[str, Any]] = []
    for parsed in _iter_step_payloads(steps):
        entities.extend(_collect_entities_from_payload(parsed))
    deduplicated: dict[str, dict[str, Any]] = {}
    for entity in entities:
        deduplicated[entity["id"]] = entity
    return list(deduplicated.values())[:_MAX_ENTITIES]


def _collect_edges_from_payload(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    normalized_edges: list[dict[str, Any]] = []
    for key in ("evidence_edges", "grounding_edges", "retrieval_edges"):
        raw_edges = parsed.get(key)
        if not isinstance(raw_edges, list):
            continue
        for edge in raw_edges:
            normalized = _normalize_edge(edge)
            if normalized is not None:
                normalized_edges.append(normalized)
    return normalized_edges


def _extract_edges_from_trace_steps(
    steps: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    edges: list[dict[str, Any]] = []
    for parsed in _iter_step_payloads(steps):
        edges.extend(_collect_edges_from_payload(parsed))
    deduplicated: dict[tuple[str, str, str], dict[str, Any]] = {}
    for edge in edges:
        deduplicated[(edge["from"], edge["to"], edge["label"])] = edge
    return list(deduplicated.values())[:_MAX_EDGES]


def _extract_active_entity_ids_from_trace_steps(
    steps: list[dict[str, Any]],
) -> list[str]:
    active_ids: list[str] = []
    for step in steps:
        details = step.get("details")
        if not isinstance(details, str):
            continue
        parsed = _parse_json_dict(details)
        raw_ids = parsed.get("active_entity_ids")
        if not isinstance(raw_ids, list):
            continue
        for raw_id in raw_ids:
            if raw_id is not None:
                active_ids.append(str(raw_id))
    deduplicated: list[str] = []
    for entity_id in active_ids:
        if entity_id not in deduplicated:
            deduplicated.append(entity_id)
    return deduplicated


def _extract_grounding_score_from_trace_steps(
    steps: list[dict[str, Any]],
) -> float | None:
    for step in reversed(steps):
        details = step.get("details")
        if not isinstance(details, str):
            continue
        parsed = _parse_json_dict(details)
        raw_score = parsed.get("grounding_score")
        if (
            isinstance(raw_score, (int, float))
            and not isinstance(raw_score, bool)
            and 0 <= raw_score <= 1
        ):
            return float(raw_score)
    return None


def _extract_query_from_request_details(details: str) -> str | None:
    marker = "prompt="
    if marker not in details:
        return None
    prompt_part = details.split(marker, 1)[1].strip()
    return prompt_part or None


def _extract_user_query_from_context_preview(preview: str) -> str | None:
    if not preview:
        return None
    lines = [line.strip() for line in preview.splitlines() if line.strip()]
    for line in lines:
        if not line.upper().startswith("USER:"):
            continue
        content = line.split(":", 1)[1].strip()
        if content:
            return content
    return None


def _extract_query_from_context_preview_details(details: str) -> str | None:
    parsed = _parse_json_dict(details)
    preview = str(parsed.get("prompt_context_preview") or "")
    return _extract_user_query_from_context_preview(preview)


def _extract_query_from_step(step: dict[str, Any]) -> str | None:
    details = step.get("details")
    if not isinstance(details, str):
        return None
    action = str(step.get("action") or "")
    if action == "request":
        return _extract_query_from_request_details(details)
    if action == "context_preview":
        return _extract_query_from_context_preview_details(details)
    return None


def _extract_query_from_trace_steps(steps: list[dict[str, Any]]) -> str | None:
    for step in reversed(steps):
        query = _extract_query_from_step(step)
        if query:
            return query
    return None


def _extract_response_from_trace_steps(steps: list[dict[str, Any]]) -> str | None:
    for step in reversed(steps):
        if str(step.get("action") or "") != "response":
            continue
        details = step.get("details")
        if not isinstance(details, str):
            continue
        parsed = _parse_json_dict(details)
        response = str(parsed.get("response") or "").strip()
        if response:
            return response
    return None


def _build_answer_evidence_links(
    *,
    answer_text: str,
    entities: list[dict[str, Any]],
    evidence_edges: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not answer_text or not evidence_edges:
        return []
    fragments = [
        segment.strip()
        for segment in re.split(r"(?<=[.!?])\s+", answer_text)
        if segment.strip()
    ][:_MAX_ANSWER_LINKS]
    links: list[dict[str, Any]] = []
    for index, fragment in enumerate(fragments):
        lowered = fragment.casefold()
        matched_entity_ids = [
            entity["id"]
            for entity in entities
            if re.search(
                r"(?<!\w)" + re.escape(entity["label"].casefold()) + r"(?!\w)", lowered
            )
        ]
        matched_edges = [
            str(edge.get("id") or "")
            for edge in evidence_edges
            if edge.get("from") in matched_entity_ids
            or edge.get("to") in matched_entity_ids
        ]
        if not matched_edges:
            continue
        links.append(
            {
                "id": f"link:{index + 1}",
                "fragment": fragment,
                "edge_ids": [edge_id for edge_id in matched_edges if edge_id],
                "entity_ids": matched_entity_ids,
                "match_method": "label_overlap",
            }
        )
    return links


def build_rag_focus_payload(
    *,
    prompt: str,
    snapshot: dict[str, Any],
    process_trace: dict[str, Any] | None,
    response_text: str = "",
) -> dict[str, Any]:
    """Report observed retrieval data only. The runtime graph is not a source."""
    # Keep snapshot in the call contract for clients using the old graph fallback.
    del snapshot
    raw_steps = process_trace.get("steps") if isinstance(process_trace, dict) else None
    steps = (
        [step for step in raw_steps if isinstance(step, dict)]
        if isinstance(raw_steps, list)
        else []
    )
    entities = _extract_entities_from_trace_steps(steps)
    evidence_edges = _assign_edge_ids(_extract_edges_from_trace_steps(steps))
    active_entity_ids = _extract_active_entity_ids_from_trace_steps(steps)
    if not active_entity_ids:
        active_entity_ids = [entity["id"] for entity in entities if entity["active"]]
    grounding_score = _extract_grounding_score_from_trace_steps(steps)
    has_retrieval = bool(entities or evidence_edges or grounding_score is not None)
    return {
        "source": "runtime_trace" if has_retrieval else "graph_fallback",
        "query": _extract_query_from_trace_steps(steps) or prompt,
        "entities": entities,
        "evidence_edges": evidence_edges,
        "active_entity_ids": active_entity_ids if has_retrieval else [],
        "grounding_score": round(grounding_score, 3)
        if grounding_score is not None
        else None,
        "answer_evidence_links": _build_answer_evidence_links(
            answer_text=response_text
            or _extract_response_from_trace_steps(steps)
            or "",
            entities=entities,
            evidence_edges=evidence_edges,
        ),
    }
