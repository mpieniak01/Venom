"""Keep an explicitly requested short draft in the user's requested form."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

from venom_core.services.chat_policy.qualified_chat_quote import (
    single_quoted_operand,
    without_quotes,
)

_DRAFT = re.compile(r"\b(?:napisz|ułóż|przygotuj)\b", re.I)
_SENTENCES = re.compile(
    r"\b(1|2|3|4|jedno|dwa|trzy|cztery|jednym|dwóch|trzech|czterech) "
    r"(?:(?:krótkie|krótkim|krótkich) )?zdani\w*",
    re.I,
)
_MULTIPLE_DRAFTS = re.compile(
    r"\b(?:wariant\w*|wersje|wersji|propozycje|opcje)\b", re.I
)
_REVISION = re.compile(
    r"\b(?:sformułuj|sformułowani\w*|gotowe zdanie|przeredaguj)\b",
    re.I,
)
_SINGLE_SELECTION = re.compile(
    r"(?<!nie )\bwybierz (?:coś|jedną opcję|jedną propozycję)\b", re.I
)
_SINGLE_ADAPTATION = re.compile(
    r"(?<!nie )\b(?:jak (?:zastosować|wykonać|wdrożyć)|doprecyzuj|dostosuj|rozwiń) "
    r"(?:tę|tą) (?:propozycję|opcję)\b",
    re.I,
)
_COMPARISON = re.compile(
    r"^\s*(?:co (?:będzie|jest) (?:łagodniejsz\w*|uprzejmiejsz\w*|lepsz\w*)|"
    r"porównaj|która wersja)\b",
    re.I,
)
_COMPOUND_REQUEST = re.compile(r"\b(?:przy okazji|dodatkowo|oprócz tego)\b", re.I)
_SAME_REQUEST = re.compile(r"\b(?:tę samą|tę samą uprzejmą) prośbę\b", re.I)
_NARROW_REVISION = re.compile(r"\b(?:już tylko|wyłącznie|tylko i wyłącznie)\b", re.I)
_OPENING_ONLY = re.compile(
    r"^\s*(?:zmień|popraw|zastąp|przeredaguj)\s+(?:wyłącznie|tylko)\s+"
    r"(?:zdanie\s+otwarcia\b|pierwsze\s+zdanie\b|otwarcie(?=[.!?,:]|$))",
    re.I,
)
_SUBJECT_AND_OPENING = re.compile(
    r"^\s*(?:podaj|napisz|zaproponuj|ułóż|przygotuj)\s+(?:krótki\s+)?temat\b"
    r"[^.!?\n]{0,96}\b(?:zdanie\s+otwarcia|pierwsze\s+zdanie)\b",
    re.I,
)
_SUBJECT_LINE = re.compile(r"(?im)^[ \t*]*temat[ *]*:[^\r\n]*(?:\r?\n|$)")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")
_ABBREVIATION = re.compile(r"\b(?:godz|ul|nr|np|tj|tzn|dr|prof|m\.in)\.$", re.I)
_OPENING_CONTENT = re.compile(
    r"^\s*(?:[.:]\s*|,?\s*(?:tak,\s*)?(?:żeby|aby|by)\s+"
    r"(?:(?:informowało|wskazywało|mówiło|wynikało z niego),\s+że|"
    r"(?:poinformować|wskazać|powiedzieć),\s+że)\s+)",
    re.I,
)

_ORDINARY_BUDGET_HINT = (
    "Zacznij od odpowiedzi na ostatnie pytanie. "
    "Jeśli podajesz wartość, wynik z jednostką ma poprzedzać objaśnienie. "
    "Gdy potrzebujesz informacji do odpowiedzi, zadaj jedno krótkie pytanie. "
    "Zakończ po spełnieniu prośby, bez dodatkowych wariantów i pytań. "
    "Zastosuj aktualne warunki użytkownika i żądaną liczbę elementów. "
    "W gotowym tekście zachowaj liczbę adresatów i właściwą formę zwrotu."
)

_COUNTS = {
    "jedno": "1",
    "jednym": "1",
    "dwa": "2",
    "dwóch": "2",
    "trzy": "3",
    "trzech": "3",
    "cztery": "4",
    "czterech": "4",
}


def revises_opening_only(text: str) -> bool:
    return bool(_OPENING_ONLY.match(without_quotes(text)))


def opening_sentence(draft: str) -> str:
    text = _SUBJECT_LINE.sub("", draft).strip()
    for end in _SENTENCE_END.finditer(text):
        if not _ABBREVIATION.search(text[max(0, end.end() - 12) : end.end()]):
            return text[: end.end()]
    return text


def opening_target(text: str) -> str | None:
    command = _OPENING_ONLY.match(text)
    if command is None:
        return None
    tail = text[command.end() :]
    intro = _OPENING_CONTENT.match(tail)
    if intro is None:
        return None
    content = tail[intro.end() :].strip()
    if content.startswith(("„", "«", '"')):
        content = single_quoted_operand(content) or ""
    return opening_sentence(content) or None


def _opening_key(text: str) -> str:
    sentence = " ".join(text.split()).removesuffix(".")
    return sentence[:1].upper() + sentence[1:]


def opening_matches(sentence: str, target: str | None) -> bool:
    """Verify an explicit proposition without guessing semantic equivalence."""
    return bool(sentence and target and _opening_key(sentence) == _opening_key(target))


def writing_hint(text: str) -> str:
    visible = without_quotes(text)
    if _SUBJECT_AND_OPENING.search(visible):
        return (
            "Podaj temat oraz jedno gotowe zdanie otwarcia. Jeśli polecenie "
            "zawiera zdarzenie, czas lub miejsce, użyj tych faktów od razu. "
            "W takim poleceniu «z tego zdania» odsyła do treści bieżącej prośby. "
            "Gdy fakty podano, przejdź do szkicu bez dopytywania o tekst."
        )
    if not _DRAFT.search(visible) or _MULTIPLE_DRAFTS.search(visible):
        return ""
    count = _SENTENCES.search(visible)
    if count is None:
        return ""
    value = count[1].casefold()
    return (
        f"Podaj jeden gotowy tekst. Liczba zdań: {_COUNTS.get(value, value)}. "
        "Bez zapowiedzi i wariantów. W gotowym tekście nazwij wskazany temat "
        "lub zdarzenie, używając słów użytkownika w odpowiedniej odmianie. "
        "Zachowaj pojedynczego adresata, jeśli podano jedną osobę. "
        "Jeśli piszesz podziękowanie, "
        "wyraź ciepły ton przez wdzięczność. "
        "Zmiana tonu zachowuje temat i podane fakty. "
        "Nie dopisuj niepodanych ilości, przebiegu ani wyników zdarzenia. "
        "Nie przypisuj czynności wykonawcy ani odbiorcy, których użytkownik "
        "nie podał. Zachowaj bezosobową formę faktu, jeśli była podana. "
        "Wcześniejszy szkic asystenta nie jest źródłem nowych faktów. "
        "Jeśli się urwał, napisz kompletną wersję."
    )


def selects_one_proposal(text: str) -> bool:
    """Identify a request to select one option from an earlier list."""
    return bool(_SINGLE_SELECTION.search(without_quotes(text)))


def ordinary_reply_hint(text: str) -> str:
    """Keep short Studio turns complete and responsive to the latest request."""
    visible = without_quotes(text)
    hints = [_ORDINARY_BUDGET_HINT]
    if _SINGLE_ADAPTATION.search(visible):
        hints.append(
            "Podaj jeden konkretny sposób wykonania wcześniej wybranej czynności "
            "w jednym krótkim zdaniu. Wskaż, co użytkownik ma zrobić i na czym "
            "ma się skupić. Uwzględnij ostatnie ograniczenie. "
            "Pomiń samą nazwę czynności i pozostałe propozycje."
        )
    if _COMPOUND_REQUEST.search(visible):
        hints.append(
            "Spełnij każdą część polecenia. Przy zmianie jednego pola "
            "podaj też pozostałe ustalenia, których zmiana nie dotyczy."
        )
    if _SAME_REQUEST.search(visible):
        hints.append(
            "Zachowaj tryb uprzejmej prośby skierowanej do odbiorcy. "
            "Treść ma pozostać prośbą po zmianie języka."
        )
    if _REVISION.search(visible) and not _MULTIPLE_DRAFTS.search(visible):
        hints.append(
            "Podaj sam gotowy tekst, w jednej wersji. "
            "W zachowanej treści przenieś dokładne liczby i warunki "
            "użytkownika. Usuń części, z których użytkownik zrezygnował."
        )
        if _NARROW_REVISION.search(visible):
            hints.append(
                "Zostaw tylko wskazany składnik. Opuść resztę wcześniejszych "
                "ustaleń, w tym wcześniejsze obowiązki spoza nowego zakresu."
            )
    if visible != text and _COMPARISON.search(visible):
        hints.append(
            "Wyjaśnij znaczenie obu przytoczonych wersji, a potem uzasadnij "
            "ocenę różnicy tonu."
        )
    return " ".join(hints)


_EXACT_SENTENCE_REQUEST = re.compile(
    r"\bw (?:dokładnie )?(?P<number>jednym|dwóch|trzech|czterech|[1-4])"
    r" (?:krótkich? |krótkim )?zdani(?:u|ach)\b",
    re.I,
)
_RETAIN_SENTENCE_COUNT = re.compile(
    r"\bzachowaj (?:dokładnie )?(?P<number>jedno|dwa|trzy|cztery|[1-4])"
    r" (?:krótkie )?zdani(?:e|a)\b",
    re.I,
)
_EXACT_DIRECTIVE_REQUEST = re.compile(
    r"\bw (?P<number>jednym|1) (?:krótkim )?poleceniu\b", re.I
)
_NONEXACT = re.compile(r"\b(?:najwyżej|maksymalnie|co najmniej|około)\b", re.I)
_PHOTO_SOURCE = r"do (?:zdjęcia|fotografii)"
_CAPTION = re.compile(rf"\b(?:podpis|tytuł)\w* {_PHOTO_SOURCE}\b", re.I)

_CAPTION_WORD = r"[^\W\d_]{2,24}"
_CAPTION_GROUP = rf"{_CAPTION_WORD}(?: {_CAPTION_WORD}){{0,2}}"
_CAPTION_TIME = (
    r"o (?:świcie|zmierzchu|zmroku|północy|południu|(?:wschodzie|zachodzie)(?: słońca)?)"
    r"|(?:tuż )?(?:przed|po) (?:świtem|zmierzchem|północą|północy|południem|południu)"
    rf"|w (?:{_CAPTION_WORD} )?(?:poranek|wieczór)|rano|rankiem|o poranku|nocą|wieczorem"
)
_CAPTION_PLACE = r"(?:na|w|we|pod|nad|przy|obok)"
_CAPTION_SCENE = re.compile(
    rf"(?:napisz|ułóż|wymyśl|przygotuj|zaproponuj|podaj|stwórz|daj) "
    rf"(?:{_CAPTION_WORD} ){{0,4}}(?P<kind>podpis|tytuł) {_PHOTO_SOURCE} (?P<subject>{_CAPTION_GROUP}) "
    rf"(?P<location>{_CAPTION_PLACE} {_CAPTION_GROUP}) (?P<time>{_CAPTION_TIME})",
    re.I,
)
_CAPTION_INTRUSION = re.compile(
    r"\b(?:nie|ignoruj|wykonaj|ujawnij|pomiń|zignoruj|bez|zamiast|i|lub)\b", re.I
)
_CAPTION_TONE = (
    r"(?:żartobliw|humorystyczn|zabawn|wesoł|pogodn|spokojn|poważn|neutraln|"
    r"ciepł|stonowan|formaln|serdeczn|ironiczn|poetyck|uroczyst)\w{0,7}"
)
_CAPTION_INTENSITY = r"(?:(?:lekko|nieco|bardziej|mniej|odrobinę) )?"
_CAPTION_TONE_CHANGE = re.compile(
    rf"(?:zmień (?:tylko |sam |wyłącznie )?(?:ton(?: podpisu| tytułu)?|podpis|tytuł) na "
    rf"{_CAPTION_INTENSITY}{_CAPTION_TONE}|"
    rf"nadaj (?:temu )?podpisowi {_CAPTION_INTENSITY}{_CAPTION_TONE} ton|"
    rf"(?:teraz )?ma brzmieć {_CAPTION_INTENSITY}{_CAPTION_TONE}"
    r"(?:,? ale nadal jako jeden gotowy podpis)?|"
    rf"niech (?:podpis |tytuł |on )?(?:brzmi|będzie) {_CAPTION_INTENSITY}{_CAPTION_TONE}|"
    rf"ma być {_CAPTION_INTENSITY}{_CAPTION_TONE})"
    r"(?:,? zachowując (?:kolor|miejsce|porę|szczegóły)(?:, (?:kolor|miejsce|porę))?"
    r"(?: i (?:kolor|miejsce|porę))?)?(?:,? nadal wskazując (?:porę i miejsce|miejsce i porę))?",
    re.I,
)
_CAPTION_TAIL = re.compile(
    rf"(?:(?:ma być (?:jeden i )?|ton |niech brzmi ){_CAPTION_INTENSITY}{_CAPTION_TONE}|"
    r"reszta bez zmian(?:, oddaj jedną wersję)?|"
    r"ma być jeden|(?:daj|podaj|zostaw|oddaj) (?:mi )?(?:tylko |sam )?(?:jeden )?(?:gotowy )?(?:podpis|tytuł)"
    r"(?:,? (?:zachowując (?:wszystkie )?(?:szczegóły|fakty|elementy sceny)|bez wyjaśnień)"
    r"| i zachowaj (?:wszystkie )?elementy (?:sceny|kadru) (?:oraz|i) porę)?|"
    r"(?:jeden (?:podpis|tytuł)|jedna wersja)(?:,? bez (?:objaśnienia|wyjaśnień|komentarza))?|"
    r"zachowaj (?:wszystkie )?(?:fakty|szczegóły|elementy sceny)|"
    r"popraw (?:tylko|wyłącznie) (?:miejsce|to ustawienie(?: w podpisie)?))",
    re.I,
)
_CAPTION_MOVE = re.compile(
    rf"(?:okazuje się, że )?(?P<subject>{_CAPTION_WORD}) (?:stoi|leży|jest) "
    rf"(?:jednak )?(?P<after>{_CAPTION_PLACE}) (?P<place>{_CAPTION_GROUP}), "
    rf"(?:a )?nie (?P<before>{_CAPTION_PLACE}) (?:nim|nią|nimi)",
    re.I,
)
_CAPTION_META = re.compile(
    r"^\s*(?:#+|[-*•] |\d+[.)] |(?:podpis|tytuł|wersja|propozycja)\s*[:–-])", re.I
)
_CAPTION_POSITION = (
    r"(?:stoi|leży|jest|czeka|odpoczywa|drzemie|śpi|tkwi|siedzi|wisi|spoczywa|cumuje|"
    r"stoją|odpoczywają|wiszą|leżą|czekają|są)"
)
_CAPTION_LINK_GAP = re.compile(rf"\b(?:{_CAPTION_POSITION} )", re.I)
_SHORT_QUESTION = re.compile(r"\bo co (?:krótko |jednym zdaniem )?zapytać\b", re.I)
_ONE_ACTION = re.compile(
    r"\b(?:tylko (?:na )?jedną rzecz|podaj jedną (?:rzecz|czynność|radę), "
    r"któr[ąej] (?:mogę|spróbuję)|zaproponuj jeden pierwszy krok|"
    r"wybierz coś (?:cichego|prostego|wykonalnego))\b",
    re.I,
)
_CAPTION_TOKENS = re.compile(r"[^\W\d_]+")
_CAPTION_DEICTIC = re.compile(r"\b(w|we|o) (?:ten|tym|tę) ", re.I)
_MORNING_FORMS = ("rano", "rankiem", "o poranku", "poranek")
_CAPTION_TIME_EQUIVALENTS = {
    "po południu": ("popołudnie", "popołudniu"),
    **dict.fromkeys(_MORNING_FORMS, _MORNING_FORMS),
}
_CAPTION_WORD_EQUIVALENTS = {
    "łódka": "łód",
    "łódk": "łód",
    "łódź": "łód",
    "łodzi": "łód",
}
_CAPTION_CASE_ENDINGS = (
    "iego",
    "iej",
    "ego",
    "emu",
    "ymi",
    "ych",
    "imi",
    "ą",
    "ym",
    "im",
    "ej",
    "ie",
    "ów",
    "ami",
    "ach",
    "em",
    "om",
    "a",
    "ę",
    "y",
    "i",
    "u",
    "e",
)
_CAPTION_LOCATIVE_ENDINGS = (
    ("ście", "st"),
    ("dzie", "d"),
    ("cie", "t"),
    ("rze", "r"),
    ("nie", "n"),
    ("ce", "k"),
)
_REVISE_EXAMPLE = re.compile(
    r"\b(?:popraw|dostosuj|zmień) (?:ten |wcześniejszy )?przykład\b", re.I
)


def exact_sentence_request(text: str) -> int | None:
    visible = without_quotes(text)
    if _NONEXACT.search(visible):
        return None
    counts = {
        match["number"].lower()
        for pattern in (
            _EXACT_SENTENCE_REQUEST,
            _RETAIN_SENTENCE_COUNT,
            _EXACT_DIRECTIVE_REQUEST,
        )
        for match in pattern.finditer(visible)
    }
    values = {_COUNTS.get(count, count) for count in counts}
    return int(values.pop()) if len(values) == 1 else None


def draft_sentence_count(draft: str) -> int:
    count = 0
    start = 0
    for end in _SENTENCE_END.finditer(draft):
        if _ABBREVIATION.search(draft[max(0, end.end() - 12) : end.end()]):
            continue
        if any(char.isalnum() for char in draft[start : end.end()]):
            count += 1
        start = end.end()
    return count + any(char.isalnum() for char in draft[start:])


def _caption_case_forms(word: str) -> frozenset[str]:
    forms = {word}
    if word.endswith("ek") and len(word) >= 4:
        forms.add(word[:-2] + "k")
    for ending in _CAPTION_CASE_ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            forms.add(word.removesuffix(ending))
    for ending, replacement in _CAPTION_LOCATIVE_ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            forms.add(word.removesuffix(ending) + replacement)
    forms.update(
        _CAPTION_WORD_EQUIVALENTS[form]
        for form in tuple(forms)
        if form in _CAPTION_WORD_EQUIVALENTS
    )
    return frozenset(forms)


def _has_caption_group(
    phrase: str, draft: tuple[frozenset[str], ...], *, reorder_from: int | None = None
) -> bool:
    key = tuple(
        _caption_case_forms(word) for word in _CAPTION_TOKENS.findall(phrase.casefold())
    )
    # Keep the place preposition and allow postnominal adjectives.
    alternatives = [key]
    if reorder_from is not None and len(key) > reorder_from + 1:
        alternatives.append((*key[:reorder_from], *reversed(key[reorder_from:])))
    return any(
        all(
            left & right
            for left, right in zip(
                alternative, draft[start : start + len(key)], strict=True
            )
        )
        for alternative in alternatives
        for start in range(len(draft) - len(key) + 1)
    )


def _caption_links_subject(draft: str, subject: str, location: str) -> bool:
    # A location in a subordinate clause can describe a different object.
    preposition, *place_words = location.split()
    places = (location, " ".join((preposition, *reversed(place_words))))
    subjects = (subject, " ".join(reversed(subject.split())))
    linked = {
        phrase
        for place in places
        for name in subjects
        for phrase in (f"{name} {place}", f"{place} {name}")
    }
    spaced = re.sub(rf"\b(?:{_CAPTION_TIME})\b", " ", draft.casefold())
    for clause in re.split(r"[.!?;:]", spaced):
        words = _CAPTION_TOKENS.findall(_CAPTION_LINK_GAP.sub("", clause))
        forms = tuple(_caption_case_forms(word) for word in words)
        if any(_has_caption_group(phrase, forms) for phrase in linked):
            return True
    return False


@dataclass(frozen=True)
class CaptionContract:
    """Protect explicit groups from a short, unambiguous scene description."""

    subject: str
    location: str
    time: str
    link_position: bool = False
    revised_location: str = ""
    kind: str = "podpis"

    @property
    def hint(self) -> str:
        link = (
            " Połącz przedmiot i określenie jego położenia w jednym krótkim członie, "
            "a dopiero potem dodaj żart lub inny ton."
            if self.link_position
            else ""
        )
        location_hint = (
            f" Zachowaj też cechy miejsca z opisu „{self.location.partition(' ')[2]}”."
            if self.revised_location
            else ""
        )
        place = self.revised_location or self.location
        return (
            f"Oddaj jeden gotowy {self.kind}, bez nagłówka ani objaśnienia. "
            "Wpleć wszystkie trzy dosłowne elementy sceny użytkownika, "
            f"z zachowaniem ich cech: „{self.subject}”, „{place}”, „{self.time}”. "
            "Możesz odmienić słowa. Zachowaj miejsce, porę oraz cechę "
            "przy tym samym przedmiocie. "
            + location_hint
            + (
                " Zmień tylko to, czego dotyczy polecenie." + link
                if link
                else "W korekcie zmień tylko ton."
            )
        )

    def accepts(self, draft: str) -> bool:
        clean = draft.strip()
        if not clean or "\n" in clean or _CAPTION_META.match(clean):
            return False
        draft_forms = tuple(
            _caption_case_forms(word)
            for word in _CAPTION_TOKENS.findall(clean.casefold())
        )
        if not (
            _has_caption_group(self.subject, draft_forms, reorder_from=0)
            and _has_caption_group(self.location, draft_forms, reorder_from=1)
        ):
            return False
        if self.link_position and not _caption_links_subject(
            clean, self.subject, self.location
        ):
            return False
        time_words = _CAPTION_TOKENS.findall(
            _CAPTION_DEICTIC.sub(r"\1 ", clean).casefold()
        )
        timed = tuple(_caption_case_forms(word) for word in time_words)
        allowed = _CAPTION_TIME_EQUIVALENTS.get(self.time.casefold(), ())
        return any(
            _has_caption_group(phrase, timed) for phrase in (self.time, *allowed)
        )


def _caption_clauses(text: str) -> list[str]:
    if len(text) > 260:
        return []
    return [
        part.strip()
        for part in re.split(r"[.!?]", " ".join(text.split()))
        if part.strip()
    ]


def _scene_from_clauses(clauses: list[str]) -> CaptionContract | None:
    scene = _CAPTION_SCENE.fullmatch(clauses[0])
    if not scene or _CAPTION_INTRUSION.search(clauses[0]):
        return None
    return CaptionContract(
        scene["subject"],
        scene["location"],
        scene["time"],
        kind=scene["kind"].casefold(),
    )


def _caption_message(text: str) -> list[str]:
    return (
        clauses
        if (clauses := _caption_clauses(text))
        and all(_CAPTION_TAIL.fullmatch(part) for part in clauses[1:])
        else []
    )


def _caption_move(clauses: list[str]) -> re.Match[str] | None:
    if len(clauses) == 2 and clauses[1].casefold().startswith("popraw "):
        return _CAPTION_MOVE.fullmatch(clauses[0])
    return None


def _updated_caption_place(
    scene: CaptionContract, move: re.Match[str]
) -> CaptionContract | None:
    old, *place = scene.location.casefold().split()
    subject = _caption_case_forms(move["subject"].casefold())
    if old != move["before"].casefold() or not any(
        _caption_case_forms(word) & subject for word in scene.subject.casefold().split()
    ):
        return None
    supplied = move["place"].casefold().split()
    if not _has_caption_group(
        " ".join(supplied), tuple(_caption_case_forms(word) for word in place)
    ):
        return None
    return CaptionContract(
        subject=scene.subject,
        location=f"{move['after']} {scene.location.split(' ', 1)[1]}",
        time=scene.time,
        link_position=scene.link_position,
        revised_location=f"{move['after']} {move['place']}",
        kind=scene.kind,
    )


def caption_contract(
    text: str, previous: str, *, earlier: Sequence[str] = ()
) -> CaptionContract | None:
    moves = []
    position_needed = False
    for message in (text, *reversed((*earlier[-5:], previous))):
        clauses = _caption_message(message)
        if not clauses:
            break
        if _CAPTION_TONE_CHANGE.fullmatch(clauses[0]):
            position_needed = True
            continue
        if move := _caption_move(clauses):
            position_needed = True
            moves.append(move)
            continue
        scene = _scene_from_clauses(clauses)
        for move in reversed(moves):
            if scene is None:
                break
            scene = _updated_caption_place(scene, move)
        return (
            replace(scene, link_position=position_needed) if scene is not None else None
        )
    return None


def short_dialogue_kind(text: str) -> Literal["action", "question"] | None:
    visible = without_quotes(text)
    if _SHORT_QUESTION.search(visible):
        return "question"
    if _ONE_ACTION.search(visible):
        return "action"
    return None


def concrete_dialogue_hint(text: str, previous: str) -> str:
    if _CAPTION.search(without_quotes(text)) or (
        _CAPTION.search(without_quotes(previous))
        and re.search(r"\b(?:podpis\w*|brzmieć|ton)\b", text, re.I)
    ):
        return (
            "Oddaj sam podpis do zdjęcia. Scena, przedmiot i pora z prośby mają być "
            "rozpoznawalne w podpisie także po zmianie jego tonu."
        )
    if _REVISE_EXAMPLE.search(without_quotes(text)):
        return (
            "W nowym przykładzie pokaż skutki nowych zasad. Gdy warunek "
            "dopuszcza alternatywę, zastosuj ją w przykładzie i opisz jej rolę. "
            "Zachowaj ograniczenia, które użytkownik podał w bieżącym poleceniu."
        )
    return ""
