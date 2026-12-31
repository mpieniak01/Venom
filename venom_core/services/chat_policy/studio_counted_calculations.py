"""Plan bounded item discounts and session durations from consecutive turns."""

import re
from collections.abc import Callable, Sequence
from decimal import Decimal

from venom_core.contracts.chat import HistoryMessage
from venom_core.services.chat_policy.studio_bill import (
    COUNT_WORDS,
    QUANTITY,
    same_bill_item,
)
from venom_core.services.chat_policy.studio_calculation_plan import StudioCalculation

_PRICE = r"[0-9]{1,6}(?:[.,][0-9]{1,2})?"
_MINUTES = r"minut(?:a|ę|y)?"
_START = r"(?:kalkulator|rachunek): "
_ITEM = r"[a-ząćęłńóśźż]+(?:-[a-ząćęłńóśźż]+)?"
_LABEL = rf"{_ITEM}(?: {_ITEM}){{0,4}}?"
_TOTAL_COST = r"(?:jaki (?:jest )?koszt(?: (?:razem|po (?:zniżkach|rabacie)))?|ile (?:zapłacę|to kosztuje))"
_DISCOUNT = re.compile(
    rf"{_START}(?P<total>{QUANTITY}) (?P<item>{_LABEL}) po (?P<price>{_PRICE}) zł[,;] "
    rf"(?P<count>{QUANTITY}) z nich (?:ma(?:ją)? (?:zniżkę|rabat)|ze zniżką|z rabatem)"
    rf" (?P<basis>po |o |w wysokości )?(?P<discount>{_PRICE}) zł"
    rf"(?P<group> (?:łącznie|razem))?"
    rf"(?:[.!?] {_TOTAL_COST})?"
)
_GROUP_DISCOUNT = re.compile(
    r"(?:łącznie|razem)(?: dla (?:(?P<both>obu|obydwu)|wszystkich)(?: sztuk)?)?"
)
_ITEM_DISCOUNT = re.compile(
    r"(?:na sztukę|na każdą sztukę|dla każdej sztuki)(?: osobno)?"
)
_DISCOUNT_COUNT = re.compile(
    rf"zmieniam (?:tylko )?liczbę (?P<item>{_LABEL}) (?:z ulgą|ze zniżką|z rabatem) na (?P<count>{QUANTITY})"
    rf"[.!] (?P=item) w sumie nadal (?P<total>{QUANTITY})"
)
_DISCOUNT_REAPPLY = re.compile(
    rf"(?:zniżka|rabat) (?:nadal |wciąż )?wynosi (?P<discount>{_PRICE}) zł[,;] "
    rf"(?:ale )?dotyczy (?:już |teraz )?(?P<count>{QUANTITY}) (?P<item>{_LABEL}) z (?P<total>{QUANTITY})"
    rf"(?:[.!?] {_TOTAL_COST})?"
)
_MONEY_WORD_REQUEST = re.compile(
    r"(?:podaj|zapisz|wyraź) słownie (?:sumę|kwotę|należność|wynik|(?:końcową|ostateczną) kwotę)"
    r"(?: (?:razem )?z walutą| w złotych)?"
)
_TIME = re.compile(
    rf"{_START}(?:mam )?(?P<blocks>{QUANTITY}) [a-ząćęłńóśźż]+ po "
    rf"(?P<duration>{QUANTITY}) {_MINUTES} i (?P<breaks>{QUANTITY}) "
    rf"(?:przerw(?:ę|y)?|pauz(?:ę|y)?) po (?P<break_duration>{QUANTITY}) {_MINUTES}"
    r"(?:[.!?] ile (?:to razem|łącznie|razem))?"
)
_TIME_UPDATE = re.compile(
    rf"wydłużam (?:tylko )?(?P<position>pierwszą|drugą|trzecią|ostatnią) (?:przerwę|pauzę) o "
    rf"(?P<extra>{QUANTITY}) {_MINUTES}"
    r"(?:[.!?] ile (?:to razem|łącznie|razem))?"
)
_TIME_LIMIT = re.compile(
    rf"ile (?:zostanie|pozostaje|(?:jeszcze )?brakuje) do (?P<limit>{QUANTITY}) {_MINUTES}"
)
_MEASURE = (
    rf"(?P<value>{QUANTITY}) (?P<unit>{_MINUTES}|sekund(?:a|ę|y)?|godzin(?:a|ę|y)?)"
)
_STEP = re.compile(
    rf"(?P<name>{_LABEL}) (?:trwa|potrwa|zajmuje|zajmie|kolejne) {_MEASURE}"
)
_STEP_LIST = re.compile(
    rf"{_START}(?P<steps>.+)[.!?] (?:ile (?:minut|czasu) (?:razem|łącznie)|"
    r"oblicz łączny czas|jaki (?:jest )?łączny czas)"
)
_STEP_REVISION = re.compile(
    r"(?:teraz |tym razem |po zmianie |po korekcie )?(?P<step>[^.?!]+)"
    r"[.!?] (?:ile (?:minut|czasu) (?:teraz|razem|łącznie)|"
    r"(?:oblicz|podaj) (?:nowy|łączny|całkowity) czas(?: razem z (?P<companion>[^.!?]+))?)"
)
_REMAINING_TIME = re.compile(
    rf"ile (?:minut )?(?:zostanie|pozostaje)(?: mi| nam)?(?: wtedy)? "
    rf"(?:do|z(?: (?:zaplanowanych|dostępnych|przewidzianych))?) (?P<limit>{QUANTITY}) {_MINUTES}"
)
_STEP_BREAK = re.compile(r"[,;] (?:a )?| i (?=[a-ząćęłńóśźż])")
_UNBOUND = re.compile(r"\b(?:nie|bez|może|chyba|około|albo|lub|zamiast|jeśli)\b")
_PRESERVE_UNITS = {"minut": 60, "sekund": 1, "godzin": 3600}

