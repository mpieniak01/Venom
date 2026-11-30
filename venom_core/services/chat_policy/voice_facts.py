"""Ground bounded Polish spoken turns in the facts present in the transcript."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

Event = Literal["wysłanie", "odbiór", "odczyt"]
Status = Literal["confirmed", "unconfirmed", "did_not_happen"]
_EVENT_WORDS: dict[Event, re.Pattern[str]] = {
    "wysłanie": re.compile(r"\b(?:wysła\w*|nadani\w*|nadan[oaey])\b", re.I),
    "odbiór": re.compile(r"\b(?:odbiór\w*|odbior\w*|odebra\w*|otrzyma\w*)\b", re.I),
    "odczyt": re.compile(r"\b(?:odczyt\w*|przeczyta\w*)\b", re.I),
}
_EARLIER_STAGE: dict[Event, tuple[Event, re.Pattern[str], str]] = {
    "odbiór": (
        "wysłanie",
        re.compile(
            r"\b(?:wysła(?:ł(?:[ao]|[ae][mś])?|li(?:śmy|ście)?|ły(?:śmy|ście)?|no)|nadano)\b",
            re.I,
        ),
        "Wysłanie nastąpiło",
    ),
    "odczyt": (
        "odbiór",
        re.compile(
            r"\b(?:odebra(?:ł(?:[ao]|[ae][mś])?|li(?:śmy|ście)?|ły(?:śmy|ście)?|no)|otrzymał(?:[ao]|[ae][mś])?)\b",
            re.I,
        ),
        "Odbiór nastąpił",
    ),
}
_SPLIT_CLAUSES = re.compile(r";|,(?=\s*(?:a\b|tylko\b))|\b(?:ale|lecz)\b", re.I)
_EVENT_NAMES = {"wysłanie": "wysłania", "odbiór": "odbioru", "odczyt": "odczytu"}
_DATE = re.compile(
    r"\b(?:[1-9]|[12][0-9]|3[01]) (?:stycznia|lutego|marca|kwietnia|maja|czerwca|"
    r"lipca|sierpnia|września|października|listopada|grudnia)\b"
    r"|\b(?:poniedziałek|wtorek|środę|czwartek|piątek|sobotę|niedzielę)\b",
    re.I,
)
_DATE_WORDS = re.compile(
    r"\b(?:dat[ayę]|dni[aeu]|kiedy|godzin\w*|termin\w*|miesiąc\w*)\b", re.I
)
_MISSING = re.compile(
    r"\b(?:brak\w*|nie\s+(?:ma|mam|mamy|podan\w*|zapisan\w*|zapisal\w*|"
    r"odnotowan\w*|wpisan\w*|wiem\w*|wiadomo|znam\w*|pamięta\w*|zaznaczy\w*|udokumentowan\w*)|"
    r"nikt nie|nieznan\w*|przepad\w*|zginę\w*|znikn\w*|pust\w*)\b",
    re.I,
)
_CONFIRMATION = re.compile(r"\b(?:potwierdz\w*|dowod\w*|dowód)\b", re.I)
_NEGATIVE_CONFIRMATION = re.compile(r"\bnie\s+potwierdz\w*\b", re.I)
_HYPOTHETICAL = re.compile(r"\b(?:jeśli|jeżeli|gdyby|o ile|być może|chyba)\b", re.I)
_NEGATIVE_ACTION = re.compile(
    r"\bnie\s+(?:wysła\w*|nadan\w*|odebra\w*|otrzyma\w*|odczyta\w*|przeczyta\w*)\b",
    re.I,
)
_CONFIRMED = re.compile(
    r"\b(?:potwierdzi(?:ł[ao]?|li|ły)|potwierdzono)\b|\b(?:mam|otrzyma\w*) potwierdzenie\b",
    re.I,
)
_NAMED_CONFIRMATION = re.compile(
    r"\b(?P<person>[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż-]+) (?:go |ją |je )?"
    r"(?P<verb>potwierdził[ao]?)\b"
)
_UNCERTAIN = re.compile(
    r"\b(?:nie (?:wiem|wiadomo|pamiętam|rozróżniam|słychać|jestem pewn\w*)|"
    r"chyba|sprzeczn\w*|nieczyteln\w*)\b",
    re.I,
)
_IDENTITY = re.compile(r"\b(?:nazwisk\w*|odbiorc\w*|kogo|któreg[oa])\b", re.I)
_UNIT = re.compile(
    r"\b(?:(?P<mm>mm|milimetr\w*)|(?P<cm>cm|centymetr\w*)"
    r"|(?P<km>km|kilometr\w*)|(?P<m>m|metr\w*))\b",
    re.I,
)
_UNIT_CHOICE = re.compile(r"\b(?:czy|albo|lub)\b", re.I)
_ASK_ENTRY = re.compile(r"\b(?:wpis\w*|poda\w*|zapis\w*|ustal\w*)\b", re.I)
_ONLY_POLARITY = re.compile(
    r"\btylko (?:tak (?:albo|lub) nie|nie (?:albo|lub) tak)\b", re.I
)
# ASR can garble the two labels in a formatting instruction. Recover an affirmative
# only for a separate, closed confirmation question with explicit positive evidence.
_AFFIRMATIVE_FORMAT = re.compile(
    r"(?:odpowiedz|odpowie\s+z|opowiedz|powiedz) tylko tak[ae]? (?:albo|lub) "
    r"[^\W\d_]{2,8}[.!]?",
    re.I,
)
_PERSON_ENTRY = r"(?:kogo|co\s+go) (?:mam|mamy|powinn(?:am|em|iśmy|a|y)) wpisać"
_POSTED_QUERY = re.compile(
    rf"\b(?:{_PERSON_ENTRY}|jaką datę (?:mam |mamy |należy )?(?:wpisać|podać|zapisać)"
    r"|(?:podasz|podaj|podaż) (?:wymiar|jednostkę)|powiedz,? jaki jest|co podam|co podasz)\b",
    re.I,
)
_NAME = r"[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż-]+"
_NAMES_IN_CONFLICT = re.compile(
    rf"\b{_NAME} {_NAME} (?:lub|albo|czy) {_NAME} {_NAME}\b"
)
_JOINED_NAMES = re.compile(
    r"\b(?P<given>[^\W\d_]{2,20})-[^\W\d_]{2,25} (?:albo|lub|czy) "
    r"(?P=given)-[^\W\d_]{2,25}\b",
    re.I,
)
_SPLIT_KOGO = re.compile(r"^co\s+go\b", re.I)
_NON_PERSON_FIELD = re.compile(r"\b(?:kod|numer|identyfikator|symbol)\w*\b", re.I)
_DIMENSION = re.compile(
    r"\bwynosi (?P<value>[0-9]+(?:[.,][0-9]+)?\s*(?:mm|cm|km|m))"
    r",? a nie (?P<old>[0-9]+(?:[.,][0-9]+)?(?:\s*(?:mm|cm|km|m))?)"
    r"(?=[.!?]|$)",
    re.I,
)


@dataclass(frozen=True)
class EventFacts:
    event: Event
    status: Status | None = None
    date_missing: bool = False
    confirmation_date_missing: bool = False
    witness: str | None = None


def _event(text: str) -> Event | None:
    found = [event for event, pattern in _EVENT_WORDS.items() if pattern.search(text)]
    return found[0] if len(found) == 1 else None


def _statements(text: str) -> tuple[list[str], str]:
    statements: list[str] = []
    question = ""
    for part in re.findall(r"[^.!?]+[.!?]*", text):
        part = part.strip()
        if match := _POSTED_QUERY.search(part):
            prefix = part[: match.start()].strip(" ,")
            if prefix:
                statements.append(prefix)
            question = part[match.start() :]
        elif part.endswith("?"):
            question = part
        elif part:
            statements.append(part)
    return statements, question


def _identity_question(facts: str, question: str) -> str | None:
    asks_person = _IDENTITY.search(question) or (
        _SPLIT_KOGO.search(question)
        and _JOINED_NAMES.search(facts)
        and not _NON_PERSON_FIELD.search(facts)
    )
    if asks_person and (
        _NAMES_IN_CONFLICT.search(facts)
        or (
            _UNCERTAIN.search(facts)
            and (_IDENTITY.search(facts) or _UNIT_CHOICE.search(facts))
        )
    ):
        return "Jak brzmi poprawne imię i nazwisko tej osoby?"
    return None


def _unit_question(facts: str, question: str) -> str | None:
    units = {match.lastgroup for match in _UNIT.finditer(facts)}
    if (
        _UNCERTAIN.search(facts)
        and _ASK_ENTRY.search(question)
        and (len(units) >= 2 or "jednostk" in facts.casefold())
        and re.search(r"\b(?:wymiar\w*|wartoś\w*|jednostk\w*|[0-9]+)\b", facts, re.I)
    ):
        return "W jakiej jednostce mam podać tę wartość?"
    return None


def _resolve_event(statements: list[str], target: Event) -> EventFacts:
    status: Status | None = None
    date_missing = False
    confirmation_date_missing = False
    witness = None
    latest_scope: Event | None = None
    for statement in statements:
        if _HYPOTHETICAL.search(statement):
            continue
        # A qualifier following a confirmed statement may refer back to that event.
        for clause in _SPLIT_CLAUSES.split(statement):
            scope = _event(clause)
            if scope is not None:
                latest_scope = scope
                if scope != target:
                    continue
            unavailable = bool(_MISSING.search(clause))
            confirmation_date = bool(_CONFIRMATION.search(clause)) or scope is None
            if scope == target and not unavailable and _DATE.search(clause):
                if confirmation_date:
                    confirmation_date_missing = False
                else:
                    date_missing = False
            if _DATE_WORDS.search(clause):
                if unavailable and (
                    scope == target
                    or (latest_scope == target and status == "confirmed")
                ):
                    if confirmation_date:
                        confirmation_date_missing = True
                    else:
                        date_missing = True
                continue
            if _CONFIRMATION.search(clause) and (
                unavailable or _NEGATIVE_CONFIRMATION.search(clause)
            ):
                if scope == target:
                    status = "unconfirmed"
                    witness = None
                continue
            if _CONFIRMED.search(clause) and (
                scope == target
                or (
                    scope is None
                    and latest_scope in (None, target)
                    and re.match(r"\s*tak\b", clause, re.I)
                    and re.search(r"\b(?:go|ją|je) potwierdzi", clause)
                )
            ):
                status = "confirmed"
                latest_scope = target
                named = _NAMED_CONFIRMATION.search(clause)
                witness = f"{named['person']} {named['verb']}" if named else None
                continue
            if scope == target and _NEGATIVE_ACTION.search(clause):
                status = "did_not_happen"
                witness = None
    return EventFacts(target, status, date_missing, confirmation_date_missing, witness)


def _earlier_action(event: Event, statements: list[str]) -> str | None:
    if (previous := _EARLIER_STAGE.get(event)) is None:
        return None
    scope, action, text = previous
    for statement in reversed(statements):
        if _HYPOTHETICAL.search(statement):
            continue
        for clause in reversed(_SPLIT_CLAUSES.split(statement)):
            if _event(clause) == scope and action.search(clause):
                if _NEGATIVE_ACTION.search(clause) or _MISSING.search(clause):
                    return None
                return text
    return None


def _render_event(
    facts: EventFacts, question: str, statements: list[str]
) -> str | None:
    noun = _EVENT_NAMES[facts.event]
    if _DATE_WORDS.search(question):
        confirmation = bool(_CONFIRMATION.search(question))
        if not (
            facts.confirmation_date_missing if confirmation else facts.date_missing
        ):
            return None
        date_label = f"potwierdzenia {noun}" if confirmation else noun
        answer = f"Data {date_label} nie została podana."
        for statement in statements:
            other = _event(statement)
            if (
                other is not None
                and other != facts.event
                and not _MISSING.search(statement)
                and not _HYPOTHETICAL.search(statement)
                and len(dates := _DATE.findall(statement)) == 1
            ):
                answer += f" Wskazana data ({dates[0]}) dotyczy {_EVENT_NAMES[other]}."
                break
        if _ASK_ENTRY.search(question):
            answer += f" Jaka jest data {date_label}?"
        return answer
    if facts.status == "unconfirmed":
        return f"Brak potwierdzenia {noun}."
    if facts.status == "did_not_happen":
        negative = {
            "wysłanie": "nie wysłano",
            "odbiór": "nie odebrano",
            "odczyt": "nie przeczytano",
        }[facts.event]
        before = _earlier_action(facts.event, statements)
        if before:
            return f"{before}, ale {negative}."
        return f"{negative.capitalize()}."
    if facts.status == "confirmed" and (
        facts.date_missing or facts.confirmation_date_missing
    ):
        confirmed = (
            f"{facts.witness} {facts.event}."
            if facts.witness
            else f"Potwierdzono {facts.event}."
        )
        dates = []
        if facts.date_missing:
            dates.append(f"Data {noun} jest nieznana.")
        if facts.confirmation_date_missing:
            dates.append("Data potwierdzenia jest nieznana.")
        return " ".join((confirmed, *dates))
    return None


def _binary_confirmation(
    facts: EventFacts, question: str, statements: list[str]
) -> str | None:
    if (
        not re.match(r"czy\b", question, re.I)
        or not _CONFIRMATION.search(question)
        or _DATE_WORDS.search(question)
    ):
        return None
    if named := _NAMED_CONFIRMATION.search(question.partition(" ")[2]):
        if not facts.witness or named["person"] != facts.witness.split()[0]:
            return None
    if facts.status == "confirmed" and any(
        _ONLY_POLARITY.search(statement) or _AFFIRMATIVE_FORMAT.fullmatch(statement)
        for statement in statements
    ):
        return "TAK"
    return None


def spoken_fact_reply(text: str) -> str | None:
    """Return a brief, supported answer for explicit facts and unresolved fields."""
    if len(text) > 2000:
        return None
    statements, question = _statements(text)
    if not question or not statements:
        return None
    event = _event(question)
    evidence = _resolve_event(statements, event) if event is not None else None
    if evidence and (binary := _binary_confirmation(evidence, question, statements)):
        return binary
    if _ONLY_POLARITY.search(text):
        return None
    facts = " ".join(statements)
    clarification = _identity_question(facts, question) or _unit_question(
        facts, question
    )
    if clarification is not None:
        return clarification
    if evidence is not None:
        if (
            _DATE_WORDS.search(question)
            and _MISSING.search(facts)
            and re.search(r"\bmiesiąc\b", facts, re.I)
        ):
            return "Którego miesiąca dotyczy termin?"
        return _render_event(evidence, question, statements)
    if re.search(r"\b(?:wymiar|prześwit)\b", question, re.I) and (
        dimension := _DIMENSION.search(facts)
    ):
        if dimension["value"].split()[0] != dimension["old"].split()[0]:
            return f"Prawidłowy wymiar to {dimension['value']}. W opisie błędnie podano {dimension['old']}."
    return None
