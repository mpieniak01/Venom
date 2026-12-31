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


def _message_keys(rows: list[dict]) -> set[tuple[str, str]]:
    return {(str(row.get("role")), str(row.get("content"))) for row in rows}


def _turn_pairs(rows: list[dict]) -> set[tuple[tuple[str, str], tuple[str, str]]]:
    return {
        (("user", str(user.get("content"))), ("assistant", str(answer.get("content"))))
        for user, answer in zip(rows, rows[1:])
        if user.get("request_id")
        and user.get("request_id") == answer.get("request_id")
        and user.get("role") == "user"
        and answer.get("role") == "assistant"
    }


def filter_request_history(
    request: SimpleChatRequest, store: SessionStore | None
) -> SimpleChatRequest:
    """Remove echoed private turns before any remote or local model call."""
    if not store or not request.session_id or not request.history:
        return request
    rows = store.get_history(request.session_id)
    public = public_history(rows)
    if len(public) == len(rows):
        return request

    private_pairs = _turn_pairs(rows) - _turn_pairs(public)
    private_messages = _message_keys(rows) - _message_keys(public)
    keys = [(turn.role, turn.content) for turn in request.history]
    excluded = {index for index, key in enumerate(keys) if key in private_messages}
    for index, pair in enumerate(zip(keys, keys[1:])):
        if pair in private_pairs:
            excluded.update((index, index + 1))
    return request.model_copy(
        update={
            "history": [
                turn
                for index, turn in enumerate(request.history)
                if index not in excluded
            ]
        }
    )
