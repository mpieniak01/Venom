"""Track each recipient's evidence of delivery, opening, and reading in Studio."""

from __future__ import annotations

import re
from dataclasses import dataclass

_NAME = r"(?-i:[A-ZĄĆĘŁŃÓŚŹŻ])[^\W\d_]+(?:-[^\W\d_]+)?"
_PERSON = rf"{_NAME}(?: {_NAME})?"
_RECIPIENTS = rf"(?P<recipients>(?:{_PERSON}, ){{0,6}}{_PERSON} (?:i|oraz) {_PERSON})"
_ITEM = r"(?P<item>[^.!?,;]{2,80}?)"
_SENT = r"(?:wysłano|przesłano|nadano)"
_DELIVERED = r"(?:dostarczono|doręczono)"
_DISPATCH = (
    (re.compile(rf"{_SENT} {_ITEM} do {_RECIPIENTS}", re.I), "genitive", "sent"),
    (re.compile(rf"{_ITEM} {_SENT} do {_RECIPIENTS}", re.I), "genitive", "sent"),
    (re.compile(rf"{_SENT} {_ITEM} {_RECIPIENTS}", re.I), "dative", "sent"),
    (re.compile(rf"{_ITEM} {_SENT} {_RECIPIENTS}", re.I), "dative", "sent"),
    (
        re.compile(rf"{_DELIVERED} {_ITEM} do {_RECIPIENTS}", re.I),
        "genitive",
        "delivered",
    ),
    (re.compile(rf"{_DELIVERED} {_ITEM} {_RECIPIENTS}", re.I), "dative", "delivered"),
    (
        re.compile(
            rf"{_RECIPIENTS} (?:dostali|dostały|otrzymali|otrzymały) {_ITEM}", re.I
        ),
        "nominative",
        "received",
    ),
)
_GAPS = re.compile(
    r"(?:(?:nikt|żadn[aeo](?: z (?:nich|tych osób))?) nie potwierdził[ao]?|"
    r"nie potwierdzono|(?:brak|nie było|nie odnotowano) potwierdzenia)"
    r"(?:, że)? (?P<body>.+)",
    re.I,
)
_UPDATE = re.compile(rf"(?P<person>{_PERSON}) (?P<body>.+)", re.I)
_DELIMITER = re.compile(rf",\s+(?=(?:a )?{_PERSON} )", re.I)
_NO_REPLY = re.compile(
    r"(?:się )?(?:dotąd )?(?:nie odpowiada|nie (?:odezwał[ao]?|odpowiedział[ao]?|reaguje)|nic nie napisał[ao]?)",
    re.I,
)
_REPORT = re.compile(
    r"(?P<uncertain>nie )?(?:potwierdził[ao]?|napisał[ao]?|zgłosił[ao]?|przyznał[ao]?)"
    r"(?: (?:tylko|jedynie))?(?:, że)? (?P<body>.+)",
    re.I,
)
_STEP = re.compile(
    r"(?P<negative>nie )?(?:(?:go|ją|je|ich) )?(?P<verb>[^\W\d_]+)(?: (?P<item>.+))?",
    re.I,
)
_STAGE_WORDS = {
    "dostarczenia": ("dostarcz", "doręcz"),
    "otrzymania": ("otrzym", "odbiór", "odbior", "odebra", "dostał", "dotar"),
    "otwarcia": ("otwar", "otwor"),
    "przeczytania": ("przeczyt", "odczyt", "zapozn", "czyta"),
}
_COMBINED_STEPS = re.compile(
    r" (i|ani) (?=(?:nie )?(?:otrzym|dostarcz|doręcz|odbio|odebra|otwar|otwor|przeczyt|odczyt|zapozn))",
    re.I,
)
_INITIAL_QUESTION = re.compile(
    r"co wiadomo(?: .+)?|jaki jest (?:aktualny )?(?:status|stan)(?: .+)?|jak opisać stan",
    re.I,
)
_UPDATE_QUESTION = re.compile(
    r"\b(?:każd(?:ej|ego|ym)|obojga|obu|adresat\w*)\b",
    re.I,
)
_DATIVE_ENDINGS = {
    "d": "dzie",
    "t": "cie",
    "r": "rze",
    "k": "ce",
    "g": "dze",
    "ł": "le",
}


@dataclass(frozen=True)
class _Dispatch:
    sentence: str
    recipients: tuple[str, ...]
    item: str
    address_case: str
    fact: str
    gap: str


@dataclass(frozen=True)
class _Evidence:
    person: str
    report: str
    stages: tuple[tuple[str, bool | None], ...] | None


def _sentence(text: str) -> str:
    return text[0].upper() + text[1:] + "."


def _dispatch(clauses: tuple[str, ...]) -> _Dispatch | None:
    if len(clauses) != 2 or not (gap := _GAPS.fullmatch(clauses[1])):
        return None
    if not _known_stage_words(gap["body"]):
        return None
    for pattern, address_case, fact in _DISPATCH:
        if match := pattern.fullmatch(clauses[0]):
            recipients = tuple(re.split(r", | (?:i|oraz) ", match["recipients"]))
            return _Dispatch(
                clauses[0], recipients, match["item"], address_case, fact, clauses[1]
            )
    return None


