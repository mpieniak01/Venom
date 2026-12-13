"""Production entry point for calculator decisions, with synthetic user evidence."""

from uuid import uuid4

import pytest

from tests import test_academy_qualified_chat
from venom_core.services import llm_simple_service, studio_normal_chat
from venom_core.services.chat_policy.studio_calculation_plan import StudioCalculation
from venom_core.services.chat_policy.studio_operand_plan import plan_studio_request

studio_chat = test_academy_qualified_chat.studio_chat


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
    assert result.operands
    assert "761" not in result.expression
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
    assert isinstance(result, str)
    assert "?" in result or result.startswith("Podaj pełny rachunek")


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
    assert isinstance(result, str)
    assert "?" in result or result.startswith("Podaj pełny rachunek")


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


def test_studio_operand_plan_http_after_view(studio_chat, monkeypatch):
    chat, sent, _ = studio_chat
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


def test_http_revision_after_unit_change(studio_chat, monkeypatch):
    chat, sent, _ = studio_chat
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


@pytest.mark.parametrize(
    ("instruction", "expected"),
    [
        ("Dodaj jeszcze dwie paczki po dotychczasowej cenie i przelicz.", "30"),
        ("Dochodzą dwie paczki w tej samej cenie oraz podaj wynik.", "30"),
    ],
)
def test_price_reference_is_separate_from_item_label(instruction, expected):
    _, response = _verify("Kalkulator: trzy paczki po 6 zł każda.", instruction)
    assert response["tool_result"]["value"] == expected


def test_compound_name_preserves_internal_conjunction():
    plan, response = _verify(
        "Oblicz cenę dwóch zestawów sól i pieprz po 5 zł oraz trzech łyżek po 2 zł."
    )
    assert response["tool_result"]["value"] == "16"
    assert "sól i pieprz" in response["text"]
    assert len(plan.operands) == 4


def test_reference_requires_previous_verified_calculation():
    result = plan_studio_request("Podaj wynik ostatniego obliczenia.", [])
    assert isinstance(result, str)
    assert result.endswith("?")


def test_duration_requires_matching_scope_after_revision():
    initial = "Kalkulator: pokaz trwa 12 minut, wykład trwa 9 minut."
    edit = "Wykład potrwa 6 minut. Podaj całkowity czas z pokazem."
    _, result = _verify(initial, edit)
    assert result["tool_result"]["value"] == "18"
    missing = plan_studio_request(edit, _records("Kalkulator: wykład trwa 9 minut."))
    assert isinstance(missing, str)


@pytest.mark.parametrize("command", ["Kalkulator: 1/3 zł", "Kalkulator: 2+3 min"])
def test_amount_in_words_requires_exact_money(command):
    reply = plan_studio_request("Podaj wynik słownie.", _records(command))
    assert isinstance(reply, str)
    assert reply.endswith("?")


def test_other_items_preserved_unless_price_is_in_doubt():
    initial = (
        "Policz cenę trzech deskorolek po 60 zł każda oraz dwóch kasków po 40 zł każdy."
    )
    update = "Cena kasków spada do 30 zł. Reszta bez zmian. Podaj kwotę."
    _, result = _verify(initial, update)
    assert result["tool_result"]["value"] == "240"
    uncertain = plan_studio_request(
        "Nie wiem, którą z cen poprawić.", _records(initial, update)
    )
    assert isinstance(uncertain, str)
    assert "pozycji" in uncertain
    assert "cena za sztukę" in uncertain


def test_direct_replay_keeps_full_decimal_literal():
    result, data = _verify("Kalkulator: 1,125 + 2 zł", "Pokaż wynik.")
    assert [op.text for op in result.operands] == ["1,125", "2 zł"]
    assert data["tool_result"]["value"] == "3.125"


def test_whitespace_normalized_counted_turn_can_be_replayed():
    start = (
        "Kalkulator: mam"
        + " " * 640
        + "trzy próby po 18 minut i dwie przerwy po 6 minut. Ile to razem?"
    )
    _, data = _verify(start, "Ile zostanie do 90 minut?")
    assert data["tool_result"]["value"] == "24"


def test_addition_requires_current_price_or_confirms_same_price():
    initial = "Rachunek: 2 maty po 10 zł."
    assert isinstance(plan_studio_request("Dodaj jedną matę.", _records(initial)), str)
    _, data = _verify(initial, "Dodaj jedną matę w tej samej cenie.")
    assert data["tool_result"]["value"] == "30"


def test_duration_limit_applies_to_revised_duration_once():
    initial = "Kalkulator: 10 + 5 min"
    _, data = _verify(initial, "Dodaj 2 min.", "Ile zostanie do 40 minut?")
    assert data["tool_result"]["value"] == "23"
    remaining = _records(initial, "Ile zostanie do 40 minut?", "Dodaj 2 min.")
    assert isinstance(plan_studio_request("Ile zostanie do 50 minut?", remaining), str)


def test_user_selects_discount_scope():
    root = "Kalkulator: cztery maty po 10 zł, dwie z nich mają rabat "
    assert "razem" in str(plan_studio_request(root + "w wysokości 6 zł.", []))
    _, by_item = _verify(root + "po 6 zł.")
    _, whole = _verify(root + "w wysokości 6 zł łącznie.")
    assert by_item["tool_result"]["value"] == "28"
    assert whole["tool_result"]["value"] == "34"


