"""Tests for model introspection RAG focus shaping service."""

from __future__ import annotations

from venom_core.services.model_introspection_rag_focus_service import (
    build_rag_focus_payload,
)


def _snapshot_with_graph() -> dict[str, object]:
    return {
        "graph": {
            "nodes": [
                {"id": "runtime", "label": "runtime", "kind": "runtime"},
                {"id": "model", "label": "gemma3:4b", "kind": "model"},
                {"id": "analysis", "label": "live analysis", "kind": "analysis"},
            ],
            "edges": [
                {"from": "runtime", "to": "model", "label": "active model"},
                {"from": "runtime", "to": "analysis", "label": "prompt execution"},
            ],
        }
    }


def test_build_rag_focus_payload_uses_runtime_trace_when_available() -> None:
    payload = build_rag_focus_payload(
        prompt="Co to jest słońce?",
        snapshot=_snapshot_with_graph(),
        response_text="To jest gwiazda. Słońce emituje światło.",
        process_trace={
            "steps": [
                {
                    "action": "retrieval",
                    "details": (
                        '{"entities":[{"id":"e1","label":"Słońce","kind":"entity","active":true}],'
                        '"evidence_edges":[{"from":"query","to":"e1","label":"grounded","active":true}],'
                        '"active_entity_ids":["e1"],"grounding_score":0.91}'
                    ),
                }
            ]
        },
    )

    assert payload["source"] == "runtime_trace"
    assert payload["entities"][0]["id"] == "e1"
    assert payload["evidence_edges"][0]["id"].startswith("edge:")
    assert payload["evidence_edges"][0]["label"] == "grounded"
    assert payload["grounding_score"] == 0.91
    assert [link["fragment"] for link in payload["answer_evidence_links"]] == [
        "Słońce emituje światło."
    ]
    assert payload["answer_evidence_links"][0]["match_method"] == "label_overlap"


def test_diagnostic_graph_is_never_retrieval_evidence() -> None:
    payload = build_rag_focus_payload(
        prompt="Co to jest słońce?",
        snapshot=_snapshot_with_graph(),
        process_trace=None,
    )

    assert payload["source"] == "graph_fallback"
    assert payload["entities"] == []
    assert payload["evidence_edges"] == []
    assert payload["answer_evidence_links"] == []
    assert payload["grounding_score"] is None


def test_request_and_response_do_not_imply_retrieval() -> None:
    payload = build_rag_focus_payload(
        prompt="Co to jest słońce?",
        snapshot=_snapshot_with_graph(),
        process_trace={
            "steps": [
                {
                    "action": "request",
                    "details": "session_id=- prompt=Co to jest słońce?",
                },
                {
                    "action": "response",
                    "details": (
                        '{"chunks":1,"total_ms":10,"chars":31,"response":"Słońce to gwiazda naszego układu."}'
                    ),
                },
            ]
        },
        response_text="Słońce to gwiazda naszego układu.",
    )

    assert payload["source"] == "graph_fallback"
    assert payload["query"] == "Co to jest słońce?"
    assert payload["entities"] == []
    assert payload["evidence_edges"] == []
    assert payload["grounding_score"] is None


def test_build_rag_focus_payload_filters_invalid_trace_shapes() -> None:
    payload = build_rag_focus_payload(
        prompt="Co to jest słońce?",
        snapshot=_snapshot_with_graph(),
        process_trace={
            "steps": [
                {
                    "action": "retrieval",
                    "details": (
                        '{"entities":[{"id":"ok","label":"Słońce"}, {"id":"x"}],'
                        '"evidence_edges":[{"from":"query","to":"ok"}, {"from":"query"}],'
                        '"active_entity_ids":["ok", null]}'
                    ),
                }
            ]
        },
    )
    assert payload["source"] == "runtime_trace"
    assert [entity["id"] for entity in payload["entities"]] == ["ok"]
    assert len(payload["evidence_edges"]) == 1
    assert payload["active_entity_ids"] == ["ok"]


def test_build_rag_focus_payload_extracts_query_from_context_preview() -> None:
    payload = build_rag_focus_payload(
        prompt="fallback prompt",
        snapshot=_snapshot_with_graph(),
        process_trace={
            "steps": [
                {
                    "action": "context_preview",
                    "details": (
                        '{"prompt_context_preview":"SYSTEM:\\nRules\\n\\nUSER: Co to jest Księżyc?"}'
                    ),
                },
                {
                    "action": "response",
                    "details": '{"response":"Księżyc to naturalny satelita."}',
                },
            ]
        },
    )
    assert payload["source"] == "graph_fallback"
    assert payload["query"] == "Co to jest Księżyc?"
