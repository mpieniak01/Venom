"""Bind explicit arithmetic and corrections to the preceding user facts."""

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
_ASK_PRICE = r"(?:jaka jest (?:teraz )?(?:cena|kwota)|ile (?:teraz )?zapłacę)"
_PRICE_FACTS = re.compile(
    rf"(?:[^\W\d_]+ ){{1,6}}kosztuje (?P<base>{_MONEY}) zł[.!] "
    rf"(?:(?!nie\b)[^\W\d_]+ )?(?P<action>dolicza|odejmuje) {_RATE} od (?:tej|podanej) ceny[.!] "
    rf"{_ASK_PRICE}(?: po (?P<operation>rabacie|narzucie))?[.?!]?",
    re.I,
)
_PRICE_REPLACEMENT = re.compile(
    rf"(?P<previous>rabat|narzut) (?:zastąpił (?P<replacement>rabat|narzut)|"
    rf"zastąpiono (?P<instrumental>rabatem|narzutem)) {_RATE} "
    rf"od wyjściow(?:ych|ej (?:ceny|kwoty)) (?P<base>{_MONEY}) zł[.!] "
    rf"{_ASK_PRICE}[.?!]?",
    re.I,
)
_PRICE_CORRECTION = re.compile(
    rf"zamiast (?P<previous>rabatu|narzutu) (?P<verb>dolicz|odejmij|zastosuj|uwzględnij) "
    rf"(?P<operation>rabat|narzut) {_RATE} (?:do|od) (?:ceny|kwoty) wyjściowej"
    r"(?:[.!] (?:ile (?:zapłacę|to będzie)|podaj (?:cenę|kwotę)))?[.?!]?",
    re.I,
)
_PRICE_OFFER = re.compile(
    rf"cena (?:katalogowa|wyjściowa|bazowa)(?: [^\W\d_]+){{0,6}} to (?P<base>{_MONEY}) zł[.!] "
    rf"ile kosztuje po (?P<operation>obniżce|rabacie|podwyżce|narzucie) {_RATE} od "
    r"(?:tej|podanej) ceny[.?!]?",
    re.I,
)
_PRICE_RESET = re.compile(
    r"(?P<previous>obniżk[aę]|rabat|podwyżk[aę]|narzut) "
    r"(?:zostaje wycofan[ay]|wycofano)[.!] zamiast (?:niej|niego) "
    rf"(?P<operation>dolicza|odejmuje) się {_RATE} od (?P<base>{_MONEY}) zł[.!] "
    r"(?:podaj (?:nową kwotę|nowy koszt)|ile (?:to kosztuje|zapłacę))[.?!]?",
    re.I,
)
_DISCOUNTS = {"obniżce", "rabacie", "obniżka", "obniżkę", "rabat"}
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


def _given_price(text: str) -> tuple[str, str, bool] | None:
    if direct := _PRICE.fullmatch(text) or _PRICE_OFFER.fullmatch(text):
        return (
            direct["base"],
            direct["rate"],
            direct["operation"].casefold() in _DISCOUNTS,
        )
    facts = _PRICE_FACTS.fullmatch(text)
    if facts is None:
        return None
    discount = facts["action"].casefold() == "odejmuje"
    if facts["operation"] and (facts["operation"].casefold() == "rabacie") != discount:
        return None
    return facts["base"], facts["rate"], discount


def _corrected_price(
    previous: str, update: re.Match[str]
) -> tuple[str, str, bool] | None:
    original = _given_price(previous)
    if original is None or original[2] != (update["previous"].casefold() == "rabatu"):
        return None
    discount = update["operation"].casefold() == "rabat"
    if update["verb"].casefold() == ("dolicz" if discount else "odejmij"):
        return None
    return original[0], update["rate"], discount


