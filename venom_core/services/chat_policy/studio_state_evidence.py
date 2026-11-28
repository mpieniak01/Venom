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
    rf"(?:dane|treść|ustalenia|tę wersję) (?:zaakceptował[ao]?|zatwierdził[ao]?) {_WORD}",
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
    r"jak opisać stan|jaki jest status(?: .+)?|opisz stan|podaj aktualny status",
    re.I,
)


def _sentences(text: str) -> tuple[str, ...]:
    if len(text) > _MAX_MESSAGE_CHARS:
        return ()
    return tuple(part for part in _END_SENTENCE.split(" ".join(text.split())) if part)


def _accepted_version_reply(
    facts: tuple[str, ...], current: tuple[str, ...]
) -> str | None:
    if len(facts) != 2 or len(current) != 2:
        return None
    origin, approval = facts
    record = _RECORDED_VERSION.fullmatch(origin)
    correction = _CORRECTION.fullmatch(current[0])
    request = _VERSION_REQUEST.fullmatch(current[1])
    if not (
        record and correction and request and _ACCEPTED_VERSION.fullmatch(approval)
    ):
        return None
    old = correction["old"] or correction["before"]
    new = correction["new"] or correction["after"]
    value = re.compile(rf"(?<![\w:]){re.escape(old.strip())}(?![\w:]|[.,]\d)", re.I)
    fields = record["fields"]
    matches = list(value.finditer(fields))
    if not matches:
        return None
    if len(matches) > 1:
        return "Którego obiektu dotyczy zmiana? Tę wartość podano więcej niż raz."
    if field := correction["field"]:
        field_word = field.casefold().split()[-1]
        words = re.findall(_WORD, fields[: matches[0].start()])
        if (
            len(field_word) < 4
            or not words
            or not words[-1].casefold().startswith(field_word[:4])
        ):
            return None
    updated = value.sub(lambda _: new.strip(), fields, count=1)
    publication = " Brak potwierdzenia publikacji." if request["publication"] else ""
    return (
        f"Aktualne dane: {updated}. Poprzednia wersja: {approval}. "
        f"Brak potwierdzenia akceptacji zmiany.{publication}"
    )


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


def verified_state_reply(text: str, history: Sequence[HistoryMessage]) -> str | None:
    """Render uniquely bound versions and recorded facts without reinterpreting them."""
    current = _sentences(text)
    if not current:
        return None
    if initial := _withdrawn_consent_reply(current[:-1], current):
        return initial
    previous = next(
        (item.content for item in reversed(history) if item.role == "user"), ""
    )
    facts = Record.parse(previous).facts
    return (
        _accepted_version_reply(facts, current)
        or _scoped_record_reply(facts, current)
        or _withdrawn_consent_reply(facts, current)
    )
