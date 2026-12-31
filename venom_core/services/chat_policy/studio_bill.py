"""Verify complete PLN bills from item-bound facts stated by the user."""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal

from venom_core.services.chat_policy.studio_calculation_plan import StudioCalculation
from venom_core.services.grounded_calculator import CalculationError, calculate

# Each recognized statement must consume its entire clause. A number from a
# different product or an unparsed modifier cannot become a calculator operand.
# Price and payment modifiers belong to the clause, even without a number.
NAME_WORD = (
    r"(?!(?:po|za|w cenie|sztuk[ai]?|gratis\w*|bezpłatn\w*|darmo|"
    r"raba(?:t|c)\w*|zniż[ck]\w*|kosztuj\w*|opłacono)\b)"
    r"[a-ząćęłńóśźż]+(?:-[a-ząćęłńóśźż]+)?"
)
NAME_TEXT = rf"{NAME_WORD}(?: {NAME_WORD})*?"
NAME = rf"(?P<name>{NAME_TEXT})"
COUNT = r"(?P<count>[1-9]\d{0,5})"
COUNT_WORDS = {
    "jeden": "1",
    "jedna": "1",
    "jedno": "1",
    "jedną": "1",
    "dwa": "2",
    "dwie": "2",
    "dwóch": "2",
    "trzy": "3",
    "trzech": "3",
    "cztery": "4",
    "czterech": "4",
    "pięć": "5",
    "pięciu": "5",
    "sześć": "6",
    "sześciu": "6",
    "siedem": "7",
    "siedmiu": "7",
    "osiem": "8",
    "ośmiu": "8",
    "dziewięć": "9",
    "dziewięciu": "9",
    "dziesięć": "10",
    "dziesięciu": "10",
}
QUANTITY = rf"(?:[1-9][0-9]{{0,5}}|{'|'.join(COUNT_WORDS)})"
ROW_COUNT = rf"(?P<quantity>{QUANTITY})"
PRICE = r"(?P<price>(?:0|[1-9]\d{0,6})(?:[.,]\d{1,2})?) (?:zł|pln)"
_GROSZE = re.compile(r"(?<![\w.,])((?a:\d{1,7})) (?:gr|groszy)\b")
_EXPLICIT_COST = re.compile(
    r"^(?:oblicz|policz) kalkulatorem koszt (?=" + QUANTITY + r" )", re.I
)
UNIT = r"(?: za sztukę)?"
BARE_PRICE = re.compile(PRICE + UNIT, re.I)
BARE_COUNT = re.compile(COUNT + r" sztuk(?:i)?", re.I)
SHORT_VALUE = re.compile(
    r"[-+−]?\d+(?:[.,]\d+)?\s+(?P<unit>zł|pln|sztuk[ai]?)(?: za sztukę)?", re.I
)
PREFIX = re.compile(r"^(?:nowy )?rachunek\s*:\s*", re.I)
CALCULATOR = re.compile(r"^kalkulator\s*:\s*", re.I)
COST_QUESTION = re.compile(
    rf"^(?:ile zapłacę za|ile kosztuj[ąe]|jaki jest koszt|policz koszt) (?={QUANTITY} )",
    re.I,
)
OPENING = re.compile(
    r"^(?:kupuję|kupił[ea]m|zamawiam|potrzebuję|w koszyku|wypożyczył[ea]m|zestaw obejmuje|"
    r"chcę policzyć koszt|są w ofercie|za wydruk:|za \d|\d)",
    re.I,
)
PRICE_SIGNAL = re.compile(r"\b(?:zł|pln|euro|eur|groszy)\b", re.I)
FOLLOW = re.compile(
    r"^(?:zmień (?:cenę|ilość|liczbę)|zmieniam (?:tylko )?(?:cenę|ilość|liczbę)|druk (?:będzie kosztował|to teraz)|(?:liczbę|ilość) [\w-]+ zmieniam|(?:podaj (?:sam )?|sam )wynik|korekta\b|cena\b|wycofaj\b|pomiń\b|dolicz\b|dodaj\b|zamiast\b|"
    r"popraw (?:tylko )?cenę\b|dochodz(?:i|ą)\b|"
    r"do koszyka dodano\b|ile (?:razem|za|zapłacę|płacę|zostało)|podaj sumę\b|interesują mnie (?:wyłącznie|tylko)\b|(?:policz )?tylko\b|"
    r"[\w-]+ (?:opłacono|kosztuj\w*|po \d))",
    re.I,
)
INTRO = re.compile(
    r"^(?:wypożyczył[ea]m(?: w sumie)?|w koszyku (?:są|mam)|"
    r"(?:oprócz tego )?kupuję|kupił[ea]m|zamawiam|potrzebuję|zestaw obejmuje|"
    r"chcę policzyć koszt|za wydruk:|notatka wspomina także|dodaj|dolicz) "
)
ROW = re.compile(
    rf"(?:za )?{ROW_COUNT} {NAME}(?: (?:zapłacę po|sklep nalicza po|"
    rf"kosztuj[ąe] po|po|w cenie) {PRICE}{UNIT})?"
)
UNIT_OFFER = re.compile(rf"za 1 {NAME} liczą {PRICE}")
ORDER_COUNT = re.compile(rf"potrzebuję {COUNT} sztuk(?:i)?")
CHANGE_COUNT = re.compile(
    rf"(?:korekta (?:liczby|ilości) {NAME}: (?:biorę )?|"
    rf"(?:zmieniam|zmień) (?:tylko )?(?:liczbę|ilość) (?P<updated_name>{NAME_TEXT}) na |(?:liczbę|ilość) (?P<leading_name>{NAME_TEXT}) zmieniam na )"
    rf"(?P<count>{QUANTITY})"
)
_REPLACE_COUNT = re.compile(
    rf"zamiast (?P<old>{QUANTITY}) {NAME} (?:będzie|będą|biorę|wezmę) "
    rf"(?P<count>{QUANTITY})"
)
_FIXED_ITEM = re.compile(rf"(?P<quantity>1|jedna|jeden|jedno) {NAME} za {PRICE}")
_UNCHANGED_REST = re.compile(
    r"(?:reszta|pozostałe (?:dane|pozycje|ilości|ceny))(?: (?:zamówienia|rachunku))? "
    r"(?:pozostaje? )?bez zmian"
)
_UNCHANGED_ITEM = re.compile(rf"(?:(?P<field>cena|liczba|ilość) )?{NAME} bez zmian")
_REMAINING_COUNT = re.compile(rf"{NAME} nadal {ROW_COUNT}")
_PRINT_RATE = re.compile(
    rf"druk (?:będzie kosztował po|to teraz(?: po)?) {PRICE} za (?P<name>{NAME_WORD})"
)
_AMOUNT_ONLY = re.compile(
    r"(?:(?:podaj|napisz) (?:(?:tylko|sam) (?:wynik|liczbę|kwotę) i walutę|"
    r"(?:samą )?(?:kwotę|należność|wynik) z dokładnością do grosza|wynik w jednym zdaniu)|"
    r"sam wynik z groszami|tylko (?:sumę|suma|kwotę|kwota|wynik) z walutą|"
    r"(?:podaj|napisz) (?:samą )?(?:ostateczną )?(?:kwotę|należność|sumę) "
    r"w (?:złotych|zł) z (?:dwiema|2) cyframi po przecinku)"
)
_UNKNOWN_PRICE_CHANGE = re.compile(
    r"jedna (?:pozycja|z pozycji) (?:jednak )?(?:podrożała|potaniała)|"
    r"jedna z cen(?: jednostkowych)? (?:była inna|się zmieniła)"
)
_BILL_CLARIFICATION = re.compile(
    r"co (?:jeszcze )?musisz wiedzieć, żeby poprawić rachunek|"
    r"(?:w jednym pytaniu )?poproś o brakujące (?:informacje|dane) do przeliczenia"
)
CHANGE_PRICE = re.compile(rf"cena {NAME} (?:jednak|teraz|to) {PRICE}{UNIT}")
_PRICE_MOVEMENT = re.compile(
    rf"cena {NAME} (?:spada|rośnie|wzrasta|maleje|zmienia się) (?:do|na) {PRICE}{UNIT}"
)
_ADD_AT_CURRENT_PRICE = re.compile(
    rf"(?:dodaj|dolicz) (?:jeszcze )?{ROW_COUNT} {NAME} "
    r"(?:w (?:tej samej|dotychczasowej) cenie|po (?:tej samej|dotychczasowej) cenie)"
)
REVISE_UNIT_PRICE = re.compile(
    rf"popraw (?:tylko )?cenę(?: jednostkową)? {NAME} na {PRICE}{UNIT}"
)
_CHANGE_UNIT_PRICE = re.compile(
    rf"(?:zmieniam|zmień) (?:tylko )?cenę(?: jednostkową)? {NAME} na {PRICE}{UNIT}"
)
ADD_WITHOUT_PRICE = re.compile(
    rf"(?:dochodz(?:i|ą) (?:jeszcze )?|do koszyka dodano ){ROW_COUNT} {NAME}"
    r" (?:o nieznanej cenie|bez podanej ceny)"
)
FREE_PICKUP = re.compile(
    r"odbiór (?:własny|osobisty) (?:jest )?(?:darmo|bezpłatny|bez opłat)"
)
KNOWN_SUBTOTAL = re.compile(
    r"co (?:wiadomo|mogę (?:teraz )?powiedzieć) o (?:kwocie|koszcie|rachunku)"
)
_MISSING_PRICE_CONTEXT = re.compile(
    rf"(?P<new>do koszyka dodano {ROW_COUNT} {NAME})"
    r"[.!] (?:ich ceny nie (?:mam|znam)|nie znam ich ceny)(?=[.!]|$)"
)
_SUBTOTAL_DETAILS = re.compile(
    rf"({KNOWN_SUBTOTAL.pattern}) i (?:na jaką informację czekam|jakiej informacji brakuje)(?=[.?!]|$)"
)
ITEM_PRICE = re.compile(rf"{NAME} (?:kosztuje|kosztują po|po) {PRICE}{UNIT}")
ITEM_PRICE_REVISION = re.compile(
    rf"{NAME} (?:jednak|teraz) (?:kosztuje |kosztują po |po ){PRICE}{UNIT}"
)
UNKNOWN_COUNT = re.compile(rf"nie wiadomo ile {NAME} dokupię")
CHANGE_FROM = re.compile(
    rf"(?:zmień|zmieniam) (?P<field>cenę|ilość|liczbę) {NAME} z "
    r"(?P<old>\d+(?:[.,]\d{1,2})?)(?P<old_unit> zł)? na "
    r"(?P<new>\d{1,7}(?:[.,]\d{1,2})?)(?P<new_unit> zł)?"
)
EXCLUDE = re.compile(rf"(?:wycofaj|pomiń) {NAME}(?: z rachunku)?")
SEPARATELY = re.compile(rf"{NAME} opłacono osobno")
SUBSET = re.compile(
    rf"(?:interesują mnie (?:tylko|wyłącznie)|teraz rozliczamy tylko|"
    rf"(?:policz )?tylko|jaki jest koszt samych|ile zapłacę za same|ile zostało do zapłaty za) {NAME}"
)
TOTAL = re.compile(
    r"(?:jaki jest łączny koszt|jaka jest (?:teraz )?(?:kwota|suma|należność)(?: po zmianie)?|"
    r"ile (?:to )?(?:teraz )?za całość|ile wyjdzie|ile (?:razem|płacę|zapłacę|to (?:kosztuje|wyniesie))(?: za te rzeczy)?|"
    r"ile (?:zapłacę )?za (?:całość|cały zestaw)|podaj (?:nową )?sumę(?: zamówienia)?|"
    r"(?:oblicz|policz|wylicz) (?:(?:pełn[ąy]|łączn[ąy]|cał[ąy]) )?(?:kwotę|koszt|sumę)|"
    rf"{KNOWN_SUBTOTAL.pattern})"
)
FILLER = "cena jednostkowa obu pozycji bez zmian"
# Protect decimal separators, including in the middle of a sentence.
SEPARATOR = re.compile(
    rf", a (?={QUANTITY} )|[;\n!?]|(?<!\d)[.,]|[.,](?!\d)| (?:i|oraz|plus) "
)
GENERIC = (
    "Podaj pełny rachunek: dla każdej pozycji wpisz ilość, nazwę i cenę za sztukę w zł."
)
NEW_OR_CHANGE = "Czy zaczynasz nowy rachunek? Wpisz „Nowy rachunek:” z pełną listą albo podaj zmianę z nazwą pozycji."
MISSING_BASE = (
    "Którego rachunku dotyczy zmiana? Podaj pełną listę pozycji z ilościami i cenami."
)