def _revised_price(turns: Sequence[str]) -> tuple[str, str, bool] | None:
    if len(turns) < 2:
        return None
    if update := _PRICE_CORRECTION.fullmatch(turns[-1]):
        return _corrected_price(turns[-2], update)

    if reset := _PRICE_RESET.fullmatch(turns[-1]):
        original = _given_price(turns[-2])
        if (
            original is None
            or original[2] != (reset["previous"].casefold() in _DISCOUNTS)
            or Decimal(_number(original[0])) != Decimal(_number(reset["base"]))
        ):
            return None
        return original[0], reset["rate"], reset["operation"].casefold() == "odejmuje"

    replacement = _PRICE_REPLACEMENT.fullmatch(turns[-1])
    if replacement is None or (original := _given_price(turns[-2])) is None:
        return None
    base, _, original_discount = original
    previous_discount = replacement["previous"].casefold() == "rabat"
    next_op = replacement["replacement"] or replacement["instrumental"]
    discount = next_op.casefold() in ("rabat", "rabatem")
    # This construction names the old adjustment first. Repeated base and
    # previous adjustment must agree with the user's earlier statement.
    if (
        previous_discount != original_discount
        or discount == original_discount
        or Decimal(_number(base)) != Decimal(_number(replacement["base"]))
    ):
        return None
    return base, replacement["rate"], discount


def _price_plan(turns: Sequence[str]) -> StudioCalculation | None:
    values = _given_price(turns[-1]) or _revised_price(turns)
    if values is None:
        return None
    base, rate, discount = values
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
    r"(?:ile (?:zapłacę|zapłacimy) za|policz) (?P<a>[0-9]{1,5}) (?:bilet(?:y|ów)? )?"
    r"normaln(?:y|e|ych) (?:i|oraz) (?P<b>[0-9]{1,5}) (?:bilet(?:y|ów)? )?ulgow(?:y|e|ych)[.?!]?",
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


_MINUTES = r"[0-9]{1,4} minut(?:ę|y)?"
_JOURNEY_TIME = re.compile(
    rf"(?:jadę|jazda) (?P<travel>{_MINUTES}), dojście (?:zajmuje )?(?P<walk>{_MINUTES}), "
    rf"(?:oczekiwanie|czekanie) (?P<wait>{_MINUTES})[.!] "
    r"ile (?:czasu (?:razem|łącznie)|to (?:razem|łącznie) trwa)[.?!]?",
    re.I,
)
_NO_WAIT = r"(?:nie czekam|(?:czekania|oczekiwania) (?:już )?nie będzie|pomijam (?:czekanie|oczekiwanie))"
_LONGER_WALK = rf"dojście (?:trwa o (?P<more>{_MINUTES}) dłużej|wydłuża się o (?P<extra>{_MINUTES}))"
_JOURNEY_CHANGE = re.compile(
    rf"{_NO_WAIT},? (?:ale |a |i )?{_LONGER_WALK}[.!] "
    r"(?:ile (?:minut|czasu|łącznie) (?:teraz|po zmianie)|podaj (?:cały|łączny) czas w minutach)[.?!]?",
    re.I,
)


def _journey_plan(turns: Sequence[str]) -> StudioCalculation | None:
    start = _JOURNEY_TIME.fullmatch(turns[-1])
    change = _JOURNEY_CHANGE.fullmatch(turns[-1]) if start is None else None
    if change and len(turns) >= 2:
        start = _JOURNEY_TIME.fullmatch(turns[-2])
    if not start:
        return None
    travel, walk, wait = (
        int(start[key].split()[0]) for key in ("travel", "walk", "wait")
    )
    if change:
        added_walk = int((change["more"] or change["extra"]).split()[0])
        return StudioCalculation(f"{travel}+{walk}+{added_walk}", "min", str)
    return StudioCalculation(f"{travel}+{walk}+{wait}", "min", str)


_ROUTE_COMPARISON_QUERY = r"która(?: trasa)? jest krótsza(?: i)? o ile"
_ROUTE_PAIR = re.compile(
    rf"pierwsza trasa trwa (?P<first>{_MINUTES}), (?:a )?druga (?:trwa )?(?P<second>{_MINUTES})[.!] "
    rf"{_ROUTE_COMPARISON_QUERY}[.?!]?",
    re.I,
)
_ROUTE_ADDITION = re.compile(
    rf"(?P<route>pierwsza|druga)(?: trasa)? (?:ma (?:teraz )?doliczone|wydłuża się o) (?P<extra>{_MINUTES})[.!] "
    rf"{_ROUTE_COMPARISON_QUERY}[.?!]?",
    re.I,
)


