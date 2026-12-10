"""Keep private contents and audience-specific fields out of public labels."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from venom_core.contracts.chat import HistoryMessage

_WORD = r"[^\W\d_]+(?:-[^\W\d_]+)?"
_PHRASE = rf"{_WORD}(?: {_WORD}){{0,5}}?"
_LABEL_PAIR = re.compile(
    rf"(?:^|[.!?]\s+)(?P<first>{_WORD})\s+(?:ma|zawiera)\s+{_PHRASE}\s+dla\s+"
    rf"(?P<recipient1>{_PHRASE}),\s*(?P<second>{_WORD})\s+(?:(?:ma|zawiera)\s+)?"
    rf"{_PHRASE}\s+dla\s+(?P<recipient2>{_PHRASE})[.!]",
    re.I,
)
_LABEL_PRIVACY = re.compile(
    r"(?:potrzebuję (?:do każdej|dla obu)|podaj (?:do każdej|dla obu))\s+"
    r"(?:podpis\w*|etykiet\w*)\s+bez\s+(?:danych|informacji|wzmianek)\s+"
    r"o\s+(?:zawartości|treści)(?: na froncie| z przodu)?[.!]?"
    r"(?:\s+co (?:wpisać|napisać)\?)?",
    re.I,
)
_LABEL_NAME_PRIVACY = re.compile(
    r"nie (?:umieszczaj|wpisuj|podawaj) imion na etykietach|bez imion na etykietach",
    re.I,
)
_LABEL_REFERENCE = re.compile(
    rf"(?:w\s+tej|na\s+tej)\s+dla\s+(?P<name>{_PHRASE})\s+"
    r"(?:podaj|dopisz|dodaj)\s+(?:jeszcze\s+)?numer\s+sprawy\s+"
    r"(?P<reference>[A-Z0-9][A-Z0-9/-]{1,29}),?\s+(?:resztę|pozostałe)\s+zostaw[.!]?",
    re.I,
)

_FORM = r"(?:wersja|formularz|karta|bilet|arkusz)"
_FIELD_PAIR = re.compile(
    rf"\b{_FORM}\s+(?:dla\s+)?(?P<group1>{_WORD})\s+(?:ma zawierać|zawiera|ma)\s+"
    rf"(?P<field1>{_PHRASE}),\s*(?:a\s+)?{_FORM}\s+(?:dla\s+)?(?P<group2>{_WORD})"
    rf"\s+(?:(?:ma zawierać|zawiera|ma)\s+)?(?P<field2>{_PHRASE})[.!]\s*"
    rf"(?:w obu ma być|obie mają|oba mają)\s+(?P<shared>{_PHRASE})[.!]\s*"
    r"(?:jakich pól potrzebuję|rozpisz dwie listy pól)[.!?]?$",
    re.I,
)
_FIELDS_FOR = re.compile(
    rf"(?:chodzi mi o (?P<clarification>{_PHRASE})[.!]\s*)?"
    r"(?:pokaż|wypisz)\s+(?:tylko|jedynie|wyłącznie)\s+pola"
    rf"(?:\s+na\s+{_WORD})?\s+dla\s+(?P<group>{_WORD})"
    r"(?:,\s*bez omawiania tego, co jest dla\s+[^\W\d_]+)?[.!?]?",
    re.I,
)
_HIDE_FIELD = re.compile(
    rf"(?:a\s+jeśli\s+)?chcę\s+(?:schować|ukryć)\s+(?P<field>{_PHRASE})\s+"
    rf"przed\s+(?P<group>{_WORD})\?",
    re.I,
)


@dataclass(frozen=True)
class _Label:
    label: str
    recipient: str

    def render(self, reference: str = "") -> str:
        suffix = f", sprawa {reference}" if reference else ""
        name = self.label[:1].upper() + self.label[1:]
        return f"{name} — „Dla {self.recipient}{suffix}”."


def _labels(text: str) -> tuple[_Label, _Label] | None:
    match = _LABEL_PAIR.search(text)
    if (
        not match
        or _LABEL_NAME_PRIVACY.search(text)
        or _LABEL_PRIVACY.search(text[: match.start()])
        or not _LABEL_PRIVACY.fullmatch(text[match.end() :].strip())
        or match["recipient1"].casefold() == match["recipient2"].casefold()
        or match["first"].casefold() == match["second"].casefold()
    ):
        return None
    return (
        _Label(match["first"], match["recipient1"]),
        _Label(match["second"], match["recipient2"]),
    )


def _scope_key(word: str) -> str:
    folded = word.casefold()
    for ending in ("owie", "ami", "om", "ów"):
        if folded.endswith(ending) and len(folded) > len(ending):
            return folded.removesuffix(ending)
    return folded


def _field_key(field: str) -> str:
    return " ".join(field.casefold().split())


def _hidden_fields(text: str, users: Sequence[str]) -> dict[str, set[str]]:
    hidden: dict[str, set[str]] = {}
    for prompt in (*users, text):
        for match in _HIDE_FIELD.finditer(prompt):
            hidden.setdefault(_scope_key(match["group"]), set()).add(
                _field_key(match["field"])
            )
    return hidden


def _is_hidden(field: str, restrictions: set[str]) -> bool:
    key = _field_key(field)
    return any(
        restriction == key or re.search(rf"(?<!\w){re.escape(restriction)}(?!\w)", key)
        for restriction in restrictions
    )


def _render_field_groups(
    groups: dict[str, tuple[str, str]],
    restrictions: dict[str, set[str]],
    shared: str,
) -> str:
    lines = []
    for key, (group, own) in groups.items():
        fields = [
            field
            for field in (own, shared)
            if not _is_hidden(field, restrictions.get(key, set()))
        ]
        rendered = ", ".join(fields) if fields else "brak jawnych pól do pokazania"
        lines.append(f"- Dla {group}: {rendered}.")
    return "\n".join(lines)


def _matches_field_clarification(
    clarification: str | None, groups: dict[str, tuple[str, str]], key: str
) -> bool:
    if not clarification:
        return True
    own = groups[key][1]
    other = next((value[1] for name, value in groups.items() if name != key), "")
    prefix = clarification.casefold() + " "
    return (other.casefold() + " ").startswith(prefix) and not (
        own.casefold() + " "
    ).startswith(prefix)


def _fields(text: str, users: Sequence[str]) -> str | None:
    selection = _FIELDS_FOR.fullmatch(text)
    hide = _HIDE_FIELD.fullmatch(text)
    current_pair = _FIELD_PAIR.search(text)
    if not current_pair and (not users or not (selection or hide)):
        return None
    source = current_pair or next(
        (
            match
            for prompt in reversed(users)
            if (match := _FIELD_PAIR.search(prompt)) is not None
        ),
        None,
    )
    if source is None:
        return None
    first, second = source["group1"], source["group2"]
    first_key, second_key = _scope_key(first), _scope_key(second)
    if first_key == second_key:
        return None
    groups = {
        first_key: (first, source["field1"]),
        second_key: (second, source["field2"]),
    }
    if hide:
        if _scope_key(hide["group"]) in groups:
            return "Które oznaczenie masz na myśli?"
        return None
    restrictions = _hidden_fields(text, users)
    if current_pair:
        return _render_field_groups(groups, restrictions, source["shared"])
    if selection is None or (key := _scope_key(selection["group"])) not in groups:
        return None
    group, own = groups[key]
    if not _matches_field_clarification(selection["clarification"], groups, key):
        return None
    fields = [
        field
        for field in (own, source["shared"])
        if not _is_hidden(field, restrictions.get(key, set()))
    ]
    if not fields:
        return "- Brak jawnych pól do pokazania dla tej grupy."
    return "\n".join(f"- {field}" for field in fields)


def studio_visibility(text: str, history: Sequence[HistoryMessage]) -> str | None:
    """Render only explicitly allowed fields or neutral recipient labels."""
    text = " ".join(text.split())
    if labels := _labels(text):
        return "\n".join(label.render() for label in labels)
    users = [" ".join(turn.content.split()) for turn in history if turn.role == "user"]
    if (
        users
        and (change := _LABEL_REFERENCE.fullmatch(text))
        and (labels := _labels(users[-1]))
    ):
        person = change["name"].casefold()
        if any(label.recipient.casefold() == person for label in labels):
            return "\n".join(
                label.render(
                    change["reference"] if label.recipient.casefold() == person else ""
                )
                for label in labels
            )
    return _fields(text, users)