def _known_stage_words(text: str) -> bool:
    words = re.findall(r"[^\W\d_]+", text.casefold())
    return any(
        word.startswith(stems) for word in words for stems in _STAGE_WORDS.values()
    )


def _dative_forms(name: str) -> set[str]:
    if name.endswith(("ska", "cka", "dzka")):
        return {name, name[:-1] + "iej"}
    forms = {name}
    if name.endswith("a"):
        stem = name[:-1]
        final = stem[-1:]
        ending = _DATIVE_ENDINGS.get(final)
        if ending:
            return forms | {stem[:-1] + ending}
        regular_suffix = "i" if final in "ijl" else "y"
        suffix = "ie" if final in "bmnpwfsz" else regular_suffix
        return forms | {stem + suffix}
    if name.endswith(("ek", "eł")):
        forms.add(name[:-2] + name[-1] + "owi")
    return forms | {name + "owi"}


def _genitive_forms(name: str) -> set[str]:
    if name.endswith(("ska", "cka", "dzka")):
        return {name, name[:-1] + "iej"}
    if name.endswith("a"):
        stem = name[:-1]
        return {name, stem + ("i" if stem.endswith(("g", "i", "j", "k", "l")) else "y")}
    forms = {name, name + "a"}
    if name.endswith(("ek", "eł")):
        forms.add(name[:-2] + name[-1] + "a")
    return forms


def _recipient_match_strength(
    stated: str, response_name: str, address_case: str
) -> int:
    recorded = stated.casefold().split()
    response = response_name.casefold().split()
    forms = {"dative": _dative_forms, "genitive": _genitive_forms}.get(address_case)
    if len(response) > len(recorded) or not all(
        given in (forms(name) if forms else {name})
        for given, name in zip(recorded, response)
    ):
        return 0
    # Prefer a name matching the grammatical case of the original address.
    # An unchanged spelling can still be a fallback for an indeclinable name.
    return 2 if forms and recorded[0] != response[0] else 1


_ITEM_LINK_HEADS = {"adres", "link", "odnośnik"}
_ITEM_CONNECTORS = {
    "się",
    "z",
    "ze",
    "całą",
    "cały",
    "całego",
    "ten",
    "tę",
    "tej",
    "tego",
}
_ITEM_SUFFIXES = ("ego", "ej", "em", "a", "ą", "e", "ę", "i", "u", "y")


def _item_forms(word: str) -> set[str]:
    return {word} | {
        word.removesuffix(ending)
        for ending in _ITEM_SUFFIXES
        if word.endswith(ending) and len(word) - len(ending) >= 3
    }


def _same_item(dispatched: str, item: str | None, stage: str) -> bool:
    if not item or item.casefold() in {"się", "go", "ją", "je", "ich"}:
        return True
    words = dispatched.casefold().removesuffix(" w pliku").split()
    scope = [word for word in item.casefold().split() if word not in _ITEM_CONNECTORS]
    aliases = [words]
    if words and words[0] in _ITEM_LINK_HEADS:
        aliases.append(words[1:] if stage == "przeczytania" else words[:1])
    return bool(scope) and any(
        len(scope) == len(alias)
        and all(
            _item_forms(known) & _item_forms(observed)
            for known, observed in zip(alias, scope, strict=True)
        )
        for alias in aliases
    )


def _delivery_stage(verb: str) -> str | None:
    word = verb.casefold()
    if word.startswith("odbiorc"):
        return None
    return next(
        (stage for stage, roots in _STAGE_WORDS.items() if word.startswith(roots)), None
    )


def _stages(body: str, item: str) -> tuple[tuple[str, bool | None], ...] | None:
    if _NO_REPLY.fullmatch(body):
        return ()
    report = _REPORT.fullmatch(body)
    fragment = report["body"] if report else body
    stages = []
    steps = _COMBINED_STEPS.split(fragment)
    for index in range(0, len(steps), 2):
        parts = _STEP.fullmatch(steps[index])
        if parts is None:
            return None
        stage = _delivery_stage(parts["verb"])
        if stage is None or not _same_item(item, parts["item"], stage):
            return None
        negated = bool(
            parts["negative"] or (index and steps[index - 1].casefold() == "ani")
        )
        state = None if report and report["uncertain"] else not negated
        stages.append((stage, state))
    return tuple(stages)


def _delivery_updates(clauses: tuple[str, ...], item: str) -> list[_Evidence]:
    evidence = []
    person = ""
    for clause in clauses:
        for fragment in _DELIMITER.split(clause):
            body = fragment
            if update := _UPDATE.fullmatch(fragment.removeprefix("a ")):
                person, body = update["person"], update["body"]
            stages = _stages(body, item)
            if re.match(r"(?:nie )?(?:otwarto|[^ ]+(?:ano|ono|ęto))\b", body, re.I):
                stages = None
            entry = (
                _Evidence(person, body, stages)
                if person and stages is not None
                else _Evidence("", fragment, None)
            )
            evidence.append(entry)
    return evidence


