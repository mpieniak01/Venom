"""Annotate the user's evidence in a Studio status question."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from venom_core.api.schemas.llm_simple import HistoryMessage
from venom_core.services.chat_policy.studio_record_summary import EvidenceClause, Record

_MAX_PRIOR_TURNS = 4
_MAX_MESSAGE_CHARS = 650
_END_SENTENCE = re.compile(r"(?<!\.)[.!?](?:\s+|$)")
_STATE_QUESTION = re.compile(
    r"\b(?:status\w*|stan(?:u|ie)?|ustale(?:nia|ń)|co (?:teraz )?wiadomo|"
    r"co (?:jest |pozostaje )?udokumentowan\w*|potwierdzono|podpisach)\b",
    re.I,
)
_NON_STATE_TASK = re.compile(
    r"\b(?:przetłumacz|przepisz|zacytuj|skróć|przeredaguj|wyszukaj|oblicz|policz)\b",
    re.I,
)
_CORRECTION = re.compile(
    r"^(?:zamiast (?P<old>[^.!?]{1,45}?) (?:wpisz|podaj) (?P<new>[^.!?]{1,45})|"
    r"(?:zmień|.{1,45}?\bsprostowa(?:ł|ła)) [^.!?]{1,40}? z "
    r"(?P<before>[^.!?]{1,45}?) na (?P<after>[^.!?]{1,45}))$",
    re.I,
)
_STATUS_MARKERS = tuple(
    (label, re.compile(pattern, re.I))
    for label, pattern in (
        (
            "wycofanie",
            r"\b(?:cofnę?ł[ao]?|cofnięto|wycof\w*|anulow\w*|odwoł\w*)\b",
        ),
        (
            "brak dowodu lub danych",
            r"\b(?:bez (?:podpisu|potwierdzenia|pokwitowania)|nie ma (?:wpisu|dowodu)|"
            r"nie wiedz?\w*|nie zapi\w*|nie (?:ustalono|sprawdzono|potwierdzono)|"
            r"brak\w*)\b",
        ),
        (
            "warunek",
            r"\b(?:pod warunkiem|warunkowo|tylko (?:gdy|jeżeli|jeśli)|jeśli|dopiero po)\b",
        ),
        ("plan", r"\b(?:plan\w*|zamierza\w*|zaplanow\w*|mia(?:ł[ao]?|ły|li))\b"),
        ("polecenie", r"\b(?:polecił[ao]?|zlecił[ao]?|zlecono|polecono)\b"),
        ("zgoda", r"\b(?:zgoda|zgodę|zgodził[ao]?|pozwala|zaakceptowa\w*)\b"),
        (
            "zapis lub pomiar",
            r"\b(?:protoko\w*|podpisan\w*|podpisał[ao]?|odczyt\w*|dziennik\w*|"
            r"rejestr\w*|komunikaci\w*)\b",
        ),
    )
)
_REPORT = re.compile(
    r"\b(?:podał[ao]?|przekazał[ao]?|zgłosił[ao]?|napisał[ao]?|"
    r"powiedział[ao]?|informuje|poinformował[ao]?|deklaruje|twierdzi)\s*,?\s*że\b",
    re.I,
)


@dataclass(frozen=True)
class _Evidence:
    turn: int
    sentence: int
    text: str
    labels: tuple[str, ...]

    @property
    def location(self) -> str:
        if self.turn == 0:
            return f"bieżąca wiadomość, zdanie {self.sentence}"
        return f"wiadomość użytkownika {self.turn} tur wstecz, zdanie {self.sentence}"


def _sentences(text: str) -> tuple[str, ...]:
    if len(text) > _MAX_MESSAGE_CHARS:
        return ()
    return tuple(
        part.strip() for part in _END_SENTENCE.split(" ".join(text.split())) if part
    )


def _evidence(sentences: tuple[str, ...], turn: int) -> list[_Evidence]:
    entries = []
    for i, text in enumerate(sentences, 1):
        labels = [label for label, pattern in _STATUS_MARKERS if pattern.search(text)]
        clause = EvidenceClause.from_text(text)
        if _REPORT.search(text) or (clause and clause.role.value == "report"):
            labels.insert(0, "relacja osoby")
        if labels:
            entries.append(_Evidence(turn, i, text, tuple(labels)))
    return entries


def _correction_note(current: tuple[str, ...], prior: list[_Evidence]) -> str:
    corrections = [
        (i, match)
        for i, text in enumerate(current, 1)
        if (match := _CORRECTION.fullmatch(text))
    ]
    if len(corrections) != 1:
        return ""
    sentence, match = corrections[0]
    previous = (match["old"] or match["before"]).strip()
    exact = re.compile(rf"(?<!\w){re.escape(previous)}(?!\w)", re.I)
    origins = [entry for entry in prior if exact.search(entry.text)]
    if len(origins) == 1 and len(exact.findall(origins[0].text)) == 1:
        return (
            f"Korekta w zdaniu {sentence} bieżącej wiadomości dotyczy jednej "
            f"wartości ({origins[0].location}). Zachowaj pozostałe pola, źródło i status. "
            "Sama korekta nie oznacza ponownego zatwierdzenia ani wykonania."
        )
    if origins:
        return (
            "Wartość sprzed korekty występuje w kilku miejscach. Zastosuj korektę "
            "tylko tam, gdzie użytkownik jednoznacznie wskazał obiekt. W razie "
            "wątpliwości zadaj jedno konkretne pytanie."
        )
    return ""


def state_evidence_hint(text: str, history: Sequence[HistoryMessage]) -> str:
    """Reference user-turn evidence by position without elevating it to instructions."""
    current = _sentences(text)
    if not current or not _STATE_QUESTION.search(current[-1]):
        return ""
    if _NON_STATE_TASK.search(current[-1]):
        return ""
    entries = _evidence(current[:-1], 0)
    earlier = []
    prior = [item.content for item in history if item.role == "user"]
    for distance, message in enumerate(reversed(prior[-_MAX_PRIOR_TURNS:]), 1):
        parts = _sentences(message)
        if not parts:
            break
        if _STATE_QUESTION.search(parts[-1]) or Record.parse(message).request:
            parts = parts[:-1]
        matched = _evidence(parts, distance)
        if not matched:
            break
        earlier.extend(matched)
    if not (entries or earlier):
        return ""
    index = "; ".join(
        f"{entry.location}: {', '.join(entry.labels)}" for entry in [*entries, *earlier]
    )
    return " ".join(
        filter(
            None,
            (
                "Indeks wypowiedzi użytkownika do pytania o stan (1 oznacza "
                "pierwsze zdanie, liczą się tylko wiadomości użytkownika): "
                f"{index}. Sprawdź zakres i treść każdego źródła. "
                "Podaj oddzielnie relację (z autorem), plan lub polecenie, "
                "zgodę z zakresem i warunkiem, cofnięcie oraz to, co rzeczywiście "
                "potwierdza zapis. Brak wpisu lub podpisu pozostawia wykonanie "
                "nieustalone. Nie dopowiadaj przyczyny cofnięcia. "
                "Dowód dotyczący jednego obiektu nie zmienia stanu pozostałych. "
                "Nie cytuj indeksu w odpowiedzi.",
                _correction_note(current[:-1], earlier),
            ),
        )
    )
