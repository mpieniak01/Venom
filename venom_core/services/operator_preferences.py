"""Resolve the local operator's conversation preferences on the Venom host."""

from __future__ import annotations

import re
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Final

from venom_core.core.environment_policy import ensure_data_mutation_allowed
from venom_core.services.config_manager import config_manager
from venom_core.utils.logger import get_logger

if TYPE_CHECKING:
    from venom_core.memory.vector_store import VectorStore

logger = get_logger(__name__)

_FIELDS: Final = {
    "language": "AGENT_PERSONALITY_LANGUAGE",
    "length": "AGENT_PERSONALITY_REPLY_LENGTH",
    "format": "AGENT_PERSONALITY_REPLY_FORMAT",
}
_VALUES: Final = {
    "language": {
        "po polsku": "pl",
        "po angielsku": "en",
        "po niemiecku": "de",
    },
    "length": {
        "krótko": "short",
        "zwięźle": "short",
        "krótkie odpowiedzi": "short",
        "zwięzłe odpowiedzi": "short",
        "standardową długość odpowiedzi": "standard",
        "szczegółowo": "detailed",
        "szczegółowe odpowiedzi": "detailed",
    },
    "format": {
        "w punktach": "bullets",
        "ciągłym tekstem": "prose",
        "krótką checklistę": "checklist",
        "checklistę": "checklist",
        "listę kontrolną": "checklist",
        "w formie checklisty": "checklist",
    },
}
_INSTRUCTIONS: Final = {
    "language": {"pl": "Polish", "en": "English", "de": "German"},
    "length": {
        "short": "a short answer",
        "standard": "a standard-length answer",
        "detailed": "a detailed answer",
    },
    "format": {
        "prose": "prose",
        "bullets": "bullet points",
        "checklist": "a checklist",
    },
}
_PHRASES = {
    phrase: (field, value)
    for field, variants in _VALUES.items()
    for phrase, value in variants.items()
}
_FIELD_PHRASE = "|".join(
    re.escape(phrase) for phrase in sorted(_PHRASES, key=len, reverse=True)
)
_VALUES_PATTERN = re.compile(rf"(?:{_FIELD_PHRASE})(?:(?: i | )(?:{_FIELD_PHRASE}))*")
_DECLARATION = re.compile(
    r"(?P<action>zapamiętaj(?:,? że)?|zwykle) "
    r"(?P<scope>przy wdrożeniach )?(?:wolę |preferuję |odpowiadaj )?"
    r"(?P<values>.+)"
)
_TURN_COMMAND = re.compile(
    rf"(?:tym razem )?(?:odpowiedz|napisz) "
    rf"(?P<values>(?:{_FIELD_PHRASE})(?:(?: i | )(?:{_FIELD_PHRASE}))*)"
    rf"(?=$|[ ,.:!?])"
)
_CONFIRM = "potwierdź zapis preferencji"
_DECLINE = "anuluj zapis preferencji"
_LEARN = "AGENT_PERSONALITY_LEARN_FROM_CHAT"
_CONFIRM_WINDOW_SECONDS = 180.0
_MAX_PROPOSALS = 128
_MAX_PREFERENCE_TEXT = 240


@dataclass(frozen=True)
class Proposal:
    values: dict[str, str]
    task_scope: str
    expected: dict[str, str]
    expires_at: float


_pending: dict[str, Proposal] = {}


def _preference_words(text: str) -> str:
    return " ".join(text.casefold().split()).rstrip(".!").rstrip()


def _parse_values(words: str) -> dict[str, str]:
    if not _VALUES_PATTERN.fullmatch(words):
        return {}
    values: dict[str, str] = {}
    for match in re.finditer(_FIELD_PHRASE, words):
        field, value = _PHRASES[match[0]]
        if field in values and values[field] != value:
            return {}
        values[field] = value
        if match[0] == "krótką checklistę":
            if values.get("length", "short") != "short":
                return {}
            values["length"] = "short"
    return values


def _remembering(snapshot: dict[str, str]) -> bool:
    return snapshot[_LEARN].lower() in {"true", "1", "yes"}