class BillQuestion(ValueError):
    """A bill cannot be published until the operator clarifies the evidence."""


@dataclass
class Item:
    count: str | None = None
    price: str | None = None
    removed: bool = False
    price_disputed: bool = False
    count_disputed: bool = False

    def needs_value(self, price: bool) -> bool:
        return (
            (self.price is None or self.price_disputed)
            if price
            else (self.count is None or self.count_disputed)
        )


def _stems(name: str) -> set[str]:
    # Resolve common inflections only against the actual item inventory.
    endings = (
        "ego",
        "iego",
        "emu",
        "iemu",
        "ych",
        "ich",
        "ie",
        "ymi",
        "imi",
        "ym",
        "im",
        "ej",
        "iej",
        "ów",
        "ami",
        "ach",
        "om",
        "y",
        "i",
        "a",
        "ą",
        "ę",
        "e",
        "u",
        "o",
    )
    stems = {name} | {
        name[: -len(end)]
        for end in endings
        if name.endswith(end) and len(name) - len(end) >= 3
    }
    # The genitive plural can restore an e, as in zawieszek / zawieszki.
    if len(name) >= 5 and name.endswith("ek"):
        stems.add(name[:-2] + "k")
    return stems


def same_bill_item(name: str, reference: str) -> bool:
    words, terms = name.split(), reference.split()
    return len(words) == len(terms) and all(
        _stems(word) & _stems(term) for word, term in zip(words, terms, strict=True)
    )


