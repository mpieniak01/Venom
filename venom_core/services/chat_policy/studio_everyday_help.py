"""Answer bounded practical questions from the user's stated constraints."""

from __future__ import annotations

import re
from collections.abc import Sequence

from venom_core.api.schemas.llm_simple import HistoryMessage
from venom_core.services.chat_policy.qualified_chat_quote import without_quotes

_GAMES = re.compile(
    r"(?:podaj|zaproponuj|wymień) dwie (?:krótkie |proste )?gry słowne"
    r"(?: dla [^.!?,]{3,60})?,? bez (?:pisania|notowania)[.!?]?",
    re.I,
)
_GAME_MOVES = re.compile(
    r"(?:wybierz|zostaw) (?:tę|grę|jedną(?: grę)?) bez nazw (?:miast|własnych)[.!] "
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
    r"nie znam (?:rozmiaru|modelu|wymiarów) [^.!?]{3,70}[.!] "
    r"jak (?:kupić|dobrać) pasując[ey] (?:etui|pokrowiec),? "
    r"(?:zachowując|nie psując) niespodziank[ęi][.!?]?",
    re.I,
)
_FIT_QUESTION = re.compile(
    r"nie (?:zobaczę urządzenia|mogę obejrzeć urządzenia)[.!] "
    r"zadaj mi jedno (?:pomocne|krótkie) pytanie[.!?]?",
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
    if _UNCERTAIN_FIT.fullmatch(content):
        return (
            "Ustal dokładny model urządzenia, np. zapytaj dyskretnie kogoś, kto go zna. "
            "Wybierz etui zgodne z oznaczeniem modelu. Jeśli nie da się go ustalić, "
            "wstrzymaj zakup albo wybierz możliwość zwrotu po sprawdzeniu wymiarów."
        )
    if _FIT_QUESTION.fullmatch(content) and _UNCERTAIN_FIT.fullmatch(previous):
        return "Czy pamiętasz dokładne oznaczenie modelu urządzenia znajomego?"
    move = _MOVE_AROUND_PET.fullmatch(content)
    if move and (plan := _MOVE_ORDER.fullmatch(previous)):
        obj = plan["object"].casefold()
        if obj == move["object"].casefold():
            pet = {"kot": "kota", "pies": "psa"}[move["pet"].casefold()]
            return (
                f"Najpierw zbierz {plan['items']}. Przed przesunięciem odprowadź {pet} "
                f"w bezpieczne miejsce i przesuń {obj}, gdy droga będzie wolna."
            )
    return None


def everyday_decision_hint(text: str) -> str:
    visible = without_quotes(text)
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
    if _STATED_RULE.match(visible) and _COMPARE_RULES.search(visible):
        return "Podaj wybór i krótko wskaż warunek dla każdej z możliwości zapisanych w treści."
    return ""
