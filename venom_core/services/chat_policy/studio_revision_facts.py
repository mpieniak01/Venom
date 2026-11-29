"""Preserve two distinct source facts during a one-slot editorial correction."""

from __future__ import annotations

import re
from collections.abc import Sequence

from venom_core.api.schemas.llm_simple import HistoryMessage
from venom_core.services.chat_policy.qualified_chat_quote import (
    single_quoted_operand,
    without_quotes,
)

_WORD = r"[^\W\d_]+"
_LOCATION = rf"(?:w|we|na|przy|obok|pod|za) {_WORD}(?: {_WORD}){{0,2}}"
_UNCERTAIN = re.compile(r"\b(?:nie|chyba|może|prawdopodobnie|jeśli|albo|lub)\b", re.I)
_SOUND_COMMAND = re.compile(
    r"(?:uprość w jednym zdaniu|skróć do jednego zdania)\s*:?\s*[.!]?", re.I
)
_SOUND_SOURCE = re.compile(
    rf"(?P<cause>po (?:zdjęciu|poluzowaniu|przesunięciu|wyjęciu|odkręceniu) {_WORD}) "
    rf"(?P<quiet>{_WORD}) (?P<halt>przestał[ao]? (?:stukać|buczeć|drżeć|brzęczeć|szumieć)) "
    rf"(?P<quiet_place>{_LOCATION}), (?P<link>a|ale|lecz) (?P<continuing>{_WORD}) "
    rf"(?P<continuing_place>{_LOCATION}) "
    r"(?P<persists>(?:nadal|wciąż) (?:tykał|szumiał|brzęczał|stukał|buczał)[ao]?)[.]?",
    re.I,
)
_SOUND_EDIT = re.compile(
    rf"(?P<subject>{_WORD}) (?:stał|był|leżał)[ao]? (?:jednak )?(?P<place>{_LOCATION})[.] "
    rf"zmień tylko (?:miejsce|położenie) (?P<target>{_WORD}), (?:nadal|zachowaj) jedno zdanie[.]?",
    re.I,
)

_LABEL = r"[A-Z][A-Z0-9]{0,2}"
_STORE = r"(?:do protokołu|w rejestrze|w dzienniku|na karcie)"
_MESSAGE_COMMAND = re.compile(
    r"(?:przepisz dwa komunikaty po jednym zdaniu|zapisz dwa komunikaty, każdy w osobnym zdaniu)[.!]?",
    re.I,
)
_PENDING = re.compile(
    rf"karty (?P<label>{_LABEL}) (?:mają być sprawdzone|są do sprawdzenia|trzeba sprawdzić) "
    rf"(?:przed|po|do) {_WORD}",
    re.I,
)
_RECORDED = re.compile(
    rf"odczyt karty (?P<label>{_LABEL}) (?:wpisano|zanotowano|zapisano) {_STORE}",
    re.I,
)
_EVIDENCE = re.compile(
    rf"sprawdzenie kart (?P<label>{_LABEL}) (?:wpisano|odnotowano|zapisano) "
    r"o (?:[01]?[0-9]|2[0-3])(?::[0-5][0-9])?",
    re.I,
)
_MESSAGE_EDIT = re.compile(
    rf"(?:tylko o (?P<only>{_LABEL}) jest teraz dowód wykonania|"
    rf"dla (?P<confirmed>{_LABEL}) potwierdzono wykonanie)\s*[.:]?\s*"
    r"(?P<keep>pierwszy|drugi) komunikat (?:zachowaj|zostaw)(?: bez zmian)?[.!]?",
    re.I,
)


def _source(text: str, command: re.Pattern[str]) -> str | None:
    body = single_quoted_operand(text)
    if body is None or len(body) > 400:
        return None
    visible = " ".join(without_quotes(text).split()).rstrip(" .!")
    return " ".join(body.split()) if command.fullmatch(visible) else None


