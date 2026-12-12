"""Plan bounded item discounts and session durations from consecutive turns."""

import re
from collections.abc import Sequence
from decimal import Decimal

from venom_core.contracts.chat import HistoryMessage
from venom_core.services.chat_policy.studio_bill import COUNT_WORDS, QUANTITY
from venom_core.services.chat_policy.studio_calculation_plan import StudioCalculation

_PRICE = r"[0-9]{1,6}(?:[.,][0-9]{1,2})?"
_MINUTES = r"minut(?:a|ę|y)?"
_START = r"(?:kalkulator|rachunek): "
_TICKETS = re.compile(
    rf"{_START}(?P<total>{QUANTITY}) bilet(?:ów|y) po (?P<price>{_PRICE}) zł, "
    rf"(?P<count>{QUANTITY}) z nich (?:ma|mają) zniżkę po (?P<discount>{_PRICE}) zł"
    r"(?:[.!?] jaki koszt razem)?"
)
_TICKET_UPDATE = re.compile(
    rf"zmieniam (?:tylko )?liczbę biletów z ulgą na (?P<count>{QUANTITY})"
    rf"[.!] biletów w sumie nadal (?P<total>{QUANTITY})"
)
_TIME = re.compile(
    rf"{_START}(?:mam )?(?P<blocks>{QUANTITY}) (?:próby|prób|sesje|sesji|odcinki|odcinków) po "
    rf"(?P<duration>{QUANTITY}) {_MINUTES} i (?P<breaks>{QUANTITY}) "
    rf"(?:przerw(?:ę|y)?|pauz(?:ę|y)?) po (?P<break_duration>{QUANTITY}) {_MINUTES}"
    r"(?:[.!?] ile to razem)?"
)
_TIME_UPDATE = re.compile(
    rf"wydłużam (?:tylko )?(?P<position>pierwszą|drugą|trzecią|ostatnią) (?:przerwę|pauzę) o "
    rf"(?P<extra>{QUANTITY}) {_MINUTES}"
)
_TIME_LIMIT = re.compile(
    rf"ile (?:zostanie|pozostaje) do (?P<limit>{QUANTITY}) {_MINUTES}"
)
_FINAL = "daj wynik w jednym zdaniu"


def _count(value: str) -> int:
    return int(COUNT_WORDS.get(value, value))


def _ticket_plan(
    start: re.Match[str], turns: Sequence[str]
) -> StudioCalculation | None:
    total = _count(start["total"])
    count = _count(start["count"])
    for turn in turns:
        if turn == _FINAL:
            continue
        update = _TICKET_UPDATE.fullmatch(turn)
        if update is None or total != _count(update["total"]):
            return None
        count = _count(update["count"])
    price, discount = (start[key].replace(",", ".") for key in ("price", "discount"))
    if count > total or Decimal(discount) > Decimal(price):
        return None
    return StudioCalculation(
        f"{total}*{price}-{count}*{discount}", "zł", lambda value: value
    )


def _time_plan(start: re.Match[str], turns: Sequence[str]) -> StudioCalculation | None:
    breaks = _count(start["breaks"])
    expression = (
        f"{_count(start['blocks'])}*{_count(start['duration'])}"
        f"+{breaks}*{_count(start['break_duration'])}"
    )
    positions = {"pierwszą": 1, "drugą": 2, "trzecią": 3, "ostatnią": breaks}
    limit = None
    for turn in turns:
        update = _TIME_UPDATE.fullmatch(turn)
        if update and positions[update["position"]] <= breaks:
            expression += f"+{_count(update['extra'])}"
            limit = None
        elif final := _TIME_LIMIT.fullmatch(turn):
            limit = _count(final["limit"])
        else:
            return None
    if limit is not None:
        expression = f"{limit}-({expression})"
    return StudioCalculation(expression, "min", lambda value: value)


def plan_counted_calculation(
    message: str, history: Sequence[HistoryMessage]
) -> StudioCalculation | None:
    """Resolve only complete explicit calculator tasks, never assistant figures."""
    users = [turn.content for turn in history if turn.role == "user"][-5:]
    turns = [" ".join(text.lower().split()).rstrip(".!?") for text in (*users, message)]
    for index in range(len(turns) - 1, -1, -1):
        turn = turns[index]
        if start := _TICKETS.fullmatch(turn):
            return _ticket_plan(start, turns[index + 1 :])
        if start := _TIME.fullmatch(turn):
            return _time_plan(start, turns[index + 1 :])
        if turn.startswith(("kalkulator:", "rachunek:")):
            return None
    return None
