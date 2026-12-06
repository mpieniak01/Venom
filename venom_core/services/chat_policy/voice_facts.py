"""Ground bounded Polish spoken turns in the facts present in the transcript."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

Event = Literal["wysłanie", "odbiór", "odczyt"]
SEND: Event = "wysłanie"
RECEIVE: Event = "odbiór"
READ: Event = "odczyt"
Status = Literal["confirmed", "unconfirmed", "did_not_happen"]
_EVENT_WORDS: dict[Event, re.Pattern[str]] = {
    SEND: re.compile(r"\b(?:wysła\w*|nadani\w*|nadan[oaey])\b", re.I),
    RECEIVE: re.compile(r"\b(?:odbiór\w*|odbior\w*|odebra\w*|otrzyma\w*)\b", re.I),
    READ: re.compile(r"\b(?:odczyt\w*|przeczyta\w*)\b", re.I),
}
_EARLIER_STAGE: dict[Event, tuple[Event, tuple[re.Pattern[str], ...], str]] = {
    RECEIVE: (
        SEND,
        tuple(
            re.compile(pattern, re.I)
            for pattern in (
                r"\bwysłał(?:a|o|am|em|eś|yśmy|yście)?\b",
                r"\bwysłały?(?:śmy|ście)?\b",
                r"\bwysłano\b",
                r"\bnadano\b",
            )
        ),
        "Wysłanie nastąpiło",
    ),
    READ: (
        RECEIVE,
        tuple(
            re.compile(pattern, re.I)
            for pattern in (
                r"\bodebrał(?:a|o|am|em|eś|yśmy|yście)?\b",
                r"\bodebrały?(?:śmy|ście)?\b",
                r"\bodebrano\b",
                r"\botrzymał(?:a|o|am|em|eś|yśmy|yście)?\b",
            )
        ),
        "Odbiór nastąpił",
    ),
}
_SPLIT_CLAUSES = re.compile(r";|,(?=\s*(?:a\b|tylko\b))|\b(?:ale|lecz)\b", re.I)
_EVENT_NAMES = {SEND: "wysłania", RECEIVE: "odbioru", READ: "odczytu"}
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
_PERSON_ENTRY = (
    r"(?:kogo|co\s+go) (?:(?:mam|mamy|powinienem|powinn(?:am|em|iśmy|a|y)) )?wpisać"
)
_NUMBER_ENTRY = r"którą liczbę (?:mam |mamy |należy )?(?:wpisać|podać|zapisać)"
_NUMBER_QUESTION = re.compile(_NUMBER_ENTRY, re.I)
_SUMMARY_REQUEST = r"(?:podaj|powiedz),? co wiadomo"
_SUMMARY_QUESTION = re.compile(_SUMMARY_REQUEST, re.I)
_COUNT = r"\d{1,12}(?: \d{3}){0,3}(?:[.,]\d{1,4})?"
_SCALE = r"tysiąc|tysiąca|tysiące|tysięcy|tys|milion|miliony|milionów"
_UNCERTAIN_COUNT = re.compile(
    rf"(?:nie wiem|nie mamy pewności|nie mam pewności),? czy (?:chodzi )?(?:o )?"
    rf"(?P<left>{_COUNT})(?: (?P<left_scale>{_SCALE}))?,? "
    rf"(?:czy|albo|lub) (?:o )?(?P<right>{_COUNT})(?: (?P<right_scale>{_SCALE}))?",
    re.I,
)
_SETTLED_COUNT = re.compile(
    rf"(?:ustalono|zatwierdzono) (?P<count>{_COUNT}(?: (?:{_SCALE}))?)",
    re.I,
)
_POSTED_QUERY = re.compile(
    rf"\b(?:{_PERSON_ENTRY}(?=[.!?]*$)|{_NUMBER_ENTRY}|{_SUMMARY_REQUEST}"
    r"|jaką datę (?:mam |mamy |należy )?(?:wpisać|podać|zapisać)"
    r"|(?:podasz|podaj|podaż) (?:(?:nowy |aktualny )?wymiar|jednostkę)"
    r"|powiedz,? jaki jest|co podam|co podasz)\b",
    re.I,
)
_NAME = r"[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż-]+"
_RECORDED_PERSON = re.compile(
    rf"(?:[Ww] rejestrze (?:jest|widnieje)|[Ww]pisano do rejestru:) "
    rf"(?P<person>{_NAME} {_NAME})(?:[.,]\s*|\s+)"
    rf"(?i:{_PERSON_ENTRY})[.!?]*"
)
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
_PERSON_ACTION = re.compile(
    rf"\b(?P<person>{_NAME})\s+(?:nie\s+)?(?:wysłał\w*|wysłała\w*|wysłali|wysłano|"
    r"nadał\w*|nadała\w*|odebrał\w*|odebrała\w*|odebrano|otrzymał\w*|otrzymała\w*)"
)
_PERSON_IN_QUESTION = re.compile(
    rf"\b(?:[Cc]zy\s+)?(?P<person>{_NAME})\s+(?:nie\s+)?(?:wysła|nada|odebra|otrzyma)"
)
_REPORTED_DISPATCH = re.compile(
    r"(?:(?:list|paczk[ęa]|przesyłk[ęa]|dokument|wiadomość) )?(?:wysłano|nadano)"
    rf"(?: (?:(?:w|we) )?(?:{_DATE.pattern}))?",
    re.I,
)
_REPORTED_RECEIPT_STATUS = re.compile(
    r"(?:odbiorc(?:a|zyni) (?:go |jej )?nie odebrał[ao]?|nie odebrano"
    r"|brak potwierdzenia odbioru|nie ma potwierdzenia odbioru)",
    re.I,
)
_MEASUREMENT = r"\d+(?:[.,]\d+)?\s*(?:mm|cm|km|m)"
_NEW_DIMENSION_QUESTION = re.compile(r"(?:podaj|podaż) (?:nowy|aktualny) wymiar", re.I)
_DIMENSION_REPLACEMENT = re.compile(
    rf"(?:najpierw|wcześniej) (?:wpisano|podano|zapisano) {_MEASUREMENT}"
    rf"[.;,]\s+(?:poprawiam|koryguję):? (?:na )?(?P<value>{_MEASUREMENT})",
    re.I,
)
_DIMENSION = re.compile(
    rf"\bwynosi (?P<value>{_MEASUREMENT})"
    r",? a nie (?P<old>\d+(?:[.,]\d+)?(?:\s*(?:mm|cm|km|m))?)"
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


@dataclass
class _EventState:
    status: Status | None = None
    date_missing: bool = False
    confirmation_date_missing: bool = False
    witness: str | None = None
    latest_scope: Event | None = None


def _event(text: str) -> Event | None:
    found = [event for event, pattern in _EVENT_WORDS.items() if pattern.search(text)]
    return found[0] if len(found) == 1 else None


def _statements(text: str) -> tuple[list[str], list[str]]:
    statements: list[str] = []
    questions: list[str] = []
    protected = re.sub(r"(?<=\d)\.(?=\d)", "<DECIMAL>", text)
    for part in re.findall(r"[^.!?]+[.!?]*", protected):
        part = part.replace("<DECIMAL>", ".")
        part = part.strip()
        if match := _POSTED_QUERY.search(part):
            prefix = part[: match.start()].strip(" ,")
            if prefix:
                statements.append(prefix)
            questions.append(part[match.start() :])
        elif part.endswith("?"):
            questions.append(part)
        elif part:
            statements.append(part)
    return statements, questions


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
        and re.search(r"\b(?:wymiar\w*|wartoś\w*|jednostk\w*|\d+)\b", facts, re.I)
    ):
        return "W jakiej jednostce mam podać tę wartość?"
    return None


def _count_value(raw: str, scale: str | None) -> Decimal:
    number = Decimal(raw.replace(" ", "").replace(",", "."))
    if scale:
        number *= 1_000_000 if scale.casefold().startswith("milion") else 1000
    return number


def _count_question(facts: str, question: str) -> str | None:
    if not _NUMBER_QUESTION.fullmatch(question.rstrip(" .!?")):
        return None
    statement = " ".join(facts.rstrip(" .!?").split())
    if settled := _SETTLED_COUNT.fullmatch(statement):
        return f"Ustalona liczba to {settled['count']}."
    alternatives = _UNCERTAIN_COUNT.fullmatch(statement)
    if alternatives is None:
        return None
    left = _count_value(alternatives["left"], alternatives["left_scale"])
    right = _count_value(alternatives["right"], alternatives["right_scale"])
    if left == right:
        return None
    return "Która liczba jest właściwa?"


def _resolve_event(statements: list[str], target: Event) -> EventFacts:
    state = _EventState()
    for statement in statements:
        if not _HYPOTHETICAL.search(statement):
            for clause in _SPLIT_CLAUSES.split(statement):
                _apply_event_clause(state, clause, target)
    return EventFacts(
        target,
        state.status,
        state.date_missing,
        state.confirmation_date_missing,
        state.witness,
    )


def _apply_event_clause(state: _EventState, clause: str, target: Event) -> None:
    scope = _event(clause)
    if scope is not None:
        state.latest_scope = scope
        if scope != target:
            return
    unavailable = bool(_MISSING.search(clause))
    confirmation_date = bool(_CONFIRMATION.search(clause)) or scope is None
    if scope == target and not unavailable and _DATE.search(clause):
        _clear_missing_date(state, confirmation_date)
    if _DATE_WORDS.search(clause):
        _mark_missing_date(state, scope, target, unavailable, confirmation_date)
        return
    if _clear_unconfirmed(state, clause, scope, target, unavailable):
        return
    if _mark_confirmed(state, clause, scope, target):
        return
    if scope == target and _NEGATIVE_ACTION.search(clause):
        state.status = "did_not_happen"
        state.witness = None


def _clear_missing_date(state: _EventState, confirmation_date: bool) -> None:
    if confirmation_date:
        state.confirmation_date_missing = False
    else:
        state.date_missing = False


def _mark_missing_date(
    state: _EventState,
    scope: Event | None,
    target: Event,
    unavailable: bool,
    confirmation_date: bool,
) -> None:
    follows_confirmation = state.latest_scope == target and state.status == "confirmed"
    if not unavailable or not (scope == target or follows_confirmation):
        return
    if confirmation_date:
        state.confirmation_date_missing = True
    else:
        state.date_missing = True


def _clear_unconfirmed(
    state: _EventState,
    clause: str,
    scope: Event | None,
    target: Event,
    unavailable: bool,
) -> bool:
    is_missing_confirmation = unavailable or _NEGATIVE_CONFIRMATION.search(clause)
    if not _CONFIRMATION.search(clause) or not is_missing_confirmation:
        return False
    if scope == target or _EVENT_WORDS[target].search(clause):
        state.status = "unconfirmed"
        state.witness = None
    return True


def _mark_confirmed(
    state: _EventState, clause: str, scope: Event | None, target: Event
) -> bool:
    scoped = scope == target
    short_answer = (
        scope is None
        and state.latest_scope in (None, target)
        and re.match(r"\s*tak\b", clause, re.I)
        and re.search(r"\b(?:go|ją|je) potwierdzi", clause)
    )
    if not _CONFIRMED.search(clause) or not (scoped or short_answer):
        return False
    state.status = "confirmed"
    state.latest_scope = target
    named = _NAMED_CONFIRMATION.search(clause)
    state.witness = f"{named['person']} {named['verb']}" if named else None
    return True


def _earlier_action(event: Event, statements: list[str]) -> str | None:
    if (previous := _EARLIER_STAGE.get(event)) is None:
        return None
    scope, action, text = previous
    for statement in reversed(statements):
        if _HYPOTHETICAL.search(statement):
            continue
        for clause in reversed(_SPLIT_CLAUSES.split(statement)):
            if _event(clause) == scope and any(
                pattern.search(clause) for pattern in action
            ):
                if _NEGATIVE_ACTION.search(clause) or _MISSING.search(clause):
                    return None
                return text
    return None


def _render_event(
    facts: EventFacts, question: str, statements: list[str]
) -> str | None:
    noun = _EVENT_NAMES[facts.event]
    if _DATE_WORDS.search(question):
        return _render_date_question(facts, question, statements, noun)
    if facts.status == "unconfirmed":
        return f"Brak potwierdzenia {noun}."
    if facts.status == "did_not_happen":
        negative = {
            SEND: "nie wysłano",
            RECEIVE: "nie odebrano",
            READ: "nie przeczytano",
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


def _render_date_question(
    facts: EventFacts, question: str, statements: list[str], noun: str
) -> str | None:
    confirmation = bool(_CONFIRMATION.search(question))
    missing = facts.confirmation_date_missing if confirmation else facts.date_missing
    if not missing:
        return None
    date_label = f"potwierdzenia {noun}" if confirmation else noun
    answer = f"Data {date_label} nie została podana."
    for statement in statements:
        other = _event(statement)
        if other is None or other == facts.event:
            continue
        if _MISSING.search(statement) or _HYPOTHETICAL.search(statement):
            continue
        dates = _DATE.findall(statement)
        if len(dates) == 1:
            answer += f" Wskazana data ({dates[0]}) dotyczy {_EVENT_NAMES[other]}."
            break
    if _ASK_ENTRY.search(question):
        answer += f" Jaka jest data {date_label}?"
    return answer


def _binary_confirmation(
    facts: EventFacts, question: str, statements: list[str]
) -> str | None:
    if (
        not re.match(r"czy\b", question, re.I)
        or not _CONFIRMATION.search(question)
        or _DATE_WORDS.search(question)
        or _MISSING.search(question)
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


_SCREEN_NOTICE = re.compile(
    r"(?:co (?:mam |mamy )?zrobić z|jak (?:zareagować na|obsłużyć))\s+"
    r"(?:(?:tym|ten) )?(?:komunikatem|komunikat|błędem|błąd)\s+"
    r"(?:na dole(?: ekranu)?|u dołu(?: ekranu)?|na ekranie)",
    re.I,
)
_VISUAL_READING = re.compile(
    r"(?:co (?:widzisz|jest|widać)|co (?:oznacza|znaczy) (?:ten )?komunikat|"
    r"(?:odczytaj|sprawdź) (?:(?:dolny|górny|ten) )?(?:komunikat|kod|napis))"
    r"\s+(?:na|z|ze)\s+(?:(?:tym|załączonym|dołączonym|tego) )?"
    r"(?:obrazie|zdjęciu|kadrze|ekranie|zrzucie(?: ekranu)?|obrazu|zdjęcia|kadru|zrzutu(?: ekranu)?)",
    re.I,
)


_PREVIOUS_VISUAL_TEXT = re.compile(
    r"\b(?:komunikat(?:u|owi|em|y|ów|om|ami|ach)?|komunikacie|błąd|błęd(?:u|owi|em|y|ów|om|ami|ach)|błędzie|"
    r"napis(?:u|owi|em|ie|y|ów|om|ami|ach)?|widnie(?:je|ją|niał[oa]?)|VEN-\d+)\b"
    r"|\b(?:na dole(?: ekranu)?|u dołu(?: ekranu)?|na ekranie)\b"
    r"(?:\s*:\s*\S|\s+(?:widzę|widać|jest)\b)",
    re.I,
)
_MISSING_IMAGE_REPLY = (
    "Prześlij proszę zdjęcie lub zrzut ekranu, żebym mógł odczytać komunikat."
)


def _asks_for_visual_reading(text: str) -> bool:
    sentence = text.strip().rstrip(".!?").strip()
    return bool(
        _SCREEN_NOTICE.fullmatch(sentence) or _VISUAL_READING.fullmatch(sentence)
    )


def missing_visual_input_reply(text: str, history: Iterable[str] = ()) -> str | None:
    """Ask for evidence for a spoken readout when history has no likely source text."""
    if not _asks_for_visual_reading(text):
        return None
    if any(
        _PREVIOUS_VISUAL_TEXT.search(turn)
        and turn != _MISSING_IMAGE_REPLY
        and not _asks_for_visual_reading(turn)
        for turn in history
    ):
        return None
    return _MISSING_IMAGE_REPLY


def spoken_fact_reply(text: str) -> str | None:
    """Return a brief, supported answer for explicit facts and unresolved fields."""
    if len(text) > 2000:
        return None
    if recorded := _RECORDED_PERSON.fullmatch(text.strip()):
        return f"W rejestrze widnieje {recorded['person']}."
    statements, questions = _statements(text)
    if not statements or len(questions) != 1:
        return None
    question = questions[0]
    request = question.rstrip(" .!?")
    if any(
        pattern.match(request) and not pattern.fullmatch(request)
        for pattern in (_NUMBER_QUESTION, _NEW_DIMENSION_QUESTION, _SUMMARY_QUESTION)
    ):
        # Leave unparsed context in the original turn for the model to interpret.
        return None
    return _reply_from_statements(statements, question, text)


def _reported_delivery_summary(statements: list[str], question: str) -> str | None:
    if len(statements) != 2 or not _SUMMARY_QUESTION.fullmatch(question.rstrip(" .!?")):
        return None
    dispatch, receipt = (sentence.rstrip(" .!?") for sentence in statements)
    if not (
        _REPORTED_DISPATCH.fullmatch(dispatch)
        and _REPORTED_RECEIPT_STATUS.fullmatch(receipt)
    ):
        return None
    return f"{dispatch}. {receipt[0].upper() + receipt[1:]}."


def _reply_from_statements(
    statements: list[str], question: str, text: str
) -> str | None:
    if summary := _reported_delivery_summary(statements, question):
        return summary
    event = _event(question)
    evidence = _resolve_event(statements, event) if event else None
    binary = _binary_confirmation(evidence, question, statements) if evidence else None
    if binary:
        return binary
    if evidence and evidence.status == "unconfirmed":
        return _render_event(evidence, question, statements)
    if _ONLY_POLARITY.search(text):
        return None
    facts = " ".join(statements)
    if not _actor_matches(facts, question):
        return None
    clarification = (
        _identity_question(facts, question)
        or _unit_question(facts, question)
        or _count_question(facts, question)
    )
    if clarification is not None:
        return clarification
    if evidence is not None:
        if _missing_month_question(facts, question):
            return "Którego miesiąca dotyczy termin?"
        return _render_event(evidence, question, statements)
    return _dimension_response(facts, question)


def _dimension_response(facts: str, question: str) -> str | None:
    if not re.search(r"\b(?:wymiar|prześwit)\b", question, re.I):
        return None
    if _NEW_DIMENSION_QUESTION.fullmatch(question.rstrip(" .!?")) and (
        replacement := _DIMENSION_REPLACEMENT.fullmatch(facts.rstrip(" .!?"))
    ):
        return f"Nowy wymiar to {replacement['value']}."
    dimension = _DIMENSION.search(facts)
    if not dimension or not _different_dimensions(dimension["value"], dimension["old"]):
        return None
    if _HYPOTHETICAL.search(facts):
        return None
    return (
        f"Prawidłowy wymiar to {dimension['value']}. "
        f"W opisie błędnie podano {dimension['old']}."
    )


def _actor_matches(facts: str, question: str) -> bool:
    actor = _PERSON_ACTION.search(facts)
    normalized_question = re.sub(r"^\s*czy\s+", "", question, flags=re.I)
    queried = _PERSON_IN_QUESTION.search(normalized_question)
    return (
        not actor
        or not queried
        or actor["person"].casefold() == queried["person"].casefold()
    )


def _different_dimensions(value: str, old: str) -> bool:
    parsed_value = _parse_dimension(value)
    parsed_old = _parse_dimension(old)
    if parsed_value is None or parsed_old is None:
        return value.split()[0] != old.split()[0]
    number_a, unit_a = parsed_value
    number_b, unit_b = parsed_old
    if unit_a is None or unit_b is None:
        return number_a != number_b
    factors = {
        "mm": Decimal(1),
        "cm": Decimal(10),
        "m": Decimal(1000),
        "km": Decimal(1_000_000),
    }
    return number_a * factors[unit_a] != number_b * factors[unit_b]


def _parse_dimension(text: str) -> tuple[Decimal, str | None] | None:
    value = text.strip().casefold()
    unit = next(
        (
            candidate
            for candidate in ("mm", "cm", "km", "m")
            if value.endswith(candidate)
        ),
        None,
    )
    number = value[: -len(unit)] if unit else value
    number = number.strip()
    if not number or number.count(",") + number.count(".") > 1:
        return None
    try:
        parsed = Decimal(number.replace(",", "."))
    except ArithmeticError:
        return None
    return parsed, unit


def _missing_month_question(facts: str, question: str) -> bool:
    return bool(
        _DATE_WORDS.search(question)
        and _MISSING.search(facts)
        and re.search(r"\bmiesiąc\b", facts, re.I)
    )
