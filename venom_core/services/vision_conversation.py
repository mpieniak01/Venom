"""Polish object-memory questions. Only a module-supplied reader can fetch data."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from venom_core.services.vision_spatial_context import (
    SpatialQuestion,
    parse_spatial_question,
    spatial_reply,
)

if TYPE_CHECKING:
    from venom_core.services.conversation_providers import ConversationContext

# Backend messages have stable keys and a complete set of supported locales.
_MESSAGES = {
    "unavailable": (
        "Nie mogę teraz odczytać pamięci Venom Vision.",
        "I cannot read Venom Vision memory right now.",
        "Ich kann gerade nicht auf den Speicher von Venom Vision zugreifen.",
    ),
    "memory_missing": (
        "Brak dostępnych zapisów katalogu przedmiotów Vision. Nie mam potwierdzonej obserwacji ani pozycji.",
        "No Vision object catalogue records are available. I have no confirmed observation or position.",
        "Keine Einträge im Vision-Objektkatalog verfügbar. Beobachtung und Position sind unbestätigt.",
    ),
    "denied": (
        "Dostęp do pamięci Vision wymaga zaufanego panelu operatora.",
        "Access to Vision memory requires the trusted operator panel.",
        "Der Zugriff auf den Vision-Speicher erfordert das vertrauenswürdige Bedienpanel.",
    ),
    "which": (
        "O który przedmiot chodzi? Podaj jego nazwę z Vision.",
        "Which object do you mean? Enter its name from Vision.",
        "Welchen Gegenstand meinst du? Gib seinen Namen aus Vision ein.",
    ),
    "conflict": (
        "{name} — dane są sprzeczne. Sprawdź obserwacje w Vision.",
        "{name} — the records conflict. Check the observations in Vision.",
        "{name} — die Daten widersprechen sich. Prüfe die Beobachtungen in Vision.",
    ),
    "assigned": (
        "Przypisane miejsce — {room}.",
        "Assigned location — {room}.",
        "Zugeordneter Ort — {room}.",
    ),
    "unobserved": (
        "Brak potwierdzonej obserwacji.",
        "No confirmed observation.",
        "Keine bestätigte Beobachtung.",
    ),
    "history_unavailable": (
        "Historia obserwacji jest niedostępna. Obecne miejsce nie jest potwierdzone.",
        "Observation history is unavailable. Current location is unconfirmed.",
        "Die Beobachtungshistorie ist nicht verfügbar. Der aktuelle Ort ist nicht bestätigt.",
    ),
    "confirmed": (
        "Ostatnie potwierdzenie — {timestamp}{place}.",
        "Last confirmation — {timestamp}{place}.",
        "Letzte Bestätigung — {timestamp}{place}.",
    ),
    "capture_unknown": (
        "Czas ujęcia nie jest potwierdzony.",
        "Capture time is unverified.",
        "Der Aufnahmezeitpunkt ist nicht bestätigt.",
    ),
    "details": ("Otwórz w Vision", "Open in Vision", "In Vision öffnen"),
    "source": ("Źródło — {source}.", "Source — {source}.", "Quelle — {source}."),
    "current": ("Teraz — {room}.", "Now — {room}.", "Jetzt — {room}."),
    "unknown": (
        "Obecne miejsce nie jest potwierdzone.",
        "Current location is unconfirmed.",
        "Der aktuelle Ort ist nicht bestätigt.",
    ),
    "choose": (
        "Który przedmiot masz na myśli? Podaj numer.",
        "Which object do you mean? Enter its number.",
        "Welchen Gegenstand meinst du? Gib seine Nummer ein.",
    ),
    "choose_number": (
        "Podaj numer przedmiotu z listy.",
        "Enter an object number from the list.",
        "Gib eine Nummer aus der Liste ein.",
    ),
    "invalid_number": (
        "Nie ma takiego numeru na liście.",
        "That number is not on the list.",
        "Diese Nummer steht nicht in der Liste.",
    ),
    "ambiguous_room": (
        "Nie rozpoznaję jednoznacznie pomieszczenia. Sprawdź nazwę w Vision.",
        "I cannot identify the room uniquely. Check its name in Vision.",
        "Ich kann den Raum nicht eindeutig zuordnen. Prüfe seinen Namen in Vision.",
    ),
    "not_found": (
        "Nie znajduję tego przedmiotu w katalogu Vision.",
        "I cannot find that object in the Vision catalogue.",
        "Ich finde diesen Gegenstand nicht im Vision-Katalog.",
    ),
    "too_many": (
        "Pasuje wiele przedmiotów. Podaj dokładniejszą nazwę z Vision.",
        "Several objects match. Enter a more specific name from Vision.",
        "Mehrere Gegenstände passen. Gib einen genaueren Namen aus Vision ein.",
    ),
    "empty_room": (
        "Vision nie ma zapisanych przedmiotów dla tego pomieszczenia.",
        "Vision has no objects recorded for this room.",
        "Vision hat für diesen Raum keine Gegenstände gespeichert.",
    ),
    "more": (
        "Pozostałe przedmioty znajdziesz na mapie w Vision.",
        "Find the remaining objects on the map in Vision.",
        "Die übrigen Gegenstände findest du auf der Karte in Vision.",
    ),
}


def _message(language: str, key: str, **values: str) -> str:
    index = {"pl": 0, "en": 1, "de": 2}[language]
    return _MESSAGES[key][index].format(**values)


_ROOMS = {
    "salonie": "salon",
    "sypialni": "sypialnia",
    "kuchni": "kuchnia",
    "łazience": "łazienka",
    "przedpokoju": "przedpokój",
    "pokoju": "pokój",
    "gabinecie": "gabinet",
    "biurze": "biuro",
    "garażu": "garaż",
    "jadalni": "jadalnia",
    "korytarzu": "korytarz",
}
# An unqualified "where is..." must not claim arbitrary places, files or people.
# Quoting a label or addressing Vision explicitly supports custom catalog names.
_OBJECTS = frozenset(
    "laptop tablet telefon smartfon komputer monitor pilot klucze klucz zegarek "
    "okulary słuchawki ładowarka kabel mysz myszka klawiatura plecak torba portfel "
    "aparat kamera gogle kontroler pad odkurzacz książka kubek krzesło biurko "
    "stół lampa telewizor".split()
)
_ACCUSATIVE = {
    "laptopa": "laptop",
    "pilota": "pilot",
    "tableta": "tablet",
    "myszkę": "myszka",
    "ładowarkę": "ładowarka",
    "kamerę": "kamera",
    "torbę": "torba",
    "książkę": "książka",
    "klawiaturę": "klawiatura",
}
_MODIFIERS = frozenset(
    "służbowy służbowego prywatny prywatnego domowy osobisty firmowy "
    "czarny biały niebieski czerwony".split()
)
_ORDINALS = {"pierwszy": 1, "drugi": 2, "trzeci": 3}
MAX_CHAT_MEMORY_ROWS = 8
_TTL = 300


@dataclass(frozen=True)
class _Query:
    kind: Literal["where", "when", "room", "choice"]
    value: str = ""


def _object_label(label: str) -> str | None:
    words = [_ACCUSATIVE.get(word, word) for word in label.split()]
    if len(words) == 1:
        return words[0] if words[0] in _OBJECTS else None
    if len(words) != 2:
        return None
    for i, word in enumerate(words):
        if word in _MODIFIERS and words[1 - i] in _OBJECTS:
            if word.endswith("ego"):
                words[i] = word.removesuffix("ego") + "y"
            return " ".join(words)
    return None


def _named_question(phrase: str, explicit: bool) -> _Query | None:
    match = re.fullmatch(
        r"(gdzie (?:jest|są)|kiedy (?:ostatnio )?widziałeś|co jest w) "
        r"(?:(?:mój|moja|moje|moją|mojego) )?(.+)",
        phrase,
    )
    if not match:
        return None
    question, label = match.groups()
    quoted = (label[0], label[-1]) in {("„", "”"), ('"', '"'), ("«", "»")}
    if quoted:
        label = label[1:-1].strip()
    if not label or len(label) > 96:
        return None
    if question == "co jest w":
        if explicit or quoted or label in _ROOMS:
            return _Query("room", _ROOMS.get(label, label))
        return None
    name = label if explicit or quoted else _object_label(label)
    if name:
        return _Query("where" if question.startswith("gdzie") else "when", name)
    return None


def _parse(text: str) -> _Query | SpatialQuestion | None:
    if len(text) > 200:
        return None
    phrase = " ".join(text.casefold().split()).rstrip("?.")
    prefix = re.match(r"^(?:/vision|(?:venom )?vision)[,:]? ", phrase)
    if prefix:
        phrase = phrase[prefix.end() :]
    spatial = parse_spatial_question(phrase, explicit=prefix is not None)
    if spatial:
        return spatial
    if phrase in _ORDINALS:
        return _Query("choice", str(_ORDINALS[phrase]))
    if re.fullmatch(r"[1-8]", phrase):
        return _Query("choice", phrase)
    if re.fullmatch(r"(?:a )?kiedy (?:go|ją|je) (?:ostatnio )?widziałeś", phrase):
        return _Query("when")
    return _named_question(phrase, prefix is not None)


class _Record(BaseModel):
    """Project the reader output onto the fields safe for local replies."""

    model_config = ConfigDict(strict=True, str_strip_whitespace=True, str_min_length=1)
    object_id: str = Field(max_length=256)
    display_id: str | None = None
    name: str
    assigned_room: str | None = None
    last_seen_room: str | None = None
    last_seen_at: int | None = Field(default=None, ge=0)
    current_room: str | None = None
    observation_id: str | None = None
    source_name: str | None = None
    status: Literal["catalog_only", "confirmed", "conflict", "recent"]
    memory_version: Literal[2] | None = None
    basis: Literal["catalog", "operator_observation"] | None = None
    observation_history_status: Literal["available", "unavailable"] | None = None
    confirmed_at: int | None = Field(default=None, ge=0)
    capture_clock: Literal["session_relative"] | None = None
    captured_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    observed_at: int | None = Field(default=None, ge=0)
    room_conflict: bool = False
    live_observation: bool = False


def _label(value: str) -> str:
    # Render catalog labels as plain text in Markdown chat.
    return re.sub(r"[^\w .+()-]", "", " ".join(value.split()))[:96]


def _describe(row: _Record, language: str, *, when: bool = False) -> str:
    name = _label(row.name)
    if row.status == "conflict" and not row.memory_version:
        return _message(language, "conflict", name=name)
    parts = [f"{name}."]
    if row.assigned_room and (not when or row.room_conflict):
        parts.append(_message(language, "assigned", room=_label(row.assigned_room)))
    parts.extend(_observation_details(row, language, when=when))
    if row.memory_version:
        if row.status == "conflict" or row.room_conflict:
            parts.append(_message(language, "conflict", name=name))
        parts.append(
            f"[{_message(language, 'details')}](/vision?object={quote(row.object_id, safe='')})"
        )
    return " ".join(parts)


def _observation_details(row: _Record, language: str, *, when: bool) -> list[str]:
    if row.observation_history_status == "unavailable":
        return [_message(language, "history_unavailable")]
    decision_at = row.confirmed_at if row.memory_version else row.last_seen_at
    if row.status == "catalog_only" or not row.observation_id or decision_at is None:
        return [_message(language, "unobserved")]

    confirmed = datetime.fromtimestamp(decision_at / 1000, tz=timezone.utc)
    place = f" ({_label(row.last_seen_room)})" if row.last_seen_room else ""
    parts = [
        _message(
            language,
            "confirmed",
            timestamp=f"{confirmed:%d.%m.%Y %H:%M} UTC",
            place=place,
        )
    ]
    if row.memory_version:
        parts.append(_message(language, "capture_unknown"))
    if row.source_name:
        parts.append(_message(language, "source", source=_label(row.source_name)))
    if not row.memory_version and row.status == "recent" and row.current_room:
        parts.append(_message(language, "current", room=_label(row.current_room)))
    elif not when:
        parts.append(_message(language, "unknown"))
    return parts


def _choices(rows: list[_Record], language: str) -> str:
    lines = [_message(language, "choose")]
    for i, row in enumerate(rows, 1):
        details = [row.name, row.display_id, row.assigned_room]
        lines.append(f"{i}. " + " · ".join(_label(v) for v in details if v))
    return "\n".join(lines)


class VisionUnavailable:
    """Host fallback with no module reference and no access to operator data."""

    supports_direct = True

    def accepts(self, text: str, context: ConversationContext) -> bool:
        query = _parse(text)
        return query is not None and query.kind != "choice"

    # The registry requires coroutine methods even for immediate replies.
    async def handle(  # NOSONAR
        self, text: str, context: ConversationContext
    ) -> str | None:
        return (
            _message(context.language, "unavailable")
            if self.accepts(text, context)
            else None
        )


@dataclass(frozen=True)
class _Reference:
    created: float
    ids: tuple[str, ...]
    when: bool


def _resolve(
    query: _Query, ref: _Reference | None
) -> tuple[dict[str, str], bool] | str:
    when = query.kind == "when"
    if query.kind == "room":
        return {"room": query.value}, False
    if query.kind != "choice" and query.value:
        return {"name": query.value}, when
    if not ref or not ref.ids:
        return "which"
    if not query.value and len(ref.ids) > 1:
        return "choose_number"
    index = int(query.value or 1) - 1
    if index >= len(ref.ids):
        return "invalid_number"
    return {"object_id": ref.ids[index]}, when or ref.when


def _scope(context: ConversationContext) -> tuple[str, str, bool]:
    return context.actor, context.conversation_id, context.direct


class VisionConversationProvider:
    """Keep only short-lived references. Always reauthorize and reread the record."""

    supports_direct = True

    def __init__(
        self,
        read_memory: Callable[..., list[dict]],
        *,
        read_world_context: Callable[..., dict] | None = None,
    ):
        self._read = read_memory
        self._read_world_context = read_world_context
        self._references: dict[tuple[str, str, bool], _Reference] = {}

    def _previous(self, context: ConversationContext) -> _Reference | None:
        key = _scope(context)
        ref = self._references.get(key)
        if not context.operator_access or (
            ref and time.monotonic() - ref.created >= _TTL
        ):
            self._references.pop(key, None)
            return None
        return ref

    # The host invokes prepare as a coroutine on the same event loop.
    async def prepare(self, text: str, context: ConversationContext) -> None:  # NOSONAR
        key = _scope(context)
        reference = self._references.get(key)
        if (
            not context.operator_access
            or not _parse(text)
            or (reference is not None and not reference.ids)
        ):
            self._references.pop(key, None)

    def accepts(self, text: str, context: ConversationContext) -> bool:
        query = _parse(text)
        if not query:
            return False
        if query.kind == "choice":
            ref = self._previous(context)
            return bool(ref and len(ref.ids) > 1)
        return True

    def _pending(self, key: tuple[str, str, bool], when: bool) -> _Reference:
        self._references.pop(key, None)
        if len(self._references) >= 128:
            self._references.pop(next(iter(self._references)))
        pending = _Reference(time.monotonic(), (), when)
        self._references[key] = pending
        return pending

    async def handle(self, text: str, context: ConversationContext) -> str | None:
        query = _parse(text)
        if not query:
            return None
        if not context.operator_access:
            self._references.pop(_scope(context), None)
            return _message(context.language, "denied")
        if isinstance(query, SpatialQuestion):
            return await self._spatial(query, context)
        resolved = _resolve(query, self._previous(context))
        if isinstance(resolved, str):
            return _message(context.language, resolved)
        key = _scope(context)
        criteria, when = resolved
        # A late read must never restore a reference after a newer/denied turn.
        pending = self._pending(key, when)
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._read, **criteria), 3
            )
            rows = [
                _Record.model_validate(item)
                for item in result[: MAX_CHAT_MEMORY_ROWS + 1]
            ]
            if self._references.get(key) is not pending:
                return _message(context.language, "unavailable")
            return self._reply(rows, key, criteria, when, context.language)
        except PermissionError:
            return _message(context.language, "denied")
        except FileNotFoundError:
            return _message(context.language, "memory_missing")
        except LookupError:
            if "room" in criteria:
                return _message(context.language, "ambiguous_room")
            return _message(context.language, "unavailable")
        except Exception:
            # Neither module errors nor private paths may reach the chat or the model.
            return _message(context.language, "unavailable")
        finally:
            if self._references.get(key) is pending:
                self._references.pop(key)

    async def _spatial(
        self, query: SpatialQuestion, context: ConversationContext
    ) -> str:
        key = _scope(context)
        pending = self._pending(key, False)
        try:
            reader = self._read_world_context
            if reader is None:
                return _message(context.language, "unavailable")
            snapshot = await asyncio.wait_for(asyncio.to_thread(reader, limit=50), 3)
            if self._references.get(key) is not pending:
                return _message(context.language, "unavailable")
            return spatial_reply(query, snapshot, context.language)
        except PermissionError:
            return _message(context.language, "denied")
        except Exception:
            return _message(context.language, "unavailable")
        finally:
            if self._references.get(key) is pending:
                self._references.pop(key)

    def _reply(
        self,
        rows: list[_Record],
        key: tuple[str, str, bool],
        criteria: dict[str, str],
        when: bool,
        language: str,
    ) -> str:
        if "room" in criteria:
            return _room_reply(rows, language)
        if "object_id" in criteria and any(
            row.object_id != criteria["object_id"] for row in rows
        ):
            return _message(language, "unavailable")
        if not rows:
            return _message(language, "not_found")
        if len(rows) > MAX_CHAT_MEMORY_ROWS:
            return _message(language, "too_many")
        reply = (
            _choices(rows, language)
            if len(rows) > 1
            else _describe(rows[0], language, when=when)
        )
        self._references[key] = _Reference(
            time.monotonic(), tuple(row.object_id for row in rows), when
        )
        return reply


def _room_reply(rows: list[_Record], language: str) -> str:
    if not rows:
        return _message(language, "empty_room")
    lines = [f"- {_describe(row, language)}" for row in rows[:MAX_CHAT_MEMORY_ROWS]]
    if len(rows) > MAX_CHAT_MEMORY_ROWS:
        lines.append(_message(language, "more"))
    return "\n".join(lines)
