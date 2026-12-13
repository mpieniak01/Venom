"""Production entry point for calculator decisions, with synthetic user evidence."""

from uuid import uuid4

import pytest

from tests.test_academy_qualified_chat import studio_chat as studio_chat
from venom_core.services import llm_simple_service, studio_normal_chat
from venom_core.services.chat_policy.studio_calculation_plan import StudioCalculation
from venom_core.services.chat_policy.studio_operand_plan import plan_studio_request


def _records(*users):
    rows = []
    for i, user in enumerate(users):
        rows.extend(
            [
                {"role": "user", "content": user, "request_id": str(i)},
                {
                    "role": "assistant",
                    "content": "Wynik to 761 zł.",
                    "request_id": str(i),
                    "mode": "studio_normal",
                    "status": "COMPLETED",
                },
            ]
        )
    return rows


def _verify(*users):
    result = plan_studio_request(users[-1], _records(*users[:-1]))
    assert isinstance(result, StudioCalculation), result
    assert result.operands and "761" not in result.expression
    for op in result.operands:
        assert users[op.turn_offset - 1][op.start : op.end] == op.text
    data = result.publish()
    assert data["response_source"] == "calculator"
    assert data["tool_result"]["status"] == "succeeded"
    return result, data


def test_replay_preserves_operand_offsets_across_views():
    turns = [
        "  Kalkulator: 14+12 zł ",
        "Podaj tylko wynik.",
        "Od poprzedniego wyniku odejmij 4 zł.",
        "Powtórz wynik ostatniego obliczenia.",
    ]
    plan, response = _verify(*turns)
    assert response["text"] == "22 zł"
    assert [(x.turn_offset, x.text) for x in plan.operands] == [
        (-3, "14"),
        (-3, "12 zł"),
        (-1, "4 zł"),
    ]


@pytest.mark.parametrize(
    ("users", "expected", "unit"),
    [
        (
            [
                "Kalkulator: cztery moduły po 15 zł i trzy cewki po 8 zł. Ile to razem?",
                "Dodaj dwie cewki w tej samej cenie. Ile zapłacę?",
                "Pokaż tylko wynik.",
                "Do ostatniego wyniku dodaj 6 zł.",
            ],
            "106",
            "zł",
        ),
        (
            [
                "Oblicz kalkulatorem cenę trzech rolek po 60 gr oraz dwóch mat po 12,40 zł.",
                "Rolki podrożały do 80 gr. Ile teraz łącznie?",
                "Wyświetl tylko kwotę z dokładnością do grosza.",
            ],
            "27.2",
            "zł",
        ),
        (
            ["Oblicz kalkulatorem koszt trzech tacek po 2 zł i dwóch mis po 12 zł."],
            "30",
            "zł",
        ),
        (
            [
                "Kalkulator: osiem biletów dziennych po 13 zł, dwa z nich mają po 3 zł rabatu.",
                "Zniżka 3 zł obejmuje wszystkich osiem biletów. Podaj kwotę.",
                "Podaj słownie sumę za bilety.",
            ],
            "80",
            "zł",
        ),
        (
            [
                "Kalkulator: rejestracja trwa 13 minut, przejście zajmuje 120 sekund. Ile minut razem?",
                "Przejście potrwa 5 minut. Oblicz nowy czas.",
                "Ile minut pozostaJe z 42 minut?",
            ],
            "24",
            "min",
        ),
        (
            [
                "Kalkulator: suszenie trwa 14 minut, prasowanie kolejne 7 minut. Ile minut razem?",
                "Mam na to godzinę. Ile czasu zostanie?",
            ],
            "39",
            "min",
        ),
        (
            [
                "Kalkulator: pięć kursów po 20 zł, trzy z nich ze zniżką po 6 zł. Jaki koszt po zniżkach?"
            ],
            "82",
            "zł",
        ),
        (["Oblicz 7 * 9", "Pokaż wynik.", "Podziel przez 3."], "21", None),
    ],
)
def test_ledger_rebinds_only_user_values(users, expected, unit):
    _, data = _verify(*users)
    assert data["tool_result"]["value"] == expected
    assert data["tool_result"]["unit"] == unit