def _format_list(words: list[str]) -> str:
    return (
        " i ".join((", ".join(words[:-1]), words[-1])) if len(words) > 1 else words[0]
    )


def _recipient_summary(
    name: str, dispatch: _Dispatch, evidence: list[_Evidence], ambiguous: bool
) -> str:
    known: dict[str, set[bool | None]] = {stage: set() for stage in _STAGE_WORDS}
    if dispatch.fact == "received":
        known["otrzymania"].add(True)
    if dispatch.fact == "delivered":
        known["dostarczenia"].add(True)
    for entry in evidence:
        for stage, state in entry.stages or ():
            known[stage].add(state)
    reports = " ".join(
        _sentence(
            entry.report[4:] + " się"
            if entry.report.startswith("się ")
            else entry.report
        )
        for entry in evidence
    )
    missing = [
        stage
        for stage, attestations in known.items()
        if not attestations and stage != "dostarczenia"
    ]
    if not known["dostarczenia"] and re.search(
        r"\b(?:dostarcz|doręcz)", dispatch.gap, re.I
    ):
        missing.append("dostarczenia")
    conflicts = [
        stage for stage, attestations in known.items() if {True, False} <= attestations
    ]
    text = [reports] if reports else []
    if missing:
        gap = "Brak przypisanego potwierdzenia" if ambiguous else "Brak potwierdzenia"
        text.append(f"{gap} {_format_list(missing)}.")
    if conflicts:
        text.append(f"Sprzeczne informacje dotyczą {_format_list(conflicts)}.")
    return f"{name}: {' '.join(text)}"


def _bind_delivery_updates(
    dispatch: _Dispatch, updates: list[_Evidence]
) -> tuple[dict[str, list[_Evidence]], list[str], set[str]]:
    bound: dict[str, list[_Evidence]] = {name: [] for name in dispatch.recipients}
    unbound = []
    ambiguous: set[str] = set()
    for update in updates:
        if not update.person or update.stages is None:
            unbound.append(
                f"Podano „{update.report}”. Czy ten zapis dotyczy tej wysyłki i którego adresata?"
            )
            continue
        scores = {
            name: strength
            for name in dispatch.recipients
            if (
                strength := _recipient_match_strength(
                    name, update.person, dispatch.address_case
                )
            )
        }
        strongest = max(scores.values(), default=0)
        matches = [name for name, strength in scores.items() if strength == strongest]
        if len(matches) == 1:
            bound[matches[0]].append(update)
        elif matches:
            ambiguous.update(matches)
            candidates = _format_list([f"„{name}”" for name in matches])
            unbound.append(
                f"{update.person} {update.report}. "
                f"Której osoby z listy dotyczy potwierdzenie? Pasują {candidates}."
            )
        else:
            unbound.append(
                f"Nie przypisano do adresatów zapisu „{update.person} {update.report}”."
            )
    return bound, unbound, ambiguous


def _initial_delivery_status(initial: _Dispatch) -> str:
    report = [_sentence(initial.sentence), _sentence(initial.gap)]
    if initial.fact == "sent":
        report.append("Sama wysyłka nie potwierdza otrzymania.")
    elif initial.fact == "delivered":
        report.append(
            "Dostarczenie to osobny fakt. Brak w nim indywidualnego potwierdzenia otrzymania."
        )
    return " ".join(report)


def delivery_evidence_status(
    clauses: tuple[str, ...],
    request: str,
    previous_clauses: tuple[str, ...],
    earlier_clauses: tuple[str, ...] = (),
) -> str | None:
    """Link evidence to unique recipients without promoting one stage into another."""
    if _INITIAL_QUESTION.fullmatch(request) and (initial := _dispatch(clauses)):
        return _initial_delivery_status(initial)
    if not _UPDATE_QUESTION.search(request):
        return None
    dispatch = _dispatch(previous_clauses)
    earlier_updates: list[_Evidence] = []
    if dispatch is None:
        dispatch = _dispatch(earlier_clauses)
        if dispatch is None:
            return None
        earlier_updates = _delivery_updates(previous_clauses, dispatch.item)
        if not earlier_updates or not all(
            entry.person and entry.stages is not None for entry in earlier_updates
        ):
            return None
    updates = _delivery_updates(clauses, dispatch.item)
    bound, unbound, ambiguous = _bind_delivery_updates(dispatch, updates)
    if not (
        any(bound.values())
        or ambiguous
        or re.search(r"adresat|wysyłk|dostaw|odbior|dla każdej osoby", request, re.I)
    ):
        return None
    if earlier_updates:
        bound, unbound, ambiguous = _bind_delivery_updates(
            dispatch, earlier_updates + updates
        )
    statuses = [
        _recipient_summary(
            entries[0].person if entries else f"„{name}”",
            dispatch,
            entries,
            name in ambiguous,
        )
        for name, entries in bound.items()
    ]
    return "\n".join([_sentence(dispatch.sentence), *statuses, *unbound])