class _ConflictingRevision(BillQuestion):
    """The user must state the current value for the disputed item."""


class _FinalCountQuestion(BillQuestion):
    def __init__(self, item: str, clause_index: int) -> None:
        super().__init__(f"Ile sztuk pozycji „{item}” ma być łącznie po dodaniu?")
        self.item = item
        self.clause_index = clause_index

    def confirmed_count(self, answer: str) -> tuple[str, list[str]]:
        clauses = _clauses(_checked_text(answer))
        if not clauses:
            raise BillQuestion(str(self))
        first, *rest = clauses
        if bare := BARE_COUNT.fullmatch(first):
            return bare["count"], rest
        if named := CHANGE_COUNT.fullmatch(first):
            name = named["name"] or named["updated_name"] or named["leading_name"]
            if same_bill_item(name, self.item):
                return COUNT_WORDS.get(named["count"], named["count"]), rest
        raise BillQuestion(str(self))


@dataclass
class Bill:
    items: dict[str, Item] = field(default_factory=dict)
    only: str | None = None
    amount_only: bool = False
    fixed_precision: bool = False

    def candidates(self, name: str) -> list[str]:
        return [key for key in self.items if same_bill_item(key, name)]

    def resolve(self, name: str) -> str:
        if name in self.items:
            return name
        matches = self.candidates(name)
        if len(matches) != 1:
            raise BillQuestion(
                f"Do której pozycji odnosi się „{name}”? Podaj jej nazwę z rachunku."
            )
        return matches[0]

    def add(self, name: str, count: str | None, price: str | None) -> None:
        if self.candidates(name):
            raise BillQuestion(
                f"Pozycja „{name}” występuje kilka razy. Podaj jej aktualną ilość i cenę w pełnym rachunku."
            )
        self.items[name] = Item(count, price)

    def apply(
        self,
        text: str,
        *,
        clarify_price: bool = False,
        confirmed_counts: dict[int, str] | None = None,
        extra_clauses: list[str] | None = None,
    ) -> None:
        text = _checked_text(text)
        self.amount_only = self.fixed_precision = False
        short_answer = text.rstrip(".!").rstrip()
        if _AMOUNT_ONLY.fullmatch(short_answer):
            self._scope(short_answer)
            return
        if match := BARE_PRICE.fullmatch(short_answer) or BARE_COUNT.fullmatch(
            short_answer
        ):
            self._fill_missing(match)
            return
        clauses = _clauses(text)
        if extra_clauses:
            clauses.extend(extra_clauses)
        unchanged = self._unchanged_values(clauses)
        self._apply_clauses(
            clauses,
            clarify_price=clarify_price,
            confirmed_counts=confirmed_counts or {},
        )
        if unchanged != self._unchanged_values(clauses):
            raise _ConflictingRevision(
                "Które ceny lub ilości mają się zmienić? Podaj aktualne wartości."
            )

    def _apply_clauses(
        self,
        clauses: list[str],
        *,
        clarify_price: bool,
        confirmed_counts: dict[int, str],
    ) -> None:
        offer: str | None = None
        selected_in_turn = None
        for index, clause in enumerate(clauses):
            if _AMOUNT_ONLY.fullmatch(clause):
                self._scope(clause)
                continue
            if selected := SUBSET.fullmatch(clause):
                selected_in_turn = self._select_once(selected["name"], selected_in_turn)
            if match := UNIT_OFFER.fullmatch(clause):
                offer = match["name"]
                self.add(offer, None, match["price"])
                continue
            if offer and (match := ORDER_COUNT.fullmatch(clause)):
                self.items[offer].count = match["count"]
            else:
                self._apply_clause(
                    clause,
                    clause_index=index,
                    final_count=confirmed_counts.get(index),
                    clarify_price=clarify_price and index == 0,
                )
            offer = None

    def _unchanged_values(
        self, clauses: list[str]
    ) -> list[tuple[str | Decimal | None, bool]]:
        values: list[tuple[str | Decimal | None, bool]] = []
        for clause in clauses:
            if _UNCHANGED_REST.fullmatch(clause) or clause == FILLER:
                continue
            match = _UNCHANGED_ITEM.fullmatch(clause)
            if match is None:
                continue
            item = self._active(match["name"])
            if match["field"] != "cena":
                values.append((item.count, item.count_disputed))
            if match["field"] in (None, "cena"):
                price = (
                    Decimal(item.price.replace(",", "."))
                    if item.price is not None
                    else None
                )
                values.append((price, item.price_disputed))
        return values

    def _select_once(self, name: str, previous: str | None) -> str:
        selected = self.resolve(name)
        if previous not in (None, selected):
            raise BillQuestion(
                "Które pozycje mam zsumować? Podaj jeden zakres rachunku."
            )
        return selected

    def _apply_clause(
        self,
        clause: str,
        *,
        clause_index: int,
        final_count: str | None,
        clarify_price: bool,
    ) -> None:
        if _bare_value(clause):
            raise BillQuestion(GENERIC)
        if match := _ADD_AT_CURRENT_PRICE.fullmatch(clause):
            item = self._active(match["name"])
            if final_count is not None:
                item.count, item.count_disputed = final_count, False
            elif item.count is None or item.count_disputed:
                raise _FinalCountQuestion(self.resolve(match["name"]), clause_index)
            else:
                count = match["quantity"]
                item.count = str(int(item.count) + int(COUNT_WORDS.get(count, count)))
        elif match := ROW.fullmatch(
            INTRO.sub("", clause, count=1)
        ) or _FIXED_ITEM.fullmatch(clause):
            amount = match["quantity"]
            self.add(match["name"], COUNT_WORDS.get(amount, amount), match["price"])
        elif not (
            self._revise(clause, clarify_price=clarify_price)
            or self._scope(clause)
            or clause == FILLER
        ):
            raise BillQuestion(GENERIC)

    def _fill_missing(self, match: re.Match[str]) -> None:
        price = "price" in match.groupdict()
        active = (
            item
            for key, item in self.items.items()
            if not item.removed and self.only in (None, key)
        )
        missing = [item for item in active if item.needs_value(price)]
        if len(missing) != 1:
            raise BillQuestion(
                "Dla której pozycji podajesz wartość? Podaj jej nazwę oraz ilość lub cenę."
            )
        item = missing[0]
        if price:
            item.price, item.price_disputed = match["price"], False
        else:
            item.count, item.count_disputed = match["count"], False

    def _active(self, name: str) -> Item:
        item = self.items[self.resolve(name)]
        if item.removed:
            raise BillQuestion(
                f"Pozycja „{name}” została wycofana. Podaj pełną aktualną listę."
            )
        return item

    def _revise_count(self, clause: str) -> bool:
        if match := ADD_WITHOUT_PRICE.fullmatch(clause):
            count = COUNT_WORDS.get(match["quantity"], match["quantity"])
            self.add(match["name"], count, None)
        elif match := _REPLACE_COUNT.fullmatch(clause):
            item = self._active(match["name"])
            if item.count != COUNT_WORDS.get(match["old"], match["old"]):
                item.count_disputed = True
            else:
                item.count = COUNT_WORDS.get(match["count"], match["count"])
                item.count_disputed = False
        elif match := CHANGE_COUNT.fullmatch(clause):
            item = self._active(
                match["name"] or match["updated_name"] or match["leading_name"]
            )
            item.count = COUNT_WORDS.get(match["count"], match["count"])
            item.count_disputed = False
        else:
            return False
        return True

    def _revise(self, clause: str, *, clarify_price: bool) -> bool:
        if self._revise_count(clause):
            return True
        if match := _PRINT_RATE.fullmatch(clause):
            self._price(match, correction=True)
        elif _UNCHANGED_REST.fullmatch(clause):
            return True
        elif match := _UNCHANGED_ITEM.fullmatch(clause):
            self._active(match["name"])
        elif match := _REMAINING_COUNT.fullmatch(clause):
            self._confirm_remaining_count(match)
        elif match := CHANGE_FROM.fullmatch(clause):
            self._change_from(match)
        elif (
            match := REVISE_UNIT_PRICE.fullmatch(clause)
            or ITEM_PRICE_REVISION.fullmatch(clause)
            or _CHANGE_UNIT_PRICE.fullmatch(clause)
            or _PRICE_MOVEMENT.fullmatch(clause)
        ):
            self._price(match, correction=True)
        elif match := CHANGE_PRICE.fullmatch(clause):
            self._price(
                match,
                correction=clarify_price or " jednak " in clause or " teraz " in clause,
            )
        elif match := ITEM_PRICE.fullmatch(clause):
            self._price(match, correction=clarify_price)
        elif match := UNKNOWN_COUNT.fullmatch(clause):
            self._clear_count(match["name"])
        else:
            return False
        return True

    def _confirm_remaining_count(self, match: re.Match[str]) -> None:
        item = self._active(match["name"])
        quantity = match["quantity"]
        if item.count != COUNT_WORDS.get(quantity, quantity):
            raise BillQuestion(GENERIC)

    def _clear_count(self, name: str) -> None:
        if self.candidates(name):
            self.items[self.resolve(name)].count = None
        else:
            self.add(name, None, None)

    def _change_from(self, match: re.Match[str]) -> None:
        item = self._active(match["name"])
        price = match["field"] == "cenę"
        current = item.price if price else item.count
        new = match["new"].replace(",", ".")
        if current is None or calculate(current.replace(",", ".")) != calculate(
            match["old"].replace(",", ".")
        ):
            if price:
                item.price_disputed = True
            else:
                item.count_disputed = True
            return
        if price:
            item.price = new
            item.price_disputed = False
        elif (
            new.isdigit()
            and int(new) > 0
            and not (match["old_unit"] or match["new_unit"])
        ):
            item.count = new
            item.count_disputed = False
        else:
            raise BillQuestion(GENERIC)

    def _scope(self, clause: str) -> bool:
        if _AMOUNT_ONLY.fullmatch(clause):
            self.amount_only = True
            self.fixed_precision = "grosz" in clause or "cyframi po przecinku" in clause
        elif match := EXCLUDE.fullmatch(clause) or SEPARATELY.fullmatch(clause):
            self.items[self.resolve(match["name"])].removed = True
        elif match := SUBSET.fullmatch(clause):
            self.only = self.resolve(match["name"])
        elif FREE_PICKUP.fullmatch(clause):
            return True
        elif TOTAL.fullmatch(clause):
            if any(word in clause for word in ("cał", "pełn", "łączn", "zamówienia")):
                self.only = None
        else:
            return False
        return True

    def _price(self, match: re.Match[str], *, correction: bool) -> None:
        name, price = match["name"], match["price"]
        if not correction and not self.candidates(name):
            self.add(name, None, price)
            return
        item = self._active(name)
        if item.price is not None and not correction:
            item.price_disputed = True
            return
        item.price = price
        item.price_disputed = False

    def result(self, *, include_subtotal: bool = False) -> StudioCalculation:
        terms = []
        lines = []
        missing_values = []
        for name, item in self.items.items():
            if item.removed or self.only not in (None, name):
                continue
            _check_bill_dispute(name, item)
            if item.count is None or item.price is None:
                clarification = _missing_bill_value(
                    name, count_missing=item.count is None
                )
                if not include_subtotal:
                    raise BillQuestion(clarification)
                missing_values.append(clarification)
                continue
            terms.append(f"{item.count}*{item.price.replace(',', '.')}")
            lines.append(f"{name}: {item.count} × {item.price.replace('.', ',')} zł")
        if not terms:
            raise BillQuestion(
                " ".join(missing_values) or "Które pozycje uwzględnić w rachunku?"
            )

        return StudioCalculation(
            "+".join(terms),
            "zł",
            lambda result: self._render_total(result, lines, missing_values),
            failure_reply=GENERIC,
        )

    def _render_total(
        self, result: str, lines: list[str], missing_values: list[str]
    ) -> str:
        if self.amount_only and self.fixed_precision:
            amount = Decimal(result.removesuffix(" zł").replace(",", "."))
            result = f"{amount:.2f} zł".replace(".", ",")
        if missing_values:
            return "\n".join(
                [
                    *lines,
                    f"Suma znanych pozycji: {result}.",
                    "Pełna kwota jest nieznana. " + " ".join(missing_values),
                ]
            )
        if self.amount_only:
            return result
        return "\n".join([*lines, f"Razem: {result}"])


