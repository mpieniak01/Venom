"""Bind straightforward Studio calculations to the user's current quantities."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal

from venom_core.contracts.chat import HistoryMessage
from venom_core.services.chat_policy.qualified_chat_quote import (
    is_text_transformation,
    without_quotes,
)
from venom_core.services.chat_policy.studio_arithmetic import plan_studio_arithmetic
from venom_core.services.chat_policy.studio_calculation_plan import StudioCalculation
from venom_core.services.chat_policy.studio_quantity_series import (
    plan_numeric_series,
    plan_session_counts,
)
from venom_core.services.grounded_calculator import calculate

_SHORT_LENGTH_KEY = "krótk"
_INCLUSIVE_WORD = "włącznie"

_NUMBER = r"[0-9]{1,7}(?:[.,][0-9]{1,4})?"
_WORD_COUNTS = {
    "dwa": 2,
    "dwie": 2,
    "dwóch": 2,
    "trzy": 3,
    "trzech": 3,
    "cztery": 4,
    "czterech": 4,
    "pięć": 5,
    "pięciu": 5,
    "sześć": 6,
    "sześciu": 6,
    "siedem": 7,
    "siedmiu": 7,
    "osiem": 8,
    "ośmiu": 8,
    "dziewięć": 9,
    "dziewięciu": 9,
    "dziesięć": 10,
    "dziesięciu": 10,
}
_COUNT = rf"(?:[1-9][0-9]{{0,3}}|{'|'.join(_WORD_COUNTS)})"
_LENGTH = rf"(?P<value>{_NUMBER})\s*(?P<unit>mm|cm|m)\b"
_LENGTH_VALUE = re.compile(rf"\b{_LENGTH}", re.I)
_WORD = r"[^\W\d_]+"
_LENGTH_GROUP = re.compile(
    rf"\b(?P<count>{_COUNT})\s+(?P<label>{_WORD}(?:\s+{_WORD}){{0,3}}?)"
    rf"\s+po\s+{_LENGTH}",
    re.I,
)
_LENGTH_TOTAL = re.compile(
    r"\b(?:ile\s+(?:dokładnie\s+)?(?:cm|centymetr\w*|łącznie|razem)"
    r"|ile\s+(?:taśm|listew|listw|rur|odcink|przewod|linek|link|drut|tkanin|materiał)\w*\s+(?:trzeba\s+)?w\s+sumie|(?:policz|oblicz|podaj)\s+(?:łączną\s+długość|sumę\s+długości))\b",
    re.I,
)
_OTHER_LENGTH_UNIT = re.compile(
    r"\b(?:w\s+(?:milimetrach|metrach|kilometrach)|"
    r"ile\s+(?:(?:razem|łącznie)\s+)?(?:milimetr\w*|metr\w*|kilometr\w*|mm|m|km))\b",
    re.I,
)
_LENGTH_GAP = re.compile(
    r"\b(?:ile\s+(?:dokładnie\s+|jeszcze\s+)?(?:(?:cm|centymetr\w*)\s+)?brakuje"
    r"|jaki jest niedobór|podaj (?:niedobór|brak)(?: po zmianie| po korekcie)? w (?:cm|centymetrach))\b",
    re.I,
)
_LENGTH_CHANGE = re.compile(
    rf"\b(?P<each>każd[ay]\s+)?(?P<label>krót(?:k|sz)\w*|dłu[gż]\w*)\s+"
    rf"(?:(?(each)(?:ma(?:\s+mieć)?|zmieniam\s+na)|mają\s+(?:jednak\s+|teraz\s+)?po)|(?:za)?mieniam\s+na)\s+{_LENGTH}",
    re.I,
)
_LENGTH_MEASURE_CHANGE = re.compile(
    rf"(?:^|[.!]\s+)(?:po korekcie\s+)?(?P<label>krót(?:k|sz)\w*|dłu[gż]\w*)\s+"
    rf"(?:(?:odcinki|elementy|taśmy|listwy|linki|rurki)\s+)?mierzą\s+po\s+{_LENGTH}"
    r"(?=(?:, reszta bez zmian)?(?:[.!](?:\s|$)|$))",
    re.I,
)
_AVAILABLE = re.compile(
    rf"(?:\b(?:odciął[ae]m|odcięt[eo]|odmierzy[łl][ae]m)"
    rf"|(?:^|[.!]\s+)(?:mam[y]?|odłożono)\s+(?:już(?:\s+odłożone)?|odłożone|{_WORD}\s+długości))\s+{_LENGTH}",
    re.I,
)

_RATE_NAME = r"krajow\w*|zagraniczn\w*|normaln\w*|zwykł\w*|ulgow\w*|[^\W\d_]{2,30}(?:ych|ich|ymi|imi|owe|ane|ywne)"
_RATE = re.compile(
    rf"\b(?P<count>[1-9][0-9]{{0,3}})\s+(?:{_WORD}\s+)?(?P<label>{_RATE_NAME})"
    rf"\s+(?:(?:kosztuje|kosztują)\s+)?po\s+(?P<value>{_NUMBER})\s*zł\b",
    re.I,
)
_RATE_CHANGE = re.compile(
    rf"\b(?P<label>{_RATE_NAME})\s+(?:(?:są|był[yo]|były|jednak|teraz)\s+){{0,3}}"
    rf"(?:po|kosztują)\s+(?P<value>{_NUMBER})\s*zł\b",
    re.I,
)
_RATE_AMENDMENT = re.compile(
    rf"\bstawk\w* (?P<label>{_RATE_NAME}) (?:zmienia się|spada|rośnie) z "
    rf"(?P<old>{_NUMBER})(?: zł)? (?:na|do) (?P<value>{_NUMBER}) zł\b",
    re.I,
)
_MONEY_VALUE = re.compile(rf"\b{_NUMBER}\s*zł\b", re.I)
_RATE_ONLY = re.compile(
    rf"\b(?:tylko\s+(?:za\s+)?|sam(?:ych|e|ymi)\s+)(?:{_WORD}\s+)?(?P<label>{_RATE_NAME})\b",
    re.I,
)
_RATE_TOTAL = re.compile(
    r"(?:\b(?:kwot[ayę]|koszt|ile|sum[ayę])\b[^.!?\n]{0,42}"
    r"\b(?:wszystk\w*|całoś\w*|łącznie|razem)\b)"
    r"|\bile\s+łącznie\s+za\s+obie\s+grupy\b|\b(?:podaj|policz|oblicz) (?:teraz )?całość\b",
    re.I,
)

_RATE_KINDS = {
    "kaucje": "kaucja",
    "opłaty": "opłata",
    "ceny": "cena",
    "stawki": "stawka",
}
_RATE_GROUP_ACCUSATIVES = {
    "przegród": "przegrodę",
    "przegrody": "przegrodę",
    "skrytek": "skrytkę",
    "skrytki": "skrytkę",
    "szafek": "szafkę",
    "szafki": "szafkę",
}
_RELATIVE_RATE = re.compile(
    rf"(?P<kind>{'|'.join(_RATE_KINDS)}): (?P<a_count>{_COUNT}) (?P<a_group>{_WORD})"
    rf" (?:(?:ma|kosztuje|kosztują) )?po (?P<a>{_NUMBER}) zł(?:,| i| oraz) (?P<b_count>{_COUNT})"
    rf"(?: (?P<b_group>(?!(?:ma|kosztuje|kosztują)\b){_WORD}))?"
    rf" (?:(?:ma|kosztuje|kosztują) )?po (?P<b>{_NUMBER}) zł[.!] "
    rf"(?P<query>[^.!?]+)\?",
    re.I,
)
_RELATIVE_RATE_PICK = re.compile(
    r"(?:(?:jaka jest suma [^.!?]{2,30} |ile (?:zapłacimy|zapłacę) )?tylko za "
    r"|jaki jest koszt samych )(?P<range>droższe|tańsze|droższych|tańszych)",
    re.I,
)
_RELATIVE_RATE_UPDATE = re.compile(
    rf"(?P<kind>{'|'.join(_RATE_KINDS.values())}) za (?P<range>tańszą|droższą) (?P<group>{_WORD}) "
    rf"(?P<direction>spada|rośnie|zmienia się) z (?P<old>{_NUMBER}) zł do (?P<new>{_NUMBER}) zł[.!] "
    r"(?:ile zapłacimy za wszystkie razem|jaka jest suma obu stawek)\?",
    re.I,
)


_RELATIVE_RATE_REPLACE = re.compile(
    rf"za (?P<range>tańszą|droższą) (?P<group>{_WORD}) (?P<kind>{'|'.join(_RATE_KINDS.values())}) "
    rf"wynosi (?:teraz |jednak )?(?P<new>{_NUMBER}) zł zamiast (?P<old>{_NUMBER}) zł[.!] "
    r"(?:ile wyniesie (?:łączna|cała) kwota|ile zapłacimy za wszystkie razem)\?",
    re.I,
)

_MASS = rf"(?P<value>{_NUMBER})\s*(?P<unit>kg|g)\b"
_MASS_VALUE = re.compile(rf"\b{_MASS}", re.I)
_MASS_SCOPE = re.compile(r"\b(?:obciążniki|odważniki)\b", re.I)
_MASS_ENTRY = re.compile(
    rf"(?:^|,\s*)(?P<label>{_WORD}(?:\s+{_WORD}){{0,2}}?)\s+(?:waży\s+)?{_MASS}",
    re.I,
)
_MASS_UPDATE = re.compile(
    rf"^(?P<label>{_WORD})\s+(?:pomylon\w*[^.!?]{{0,42}},\s*właściw\w* waży"
    rf"|jednak waży|waży teraz)\s+{_MASS}[.!]",
    re.I,
)
_MASS_WITH_CASE = re.compile(
    r"\b(?:mas[ęay]|waż\w*)\b[^.!?]{0,45}\bkomplet\w*\s+z\s+"
    r"(?:pokrowcem|etui|opakowaniem)\b",
    re.I,
)
_MASS_WITHOUT_CASE = re.compile(
    r"\bile ważą same (?:obciążniki|odważniki) w gramach\b", re.I
)
_MASS_CASE = re.compile(r"\b(?:pokrowiec|etui|opakowanie|pudełko)$", re.I)
_PART_ORDINAL = r"pierwsza|druga|trzecia|czwarta|piąta|szósta"
_PART = re.compile(rf"(?P<label>{_PART_ORDINAL})(?: część)? (?:waży )?{_MASS}", re.I)
_PARTS = re.compile(
    r"bez (?P<container>pudełka|opakowania): (?P<parts>[^.!?]+)[.!] "
    rf"(?P<label>pudełko|opakowanie) (?:ma|waży) {_MASS}[.!] "
    r"(?:podaj|oblicz) masę samych części w gramach[.!?]?",
    re.I,
)
_PART_CHANGE = re.compile(
    rf"(?P<label>{_PART_ORDINAL}) część (?:zmienia się na|waży teraz|waży jednak) {_MASS}[.!] "
    r"(?:teraz )?(?:uwzględnij|dolicz) (?:także |również )?(?P<container>pudełko|opakowanie)[.!?]?",
    re.I,
)

_MASS_ITEMS = {
    "worki": ("worek", "worków", "worku"),
    "paczki": ("paczka", "paczek", "paczce"),
    "kartony": ("karton", "kartonów", "kartonie"),
}
_MASS_ITEM_FORMS = {
    form: forms
    for multiple, forms in _MASS_ITEMS.items()
    for form in (multiple, forms[1])
}
_MASS_CONTAINERS = {
    "kufer": "kufrem",
    "kosz": "koszem",
    "pojemnik": "pojemnikiem",
    "karton": "kartonem",
    "opakowanie": "opakowaniem",
}
_MASS_TERM = rf"{_NUMBER}\s*(?:kg|g)"
_MASS_TERMS = rf"{_MASS_TERM}(?:, {_MASS_TERM}){{0,5}} (?:i|oraz) {_MASS_TERM}"
_MASS_LIST = re.compile(
    rf"(?P<count>{_COUNT}) (?P<items>{'|'.join(_MASS_ITEMS)}) ważą "
    rf"(?P<weights>{_MASS_TERMS})[.!] "
    rf"pust[ye] (?P<container>{'|'.join(_MASS_CONTAINERS)}) waży {_MASS}[.!] "
    rf"ile ważą same (?P=items)(?: łącznie)?,? w gramach\?",
    re.I,
)
_MASS_ORDERED_LIST = re.compile(
    rf"pust[ye] (?P<container>{'|'.join(_MASS_CONTAINERS)}) waży {_MASS}[.!] "
    rf"masy (?P<count>{_COUNT}) (?P<items>{'|'.join(forms[1] for forms in _MASS_ITEMS.values())}) "
    rf"w kolejności to (?P<weights>{_MASS_TERMS})[.!] "
    rf"ile w gramach ważą bez (?P<excluded>{_WORD})\?",
    re.I,
)
_MASS_CONTAINER_GENITIVES = {
    "kufer": "kufra",
    "kosz": "kosza",
    "pojemnik": "pojemnika",
    "karton": "kartonu",
    "opakowanie": "opakowania",
}
_MASS_ORDINAL_UPDATE = re.compile(
    rf"(?P<ordinal>pierwsz[ya]|drug[ia]|trzeci(?:a)?|czwart[ya]|piąt[ya]|szóst[ya]|siódm[ya]|ósm[ya]) "
    rf"(?P<item>{_WORD}) waży (?:jednak|teraz) {_MASS}[.!] "
    rf"(?:podaj(?: teraz)? masę (?P<scope>{_WORD})(?: razem)? z (?P<container>{_WORD}),? w gramach[.!?]?)",
    re.I,
)
_MASS_POSITION_UPDATE = re.compile(
    r"w (?P<ordinal>pierwszym|pierwszej|drugim|drugiej|trzecim|trzeciej|czwartym|czwartej|"
    r"piątym|piątej|szóstym|szóstej|siódmym|siódmej|ósmym|ósmej) "
    rf"(?P<position_item>{_WORD}) jest (?:teraz|jednak) {_MASS}[.!] "
    rf"ile w gramach waży komplet (?:razem )?z (?P<container>{_WORD})\?",
    re.I,
)
_ORDINAL_STEMS = ("pierwsz", "drug", "trzec", "czwart", "piąt", "szóst", "siódm", "ósm")


_WIDTHS = re.compile(
    r"(?:\b(?:odczyt(?:y)?\s+)?szerokości(?:\s+desek|\s+listew|\s+płyt)?"
    rf"|^na liście (?:są|wymieniono) (?P<count>{_COUNT}) {_WORD}|^(?:porównaj szerokość|wymiary szerokości)(?: (?P<measure_count>{_COUNT}))?(?: {_WORD}){{1,5}})\s*:\s*",
    re.I,
)
_WIDTH = re.compile(
    rf"(?:^|[,;]\s*|\s+(?:i|oraz)\s+)(?P<label>{_WORD}(?:\s+{_WORD}){{0,3}}?)"
    rf"\s+(?:o\s+szerokości\s+)?{_LENGTH}",
    re.I,
)
_WIDTH_CHANGE = re.compile(
    rf"\b(?:poszerz\w*|zwę[żz]\w*|zmieniam)\s+(?P<label>{_WORD}(?:\s+{_WORD}){{0,3}}?)"
    rf"\s+(?:do|na)\s+{_LENGTH}",
    re.I,
)
_WIDTH_REPLACEMENT = re.compile(
    rf"\b(?:deskę|listwę|płytę)\s+(?P<label>{_WORD})\s+(?:wymieniliśm[yi]\s+na|wymieniono[.!]\s+(?:aktualnie|teraz) ma)\s+{_LENGTH}",
    re.I,
)
_WIDTH_NAMED_REPLACEMENT = re.compile(
    rf"^(?P<label>{_WORD}(?:\s+{_WORD}){{0,3}}?)\s+wymieniono\s+na\s+(?P<replacement>{_WORD})\s+"
    rf"o\s+szerokości\s+{_LENGTH}",
    re.I,
)
_WIDTH_REMEASUREMENT = re.compile(
    rf"^(?:korekta(?: pomiaru)?:\s*)?szerokość (?:deski |płytki |listwy )?"
    rf"(?P<label>{_WORD}(?:\s+{_WORD}){{0,2}}?) (?:to|wynosi) {_LENGTH}[.!]",
    re.I,
)
_WIDTH_OBJECT_REPLACED = re.compile(
    rf"^(?:wymieniono|zastąpiono) (?P<label>{_WORD}(?:\s+{_WORD}){{0,2}}?) "
    rf"na (?P<replacement>{_WORD}) (?:o szerokości|mierzącą|mierzący) {_LENGTH}[.!]",
    re.I,
)
_WIDTH_REPEAT = re.compile(
    r"\b(?:ponów porównanie i wybór|wskaż nowy wynik porównania)\b", re.I
)
_WIDTH_QUERY = re.compile(
    r"\b(?P<widest>najszer\w*|największ[ąa]\s+szerokość)\b|\b(?:najwęż\w*|najmniejsz[ąa]\s+szerokość)\b",
    re.I,
)
_INTERVAL_EDGE = (
    r"włącznie|włączona|wyłącznie|wyłączona|bez (?:punktu granicznego|granicy)"
)
_INTERVAL_SAMPLES = (
    r"(?:próbka |próbki:?\s*)(?P<items>[^?!\n]{3,260}?)[.!] "
    r"(?:wypisz|wskaż) (?:spełniające zakres|pasujące próbki|dopuszczone(?: próbki)?)[.!?]?"
)
_INTERVAL_SOURCE = re.compile(
    rf"(?:(?:obowiązuje )?zakres|dopuszczam(?:y)? długość) od (?P<lower>{_NUMBER}) (?P<lower_unit>mm|cm|m) "
    rf"(?P<lower_edge>{_INTERVAL_EDGE}) do (?P<less>mniej niż )?"
    rf"(?P<upper>{_NUMBER}) (?P<upper_unit>mm|cm|m)(?: (?P<upper_edge>{_INTERVAL_EDGE}))?[.!] "
    rf"{_INTERVAL_SAMPLES}",
    re.I,
)
_INTERVAL_STRICT_LOWER = re.compile(
    rf"(?:dopuszczam|dopuszczamy|warunek to:) powyżej (?P<lower>{_NUMBER}) "
    rf"(?P<lower_unit>mm|cm|m) (?:oraz|i) do (?P<upper>{_NUMBER}) "
    rf"(?P<upper_unit>mm|cm|m) (?P<upper_edge>{_INTERVAL_EDGE})[.!] {_INTERVAL_SAMPLES}",
    re.I,
)
_INTERVAL_EXPLICIT = re.compile(
    rf"(?:jako pasujące przyjmij elementy dłuższe od|dopuszczam próbki szersze niż) "
    rf"(?P<lower>{_NUMBER}) (?P<lower_unit>mm|cm|m) i (?:nie dłuższe od|najwyżej) "
    rf"(?P<upper>{_NUMBER}) (?P<upper_unit>mm|cm|m)[.!] (?P<items>[^.!?]+)"
    r"[.!] (?:które pasują|wskaż, które pasują)[.!?]?",
    re.I,
)
_INTERVAL_VALUE_UPDATE = re.compile(
    rf"teraz (?P<lower>{_NUMBER}) (?P<lower_unit>mm|cm|m) (?:także|też) "
    rf"(?:może wejść|dopuszczamy), (?:ale|zaś|a) (?P<upper>{_NUMBER}) "
    r"(?P<upper_unit>mm|cm|m) wykluczamy[.!] (?:podaj listę ponownie|które pasują)[.!?]?",
    re.I,
)
_INTERVAL_ITEM = re.compile(
    rf"(?P<item>[A-Z][A-Z0-9-]{{0,8}})(?: ma)? {_LENGTH}",
    re.I,
)
_INTERVAL_UPDATE = re.compile(
    r"(?:zamień zasady dotyczące krańców:\s*)?"
    rf"(?:teraz )?(?:dolna granica|dolny(?: kraniec)?) (?:od teraz |jest )?(?P<lower_edge>{_INTERVAL_EDGE}), "
    rf"górn[ay](?: (?:granica|kraniec))? (?:jest )?(?P<upper_edge>{_INTERVAL_EDGE})[.!] "
    r"(?:(?:wypisz|wskaż) (?:ponownie|aktualny zestaw)|podaj listę jeszcze raz)[.!?]?",
    re.I,
)


_UNCERTAIN = re.compile(
    r"\b(?:około|maksymalnie|co najmniej|co najwyżej|chyba|albo|nie wiem|nie znam)\b",
    re.I,
)
_NO_CALCULATION = re.compile(
    r"\bnie\s+(?:licz|obliczaj|przeliczaj|podawaj\s+wyniku)\b", re.I
)
_SCALES = {"mm": -1, "cm": 0, "m": 2}


_COUNTED_SEQUENCE = re.compile(
    rf"\bzużycie\s+(?P<item>{_WORD})\s+w\s+(?P<groups>{_COUNT}) (?:aktywnych )?grupach?\s+"
    rf"(?:to|wynosi)\s+(?P<values>[0-9]+(?:, [0-9]+){{0,6}} i [0-9]+)\.",
    re.I,
)
_MEAN = re.compile(r"\b(?:jaka jest|podaj|oblicz) średni[ąa]\b", re.I)
_COUNT_DELTA = re.compile(
    rf"(?P<ordinal>pierwszej|drugiej|trzeciej|czwartej|piątej|szóstej|siódmej|ósmej) "
    rf"grupie (?P<operation>dolicz|odejmij)(?: jeszcze)? (?P<delta>jedną|{_COUNT}) "
    rf"(?P<item>{_WORD})[.!]",
    re.I,
)
_ORDINALS = (
    "pierwszej",
    "drugiej",
    "trzeciej",
    "czwartej",
    "piątej",
    "szóstej",
    "siódmej",
    "ósmej",
)
_PLACES = re.compile(
    r"\bdo (?P<places>jednego miejsca|dwóch miejsc|trzech miejsc)(?: po przecinku)?\b",
    re.I,
)
_PRECISION = {"jednego miejsca": 1, "dwóch miejsc": 2, "trzech miejsc": 3}
_ROUNDING = re.compile(r"\b(?:zaokrągl|po przecinku|do \w+ miejsc)", re.I)
_SERIES_NUMBER = rf"-?{_NUMBER}"
_SERIES_VALUES = (
    rf"{_SERIES_NUMBER}(?:, {_SERIES_NUMBER}){{0,6}}(?:, | i ){_SERIES_NUMBER}"
)
_MEDIAN_SOURCE = re.compile(
    rf"(?:(?:(?P<count>{_COUNT}) )?(?:wyniki|wyników) {_WORD}: |zapisane odczyty to )"
    rf"(?P<values>{_SERIES_VALUES})(?: jednostek)?[.!] "
    r"(?:(?:oblicz|podaj) medianę(?: i (?:krótko )?pokaż dane środkowe)?"
    r"|jaka jest mediana(?: tego szeregu)?)[.!?]?",
    re.I,
)
_MEDIAN_REMOVE = re.compile(
    rf"wynik (?P<value>{_SERIES_NUMBER}) (?:był zdublowany|był duplikatem|jest kopią)"
    r" i (?:znika z listy|usuwamy z listy)[.!] "
    r"(?:podaj|oblicz) medianę(?:, reszta danych zostaje)?[.!?]?",
    re.I,
)
_MEDIAN_DELETE_DUPLICATE = re.compile(
    rf"(?:skreśl|usuń) wynik (?P<value>{_SERIES_NUMBER}) jako duplikat "
    r"i (?:podaj|oblicz) medianę(?: jeszcze raz| ponownie)?[.!?]?",
    re.I,
)
_MEASURE_UNITS = {
    "ml": ("volume", 0),
    "l": ("volume", 3),
    "g": ("mass", 0),
    "kg": ("mass", 3),
}
_MEASURE_UNIT = "|".join(_MEASURE_UNITS)
_MEASURED_MEAN = re.compile(
    rf"zużyto (?P<values>{_SERIES_VALUES}) (?P<unit>{_MEASURE_UNIT}) {_WORD} "
    rf"w (?P<count>{_COUNT}) (?:pomiarach|próbach)[.!] "
    r"(?:(?:odrzuć|pomiń) niewykonaną [^\W\d_]+ próbę i )?"
    r"(?:podaj|oblicz) średnią[.!?]?",
    re.I,
)
_MEASURED_MEAN_COMPLETE = re.compile(
    rf"wykonano (?P<count>{_COUNT}) (?:pomiary|pomiarów) zużycia:\s*"
    rf"(?P<values>{_SERIES_VALUES}) (?P<unit>{_MEASURE_UNIT})[.!] "
    r"(?:podaj|oblicz) średnią(?: bez brakującej [^\W\d_]+ próby)?[.!?]?",
    re.I,
)
_MEASURED_MEAN_DELTA = re.compile(
    r"(?P<verb>zwiększ|zmniejsz) (?:zapis |wartość )?"
    r"(?P<ordinal>pierwszego|drugiego|trzeciego|czwartego|piątego|szóstego|siódmego|ósmego) "
    rf"(?:pomiaru|odczytu) o (?P<amount>{_NUMBER}) (?P<unit>{_MEASURE_UNIT})[.!] "
    r"(?:podaj|oblicz) średnią(?: tych samych prób)?"
    rf"(?: {_PLACES.pattern})?[.!?]?",
    re.I,
)


_MEASURED_MEAN_RECORDED_BIAS = re.compile(
    r"(?P<ordinal>pierwszy|drugi|trzeci|czwarty|piąty|szósty|siódmy|ósmy) "
    rf"(?:pomiar|odczyt) (?P<verb>zawyżono|zaniżono) o (?P<amount>{_NUMBER}) "
    rf"(?P<unit>{_MEASURE_UNIT})[.!] (?:podaj|oblicz) (?:nową )?średnią"
    rf"(?: (?:z dokładnością )?{_PLACES.pattern})?[.!?]?",
    re.I,
)
_DISTRIBUTION = re.compile(
    rf"(?:z|mamy) (?P<stock>{_COUNT}) (?P<item>{_WORD})[:,]? (?P<reserve>{_COUNT}) odkładamy[.!] "
    rf"resztę dzielimy równo na (?P<groups>{_COUNT}) (?P<group>{_WORD})[.!] "
    rf"ile (?P=item) w każdej\?",
    re.I,
)
_CLOSED_GROUP = re.compile(
    rf"jedną pełną (?P<group>{_WORD}) (?:zamknęliśmy|odłożyliśmy) na zapas[.!] "
    rf"ile (?P<item>{_WORD}) jest w (?:otwartych|pozostałych)\?",
    re.I,
)
_DAYS = r"poniedziałek|wtorek|środę|czwartek|piątek|sobotę|niedzielę"
_COUNT_CELL = r"[0-9]{1,6}"
_DAY_TABLE = re.compile(
    rf"w(?:e)? (?P<day1>{_DAYS}) było (?P<a1>{_COUNT_CELL}) (?P<kind>{_WORD}) dla (?P<scope>{_WORD}) "
    rf"(?P<a>[A-Z]) i (?P<b1>{_COUNT_CELL}) dla (?P<b>[A-Z])[.!] "
    rf"w(?:e)? (?P<day2>{_DAYS}) (?P=a) (?P<a2>{_COUNT_CELL}), (?P=b) (?P<b2>{_COUNT_CELL})[.!] "
    rf"ile (?P=kind) dla (?P<asked>[A-Z]) w oba dni\?",
    re.I,
)
_DAY_MOVE = re.compile(
    rf"w(?:e)? (?P<day>{_DAYS}) (?P<count>{_COUNT}) (?P<kind>{_WORD}) by(?:ło|ły) błędnie w "
    r"(?P<from>[A-Z]), przenieś je do (?P<to>[A-Z])[.!] podaj poprawn[ąy] "
    rf"(?P=day)[.!]?",
    re.I,
)
_DAY_SUM = re.compile(
    rf"(?:a teraz |teraz )?ile (?:(?P<kind>{_WORD}) dla )?(?P<column>[A-Z]) (?:po dwóch dniach|w oba dni)\?",
    re.I,
)


_COUNT_KINDS = {
    "wpis": "wpisów",
    "wpisy": "wpisów",
    "zgłoszenie": "zgłoszeń",
    "zgłoszenia": "zgłoszeń",
    "bilet": "biletów",
    "bilety": "biletów",
}

_PACK_COUNTS = re.compile(
    rf"(?:są|mam[y]?|w {_WORD} jest|{_WORD} ma|w {_WORD} mamy|do {_WORD} kupiono) (?P<a_count>{_COUNT}) (?:wielopak\w*|opakowa\w+|paczk\w*|paczek) "
    rf"(?P<a>{_WORD}) po (?P<a_size>{_COUNT})(?: sztuk)? "
    rf"i (?P<b_count>{_COUNT}) (?:wielopak\w*|opakowa\w+|paczk\w*|paczek) "
    rf"(?P<b>{_WORD}) po (?P<b_size>{_COUNT})(?: sztuk)?[.!] "
    rf"ile (?:jest )?(?P<pick>{_WORD})(?: sztuk)?\?",
    re.I,
)
_PACK_COLOR_COUNTS = re.compile(
    rf"(?:mam[y]?|są) (?P<a_count>{_COUNT}) (?P<a>{_WORD}) opakowa\w+, "
    rf"po (?P<a_size>{_COUNT}) sztuk każd[ey], (?:a także|i|oraz) "
    rf"(?P<b_count>{_COUNT}) (?P<b>{_WORD})(?: opakowa\w+)?, "
    rf"po (?P<b_size>{_COUNT}) sztuk każd[ey][.!] "
    rf"(?:oblicz|policz) tylko (?P<pick>{_WORD}) sztuki[.!?]?",
    re.I,
)
_PACK_EXCEPTION = re.compile(
    rf"w ostatnim wielopaku (?P<item>{_WORD}) było tylko (?P<count>{_COUNT}), "
    r"a pozostałe są bez zmiany[.!] ile sztuk łącznie\?",
    re.I,
)
_PACK_NAMED_EXCEPTION = re.compile(
    rf"(?:tylko )?ostatnie (?P<item>{_WORD}) opakowanie "
    rf"(?:ma tylko|zawiera) (?P<count>{_COUNT})(?: sztuk)?[.!] "
    r"ile (?:jest )?sztuk (?:(?:obu kolorów )?razem|wszystkich kolorów łącznie)\?",
    re.I,
)
_PACK_REPLACEMENT = re.compile(
    rf"jedna (?P<item>{_WORD}) paczka (?:ma|zawiera) "
    rf"(?P<count>{_COUNT})(?: sztuki| sztuk)? zamiast (?P<old>{_COUNT})[.!] "
    r"ile (?:teraz )?(?:sztuk (?:obu kolorów|razem|łącznie)|po korekcie obu kolorów razem)[.!?]?",
    re.I,
)
_PACK_TAKE = re.compile(
    rf"(?:oddaliśm[yi]|zużyliśm[yi]|wydano) (?P<count>{_COUNT}) (?P<kind>{_WORD})(?: (?:sztuki|sztuk|elementów|osobno))?[.!] "
    rf"(?:podaj pozostałe (?P<a>{_WORD}) i (?P<b>{_WORD}) oddzielnie"
    r"|podaj osobno(?:,)? ile zostało obu kolorów"
    r"|podaj (?:osobno pozostałe liczby obu kolorów|liczby obu kolorów, które pozostały)|podaj pozostałe sztuki osobno dla każdego koloru|wypisz ile zostało osobno)[.!?]?",
    re.I,
)


def _decimal(value: str) -> Decimal:
    return Decimal(value.replace(",", "."))


def _length_in_cm(match: re.Match[str]) -> Decimal:
    return _decimal(match["value"]).scaleb(_SCALES[match["unit"].casefold()])


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _polish(value: Decimal) -> str:
    return _number(value).replace(".", ",")


def _rate_key(text: str) -> str:
    text = text.casefold()
    if text.startswith("zwykł"):
        return "normaln"
    for key in ("krajow", "zagraniczn", "normaln", "ulgow"):
        if text.startswith(key):
            return key
    return re.sub(r"(?:ych|ymi|e)$", "", text)


def _length_key(text: str) -> str:
    if re.search(r"\bdłu[gż]\w*", text, re.I):
        return "dług"
    if re.search(r"\bkrót(?:k|sz)\w*", text, re.I):
        return _SHORT_LENGTH_KEY
    return ""


@dataclass(frozen=True)
class _Term:
    count: int
    value: Decimal

    @property
    def expression(self) -> str:
        return f"{self.count}*{_number(self.value)}"

    def readable(self, unit: str) -> str:
        return f"{self.count} × {_polish(self.value)} {unit}"


def _read_total_lengths(message: str) -> dict[str, _Term]:
    groups = list(_LENGTH_GROUP.finditer(message))
    if (
        not _LENGTH_TOTAL.search(message)
        or re.search(r"\d", _LENGTH_GROUP.sub("", message))
        or len(groups) != 2
        or len(_LENGTH_VALUE.findall(message)) != len(groups)
    ):
        return {}
    terms = [
        _Term(
            int(m["count"])
            if m["count"].isdecimal()
            else _WORD_COUNTS[m["count"].casefold()],
            _length_in_cm(m),
        )
        for m in groups
    ]
    keys = [_length_key(m["label"]) for m in groups]
    if set(keys) == {"dług", _SHORT_LENGTH_KEY}:
        return dict(zip(keys, terms, strict=True))
    labels = {m["label"].casefold() for m in groups}
    if not any(keys) and len(labels) == 1 and terms[0].value != terms[1].value:
        shorter, longer = sorted(terms, key=lambda term: term.value)
        return {_SHORT_LENGTH_KEY: shorter, "dług": longer}
    return {}


def _length_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    lengths: dict[str, _Term] = {}
    available = None
    for message in turns:
        available = list(_AVAILABLE.finditer(message))
        changes = [
            *list(_LENGTH_CHANGE.finditer(message)),
            *list(_LENGTH_MEASURE_CHANGE.finditer(message)),
        ]
        if current := _read_total_lengths(message):
            lengths = current
        elif (
            lengths
            and len(changes) == 1
            and len(_LENGTH_VALUE.findall(message)) == 1 + len(available)
        ):
            change = changes[0]
            key = _length_key(change["label"])
            lengths[key] = replace(lengths[key], value=_length_in_cm(change))
        elif not (
            lengths
            and len(available) == 1
            and not changes
            and len(_LENGTH_VALUE.findall(message)) == 1
        ):
            lengths = {}
    if not lengths or _OTHER_LENGTH_UNIT.search(turns[-1]):
        return None
    total = "+".join(term.expression for term in lengths.values())
    formula = " + ".join(term.readable("cm") for term in lengths.values())
    if available and _LENGTH_GAP.search(turns[-1]):
        measured = _length_in_cm(available[0])
        difference = f"({total})-{_number(measured)}"

        def render_gap(result: str) -> str:
            result_quantity = result.removeprefix("-")
            if result.startswith("-"):
                return f"Jest o {result_quantity} więcej, niż potrzeba."
            return f"Brakuje {result} ({formula} − {_polish(measured)} cm)."

        return StudioCalculation(difference, "cm", render_gap)
    if available:
        return None
    return StudioCalculation(total, "cm", lambda result: f"{formula} = {result}.")


def _rates_after_message(rates: dict[str, _Term], message: str) -> dict[str, _Term]:
    entries = list(_RATE.finditer(message))
    changes = list(_RATE_CHANGE.finditer(message))
    amount_count = len(_MONEY_VALUE.findall(message))
    if (
        len(entries) >= 2
        and amount_count == len(entries)
        and not re.search(r"\d", _RATE.sub("", message))
    ):
        parsed = {
            _rate_key(match["label"]): _Term(
                int(match["count"]), _decimal(match["value"])
            )
            for match in entries
        }
        return parsed if len(entries) == len(parsed) else {}
    if amendment := _RATE_AMENDMENT.search(message):
        key = _rate_key(amendment["label"])
        if (
            key not in rates
            or _decimal(amendment["old"]) != rates[key].value
            or re.search(r"\d", _RATE_AMENDMENT.sub("", message, count=1))
        ):
            return {}
        rates[key] = replace(rates[key], value=_decimal(amendment["value"]))
        return rates
    if (
        len(changes) == amount_count == 1
        and not re.search(r"\d", _RATE_CHANGE.sub("", message))
        and (key := _rate_key(changes[0]["label"])) in rates
    ):
        rates[key] = replace(rates[key], value=_decimal(changes[0]["value"]))
        return rates
    if (
        entries
        or re.search(r"\d", message)
        or not (_RATE_ONLY.search(message) or _RATE_TOTAL.search(message))
    ):
        return {}
    return rates


def _excludes_rate(text: str) -> bool:
    return bool(
        _RATE_SCOPE_EXCLUSION.search(text) or _RATE_PRICE_EXCLUSION.search(text)
    )


def _rate_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    rates: dict[str, _Term] = {}
    for message in turns:
        rates = _rates_after_message(rates, message)
    if wanted := _RATE_ONLY.search(turns[-1]):
        term = rates.get(_rate_key(wanted["label"]))
        return (
            StudioCalculation(
                term.expression,
                "zł",
                lambda result: f"{term.readable('zł')} = {result}.",
            )
            if term is not None
            else None
        )
    if len(rates) < 2 or not _RATE_TOTAL.search(turns[-1]) or _excludes_rate(turns[-1]):
        return None
    parts = [_polish(_decimal(calculate(term.expression))) for term in rates.values()]
    formula = " + ".join(f"{part} zł" for part in parts)
    expression = "+".join(term.expression for term in rates.values())
    return StudioCalculation(expression, "zł", lambda result: f"{formula} = {result}.")


_GROUP_TEXT_SEPARATOR = re.compile(
    r"(?<=[.!?;])\s{1,32}|\s{1,32}(?:oraz|i|natomiast)\s{1,32}",
    re.I,
)
_GROUP_COMMA_SEPARATOR = re.compile(r",\s{1,32}(?:a\s{1,32})?", re.I)
_RATE_QUESTION = re.compile(
    r"\b(?:ile|jaki|jaka|jaki jest|oblicz|policz|podaj|wylicz|zsumuj)\b", re.I
)
_UNIT_PRICE = re.compile(
    r"\b(?:po|stawk[aię]|cen[ayę]|kosztuje|za (?:sztukę|paczkę|jedn(?:ą|o|ego))|każd\w*)\b",
    re.I,
)
_RATE_SCOPE_EXCLUSION = re.compile(
    r"\b(?:nie|bez|oprócz|zamiast|(?:brak|połow|częś|pomij|poprzedni|alternatyw)\w*)\b",
    re.I,
)
_RATE_PRICE_EXCLUSION = re.compile(
    r"\b(?:raba[tc]|zniżk|dodatk|dopłat|podat|gratis|darmow|promoc)\w*\b",
    re.I,
)
_RATE_VALUE = re.compile(rf"(?<![\w.,-])(?P<amount>{_NUMBER})\s*zł\b", re.I)
_GROUP_SUM_REQUEST = re.compile(
    r"\b(?:łącznie|łączn\w* koszt|razem|w sumie|sumę (?:obu|po korekcie))\b",
    re.I,
)
_GROUP_WHOLE_SCOPE = re.compile(
    r"\b(?:ob(?:ie|ydw\w*|u|a)|wszystk\w*|cał\w*)\b",
    re.I,
)
_PRICE_ADJUST = re.compile(
    r"\b(?:teraz|odtąd|(?:now|korek[tc]|skoryg|popraw|zmien|zmian|podnos|obniż)\w*|wynosi|jednak)\b",
    re.I,
)
# Nouns common to the rows ("kartony", "bilety" etc.) fall out of the set
# difference. Grammatical glue must not become an identifier by position.
_RATE_STOP = set(
    "w na od po do dla za a i to sztuka sztuk sztuki pojemnik każda każdej każdą "
    "każdy każde jest są cena stawka kosztuje kosztują zł netto brutto ma mamy "
    "kupiono zamówiono pakiet pakiety pakietów paczka paczkę paczki paczek "
    "opakowania opakowań pudełka pudełek razy koszty koszt kwota wynosi liczba".split()
)


def _requests_group_total(text: str) -> bool:
    return bool(_GROUP_SUM_REQUEST.search(text) or _GROUP_WHOLE_SCOPE.search(text))


def _split_rate_groups(text: str) -> list[str]:
    clauses: list[str] = []
    position = 0
    word_separator = _GROUP_TEXT_SEPARATOR.search(text)
    comma_separator = _GROUP_COMMA_SEPARATOR.search(text)
    while True:
        separator = min(
            (match for match in (word_separator, comma_separator) if match is not None),
            key=lambda match: match.start(),
            default=None,
        )
        if separator is None:
            clauses.append(text[position:])
            return clauses
        clauses.append(text[position : separator.start()])
        position = separator.end()
        if word_separator is not None and word_separator.start() < position:
            word_separator = _GROUP_TEXT_SEPARATOR.search(text, position)
        if comma_separator is not None and comma_separator.start() < position:
            comma_separator = _GROUP_COMMA_SEPARATOR.search(text, position)


def _rate_words(text: str) -> set[str]:
    return {
        re.sub(r"(?:ych|ich|ymi|imi|ego|ą|ie|e|a)$", "", token)
        for token in re.findall(_WORD, text.casefold())
        if token not in _RATE_STOP and token not in _WORD_COUNTS
    }


@dataclass(frozen=True)
class _NamedRate:
    labels: frozenset[str]
    term: _Term


def _rate_rows(facts: str) -> list[_NamedRate]:
    rows: list[_NamedRate] = []
    if _excludes_rate(facts) or len(_RATE_VALUE.findall(facts)) != 2:
        return rows
    # Within a row a comma may introduce its price or its counted quantity.
    facts = re.sub(
        r",\s++(?=(?:po\s++\d|(?:liczba|liczebność|ilość)\s*+:?\s*+\d))",
        " ",
        facts,
        flags=re.I,
    )
    clauses = _split_rate_groups(facts)
    for clause in clauses:
        price = _RATE_VALUE.search(clause)
        if price is None:
            if re.search(r"\d", clause):
                return []
            continue
        rest = clause[: price.start()] + clause[price.end() :]
        counts = list(re.finditer(rf"\b{_COUNT}\b", rest, re.I))
        if len(counts) != 1 or not _UNIT_PRICE.search(clause):
            return []
        count = counts[0]
        terms = rest[: count.start()] + rest[count.end() :]
        if re.search(r"\d", terms):
            return []
        rows.append(
            _NamedRate(
                frozenset(_rate_words(terms)),
                _Term(_count(count[0]), _decimal(price["amount"])),
            )
        )
    return rows if len(rows) == 2 else []


def _matched_rows(words: str, rows: list[_NamedRate]) -> list[int]:
    mentioned = _rate_words(words)
    return [
        i for i, row in enumerate(rows) if mentioned & (row.labels - rows[1 - i].labels)
    ]


def _adjust_named_rate(facts: str, rows: list[_NamedRate]) -> list[_NamedRate]:
    price = _RATE_VALUE.search(facts)
    selected = _matched_rows(facts, rows)
    if (
        not price
        or len(selected) != 1
        or _excludes_rate(facts)
        or re.search(r"\d", facts[: price.start()] + facts[price.end() :])
        or not _UNIT_PRICE.search(facts)
        or not _PRICE_ADJUST.search(facts)
    ):
        return []
    i = selected[0]
    rows[i] = replace(
        rows[i], term=replace(rows[i].term, value=_decimal(price["amount"]))
    )
    return rows


def _bound_rate_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    """Bind a unit price and count locally, then resolve scope from the question."""
    rows: list[_NamedRate] = []
    query = ""
    for turn in turns:
        intent = _RATE_QUESTION.search(turn)
        if intent is None:
            rows = []
            continue
        facts, query = turn[: intent.start()], turn[intent.start() :]
        if re.search(rf"\b{_COUNT}\b|\d", query, re.I) or _excludes_rate(query):
            rows = []
            continue
        source = _rate_rows(facts)
        if source:
            rows = source
        elif rows and facts.strip(" .,:;"):
            rows = _adjust_named_rate(facts, rows)
    if not rows:
        return None
    selected = _matched_rows(query, rows)
    if len(selected) == 1:
        terms = [rows[selected[0]].term]
    elif _requests_group_total(query):
        terms = [row.term for row in rows]
    else:
        return None
    if not re.search(
        r"\b(?:koszt\w*|kwot\w*|zapłac\w*|cen\w*|sum\w*|należ\w*|łącznie|razem|całość)\b",
        query,
        re.I,
    ):
        return None
    formula = " + ".join(t.readable("zł") for t in terms)
    return StudioCalculation(
        "+".join(t.expression for t in terms),
        "zł",
        lambda result: f"{formula} = {result}.",
    )


_EQUAL_GROUPS = re.compile(
    rf"\b(?P<groups>{_COUNT}) (?:rodzaje|typy|warianty) (?P<kind>{_WORD}) po "
    rf"(?P<count>{_COUNT}) (?P<unit>{_WORD})\b",
    re.I,
)
_INDIVIDUAL_COST = re.compile(rf"(?P<value>{_NUMBER}) zł za (?P<unit>{_WORD})", re.I)
_MISSING_SECOND = re.compile(
    r"cen[ayę] drug\w+(?: \w+)? brak|brak ceny drug\w+|cen[ayę] drug\w+ (?:nie podano|nie znamy)",
    re.I,
)
_SECOND_UNIT_COST = re.compile(
    rf"(?:drugi (?:rodzaj|typ|wariant)|druga (?:grupa|pozycja)) "
    rf"(?:koszt(?:uje|ował[ao]?)|ma cenę) (?:teraz |jednak )?(?:po )?(?P<value>{_NUMBER}) zł",
    re.I,
)


def _completed_unit_cost(turns: Sequence[str]) -> StudioCalculation | None:
    """A missing second unit price may be supplied by a later user turn."""
    if len(turns) < 2:
        return None
    previous, current = turns[-2:]
    request = _RATE_QUESTION.search(current)
    if (
        request is None
        or not _requests_group_total(current[request.start() :])
        or _excludes_rate(current)
    ):
        return None
    change = _SECOND_UNIT_COST.fullmatch(current[: request.start()].strip(" .,:;"))
    source = _EQUAL_GROUPS.search(previous)
    known = _INDIVIDUAL_COST.search(previous)
    if not change or not source or not known or not _MISSING_SECOND.search(previous):
        return None
    if (
        _count(source["groups"]) != 2
        or len(_MONEY_VALUE.findall(previous)) != 1
        or re.search(
            r"\b(?:nie koszt\w*|darmow\w*|promoc\w*|raba[tc]\w*|zniżk\w*)\b",
            previous,
            re.I,
        )
    ):
        return None
    if re.search(r"\d", _INDIVIDUAL_COST.sub("", _EQUAL_GROUPS.sub("", previous))):
        return None
    if known["unit"].casefold().rstrip("ieęay") != source["unit"].casefold().rstrip(
        "ieęay"
    ) or not re.search(
        r"\b(?:jedn\w*|pierwsz\w*)\b", previous[source.end() : known.start()], re.I
    ):
        return None
    count = _count(source["count"])
    terms = [_Term(count, _decimal(m["value"])) for m in (known, change)]
    formula = " + ".join(t.readable("zł") for t in terms)
    return StudioCalculation(
        "+".join(t.expression for t in terms),
        "zł",
        lambda result: f"{formula} = {result}.",
    )


def _rate_group(text: str) -> str:
    text = text.casefold()
    return _RATE_GROUP_ACCUSATIVES.get(text, text)


def _apply_relative_rate_update(
    source: re.Match[str],
    update: re.Match[str],
    primary_group: str,
    groups: list[_Term],
) -> StudioCalculation | None:
    index = int(update["range"].casefold() == "droższą")
    current = groups[index]
    new_rate = _decimal(update["new"])
    direction = (update.groupdict().get("direction") or "").casefold()
    if (
        _RATE_KINDS[source["kind"].casefold()] != update["kind"].casefold()
        or _decimal(update["old"]) != current.value
        or primary_group != update["group"].casefold()
        or (direction == "spada" and new_rate >= current.value)
        or (direction == "rośnie" and new_rate <= current.value)
    ):
        return None
    groups[index] = replace(current, value=new_rate)
    parts = " + ".join(f"({term.readable('zł')})" for term in groups)
    return StudioCalculation(
        "+".join(term.expression for term in groups),
        "zł",
        lambda result: f"Razem {result}: {parts}.",
    )


def _relative_rate_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    source = _RELATIVE_RATE.fullmatch(turns[-1])
    update = None
    if source is None and len(turns) > 1:
        source = _RELATIVE_RATE.fullmatch(turns[-2])
        update = _RELATIVE_RATE_UPDATE.fullmatch(
            turns[-1]
        ) or _RELATIVE_RATE_REPLACE.fullmatch(turns[-1])
        if source is None or update is None:
            return None
    if source is None:
        return None
    primary_group = _rate_group(source["a_group"])
    if source["b_group"] and primary_group != _rate_group(source["b_group"]):
        return None
    pick = _RELATIVE_RATE_PICK.fullmatch(source["query"])
    if pick is None:
        return None
    groups = sorted(
        (_Term(_count(source[f"{key}_count"]), _decimal(source[key])) for key in "ab"),
        key=lambda term: term.value,
    )
    if groups[0].value == groups[1].value:
        return None
    if update is None:
        term = groups[int(pick["range"].casefold().startswith("droż"))]
        return StudioCalculation(
            term.expression, "zł", lambda result: f"{term.readable('zł')} = {result}."
        )
    return _apply_relative_rate_update(source, update, primary_group, groups)


_FEE_SCOPE = re.compile(r"\b(?P<modifier>z|bez)\s+(?P<accessory>[^\W\d_]+)\b", re.I)
_FEE_RATE = re.compile(rf"\bpo\s+(?P<rate>{_NUMBER})\s*zł\b", re.I)
_FEE_UPDATE_RATE = re.compile(rf"\b(?P<rate>{_NUMBER})\s*zł\b", re.I)
_FEE_COUNT = re.compile(rf"\b{_COUNT}\b", re.I)
_FEE_CUE = re.compile(r"\b(?:koszt\w*|opłat\w*|wynajem|wynajęt\w*|stawk\w*)\b", re.I)
_FEE_SELECT = re.compile(r"\b(?:sam(?:ego|ych|ej)|wyłącznie|tylko)\b", re.I)
_FEE_TOTAL = re.compile(r"\b(?:cał[ąyaę][a-z]*|łączn[ąaye]|razem|wszystkie)\b", re.I)
_FEE_TERM_SPLIT = re.compile(r",\s{1,32}|\s{1,32}(?:oraz|i)\s{1,32}", re.I)
_FEE_HYPOTHETICAL = re.compile(r"\b(?:jeśli|jeżeli|gdyby|może|propon\w*)\b", re.I)


def _clause_parts(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[.!?](?:\s+|$)", text) if part.strip()]


def _fee_scope(text: str) -> tuple[str, bool] | None:
    scopes = list(_FEE_SCOPE.finditer(text))
    if len(scopes) != 1:
        return None
    match = scopes[0]
    with_accessory = match["modifier"].casefold() == "z"
    label = match["accessory"].casefold()
    # Bind both sides of a with/without pair to the same accessory after
    # its instrumental/genitive ending. Preserve indeclinable labels.
    if with_accessory:
        label = label.removesuffix("em")
    else:
        label = label.removesuffix("u").removesuffix("a")
    return (label, with_accessory) if len(label) >= 3 else None


def _fee_terms(text: str) -> tuple[str, dict[bool, _Term]] | None:
    parts = _FEE_TERM_SPLIT.split(text)
    terms = {}
    accessory = None
    if len(parts) != 2 or not _FEE_CUE.search(text) or _FEE_HYPOTHETICAL.search(text):
        return None
    for part in parts:
        classified = _fee_scope(part)
        amounts = list(_FEE_RATE.finditer(part))
        remainder = _FEE_RATE.sub("", part)
        counts = list(_FEE_COUNT.finditer(remainder))
        if classified is None or len(amounts) != 1 or len(counts) != 1:
            return None
        label, included = classified
        if (accessory is not None and label != accessory) or included in terms:
            return None
        if re.search(r"\d", _FEE_COUNT.sub("", remainder)):
            return None
        accessory = label
        terms[included] = _Term(_count(counts[0][0]), _decimal(amounts[0]["rate"]))
    return (accessory, terms) if accessory is not None else None


def _accessory_fee_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    initial = turns[-1]
    correction = []
    if len(turns) > 1 and _FEE_TOTAL.search(turns[-1]):
        initial, correction = turns[-2], _clause_parts(turns[-1])
    *facts, query = _clause_parts(initial) or [""]
    if not facts or not _FEE_CUE.search(query) or not _FEE_SELECT.search(query):
        return None
    source = _fee_terms(" ".join(facts))
    selected = _fee_scope(query)
    if source is None or selected is None or selected[0] != source[0]:
        return None
    accessory, terms = source
    if not correction:
        term = terms[selected[1]]
        return StudioCalculation(
            term.expression, "zł", lambda result: f"{term.readable('zł')} = {result}."
        )
    if len(correction) != 2 or _FEE_HYPOTHETICAL.search(" ".join(correction)):
        return None
    change, total_query = correction
    changed_group = _fee_scope(change)
    amounts = list(_FEE_UPDATE_RATE.finditer(change))
    if changed_group is None or changed_group[0] != accessory or len(amounts) != 1:
        return None
    if not _FEE_CUE.search(change) or not _FEE_CUE.search(total_query):
        return None
    if re.search(r"\d", _FEE_UPDATE_RATE.sub("", change) + total_query):
        return None
    index = changed_group[1]
    terms[index] = replace(terms[index], value=_decimal(amounts[0]["rate"]))
    expression = "+".join(term.expression for term in terms.values())
    parts = " + ".join(f"({term.readable('zł')})" for term in terms.values())
    return StudioCalculation(
        expression, "zł", lambda result: f"Razem {result}: {parts}."
    )


def _width_key(label: str) -> str:
    return label.casefold().rstrip("aąęy")


def _initial_widths(
    message: str, header: re.Match[str]
) -> dict[str, tuple[str, Decimal]] | None:
    fields = message[header.end() :].split(". ", 1)[0].rstrip(".?!")
    matches = list(_WIDTH.finditer(fields))
    if not 2 <= len(matches) <= 6 or _WIDTH.sub("", fields).strip(" ,;"):
        return None
    if header["count"] and (
        _count(header["count"]) != len(matches)
        or not re.search(r"\bo szerokości\b", fields, re.I)
    ):
        return None
    if header["measure_count"] and _count(header["measure_count"]) != len(matches):
        return None
    widths = {
        _width_key(match["label"]): (match["label"], _length_in_cm(match))
        for match in matches
    }
    return widths if len(widths) == len(matches) else None


def _update_widths(
    widths: dict[str, tuple[str, Decimal]],
    message: str,
    update: re.Match[str],
) -> bool:
    key = _width_key(update["label"])
    if key not in widths or len(_LENGTH_VALUE.findall(message)) != 1:
        return False
    label = widths[key][0]
    replacement = update.groupdict().get("replacement")
    if (
        update.re is _WIDTH_NAMED_REPLACEMENT
        and replacement
        and replacement[0].isupper()
    ):
        replacement_key = _width_key(replacement)
        if replacement_key in widths and replacement_key != key:
            return False
        del widths[key]
        key, label = replacement_key, replacement
    widths[key] = (label, _length_in_cm(update))
    return True


def _find_width_update(message: str) -> re.Match[str] | None:
    return (
        _WIDTH_CHANGE.search(message)
        or _WIDTH_REPLACEMENT.search(message)
        or _WIDTH_NAMED_REPLACEMENT.search(message)
        or _WIDTH_REMEASUREMENT.match(message)
        or _WIDTH_OBJECT_REPLACED.match(message)
    )


def _width_message_state(
    widths: dict[str, tuple[str, Decimal]],
    last_question: re.Match[str] | None,
    message: str,
) -> tuple[dict[str, tuple[str, Decimal]], re.Match[str] | None] | None:
    queried = list(_WIDTH_QUERY.finditer(message))
    if len(queried) > 1:
        return None
    if header := _WIDTHS.search(message):
        initial = _initial_widths(message, header)
        if initial is None:
            return None
        widths, last_question = initial, None
    elif widths and (update := _find_width_update(message)):
        if not _update_widths(widths, message, update):
            return None
    elif not queried or _LENGTH_VALUE.search(message):
        widths, last_question = {}, None
    return widths, queried[0] if queried else last_question


def _read_width_history(
    turns: Sequence[str],
) -> tuple[dict[str, tuple[str, Decimal]], re.Match[str] | None] | None:
    state: tuple[dict[str, tuple[str, Decimal]], re.Match[str] | None] = ({}, None)
    for message in turns:
        updated = _width_message_state(*state, message)
        if updated is None:
            return None
        state = updated
    return state


def _width_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    history = _read_width_history(turns)
    if history is None:
        return None
    widths, last_question = history
    question = _WIDTH_QUERY.search(turns[-1])
    if question is None and _WIDTH_REPEAT.search(turns[-1]):
        question = last_question
    if not widths or question is None:
        return None
    label, amount = (max if question["widest"] else min)(
        widths.values(), key=lambda item: item[1]
    )
    if sum(value == amount for _, value in widths.values()) != 1:
        return None
    comparison = (
        "Największa szerokość" if question["widest"] else "Najmniejsza szerokość"
    )
    choices = ", ".join(
        f"{name} {_polish(value)} cm" for name, value in widths.values()
    )
    return StudioCalculation(
        _number(amount),
        "cm",
        lambda result: f"{comparison}: {label}, {result}. Porównanie: {choices}.",
    )


def _interval_choices(items: str) -> list[tuple[str, Decimal]]:
    choices = []
    for item in re.split(r", | i | oraz ", items, maxsplit=7, flags=re.I):
        match = _INTERVAL_ITEM.fullmatch(item)
        if match is None:
            return []
        choices.append((match["item"], _length_in_cm(match)))
    return choices


def _updated_interval_edges(
    followups: Sequence[str], lower: Decimal, upper: Decimal, edges: tuple[str, str]
) -> tuple[str, str] | None:
    for followup in followups:
        if update := _INTERVAL_UPDATE.fullmatch(followup):
            edges = (update["lower_edge"], update["upper_edge"])
        elif bounded_update := _INTERVAL_VALUE_UPDATE.fullmatch(followup):
            updated_limits = tuple(
                _decimal(bounded_update[key]).scaleb(
                    _SCALES[bounded_update[f"{key}_unit"].casefold()]
                )
                for key in ("lower", "upper")
            )
            if updated_limits != (lower, upper):
                return None
            edges = (_INCLUSIVE_WORD, "wyłącznie")
        else:
            return None
    return edges


def _interval_source_edges(source: re.Match[str]) -> tuple[str, str] | None:
    # Endpoints must be stated. "Do" alone does not say if the end belongs.
    source_edges = source.groupdict()
    explicit = "upper_edge" not in source_edges
    if not explicit and bool(source_edges.get("less")) == bool(
        source_edges["upper_edge"]
    ):
        return None
    return (
        source_edges.get("lower_edge") or "",
        _INCLUSIVE_WORD if explicit else source_edges["upper_edge"] or "",
    )


def _interval_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    match = _measurement_source(
        turns, _INTERVAL_SOURCE, _INTERVAL_STRICT_LOWER, _INTERVAL_EXPLICIT
    )
    if match is None:
        return None
    source, followups = match
    edges = _interval_source_edges(source)
    if edges is None:
        return None
    lower = _decimal(source["lower"]).scaleb(_SCALES[source["lower_unit"].casefold()])
    upper = _decimal(source["upper"]).scaleb(_SCALES[source["upper_unit"].casefold()])
    choices = _interval_choices(source["items"])
    if (
        lower >= upper
        or len(choices) < 2
        or len({label.casefold() for label, _ in choices}) != len(choices)
    ):
        return None
    edges = _updated_interval_edges(followups, lower, upper, edges)
    if edges is None:
        return None
    low_closed, high_closed = (
        edge.casefold() in {_INCLUSIVE_WORD, "włączona"} for edge in edges
    )
    selected = [
        label
        for label, value in choices
        if (lower < value or low_closed and lower == value)
        and (value < upper or high_closed and value == upper)
    ]
    labels = ", ".join(selected) or "żadna próbka"
    expression = "+".join("1" for _ in selected) or "0"
    return StudioCalculation(
        expression, "szt.", lambda result: f"Zakres spełniają: {labels} ({result})."
    )


def _grams(match: re.Match[str]) -> Decimal:
    value = _decimal(match["value"])
    return value.scaleb(3) if match["unit"].casefold() == "kg" else value


def _mass_parts(source: re.Match[str]) -> tuple[dict[str, Decimal], str] | None:
    weights = {}
    for phrase in re.split(r",\s+| (?:i|oraz) ", source["parts"]):
        item = _PART.fullmatch(phrase)
        if item is None or item["label"].casefold() in weights:
            return None
        weights[item["label"].casefold()] = _grams(item)
    container = source["label"].casefold()
    if len(weights) < 2 or container[:-1] != source["container"].casefold()[:-1]:
        return None
    weights[container] = _grams(source)
    return weights, container


def _mass_start(text: str) -> tuple[dict[str, Decimal], str] | None:
    if source := _PARTS.fullmatch(text):
        return _mass_parts(source)
    *lead, rest = text.split(". ", 1)
    if not lead or not _MASS_SCOPE.search(lead[0]):
        return None
    raw, _, _ = rest.partition(". ")
    fields = list(_MASS_ENTRY.finditer(raw))
    if len(fields) != 3 or _MASS_ENTRY.sub("", raw).strip(" ,."):
        return None
    weights = {entry["label"].casefold(): _grams(entry) for entry in fields}
    containers = [label for label in weights if _MASS_CASE.search(label)]
    return (
        (weights, containers[0]) if len(weights) == 3 and len(containers) == 1 else None
    )


def _apply_mass_update(
    weights: dict[str, Decimal],
    container: str,
    current: str,
    amendment: re.Match[str] | None,
) -> bool:
    update = amendment or _MASS_UPDATE.match(current)
    if update is None or len(_MASS_VALUE.findall(current)) != 1:
        return False
    label = update["label"].casefold()
    if (
        label not in weights
        or label == container
        or amendment
        and amendment["container"].casefold() != container
    ):
        return False
    weights[label] = _grams(update)
    return True


def _mass_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    current = turns[-1]
    amendment = _PART_CHANGE.fullmatch(current)
    include_container = bool(_MASS_WITH_CASE.search(current) or amendment)
    if not (
        include_container
        or _MASS_WITHOUT_CASE.search(current)
        or _PARTS.fullmatch(current)
    ):
        return None
    initial = _mass_start(current)
    start = initial or (_mass_start(turns[-2]) if len(turns) > 1 else None)
    if start is None:
        return None
    weights, container = start
    if initial is None and not _apply_mass_update(
        weights, container, current, amendment
    ):
        return None
    if not include_container:
        del weights[container]
    expression = "+".join(_number(value) for value in weights.values())
    formula = " + ".join(f"{_polish(value)} g" for value in weights.values())
    return StudioCalculation(expression, "g", lambda result: f"{formula} = {result}.")


def _measurement_source(
    turns: Sequence[str], *anchors: re.Pattern[str]
) -> tuple[re.Match[str], Sequence[str]] | None:
    for index in reversed(range(len(turns))):
        for anchor in anchors:
            if source := anchor.fullmatch(turns[index]):
                return source, turns[index + 1 :]
    return None


def _ordinal_index(text: str) -> int:
    word = text.casefold()
    return next(
        index for index, stem in enumerate(_ORDINAL_STEMS) if word.startswith(stem)
    )


def _replace_raw_mass(
    weights: list[Decimal], source: re.Match[str], update: re.Match[str]
) -> bool:
    item, scope, item_position = _MASS_ITEM_FORMS[source["items"].casefold()]
    container = _MASS_CONTAINERS[source["container"].casefold()]
    index = _ordinal_index(update["ordinal"])
    actual_position = update.groupdict().get("position_item")
    item_matches = (
        actual_position.casefold() == item_position
        if actual_position is not None
        else update["item"].casefold() == item and update["scope"].casefold() == scope
    )
    if (
        not item_matches
        or update["container"].casefold() != container
        or index >= len(weights)
    ):
        return False
    weights[index] = _grams(update)
    return True


def _mass_list_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    match = _measurement_source(turns, _MASS_LIST, _MASS_ORDERED_LIST)
    if match is None:
        return None
    source, followups = match
    excluded = source.groupdict().get("excluded")
    if (
        excluded is not None
        and excluded.casefold()
        != _MASS_CONTAINER_GENITIVES[source["container"].casefold()]
    ):
        return None
    weights = [_grams(m) for m in _MASS_VALUE.finditer(source["weights"])]
    if len(weights) != _count(source["count"]):
        return None
    for followup in followups:
        update = _MASS_ORDINAL_UPDATE.fullmatch(
            followup
        ) or _MASS_POSITION_UPDATE.fullmatch(followup)
        if update is None or not _replace_raw_mass(weights, source, update):
            return None
    if followups:
        weights.append(_grams(source))
    expression = "+".join(_number(value) for value in weights)
    formula = " + ".join(f"{_polish(value)} g" for value in weights)
    return StudioCalculation(expression, "g", lambda result: f"{formula} = {result}.")


_MIXED_ITEMS = {
    "szpule": ("szpula", "szpuli"),
    "szpuli": ("szpula", "szpuli"),
    "woreczki": ("woreczek", "woreczku"),
    "worki": ("worek", "worku"),
    "paczki": ("paczka", "paczce"),
}
_MIXED_CONTAINERS = {**_MASS_CONTAINERS, "pudełko": "pudełkiem"}
_MIXED_GROUP = re.compile(
    rf"(?:zważył[ae]m|ważył[ae]m) (?P<count>{_COUNT}) (?P<items>{_WORD}), "
    rf"(?P<weights>{_MASS_TERMS})(?:,\s*)? (?:i|oraz) (?P<extra_item>{_WORD}) (?P<extra>{_MASS_TERM})",
    re.I,
)
_MIXED_CONTAINER = re.compile(
    rf"(?P<container>{_WORD}) osobno (?:ma|waży) {_MASS}", re.I
)
_MIXED_SCOPE = re.compile(r"\b(?:sam(?:e|ej|ych|ego)|bez)\b", re.I)
_MIXED_QUERY = re.compile(r"\b(?:ile|podaj|policz|oblicz)\b", re.I)
_MIXED_UPDATE = re.compile(
    rf"(?:w )?(?P<ordinal>pierwsz\w*|drug\w*|trzec\w*|czwart\w*|piąt\w*|szóst\w*) "
    rf"(?P<item>{_WORD}) (?:ma|jest|waży) (?:jednak |teraz )?{_MASS}",
    re.I,
)
_MIXED_AMENDED_SCOPE = re.compile(
    rf"(?:(?:podaj|oblicz|policz) masę)(?: całej zawartości)?(?: wraz| razem)? z (?P<container>{_WORD})",
    re.I,
)


def _apply_compound_mass_update(
    correction: Sequence[str],
    items: list[Decimal],
    item: tuple[str, ...],
    box: str,
) -> bool:
    if len(correction) != 2:
        return False
    edit = _MIXED_UPDATE.fullmatch(correction[0])
    new_scope = _MIXED_AMENDED_SCOPE.fullmatch(correction[1])
    if (
        not edit
        or not new_scope
        or edit["item"].casefold() not in item
        or new_scope["container"].casefold() != box
    ):
        return False
    index = _ordinal_index(edit["ordinal"])
    if index >= len(items):
        return False
    items[index] = _grams(edit)
    return True


def _compound_mass_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    initial, correction = turns[-1], []
    if len(turns) > 1 and not _MIXED_GROUP.match(initial):
        initial, correction = turns[-2], _clause_parts(turns[-1])
    pieces = _clause_parts(initial)
    if len(pieces) != 3:
        return None
    facts, packaging, query = pieces
    weights = _MIXED_GROUP.fullmatch(facts)
    container = _MIXED_CONTAINER.fullmatch(packaging)
    if (
        weights is None
        or container is None
        or not _MIXED_SCOPE.search(query)
        or not _MIXED_QUERY.search(query)
        or not re.search(r"\bw gramach\b", query, re.I)
        or re.search(r"\d", query)
    ):
        return None
    item = _MIXED_ITEMS.get(weights["items"].casefold())
    box = _MIXED_CONTAINERS.get(container["container"].casefold())
    items = [_grams(m) for m in _MASS_VALUE.finditer(weights["weights"])]
    if item is None or box is None or len(items) != _count(weights["count"]):
        return None
    query_words = re.findall(_WORD, query.casefold())
    grouped_item = weights["items"].casefold()
    named_item = weights["extra_item"].casefold().rstrip("aę")
    has_both = grouped_item in query_words and any(
        word.rstrip("aę") == named_item for word in query_words
    )
    if not has_both and not re.search(r"\bsamej zawartości\b", query, re.I):
        return None
    extra = [_grams(match) for match in _MASS_VALUE.finditer(weights["extra"])]
    if correction:
        if not _apply_compound_mass_update(correction, items, item, box):
            return None
        extra.append(_grams(container))
    values = items + extra
    expression = "+".join(_number(value) for value in values)
    formula = " + ".join(f"{_polish(value)} g" for value in values)
    return StudioCalculation(expression, "g", lambda result: f"{formula} = {result}.")


def _count(text: str) -> int:
    word = text.casefold()
    if word.isdecimal():
        return int(word)
    return 1 if word == "jedną" else _WORD_COUNTS[word]


def _same_distribution_group(source: str, closed: str) -> bool:
    source, closed = source.casefold(), closed.casefold()
    if closed.endswith("ń"):
        return source == closed[:-1] + "ni"
    return source.rstrip("yi") == closed.rstrip("ęą")


def _same_count_kind(source: str, updated: str) -> bool:
    left, right = source.casefold(), updated.casefold()
    return _COUNT_KINDS.get(left, left) == _COUNT_KINDS.get(right, right)


def _distribution_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    current = turns[-1]
    source = _DISTRIBUTION.fullmatch(current)
    groups_closed = 0
    if source is None and len(turns) > 1:
        source = _DISTRIBUTION.fullmatch(turns[-2])
        change = _CLOSED_GROUP.fullmatch(current)
        if (
            source is None
            or change is None
            or source["item"].casefold() != change["item"].casefold()
            or not _same_distribution_group(source["group"], change["group"])
        ):
            return None
        groups_closed = 1
    if source is None:
        return None
    stock, reserve, groups = (
        _count(source[key]) for key in ("stock", "reserve", "groups")
    )
    if stock <= reserve or groups <= groups_closed or (stock - reserve) % groups:
        return None
    each = (stock - reserve) // groups
    if groups_closed:
        return StudioCalculation(
            f"{groups - 1}*{each}",
            source["item"],
            lambda result: f"W pozostałych jest {result} ({groups - 1} × {each}).",
        )
    return StudioCalculation(
        f"({stock}-{reserve})/{groups}",
        source["item"],
        lambda result: f"Po {result} w każdej ({stock} − {reserve}) ÷ {groups}.",
    )


def _apply_mean_update(
    start: re.Match[str],
    change: re.Match[str],
    values: list[int],
) -> bool:
    measure = start["item"].casefold()
    changed_measure = change["item"].casefold().rstrip("ęiy")
    if changed_measure not in {measure, measure.removesuffix("ek") + "k"}:
        return False
    i = _ORDINALS.index(change["ordinal"].casefold())
    if i >= len(values):
        return False
    delta = _count(change["delta"])
    values[i] += delta if change["operation"].casefold() == "dolicz" else -delta
    if values[i] < 0:
        return False
    return True


def _mean_sequence_values(start: re.Match[str], source_text: str) -> list[int] | None:
    if re.search(r"\d", source_text[start.end() :]) and not _PLACES.search(
        source_text[start.end() :]
    ):
        return None
    raw = re.findall(r"\d+", start["values"], flags=re.ASCII)
    if any(len(value) > 6 for value in raw) or len(raw) != _count(start["groups"]):
        return None
    return [int(value) for value in raw]


def _read_mean_values(turns: Sequence[str], current: str) -> list[int] | None:
    if not _MEAN.search(current):
        return None
    start = _COUNTED_SEQUENCE.search(current)
    change = None
    if start is None and len(turns) > 1:
        previous = turns[-2]
        start = _COUNTED_SEQUENCE.search(previous) if _MEAN.search(previous) else None
        change = _COUNT_DELTA.match(current)
        if change is None or re.search(r"\d", current[change.end() :]):
            return None
    if start is None:
        return None
    source_text = turns[-2] if change else current
    values = _mean_sequence_values(start, source_text)
    if values is None:
        return None
    if change is not None and not _apply_mean_update(start, change, values):
        return None
    return values


def _mean_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    current = turns[-1]
    values = _read_mean_values(turns, current)
    if values is None:
        return None
    precision = _PLACES.search(current)
    if precision is None and _ROUNDING.search(current):
        return None
    places = _PRECISION[precision["places"].casefold()] if precision else None
    terms = " + ".join(map(str, values))

    def render(result: str) -> str:
        if places is not None:
            quantum = Decimal(1).scaleb(-places)
            result = format(
                _decimal(result).quantize(quantum, rounding=ROUND_HALF_UP), "f"
            )
        return f"Średnia z {len(values)} grup to {result.replace('.', ',')} (({terms}) ÷ {len(values)})."

    return StudioCalculation(f"({terms})/{len(values)}", None, render)


def _series_values(source: re.Match[str]) -> list[Decimal]:
    return [_decimal(raw) for raw in re.findall(_SERIES_NUMBER, source["values"])]


def _median_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    match = _measurement_source(turns, _MEDIAN_SOURCE)
    if match is None:
        return None
    source, followups = match
    values = _series_values(source)
    if source["count"] and _count(source["count"]) != len(values):
        return None
    for followup in followups:
        update = _MEDIAN_REMOVE.fullmatch(
            followup
        ) or _MEDIAN_DELETE_DUPLICATE.fullmatch(followup)
        if update is None or len(values) < 2:
            return None
        removed = _decimal(update["value"])
        if values.count(removed) != 1:
            return None
        values.remove(removed)
    values.sort()
    mid = len(values) // 2
    if len(values) % 2:
        return StudioCalculation(
            _number(values[mid]), None, lambda result: f"Mediana: {result}."
        )
    left, right = values[mid - 1 : mid + 1]
    return StudioCalculation(
        f"({_number(left)}+{_number(right)})/2",
        None,
        lambda result: (
            f"Środkowe wartości: {_polish(left)} i {_polish(right)}. Mediana: {result}."
        ),
    )


def _adjust_mean_value(values: list[Decimal], unit: str, update: re.Match[str]) -> bool:
    dimension, scale = _MEASURE_UNITS[unit]
    delta_dimension, delta_scale = _MEASURE_UNITS[update["unit"].casefold()]
    index = _ordinal_index(update["ordinal"])
    if index >= len(values) or dimension != delta_dimension:
        return False
    delta = _decimal(update["amount"]).scaleb(delta_scale - scale)
    if update["verb"].casefold() in {"zmniejsz", "zawyżono"}:
        delta = -delta
    values[index] += delta
    return values[index] >= 0


def _measured_mean_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    match = _measurement_source(turns, _MEASURED_MEAN, _MEASURED_MEAN_COMPLETE)
    if match is None:
        return None
    source, followups = match
    values = _series_values(source)
    if len(values) != _count(source["count"]) or min(values) < 0:
        return None
    unit = source["unit"].casefold()
    precision = None
    for followup in followups:
        update = _MEASURED_MEAN_DELTA.fullmatch(
            followup
        ) or _MEASURED_MEAN_RECORDED_BIAS.fullmatch(followup)
        if update is None or not _adjust_mean_value(values, unit, update):
            return None
        precision = update["places"]
    places = _PRECISION[precision.casefold()] if precision else None
    terms = " + ".join(_polish(value) for value in values)
    expression = "+".join(_number(value) for value in values)

    def render(result: str) -> str:
        if places is not None:
            quantum = Decimal(1).scaleb(-places)
            rounded = _decimal(result.split()[0]).quantize(
                quantum, rounding=ROUND_HALF_UP
            )
            result = f"{format(rounded, 'f').replace('.', ',')} {unit}"
        return (
            f"Średnia z {len(values)} pomiarów: {result} (({terms}) ÷ {len(values)})."
        )

    return StudioCalculation(f"({expression})/{len(values)}", unit, render)


def _apply_day_move(
    change: str, kind: str, ledger: dict[str, dict[str, int]]
) -> dict[str, int] | None:
    move = _DAY_MOVE.fullmatch(change)
    if move is None or not _same_count_kind(move["kind"], kind):
        return None
    day, origin, target = (move[key].casefold() for key in ("day", "from", "to"))
    cells = ledger.get(day, {})
    count = _count(move["count"])
    if (
        origin == target
        or origin not in cells
        or target not in cells
        or cells[origin] < count
    ):
        return None
    cells[origin] -= count
    cells[target] += count
    return cells


def _day_report_column(text: str, kind: str, labels: set[str]) -> str | None:
    query = _DAY_SUM.fullmatch(text)
    if query is None or (query["kind"] and not _same_count_kind(query["kind"], kind)):
        return None
    asked = query["column"].casefold()
    if asked not in labels:
        return None
    return asked


def _day_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    active = turns[-3:]
    for index in range(len(active) - 1, -1, -1):
        if source := _DAY_TABLE.fullmatch(active[index]):
            break
    else:
        return None
    rest = active[index + 1 :]
    day1, day2, a, b, asked = (
        source[key].casefold() for key in ("day1", "day2", "a", "b", "asked")
    )
    if day1 == day2 or a == b or asked not in {a, b}:
        return None
    ledger = {
        day1: {a: int(source["a1"]), b: int(source["b1"])},
        day2: {a: int(source["a2"]), b: int(source["b2"])},
    }
    if rest:
        cells = _apply_day_move(rest[0], source["kind"], ledger)
        if cells is None:
            return None
        if len(rest) == 1:
            report = ", ".join(f"{col.upper()} {value}" for col, value in cells.items())
            return StudioCalculation(
                "+".join(map(str, cells.values())),
                source["kind"],
                lambda result: f"Aktualny zapis: {report}. Razem {result}.",
            )
        asked = _day_report_column(rest[1], source["kind"], {a, b})
        if asked is None:
            return None
    left, right = ledger[day1][asked], ledger[day2][asked]
    return StudioCalculation(
        f"{left}+{right}",
        source["kind"],
        lambda result: f"Dla {asked.upper()} w oba dni: {left} + {right} = {result}.",
    )


def _pack_color_key(text: str) -> str:
    color = text.casefold()
    if color.endswith("ie"):
        return color[:-2] + "ich"
    if color.endswith("e"):
        return color[:-1] + "ych"
    return color


def _pack_adjusted_totals(
    change: str,
    labels: list[str],
    scopes: dict[str, str],
    terms: dict[str, _Term],
) -> dict[str, int] | None:
    exception = _PACK_EXCEPTION.fullmatch(change)
    if exception:
        label = exception["item"].casefold()
    elif exception := _PACK_NAMED_EXCEPTION.fullmatch(
        change
    ) or _PACK_REPLACEMENT.fullmatch(change):
        item = exception["item"].casefold()
        feminine = {key[:-3] + "a": key for key in labels}
        label = scopes.get(item, feminine.get(item, ""))
    else:
        return None
    if label not in terms:
        return None
    changed = terms[label]
    count = _count(exception["count"])
    stated_old = exception.groupdict().get("old")
    if (
        (stated_old is None and count >= changed.value)
        or stated_old is not None
        and _count(stated_old) != changed.value
    ):
        return None
    adjusted = {name: int(term.count * term.value) for name, term in terms.items()}
    adjusted[label] += count - int(changed.value)
    return adjusted


def _pack_after_removal(
    query: str,
    adjusted: dict[str, int],
    scopes: dict[str, str],
    unit: str,
) -> StudioCalculation | None:
    removal = _PACK_TAKE.fullmatch(query)
    if removal is None or (kind := _pack_color_key(removal["kind"])) not in adjusted:
        return None
    remaining = _count(removal["count"])
    requested = (
        [removal[key].casefold() for key in ("a", "b")]
        if removal["a"]
        else list(scopes)
    )
    if set(requested) != set(scopes) or remaining > adjusted[kind]:
        return None
    adjusted[kind] -= remaining
    name = next(display for display in requested if scopes[display] == kind)
    other = next(display for display in requested if display != name)
    return StudioCalculation(
        f"{adjusted[kind] + remaining}-{remaining}",
        unit,
        lambda result: (
            f"Pozostałe: {name} {result}, {other} {adjusted[scopes[other]]} szt."
        ),
    )


def _pack_calculation(turns: Sequence[str]) -> StudioCalculation | None:
    active = turns[-3:]
    for i in range(len(active) - 1, -1, -1):
        if source := _PACK_COUNTS.fullmatch(active[i]) or _PACK_COLOR_COUNTS.fullmatch(
            active[i]
        ):
            break
    else:
        return None
    labels = [_pack_color_key(source[slot]) for slot in ("a", "b")]
    pick = _pack_color_key(source["pick"])
    if (
        labels[0] == labels[1]
        or pick not in labels
        or not all(label.endswith(("ych", "ich")) for label in labels)
    ):
        return None
    terms = {
        label: _Term(
            _count(source[f"{slot}_count"]), Decimal(_count(source[f"{slot}_size"]))
        )
        for slot, label in zip(("a", "b"), labels, strict=True)
    }
    updates = active[i + 1 :]
    unit = "szt."
    if not updates:
        return StudioCalculation(
            terms[pick].expression,
            unit,
            lambda result: f"{pick.capitalize()}: {result}",
        )
    scopes = {
        label[:-3] + ("e" if label.endswith("ych") else "ie"): label for label in labels
    }
    if len(scopes) != len(labels):
        return None
    adjusted = _pack_adjusted_totals(updates[0], labels, scopes, terms)
    if adjusted is None:
        return None
    if len(updates) == 1:
        formula = " + ".join(str(value) for value in adjusted.values())
        parts = ", ".join(f"{name}: {value}" for name, value in adjusted.items())
        return StudioCalculation(
            formula, unit, lambda result: f"Razem {result} ({parts})."
        )
    return _pack_after_removal(updates[1], adjusted, scopes, unit)


def plan_studio_calculation(
    content: str, history: Sequence[HistoryMessage]
) -> StudioCalculation | None:
    """Rebuild a supported calculation from the recent user turns only."""
    users = [turn.content for turn in history if turn.role == "user"][-5:]
    raw_turns = (*users, content)
    turns = [without_quotes(text) for text in raw_turns]
    if _NO_CALCULATION.search(turns[-1]):
        return None
    if is_text_transformation(content):
        current = turns[-1]
        if (
            current == content.strip()
            and len(current) <= 512
            and not _UNCERTAIN.search(current)
            and _WIDTHS.match(current)
            and _WIDTH_QUERY.search(current)
        ):
            return _width_calculation([current])
        return None
    latest_uncertain = max(
        (
            i
            for i, turn in enumerate(turns)
            if len(turn) > 512
            or _UNCERTAIN.search(turn)
            or _NO_CALCULATION.search(turn)
        ),
        default=-1,
    )
    active = turns[latest_uncertain + 1 :]
    if not active:
        return None
    return (
        plan_studio_arithmetic(active)
        or _length_calculation(active)
        or _rate_calculation(active)
        or _relative_rate_calculation(active)
        or _accessory_fee_calculation(active)
        or _width_calculation(active)
        or _interval_calculation(active)
        or _mass_calculation(active)
        or _mass_list_calculation(active)
        or _compound_mass_calculation(active)
        or _distribution_calculation(active)
        or _mean_calculation(active)
        or _measured_mean_calculation(active)
        or _median_calculation(active)
        or _day_calculation(active)
        or _pack_calculation(active)
        or _bound_rate_calculation(active)
        or _completed_unit_cost(active)
        or plan_numeric_series(active)
        or plan_session_counts(raw_turns[latest_uncertain + 1 :])
    )
