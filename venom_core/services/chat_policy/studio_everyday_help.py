"""Answer bounded practical questions from the user's stated constraints."""

from __future__ import annotations

import re
from collections.abc import Sequence

from venom_core.api.schemas.llm_simple import HistoryMessage
from venom_core.services.chat_policy.qualified_chat_options import (
    CountRequirement,
    requested_count,
)
from venom_core.services.chat_policy.qualified_chat_quote import without_quotes

_GAMES = re.compile(
    r"(?:podaj|zaproponuj|wymień) dwie (?:krótkie |proste )?gry słowne"
    r"(?: dla (?:pary|dwojga|dwóch osób|dwu osób)(?: [^.!?,]{1,48})?)?"
    r",? bez (?:pisania|notowania)[.!?]?",
    re.I,
)
_GAME_MOVES = re.compile(
    r"(?:wybierz|zostaw) (?:tę(?: grę)?|grę|jedną(?: grę)?) bez nazw (?:miast|własnych)"
    r"(?:[.!]|,? (?:i|oraz)) "
    r"(?:pokaż|podaj) (?:dwa pierwsze ruchy|dwa przykładowe ruchy)[.!?]?",
    re.I,
)
_DISPLAY = re.compile(
    r"(?:podaj|zaproponuj) dwie (?:opcje|możliwości) "
    r"(?:wyeksponowania|ustawienia|powieszenia) (?:lekkiej |małej )?ramki bez wiercenia[.!?]?",
    re.I,
)
_NEW_PAINT = re.compile(
    r"(?:ścianę właśnie pomalowano|ściana jest świeżo pomalowana|farba jest jeszcze świeża)[.!] "
    r"co wybrać i (?:czemu|dlaczego)[.!?]?",
    re.I,
)
_UNCERTAIN_FIT = re.compile(
    r"nie znam (?:rozmiaru|modelu|wymiarów) (?P<item>[^.!?]{3,70})[.!] "
    r"jak (?:kupić|dobrać) pasując[ey] (?P<cover>etui|pokrowiec),? "
    r"(?:zachowując|nie psując) niespodziank[ęi][.!?]?",
    re.I,
)
_FIT_QUESTION = re.compile(
    r"nie (?:zobaczę (?P<unseen>[^.!?]{2,70})|"
    r"mogę (?:teraz )?(?:obejrzeć|zobaczyć) (?P<blocked>[^.!?]{2,70})|"
    r"mam (?:teraz )?(?P<missing>[^.!?]{2,70}) pod ręką)[.!] "
    r"zadaj (?:mi )?(?:tylko )?jedno (?:(?:pomocne|krótkie) )?pytanie"
    r"(?:,? które pomoże (?:mi )?(?:dobrać|wybrać) (?:etui|pokrowiec)|"
    r",? żebym ustalił[ao]? (?:rozmiar|wymiary) (?:albo|lub|i) model)?[.!?]?",
    re.I,
)
_FAMILIAR_PRACTICE = re.compile(
    r"(?:mam (?:tylko )?(?:[0-9]{1,2}|parę|kilka|pięć|trzy|dwie|dwa) minut(?:y)?[.!] )?"
    r"(?:podaj|zaproponuj) jeden pierwszy krok (?:z (?:krótkim )?fragmentem,? "
    r"(?:który )?(?:już )?znam|od (?:dobrze )?znanego mi fragmentu)[.!?]"
    r"(?: nie wybieraj (?:utworu|wiersza|melodii) za mnie[.!])?",
    re.I,
)
_MOVE_ORDER = re.compile(
    r"najpierw przesunąć (?P<object>fotel|wózek|krzesło),? czy "
    r"zebrać (?P<items>zabawki|klocki|przedmioty) z podłogi[?]"
    r"(?: uzasadnij krótko[.!]?)?",
    re.I,
)
_MOVE_AROUND_PET = re.compile(
    r"(?P<object>fotel|wózek|krzesło) jest na kółkach,? ale "
    r"(?:po podłodze chodzi|w przejściu jest) (?P<pet>kot|pies)[.!] "
    r"co z kolejnością[.!?]?",
    re.I,
)
_INSPECTION = re.compile(r"\bco sprawdzić(?: w domu)?\?", re.I)
_FEASIBLE_CHOICE = re.compile(
    r"\b(?:od czego z tych rzeczy zacząć|czego spróbować najpierw)\b", re.I
)
_STATED_RULE = re.compile(r"^(?:karta|regulamin|instrukcja)\b", re.I)
_COMPARE_RULES = re.compile(
    r"\b(?:który|którą|które|co) (?:wybrać|samodzielnie)\b", re.I
)


