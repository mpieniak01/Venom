"""Polish object-memory questions. Only a module-supplied reader can fetch data."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from venom_core.services.conversation_providers import ConversationContext

_UNAVAILABLE = "Nie mogę teraz odczytać pamięci Venom Vision."
_DENIED = "Dostęp do pamięci Vision wymaga zaufanego panelu operatora."
_WHICH = "O który przedmiot chodzi? Podaj jego nazwę z Vision."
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
_LIMIT = 8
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
        r"(?:(?:mój|moja|moje|moją) )?(.+)",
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


def _parse(text: str) -> _Query | None:
    if len(text) > 200:
        return None
    phrase = " ".join(text.casefold().split()).rstrip("?.")
    prefix = re.match(r"^(?:/vision|(?:venom )?vision)[,:]? ", phrase)
    if prefix:
        phrase = phrase[prefix.end() :]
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


def _label(value: str) -> str:
    # Render catalog labels as plain text in Markdown chat.
    return re.sub(r"[^\w .+()-]", "", " ".join(value.split()))[:96]


def _describe(row: _Record, *, when: bool = False) -> str:
    name = _label(row.name)
    if row.status == "conflict":
        return f"{name} — dane są sprzeczne. Sprawdź obserwacje w Vision."
    parts = [f"{name}."]
    if not when and row.assigned_room:
        parts.append(f"Przypisane miejsce — {_label(row.assigned_room)}.")
    if row.status == "catalog_only" or not row.observation_id or not row.last_seen_at:
        parts.append("Brak potwierdzonej obserwacji.")
    else:
        confirmed = datetime.fromtimestamp(row.last_seen_at / 1000, tz=timezone.utc)
        place = f" ({_label(row.last_seen_room)})" if row.last_seen_room else ""
        parts.append(f"Ostatnie potwierdzenie — {confirmed:%d.%m.%Y %H:%M} UTC{place}.")
        if row.source_name:
            parts.append(f"Źródło — {_label(row.source_name)}.")
        if row.status == "recent" and row.current_room:
            parts.append(f"Teraz — {_label(row.current_room)}.")
        elif not when:
            parts.append("Obecne miejsce nie jest potwierdzone.")
    return " ".join(parts)


def _choices(rows: list[_Record]) -> str:
    lines = ["Który przedmiot masz na myśli? Podaj numer."]
    for i, row in enumerate(rows, 1):
        details = [row.name, row.display_id, row.assigned_room]
        lines.append(f"{i}. " + " · ".join(_label(v) for v in details if v))
    return "\n".join(lines)


class VisionUnavailable:
    """Host fallback with no module reference and no access to operator data."""

    supports_direct = True

    def accepts(self, text: str, context: ConversationContext) -> bool:
        query = _parse(text)
        return bool(query and query.value and query.kind != "choice")

    async def handle(self, text: str, context: ConversationContext) -> str | None:
        return _UNAVAILABLE if self.accepts(text, context) else None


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
        return _WHICH
    if not query.value and len(ref.ids) > 1:
        return "Podaj numer przedmiotu z listy."
    index = int(query.value or 1) - 1
    if index >= len(ref.ids):
        return "Nie ma takiego numeru na liście."
    return {"object_id": ref.ids[index]}, when or ref.when


def _scope(context: ConversationContext) -> tuple[str, str, bool]:
    return context.actor, context.conversation_id, context.direct


class VisionConversationProvider:
    """Keep only short-lived references. Always reauthorize and reread the record."""

    supports_direct = True

    def __init__(self, read_memory: Callable[..., list[dict]]):
        self._read = read_memory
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

    async def prepare(self, text: str, context: ConversationContext) -> None:
        if not context.operator_access or not _parse(text):
            self._references.pop(_scope(context), None)

    def accepts(self, text: str, context: ConversationContext) -> bool:
        query = _parse(text)
        if not query:
            return False
        if query.kind == "choice":
            ref = self._previous(context)
            return bool(ref and len(ref.ids) > 1)
        return True

    async def handle(self, text: str, context: ConversationContext) -> str | None:
        query = _parse(text)
        if not query:
            return None
        if not context.operator_access:
            self._references.pop(_scope(context), None)
            return _DENIED
        resolved = _resolve(query, self._previous(context))
        if isinstance(resolved, str):
            return resolved
        key = _scope(context)
        criteria, when = resolved
        self._references.pop(key, None)
        if len(self._references) >= 128:
            self._references.pop(next(iter(self._references)))
        # A late read must never restore a reference after a newer/denied turn.
        pending = _Reference(time.monotonic(), (), when)
        self._references[key] = pending
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._read, **criteria), 3
            )
            rows = [_Record.model_validate(item) for item in result[: _LIMIT + 1]]
            if self._references.get(key) is not pending:
                return _UNAVAILABLE
            return self._reply(rows, key, criteria, when)
        except PermissionError:
            return _DENIED
        except LookupError:
            if "room" in criteria:
                return "Nie rozpoznaję jednoznacznie pomieszczenia. Sprawdź nazwę w Vision."
            return _UNAVAILABLE
        except Exception:
            # Neither module errors nor private paths may reach the chat or the model.
            return _UNAVAILABLE
        finally:
            if self._references.get(key) is pending:
                self._references.pop(key)

    def _reply(
        self,
        rows: list[_Record],
        key: tuple[str, str, bool],
        criteria: dict[str, str],
        when: bool,
    ) -> str:
        if "room" in criteria:
            return _room_reply(rows)
        if "object_id" in criteria and any(
            row.object_id != criteria["object_id"] for row in rows
        ):
            return _UNAVAILABLE
        if not rows:
            return "Nie znajduję tego przedmiotu w katalogu Vision."
        if len(rows) > _LIMIT:
            return "Pasuje wiele przedmiotów. Podaj dokładniejszą nazwę z Vision."
        reply = _choices(rows) if len(rows) > 1 else _describe(rows[0], when=when)
        self._references[key] = _Reference(
            time.monotonic(), tuple(row.object_id for row in rows), when
        )
        return reply


def _room_reply(rows: list[_Record]) -> str:
    if not rows:
        return "Vision nie ma zapisanych przedmiotów dla tego pomieszczenia."
    lines = [f"- {_describe(row)}" for row in rows[:_LIMIT]]
    if len(rows) > _LIMIT:
        lines.append("Pozostałe przedmioty znajdziesz na mapie w Vision.")
    return "\n".join(lines)
