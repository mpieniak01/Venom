"""Store explicit task preferences in Venom's existing vector memory."""

from __future__ import annotations

import re
from math import isfinite
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, uuid5

from venom_core.memory.vector_store import (
    TASK_PREFERENCE_PROFILE_KEY,
    task_preference_mutation_lock,
)
from venom_core.utils.logger import get_logger

if TYPE_CHECKING:
    from venom_core.memory.vector_store import VectorStore

logger = get_logger(__name__)
_SCOPE = "deployment"
_SCOPE_RE = re.compile(
    r"\b(?:wdroż\w*|wdraż\w*|wdróż\w*|wdroz\w*|wdraz\w*|deploy\w*|bereitstell\w*)\b",
    re.IGNORECASE,
)
_SOFTWARE_RE = re.compile(
    r"\b(?:aplikac\w*|oprogramowan\w*|serwer\w*|usług\w*|uslug\w*|środowisk\w*|"
    r"srodowisk\w*|produkcyjn\w*|wersj\w*|wydani\w*|kod\w*|kontener\w*|"
    r"app\w*|software|service\w*|server\w*|production|release\w*|container\w*|"
    r"venom|kubernetes|system\w*|pipeline\w*)\b",
    re.IGNORECASE,
)
_SCOPE_SHORTHAND_RE = re.compile(
    r"^\s*(?:(?:plan|checklista)\s+wdrożenia|(?:jak\s+)?wdrożyć|"
    r"wdrożenie|deployment(?:\s+plan)?)\s*[.!?]?\s*$",
    re.IGNORECASE,
)
_PROFILE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
_MAX_PREFERENCE_LENGTH = 240
_MAX_QUERY_LENGTH = 1000
_MAX_DISTANCE = 1.8
_LABELS = {
    "language": {"pl": "po polsku", "en": "po angielsku", "de": "po niemiecku"},
    "length": {
        "short": "krótkie odpowiedzi",
        "standard": "standardowa długość odpowiedzi",
        "detailed": "szczegółowe odpowiedzi",
    },
    "format": {
        "prose": "tekst ciągły",
        "bullets": "punkty",
        "checklist": "lista kontrolna",
    },
}


def is_task_preference_scope(text: str) -> bool:
    """Recognize the task scope supported by the first release."""
    return _SCOPE_RE.search(text) is not None


def _validated_preferences(values: object) -> dict[str, str]:
    if not isinstance(values, dict) or not values:
        raise ValueError("A task preference must contain supported settings")
    if any(
        key not in _LABELS or not isinstance(value, str) or value not in _LABELS[key]
        for key, value in values.items()
    ):
        raise ValueError("Task preference contains unsupported settings")
    return dict(values)


def _store(store: VectorStore | None) -> VectorStore:
    if store is not None:
        return store
    from venom_core.api.dependencies import get_vector_store

    return get_vector_store()


def save_task_preference(
    text: str,
    values: dict[str, str],
    *,
    profile_id: str = "user_default",
    store: VectorStore | None = None,
) -> str:
    """Save an explicit preference for a deployment task."""
    text = " ".join(text.split())
    if len(text) > _MAX_PREFERENCE_LENGTH or not is_task_preference_scope(text):
        raise ValueError("Unsupported task preference scope")
    if not _PROFILE_ID_RE.fullmatch(profile_id):
        raise ValueError("Invalid preference profile")
    preferences = _validated_preferences(values)
    entry_id = f"task-preference-{uuid5(NAMESPACE_URL, f'venom:{profile_id}:{_SCOPE}')}"
    metadata = {
        "type": "task_preference",
        "scope": "global",
        "topic": _SCOPE,
        "user_id": profile_id,
        "pinned": True,
        TASK_PREFERENCE_PROFILE_KEY: profile_id,
        "preferences": preferences,
    }
    try:
        vector_store = _store(store)
        with task_preference_mutation_lock:
            previous = vector_store.task_preference_metadata(entry_id)
            if previous.get(TASK_PREFERENCE_PROFILE_KEY) == profile_id:
                try:
                    preferences = {
                        **_validated_preferences(previous.get("preferences")),
                        **preferences,
                    }
                except ValueError:
                    pass
            labels = ", ".join(
                _LABELS[key][preferences[key]] for key in _LABELS if key in preferences
            )
            vector_store.put_task_preference(
                entry_id,
                f"Przy wdrożeniach oprogramowania: {labels}.",
                {**metadata, "preferences": preferences},
            )
    except Exception as exc:
        raise RuntimeError("Task preference could not be saved") from exc
    return entry_id


def retrieve_task_preference(
    query: str,
    *,
    profile_id: str = "user_default",
    store: VectorStore | None = None,
) -> dict[str, str]:
    """Apply a confirmed task preference only after scope and similarity checks."""
    query = query[:_MAX_QUERY_LENGTH]
    if not _PROFILE_ID_RE.fullmatch(profile_id) or not is_task_preference_scope(query):
        return {}
    if not (_SOFTWARE_RE.search(query) or _SCOPE_SHORTHAND_RE.fullmatch(query)):
        return {}
    try:
        matches = _store(store).search_task_preferences(query, profile_id)
    except Exception as exc:
        logger.warning("Task preference search unavailable ({})", type(exc).__name__)
        return {}
    for match in matches:
        metadata = match["metadata"]
        score = match["score"]
        if (
            metadata.get("type") == "task_preference"
            and metadata.get("topic") == _SCOPE
            and isinstance(score, (float, int))
            and isfinite(score)
            and 0 <= score <= _MAX_DISTANCE
        ):
            try:
                return _validated_preferences(metadata.get("preferences"))
            except ValueError:
                continue
    return {}