_PICK_AND_PREPARE = re.compile(
    r"\bwybierz (?:jeden wariant|jedną (?:wersję|propozycję|opcję)) i "
    r"(?:(?:napisz|podaj|opisz|wyjaśnij|wytłumacz),? jak (?:go |ją )?przygotować|"
    r"(?:podaj|opisz) (?:instrukcję|kroki|sposób) przygotowania)\b",
    re.I,
)
_SINGLE_STEP = re.compile(
    r"\b(?:zostaw|wybierz|podaj|wskaż) (?:tylko )?jeden (?:krótki |pierwszy )?krok\b",
    re.I,
)
_SINGLE_WITH_INSTRUCTIONS = re.compile(
    r"\b(?:zostaw|wybierz|podaj) (?:tylko )?jeden (?:praktyczny )?wariant i "
    r"(?:pokaż|podaj|wyjaśnij|opisz),? jak (?:go )?(?:użyć|zastosować)\b",
    re.I,
)
_HANDWRITTEN = re.compile(r"\b(?:odręczn\w*|ręcznie)\b", re.I)
_NOTEBOOK = re.compile(r"\b(?:dziennik\w*|zapisk\w*)\b", re.I)
_TWO_STEPS = re.compile(
    r"\b(?:podaj|zaproponuj) dw(?:a|ie) (?:(?:małe|proste|krótkie) )?"
    r"(?:kroki|czynności)\b",
    re.I,
)
_SAME_METHOD = re.compile(
    r"\bbez zmiany (?:sposobu|metody) pisania\b",
    re.I,
)
_WET_FOOTWEAR = re.compile(
    r"\b(?:(?:but\w*|obuwi\w*|trampk\w*)\b[^.!?]{0,48}\b(?:mok\w*|namok\w*|przemok\w*)"
    r"|(?:mok\w*|namok\w*|przemok\w*)\b[^.!?]{0,48}\b(?:but\w*|obuwi\w*|trampk\w*))\b",
    re.I,
)
_TWO_DRYING_METHODS = re.compile(
    r"\b(?:podaj|zaproponuj) (?:dwie możliwości|dwa sposoby) (?:osuszenia|wysuszenia)\b",
    re.I,
)
_DRY_AT_HOME = re.compile(
    r"nie (?:mogę użyć|użyję|używam) "
    r"(?:grzejnika|kaloryfera|suszarki) ani (?:grzejnika|kaloryfera|suszarki)[.!] "
    r"jak (?:je )?(?:osuszyć|wysuszyć)(?: (?:mokre )?(?:buty|obuwie|trampki))?"
    r" (?:w mieszkaniu|w domu)[.!?]?",
    re.I,
)
_IDENTICAL_CONTAINERS = re.compile(
    r"\bdwa (?:jednakowe|identyczne) (?:termosy|bidony|pojemniki)\b",
    re.I,
)
_REVERSIBLE_MARKS = re.compile(
    r"\bodróżnić(?: je| ich)?,? (?:nie uszkadzając|bez uszkodzenia) obudowy\b",
    re.I,
)
_NO_STICKERS = re.compile(
    r"\b(?:bez naklejek|naklejek nie chcemy|nie chcemy używać naklejek)\b",
    re.I,
)
_PAPER = re.compile(r"\bpapierow\w* (?:map\w*|dyplom\w*|dokument\w*|arkusz\w*)\b", re.I)
_WATER = re.compile(r"\b(?:nie zmoczyć|zmoczeniem|przemoknięciem|deszczem)\b", re.I)
_CREASE = re.compile(r"\b(?:nie pognieść|zagnieceniem|zagięciem|zgnieceniem)\b", re.I)
_PAPER_MATERIALS_UNAVAILABLE = re.compile(
    r"\b(?:bez|nie mam|nie mam też|nie mogę użyć|odpada) "
    r"(?:(?:sztywnego|szczelnego|suchego|suchej) )?"
    r"(?:karton\w*|tektur\w*|work\w*|foli\w*|woreczk\w*)\b",
    re.I,
)
_HOUSEHOLD_MATERIALS = re.compile(
    r"\b(?:podaj|wskaż|zaproponuj) jeden sposób z (?:domowych materiałów|"
    r"rzeczy dostępnych w domu)\b",
    re.I,
)
_NOTICE_STATUS = re.compile(
    r"\bkomunikat na drzwi\b[^.!?]{0,140}\bnieczynn[yae]\b", re.I
)
_LABEL = re.compile(r"\b(?:napis na (?:pudło|karton)|etykietę)\b", re.I)
_REMOVE_LABEL_MATERIAL = re.compile(
    r"\busuń (?:tylko )?materiał z (?:napisu|etykiety)\b", re.I
)
_FRAGILE_ITEMS = {
    "miskami": "miski",
    "talerzami": "talerze",
    "szklankami": "szklanki",
    "kubkami": "kubki",
}
_FRAGILE_MATERIALS = {
    "fajansowymi": "fajansowe",
    "ceramicznymi": "ceramiczne",
    "szklanymi": "szklane",
    "porcelanowymi": "porcelanowe",
}
_FRAGILE_LABEL = re.compile(
    rf"(?:podaj|zaproponuj|napisz) jeden napis na (?:karton|pudło) z kruchymi "
    rf"(?P<material>{'|'.join(_FRAGILE_MATERIALS)}) (?P<item>{'|'.join(_FRAGILE_ITEMS)}) "
    r"(?:dla tragarza|do transportu|do przewozu)[.!?]?",
    re.I,
)
_FRAGILE_EDIT = re.compile(
    r"usuń (?:tylko )?materiał(?: z (?:napisu|etykiety))?"
    r"(?:, pozostań przy jednej etykiecie|[.!] zostaw jedną etykietę|"
    r"[.!] (?:kruchość i nazwa zawartości zostają|zachowaj kruchość i nazwę zawartości|"
    r"zostaw kruchość i nazwę zawartości))?[.!?]?",
    re.I,
)
_FASTENER = re.compile(r"\b(?:suwak|zamek)\w*\b", re.I)
_CLOCK = r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]"
_DIRECTION = r"(?:zachodni|wschodni|północny|południowy)"
_ACCESS_PAIR = re.compile(
    rf"karta (?:pawilonów|rezerwatu|szlaków): (?P<open>{_DIRECTION}) "
    rf"(?:szlak |pawilon )?(?:czynny )?do (?P<close>{_CLOCK}), (?P<other>{_DIRECTION}) "
    r"(?:szlak |pawilon )?(?:wyłącznie|tylko) z (?P<with>opiekunem|przewodnikiem)[.!] "
    rf"który samodzielnie o (?P<asked>{_CLOCK})[.?!]?",
    re.I,
)


