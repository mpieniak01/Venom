"""Keep short, plain Studio explanations on the topic the user selected."""

from __future__ import annotations

import re
from collections.abc import Sequence

from venom_core.contracts.chat import HistoryMessage
from venom_core.services.chat_policy.qualified_chat_quote import (
    is_text_transformation,
    without_quotes,
)

_EXPLAIN = re.compile(
    r"\b(?:wyjaśnij|wytłumacz|opisz prosto|skąd się bierze|na czym polega|jak działa|dlaczego)\b",
    re.I,
)
_DEFINITION = re.compile(
    r"\b(?:co (?:to znaczy|oznacza|to jest)|czym (?:jest|są))\b", re.I
)
_DISTINCTION = re.compile(
    r"\b(?:jak (?:można )?(?:odróżni\w*|rozróżni\w*)|co odróżnia|"
    r"czym [^.!?\n]{1,80}\b(?:różni|różnią) się)\b",
    re.I,
)
_OBSERVATION = re.compile(
    r"\b(?:po czym (?:się )?(?:pozna|rozpozna|stwierdz)\w*|"
    r"jak (?:mogę |można )?(?:pozna|rozpozna|stwierdzi)\w*[, ]+(?:czy|że))\b",
    re.I,
)
_RHYME = re.compile(r"\brym(?:y|u|em|ie|ów|ami|ach|ować|ował\w*|uj[eą]\w*)?\b", re.I)
_SOUND_FRAGMENT = re.compile(
    r"\b(?:brzmi\w*|głosk\w*|sylab\w*|końców\w*|wymow\w*|akcent\w*)\b", re.I
)
_SOUND_PAIR = re.compile(
    r"\b(?:(?:w (?:tym|tych|tej|obu|obydwu)|(?:z|dla) (?:tej|tych)) "
    r"(?:\w+ ){0,2}(?:par(?:y|ze|ę|ą)|słow\w*|wyraz\w*))\b",
    re.I,
)
_PAIR_REVISION = re.compile(
    r"^\s*(?:podaj|dobierz|zaproponuj) (?:inną|nową|drugą|kolejną) parę\b", re.I
)
_EXAMPLE_REQUEST = re.compile(
    r"^\s*(?:(?:teraz|a) )?(?:(?:pokaż|wyjaśnij|opisz|zilustruj) (?:to )?na przykładzie"
    r"|(?:pokaż|podaj) (?:mi )?(?:jeden |konkretny )?przykład(?: tego)?"
    r"(?=[.!?\s]*$))\b",
    re.I,
)
_EXAMPLE_DETAIL = re.compile(
    r"^\s*(?:któr\w+|co|gdzie|w którym miejscu)\b[^.!?\n]{0,80}"
    r"\b(?:obu|obydwu|w tym przykładzie|w tej parze|podan\w+|użyt\w+)\b",
    re.I,
)
_EXAMPLE_CHANGE = re.compile(
    r"\b(?:(?:zamiast[^.!?\n]*\b(?:użyj|podaj|weź|wybierz|pokaż)"
    r"|(?:zmień|zamień|zastąp|pokaż na innym|użyj innego))\s+"
    r"(?:innego\s+|inny\s+|nowego\s+|nowy\s+)?przykład\w*)\b",
    re.I,
)
_USER_FORMAT = re.compile(
    r"\b(?:szczegółowo|wyczerpująco|obszernie|krok po kroku|"
    r"minimum|co najmniej|w (?:\d+|jednym|dwóch|trzech|czterech|pięciu|kilku)"
    r" (?:\w+ )?(?:zdaniu|zdaniach|punktach|akapitach))\b",
    re.I,
)
_PROTECTION = re.compile(
    r"\b(?:pas\w* bezpieczeństw\w*|zabezpiecze\w*|osłon\w*|blokad\w*|kask\w*)\b",
    re.I,
)
_MATCHED_CONDITIONS = re.compile(
    r"\b(?:w tym samym|w tej samej|w takich samych|przy tej samej|przy tych samych)\b",
    re.I,
)
_MATCHED_CONDITIONS_HINT = (
    "Zachowaj wspólny warunek porównania w wyjaśnieniu i w nowym przykładzie."
)
_PROTECTION_HINT = (
    "Przy opisie zabezpieczenia nazwij, co stałoby się bez niego i dlaczego, "
    "a potem co zmienia samo zabezpieczenie. Nie przypisuj zabezpieczeniu "
    "zjawiska, któremu przeciwdziała."
)
_COMPACT = (
    "W prostym wyjaśnieniu podaj mechanizm od razu, a potem jeden przykład. "
    "Zmieść całość w najwyżej trzech krótkich zdaniach. "
    "Bez wstępu, listy i osobnego podsumowania."
)
_TIGHT_BUDGET = (
    "Dwa krótkie zdania, razem najwyżej 32 słowa. W pierwszym zdaniu podaj "
    "mechanizm, w drugim pokaż go na wymaganym przykładzie. "
    "Bez wstępu, listy i podsumowania."
)
_CHANGE_ONLY = (
    "Zachowaj zjawisko z poprzedniej prośby użytkownika. Zmień tylko przykład. "
    "Wyjaśnij to samo zjawisko od początku na nowym przykładzie. "
    "Poprzedni szkic asystenta mógł być przerwany."
)


