"""Publish bounded status summaries with source and revision scope intact."""

from __future__ import annotations

import re
from collections.abc import Sequence

from venom_core.api.schemas.llm_simple import HistoryMessage
from venom_core.services.chat_policy.studio_record_summary import Record

_MAX_MESSAGE_CHARS = 650
_END_SENTENCE = re.compile(r"[.!?](?:\s+|$)")
_CORRECTION = re.compile(
    r"^(?:zamiast (?P<old>[^.!?]{1,45}?) (?:wpisz|podaj) (?P<new>[^.!?]{1,45})|"
    r"(?:zmień|.{1,45}?\bsprostowa(?:ł|ła)) (?P<field>[^.!?]{1,40}?) z "
    r"(?P<before>[^.!?]{1,45}?) na (?P<after>[^.!?]{1,45}))$",
    re.I,
)
_WORD = r"[^\W\d_]+"
_ACCEPTED_VERSION = re.compile(
    rf"(?:dane|treść|ustalenia|tę wersję) (?:zaakceptował[ao]?|zatwierdził[ao]?) (?P<actor>{_WORD})",
    re.I,
)
_RECORDED_VERSION = re.compile(
    r"w (?:komunikacie|ogłoszeniu|wiadomości|formularzu) [^.!?]{0,80}?"
    r"(?:podano|zapisano|wpisano|wymieniono):? (?P<fields>.+)",
    re.I,
)
_VERSION_REQUEST = re.compile(
    r"^(?:które|jakie) dane (?:są )?(?:teraz )?aktualne"
    r"(?P<publication> i czy potwierdzono publikację)?$",
    re.I,
)
_REAPPROVED = re.compile(
    rf"(?P<actor>{_WORD}) (?:(?:ponownie )?(?:zaakceptował[ao]?|zatwierdził[ao]?) "
    r"(?:poprawione dane|poprawioną wersję)|"
    r"przeczytał[ao]? poprawioną wersję i (?:jawnie )?ją zatwierdził[ao]?)",
    re.I,
)
_OBJECT_ID = r"[A-Z][0-9]{0,3}"
_ID = re.compile(rf"\b{_OBJECT_ID}\b")
_SCOPE_REQUEST = re.compile(
    rf"(?i:podaj osobno status|rozróżnij statusy|podaj stan osobno dla) "
    rf"(?P<first>{_OBJECT_ID}) (?i:i|oraz) (?P<second>{_OBJECT_ID})"
)
_SIGNED_RECORD = re.compile(
    rf"(?:{_WORD} podpisał[ao]?|podpisany (?:wpis|protokół) (?:podaje|potwierdza)): "
    r"(?:„[^”]+”|«[^»]+»)",
    re.I,
)
_NO_REASON = re.compile(
    rf"(?P<actor>{_WORD}) (?:cofn[ąę]ł[ao]?|wycofał[ao]?) zgodę bez podania powodu",
    re.I,
)
_LIMITED_CONSENT = re.compile(
    rf"(?P<actor>{_WORD}) (?:pozwala (?:teraz )?(?:jedynie|wyłącznie)|"
    r"dopuszcza wyłącznie|zgadza się wyłącznie na) [^.!?]{1,100}",
    re.I,
)
_PLAN = re.compile(r"\b(?:zaplanowano|planowano|przewidziano)\b", re.I)
_ORDER = re.compile(r"\b(?:polecił[ao]?|zlecił[ao]?|zlecono|polecono)\b", re.I)
_GAP = re.compile(r"\b(?:brak|nie ma) (?:wpisu|potwierdzenia)\b", re.I)
_SUMMARY_REQUEST = re.compile(
    r"jak opisać stan|jaki jest (?:stan|status)(?: .+)?|opisz stan|podaj aktualny status",
    re.I,
)


def _sentences(text: str) -> tuple[str, ...]:
    if len(text) > _MAX_MESSAGE_CHARS:
        return ()
    return tuple(part for part in _END_SENTENCE.split(" ".join(text.split())) if part)


def _replacement_target(value: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w:]){re.escape(value.strip())}(?![\w:]|[.,]\d)", re.I)


def _initial_version_reply(current: tuple[str, ...]) -> str | None:
    if (
        len(current) == 3
        and _SUMMARY_REQUEST.fullmatch(current[-1])
        and _RECORDED_VERSION.fullmatch(current[0])
        and _ACCEPTED_VERSION.fullmatch(current[1])
    ):
        return f"{current[0]}. {current[1]}."
    return None


def _matches_field(requested: str, recorded: str) -> bool:
    recorded = recorded.casefold()
    if requested in {recorded, recorded + "u", recorded + "a"}:
        return True
    return recorded.endswith("a") and requested in {
        recorded[:-1],
        recorded[:-1] + "i",
        recorded[:-1] + "y",
    }