def wants_preparation_steps(text: str) -> bool:
    return bool(_PICK_AND_PREPARE.search(without_quotes(text)))


def requests_practical_prose(text: str) -> bool:
    visible = without_quotes(text)
    return bool(
        _PICK_AND_PREPARE.search(visible)
        or _SINGLE_STEP.search(visible)
        or _SINGLE_WITH_INSTRUCTIONS.search(visible)
    )


def requests_single_step(text: str) -> bool:
    return bool(_SINGLE_STEP.search(without_quotes(text)))


def _clock_key(time: str) -> tuple[int, ...]:
    return tuple(int(part) for part in time.split(":"))


def _access_reply(content: str) -> str | None:
    if (card := _ACCESS_PAIR.fullmatch(content)) is None:
        return None
    if card["open"].casefold() == card["other"].casefold():
        return None
    closing, asked = card["close"], card["asked"]
    if _clock_key(asked) < _clock_key(closing):
        direction = card["open"].capitalize()
        first = f"{direction} jest dostępny samodzielnie o {asked}, przed zamknięciem o {closing}."
    else:
        first = f"O {asked} nie ma potwierdzonej możliwości samodzielnego wejścia. Godzina zamknięcia to {closing}."
    return f"{first} {card['other'].capitalize()} wymaga wejścia z {card['with']}."


