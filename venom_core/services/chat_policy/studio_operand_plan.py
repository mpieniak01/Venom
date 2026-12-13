"""Bind complete, local calculation requests to quantities in verified user turns."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from collections.abc import Callable, Collection
from decimal import Decimal

from venom_core.contracts.chat import HistoryMessage
from venom_core.services.chat_policy.direct_calculator import (
    plan_simple_calculation,
    plan_studio_calculator_command,
)
from venom_core.services.chat_policy.studio_bill import (
    COUNT_WORDS,
    NAME_TEXT,
    Bill,
    BillQuestion,
    plan_studio_bill,
    _stems,
    _starts,
    _bill_turns,
)
from venom_core.services.chat_policy.studio_calculation_plan import (
    OperandSource,
    StudioCalculation,
)
from venom_core.services.chat_policy.studio_counted_calculations import (
    _same_label,
    plan_counted_calculation,
    words_for_pln,
)

from venom_core.services.grounded_calculator import CalculationError, calculate

# Quantities are identified before interpreting units, items or operations.
# No user-supplied label, expression fragment or assistant number enters the AST.
_ENTRY = re.compile(
    r"^(?:(?:nowy )?(?:rachunek|kalkulator)\s*:\s*|"
    r"(?:(?:oblicz|policz|wylicz)(?: kalkulatorem)?|użyj kalkulatora)(?:\s+|:\s*)"
    r"(?:(?:łączn[ąy]|całkowit[ąy]) )?(?:(?:cenę|kwotę|koszt|czas|wartość|sumę) )?)",
    re.I,
)
_UNIT = (
    r"zł|pln|gr|grosz(?:e|y)?|min(?:ut(?:a|y|ę)?)?|sekund(?:a|y|ę)?|godzin(?:a|y|ę)?"
)
_SLOT = re.compile(
    rf"\b(?P<number>[0-9]{{1,7}}(?:[,.][0-9]{{1,2}})?|{'|'.join(COUNT_WORDS)})"
    rf"(?:\s*(?P<unit>{_UNIT}))?\b",
    re.I,
)
_UNSAFE = re.compile(
    r"\b(?:nie|ani|albo|lub|jeśli|jeżeli|około|może|chyba|bez|oprócz|zamiast|"
    r"gratis\w*|darm\w*|równocześnie|równolegle|co najmniej|ponad|mniej niż|więcej niż)\b"
)
_LABEL = re.compile(NAME_TEXT)
# A per-item qualifier binds only the adjacent rate. A bare total with
# several units is not a unit price.
_PRICE = re.compile(r"# (?P<label>.+?) (?P<basis>po|w cenie|kosztuj[ąe] po|za) #")
_EACH = re.compile(
    r" (?:każd[ayeą]|(?:za|na) (?:każdą )?sztukę|od sztuki|jednostkowo|sztuka)$"
)
_KEEP = re.compile(
    r"(?P<field>cenę|ilość|liczbę) (?P<label>.+?) (?:zachowaj|pozostaw|utrzymaj)"
)
_KEEP_FIRST = re.compile(
    r"(?:zachowaj|pozostaw|utrzymaj) (?P<field>cenę|ilość|liczbę) (?P<label>.+?)"
)
_COMPANION = re.compile(
    r"(?:podaj|oblicz|policz|wylicz) (?:łączny|nowy|całkowity) czas (?:razem )?z (.+)"
)
_CONTEXT = re.compile(
    r"^(?:(?:po (?:korekcie|zmianie)|tym razem|teraz) |(?:z|na podstawie) (?:podanego |ostatniego |poprzedniego )?(?:obliczenia|wyniku|rachunku) )"
)
_CLAUSE = re.compile(
    r"\s*[.,;!?]\s*| (?:i|oraz|plus) (?=# |(?:podaj|daj|wyświetl|pokaż|policz|oblicz|wylicz|przelicz|zsumuj|zachowaj|pozostaw|utrzymaj|zapisz)\b)"
)
_PRICE_FORMAT = r"(?:z dokładnością do grosza|z (?:dwiema|dwoma) (?:cyframi|miejscami) po przecinku)"

_DURATION = re.compile(
    r"(.+?) (?:trwa|potrwa|zajm(?:ie|uje)|kolejne)(?: (?:jednak|teraz))? #"
)
_ADD = re.compile(
    r"(?:dodaj|dolicz|dokładam|dodaję|dokupuję|dochodz[ąi]) (?:jeszcze )?# (.+?)(?: (?:w|po) (?:tej samej|dotychczasowej) cenie)?"
)
_REPRICE = re.compile(
    r"(?:cena )?(.+?) (?:potaniał[yao]? do|podrożał[yao]? do|teraz po|zmienia się na|spada do|wzrasta do) #"
)
_RECOUNT = re.compile(
    r"(?:zmień|zmieniam|popraw) (?:tylko )?(?:ilość|liczbę) (.+?) na #"
)
_CUT = re.compile(r"\b(?:rabat\w*|zniż\w*|ulg[aięą])\b")
_QUESTION = frozenset(
    "ile jaki jaka będzie jest to po razem łącznie łączny łączna nowa nowy nową łączną "
    "całość cały całej całego całkowity całą całkowita zestaw zamówienie zamówienia koszt kosztuje "
    "kosztują kosztów koszty zapłacę płacę do zapłaty teraz wszystko wyjdzie wyniesie wynosi zakup "
    "zakupy kwota kwotę suma sumę należność ostateczna cena cenę za pracy czas czasu minut "
    "oblicz policz wylicz podaj proszę zsumuj przelicz obliczenie wynik wyników pokaż razem z walutą "
    "na obie obydwie obu części etapów łącznego po zmianie korekcie zmianach".split()
)
_PRESENT = re.compile(
    r"(?:(?:teraz )?(?:podaj|daj|pokaż|powtórz|wyświetl|zapisz|wyraź)(?: mi)? )?"
    r"(?:(?:tylko|wyłącznie|jedynie|sam[ąo]?|słownie|jeszcze raz|ponownie|now[ąy]|"
    r"ostatni[ąe]?|poprzedni[ąe]?|aktualn[ąy]|końcow[ąy]|ostateczn[ąy]) )*"
    r"(?P<target>wynik|sumę|kwotę|należność|obliczenie|czas)"
    r"(?: (?:z )?(?:ostatniego |poprzedniego )?obliczenia)?"
    r"(?: za (?P<items>[^,.!?]+?))?"
    r"(?:,? (?:razem )?(?:z walutą|w złotych|słownie))?"
    rf"(?: (?P<precision>{_PRICE_FORMAT})(?: w złotych)?)?"
)
_ARITHMETIC_EDIT = re.compile(
    r"(?:(?:do|od) (?:tego|(?:poprzedniego |ostatniego )?(?:wyniku|obliczenia)) )?"
    r"(?P<op>dodaj|dolicz|odejmij|pomnóż przez|podziel przez) #"
)
_UNKNOWN_PRICE = (
    "Której pozycji dotyczy zmiana i jaka jest jej aktualna cena za sztukę?"
)
_CLARIFY = "Jakie działanie, wartości i jednostki mam przyjąć do obliczenia?"


@dataclass(frozen=True)
class _Quantity:
    value: Decimal
    unit: str
    source: OperandSource

    def literal(self) -> str:
        return format(self.value, "f")


def _quantity(m: re.Match[str], offset: int) -> _Quantity:
    raw = m["number"].lower()
    value = Decimal(COUNT_WORDS.get(raw, raw).replace(",", "."))
    unit = (m["unit"] or "").lower()
    if unit.startswith("gr"):
        if value != int(value):
            raise BillQuestion(_CLARIFY)
        value /= 100
        unit = "zł"
    elif unit == "pln":
        unit = "zł"
    elif unit.startswith("min"):
        unit = "min"
    elif unit.startswith("godzin"):
        unit = "h"
    elif unit.startswith("sekund"):
        unit = "s"
    return _Quantity(value, unit, OperandSource(offset, m.start(), m.end(), m[0]))


def _lex(text: str, offset: int) -> tuple[str, list[_Quantity]]:
    if (
        len(text) > 640
        or not re.fullmatch(r"[\w\s.,;:!?-]+", text)
        or re.search(r"\d\s*-|-\s*\d", text)
    ):
        raise BillQuestion(_CLARIFY)
    slots = [_quantity(m, offset) for m in _SLOT.finditer(text)]
    body = " ".join(_SLOT.sub("#", text).lower().split()).rstrip("!.?")
    body = re.sub(
        r"(?:reszty|pozostałych)(?: zamówienia| rachunku| pozycji)? nie zmieniam",
        "reszta bez zmian",
        body,
    )
    if (
        len(slots) > 16
        or any(c.isdigit() for c in body)
        or _UNSAFE.search(
            body.replace("reszta bez zmian", "").replace("pozostałe ceny bez zmian", "")
        )
    ):
        raise BillQuestion(_CLARIFY)
    return body, slots


def _is_count(q: _Quantity) -> bool:
    return not q.unit and q.value == int(q.value) and 0 < q.value <= 999999


def _time(q: _Quantity) -> str:
    if q.unit not in {"min", "s", "h"}:
        raise BillQuestion(_CLARIFY)
    return q.literal() + {"min": "", "h": "*60", "s": "/60"}[q.unit]


def _only_amount(result: str) -> str:
    return f"{Decimal(result.removesuffix(' zł').replace(',', '.')):.2f} zł".replace(
        ".", ","
    )


def _roots(token: str) -> set[str]:
    # The soft c varies between ć and ci across cases.
    return {re.sub(r"ci$", "ć", word) for word in _stems(token)}


def _resolve(
    label: str, inventory: Collection[str], *, allow_extension: bool = False
) -> str:
    """Permit a unique head noun or a longer unambiguous refinement."""
    terms = label.split()
    matches = []
    for known in inventory:
        words = known.split()
        if len(terms) > len(words) and not (
            allow_extension
            and len(terms) == len(words) + 1
            and any(
                _roots(word) & _roots(other)
                for word in terms[len(words) :]
                for name in inventory
                if name != known
                for other in name.split()[1:]
            )
        ):
            continue
        if all(_roots(a) & _roots(b) for a, b in zip(words, terms, strict=False)):
            matches.append(known)
    if len(matches) != 1:
        raise BillQuestion(_CLARIFY)
    return matches[0]


def _sources(turns: list[str], offset: int = 0) -> list[OperandSource]:
    return [
        OperandSource(i + 1 - len(turns) + offset, x.start(), x.end(), x[0])
        for i, t in enumerate(turns)
        for x in _SLOT.finditer(t)
    ]


@dataclass
class _Ledger:
    bill: Bill = field(default_factory=Bill)
    durations: dict[str, str] = field(default_factory=dict)
    sources: list[OperandSource] = field(default_factory=list)
    deduction: str = ""
    limit: str = ""
    previous: StudioCalculation | None = None

    def plan(self) -> StudioCalculation:
        if self.previous is not None:
            current = self.previous
        elif self.durations:
            total = "+".join(self.durations.values())
            expression = f"{self.limit}-({total})" if self.limit else total
            current = StudioCalculation(expression, "min", str)
        else:
            current = self.bill.result()
            if self.deduction:
                current = StudioCalculation(
                    current.expression + "-" + self.deduction, "zł", str
                )
        return replace(current, operands=tuple(self.sources))

    def add_line(self, part: str, values: list[_Quantity]) -> None:
        each = _EACH.search(part)
        if each and values[-1].unit == "zł":
            part = part[: each.start()]
        if len(values) == 2 and (match := _PRICE.fullmatch(part)):
            qty, price = values
            label = match["label"]
            if (
                self.durations
                or not _is_count(qty)
                or price.unit != "zł"
                or len(label.split()) > 5
                or not _LABEL.fullmatch(label)
                or (match["basis"] == "za" and qty.value != 1 and not each)
            ):
                raise BillQuestion(_CLARIFY)
            self.bill.add(label, str(int(qty.value)), price.literal())
        elif len(values) == 1 and (match := _DURATION.fullmatch(part)):
            label = match[1]
            if (
                self.bill.items
                or len(label.split()) > 5
                or not _LABEL.fullmatch(label)
                or label in self.durations
            ):
                raise BillQuestion(_CLARIFY)
            self.durations[label] = _time(values[0])
        else:
            raise BillQuestion(_CLARIFY)

    def revise(self, part: str, values: list[_Quantity]) -> tuple[str, str]:
        if self.previous is not None or len(values) != 1 or self.deduction:
            raise BillQuestion(_CLARIFY)
        value = values[0]
        if match := _DURATION.fullmatch(part):
            name = _resolve(match[1], self.durations, allow_extension=True)
            self.durations[name] = _time(value)
            self.limit = ""
            return "time", name
        if value.unit == "zł":
            part = _EACH.sub("", part)
        change = (
            _ADD.fullmatch(part) or _RECOUNT.fullmatch(part) or _REPRICE.fullmatch(part)
        )
        if not change:
            raise BillQuestion(_CLARIFY)
        name = _resolve(change[1], self.bill.items)
        item = self.bill.items[name]
        if change.re is _REPRICE and value.unit == "zł":
            item.price = value.literal()
            return "price", name
        elif change.re is not _REPRICE and _is_count(value):
            amount = int(value.value)
            if change.re is _ADD:
                amount = int(calculate(f"{item.count}+{amount}"))
            item.count = str(amount)
            return "count", name
        else:
            raise BillQuestion(_CLARIFY)

    def discount(self, part: str, values: list[_Quantity], initial: bool) -> None:
        if (
            len(self.bill.items) != 1
            or len(values) != 2
            or (initial and self.deduction)
        ):
            raise BillQuestion(_CLARIFY)
        name, item = next(iter(self.bill.items.items()))
        count, amount = sorted(values, key=lambda x: x.unit)
        if (
            not _is_count(count)
            or amount.unit != "zł"
            or not item.count
            or not item.price
            or count.value > int(item.count)
            or amount.value > Decimal(item.price)
        ):
            raise BillQuestion(_CLARIFY)
        if not re.fullmatch(r"[a-ząćęłńóśźż #]+", part):
            raise BillQuestion(_CLARIFY)
        # Bind the affected subset explicitly. A total discount and a
        # per-item discount are not interchangeable.
        other = set(
            "# z nich ma mają po ze w wysokości dotyczy obejmuje teraz już wszystkich dla na każdą sztukę".split()
        )
        words = " ".join(w for w in _CUT.sub("", part).split() if w not in other)
        if words and _resolve(words, self.bill.items) != name:
            raise BillQuestion(_CLARIFY)
        if "wszystkich" in part and count.value != int(item.count):
            raise BillQuestion(_CLARIFY)
        if initial and (
            "z nich" not in part or "po #" not in part or values[0] is not count
        ):
            raise BillQuestion(_CLARIFY)
        if not initial and (
            not self.deduction
            or "wszystkich" not in part
            or not words
            or "dotyczy" not in part
            and "obejmuje" not in part
        ):
            raise BillQuestion(_CLARIFY)
        self.deduction = f"{int(count.value)}*{amount.literal()}"

    def present(self, match: re.Match[str]) -> StudioCalculation:
        current = self.plan()
        if match["target"] == "czas" and current.unit not in {"min", "s", "h"}:
            raise BillQuestion(_CLARIFY)
        if current.unit != "zł" and (
            match["target"] in {"kwotę", "należność"}
            or re.search("walutą|złotych", match[0])
        ):
            raise BillQuestion(_CLARIFY)
        items = match["items"]
        if items and items not in {
            "wszystko",
            "całość",
            "cały zakup",
            "całe zamówienie",
        }:
            labels = re.split(r" (?:i|oraz) ", items.removeprefix("wszystkie "))
            if len(labels) != len(self.bill.items):
                raise BillQuestion(_CLARIFY)
            referenced = {_resolve(label, self.bill.items) for label in labels}
            if referenced != self.bill.items.keys():
                raise BillQuestion(_CLARIFY)
        render: Callable[[str], str] = str
        if "słownie" in match[0] or match["precision"]:
            if current.unit != "zł":
                raise BillQuestion(_CLARIFY)
            if self.previous is not None:
                # A repeating decimal cannot be expressed exactly as cents.
                value = Decimal(calculate(current.expression))
                if value < 0 or value != value.quantize(Decimal("0.01")):
                    raise BillQuestion(_CLARIFY)
            render = words_for_pln if "słownie" in match[0] else _only_amount
        return replace(current, render=render)

    def apply(self, user: str, offset: int, initial: bool) -> StudioCalculation:
        command = plan_studio_calculator_command(user) or plan_simple_calculation(user)
        if initial and command and command.expression:
            self.previous = StudioCalculation(command.expression, command.unit, str)
            self.sources.extend(_sources([user], offset))
            return self.plan()
        body, values = _lex(user, offset)
        self.sources.extend(q.source for q in values)
        if initial:
            body = _ENTRY.sub("", body, count=1)
        else:
            body = _CONTEXT.sub("", body, count=1)
        if not initial and not values and (view := _PRESENT.fullmatch(body)):
            return self.present(view)
        if (
            not initial
            and len(values) == 1
            and (edit := _ARITHMETIC_EDIT.fullmatch(body))
        ):
            plan = self.plan()
            operator = {
                "dodaj": "+",
                "dolicz": "+",
                "odejmij": "-",
                "pomnóż przez": "*",
                "podziel przez": "/",
            }[edit["op"]]
            if values[0].unit and (operator in "*/" or values[0].unit != plan.unit):
                raise BillQuestion(_CLARIFY)
            self.previous = StudioCalculation(
                f"({plan.expression}){operator}{values[0].literal()}", plan.unit, str
            )
            return self.plan()
        if (
            not initial
            and self.durations
            and re.search(r"\b(?:zostanie|pozostanie|pozostaje|zostaje)\b", body)
        ):
            self.limit = _time_budget(body, values)
            if not values:
                idx = user.lower().index("godzinę")
                self.sources.append(
                    OperandSource(offset, idx, idx + 7, user[idx : idx + 7])
                )
            return self.plan()
        # Parse values and commands independently. Validate any declared
        # scope against the completed operation, including unchanged fields.
        parts = _CLAUSE.split(body)
        used = 0
        changed = None
        instructions = []
        for part in parts:
            n = part.count("#")
            if not n:
                instructions.append(part)
                continue
            batch = values[used : used + n]
            used += n
            if _CUT.search(part):
                self.discount(part, batch, initial)
            elif initial:
                self.add_line(part, batch)
            else:
                if used != len(values):
                    raise BillQuestion(_CLARIFY)
                changed = self.revise(part, batch)
        if not used or used != len(values):
            raise BillQuestion(_CLARIFY)
        return self.render_request(instructions, changed)

    def render_request(
        self, instructions: list[str], changed: tuple[str, str] | None
    ) -> StudioCalculation:
        view = None
        for part in instructions:
            if part in {"reszta bez zmian", "pozostałe ceny bez zmian"}:
                continue
            if keep := _KEEP.fullmatch(part) or _KEEP_FIRST.fullmatch(part):
                field = "price" if keep["field"] == "cenę" else "count"
                if (
                    not changed
                    or (field, _resolve(keep["label"], self.bill.items)) == changed
                ):
                    raise BillQuestion(_CLARIFY)
                continue
            if companion := _COMPANION.fullmatch(part):
                if (
                    not changed
                    or len(self.durations) != 2
                    or not any(
                        key != changed[1]
                        and (
                            _same_label(key, companion[1])
                            or (
                                key.endswith(("nie", "cie"))
                                and key + "m" == companion[1]
                            )
                        )
                        for key in self.durations
                    )
                ):
                    raise BillQuestion(_CLARIFY)
                continue
            if output := _PRESENT.fullmatch(part):
                if view:
                    raise BillQuestion(_CLARIFY)
                view = output
                continue
            tokens = set(part.split())
            wrong_unit = (
                {
                    "kwota",
                    "kwotę",
                    "koszt",
                    "zapłacę",
                    "cena",
                    "cenę",
                    "walutą",
                    "należność",
                }
                if self.durations
                else {"czas", "czasu", "minut"}
            )
            if not tokens or tokens & wrong_unit or not tokens <= _QUESTION:
                raise BillQuestion(_CLARIFY)
        return self.present(view) if view else self.plan()


def _time_budget(body: str, values: list[_Quantity]) -> str:
    tokens = re.findall(r"\w+", body)
    if (
        not values
        and tokens.count("godzinę") == 1
        and set(tokens)
        <= set(
            "mam mamy na to godzinę ile czasu minut po zakończeniu tych obu części etapów całej pracy razem zostanie zostaje pozostaje nam mi".split()
        )
    ):
        return "60"
    if len(values) == 1 and re.fullmatch(
        r"ile (?:minut |czasu )?(?:zostanie|pozostanie|pozostaje|zostaje)(?: mi| nam)? (?:do|z) (?:(?:dostępnych|zaplanowanych|przewidzianych) )?#",
        body,
    ):
        return _time(values[0])
    raise BillQuestion(_CLARIFY)


def _previous(records: list[dict[str, object]]) -> list[str]:
    past = []
    for i in range(len(records), max(1, len(records) - 16), -2):
        user, assistant = records[i - 2 : i]
        content = user.get("content")
        if not (
            user.get("role") == "user"
            and assistant.get("role") == "assistant"
            and assistant.get("mode") == "studio_normal"
            and assistant.get("status") == "COMPLETED"
            and user.get("request_id")
            and user["request_id"] == assistant.get("request_id")
            and isinstance(content, str)
            and 0 < len(content) <= 640
        ):
            break
        past.append(content)
        if (
            _ENTRY.match(content.strip())
            or plan_simple_calculation(content)
            or _starts(content.strip())
        ):
            return list(reversed(past))
    return []


def _replay(turns: list[str]) -> StudioCalculation:
    ledger = _Ledger()
    for i, t in enumerate(turns):
        plan = ledger.apply(t, i + 1 - len(turns), not i)
    return plan


_PRICE_DOUBT = re.compile(r"\b(?:nie pamiętam|nie wiem|mylę|błędn\w*|pomył\w*)\b", re.I)
_CONTINUATION = re.compile(
    r"^(?:do|od) (?:tego|poprzedniego|ostatniego|wyniku)|"
    r"\b(?:poprzedni\w*|ostatni\w*) (?:obliczeni\w*|wynik\w*)\b|"
    r"^(?:przelicz|podziel przez|pomnóż przez|odejmij|dodaj|dolicz|dokładam|rabat\w*|zniż\w*|"
    r"zmie(?:ń|niam) (?:liczbę|cenę|ilość))\b|"
    r"\b(?:podroża\w*|potania\w*|oblicz|zajm(?:ie|uje)|potrwa|przelicz)\b|"
    r"^(?:ile (?:minut |czasu )?(?:pozostanie|pozostaje|zostanie|zostaje)|(?:podaj|pokaż|wyświetl|powtórz|daj|zapisz) (?:tylko |sam[ąo]? )?(?:wynik|sumę|kwotę|należność|czas))\b",
    re.I,
)


def _uncertain_price(turn: str) -> bool:
    return bool(_PRICE_DOUBT.search(turn) and re.search(r"\bcen\w*\b", turn, re.I))


def _verified_plan(
    message: str, past: list[str], records: list[dict[str, object]]
) -> StudioCalculation | str | None:
    history = [HistoryMessage(role="user", content=t) for t in past]
    if plan := plan_counted_calculation(message, history):
        return replace(plan, operands=tuple(_sources([*past, message])))
    prior = plan_studio_bill(message, records)
    if isinstance(prior, StudioCalculation):
        turns = _bill_turns(message.strip(), records)
        assert turns
        users = (
            [
                str(record["content"])
                for record in records[-2 * (len(turns) - 1) :]
                if record.get("role") == "user"
            ]
            if len(turns) > 1
            else []
        )
        return replace(prior, operands=tuple(_sources([*users, message])))
    return prior


def plan_studio_request(
    message: str, records: list[dict[str, object]]
) -> StudioCalculation | str | None:
    """Preserve native fast paths, then bind a whole request or clarify."""
    text = message.strip()
    if not text:
        return None
    cmd = plan_studio_calculator_command(text) or plan_simple_calculation(text)
    if cmd and cmd.expression:
        # Keep the existing direct command executor and its failure semantics.
        return None
    fresh = bool(_ENTRY.match(text))
    past = [] if fresh else _previous(records)
    prior = _verified_plan(message, past, records)
    if isinstance(prior, StudioCalculation):
        return prior
    if not fresh and not past:
        if prior is None and re.search(
            r"\b(?:poprzedni\w*|ostatni\w*) obliczeni\w*\b", text, re.I
        ):
            return _CLARIFY
        return prior
    try:
        return _replay([*past, message])
    except (BillQuestion, CalculationError):
        if prior is not None:
            return prior
        if cmd:
            return None
        if fresh:
            return _CLARIFY
        if past and (
            _uncertain_price(text)
            or (
                _uncertain_price(past[-1])
                and re.search(r"\b(?:pytani\w*|przelicz\w*|brakuj\w*)\b", text, re.I)
            )
        ):
            return _UNKNOWN_PRICE
        if past and (
            _CONTINUATION.search(text)
            or _PRESENT.fullmatch(_CONTEXT.sub("", text.lower().rstrip(".!?")))
        ):
            return _CLARIFY
        return None
