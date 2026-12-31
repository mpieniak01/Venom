"""Protect persisted local provider replies from reuse as model context."""

from venom_core.api.schemas.llm_simple import SimpleChatRequest
from venom_core.services.session_store import SessionStore

PRIVATE_SOURCE = "conversation_provider"


def public_history(rows: list[dict]) -> list[dict]:
    """Discard local provider turns, including the matching user question."""
    private_ids = {
        row.get("request_id")
        for row in rows
        if row.get("response_source") == PRIVATE_SOURCE and row.get("request_id")
    }
    return [
        row
        for row in rows
        if row.get("response_source") != PRIVATE_SOURCE
        and row.get("request_id") not in private_ids
    ]


def filter_request_history(
    request: SimpleChatRequest, store: SessionStore | None
) -> SimpleChatRequest:
    """Remove echoed private turns before any remote or local model call."""
    if not store or not request.session_id or not request.history:
        return request
    rows = store.get_history(request.session_id)
    private = {
        (str(row.get("role")), str(row.get("content")))
        for row in rows
        if row.get("response_source") == PRIVATE_SOURCE
    }
    if not private:
        return request
    private_ids = {
        row.get("request_id")
        for row in rows
        if row.get("response_source") == PRIVATE_SOURCE and row.get("request_id")
    }
    private.update(
        (str(row.get("role")), str(row.get("content")))
        for row in rows
        if row.get("request_id") in private_ids
    )
    return request.model_copy(
        update={
            "history": [
                turn
                for turn in request.history
                if (turn.role, turn.content) not in private
            ]
        }
    )