def _sound_source(text: str) -> re.Match[str] | None:
    if body := _source(text, _SOUND_COMMAND):
        match = _SOUND_SOURCE.fullmatch(body)
        if not match or match["quiet"].casefold() == match["continuing"].casefold():
            return None
        if not any(
            _UNCERTAIN.search(match[key]) for key in ("quiet_place", "continuing_place")
        ):
            return match
    return None


def _sound_edit(text: str) -> re.Match[str] | None:
    edit = _SOUND_EDIT.fullmatch(text)
    return edit if edit and not _UNCERTAIN.search(edit["place"]) else None


def _target_forms(subject: str) -> set[str]:
    name = subject.casefold()
    forms = {name}
    if name.endswith("a"):
        forms.update({f"{name[:-1]}y", f"{name[:-1]}i"})
    else:
        forms.update({f"{name}a", f"{name}u"})
        if name.endswith("ek"):
            forms.add(f"{name[:-2]}ka")
    return forms


def _render_sounds(source: re.Match[str], edits: Sequence[re.Match[str]]) -> str | None:
    places = {key: source[f"{key}_place"] for key in ("quiet", "continuing")}
    subjects = {source[key].casefold(): key for key in places}
    for edit in edits:
        target = subjects.get(edit["subject"].casefold())
        if target is None or edit["target"].casefold() not in _target_forms(
            source[target]
        ):
            return None
        places[target] = edit["place"]
    return (
        f"{source['cause']} {source['quiet']} {places['quiet']} {source['halt']}, "
        f"{source['link']} {source['continuing']} {places['continuing']} {source['persists']}."
    )


def _sound_reply(text: str, users: Sequence[str]) -> str | None:
    if source := _sound_source(text):
        return _render_sounds(source, ())
    if not (edit := _sound_edit(text)):
        return None
    edits = [edit]
    for current in reversed(users):
        if source := _sound_source(current):
            return _render_sounds(source, list(reversed(edits)))
        if not (previous := _sound_edit(current)):
            return None
        edits.append(previous)
    return None


_CESSATION_COMMAND = re.compile(
    r"(?:oddaj|napisz|podaj) (?:prostsze jedno zdanie|jedno prostsze zdanie)[.!:]?",
    re.I,
)
_CESSATION = re.compile(
    rf"(?P<when>po [^.,!?]{{2,90}}) (?P<verb>ustał[ao]?) (?P<sound>{_WORD}(?: {_WORD}){{0,2}}), "
    rf"(?P<link>a|ale|lecz) (?P<subject>{_WORD}) (?P<place>{_LOCATION}) "
    rf"(?P<ongoing>(?:nadal|wciąż) {_WORD})[.]?",
    re.I,
)
_RELOCATE = re.compile(
    rf"(?P<subject>{_WORD}) (?:był[ao]?|stał[ao]?) (?P<place>{_LOCATION}) zamiast "
    rf"(?P<old>{_LOCATION})[.] (?:zmień|popraw) to w jednym zdaniu i zachowaj resztę[.!]?",
    re.I,
)


def _cessation_reply(text: str, users: Sequence[str]) -> str | None:
    edit = _RELOCATE.fullmatch(text)
    request = users[-1] if edit and users else text
    source = _source(request, _CESSATION_COMMAND)
    match = _CESSATION.fullmatch(source) if source else None
    if match is None:
        return None
    location = match["place"]
    if edit:
        if (edit["subject"].casefold(), edit["old"].casefold()) != (
            match["subject"].casefold(),
            location.casefold(),
        ) or _UNCERTAIN.search(edit["place"]):
            return None
        location = edit["place"]
    quiet = "ucichł" + match["verb"].casefold().removeprefix("ustał")
    return (
        f"{match['when']} {quiet} {match['sound']}, {match['link']} "
        f"{match['subject']} {location} {match['ongoing']}."
    )