def test_bill_price_clarification_survives_unknown_name():
    _, data = _verify(
        "Rachunek: 2 maty po 10 zł.",
        "Jedna z cen się zmieniła.",
        "Cena plakatów spada do 8 zł.",
        "Cena mat spada do 8 zł.",
    )
    assert data["tool_result"]["value"] == "16"


def test_bill_rejects_price_change_and_unchanged_claim_for_same_item():
    initial = "Rachunek: 4 spinacze po 2 zł i 2 magnesy po 3 zł."
    message = "Cena spinaczy spada do 1 zł. Cena spinaczy bez zmian."
    assert isinstance(plan_studio_request(message, _records(initial)), str)
    _, data = _verify(initial, "Cena spinaczy spada do 1 zł. Cena magnesów bez zmian.")
    assert data["tool_result"]["value"] == "10"
    _, recovered = _verify(initial, message, "Cena spinaczy teraz 3 zł.")
    assert recovered["tool_result"]["value"] == "18"


def test_clarify_total_quantity_after_same_price_addition():
    initial = "Rachunek: maty kosztują po 10 zł."
    addition = "Dodaj jedną matę w tej samej cenie."
    question = plan_studio_request(addition, _records(initial))
    assert "łącznie" in str(question)
    _, data = _verify(initial, addition, "3 sztuki.")
    assert data["tool_result"]["value"] == "30"


@pytest.mark.parametrize(
    ("answer", "expected"),
    [("Łącznie dla obu sztuk.", "34"), ("Na każdą sztukę.", "28")],
)
def test_discount_clarification_is_applied_to_the_original_values(answer, expected):
    initial = (
        "Kalkulator: cztery maty po 10 zł, dwie z nich mają rabat w wysokości 6 zł."
    )
    _, data = _verify(initial, answer)
    assert data["tool_result"]["value"] == expected
    assert not isinstance(
        plan_studio_request("Może łącznie albo na sztukę.", _records(initial)),
        StudioCalculation,
    )
    excessive = initial.replace("6 zł", "22 zł")
    assert not isinstance(
        plan_studio_request(answer, _records(excessive)), StudioCalculation
    )


def test_discount_revision_matches_an_inflected_item_without_crossing_items():
    initial = "Kalkulator: cztery bilety po 10 zł, dwa z nich mają zniżkę po 2 zł. Jaki koszt razem?"
    revision = "Zmieniam liczbę biletów z ulgą na trzy. Biletów w sumie nadal cztery."
    _, data = _verify(initial, revision)
    assert data["tool_result"]["value"] == "34"
    wrong_item = revision.replace("biletów", "plakatów").replace("Biletów", "Plakatów")
    assert not isinstance(
        plan_studio_request(wrong_item, _records(initial)), StudioCalculation
    )


def test_numeric_money_precision_rounds_a_fraction_of_a_grosz():
    _, data = _verify("Kalkulator: 1/3 zł", "Podaj kwotę z dokładnością do grosza.")
    assert data["text"] == "0,33 zł"


def test_bill_compares_equivalent_prices_by_value():
    initial = "Rachunek: 2 maty po 10 zł."
    _, data = _verify(initial, "Cena mat teraz 10,00 zł. Cena mat bez zmian.")
    assert data["tool_result"]["value"] == "20"


@pytest.mark.parametrize(
    ("revision", "answer"),
    [
        ("Cena koców spada do 4 zł. Dodaj jedną matę w tej samej cenie.", "3 sztuki."),
        (
            "Dodaj jedną matę w tej samej cenie. Cena koców spada do 4 zł.",
            "Zmień liczbę mat na 3.",
        ),
    ],
)
def test_final_count_confirmation_commits_the_entire_bill_revision(revision, answer):
    initial = "Rachunek: maty kosztują po 10 zł. 2 koce po 5 zł."
    question = plan_studio_request(revision, _records(initial))
    assert "łącznie" in str(question)
    _, data = _verify(initial, revision, answer)
    assert data["tool_result"]["value"] == "38"
    assert not isinstance(
        plan_studio_request("Zmień liczbę koców na 3.", _records(initial, revision)),
        StudioCalculation,
    )


@pytest.mark.parametrize("confirmation", ["3 sztuki", "Zmień liczbę mat na 3"])
def test_bill_count_clarification_applies_other_clauses_atomically(confirmation):
    initial = "Rachunek: maty kosztują po 10 zł. 2 koce po 5 zł."
    addition = "Dodaj jedną matę w tej samej cenie."
    _, data = _verify(initial, addition, confirmation + ". Cena koców spada do 4 zł.")
    assert data["tool_result"]["value"] == "38"

    rejected = (
        confirmation + ". Cena koców spada do 4 zł. Uwzględnij też nieznaną opłatę."
    )
    assert isinstance(plan_studio_request(rejected, _records(initial, addition)), str)
    _, retried = _verify(initial, addition, rejected, "3 sztuki.")
    assert retried["tool_result"]["value"] == "40"