def _accepted_version_reply(
    facts: tuple[str, ...], current: tuple[str, ...]
) -> str | None:
    if len(facts) != 2 or len(current) not in (2, 3):
        return None
    origin, approval = facts
    record = _RECORDED_VERSION.fullmatch(origin)
    correction = _CORRECTION.fullmatch(current[0])
    request = _VERSION_REQUEST.fullmatch(current[-1])
    previous_approval = _ACCEPTED_VERSION.fullmatch(approval)
    if not (record and correction and request and previous_approval):
        return None
    new_approval = _REAPPROVED.fullmatch(current[1]) if len(current) == 3 else None
    if len(current) == 3 and (
        new_approval is None
        or new_approval["actor"].casefold() != previous_approval["actor"].casefold()
    ):
        return None
    old = correction["old"] or correction["before"]
    new = correction["new"] or correction["after"]
    value = _replacement_target(old)
    fields = record["fields"]
    matches = list(value.finditer(fields))
    if not matches:
        return "Które pole mam zmienić? W zapisanych danych nie ma podanej wcześniejszej wartości."
    if len(matches) > 1:
        return "Którego obiektu dotyczy zmiana? Tę wartość podano więcej niż raz."
    if field := correction["field"]:
        field_word = field.casefold().split()[-1]
        words = re.findall(_WORD, fields[: matches[0].start()])
        if not words or not _matches_field(field_word, words[-1]):
            return "Które pole mam zmienić? Podana wartość należy do innego pola w zapisanych danych."
    updated = value.sub(lambda _: new.strip(), fields, count=1)
    publication = " Brak potwierdzenia publikacji." if request["publication"] else ""
    consent = (
        f"{current[1]}."
        if new_approval
        else f"Poprzednia wersja: {approval}. Brak potwierdzenia akceptacji zmiany."
    )
    return f"Aktualne dane: {updated}. {consent}{publication}"


def _scoped_record_reply(
    facts: tuple[str, ...], current: tuple[str, ...]
) -> str | None:
    if len(facts) != 2 or len(current) != 2:
        return None
    request = _SCOPE_REQUEST.fullmatch(current[-1])
    if not request or not _SIGNED_RECORD.fullmatch(current[0]):
        return None
    first, second = request["first"], request["second"]
    if first == second or any(_ID.findall(fact[1:]) != [first] for fact in facts):
        return None
    if _ID.findall(current[0]) != [second]:
        return None
    if not _ORDER.search(facts[0]) or not _GAP.search(facts[1]):
        return None
    return f"{first}: {facts[0]}. {facts[1]}.\n{second}: {current[0]}."


def _withdrawn_consent_reply(
    facts: tuple[str, ...], current: tuple[str, ...]
) -> str | None:
    if not _SUMMARY_REQUEST.fullmatch(current[-1]) or len(facts) != 3:
        return None
    plan, withdrawal, gap = facts
    actor = _NO_REASON.fullmatch(withdrawal)
    if not (_PLAN.search(plan) and actor and _GAP.search(gap)):
        return None
    if len(current) == 4 and current[:-1] == facts:
        return ". ".join(facts) + "."
    if len(current) != 2:
        return None
    latest = _LIMITED_CONSENT.fullmatch(current[0])
    if latest and latest["actor"].casefold() == actor["actor"].casefold():
        return f"{current[0]}. {withdrawal}. {gap}."
    return None


_ATTRIBUTED_REPORT = re.compile(
    rf"(?P<actor>{_WORD}) (?:napisał[ao]?|zgłosił[ao]?|poinformował[ao]?|powiedział[ao]?),? że (?P<body>.+)",
    re.I,
)
_RECORD_WITHOUT_RESULT = re.compile(
    r"w (?:dzienniku|protokole|rejestrze) (?:wpisano|zapisano|podano|widnieje) "
    r"[^.!?]{1,110}, (?:lecz |ale )?bez (?:wyniku|wartości|podpisu|potwierdzenia)",
    re.I,
)
_REPORT_QUESTION = re.compile(r"co (?:teraz )?wiadomo o [^.!?]{1,90}", re.I)
_REPORT_CORRECTION = re.compile(
    rf"(?P<actor>{_WORD}) sprostował[ao]? [^.!?]{{1,40}}? z "
    r"(?P<old>[^.!?]{1,45}?) na (?P<new>[^.!?]{1,45})",
    re.I,
)


def _report_with_record(facts: tuple[str, ...], current: tuple[str, ...]) -> str | None:
    if len(facts) != 2 or not _REPORT_QUESTION.fullmatch(current[-1]):
        return None
    stated, record = facts
    report = _ATTRIBUTED_REPORT.fullmatch(stated)
    if not report or not _RECORD_WITHOUT_RESULT.fullmatch(record):
        return None
    if len(current) == 3 and current[:-1] == facts:
        return f"{stated}. {record}."
    if len(current) != 2:
        return None
    edit = _REPORT_CORRECTION.fullmatch(current[0])
    if not edit or edit["actor"].casefold() != report["actor"].casefold():
        return None
    value = _replacement_target(edit["old"])
    if len(value.findall(report["body"])) != 1 or value.search(record):
        return None
    corrected = value.sub(lambda _: edit["new"], report["body"], count=1)
    return f"Według sprostowania ({report['actor']}): {corrected}. {record}."


def verified_state_reply(text: str, history: Sequence[HistoryMessage]) -> str | None:
    """Render uniquely bound versions and recorded facts without reinterpreting them."""
    current = _sentences(text)
    if not current:
        return None
    initial = (
        _initial_version_reply(current)
        or _report_with_record(current[:-1], current)
        or _withdrawn_consent_reply(current[:-1], current)
    )
    if initial:
        return initial
    previous = next(
        (item.content for item in reversed(history) if item.role == "user"), ""
    )
    facts = Record.parse(previous).facts
    return (
        _accepted_version_reply(facts, current)
        or _scoped_record_reply(facts, current)
        or _report_with_record(facts, current)
        or _withdrawn_consent_reply(facts, current)
    )