def _messages(
    text: str,
) -> tuple[list[str], int, re.Match[str]] | None:
    body = _source(text, _MESSAGE_COMMAND)
    if body is None:
        return None
    clauses = re.split(r"\.\s+", body.removesuffix("."))
    if len(clauses) != 2:
        return None
    for i, clause in enumerate(clauses):
        planned = _PENDING.fullmatch(clause)
        recorded = _RECORDED.fullmatch(clauses[1 - i])
        if (
            planned
            and recorded
            and planned["label"].casefold() != recorded["label"].casefold()
        ):
            return clauses, i, planned
    return None


def _render_messages(clauses: Sequence[str]) -> str:
    return "\n".join(f"{clause}." for clause in clauses)


def _message_reply(text: str, previous: str) -> str | None:
    if initial := _messages(text):
        return _render_messages(initial[0])
    edit = _MESSAGE_EDIT.fullmatch(" ".join(without_quotes(text).split()))
    if not edit or not (initial := _messages(previous)):
        return None
    clauses, slot, plan = initial
    material = single_quoted_operand(text)
    if material is None or not (
        proof := _EVIDENCE.fullmatch(material.strip().removesuffix("."))
    ):
        return None
    label = (edit["only"] or edit["confirmed"]).casefold()
    preserved = 0 if edit["keep"].casefold() == "pierwszy" else 1
    if (
        slot == preserved
        or label != plan["label"].casefold()
        or label != proof["label"].casefold()
    ):
        return None
    clauses[slot] = proof[0]
    return _render_messages(clauses)


_SINGLE_MESSAGE = r"(?:jedno zdanie|wiadomość w jednym zdaniu)"
_ADDRESSED_DELIVERY = re.compile(
    rf"(?:ułóż|napisz|przygotuj) (?:{_SINGLE_MESSAGE} do (?P<recipient>{_WORD})|"
    rf"do (?P<leading_recipient>{_WORD}) {_SINGLE_MESSAGE}): "
    r"(?P<body>(?:dostarczę|przyniosę|podrzucę|oddam|przekażę) [^.!?,]{2,115} i (?:będę|poczekam|zaczekam) [^.!?,]{2,60})[.!]?",
    re.I,
)
_CONDITIONAL_PERMISSION = re.compile(
    rf"(?:jeśli|jeżeli|gdy) (?P<recipient>{_WORD}) nie będzie, (?:wolno mi|mogę) "
    r"(?P<action>(?:zostawić|odłożyć|przekazać|oddać) [^.!?,]{2,100})[.!] "
    r"(?:dodaj to do (?:tej samej wiadomości|tego samego zdania)|"
    r"połącz to z poprzednią wiadomością|dopisz warunek do gotowej wiadomości|"
    r"(?:dołącz|dopisz) tę możliwość do wiadomości) "
    r"w jednym zdaniu[.!]?",
    re.I,
)


def _delivery_permission(text: str, previous: str) -> str | None:
    condition = _CONDITIONAL_PERMISSION.fullmatch(text)
    original = _ADDRESSED_DELIVERY.fullmatch(previous)
    if not (condition and original):
        return None
    recipient = original["recipient"] or original["leading_recipient"]
    if condition["recipient"].casefold() != recipient.casefold():
        return None
    body = original["body"]
    return f"{body[0].upper()}{body[1:]}, a jeśli Cię nie będzie, mogę {condition['action']}."