def _missing_bill_value(name: str, *, count_missing: bool) -> str:
    field = "ilość" if count_missing else "cenę za sztukę w zł"
    return f"Podaj {field} dla pozycji „{name}”."


def _check_bill_dispute(name: str, item: Item) -> None:
    if item.price_disputed:
        raise BillQuestion(
            f"Czy zmieniasz cenę pozycji „{name}”? Która cena jednostkowa jest aktualna?"
        )
    if item.count_disputed:
        raise BillQuestion(f"Jaka ilość pozycji „{name}” jest aktualna?")


def _checked_text(text: str) -> str:
    text = text.strip().lower()
    if not text or len(text) > 1600 or text.endswith((",", ";", ":", "..", "…")):
        raise BillQuestion(GENERIC)
    if any(ch.isdecimal() and not ch.isascii() for ch in text):
        raise BillQuestion(GENERIC)
    if text.rsplit(maxsplit=1)[-1] in {"i", "oraz", "plus"}:
        raise BillQuestion(GENERIC)
    return text


def _clauses(text: str) -> list[str]:
    text = _description(text)
    text = _GROSZE.sub(lambda m: f"{int(m[1]) // 100},{int(m[1]) % 100:02d} zł", text)
    text = re.sub(r"\(po (" + PRICE + r")\)", r" po \1", text)
    text = re.sub(r",\s*każd[aye] (?:po|kosztuje) ", " po ", text)
    text = re.sub(r"\bnie wiadomo,\s*ile ", "nie wiadomo ile ", text)
    text = _MISSING_PRICE_CONTEXT.sub(r"\g<new> bez podanej ceny", text)
    text = _SUBTOTAL_DETAILS.sub(r"\1", text)
    clauses = []
    for sentence in re.split(r"[;\n!?]|(?<!\d)\.|\.(?!\d)", text):
        sentence = " ".join(sentence.split())
        if _AMOUNT_ONLY.fullmatch(sentence):
            clauses.append(sentence)
        else:
            clauses.extend(
                " ".join(part.split())
                for part in SEPARATOR.split(sentence)
                if part.strip()
            )
    return clauses