@pytest.mark.parametrize(
    "message",
    [
        "Oblicz kalkulatorem koszt dwóch mat po 5 zł lub 9 zł.",
        "Policz kalkulatorem trzy tace po 7 zł i cztery miski.",
        "Oblicz kalkulatorem trzy maty po 23 minuty.",
        "Oblicz kalkulatorem trzy maty za 12 zł.",
        "Oblicz kalkulatorem dwie maty po 9 zł, trzy z nich mają po 2 zł rabatu.",
        "Oblicz kalkulatorem dwie maty po 9 zł, jedna z nich ma po 12 zł rabatu.",
        "Oblicz kalkulatorem dwie maty po 9 zł, jedna z nich ma 3 zł rabatu.",
        "Oblicz kalkulatorem trzy maty po 9 zł i dwa koce za darmo.",
        "Oblicz kalkulatorem dwa zestawy 3 tace po 5 zł.",
        "Oblicz kalkulatorem dwie maty po 9 zł i dwie maty po 4 zł.",
        "Oblicz kalkulatorem dwie maty po 1,5 gr.",
        "Oblicz kalkulatorem pakowanie trwa 12 minut, załadunek zajmie 8 zł.",
        "Oblicz kalkulatorem osiem uchwytów po 2 zł i jeszcze.",
    ],
)
def test_unsupported_explicit_request_does_not_fall_through(message):
    result = plan_studio_request(message, [])
    assert isinstance(result, str) and (
        "?" in result or result.startswith("Podaj pełny rachunek")
    )


@pytest.mark.parametrize(
    ("initial", "change"),
    [
        ("Kalkulator: 20 + 10 zł", "Do wyniku dodaj 7 minut."),
        ("Kalkulator: 20 + 10 zł", "Pomnóż przez 3 zł."),
        (
            "Kalkulator: pakowanie trwa 10 minut, dostawa trwa 5 minut.",
            "Sortowanie potrwa 7 minut.",
        ),
        ("Kalkulator: pakowanie trwa 10 minut, dostawa trwa 5 minut.", "Podaj kwotę."),
        (
            "Kalkulator: pięć biletów po 8 zł, trzy z nich mają po 2 zł rabatu.",
            "Rabat 2 zł obejmuje wszystkich cztery bilety.",
        ),
        (
            "Kalkulator: trzy maty gumowe po 8 zł i dwie maty piankowe po 7 zł.",
            "Dodaj jedną matę.",
        ),
        (
            "Kalkulator: trzy maty gumowe po 8 zł i dwie maty piankowe po 7 zł.",
            "Podaj sumę za maty drewniane i piankowe.",
        ),
        (
            "Kalkulator: pięć biletów po 8 zł.",
            "Dodaj osiem plakatów w tej samej cenie.",
        ),
    ],
)
def test_ambiguous_revision_keeps_no_old_total(initial, change):
    result = plan_studio_request(change, _records(initial))
    assert isinstance(result, str) and (
        "?" in result or result.startswith("Podaj pełny rachunek")
    )


@pytest.mark.parametrize(
    "bad_history",
    [
        {"request_id": "other"},
        {"status": "FAILED"},
        {"mode": "direct"},
        {"role": "user"},
    ],
)
def test_mismatched_history_never_becomes_a_receipt(bad_history):
    rows = _records("Kalkulator: trzy bilety po 9 zł.", "Podaj wynik.")
    rows[1].update(bad_history)
    assert not isinstance(
        plan_studio_request("Do wyniku dodaj 1 zł.", rows), StudioCalculation
    )


def test_no_cross_topic_arithmetic():
    assert (
        plan_studio_request(
            "Napisz zdanie o budżecie 16 zł.", _records("Kalkulator: 8+8 zł")
        )
        is None
    )
    assert plan_studio_request("Zacytuj „Kalkulator: 8+8”.", []) is None
    assert plan_studio_request("Kalkulator: 13/0", []) is None
    assert plan_studio_request("Kalkulator: tekst niearytmetyczny", []) is None
    assert not isinstance(
        plan_studio_request(
            "Powtórz poprzedni wynik.",
            _records("Kalkulator: 8 + 4 zł", "Napisz wiersz."),
        ),
        StudioCalculation,
    )


def test_studio_operand_plan_http_after_view(request, monkeypatch):
    chat, sent, _ = request.getfixturevalue("studio_chat")
    monkeypatch.setattr(
        studio_normal_chat,
        "get_active_llm_runtime",
        llm_simple_service.get_active_llm_runtime,
    )
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "ACADEMY_QUALIFIED_CHAT_ENABLED", False
    )
    session = str(uuid4())
    for message, value in [
        (
            "Oblicz kalkulatorem cenę dwóch krzeseł po 23 zł oraz trzech półek po 14 zł.",
            "88",
        ),
        ("Dokładam dwie półki w tej samej cenie. Podaj kwotę.", "116"),
        ("Podaj tylko aktualny wynik.", "116"),
        ("Od ostatniego wyniku odejmij 6 zł.", "110"),
        ("Powtórz wynik poprzedniego obliczenia.", "110"),
    ]:
        answer = chat(
            message,
            session=session,
            expected_calculation=(value, "zł"),
            verify_history=True,
        )
    assert answer == "110 zł"
    missing = chat(
        "Oblicz kalkulatorem cenę trzech drabin po 33 zł i dwóch skrzynek.",
        session=session,
        verify_history=True,
    )
    assert missing.endswith("?")
    assert not sent


