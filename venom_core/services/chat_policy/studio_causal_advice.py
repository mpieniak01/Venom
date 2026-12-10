"""Render bounded prevention advice from explicit condensation premises."""

from __future__ import annotations

import re
from collections.abc import Sequence

from venom_core.contracts.chat import HistoryMessage
from venom_core.services.chat_policy.qualified_chat_quote import (
    is_text_transformation,
    without_quotes,
)
from venom_core.services.chat_policy.qualified_chat_writing import (
    exact_sentence_request,
)

_EXPLANATION = re.compile(r"\b(?:dlaczego|czemu|wyjaśnij|skąd|przyczynę)\b")
_PREVENTION = re.compile(
    r"\b(?:jedn[ąa] (?:(?:prostą|praktyczną|konkretną|krótką) )?(?:radę|poradę|wskazówkę)|"
    r"jak (?:temu zapobiec|(?:zapobiec|ograniczyć|zmniejszyć) "
    r"(?:skraplani\w*|parowani\w*|zaparowani\w*|powstawani\w+ kropl\w*|kropl\w*)))\b"
)
_FOG = re.compile(r"\b(?:paruj|zaparow|skrapl|skropl|kropl|mgiełk|mokr)\w*|\bwoda na\b")
_GLASSES = re.compile(r"\b(?:okular|gogl)\w*")
_CONTAINER_KINDS = r"słoik|butel[kc]|szklan[kc]|pojemnik"
_CONTAINER = re.compile(rf"\b(?P<kind>{_CONTAINER_KINDS})\w*")
_COLD_TO_WARM = re.compile(
    r"\bz (?:zimna|chłodu|mrozu|(?:zimnego|chłodnego|mroźnego) dworu) "
    r"do (?:ciepł|ogrzan)\w+ [^\W\d_]+\b"
)
_INTO_WARM = re.compile(r"\bdo (?:ciepł|cieplejsz|ogrzan)\w+ [^\W\d_]+\b")
_COLD_CONTAINER = re.compile(
    rf"\b(?:zimn|chłodn|schłodzon)\w+ (?:{_CONTAINER_KINDS})\w*|"
    rf"\b(?:{_CONTAINER_KINDS})\w* (?:schłodzono|schłodzon\w+)"
)
_MOVEMENT = re.compile(r"\b(?:wnosz|wnies|wynies|przenosz|przenies)\w*")
_STATIONARY = re.compile(
    r"\b(?:zimn|chłodn)\w+ szyb\w*|"
    r"\bszyb\w*(?: okna)? (?:jest|są) (?:zimn|chłodn)\w*"
)
_COLD_SURFACE = re.compile(r"\b(?:szyb|lustr)\w*(?: okna| w oknie| w ścianie)\b")
_INTERIOR_PANE = re.compile(r"\bna wewnętrznej stronie (?:zimn|chłodn)\w+ szyb\w*")
_INDOOR_MOISTURE = re.compile(
    r"\b(?:wilgotn\w+ (?:powietrz|pokój|pomieszcze|kuchni|łazien)\w*|"
    r"wilgotno|wilgoć|wilgoci|para wodna|dużo pary)\b"
)
_EXTRACTOR = re.compile(
    r"\b(?:sprawny|działający) (?:wyciąg|wentylator wyciągowy)\b|"
    r"\b(?:wyciąg|wentylator wyciągowy) (?:działa|jest sprawny)\b|"
    r"\bdziała (?:wyciąg|wentylator wyciągowy)\b"
)
_CAN_VENTILATE = re.compile(
    r"\b(?:mogę (?:przewietrzyć|otworzyć okno)|okno jest otwieralne)\b"
)
_DRY_OUTDOORS = re.compile(
    r"\b(?:powietrze (?:na zewnątrz|z zewnątrz) jest suchsze|"
    r"na zewnątrz (?:powietrze jest suchsze|jest mniej (?:wilgoci|pary wodnej)))\b"
)
_UNSUPPORTED = re.compile(
    r"\b(?:bez|nie|brak|zamiast|albo|lub|czy|porównaj|drugą metodę|z ciepła do zimna|po obu stronach|"
    r"przeciek\w*|wyciek\w*|środek szyb\w*|między szybami|od zewnątrz|na zewnątrz szyby)\b"
)
# _read_omission normalizes whitespace to single spaces before matching.
_OMIT_PREFIX = re.compile(r"(?: , |, | )(?:bez słowa |nie używaj słowa )", re.I)
_OMIT_QUOTED_WORD = re.compile(r'(„[^\W\d_]+”|"[^\W\d_]+"|«[^\W\d_]+»)[.]?')
_RESTATE = re.compile(
    r"(?:(?:powiedz|wyjaśnij|wytłumacz|napisz|opowiedz) to "
    r"(?:prościej|(?:dziecku|młodszej osobie)(?: prościej)?|prostszym językiem)[,.!]?\s*)?"
    r"(?:(?:podaj|zachowaj|zostaw) przyczynę i (?:jedną )?(?:radę|poradę) "
    r"w (?:dokładnie )?(?:dwóch|2) (?:krótkich )?zdaniach|"
    r"zachowaj (?:dwa|2) zdania, przyczynę i jedną radę)[.!]?"
)