_FINAL = "daj wynik w jednym zdaniu"


def _count(value: str) -> int:
    return int(COUNT_WORDS.get(value, value))


def _price(value: str) -> Decimal:
    return Decimal(value.replace(",", "."))


def _discount_revision(
    turn: str, item: str, total: int, price: Decimal, discount: Decimal, *, group: bool
) -> tuple[int, Decimal] | None:
    update = _DISCOUNT_COUNT.fullmatch(turn) or _DISCOUNT_REAPPLY.fullmatch(turn)
    if (
        update is None
        or total != _count(update["total"])
        or not same_bill_item(item, update["item"])
    ):
        return None
    if "discount" in update.groupdict():
        discount = _price(update["discount"])
    count = _count(update["count"])
    maximum = price * count if group else price
    return None if count > total or discount > maximum else (count, discount)


def _explicit_discount_basis(match: re.Match[str]) -> bool:
    return bool(match["group"]) != (match["basis"] == "po ")


def ambiguous_discount_basis(message: str) -> bool:
    normalized = " ".join(message.lower().split()).rstrip(".!?")
    match = _DISCOUNT.fullmatch(normalized)
    return match is not None and not _explicit_discount_basis(match)


def _confirmed_discount_basis(
    start: re.Match[str], turns: Sequence[str]
) -> tuple[bool, Sequence[str]] | None:
    if _explicit_discount_basis(start):
        return bool(start["group"]), turns
    if not turns:
        return None
    if group := _GROUP_DISCOUNT.fullmatch(turns[0]):
        if group["both"] and _count(start["count"]) != 2:
            return None
        return True, turns[1:]
    if _ITEM_DISCOUNT.fullmatch(turns[0]):
        return False, turns[1:]
    return None


def _discount_plan(
    start: re.Match[str], turns: Sequence[str]
) -> StudioCalculation | None:
    total = _count(start["total"])
    count = _count(start["count"])
    price, discount = _price(start["price"]), _price(start["discount"])
    basis = _confirmed_discount_basis(start, turns)
    if basis is None:
        return None
    group, turns = basis
    if (
        count > total
        or discount > (price * count if group else price)
        or _UNBOUND.search(start["item"])
    ):
        return None
    render: Callable[[str], str] = str
    for turn in turns:
        if _MONEY_WORD_REQUEST.fullmatch(turn):
            render = words_for_pln
            continue
        if turn == _FINAL:
            render = str
            continue
        revised = _discount_revision(
            turn, start["item"], total, price, discount, group=group
        )
        if revised is None:
            return None
        count, discount = revised
        render = str
    deduction = f"{discount:f}" if group else f"{count}*{discount:f}"
    return StudioCalculation(f"{total}*{price:f}-{deduction}", "zł", render)


def _seconds(step: re.Match[str]) -> int:
    unit = next(key for key in _PRESERVE_UNITS if step["unit"].startswith(key))
    return _count(step["value"]) * _PRESERVE_UNITS[unit]


def _same_label(label: str, inflected: str) -> bool:
    # Preserve the named scope when common case endings change.
    head = label.split(maxsplit=1)[0]
    return inflected in {label, head, head + "em", head + "iem", head + "ą"}