def _description(text: str) -> str:
    body = CALCULATOR.sub("", PREFIX.sub("", text, count=1), count=1)
    return _EXPLICIT_COST.sub("", COST_QUESTION.sub("", body, count=1), count=1)


def _bare_value(text: str) -> bool:
    text = text.rstrip(".!").strip()
    return bool(SHORT_VALUE.fullmatch(text))


def _follow(text: str) -> bool:
    clauses = _clauses(text.lower())
    clause = clauses[0] if clauses else ""
    return bool(
        FOLLOW.match(text)
        or any(_UNKNOWN_PRICE_CHANGE.fullmatch(part) for part in clauses)
        or _PRICE_MOVEMENT.fullmatch(clause)
        or _PRINT_RATE.fullmatch(clause.rstrip(".!"))
        or CHANGE_COUNT.fullmatch(clause)
        or BARE_COUNT.fullmatch(clause)
        or _REPLACE_COUNT.fullmatch(clause)
        or _AMOUNT_ONLY.fullmatch(clause)
        or _BILL_CLARIFICATION.fullmatch(text.strip().lower().rstrip("?!."))
        or TOTAL.fullmatch(clause)
        or SUBSET.fullmatch(clause)
        or ITEM_PRICE.fullmatch(clause)
        or ITEM_PRICE_REVISION.fullmatch(clause)
        or SEPARATELY.fullmatch(clause)
    ) or _bare_value(text)