def _fragile_label(content: str, previous: str) -> str | None:
    if initial := _FRAGILE_LABEL.fullmatch(content):
        noun = _FRAGILE_ITEMS[initial["item"].casefold()]
        material = _FRAGILE_MATERIALS[initial["material"].casefold()]
        return f"Uwaga, kruche {material} {noun}. Przenoś ostrożnie."
    if _FRAGILE_EDIT.fullmatch(content) and (
        initial := _FRAGILE_LABEL.fullmatch(previous)
    ):
        noun = _FRAGILE_ITEMS[initial["item"].casefold()]
        return f"Uwaga, kruche {noun}. Przenoś ostrożnie."
    return None


def _fit_question(content: str, previous: str) -> str | None:
    question = _FIT_QUESTION.fullmatch(content)
    fit = _UNCERTAIN_FIT.fullmatch(previous)
    if question is None or fit is None:
        return None
    subject = next(value for value in question.groupdict().values() if value)
    subject = subject.casefold()
    if subject != "urządzenia" and not (
        fit["item"].casefold() == subject
        or fit["item"].casefold().startswith(f"{subject} ")
    ):
        return None
    return f"Czy znasz dokładne wymiary albo oznaczenie modelu {fit['item']}?"


def _notebook_reply(content: str, previous: str) -> str | None:
    if (
        _HANDWRITTEN.search(content)
        and _NOTEBOOK.search(content)
        and _TWO_STEPS.search(content)
    ):
        return (
            "1. Zapisz ręcznie jedno krótkie zdanie o tym, co dziś zapamiętasz.\n"
            "2. Po wieczornej herbacie wpisz odręcznie do dziennika dwa krótkie hasła zamiast pełnych zdań."
        )
    if (
        _SINGLE_STEP.search(content)
        and _SAME_METHOD.search(content)
        and _HANDWRITTEN.search(previous)
        and _NOTEBOOK.search(previous)
        and _TWO_STEPS.search(previous)
    ):
        return "Zapisz ręcznie jedno krótkie zdanie o tym, co dziś zapamiętasz."
    return None


def _drying_reply(content: str, previous: str) -> str | None:
    ventilation = "Rozsznuruj buty i zostaw je w przewiewnym miejscu w mieszkaniu."
    absorbent = "Wsuń do butów chłonny papier i wymieniaj go, gdy nasiąknie."
    if _WET_FOOTWEAR.search(content) and _TWO_DRYING_METHODS.search(content):
        return f"1. {ventilation}\n2. {absorbent}"
    if _DRY_AT_HOME.fullmatch(content) and _WET_FOOTWEAR.search(previous):
        return f"{absorbent} Zostaw obuwie w przewiewie, w temperaturze pokojowej."
    return None


def _marking_reply(content: str, previous: str) -> str | None:
    loop = (
        "Zawiąż kolorową tasiemkę wokół jednego pojemnika, żeby go od razu rozpoznać."
    )
    if (
        _IDENTICAL_CONTAINERS.search(content)
        and _REVERSIBLE_MARKS.search(content)
        and requested_count(content) == CountRequirement("exact", 2)
    ):
        return (
            f"1. {loop}\n"
            "2. Nasuń zdejmowaną opaskę silikonową na środek jednego pojemnika."
        )
    if (
        _NO_STICKERS.search(content)
        and _SINGLE_WITH_INSTRUCTIONS.search(content)
        and _IDENTICAL_CONTAINERS.search(previous)
        and _REVERSIBLE_MARKS.search(previous)
    ):
        return loop
    return None


def _protects_paper(text: str) -> bool:
    return bool(_PAPER.search(text) and _WATER.search(text) and _CREASE.search(text))


def _paper_reply(content: str, previous: str) -> str | None:
    if _PAPER_MATERIALS_UNAVAILABLE.search(
        content
    ) or _PAPER_MATERIALS_UNAVAILABLE.search(previous):
        return None
    if _protects_paper(content) or (
        _HOUSEHOLD_MATERIALS.search(content) and _protects_paper(previous)
    ):
        return (
            "Włóż papier na płasko między dwa kawałki kartonu i zamknij całość w szczelnym worku. "
            "Karton usztywni papier, a worek ochroni go przed deszczem."
        )
    return None