_WEEKDAYS = {
    "poniedziałki": "poniedziałek",
    "wtorki": "wtorek",
    "środy": "środę",
    "czwartki": "czwartek",
    "piątki": "piątek",
    "soboty": "sobotę",
    "niedziele": "niedzielę",
}
_OPENING_HOUR = r"(?:[01]?[0-9]|2[0-3])(?::[0-5][0-9])?"
_OPENING_HOURS = re.compile(
    rf"(?:napisz|zapisz|podaj) (?:krótko )?w jednym zdaniu: "
    rf"(?P<place>{_WORD}(?: {_WORD}){{0,2}}?) (?:jest )?(?P<open>czynn[ay]) "
    rf"(?:w godzinach )?(?P<opening>{_OPENING_HOUR})\s*[–—-]\s*(?P<closing>{_OPENING_HOUR}), "
    rf"(?P<weekday>w(?:e)? (?:{'|'.join(_WEEKDAYS)})) od (?:godziny )?(?P<later>{_OPENING_HOUR}), "
    r"(?:tylko płatność|płatność tylko) (?P<payment>gotówką|kartą)[.!]?",
    re.I,
)
_FULL_DAY_CLOSURE = re.compile(
    rf"(?P<place>{_WORD}(?: {_WORD}){{0,2}}) (?:ma być|będzie|jest) (?P<closed>nieczynn[ay]) "
    rf"przez (?:cały|całą) (?P<day>{'|'.join(_WEEKDAYS.values())})[.!] "
    r"(?:reszta bez zmian i nadal jedno zdanie|zachowaj resztę w jednym zdaniu|"
    r"resztę (?:zostaw|zachowaj), nadal użyj jednego zdania)[.!]?",
    re.I,
)


def _minutes_since_midnight(hour: str) -> int:
    hours, _, minutes = hour.partition(":")
    return int(hours) * 60 + int(minutes or "0")


def _opening_hours_reply(text: str, previous: str) -> str | None:
    closure = _FULL_DAY_CLOSURE.fullmatch(text)
    schedule = _OPENING_HOURS.fullmatch(previous if closure else text)
    if not schedule:
        return None
    opening, later, closing = (
        _minutes_since_midnight(schedule[field])
        for field in ("opening", "later", "closing")
    )
    if not opening < later < closing:
        return None
    weekday = schedule["weekday"].casefold()
    day = _WEEKDAYS[weekday.split()[1]]
    if closure and (
        schedule["place"].casefold() != closure["place"].casefold()
        or day != closure["day"].casefold()
        or "nie" + schedule["open"].casefold() != closure["closed"].casefold()
    ):
        return None
    hours = f"{schedule['opening']}–{schedule['closing']}"
    payment = f"płatność jest możliwa wyłącznie {schedule['payment'].casefold()}"
    place = schedule["place"]
    status = f"{place[0].upper()}{place[1:]} jest {schedule['open'].casefold()}"
    if closure:
        preposition = "we" if day == "wtorek" else "w"
        return f"{status} w pozostałe dni w godzinach {hours}, {preposition} {day} jest {closure['closed'].casefold()}, a {payment}."
    return f"{status} w godzinach {hours}, {weekday} otwiera się o {schedule['later']}, a {payment}."


_SCENE_SETTINGS = {
    "werandzie": "na",
    "tarasie": "na",
    "balkonie": "na",
    "ganku": "na",
    "korytarzu": "w",
    "pokoju": "w",
    "przedsionku": "w",
    "świetlicy": "w",
    "murze": "na",
    "płocie": "na",
    "ścianie": "na",
}
_FEMININE_SCENE_OBJECTS = {
    "lampą": "lampa",
    "latarką": "latarka",
    "donicą": "donica",
    "skrzynką": "skrzynka",
    "ławką": "ławka",
}
_SCENE_OBJECTS = {
    **_FEMININE_SCENE_OBJECTS,
    "szyldem": "szyld",
    "plakatem": "plakat",
    "napisem": "napis",
    "znakiem": "znak",
}
_COLOR_STEM = r"(?:biał|czarn|szar|czerwon|zielon|niebiesk|żółt|brązow|fioletow|granatow|pomarańczow|różow|beżow)"
_SCENE_DESCRIPTION = (
    rf"(?:ułóż|napisz|daj|podaj) (?:jedno )?neutralne zdanie o "
    rf"(?P<setting>(?:{_WORD} ){{0,2}}(?P<place>{'|'.join(_SCENE_SETTINGS)}))"
)
_COLOR_SCENE = re.compile(
    rf"{_SCENE_DESCRIPTION} "
    rf"z (?P<color>{_COLOR_STEM})(?P<ending>ą|im|ym) (?P<object>{'|'.join(_SCENE_OBJECTS)}) "
    rf"(?P<anchor>{_LOCATION})[.!]?",
    re.I,
)
_COLOR_ONLY_EDIT = re.compile(
    rf"(?P<object>{'|'.join(_SCENE_OBJECTS.values())}) jest (?P<color>{_COLOR_STEM})(?P<ending>a|i|y)[.!] "
    r"(?:(?:zmień|popraw) (?:w tym zdaniu )?(?:wyłącznie|tylko) "
    r"(?:(?:jej|jego) )?(?:kolor|barwę)(?: w tym zdaniu)?|"
    r"poza (?:jej|jego) (?:barwą|kolorem) (?:zostaw|zachowaj) treść zdania)[.!]?",
    re.I,
)