def _starts(text: str) -> bool:
    if _bare_value(text):
        return False
    if PREFIX.match(text) or _EXPLICIT_COST.match(text):
        return True
    if CALCULATOR.match(text) and not re.search(r"\bpo\s+\d", text, re.I):
        return False
    explicit_question = COST_QUESTION.match(text) is not None
    text = _description(text)
    monetary = PRICE_SIGNAL.search(text) or re.search(
        r"\b(?:koszt|zapłacę|do zapłaty)\b", text, re.I
    )
    if not monetary:
        return False
    if OPENING.match(text) and re.search(r"\d", text):
        first = next(iter(_clauses(text.lower())), "")
        return BARE_COUNT.fullmatch(first) is None
    clauses = _clauses(text.lower())
    if not clauses or not (
        explicit_question or any(TOTAL.fullmatch(clause) for clause in clauses[1:])
    ):
        return False
    row = ROW.fullmatch(INTRO.sub("", clauses[0], count=1))
    return bool(row and row["price"])


def _previous_prompts(records: list[dict[str, object]]) -> list[str] | None:
    prompts = []
    for index in range(len(records), max(1, len(records) - 16), -2):
        user, assistant = records[index - 2 : index]
        prompt = user.get("content")
        if assistant.get("content") == NEW_OR_CHANGE:
            return None
        if not (
            user.get("role") == "user"
            and assistant.get("role") == "assistant"
            and assistant.get("mode") == "studio_normal"
            and assistant.get("status") == "COMPLETED"
            and user.get("request_id")
            and user.get("request_id") == assistant.get("request_id")
            and isinstance(prompt, str)
        ):
            break
        prompt = prompt.strip()
        prompts.append(prompt)
        if _starts(prompt):
            return prompts[::-1]
        if not _follow(prompt):
            break
    else:
        if len(records) > 16:
            return None
    return []