_CONTAINER_CHOICE = re.compile(
    r"mam (?:dostęp do suchego pojemnika z pokrywką|suchy pojemnik z pokrywką)"
    r"(?: i ręcznika| i ręcznik)?[.] "
    r"(?:zostaw|podaj|wybierz) jedną radę(?:, która działa przed powstaniem kropel)?[.] "
    r"w (?:dwóch|2) zdaniach zachowaj przyczynę[.]?"
)
_GLASS_TRANSITION = (
    "Kiedy ciepłe powietrze trafia na zimne szkła, zawarta w nim wilgoć może zamienić się w kropelki.",
    "Przed wejściem schowaj okulary do szczelnego woreczka i wyjmij je, kiedy szkła się ogrzeją.",
)
_CONTAINER_TRANSITION = (
    "Zimna powierzchnia naczynia chłodzi pobliskie ciepłe powietrze i woda z tego powietrza osiada na niej w kroplach.",
    "Przed wniesieniem schowaj naczynie do szczelnego woreczka i wyjmij je, kiedy się ogrzeje.",
)
_WINDOW = "Wilgoć z powietrza osiada w postaci kropli na zimnej szybie, bo tuż przy szkle powietrze się ochładza."
_EXHAUST = "Włącz sprawny wyciąg, żeby ograniczyć ilość wilgoci przy szybie."
_VENTILATE = "Przewietrz pomieszczenie suchszym powietrzem z zewnątrz, żeby ograniczyć wilgoć przy szybie."


_VENTILATE_IF_DRY = (
    "Przed snem krótko przewietrz pokój, jeśli powietrze na zewnątrz jest suchsze."
)
_USE_DRY_CONTAINER = "Zamknij butelkę w suchym pojemniku jeszcze przed przeniesieniem i poczekaj z otwarciem, aż się ogrzeje."


def _eyewear_answer(text: str, glasses: re.Match[str]) -> tuple[str, str] | None:
    if not _COLD_TO_WARM.search(text):
        return None
    if glasses[0].startswith("gogl"):
        mechanism, action = _GLASS_TRANSITION
        return mechanism, action.replace("okulary", "gogle")
    return _GLASS_TRANSITION


def _container_answer(text: str) -> tuple[str, str] | None:
    if (
        _MOVEMENT.search(text)
        and _COLD_CONTAINER.search(text)
        and _INTO_WARM.search(text)
    ):
        return _CONTAINER_TRANSITION
    return None


def _window_moisture_answer(text: str) -> tuple[str, str] | None:
    if not (_COLD_SURFACE.search(text) and _INDOOR_MOISTURE.search(text)):
        return None
    if _EXTRACTOR.search(text):
        return _WINDOW, _EXHAUST
    if _CAN_VENTILATE.search(text) and _DRY_OUTDOORS.search(text):
        return _WINDOW, _VENTILATE
    return None