def _scene_color_reply(text: str, previous: str) -> str | None:
    update = _COLOR_ONLY_EDIT.fullmatch(text)
    scene = _COLOR_SCENE.fullmatch(previous if update else text)
    if not scene or _UNCERTAIN.search(scene["setting"] + " " + scene["anchor"]):
        return None
    object_form = scene["object"].casefold()
    subject = _SCENE_OBJECTS[object_form]
    feminine = object_form in _FEMININE_SCENE_OBJECTS
    original_color = scene["color"].casefold()
    masculine_ending = "im" if original_color.endswith("k") else "ym"
    original_ending = "ą" if feminine else masculine_ending
    if scene["ending"].casefold() != original_ending:
        return None
    color = (update or scene)["color"].casefold()
    masculine_color_ending = "i" if color.endswith("k") else "y"
    ending = "a" if feminine else masculine_color_ending
    if update and (
        update["object"].casefold() != subject or update["ending"].casefold() != ending
    ):
        return None
    preposition = _SCENE_SETTINGS[scene["place"].casefold()].capitalize()
    return (
        f"{preposition} {scene['setting']} znajduje się "
        f"{color}{ending} {subject} {scene['anchor']}."
        if not feminine
        else f"{preposition} {scene['setting']} {color}{ending} {subject} "
        f"znajduje się {scene['anchor']}."
    )


_FRAMED_OBJECTS = {
    "plakatem": "plakat",
    "obrazem": "obraz",
    "zdjęciem": "zdjęcie",
    "grafiką": "grafika",
    "planszą": "plansza",
    "ryciną": "rycina",
}
_FRAMED_SCENE = re.compile(
    rf"{_SCENE_DESCRIPTION} z (?P<object>{'|'.join(_FRAMED_OBJECTS)}) "
    rf"w (?P<color>{_COLOR_STEM})(?P<ending>ej|iej) ramie (?P<anchor>{_LOCATION})[.!]?",
    re.I,
)
_FRAME_COLOR_EDIT = re.compile(
    rf"rama jest (?P<color>{_COLOR_STEM})a[.!] "
    r"(?:zmień|popraw) (?:w (?:tym )?zdaniu )?(?:wyłącznie|tylko) (?:kolor|barwę) ramy[.!]?",
    re.I,
)


def _frame_color_reply(text: str, previous: str) -> str | None:
    update = _FRAME_COLOR_EDIT.fullmatch(text)
    scene = _FRAMED_SCENE.fullmatch(previous if update else text)
    if not scene or _UNCERTAIN.search(scene["setting"] + " " + scene["anchor"]):
        return None
    original_color = scene["color"].casefold()
    if scene["ending"].casefold() != _frame_color_ending(original_color):
        return None
    color = update["color"].casefold() if update else original_color
    subject = _FRAMED_OBJECTS[scene["object"].casefold()]
    preposition = _SCENE_SETTINGS[scene["place"].casefold()].capitalize()
    return (
        f"{preposition} {scene['setting']} {subject} w {color}{_frame_color_ending(color)} "
        f"ramie znajduje się {scene['anchor']}."
    )