@pytest.mark.parametrize(
    "basis",
    [
        "po 90 gr za sztukę",
        "po 0,90 zł każda",
        "za 90 gr od sztuki",
        "w cenie 90 gr jednostkowo",
    ],
)
@pytest.mark.parametrize(
    ("change", "value"),
    [
        ("Dodaj trzy koperty w tej samej cenie i zsumuj.", "16.5"),
        (
            "Koperty podrożały do 125 gr za sztukę. Zachowaj cenę teczek oraz pokaż wynik.",
            "15.2",
        ),
        ("Zmień liczbę kopert na pięć. Cenę kopert utrzymaj i podaj sumę.", "14.7"),
    ],
)
@pytest.mark.parametrize(
    "output",
    [
        "Wyświetl tylko kwotę.",
        "Na podstawie ostatniego rachunku pokaż mi wynik.",
        "Podaj samą kwotę z dwoma miejscami po przecinku.",
    ],
)
def test_symmetric_price_quantity_and_presentation(basis, change, value, output):
    users = [
        f"Oblicz koszt czterech kopert {basis} oraz dwóch teczek po 5,10 zł każda.",
        change,
        output,
    ]
    _, response = _verify(*users)
    assert response["tool_result"]["value"] == value
    if "przecinku" in output:
        assert response["text"] == value.replace(".", ",") + "0 zł"


@pytest.mark.parametrize(
    "edit",
    [
        "Cena teczki spada do 5 zł. Zachowaj cenę teczek.",
        "Cena teczki spada do 5 zł. Zachowaj cenę mazaków.",
        "Cena teczki spada do 5 minut. Przelicz.",
        "Cena teczki spada do 5 zł za pół sztuki. Przelicz.",
        "Cena teczki spada do 5 zł. Zachowaj cenę teczek po 7 zł i przelicz.",
        "Dodaj dwa segregatory w tej samej cenie. Podaj czas.",
        "Dodaj dwa segregatory w tej samej cenie. Podaj sumę za teczki.",
        "Zmień liczbę teczek na 3. Liczbę teczek pozostaw.",
        "Zmień liczbę teczek na 3. Podaj wynik z 10 procent rabatu.",
        "Wyświetl tylko kwotę w euro.",
        "Powtórz wynik pomniejszony o koszt opakowania.",
    ],
)
def test_unbound_modifiers_cannot_be_ignored(edit):
    plan = plan_studio_request(
        edit,
        _records(
            "Oblicz koszt trzech teczek po 12 zł każda i dwóch segregatorów po 7 zł każdy."
        ),
    )
    assert not isinstance(plan, StudioCalculation)


def test_conversion_replays_prior_edit_without_using_assistant():
    users = [
        "Kalkulator: farbowanie trwa 1 godzinę, płukanie kolejne 5 minut. Ile minut razem?",
        "Po zmianie farbowanie zajmie 2400 sekund. Podaj łączny czas z płukaniem.",
        "Ile czasu zostanie z dostępnych 80 minut?",
    ]
    for n, expected in enumerate(["65", "45", "35"], 1):
        _, data = _verify(*users[:n])
        assert data["tool_result"]["value"] == expected
        assert data["tool_result"]["unit"] == "min"
    for other in ("Razem z prasowaniem.", "Podaj łączny czas z farbowaniem."):
        assert not isinstance(
            plan_studio_request(
                "Farbowanie potrwa 3600 sekund. " + other, _records(users[0])
            ),
            StudioCalculation,
        )


def test_http_revision_after_unit_change(request, monkeypatch):
    chat, sent, _ = request.getfixturevalue("studio_chat")
    monkeypatch.setattr(
        studio_normal_chat,
        "get_active_llm_runtime",
        llm_simple_service.get_active_llm_runtime,
    )
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "ACADEMY_QUALIFIED_CHAT_ENABLED", False
    )
    session = str(uuid4())
    for message, value in [
        (
            "Oblicz koszt czterech tacek po 120 gr każda oraz trzech talerzy po 6 zł za sztukę.",
            "22.8",
        ),
        ("Cena tacki spada do 0,80 zł. Cenę talerzy zachowaj oraz zsumuj.", "21.2"),
        ("Z ostatniego wyniku podaj kwotę z dwoma miejscami po przecinku.", "21.2"),
        ("Zmieniam liczbę tacek na trzy. Podaj kwotę.", "20.4"),
        ("Do poprzedniego wyniku dolicz 60 gr.", "21"),
    ]:
        answer = chat(
            message,
            session=session,
            expected_calculation=(value, "zł"),
            verify_history=True,
        )
    assert answer == "21 zł"
    assert not sent
