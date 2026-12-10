"""Keep a requested call pending until the user confirms it happened."""

from __future__ import annotations

import re
from collections.abc import Sequence

from venom_core.contracts.chat import HistoryMessage

_REQUEST = re.compile(
    r"(?:napisz|ułóż|przygotuj) (?:(?:krótką|uprzejmą|gotową|gotowy|krótki) ){0,3}"
    r"(?:prośbę|wiadomość(?: z prośbą)?|sms) o "
    r"(?P<body>(?:odbiór|odebranie|dostarczenie) [^.!?;\n]{6,160}?),? "
    r"(?P<condition>po (?:wcześniejszym|uprzednim) telefonie|"
    r"po (?:wcześniejszej|uprzedniej) rozmowie telefonicznej)[.]?",
    re.I,
)
_DAYS = (
    ("poniedziałek", "poniedziałku", "w poniedziałek"),
    ("wtorek", "wtorku", "we wtorek"),
    ("środa", "środy", "w środę"),
    ("czwartek", "czwartku", "w czwartek"),
    ("piątek", "piątku", "w piątek"),
    ("sobota", "soboty", "w sobotę"),
    ("niedziela", "niedzieli", "w niedzielę"),
)
_DAY_CHANGE = re.compile(
    r"jednak (?P<new>[^\W\d_]+) zamiast (?P<old>[^\W\d_]+)[.] "
    r"(?:reszta bez zmian|zachowaj godzinę, (?:pokój|miejsce) i warunek telefonu)[.]?",
    re.I,
)
_CALL_UPDATE = re.compile(
    r"(?:odbiorca|odbiorczyni|osoba) "
    r"(?P<status>już |jeszcze nie )?zadzwonił[ao]?(?P<unrelated> w innej sprawie)?[.] "
    r"(?:(?:napisz|podaj) (?:tylko |sam )?(?:gotowy )?sms)"
    r"(?: bez ponawiania prośby o telefon)?[.]?",
    re.I,
)


def _revised_day(body: str, correction: re.Match[str]) -> str | None:
    by_day = {day: phrase for day, _, phrase in _DAYS}
    by_previous = {previous: phrase for _, previous, phrase in _DAYS}
    old = by_previous.get(correction["old"].casefold())
    new = by_day.get(correction["new"].casefold())
    if old is None or new is None:
        return None
    day_slots = re.compile(
        r"(?<!\w)(?:" + "|".join(phrase for _, _, phrase in _DAYS) + r")(?!\w)",
        re.I,
    )
    slots = list(day_slots.finditer(body))
    if len(slots) != 1 or slots[0][0].casefold() != old:
        return None
    return day_slots.sub(new, body, count=1)


def _find_phone_request(turns: Sequence[str]) -> tuple[int, re.Match[str]] | None:
    for index in range(len(turns) - 1, -1, -1):
        if request := _REQUEST.fullmatch(turns[index].strip()):
            return index, request
    return None


def phone_prerequisite_reply(
    text: str, history: Sequence[HistoryMessage]
) -> str | None:
    """Draft from a user-stated pickup or delivery and explicit follow-ups."""
    users = [message.content for message in history if message.role == "user"]
    turns = [*users[-4:], text]
    opening = _find_phone_request(turns)
    if opening is None:
        return None
    index, request = opening

    body = request["body"]
    pending = True
    for raw_turn in turns[index + 1 :]:
        turn = raw_turn.strip()
        if correction := _DAY_CHANGE.fullmatch(turn):
            revised = _revised_day(body, correction)
            if revised is None:
                return None
            body = revised
        elif call := _CALL_UPDATE.fullmatch(turn):
            if call["unrelated"]:
                continue
            pending = (call["status"] or "").casefold() == "jeszcze nie "
        else:
            return None
    suffix = f", {request['condition']}" if pending else ""
    return f"Proszę o {body}{suffix}."