def _bill_turns(message: str, history: list[dict[str, object]]) -> list[str] | None:
    if _starts(message):
        if (
            not (PREFIX.match(message) or _EXPLICIT_COST.match(message))
            and _previous_prompts(history) != []
        ):
            raise BillQuestion(NEW_OR_CHANGE)
        return [message]
    if not _follow(message):
        return None
    previous = _previous_prompts(history)
    if previous:
        return [*previous, message]
    named_change = any(
        rule.match(message.lower())
        for rule in (
            CHANGE_COUNT,
            CHANGE_PRICE,
            _PRICE_MOVEMENT,
            CHANGE_FROM,
            REVISE_UNIT_PRICE,
            ITEM_PRICE_REVISION,
        )
    )
    if (
        previous is None
        or (named_change and PRICE_SIGNAL.search(message))
        or _interrupted_bill(history)
    ):
        raise BillQuestion(MISSING_BASE)
    return None


def _interrupted_bill(history: list[dict[str, object]]) -> bool:
    # A cancelled/failed last bill cannot establish a usable previous subtotal.
    if len(history) < 2:
        return False
    user, assistant = history[-2:]
    text = user.get("content")
    return (
        assistant.get("mode") == "studio_normal"
        and assistant.get("status") != "COMPLETED"
        and isinstance(text, str)
        and (_starts(text.strip()) or _follow(text.strip()))
    )


