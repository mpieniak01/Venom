"""Resolve the local operator's conversation preferences on the Venom host."""

from __future__ import annotations

import re
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Final

from fastapi import HTTPException

from venom_core.core.environment_policy import ensure_data_mutation_allowed
from venom_core.memory import task_preferences
from venom_core.services.config_manager import config_manager
from venom_core.services.operator_preference_messages import preference_message
from venom_core.utils.logger import get_logger

if TYPE_CHECKING:
    from venom_core.memory.task_preferences import TaskPreferenceStoreGetter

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
class PreferenceCommand:
    action: str
    values: dict[str, str]
    task_scope: str = ""


@dataclass(frozen=True)
class Proposal:
    command: PreferenceCommand
    expected: dict[str, str | None]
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
    command: PreferenceCommand,
    get_store: TaskPreferenceStoreGetter | None,
    expected: dict[str, str | None] | None = None,
) -> str:
    try:
        ensure_data_mutation_allowed("personality.remember")
        if command.task_scope:
            if get_store is None:
                return "failed"
            task_preferences.save_task_preference(
                command.task_scope,
                command.values,
                get_store=get_store,
                expected=expected,
            )
        else:
            result = config_manager.update_config(
                {_FIELDS[field]: value for field, value in command.values.items()}
            )
            if not result.get("success"):
                return "failed"
    except task_preferences.TaskPreferenceConflict:
        return "conflict"
    except (HTTPException, OSError, RuntimeError, ValueError) as error:
        logger.info("Zapis preferencji pominięty ({})", type(error).__name__)
        return "failed"
    return "saved"


def _remember_proposal(session_id: str, proposal: Proposal) -> None:
    now = monotonic()
    expired = [key for key, pending in _pending.items() if pending.expires_at <= now]
    for key in expired:
        _pending.pop(key)
    if len(_pending) >= _MAX_PROPOSALS:
        _pending.pop(next(iter(_pending)))
    _pending[session_id] = proposal


def parse_preference_command(text: str) -> PreferenceCommand | None:
    if len(text) > _MAX_PREFERENCE_TEXT:
        return None
    words = _preference_words(text)
    if words in {_CONFIRM, _DECLINE}:
        return PreferenceCommand(words, {})
    declaration = _DECLARATION.fullmatch(words)
    if declaration is None or not (values := _parse_values(declaration["values"])):
        return None
    scope = declaration["scope"] or ""
    scope = f"{scope}{declaration['values']}" if scope else ""
    action = "propose" if declaration["action"] == "zwykle" else "save"
    return PreferenceCommand(action, values, scope)


def _confirm(
    action: str, session_id: str | None, snapshot: dict[str, str]
) -> Proposal | str:
    proposal = _pending.pop(session_id, None) if session_id else None
    if proposal is None or proposal.expires_at <= monotonic():
        return "no_proposal"
    if action == _DECLINE:
        return "cancelled"
    if not proposal.command.task_scope and any(
        snapshot[key] != value for key, value in proposal.expected.items()
    ):
        return "conflict"
    return proposal


def _resolve_command(
    command: PreferenceCommand,
    session_id: str | None,
    snapshot: dict[str, str],
    task_values: dict[str, str],
) -> PreferenceCommand | Proposal | str:
    if not _remembering(snapshot):
        if session_id:
            _pending.pop(session_id, None)
        return "disabled"
    if command.action in {_CONFIRM, _DECLINE}:
        return _confirm(command.action, session_id, snapshot)
    if command.action == "save":
        if session_id:
            _pending.pop(session_id, None)
        return command
    if not session_id:
        return "explicit"
    expected: dict[str, str | None] = (
        {field: task_values.get(field) for field in command.values}
        if command.task_scope
        else {_FIELDS[field]: snapshot[_FIELDS[field]] for field in command.values}
    )
    _remember_proposal(
        session_id, Proposal(command, expected, monotonic() + _CONFIRM_WINDOW_SECONDS)
    )
    return "confirm"


def _command_result(
    command: PreferenceCommand,
    session_id: str | None,
    get_store: TaskPreferenceStoreGetter | None,
) -> str:
    task_values: dict[str, str] = {}
    if command.action == "propose" and command.task_scope and session_id:
        if not _remembering(config_manager.operator_preferences()):
            return "disabled"
        if get_store is None:
            return "failed"
        try:
            task_values = task_preferences.read_task_preference(get_store=get_store)
        except (HTTPException, OSError, RuntimeError, ValueError):
            return "failed"
    with config_manager.update_lock:
        current = config_manager.operator_preferences()
        resolved = _resolve_command(command, session_id, current, task_values)
        if isinstance(resolved, str):
            return resolved
        target = resolved.command if isinstance(resolved, Proposal) else resolved
        if not target.task_scope:
            return _save(target, get_store)
    # The task store checks the expected fields while holding its own write lock.
    expected = resolved.expected if isinstance(resolved, Proposal) else None
    return _save(target, get_store, expected)


def preference_reply(
    text: str,
    session_id: str | None,
    *,
    can_remember: bool,
    get_store: TaskPreferenceStoreGetter | None = None,
    language: str = "pl",
) -> str | None:
    """Handle a bounded explicit save or a session-bound confirmation."""
    command = parse_preference_command(text)
    if command is None:
        return None
    result = (
        _command_result(command, session_id, get_store)
        if can_remember
        else "local_only"
    )
    return preference_message(result, language)


def preference_hint(
    text: str,
    *,
    voice_input_language: str | None = None,
    get_store: TaskPreferenceStoreGetter | None = None,
) -> str:
    snapshot = config_manager.operator_preferences()
    values = {
        field: snapshot[key]
        for field, key in _FIELDS.items()
        if snapshot[key] in _INSTRUCTIONS[field]
    }
    if get_store is not None:
        values.update(
            task_preferences.retrieve_task_preference(text, get_store=get_store)
        )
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
