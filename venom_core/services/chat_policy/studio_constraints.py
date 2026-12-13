"""Recheck practical advice against recent user constraints in Studio."""

import re
from collections.abc import Sequence

from venom_core.services.chat_policy.qualified_chat_quote import (
    is_text_transformation,
    without_quotes,
)

# A feasibility constraint can be expressed without naming a forbidden object.
# This is a prompt hint, independent of the closed-set publication checks.
_LIMIT = re.compile(
    r"\b(?:nie (?:mogę|możemy|wolno|można|da się|mam|mamy|używaj|korzystaj)"
    r"|(?<!\bnie )(?:muszę|musimy|musi|muszą|wolno tylko|mam tylko|obowiązuje zakaz)"
    r"|bez (?:użycia|używania|dostępu|możliwości))\b"
)
_BOUNDARY = re.compile(
    r"\b(?:nowy temat|inna sprawa|inne pytanie|zmieniam temat|nowe zadanie"
    r"|zacznijmy od nowa|cofam (?:wszystkie )?(?:ograniczeni\w*|zakaz\w*|warun\w*)"
    r"|(?:zakaz|ograniczenie|warunek) (?:już )?nie obowiązuje)\b"
)
_RELEASE = re.compile(
    r"\b(?:(?:już|jednak|teraz) (?:mogę|możemy|wolno|można)"
    r"|już nie (?:muszę|musimy|musi|muszą))\b"
)
# Only follow turns that select, adapt or expand a prior suggestion. In
# particular, "podaj sposób na <new goal>" must not inherit the previous task.
_FOLLOWUP = re.compile(
    r"^(?:(?:proszę|teraz) )?(?:"
    r"(?:jak (?:to|w takim razie)|co (?:w takim razie|zamiast tego)|"
    r"(?:rozwiń|doprecyzuj|dostosuj|skróć|rozpisz) (?:to|ten|tę|te|poprzedni\w*))\b"
    r"|(?:daj|podaj|wybierz|pokaż|opisz|rozpisz|zaproponuj) "
    r"(?:\w+ ){0,3}(?:sposób|wariant|pomysł|rozwiązanie|ćwiczenie|czynność|kroki?)"
    r"(?:[.!?]*$| (?:w (?:\w+ ){0,2}(?:krokach|punktach|zdaniach|zdaniu)\b"
    r"|związ\w+|powiąz\w+|pasując\w+|dostosow\w+|na to\b|i podaj\b)))"
)

_CHECK = (
    "Sprawdź wykonalność każdego kroku według aktualnych warunków użytkownika. "
    "Poprzednia porada asystenta mogła być błędna. Odrzuć sprzeczne propozycje. "
    "Przy całkowitym zakazie samo zmniejszenie skutku nie wystarczy. "
    "Jeśli coś musi pozostać na miejscu lub w określonym stanie, zachowaj to "
    "przez cały wymagany czas. Zachowaj żądaną formę odpowiedzi."
)


def _visible(text: str) -> str:
    if is_text_transformation(text.strip()):
        return ""
    prose = " ".join(text.split("```")[::2])
    return " ".join(without_quotes(prose).casefold().split())


def _has_limit(text: str) -> bool:
    # A question about a possible restriction is not a declaration.
    return any(
        _LIMIT.search(sentence) and not sentence.endswith("?")
        for sentence in re.findall(r"[^.!?]+[.!?]?", text)
    )


def studio_constraint_hint(text: str, users: Sequence[str]) -> str:
    """Use only the current thread of user turns, never draft or quoted content.

    Return fixed instructions rather than interpolating arbitrary user text
    into the system message. Resolve the actual scope in the role-tagged chat.
    """
    if not users:
        return ""
    current = _visible(text)
    if _has_limit(current):
        return "Uwzględnij nowe ograniczenia z bieżącej wiadomości. " + _CHECK
    # Stay within an uninterrupted run of short refinements. A fresh request,
    # even without a topic-reset marker, breaks the link to prior advice.
    if not _FOLLOWUP.match(current) or _BOUNDARY.search(current):
        return ""
    for previous in reversed(users):
        if _BOUNDARY.search(current) or not (
            _FOLLOWUP.match(current) or _RELEASE.search(current)
        ):
            break
        current = _visible(previous)
        if _has_limit(current):
            return (
                "Przy rozwijaniu porady zachowaj nadal obowiązujące ograniczenia "
                "z wcześniejszych wiadomości użytkownika w tym zadaniu. "
                "Pomiń warunki, które użytkownik odwołał. " + _CHECK
            )
    return ""
