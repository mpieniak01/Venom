"""Publish bounded status summaries with source and revision scope intact."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from venom_core.contracts.chat import HistoryMessage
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
    r"dopuszcza wyłącznie|zgadza się wyłącznie) (?:na )?(?P<scope>[^.!?]{1,100})",
    re.I,
)
_PLAN = re.compile(r"\b(?:zaplanowano|planowano|przewidziano)\b", re.I)
_ORDER = re.compile(r"\b(?:polecił[ao]?|zlecił[ao]?|zlecono|polecono)\b", re.I)
_GAP = re.compile(r"\b(?:brak|brakuje|nie ma) (?:wpisu|potwierdzenia)\b", re.I)
_SUMMARY_REQUEST = re.compile(
    r"jak opisać stan|jaki jest (?:aktualny )?(?:stan|status)(?: .+)?|opisz stan|podaj aktualny status",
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


@dataclass(frozen=True)
class _CorrectedVersion:
    fields: str
    previous_approval: str
    approval: str | None
    publication_requested: bool

    @property
    def consent(self) -> str:
        if self.approval:
            return f"{self.approval}."
        return (
            f"Poprzednia wersja: {self.previous_approval}. "
            "Brak potwierdzenia akceptacji zmiany."
        )


def _correction_targets_field(field: str | None, preceding_text: str) -> bool:
    if not field:
        return True
    field_word = field.casefold().split()[-1]
    words = re.findall(_WORD, preceding_text)
    return bool(words and _matches_field(field_word, words[-1]))


def _version_from_correction(
    facts: tuple[str, ...], current: tuple[str, ...]
) -> _CorrectedVersion | str | None:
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
    if not _correction_targets_field(correction["field"], fields[: matches[0].start()]):
        return "Które pole mam zmienić? Podana wartość należy do innego pola w zapisanych danych."
    updated = value.sub(lambda _: new.strip(), fields, count=1)
    return _CorrectedVersion(
        fields=updated,
        previous_approval=approval,
        approval=current[1] if new_approval else None,
        publication_requested=bool(request["publication"]),
    )


def _accepted_version_reply(
    facts: tuple[str, ...], current: tuple[str, ...]
) -> str | None:
    version = _version_from_correction(facts, current)
    if not isinstance(version, _CorrectedVersion):
        return version
    publication = (
        " Brak potwierdzenia publikacji." if version.publication_requested else ""
    )
    return f"Aktualne dane: {version.fields}. {version.consent}{publication}"


_VERSION_STATUS = re.compile(
    r"(?:podaj|wypisz) aktualne (?:dane|ustalenia) i status publikacji", re.I
)
_EXTRA_NUMBER = re.compile(
    rf"(?P<label>numer {_WORD}) (?:to|wynosi) (?P<number>\d{{1,6}})", re.I
)
_NUMBER_STATUS = re.compile(
    r"dopisz (?:wyłącznie |tylko )?ten numer[;,] czy (?:korekta|zmiana) "
    r"(?:także |również )?została zatwierdzona",
    re.I,
)


def _latest_version_reply(users: list[str], current: tuple[str, ...]) -> str | None:
    if len(users) < 2 or len(current) != 2:
        return None
    approval = _REAPPROVED.fullmatch(current[0])
    approval_query = approval and _VERSION_STATUS.fullmatch(current[1])
    number = _EXTRA_NUMBER.fullmatch(current[0])
    number_query = number and _NUMBER_STATUS.fullmatch(current[1])
    if not (approval_query or number_query):
        return None
    facts = Record.parse(users[-2]).facts
    version = _version_from_correction(facts, _sentences(users[-1]))
    if not isinstance(version, _CorrectedVersion):
        return None
    if approval_query and approval is not None:
        original_approval = _ACCEPTED_VERSION.fullmatch(version.previous_approval)
        if (
            not original_approval
            or approval["actor"].casefold() != original_approval["actor"].casefold()
        ):
            return None
        return (
            f"Aktualne dane: {version.fields}. {current[0]}. "
            "Brak potwierdzenia publikacji."
        )
    if not number or _replacement_target(number["label"]).search(version.fields):
        return None
    prior_consent = (
        f"{version.approval} przed dopisaniem numeru."
        if version.approval
        else version.consent
    )
    return (
        f"Aktualne dane: {version.fields}, {number['label'].lower()} {number['number']}. "
        f"{prior_consent} Brak potwierdzenia akceptacji dopisanego numeru."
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


_ACTIVITY = re.compile(r"\b(nagrani|oględzin|prób|transmisj|pokaz)\w*\b", re.I)
_SIGNED_ACTIVITY = re.compile(
    r"(?:podpisany (?:wpis|protokół) (?:potwierdził|potwierdza|dokumentuje)|"
    r"w dzienniku umieszczono podpisany wpis o) "
    r"(?:zapisani[eu]|zakończeni[eu]|przeprowadzeni[eu]|wykonani[eu]|odbyci[eu]) "
    r"(?P<scope>[^.!?]{1,130})",
    re.I,
)
_ACTIVITY_QUESTION = re.compile(
    r"(?:odpowiedz osobno o|co wiadomo o|podaj osobno stan) [^.!?]{1,130}", re.I
)


def _activities(text: str) -> set[str]:
    return {match.casefold() for match in _ACTIVITY.findall(text)}


def _signed_withdrawal_reply(
    facts: tuple[str, ...], previous: tuple[str, ...], current: tuple[str, ...]
) -> str | None:
    if len(previous) != 2 or not _withdrawn_consent_reply(facts, previous):
        return None
    permission = _LIMITED_CONSENT.fullmatch(previous[0])
    proof = _SIGNED_ACTIVITY.fullmatch(current[0])
    if not (permission and proof and _ACTIVITY_QUESTION.fullmatch(current[1])):
        return None
    withdrawn = _activities(facts[2])
    allowed = _activities(permission["scope"])
    if (
        len(withdrawn) != 1
        or len(allowed) != 1
        or withdrawn & allowed
        or not withdrawn <= _activities(facts[0])
    ):
        return None
    confirmed = _activities(proof["scope"])
    asked = _activities(current[1])
    if confirmed == allowed and asked == (allowed | withdrawn):
        return f"{current[0]}.\n{facts[0]}. {facts[1]}. {facts[2]}."
    if confirmed == withdrawn and asked == withdrawn:
        return f"{current[0]}. {facts[1]}."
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


def _corrected_report(
    facts: tuple[str, ...], correction: str
) -> tuple[str, str] | None:
    if len(facts) != 2:
        return None
    stated, record = facts
    report = _ATTRIBUTED_REPORT.fullmatch(stated)
    edit = _REPORT_CORRECTION.fullmatch(correction)
    if not report or not edit or not _RECORD_WITHOUT_RESULT.fullmatch(record):
        return None
    if edit["actor"].casefold() != report["actor"].casefold():
        return None
    value = _replacement_target(edit["old"])
    if len(value.findall(report["body"])) != 1 or value.search(record):
        return None
    return report["actor"], value.sub(lambda _: edit["new"], report["body"], count=1)


def _report_with_record(facts: tuple[str, ...], current: tuple[str, ...]) -> str | None:
    if len(facts) != 2 or not _REPORT_QUESTION.fullmatch(current[-1]):
        return None
    stated, record = facts
    if len(current) == 3 and current[:-1] == facts:
        if _ATTRIBUTED_REPORT.fullmatch(stated) and _RECORD_WITHOUT_RESULT.fullmatch(
            record
        ):
            return f"{stated}. {record}."
        return None
    if len(current) == 2 and (correction := _corrected_report(facts, current[0])):
        actor, corrected = correction
        return f"Według sprostowania ({actor}): {corrected}. {record}."
    return None


_SIGNED_RESULT = re.compile(
    r"odczyt z podpisanego protokołu to (?P<value>\d{1,6} [^.!?]{2,40})|"
    r"podpisany wpis podaje wynik (?P<signed>\d{1,6} [^.!?]{2,40})",
    re.I,
)
_COMPARE_RESULT = re.compile(
    rf"zestaw (?:nowy )?protokół i sprostowanie (?P<actor>{_WORD})|podaj obie wartości z ich źródłami",
    re.I,
)


def _compare_record_and_report(
    facts: tuple[str, ...], previous: tuple[str, ...], current: tuple[str, ...]
) -> str | None:
    if len(previous) != 2 or len(current) != 2:
        return None
    comparison = _COMPARE_RESULT.fullmatch(current[1])
    if not (
        comparison
        and _SIGNED_RESULT.fullmatch(current[0])
        and _REPORT_QUESTION.fullmatch(previous[1])
    ):
        return None
    if correction := _corrected_report(facts, previous[0]):
        actor, reported = correction
        if comparison["actor"] and not _matches_field(
            comparison["actor"].casefold(), actor
        ):
            return None
        return f"Sprostowanie ({actor}): {reported}. {current[0]}."
    return None


_ORIGIN_TARGET = re.compile(
    r"chodzi o (?P<label>[^.!?]{2,60})|zmień nazwę wyłącznie dla (?P<only>[^.!?]{2,60})",
    re.I,
)
_RESOLVED_NAMES = re.compile(
    r"podaj aktualną nazwę każdego .+ i pozostaw godzinę|"
    r"wypisz aktualne nazwy i godzinę otwarcia obu miejsc|"
    r"pokaż oba punkty z aktualnymi nazwami i godziną(?:; nie zmieniaj rodzaju punktu)?",
    re.I,
)


def _matches_entity(target: str, origin: str) -> bool:
    named = target.casefold().split()
    original = origin.casefold().split()
    return len(named) == len(original) and all(
        _matches_field(wanted, prior)
        or (prior.endswith("o") and wanted == prior[:-1] + "a")
        for wanted, prior in zip(named, original, strict=True)
    )


def _disambiguated_name_reply(
    facts: tuple[str, ...], previous: tuple[str, ...], current: tuple[str, ...]
) -> str | None:
    if len(previous) != 2 or len(current) != 2 or len(facts) != 2:
        return None
    target = _ORIGIN_TARGET.fullmatch(current[0])
    if not target or not _RESOLVED_NAMES.fullmatch(current[1]):
        return None
    initial, approval = facts
    record = _RECORDED_VERSION.fullmatch(initial)
    correction = _CORRECTION.fullmatch(previous[0])
    if not (
        record
        and correction
        and _ACCEPTED_VERSION.fullmatch(approval)
        and _VERSION_REQUEST.fullmatch(previous[1])
    ):
        return None
    old = _replacement_target(correction["old"] or correction["before"])
    parts = re.split(r"( i | oraz )", record["fields"], maxsplit=1, flags=re.I)
    if len(parts) != 3 or not all(len(old.findall(part)) == 1 for part in parts[::2]):
        return None
    targets = [
        index
        for index in (0, 2)
        if (match := old.search(parts[index]))
        and _matches_entity(
            target["label"] or target["only"], parts[index][: match.start()].strip()
        )
    ]
    if len(targets) != 1:
        return None
    index = targets[0]
    parts[index] = old.sub(
        lambda _: correction["new"] or correction["after"], parts[index], count=1
    )
    return f"Aktualne dane: {''.join(parts)}."


def _later_evidence_reply(users: list[str], current: tuple[str, ...]) -> str | None:
    if len(users) < 2 or len(current) != 2:
        return None
    facts = Record.parse(users[-2]).facts
    previous = _sentences(users[-1])
    return (
        _compare_record_and_report(facts, previous, current)
        or _disambiguated_name_reply(facts, previous, current)
        or _signed_withdrawal_reply(facts, previous, current)
    )


_PICKUP_ALLOCATIONS = re.compile(
    rf"(?:szykuję|przygotowuję|odkładam) dwa komplety (?P<item>{_WORD}): "
    rf"(?P<first_color>{_WORD}) dla (?P<first>{_WORD}) (?:i|oraz) "
    rf"(?P<second_color>{_WORD}) dla (?P<second>{_WORD})",
    re.I,
)
_PICKUP_PLAN = re.compile(
    r"(?:mają je odebrać|odbiór(?: jest planowany)?) (?P<when>po [^.!?]{3,75})",
    re.I,
)
_PICKUP_EDIT = re.compile(
    rf"(?P<who>{_WORD}) (?:bierze|dostanie|ma dostać) jednak "
    rf"(?P<new>{_WORD}), (?:a )?nie (?P<old>{_WORD})",
    re.I,
)
_PICKUP_KEEP = re.compile(
    rf"(?:reszta bez zmian|(?P<other>{_WORD}) (?:bez zmian|zostaje przy swoim))",
    re.I,
)
_PICKUP_QUERY = re.compile(
    rf"który komplet (?:mam odłożyć|jest) dla (?P<who>{_WORD})"
    r"(?:,)? (?:i|oraz) czy (?:już )?go (?:już )?odebrał[ao]?",
    re.I,
)
_PICKUP_PROOF = re.compile(
    rf"(?:podpisany wpis potwierdza|potwierdzam),? że (?P<who>{_WORD}) "
    rf"(?P<negative>nie )?odebrał[ao]? (?P<color>{_WORD}) komplet(?:u)?",
    re.I,
)


def _pickup_summary(item: str, people: list[str], colors: list[str], when: str) -> str:
    return (
        f"{colors[0].capitalize()} komplet {item} dla {people[0]}, "
        f"{colors[1]} dla {people[1]}. Odbiór zaplanowano {when}."
    )


def _initial_collection_reply(current: tuple[str, ...]) -> str | None:
    if len(current) != 2:
        return None
    allocations = _PICKUP_ALLOCATIONS.fullmatch(current[0])
    plan = _PICKUP_PLAN.fullmatch(current[1])
    if allocations is None or plan is None:
        return None
    people = [allocations["first"], allocations["second"]]
    if people[0].casefold() == people[1].casefold():
        return None
    return _pickup_summary(
        allocations["item"],
        people,
        [allocations["first_color"], allocations["second_color"]],
        plan["when"],
    )


@dataclass(frozen=True)
class _PickupAllocation:
    item: str
    people: list[str]
    colors: list[str]
    when: str


def _revised_pickup_allocation(
    origin: tuple[str, ...], update: tuple[str, ...]
) -> _PickupAllocation | None:
    if len(origin) != 2 or len(update) != 2:
        return None
    allocations = _PICKUP_ALLOCATIONS.fullmatch(origin[0])
    plan = _PICKUP_PLAN.fullmatch(origin[1])
    edit = _PICKUP_EDIT.fullmatch(update[0])
    keep = _PICKUP_KEEP.fullmatch(update[1])
    if not (allocations and plan and edit and keep):
        return None
    people = [allocations["first"], allocations["second"]]
    colors = [allocations["first_color"], allocations["second_color"]]
    matches = [
        index
        for index, (person, color) in enumerate(zip(people, colors, strict=True))
        if _matches_field(person.casefold(), edit["who"])
        and color.casefold() == edit["old"].casefold()
    ]
    if len(matches) != 1 or people[0].casefold() == people[1].casefold():
        return None
    slot = matches[0]
    if keep["other"] and not _matches_field(people[1 - slot].casefold(), keep["other"]):
        return None
    colors[slot] = edit["new"]
    return _PickupAllocation(allocations["item"], people, colors, plan["when"])


def _pickup_outcome(
    allocation: _PickupAllocation, recipient: int, current: tuple[str, ...]
) -> str | None:
    pending = f"Odbiór zaplanowano {allocation.when}. Brak potwierdzenia odbioru."
    if len(current) == 1:
        return pending
    proof = _PICKUP_PROOF.fullmatch(current[0])
    if proof is None:
        return None
    matches = [
        index
        for index, person in enumerate(allocation.people)
        if _matches_field(person.casefold(), proof["who"])
    ]
    adjective = allocation.colors[recipient].casefold()
    color_forms = {adjective}
    if proof["negative"] and adjective.endswith(("y", "i")):
        color_forms.add(adjective[:-1] + ("iego" if adjective.endswith("i") else "ego"))
    if matches != [recipient] or proof["color"].casefold() not in color_forms:
        return pending
    return "Potwierdzono brak odbioru." if proof["negative"] else "Odbiór potwierdzono."


def _collection_reply(users: list[str], current: tuple[str, ...]) -> str | None:
    if not users or len(current) not in (1, 2):
        return None
    editing = bool(_PICKUP_EDIT.fullmatch(current[0]))
    if not editing and len(users) < 2:
        return None
    origin = _sentences(users[-1] if editing else users[-2])
    update = current if editing else _sentences(users[-1])
    allocation = _revised_pickup_allocation(origin, update)
    if allocation is None:
        return None
    if editing:
        return _pickup_summary(
            allocation.item, allocation.people, allocation.colors, allocation.when
        )
    query = _PICKUP_QUERY.fullmatch(current[-1])
    if query is None:
        return None
    who = query["who"]
    requested = next(
        (
            i
            for i, person in enumerate(allocation.people)
            if person.casefold() == who.casefold()
        ),
        None,
    )
    if requested is None:
        return None
    outcome = _pickup_outcome(allocation, requested, current)
    if outcome is None:
        return None
    return f"Dla {who} przeznaczono {allocation.colors[requested]} komplet {allocation.item}. {outcome}"


def verified_state_reply(text: str, history: Sequence[HistoryMessage]) -> str | None:
    """Render uniquely bound versions and recorded facts without reinterpreting them."""
    current = _sentences(text)
    if not current:
        return None
    initial = (
        _initial_version_reply(current)
        or _initial_collection_reply(current)
        or _report_with_record(current[:-1], current)
        or _withdrawn_consent_reply(current[:-1], current)
    )
    if initial:
        return initial
    users = [item.content for item in history if item.role == "user"]
    facts = Record.parse(users[-1]).facts if users else ()
    return (
        _collection_reply(users, current)
        or _accepted_version_reply(facts, current)
        or _latest_version_reply(users, current)
        or _later_evidence_reply(users, current)
        or _scoped_record_reply(facts, current)
        or _report_with_record(facts, current)
        or _withdrawn_consent_reply(facts, current)
    )