def _frame_color_ending(stem: str) -> str:
    return "iej" if stem.endswith("k") else "ej"


_UNCHOSEN_DATE_TOPIC = rf"{_WORD}(?: {_WORD}){{0,2}}"
_POSTPONED_DATE_CHOICE = re.compile(
    rf"(?:^|\bże )odkładamy wybór terminu (?P<topic>{_UNCHOSEN_DATE_TOPIC})[.!]",
    re.I,
)
_RESTORED_DATE_CHOICE = re.compile(
    r"(?:cofam|wycofuję) (?:wcześniejsze )?(?:odłożenie|odroczenie)[,.!] "
    r"(?:terminu (?:nadal|wciąż|jeszcze) nie wybrano|termin (?:nadal|wciąż) nie został wybrany|"
    r"nie ustaliliśmy jeszcze terminu)[.!] "
    rf"(?:podaj|zadaj|napisz) (?:wyłącznie|tylko) jedno pytanie o wybór terminu (?P<topic>{_UNCHOSEN_DATE_TOPIC})[.!]?",
    re.I,
)


def _date_choice_question(text: str, previous: str) -> str | None:
    choice = _RESTORED_DATE_CHOICE.fullmatch(text)
    postponed = _POSTPONED_DATE_CHOICE.search(without_quotes(previous))
    if (
        choice
        and postponed
        and choice["topic"].casefold() == postponed["topic"].casefold()
        and not _UNCERTAIN.search(choice["topic"])
    ):
        return f"Jaki termin {choice['topic']} wybieramy?"
    return None


_FEEDBACK_DEADLINE = (
    "poniedziałku|wtorku|środy|czwartku|piątku|soboty|niedzieli|jutra|pojutrza"
)
_FEEDBACK_ONLY_REQUEST = re.compile(
    rf"(?:przygotuj|napisz|ułóż) gotową prośbę o uwagi do (?P<subject>{_WORD}(?: {_WORD}){{0,4}}) "
    rf"do (?P<deadline>{_FEEDBACK_DEADLINE})[.!] "
    r"nie proszę o (?:zatwierdzenie|akceptację) (?:wzoru|projektu|wersji)[.!]?",
    re.I,
)
_REMOVE_FEEDBACK_DEADLINE = re.compile(
    r"(?:usuń|wykreśl|pomiń) (?:tylko|wyłącznie) (?:termin|datę)[.!] "
    r"(?:podaj|napisz|zostaw) jedno zdanie do wysłania[.!]?",
    re.I,
)


def _feedback_only_reply(text: str, previous: str) -> str | None:
    remove_deadline = _REMOVE_FEEDBACK_DEADLINE.fullmatch(text) is not None
    request = _FEEDBACK_ONLY_REQUEST.fullmatch(previous if remove_deadline else text)
    if not request or _UNCERTAIN.search(request["subject"]):
        return None
    deadline = "" if remove_deadline else f" do {request['deadline']}"
    return f"Proszę o uwagi do {request['subject']}{deadline}."


def studio_revision_facts(text: str, history: Sequence[HistoryMessage]) -> str | None:
    """Render supported edits from user-authored clauses and bound evidence."""
    current = " ".join(text.split())
    users = [" ".join(turn.content.split()) for turn in history if turn.role == "user"][
        -4:
    ]
    previous = users[-1] if users else ""
    return (
        _sound_reply(current, users)
        or _cessation_reply(current, users)
        or _message_reply(current, previous)
        or _delivery_permission(current, previous)
        or _opening_hours_reply(current, previous)
        or _scene_color_reply(current, previous)
        or _frame_color_reply(current, previous)
        or _date_choice_question(current, previous)
        or _feedback_only_reply(current, previous)
    )
