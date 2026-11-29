"""Resolve an explicit price or length revision from the preceding user facts."""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal

from venom_core.services.chat_policy.studio_calculation_plan import StudioCalculation

_NUMBER = r"[0-9]{1,7}(?:[.,][0-9]{1,4})?"
_MONEY = r"[0-9]{1,7}(?:[.,][0-9]{1,2})?"
_RATE = rf"(?P<rate>{_NUMBER}) ?(?:%|procent(?:a|ów)?)"
_PRICE = re.compile(
    rf"(?:oblicz|policz|podaj) (?:cenę|kwotę) (?P<base>{_MONEY}) zł po "
    rf"(?P<operation>rabacie|narzucie) {_RATE}[.?!]?",
    re.I,
)
_PRICE_CORRECTION = re.compile(
    rf"zamiast (?P<previous>rabatu|narzutu) (?P<verb>dolicz|odejmij|zastosuj|uwzględnij) "
    rf"(?P<operation>rabat|narzut) {_RATE} (?:do|od) (?:ceny|kwoty) wyjściowej"
    r"(?:[.!] (?:ile (?:zapłacę|to będzie)|podaj (?:cenę|kwotę)))?[.?!]?",
    re.I,
)
_LENGTH = rf"(?P<cut>{_NUMBER}) ?(?P<cut_unit>mm|cm|m)"
_ORIGINAL_CUT = re.compile(
    rf"(?:mam|mamy) (?P<base>{_NUMBER}) ?(?P<unit>mm|cm|m) "
    rf"[^\W\d_]+(?: i |[.!] )(?:odcinam|odcinamy|odcięto) {_LENGTH}[.!] "
    r"ile (?P<output>mm|cm|m) zost(?:aje|anie)[.?!]?",
    re.I,
)
_CUT_CORRECTION = re.compile(
    rf"(?:odcięto|odciąłem|odcięłam|odcinam) (?:jednak|teraz) {_LENGTH}"
    r"(?:[.!] (?:podaj (?:sam )?wynik w|ile) (?P<output>mm|cm|m)"
    r"(?: zost(?:aje|anie))?)?[.?!]?",
    re.I,
)
_MM = {"mm": 1, "cm": 10, "m": 1000}


def _number(text: str) -> str:
    return text.replace(",", ".")


def _money(result: str) -> str:
    amount = Decimal(_number(result.removesuffix(" zł")))
    rounded = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{format(rounded.normalize(), 'f').replace('.', ',')} zł"


def _price_plan(turns: Sequence[str]) -> StudioCalculation | None:
    current = _PRICE.fullmatch(turns[-1])
    if current:
        base, rate = current["base"], current["rate"]
        discount = current["operation"].casefold() == "rabacie"
    elif len(turns) >= 2 and (update := _PRICE_CORRECTION.fullmatch(turns[-1])):
        original = _PRICE.fullmatch(turns[-2])
        expected = (
            "rabacie" if update["previous"].casefold() == "rabatu" else "narzucie"
        )
        if original is None or original["operation"].casefold() != expected:
            return None
        base, rate = original["base"], update["rate"]
        discount = update["operation"].casefold() == "rabat"
        if update["verb"].casefold() == ("dolicz" if discount else "odejmij"):
            return None
    else:
        return None
    if discount and Decimal(_number(rate)) > 100:
        return None
    sign = "-" if discount else "+"
    return StudioCalculation(
        f"{_number(base)}*(1{sign}{_number(rate)}/100)", "zł", _money
    )


def _remaining_length(result: str) -> str:
    if result.startswith("-"):
        return "Odcięta długość przekracza długość początkową."
    return result


def _length_plan(turns: Sequence[str]) -> StudioCalculation | None:
    original = _ORIGINAL_CUT.fullmatch(turns[-1])
    update = _CUT_CORRECTION.fullmatch(turns[-1]) if not original else None
    if update and len(turns) >= 2:
        original = _ORIGINAL_CUT.fullmatch(turns[-2])
    if original is None:
        return None
    revision = update or original
    output = (revision["output"] or original["output"]).casefold()
    base_units = _MM[original["unit"].casefold()]
    cut_units = _MM[revision["cut_unit"].casefold()]
    base, cut = _number(original["base"]), _number(revision["cut"])
    expression = f"({base}*{base_units}-{cut}*{cut_units})/{_MM[output]}"
    return StudioCalculation(expression, output, _remaining_length)


_TICKET_PRICES = re.compile(
    rf"(?:karta opłat: )?(?:bilet )?normalny (?P<normal>{_MONEY}) zł, "
    rf"(?:bilet )?ulgowy (?P<discount>{_MONEY}) zł[.!] "
    r"(?:ile (?:zapłacę|zapłacimy) za|policz) (?P<a>[0-9]{1,5}) normalne "
    r"(?:i|oraz) (?P<b>[0-9]{1,5}) ulgowe[.?!]?",
    re.I,
)
_TICKET_TRANSFER = re.compile(
    r"jedna osoba (?:zamiast (?P<from>normalnego|ulgowego) (?:bierze|wybiera) "
    r"(?P<to>normalny|ulgowy)|z (?:biletu )?(?P<source>normalnego|ulgowego|normalnym|ulgowym) "
    r"(?:biletem )?przechodzi na "
    r"(?P<target>normalny|ulgowy))[.!] "
    r"(?:jaki jest (?:nowy )?łączny koszt|ile (?:razem|zapłacimy|dla wszystkich))[.?!]?",
    re.I,
)


def _ticket_plan(turns: Sequence[str]) -> StudioCalculation | None:
    original = _TICKET_PRICES.fullmatch(turns[-1])
    transfer = _TICKET_TRANSFER.fullmatch(turns[-1]) if original is None else None
    if transfer and len(turns) >= 2:
        original = _TICKET_PRICES.fullmatch(turns[-2])
    if original is None:
        return None
    normal, discount = int(original["a"]), int(original["b"])
    if transfer:
        before = (transfer["from"] or transfer["source"]).casefold()
        after = (transfer["to"] or transfer["target"]).casefold()
        normal_before = before.startswith("normaln")
        if normal_before == (after == "normalny"):
            return None
        change = -1 if normal_before else 1
        normal, discount = normal + change, discount - change
        if min(normal, discount) < 0:
            return None
    rates = _number(original["normal"]), _number(original["discount"])
    return StudioCalculation(f"{normal}*{rates[0]}+{discount}*{rates[1]}", "zł", _money)


def plan_studio_arithmetic(turns: Sequence[str]) -> StudioCalculation | None:
    """Send bounded arithmetic to the same executor used by Studio."""
    return _price_plan(turns) or _length_plan(turns) or _ticket_plan(turns)