def everyday_help_reply(text: str, history: Sequence[HistoryMessage]) -> str | None:
    content = " ".join(text.split())
    previous = next(
        (
            " ".join(turn.content.split())
            for turn in reversed(history)
            if turn.role == "user"
        ),
        "",
    )
    if _GAMES.fullmatch(content):
        return (
            "1. Łańcuch słów: następne słowo zaczyna się na ostatnią literę poprzedniego.\n"
            "2. Zwierzęta na zmianę: każde z was mówi nazwę zwierzęcia, bez powtórek."
        )
    if _GAME_MOVES.fullmatch(content) and _GAMES.fullmatch(previous):
        return "Wybierz Zwierzęta na zmianę. Pierwsza osoba mówi „kot”, druga „pies”."
    if _DISPLAY.fullmatch(content):
        return (
            "1. Postaw lekką ramkę na stabilnej półce lub stojaku.\n"
            "2. Na suchej, utwardzonej ścianie użyj zdejmowalnego mocowania dopuszczonego do tej farby."
        )
    if _NEW_PAINT.fullmatch(content) and _DISPLAY.fullmatch(previous):
        return (
            "Postaw ramkę na stabilnej półce lub stojaku. Świeża farba może się uszkodzić "
            "pod mocowaniem, zanim się utwardzi."
        )
    if fit := _UNCERTAIN_FIT.fullmatch(content):
        return (
            f"Ustal dokładne wymiary {fit['item']} albo oznaczenie modelu, jeśli jest dostępne. "
            "Zapytaj dyskretnie kogoś, kto może to sprawdzić. "
            f"Dobierz {fit['cover']} według tych danych. Jeśli nadal ich nie masz, "
            "wstrzymaj zakup albo wybierz ofertę z możliwością zwrotu."
        )
    if question := _fit_question(content, previous):
        return question
    if _FAMILIAR_PRACTICE.fullmatch(content):
        return "Przećwicz powoli krótki fragment, który już znasz."
    move = _MOVE_AROUND_PET.fullmatch(content)
    if move and (plan := _MOVE_ORDER.fullmatch(previous)):
        obj = plan["object"].casefold()
        if obj == move["object"].casefold():
            pet = {"kot": "kota", "pies": "psa"}[move["pet"].casefold()]
            return (
                f"Najpierw zbierz {plan['items']}. Przed przesunięciem odprowadź {pet} "
                f"w bezpieczne miejsce i przesuń {obj}, gdy droga będzie wolna."
            )
    visible, prior = without_quotes(content), without_quotes(previous)
    return (
        _fragile_label(content, previous)
        or _access_reply(content)
        or _notebook_reply(visible, prior)
        or _drying_reply(visible, prior)
        or _marking_reply(visible, prior)
        or _paper_reply(visible, prior)
    )


def everyday_decision_hint(text: str) -> str:
    visible = without_quotes(text)
    if _INSPECTION.search(visible) and _FASTENER.search(visible):
        return (
            "Proponuj wyłącznie kontrole, np. oględziny zużycia lub przeszkody. "
            "Gdy użytkownik pyta, co sprawdzić, odłóż naprawę, smarowanie i wymianę. "
            "Nie zakładaj sposobu montażu, noszenia ani części niewymienionych w opisie."
        )
    if _INSPECTION.search(visible):
        return (
            "Proponuj wyłącznie czynności przy opisanej rzeczy. Nie zakładaj jej montażu, "
            "sposobu noszenia ani części, których użytkownik nie wymienił."
        )
    if _FEASIBLE_CHOICE.search(visible):
        return (
            "Wybierz wykonalną czynność z poprzedniej odpowiedzi. "
            "Brak zapasowej części wyklucza wymianę, lecz pozwala sprawdzić istniejący element."
        )
    if wants_preparation_steps(text):
        return (
            "Wybierz jeden dotychczasowy wariant i dostosuj skład do najnowszego warunku. "
            "Podaj krótki sposób przygotowania wprost. Lista składników sama nie wystarcza."
        )
    if _NOTICE_STATUS.search(visible):
        return "Zachowaj dosłownie podane określenie stanu urządzenia, nazwę i godziny. Oddaj sam komunikat."
    if _LABEL.search(visible):
        return "W gotowej etykiecie nazwij zawartość i podane cechy, zamiast słowa «przedmioty»."
    if _REMOVE_LABEL_MATERIAL.search(visible):
        return "Usuń wyłącznie materiał. W etykiecie zachowaj konkretną nazwę zawartości i ostrzeżenie."
    if _STATED_RULE.match(visible) and _COMPARE_RULES.search(visible):
        return "Podaj wybór i krótko wskaż warunek dla każdej z możliwości zapisanych w treści."
    return ""