_DEFINITION_HINT = (
    "Zacznij od cechy lub relacji, która definiuje pojęcie. "
    "Efekt typowy, częsta wskazówka i przykład mogą ją zilustrować."
)
_DISTINCTION_HINT = (
    "Najpierw podaj cechę lub relację, według której rozróżnia się obie możliwości. "
    "Jeśli chodzi o rozpoznanie w praktyce, podaj obserwację lub próbę i wyjaśnij, "
    "co jej wynik mówi o każdej z możliwości. Odróżnij wskazówkę od pewnego rozstrzygnięcia."
)
_OBSERVATION_HINT = (
    "Podaj kryterium rozpoznania z podanych obserwacji. "
    "Gdy trzeba porównać dane, wskaż wprost relację i jej punkt odniesienia. "
    "Jeśli podane dane wystarczają, użyj ich. Jeśli nie, wskaż brakującą obserwację "
    "oraz to, co jej wynik pozwoli ustalić."
)
_RHYME_HINT = (
    "Jeśli zadanie wymaga doboru lub oceny rymu, porównaj osobno końcówkę każdego wyrazu "
    "od ostatniej akcentowanej samogłoski do końca wymowy. "
    "Przy dokładnym rymie wszystkie głoski w obu końcówkach muszą się zgadzać. "
    "Nie pomijaj głosek wewnątrz żadnej końcówki. Zachowaj zadany typ wyrazów. "
    "Jeśli pytają o wspólny fragment, sprawdź oba słowa z aktualnej pary od nowa "
    "i podaj faktycznie zgodne brzmienie."
)
_EXAMPLE_REQUEST_HINT = (
    "Zilustruj zasadę z bieżącego wyjaśnienia. Przed odpowiedzią dobierz jeden przykład "
    "spełniający wszystkie warunki użytkownika. Wskaż krótko, w czym przykład pokazuje zasadę. "
    "Podaj tylko trafny przykład i zakończ. Jeśli nie znajdujesz zgodnego przykładu, "
    "powiedz to krótko i nie wyliczaj nietrafionych prób."
)
_EXAMPLE_DETAIL_HINT = (
    "Odpowiedz o przykładzie faktycznie użytym w poprzedniej odpowiedzi. "
    "Wskaż dokładny element lub relację w tym przykładzie. "
    "Jeśli przykład naruszał podane warunki, krótko popraw go i wskaż element w poprawionej wersji."
)


def _is_explanation(text: str) -> bool:
    return not is_text_transformation(text) and any(
        kind.search(text)
        for kind in (_EXPLAIN, _DEFINITION, _DISTINCTION, _OBSERVATION)
    )


def _rhyme_followup(text: str) -> bool:
    return bool(
        _PAIR_REVISION.search(text)
        or (_SOUND_PAIR.search(text) and _SOUND_FRAGMENT.search(text))
    )


def _rhyme_hint(visible: str, history: Sequence[HistoryMessage]) -> str:
    if _RHYME.search(visible):
        return _RHYME_HINT
    if not _rhyme_followup(visible):
        return ""
    for turn in reversed(history):
        if turn.role != "user":
            continue
        if is_text_transformation(turn.content):
            break
        previous = without_quotes(turn.content)
        if _RHYME.search(previous):
            return _RHYME_HINT
        if not _rhyme_followup(previous):
            break
    return ""


def _example_hint(visible: str, history: Sequence[HistoryMessage]) -> str:
    users = [without_quotes(turn.content) for turn in history if turn.role == "user"]
    if not users:
        return ""
    if _EXAMPLE_REQUEST.search(visible) and _is_explanation(users[-1]):
        return _EXAMPLE_REQUEST_HINT
    if (
        len(users) >= 2
        and _EXAMPLE_DETAIL.search(visible)
        and _EXAMPLE_REQUEST.search(users[-1])
        and _is_explanation(users[-2])
    ):
        return _EXAMPLE_DETAIL_HINT
    return ""


def changes_example(text: str) -> bool:
    return not is_text_transformation(text) and bool(
        _EXAMPLE_CHANGE.search(without_quotes(text))
    )


def active_explanation_topic(history: Sequence[HistoryMessage]) -> str:
    for turn in reversed(history):
        if turn.role == "user" and not changes_example(turn.content):
            return turn.content if _is_explanation(without_quotes(turn.content)) else ""
    return ""


def has_explicit_explanation_format(text: str) -> bool:
    return _USER_FORMAT.search(without_quotes(text)) is not None


def explanation_hint(
    text: str, history: Sequence[HistoryMessage], *, token_budget: int | None = None
) -> str:
    visible = without_quotes(text)
    if is_text_transformation(text):
        return ""
    if rhyme := _rhyme_hint(visible, history):
        return rhyme
    if _DISTINCTION.search(visible):
        return _DISTINCTION_HINT
    if _OBSERVATION.search(visible):
        return _OBSERVATION_HINT
    if _DEFINITION.search(visible):
        return _DEFINITION_HINT
    if example := _example_hint(visible, history):
        return example
    if _USER_FORMAT.search(visible):
        return ""
    compact = (
        _TIGHT_BUDGET if token_budget is not None and token_budget <= 96 else _COMPACT
    )
    topic = visible
    revision = ""
    if changes_example(text):
        previous = without_quotes(active_explanation_topic(history))
        if _is_explanation(previous):
            topic = previous
            revision = _CHANGE_ONLY
    if not _is_explanation(topic):
        return ""
    protection = _PROTECTION_HINT if _PROTECTION.search(topic) else ""
    conditions = _MATCHED_CONDITIONS_HINT if _MATCHED_CONDITIONS.search(topic) else ""
    return " ".join(filter(None, (revision, compact, protection, conditions)))
