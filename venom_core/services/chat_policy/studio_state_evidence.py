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
    r"(?:zmień|.{1,45}?\bsprostowa(?:ł|ła)) (?P<field>[^.!?]{1,40}?) z "
    r"(?P<before>[^.!?]{1,45}?) na (?P<after>[^.!?]{1,45}))$",
    re.I,
)
_STATUS_MARKERS = tuple(
    (label, re.compile(pattern, re.I))
    for label, pattern in (
        (
            "wycofanie",
            r"\b(?:cofn[ąę]ł[ao]?|cofnięto|wycof\w*|anulow\w*|odwoł\w*)\b",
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
                "Rozróżnij istotne relacje (z autorem), plany i polecenia, "
                "zgodę z zakresem i warunkiem, cofnięcie oraz to, co rzeczywiście "
                "potwierdza zapis. Brak wpisu lub podpisu pozostawia wykonanie "
                "nieustalone. Nie dopowiadaj przyczyny cofnięcia. "
                "Dowód dotyczący jednego obiektu nie zmienia stanu pozostałych. "
                "Wspomnij tylko rodzaje dowodów, które wystąpiły. Nie cytuj indeksu.",
                _correction_note(current[:-1], earlier),
            ),
        )
    )


_WORD = r"[^\W\d_]+"
_ACCEPTED_VERSION = re.compile(
    rf"(?:dane|treść|ustalenia|tę wersję) (?:zaakceptował[ao]?|zatwierdził[ao]?) {_WORD}",
    re.I,
)
_RECORDED_VERSION = re.compile(
    r"w (?:komunikacie|ogłoszeniu|wiadomości|formularzu) [^.!?]{0,80}?"
    r"(?:podano|zapisano|wpisano|wymieniono) (?P<fields>.+)",
    re.I,
)
_VERSION_REQUEST = re.compile(
    r"^(?:które|jakie) dane (?:są )?(?:teraz )?aktualne"
    r"(?P<publication> i czy potwierdzono publikację)?$",
    re.I,
)
_OBJECT_ID = r"[A-Z][0-9]{0,3}"
_ID = re.compile(rf"\b{_OBJECT_ID}\b")
_SCOPE_REQUEST = re.compile(
    rf"(?i:podaj osobno status|rozróżnij statusy|podaj stan osobno dla) "
    rf"(?P<first>{_OBJECT_ID}) (?i:i|oraz) (?P<second>{_OBJECT_ID})"
)
_SIGNED_RECORD = re.compile(
    rf"(?:{_WORD} podpisał[ao]?|podpisany (?:wpis|protokół) (?:podaje|potwierdza)): "
    r"(?:„[^”]+”|«[^»]+»)",
    re.I,
)
_NO_REASON = re.compile(r"\b(?:bez podania powodu|nie poda\w+ przyczyny)\b", re.I)


def _accepted_version_reply(
    facts: tuple[str, ...], current: tuple[str, ...]
) -> str | None:
    if len(facts) != 2 or len(current) != 2:
        return None
    origin, approval = facts
    record = _RECORDED_VERSION.fullmatch(origin)
    correction = _CORRECTION.fullmatch(current[0])
    request = _VERSION_REQUEST.fullmatch(current[1])
    if not (
        record and correction and request and _ACCEPTED_VERSION.fullmatch(approval)
    ):
        return None
    old = correction["old"] or correction["before"]
    new = correction["new"] or correction["after"]
    value = re.compile(rf"(?<![\w:]){re.escape(old.strip())}(?![\w:]|[.,]\d)", re.I)
    fields = record["fields"]
    if len(value.findall(fields)) != 1:
        return None
    if field := correction["field"]:
        field_word = field.casefold().split()[-1]
        match = value.search(fields)
        words = re.findall(_WORD, fields[: match.start()]) if match else []
        if (
            len(field_word) < 4
            or not words
            or not words[-1].casefold().startswith(field_word[:4])
        ):
            return None
    updated = value.sub(lambda _: new.strip(), fields, count=1)
    publication = " Brak potwierdzenia publikacji." if request["publication"] else ""
    return (
        f"Aktualne dane: {updated}. {approval} w poprzedniej wersji. "
        f"Brak potwierdzenia akceptacji zmiany.{publication}"
    )


def _scoped_record_reply(
    facts: tuple[str, ...], current: tuple[str, ...]
) -> str | None:
    if len(facts) != 2 or len(current) != 2:
        return None
    request = _SCOPE_REQUEST.fullmatch(current[-1])
    if not request or not _SIGNED_RECORD.fullmatch(current[0]):
        return None
    first, second = request["first"], request["second"]
    if first == second or any(_ID.findall(fact[1:]) != [first] for fact in facts):
        return None
    if _ID.findall(current[0]) != [second]:
        return None
    evidence = _evidence(facts, 1)
    if (
        len(evidence) != 2
        or "polecenie" not in evidence[0].labels
        or "brak dowodu lub danych" not in evidence[1].labels
    ):
        return None
    return f"{first}: {facts[0]}. {facts[1]}.\n{second}: {current[0]}."


def verified_state_reply(text: str, history: Sequence[HistoryMessage]) -> str | None:
    """Render uniquely bound versions and recorded facts without reinterpreting them."""
    current = _sentences(text)
    if not current or not _STATE_QUESTION.search(current[-1]):
        return None
    if _NON_STATE_TASK.search(current[-1]):
        return None
    record = Record.parse(text)
    if (
        len(record.facts) == 3
        and any(_NO_REASON.search(fact) for fact in record.facts)
        and {label for entry in _evidence(record.facts, 0) for label in entry.labels}
        >= {"plan", "wycofanie", "brak dowodu lub danych"}
        and re.fullmatch(
            r"jak opisać stan|jaki jest status|opisz stan", record.request, re.I
        )
    ):
        return ". ".join(record.facts) + "."
    previous = next(
        (item.content for item in reversed(history) if item.role == "user"), ""
    )
    facts = Record.parse(previous).facts
    return _accepted_version_reply(facts, current) or _scoped_record_reply(
        facts, current
    )