def _short_field(text: str) -> str | None:
    match = SHORT_VALUE.fullmatch(text.strip().rstrip(".!").strip())
    if match is None:
        return None
    return "count" if match["unit"].casefold().startswith("sztuk") else "price"


def _clarifies(text: str, field: str | None) -> bool:
    if field is None:
        return False
    clause = next(iter(_clauses(text.strip().lower())), "")
    if field in {"count", "price"} and _short_field(clause) == field:
        return True
    if match := CHANGE_FROM.fullmatch(clause):
        return field in (
            {"price", "named_price", "named_adjustment"}
            if match["field"] == "cenę"
            else {"count", "named_adjustment"}
        )
    if field in {"count", "named_adjustment"} and CHANGE_COUNT.fullmatch(clause):
        return True
    if field == "count":
        return False
    return bool(
        CHANGE_PRICE.fullmatch(clause)
        or ITEM_PRICE.fullmatch(clause)
        or ITEM_PRICE_REVISION.fullmatch(clause)
        or _PRINT_RATE.fullmatch(clause)
        or REVISE_UNIT_PRICE.fullmatch(clause)
        or _CHANGE_UNIT_PRICE.fullmatch(clause)
        or _PRICE_MOVEMENT.fullmatch(clause)
    )


@dataclass
class _BillEdit:
    text: str
    clarify_price: bool
    confirmed_counts: dict[int, str] = field(default_factory=dict)
    extra_clauses: list[str] = field(default_factory=list)
    pending_count: _FinalCountQuestion | None = None

    def propose(self, bill: Bill, answer: str) -> Bill:
        counts, extra_clauses = self.confirmed_counts, self.extra_clauses
        if pending := self.pending_count:
            count, rest = pending.confirmed_count(answer)
            counts = {**counts, pending.clause_index: count}
            extra_clauses = [*extra_clauses, *rest]
        # The confirmed quantity replaces the incomplete addition. Publish
        # the original and new clauses together only if all of them succeed.
        proposed = deepcopy(bill)
        try:
            proposed.apply(
                self.text,
                clarify_price=self.clarify_price,
                confirmed_counts=counts,
                extra_clauses=extra_clauses,
            )
        except _FinalCountQuestion:
            self.confirmed_counts, self.extra_clauses = counts, extra_clauses
            raise
        return proposed


def _replay(turns: list[str]) -> str | StudioCalculation:
    bill = Bill()
    question = ""
    disputed_field = None
    pending_edit = None
    for text in turns:
        if question and not _clarifies(text, disputed_field):
            continue
        clauses = _clauses(text.strip().lower())
        if any(_UNKNOWN_PRICE_CHANGE.fullmatch(clause) for clause in clauses):
            question = (
                "Której pozycji dotyczy zmiana i jaka jest jej aktualna cena za sztukę?"
            )
            disputed_field, pending_edit = "named_price", None
            continue
        edit = pending_edit or _BillEdit(
            text, clarify_price=disputed_field in {"named_price", "named_adjustment"}
        )
        try:
            bill = edit.propose(bill, text)
            question, disputed_field, pending_edit = "", None, None
        except _ConflictingRevision as exc:
            question, disputed_field, pending_edit = str(exc), "named_adjustment", None
        except _FinalCountQuestion as exc:
            edit.pending_count = exc
            question, disputed_field, pending_edit = str(exc), "count", edit
        except BillQuestion as exc:
            question = str(exc)
            disputed_field = disputed_field or _short_field(text)
    return question or bill.result(
        include_subtotal=any(
            KNOWN_SUBTOTAL.fullmatch(clause) for clause in _clauses(turns[-1].lower())
        )
    )


def plan_studio_bill(
    message: str, history: list[dict[str, object]]
) -> str | StudioCalculation | None:
    """Build amounts exclusively from complete user clauses in this bill."""
    message = message.strip()
    try:
        turns = _bill_turns(message, history)
        if turns is None:
            return None
        if re.search(
            r"\b(?:nie wybraliśmy|nie wybrano) (?:jeszcze )?wariantu\b", message, re.I
        ):
            raise BillQuestion(
                "Który wariant i cenę jednostkową mam przyjąć do rachunku?"
            )
        return _replay(turns)
    except BillQuestion as exc:
        return str(exc)
    except CalculationError:
        return GENERIC


def studio_bill_reply(message: str, history: list[dict[str, object]]) -> str | None:
    plan = plan_studio_bill(message, history)
    return plan.publish()["text"] if isinstance(plan, StudioCalculation) else plan