def _route_comparison_plan(turns: Sequence[str]) -> StudioCalculation | None:
    change = _ROUTE_ADDITION.fullmatch(turns[-1])
    if change and len(turns) < 2:
        return None
    pair = _ROUTE_PAIR.fullmatch(turns[-2] if change else turns[-1])
    if pair is None:
        return None
    first = int(pair["first"].split()[0])
    second = int(pair["second"].split()[0])
    if change:
        extra = int(change["extra"].split()[0])
        if change["route"].casefold() == "pierwsza":
            first += extra
        else:
            second += extra
    if first == second:
        return StudioCalculation(
            f"{first}-{second}", "min", lambda _: f"Obie trasy trwają po {first} min."
        )
    shorter = "Pierwsza" if first < second else "Druga"
    return StudioCalculation(
        f"{max(first, second)}-{min(first, second)}",
        "min",
        lambda delta: f"{shorter} trasa jest krótsza o {delta}.",
    )


_GROUP_SHARE = re.compile(
    r"z (?P<total>[1-9][0-9]{0,5}) (?P<group>[^\W\d_]+) "
    r"(?P<action>ponumerowano|oznaczono|sprawdzono|zarejestrowano) (?P<part>[0-9]{1,6})[.!] "
    r"(?:jaki procent (?:wszystkich )?(?P=group) (?:ma numer|ma oznaczenie|sprawdzono|zarejestrowano)|"
    r"jaki jest ich udział procentowy)[.?!]?",
    re.I,
)
_GROUP_SHARE_GROWTH = re.compile(
    r"(?:[^\W\d_]+ )?(?:doliczono|doliczył[ao]?|dodano) (?P<added>[1-9][0-9]{0,5}) "
    r"(?:jeszcze )?(?P<untouched>nieponumerowanych|nieoznaczonych|niesprawdzonych|niezarejestrowanych) "
    r"(?P<group>[^\W\d_]+)[.!] "
    r"jaki jest teraz udział procentowy (?P<selected>ponumerowanych|oznaczonych|sprawdzonych|zarejestrowanych)[.?!]?",
    re.I,
)
_SHARE_ACTIONS = {
    "ponumerowano": ("ponumerowanych", "ma numer"),
    "oznaczono": ("oznaczonych", "ma oznaczenie"),
    "sprawdzono": ("sprawdzonych", "sprawdzono"),
    "zarejestrowano": ("zarejestrowanych", "zarejestrowano"),
}


def _group_share_plan(turns: Sequence[str]) -> StudioCalculation | None:
    change = _GROUP_SHARE_GROWTH.fullmatch(turns[-1])
    if change and len(turns) < 2:
        return None
    start = _GROUP_SHARE.fullmatch(turns[-2] if change else turns[-1])
    if not start:
        return None
    selected, question = _SHARE_ACTIONS[start["action"].casefold()]
    if (
        not start[0]
        .casefold()
        .rstrip(".?!")
        .endswith((question, "ich udział procentowy"))
    ):
        return None
    part, total = int(start["part"]), int(start["total"])
    if part > total:
        return None
    if change:
        if (
            change["group"].casefold() != start["group"].casefold()
            or change["selected"].casefold() != selected
            or change["untouched"].casefold() != "nie" + selected
        ):
            return None
        total += int(change["added"])
    return StudioCalculation(
        f"100*{part}/{total}", "%", lambda result: f"{part} z {total}, czyli {result}."
    )


def plan_studio_arithmetic(turns: Sequence[str]) -> StudioCalculation | None:
    """Send bounded arithmetic to the same executor used by Studio."""
    return (
        _price_plan(turns)
        or _length_plan(turns)
        or _ticket_plan(turns)
        or _journey_plan(turns)
        or _group_share_plan(turns)
        or _route_comparison_plan(turns)
    )