def _initial_steps(text: str) -> dict[str, int] | None:
    segments = _STEP_BREAK.split(text)
    if not 2 <= len(segments) <= 8 or _UNBOUND.search(text):
        return None
    steps: dict[str, int] = {}
    for part in segments:
        step = _STEP.fullmatch(part)
        if step is None or step["name"] in steps:
            return None
        steps[step["name"]] = _seconds(step)

    return steps


def _revise_named_step(turn: str, steps: dict[str, int]) -> bool:
    revision = _STEP_REVISION.fullmatch(turn)
    if revision is None or _UNBOUND.search(turn):
        return False
    step = _STEP.fullmatch(revision["step"])
    if step is None:
        return False
    name = step["name"]
    matching = [key for key in steps if key == name or key.startswith(name + " ")]
    if len(matching) != 1:
        return False
    key = matching[0]
    if companion := revision["companion"]:
        if len(steps) != 2 or not any(
            other != key and _same_label(other, companion) for other in steps
        ):
            return False
    steps[key] = _seconds(step)
    return True


def _named_step_plan(
    start: re.Match[str], turns: Sequence[str]
) -> StudioCalculation | None:
    steps = _initial_steps(start["steps"])
    if steps is None:
        return None
    limit = None
    for turn in turns:
        if remaining := _REMAINING_TIME.fullmatch(turn):
            limit = _count(remaining["limit"])
            continue
        if not _revise_named_step(turn, steps):
            return None
        limit = None

    sum_seconds = "+".join(str(value) for value in steps.values())
    expression = f"({sum_seconds})/60"
    if limit is not None:
        expression = f"{limit}-{expression}"
    return StudioCalculation(expression, "min", str)


_ONES = (
    "",
    "jeden",
    "dwa",
    "trzy",
    "cztery",
    "pięć",
    "sześć",
    "siedem",
    "osiem",
    "dziewięć",
    "dziesięć",
    "jedenaście",
    "dwanaście",
    "trzynaście",
    "czternaście",
    "piętnaście",
    "szesnaście",
    "siedemnaście",
    "osiemnaście",
    "dziewiętnaście",
)
_TENS = (
    "",
    "",
    "dwadzieścia",
    "trzydzieści",
    "czterdzieści",
    "pięćdziesiąt",
    "sześćdziesiąt",
    "siedemdziesiąt",
    "osiemdziesiąt",
    "dziewięćdziesiąt",
)
_HUNDREDS = (
    "",
    "sto",
    "dwieście",
    "trzysta",
    "czterysta",
    "pięćset",
    "sześćset",
    "siedemset",
    "osiemset",
    "dziewięćset",
)
_SCALES = (
    ("", "", ""),
    ("tysiąc", "tysiące", "tysięcy"),
    ("milion", "miliony", "milionów"),
    ("miliard", "miliardy", "miliardów"),
    ("bilion", "biliony", "bilionów"),
)


def _polish_form(value: int) -> int:
    if value == 1:
        return 0
    return 1 if 2 <= value % 10 <= 4 and not 12 <= value % 100 <= 14 else 2


def _integer_in_polish(value: int) -> str:
    if not value:
        return "zero"
    groups = []
    for scale, names in enumerate(_SCALES):
        value, group = divmod(value, 1000)
        if not group:
            continue
        hundreds, remainder = divmod(group, 100)
        tens, ones = divmod(remainder, 10)
        ending = names[_polish_form(group)]
        words: tuple[str, ...]
        if scale and group == 1:
            words = (ending,)
        elif remainder < 20:
            words = (_HUNDREDS[hundreds], _ONES[remainder], ending)
        else:
            words = (_HUNDREDS[hundreds], _TENS[tens], _ONES[ones], ending)
        groups.append(" ".join(filter(None, words)))
    return " ".join(reversed(groups))


def words_for_pln(text: str) -> str:
    amount = _price(text.removesuffix(" zł"))
    whole = int(amount)
    cents = int((amount - whole) * 100)
    units = ("złoty", "złote", "złotych")
    coins = ("grosz", "grosze", "groszy")
    words = f"{_integer_in_polish(whole)} {units[_polish_form(whole)]}"
    if cents:
        words += f" i {_integer_in_polish(cents)} {coins[_polish_form(cents)]}"
    return words[0].upper() + words[1:] + "."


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
        if start := _DISCOUNT.fullmatch(turn):
            return _discount_plan(start, turns[index + 1 :])
        if start := _TIME.fullmatch(turn):
            return _time_plan(start, turns[index + 1 :])
        if start := _STEP_LIST.fullmatch(turn):
            return _named_step_plan(start, turns[index + 1 :])
        if turn.startswith(("kalkulator:", "rachunek:")):
            return None
    return None
