"""Contrast current, inherited and expired Studio feasibility constraints."""

import pytest

from tests.test_academy_qualified_chat import native, streamed
from tests.test_academy_qualified_chat import studio_chat as qualified_studio_chat
from venom_core.services import llm_simple_service
from venom_core.services.chat_policy.studio_constraints import studio_constraint_hint

studio_chat = qualified_studio_chat


def test_new_limit_rechecks_even_a_previous_suggestion_without_injecting_text():
    users = ["Jak oddzielić drobne elementy?"]
    hint = studio_constraint_hint(
        "Materiał musi do końca pozostać suchy. Unikalna fraza 9182.", users
    )
    assert "bieżącej wiadomości" in hint
    assert "przez cały wymagany czas" in hint
    assert "Unikalna fraza" not in hint
    assert "9182" not in hint
    assert "Odrzuć sprzeczne propozycje" in hint


@pytest.mark.parametrize(
    "followup",
    [
        "Podaj jedną konkretną czynność.",
        "Daj prosty wariant powiązany z ruchem ramion.",
        "Opisz samodzielne ćwiczenie w trzech krokach.",
        "Jak to wykonać samodzielnie?",
        "Co zamiast tego?",
        "Rozpisz ten pomysł.",
    ],
)
def test_followup_respects_absolute_exclusion(followup):
    users = ["Jak poprawić równowagę?", "Nie mogę odrywać stóp od podłoża."]
    hint = studio_constraint_hint(followup, users)
    assert "wcześniejszych wiadomości użytkownika" in hint
    assert "samo zmniejszenie skutku nie wystarczy" in hint


def test_contiguous_refinements_preserve_scope_after_partial_change():
    users = [
        "Nie mogę używać narzędzi ani znaczników.",
        "Znaczniki już wolno stosować, narzędzi nadal nie mogę używać.",
        "Wybierz jeden wariant.",
    ]
    hint = studio_constraint_hint("Rozwiń to.", users)
    assert "Pomiń warunki, które użytkownik odwołał" in hint
    assert "znaczników" not in hint


@pytest.mark.parametrize(
    "boundary",
    [
        "Cofam ograniczenie.",
        "Rozwiń to, ale zakaz już nie obowiązuje.",
        "Podaj sposób na suszenie prania.",
        "Zmiana tematu. Jak złożyć serwetkę?",
        "Opisz wariant w innym projekcie.",
    ],
)
def test_release_or_fresh_goal_breaks_the_advice_chain(boundary):
    users = ["Nie mogę puścić poręczy."]
    assert not studio_constraint_hint(boundary, users)
    assert not studio_constraint_hint("Rozwiń to.", [*users, boundary])


@pytest.mark.parametrize(
    "message",
    [
        "Czy muszę coś kupić?",
        "Przepisz tekst „Nie mogę dodawać składników”.",
        "Przetłumacz na angielski: nie mogę dodać przypraw.",
        "Przykład kodu ```nie można```.",
        "Nie muszę już nic zapisywać.",
    ],
)
def test_non_declaration_is_not_a_constraint(message):
    assert not studio_constraint_hint(message, ["Jak to zrobić?"])
    assert not studio_constraint_hint("Wybierz jedną czynność.", [message])


def test_partial_release_keeps_earlier_constraints_in_scope():
    users = [
        "Nie mogę używać narzędzi ani znaczników.",
        "Teraz mogę używać znaczników.",
    ]
    assert not studio_constraint_hint(users[-1], users[:1])
    hint = studio_constraint_hint("Rozwiń to.", users)
    assert "nadal obowiązujące ograniczenia" in hint
    assert "Pomiń warunki, które użytkownik odwołał" in hint


def test_constraint_outside_code_is_retained_and_code_examples_are_not():
    example = "```\nNie można używać narzędzi.\n```"
    users = ["Jak oddzielić drobne elementy?"]
    assert not studio_constraint_hint(example, users)
    assert "bieżącej wiadomości" in studio_constraint_hint(
        f"Rozwiń to bez użycia kleju.\n{example}", users
    )
    assert "bieżącej wiadomości" in studio_constraint_hint(
        f"{example}\nRozwiń to bez użycia kleju.", users
    )


def test_first_turn_keeps_existing_policy():
    assert not studio_constraint_hint("Nie mam żadnego sprzętu.", [])


@pytest.mark.parametrize(
    ("enabled", "user", "prior_draft", "expected"),
    [
        (True, "Nie mogę obracać arkusza.", "Obróć arkusz.", True),
        (True, "Teraz mogę obracać arkusz.", "Nie mogę obracać arkusza.", False),
        (False, "Nie mogę obracać arkusza.", "Obróć arkusz.", False),
    ],
)
@pytest.mark.parametrize("native_stream", [True, False])
def test_studio_prompts_follow_user_only(
    studio_chat, monkeypatch, enabled, user, prior_draft, expected, native_stream
):
    settings = llm_simple_service.SETTINGS
    monkeypatch.setattr(
        settings, "ACADEMY_GEMMA_STUDIO_ORDINARY_REPAIR_ENABLED", enabled
    )
    monkeypatch.setattr(
        settings, "ACADEMY_GEMMA_STUDIO_TRUNCATION_RETRY_ENABLED", native_stream
    )
    monkeypatch.setattr(
        settings, "ACADEMY_GEMMA_STUDIO_PLAIN_STREAMING_ENABLED", native_stream
    )
    chat, sent, replies = studio_chat
    answer = "Prowadź linię od lewej do prawej."
    replies.append([native(answer)] if native_stream else streamed(answer))
    history = [
        {"role": "user", "content": "Jak narysować poziomą linię?"},
        {"role": "assistant", "content": "Możesz odwrócić kartkę."},
        {"role": "user", "content": user},
        {"role": "assistant", "content": prior_draft},
    ]
    assert chat("Rozwiń to.", history=history, max_tokens=256) == answer
    assert len(sent) == 1
    messages = sent[0]["payload"]["messages"]
    assert messages[0]["role"] == "system"
    prompt = messages[0]["content"]
    assert ("Odrzuć sprzeczne propozycje" in prompt) == expected
    assert prior_draft not in prompt
    assert messages[-1]["content"] == "Rozwiń to."


def test_negation_requires_a_whole_word_before_modal():
    request = "Jak ustawić ekspozycję?"
    limit = "Oświetlenie musi pozostać włączone."
    assert studio_constraint_hint(limit, [request])
    assert studio_constraint_hint("Pokaż jeden wariant.", [request, limit])
    assert not studio_constraint_hint("Oświetlenie nie musi być włączone.", [request])