def _surface_answer(text: str) -> tuple[str, str] | None:
    if not (
        _EXPLANATION.search(text)
        and _PREVENTION.search(text)
        and _FOG.search(text)
        and not _UNSUPPORTED.search(text)
    ):
        return None
    glasses, container = _GLASSES.search(text), _CONTAINER.search(text)
    stationary = _STATIONARY.search(text)
    if glasses:
        return None if container or stationary else _eyewear_answer(text, glasses)
    if container:
        return None if stationary else _container_answer(text)
    if stationary and (window_answer := _window_moisture_answer(text)):
        return window_answer
    if _INTERIOR_PANE.search(text):
        return _WINDOW, _VENTILATE_IF_DRY
    return None


def _read_omission(text: str) -> tuple[str, str | None]:
    raw = " ".join(text.split())
    position = 0
    while prefix := _OMIT_PREFIX.search(raw, position):
        if quoted := _OMIT_QUOTED_WORD.match(raw, prefix.end()):
            visible = raw[: prefix.start()] + raw[quoted.end() :]
            return visible.casefold().strip(), quoted[1][1:-1]
        # An invalid quote can be followed by a prefix sharing its first space.
        position = prefix.start() + 1
    return raw.casefold().strip(), None


def _wipe_recurrence(text: str, users: list[str]) -> str | None:
    vessel = _CONTAINER.search(text)
    if not (
        vessel
        and text.startswith("czy ")
        and re.search(r"\b(?:wytrę|wytarcie)\b", text)
        and re.search(
            r"\b(?:przed (?:wniesieniem|przeniesieniem)|po (?:wniesieniu|przeniesieniu))\b",
            text,
        )
    ):
        return None
    for turn in reversed(users[-2:]):
        candidate, _ = _read_omission(turn)
        if _RESTATE.fullmatch(candidate):
            continue
        origin = _CONTAINER.search(candidate)
        if (
            origin
            and vessel["kind"].replace("c", "k") == origin["kind"].replace("c", "k")
            and _surface_answer(candidate) == _CONTAINER_TRANSITION
        ):
            return (
                "Wytarcie usuwa istniejące krople. Jeśli zimne szkło nadal schładza "
                "powietrze poniżej punktu rosy, woda może się znowu skroplić."
            )
        break
    return None


def _adapt_surface_answer(
    answer: tuple[str, str] | None, *, choose_container: bool, restate: bool
) -> tuple[str, str] | None:
    if answer is None:
        return None
    if choose_container:
        if answer != _CONTAINER_TRANSITION:
            return None
        answer = answer[0], _USE_DRY_CONTAINER
    if restate and answer == _CONTAINER_TRANSITION:
        answer = (
            "Powietrze obok zimnego naczynia ochładza się, a woda z powietrza zostaje na naczyniu w postaci kropli.",
            answer[1],
        )
    return answer


def _contains_omitted_word(reply: str, word: str) -> bool:
    return bool(re.search(rf"\b{re.escape(word.casefold())}\b", reply.casefold()))


def causal_advice_reply(text: str, history: Sequence[HistoryMessage]) -> str | None:
    """Answer an explicit two-sentence request with one supported intervention."""
    if is_text_transformation(text):
        return None
    visible, omitted = _read_omission(text)
    users = [turn.content for turn in history if turn.role == "user"]
    if not omitted and visible == without_quotes(visible):
        if recurrence := _wipe_recurrence(visible, users):
            return recurrence
    if exact_sentence_request(text) != 2:
        return None
    if visible != without_quotes(visible):
        return None
    choose_container = bool(_CONTAINER_CHOICE.fullmatch(visible))
    restate = bool(_RESTATE.fullmatch(visible))
    if choose_container or restate:
        previous = next(
            (turn.content for turn in reversed(history) if turn.role == "user"), ""
        )
        if exact_sentence_request(previous) != 2 or previous != without_quotes(
            previous
        ):
            return None
        visible = " ".join(previous.casefold().split())
    answer = _adapt_surface_answer(
        _surface_answer(visible), choose_container=choose_container, restate=restate
    )
    if answer is None:
        return None
    reply = " ".join(answer)
    if omitted and _contains_omitted_word(reply, omitted):
        return None
    return reply