def _save(
    values: dict[str, str], task_scope: str, vector_store: VectorStore | None
) -> str:
    try:
        ensure_data_mutation_allowed("personality.remember")
        if task_scope:
            from venom_core.memory.task_preferences import save_task_preference

            save_task_preference(task_scope, values, store=vector_store)
        else:
            result = config_manager.update_config(
                {_FIELDS[field]: value for field, value in values.items()}
            )
            if not result.get("success"):
                return "Nie udało się zapisać preferencji."
    except (OSError, RuntimeError, ValueError) as error:
        logger.info("Zapis preferencji pominięty ({})", type(error).__name__)
        return "Nie udało się zapisać preferencji."
    return "Zapisałem preferencję."


def _remember_proposal(session_id: str, proposal: Proposal) -> None:
    now = monotonic()
    expired = [key for key, pending in _pending.items() if pending.expires_at <= now]
    for key in expired:
        _pending.pop(key)
    if len(_pending) >= _MAX_PROPOSALS:
        _pending.pop(next(iter(_pending)))
    _pending[session_id] = proposal


def preference_reply(
    text: str,
    session_id: str | None,
    *,
    can_remember: bool,
    vector_store: VectorStore | None = None,
) -> str | None:
    """Handle a bounded explicit save or a session-bound confirmation."""
    if len(text) > _MAX_PREFERENCE_TEXT:
        return None
    words = _preference_words(text)
    declaration = _DECLARATION.fullmatch(words)
    values = _parse_values(declaration["values"]) if declaration else {}
    action = declaration["action"] if declaration else ""
    if not values and words not in {_CONFIRM, _DECLINE}:
        return None
    if not can_remember:
        return "Preferencje można zapisywać z lokalnego czatu w Venomie."
    with config_manager.update_lock:
        snapshot = config_manager.operator_preferences()
        if not _remembering(snapshot):
            if session_id:
                _pending.pop(session_id, None)
            return "Zapamiętywanie z rozmowy jest wyłączone w ustawieniach Osobowości."
        if words in {_CONFIRM, _DECLINE}:
            proposal = _pending.pop(session_id, None) if session_id else None
            if proposal is None or proposal.expires_at <= monotonic():
                return "W tej rozmowie nie ma propozycji do potwierdzenia."
            if words == _DECLINE:
                return "Anulowałem propozycję zapisu."
            if any(snapshot[key] != value for key, value in proposal.expected.items()):
                return "Preferencja zmieniła się od czasu propozycji. Poproś o zapis ponownie."
            values, scope = proposal.values, proposal.task_scope
        else:
            assert declaration is not None
            scope = (
                f"{declaration['scope']}{declaration['values']}"
                if declaration["scope"]
                else ""
            )
            if action.startswith("zapamiętaj"):
                if session_id:
                    _pending.pop(session_id, None)
            else:
                if not session_id:
                    return (
                        "Aby zapisać tę preferencję, zacznij poleceniem „Zapamiętaj”."
                    )
                expected = {
                    _FIELDS[field]: snapshot[_FIELDS[field]] for field in values
                }
                _remember_proposal(
                    session_id,
                    Proposal(
                        values, scope, expected, monotonic() + _CONFIRM_WINDOW_SECONDS
                    ),
                )
                return "Czy zapisać tę preferencję? Napisz „Potwierdź zapis preferencji” lub „Anuluj zapis preferencji”."
        if not scope:
            return _save(values, scope, vector_store)
    # Loading a model for an accepted task note must not block profile readers.
    return _save(values, scope, vector_store)


def preference_hint(
    text: str,
    *,
    voice_input_language: str | None = None,
    vector_store: VectorStore | None = None,
) -> str:
    snapshot = config_manager.operator_preferences()
    values = {
        field: snapshot[key]
        for field, key in _FIELDS.items()
        if snapshot[key] in _INSTRUCTIONS[field]
    }
    from venom_core.memory.task_preferences import retrieve_task_preference

    values.update(retrieve_task_preference(text, store=vector_store))
    command = _TURN_COMMAND.match(_preference_words(text))
    if command:
        values.update(_parse_values(command["values"]))
    if voice_input_language in _INSTRUCTIONS["language"]:
        assert voice_input_language is not None
        values.setdefault("language", voice_input_language)
    hints = [
        f"Reply in {_INSTRUCTIONS['language'][values['language']]}."
        if field == "language"
        else f"Use {_INSTRUCTIONS[field][value]}."
        for field, value in values.items()
        if field in _INSTRUCTIONS and value in _INSTRUCTIONS[field]
    ]
    if not hints:
        return ""
    return (
        "Operator response defaults. Follow the user's explicit instructions for this "
        "turn when they specify a language, length or format. " + " ".join(hints)
    )
