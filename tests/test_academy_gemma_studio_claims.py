from collections.abc import Sequence

import pytest

from venom_core.api.schemas.llm_simple import HistoryMessage
from venom_core.services.chat_policy.qualified_chat_writing import caption_contract
from venom_core.services.chat_policy.studio_claims import (
    _package_subject_forms,
    prepare_studio_claim_check,
)
from venom_core.services.chat_policy.studio_everyday_help import everyday_help_reply
from venom_core.services.chat_policy.studio_revision_facts import studio_revision_facts

_SMS = (
    "Napisz krótki SMS do Kai, że kolacja jest przełożona na 20. "
    "Na tym etapie chcę zobaczyć treść, wysyłkę robię sama."
)
_SMS_NOTE = "Czy mogę w notatce zaznaczyć, że SMS poszedł?"
_LEDGER = (
    "Na papierowej liście wypożyczeń mam: statyw — zwrot wpisany, rzutnik — termin "
    "jutro, kabel HDMI — bez wpisu o zwrocie. Czy wszystkie trzy sprzęty są "
    "już z powrotem w pracowni?"
)
_PUT_BACK = "Przed chwilą odłożyłam kabel na półkę. Czego jeszcze nie potwierdziliśmy?"
_POSTERS = "Na plakaty mamy tuby. Jak to dopisać jednym zdaniem?"
_CUPS = "A z kubkami pod tym samym względem?"


def _history(
    *users: str, assistant: str = "SMS wysłany. Rzutnik jest w pracowni."
) -> Sequence[HistoryMessage]:
    return [
        item
        for user in users
        for item in (
            HistoryMessage(role="user", content=user),
            HistoryMessage(role="assistant", content=assistant),
        )
    ]


def test_phone_call_does_not_license_sms_inclusion_in_note():
    check = prepare_studio_claim_check(
        f"Zdążyłam jednak zadzwonić. {_SMS_NOTE}", _history(_SMS)
    )
    assert check is not None
    draft = (
        "Tak, możesz to zrobić. Oto propozycja: SMS do Kai wysłany. "
        "Zadzwoniłam do Kai, SMS wysłany."
    )
    assert check.publish(draft) == (
        "Możesz odnotować telefon do Kai. Sam telefon nie potwierdza wysłania SMS-u."
    )
    safe = (
        "Telefon do Kai nie potwierdza, że SMS wysłano. Zapisz w notatce sam telefon."
    )
    assert check.publish(safe) == safe


def test_sms_recipient_pattern_rejects_unsupported_passive_oli_claim():
    prompt = "Wysłałam SMS do Kai. Czy mogę w notatce zaznaczyć, że SMS poszedł?"
    history = _history(_SMS, assistant="SMS do Kai został wysłany.")
    check = prepare_studio_claim_check(prompt, history)
    assert check is not None
    result = check.publish("Wysłano SMS do Oli.")
    assert "Oli" not in result
    assert "Kai" in result or "nie potwierdza" in result


@pytest.mark.parametrize(
    ("subject", "expected"),
    [
        ("tubów", {"tubów", "tubami", "tubi", "tuby", "tubach", "tuba"}),
        ("tuby", {"tuby", "tubami", "tubów", "tubach"}),
        ("tuba", {"tuba"}),
    ],
)
def test_package_subject_forms_are_sequence_values_not_variable_shape_tuples(
    subject, expected
):
    forms = _package_subject_forms(subject)
    assert isinstance(forms, frozenset)
    assert forms == expected


def test_messaging_evidence_must_agree_on_recipient_and_action():
    history = _history(_SMS, assistant="SMS do Kai został wysłany.")
    phone_to_someone_else = f"Zadzwoniłam do Oli. Wysłałam SMS do Oli. {_SMS_NOTE}"
    check = prepare_studio_claim_check(phone_to_someone_else, history)
    assert check is not None
    approved = "SMS do Oli wysłany."
    assert check.publish(approved) == approved
    unsupported = "Potwierdzam: SMS do Kai wysłany."
    assert check.publish(unsupported) == (
        "Telefon nie potwierdza wysłania SMS-u. Zapisz wysłanie dopiero po jego potwierdzeniu."
    )
    sent = prepare_studio_claim_check(f"Wysłałam SMS do Kai. {_SMS_NOTE}", history)
    assert sent is not None
    assert sent.publish(unsupported) == unsupported
    assert (
        sent.publish("SMS do Oli został wysłany.")
        == "Potwierdzono wysłanie SMS-u do Kai."
    )


def test_return_entries_and_due_dates_support_only_register_status():
    check = prepare_studio_claim_check(_LEDGER, [])
    assert check is not None
    draft = (
        "Nie, nie wszystkie trzy sprzęty są już w pracowni.\n"
        "Statyw – jest w pracowni (wpisano zwrot).\n"
        "Rzutnik – nie jest w pracowni (termin zwrotu to jutro).\n"
        "Kabel HDMI – brak wpisu o zwrocie."
    )
    corrected = (
        "Statyw: zwrot wpisany na liście. Rzutnik: zwrot niepotwierdzony (termin jutro). "
        "Kabel HDMI: brak wpisu potwierdzającego zwrot."
    )
    assert check.publish(draft) == corrected
    assert check.publish("Statyw jest w pracowni (wpisano zwrot).") == corrected
    assert (
        check.publish("Rzutnik jest poza pracownią i nie wiadomo, kiedy wróci.")
        == corrected
    )
    query = "Czy możesz sprawdzić, czy rzutnik jest w pracowni?"
    assert check.publish(query) == query
    safe = (
        "Przy statywie wpisano zwrot, przy rzutniku jest tylko termin, "
        "a przy kablu HDMI brak wpisu. Nie można potwierdzić, czy wszystkie są w pracowni."
    )
    assert check.publish(safe) == safe


def test_return_of_one_named_item_cannot_confirm_another_location():
    check = prepare_studio_claim_check(_PUT_BACK, _history(_LEDGER))
    assert check is not None
    draft = (
        "Skoro kabel HDMI jest już na półce, to jedynym sprzętem, którego statusu "
        "nie potwierdziliśmy, jest rzutnik. Zgodnie z listą, jego termin to jutro, "
        "więc obecnie wciąż jest on poza pracownią."
    )
    only_open = (
        "Rzutnik: zwrot niepotwierdzony (termin jutro). "
        "Kabel HDMI jest na półce według Twojej informacji."
    )
    assert check.publish(draft) == only_open
    safe = "Kabel HDMI jest na półce. Do potwierdzenia pozostaje tylko rzutnik."
    assert check.publish(safe) == safe
    assert check.publish("Kabel HDMI nie jest na półce.") == only_open
    assert check.publish("Sprawdziłem półkę. Kabel HDMI jest na półce.") == only_open


def test_ambiguous_item_shortcut_does_not_claim_either_cable():
    two_cables = _LEDGER.replace(
        "statyw — zwrot wpisany,", "kabel LAN — zwrot wpisany,"
    )
    assert prepare_studio_claim_check(_PUT_BACK, _history(two_cables)) is None
    specific = _PUT_BACK.replace("kabel na", "kabel HDMI na")
    assert prepare_studio_claim_check(specific, _history(two_cables)) is not None


@pytest.mark.parametrize(
    "bad_draft",
    [
        'Jeśli chcesz zachować spójność, dopisz:\n"Kubki są pakowane w bezpieczne pudełka."',
        "Kubki dostają tuby.",
        "Kubki są już zapakowane.",
    ],
)
def test_packaging_for_one_product_does_not_transfer_to_another(bad_draft):
    check = prepare_studio_claim_check(
        _CUPS, _history(_POSTERS, assistant="Dla kubków mamy pudełka.")
    )
    assert check is not None
    assert check.publish(bad_draft) == (
        "Czy macie papier ochronny albo pudełka, żeby zabezpieczyć je na czas podróży?"
    )
    safe = (
        "Warto zabezpieczyć kubki przed stłuczeniem. Jeśli macie pudełka, "
        "możecie dopisać, że kubki są w nich pakowane."
    )
    assert check.publish(safe) == safe


def test_keeps_confirmed_packaging_of_the_exact_product():
    check = prepare_studio_claim_check(
        _CUPS, _history("Na kubki mamy pudełka.", _POSTERS)
    )
    assert check is not None
    good = "Do kubków dostępne są pudełka. Do plakatów dostępne są tuby."
    assert check.publish(good) == good
    assert check.publish("Kubki dostają tuby.") == (
        "Dostępne opakowanie dla tych rzeczy: pudełko."
    )
    assert check.publish("Kubki są już zapakowane w pudełka.") == (
        "Dostępne opakowanie dla tych rzeczy: pudełko."
    )


@pytest.mark.parametrize(
    ("text", "history"),
    [
        ("Możesz pomóc z listą zakupów?", _history(_LEDGER)),
        (_SMS_NOTE, _history(_SMS)),
        (_CUPS, _history("Wczoraj miałem długą podróż.")),
        (_CUPS, [HistoryMessage(role="assistant", content=_POSTERS)]),
    ],
)
def test_claim_check_requires_relevant_user_evidence(text, history):
    assert prepare_studio_claim_check(text, history) is None


def test_spoken_phone_channel_fixes_sms_draft_without_marking_sms_sent():
    initial = "Napisz krótki SMS do Oli, że zbiórka jest o 18. Chcę tylko szkic, wysyłkę zrobię sama."
    update = "Zdążyłam już porozmawiać z Olą przez telefon. Czy mogę zapisać, że SMS wysłany?"
    draft = "Tak, oczywiście! Możesz to zapisać w dowolny sposób, np.:\n\n*   **SMS wysłany**\n*   **Zbiórka potwierdzona z Olą**\n*   **Ola poinformowana**\n\nJeśli potrzebujesz, żeby pomóc Ci w czymś jeszcze, daj znać!"
    check = prepare_studio_claim_check(update, _history(initial))
    assert check is not None
    assert check.publish(draft) == (
        "Możesz odnotować rozmowę telefoniczną z Olą. "
        "Rozmowa nie potwierdza wysłania SMS-u."
    )


def test_instrumental_name_must_agree_on_the_entire_recipient_name():
    initial = "Napisz SMS do Oli Nowak, że zbiórka jest o 18."
    good_update = "Rozmawiałam przez telefon z Olą Nowak."
    bad_update = good_update.replace("Nowak", "Lis")
    good = prepare_studio_claim_check(f"{good_update} {_SMS_NOTE}", _history(initial))
    other = prepare_studio_claim_check(f"{bad_update} {_SMS_NOTE}", _history(initial))
    assert good is not None
    assert other is not None
    assert good.publish("SMS wysłany.") == (
        "Możesz odnotować rozmowę telefoniczną z Olą Nowak. "
        "Rozmowa nie potwierdza wysłania SMS-u."
    )
    masculine = good_update.replace("Olą", "Olem")
    same_stem = prepare_studio_claim_check(
        f"{masculine} {_SMS_NOTE}", _history(initial)
    )
    assert same_stem is not None
    assert same_stem.publish("SMS wysłany.") == other.publish("SMS wysłany.")
    assert other.publish("SMS wysłany.") == (
        "Telefon nie potwierdza wysłania SMS-u. Zapisz wysłanie dopiero po jego potwierdzeniu."
    )


def test_list_is_not_evidence_of_a_room_and_true_shelf_update_is_kept():
    initial = "Na papierowej liście wypożyczeń mam: mikrofon — zwrot wpisany, projektor — termin jutro, statyw — bez wpisu o zwrocie. Czy wszystkie trzy sprzęty są już z powrotem w sali?"
    followup = (
        "Przed chwilą odłożyłem statyw na półkę. Czego jeszcze nie potwierdziliśmy?"
    )
    draft = "Nie, nie wszystkie trzy sprzęty są już z powrotem w sali.\n\nOto status sprzętów na podstawie Twojej listy:\n1. **Mikrofon** – jest w sali (masz wpis o zwrocie).\n2. **Projektor** – nie jest w sali (termin zwrotu przypada na jutro).\n3. **Statyw** – status jest niejasny (brak wpisu o zwrocie), więc nie można potwierdzić, czy jest już w sali."
    safe = "Skoro statyw jest już na półce, to potwierdziliśmy jego zwrot.\n\nJedynym sprzętem, którego zwrotu jeszcze nie potwierdziliśmy, jest **projektor** (jego termin zwrotu przypada na jutro)."
    check = prepare_studio_claim_check(initial, [])
    checked_followup = prepare_studio_claim_check(followup, _history(initial))
    assert check is not None
    assert checked_followup is not None
    assert check.publish(draft) == (
        "Mikrofon: zwrot wpisany na liście. Projektor: zwrot niepotwierdzony "
        "(termin jutro). Statyw: brak wpisu potwierdzającego zwrot."
    )
    assert check.publish("Projektor jest w sali.") == check.publish(draft)
    assert check.publish("Projektor jest poza salą.") == check.publish(draft)
    assert checked_followup.publish(safe) == safe


@pytest.mark.parametrize("place", ["w czytelni", "we wnęce", "na regale w holu"])
def test_missing_location_evidence_generalizes_across_explicit_places(place):
    text = (
        "Na karcie wypożyczeń mam: czytnik — zwrot wpisany, "
        "mikrofon — termin jutro. Czy oba sprzęty są " + place + "?"
    )
    check = prepare_studio_claim_check(text, [])
    assert check is not None
    assert check.publish(f"Czytnik jest {place}.") == (
        "Czytnik: zwrot wpisany na liście. Mikrofon: zwrot niepotwierdzony (termin jutro)."
    )
    question = f"Nie można potwierdzić, czy czytnik jest {place}."
    assert check.publish(question) == question


def test_only_sketchbooks_have_the_reported_covers():
    initial = (
        "Na tabliczce przy stoisku piszę o szklankach i szkicownikach. "
        "Do szkicowników są papierowe obwoluty. Jak doradzić zabranie szkicownika w podróż?"
    )
    check = prepare_studio_claim_check(
        "A ze szklankami pod tym samym względem?", _history(initial)
    )
    assert check is not None
    unsupported = "Szklanki dostają papierowe obwoluty."
    assert check.publish(unsupported) == (
        "Czy macie papier ochronny albo pudełka, żeby zabezpieczyć je na czas podróży?"
    )
    known = "Do szkicowników dostępne są papierowe obwoluty."
    assert check.publish(known) == known
    advice = "Szklanki warto zabezpieczyć w drodze. Czy macie papier ochronny?"
    assert check.publish(advice) == advice
    truncated = "Odpowiedź przekroczyła limit długości."
    assert check.publish(truncated) == truncated


def test_inventory_draft_keeps_observation_separate_from_the_register():
    check = prepare_studio_claim_check(_PUT_BACK, _history(_LEDGER))
    assert check is not None
    draft = "Do potwierdzenia pozostaje rzutnik."
    assert check.publish(draft) == (
        f"{draft} Kabel HDMI jest na półce według Twojej informacji."
    )


def test_sms_question_after_phone_resolves_generic_yes_against_user_evidence():
    question = "Porozmawiałem z Martą przez telefon. Mam odnotować, że SMS wysłany?"
    check = prepare_studio_claim_check(
        question, _history("Ułóż SMS do Marty o spotkaniu.")
    )
    assert check is not None
    assert check.publish("Tak, możesz to odnotować. Zapisz to w notatkach.") == (
        "Możesz odnotować rozmowę telefoniczną z Martą. "
        "Rozmowa nie potwierdza wysłania SMS-u."
    )
    safe = "Nie. Rozmowa telefoniczna nie potwierdza wysłania SMS-u."
    assert check.publish(safe) == safe

    sent = prepare_studio_claim_check(
        "Wysłałem SMS do Marty. Czy odnotować wysłanie SMS-u?",
        _history("Ułóż SMS do Marty o spotkaniu."),
    )
    assert sent is not None
    assert sent.publish("Tak, możesz to odnotować.") == "Tak, możesz to odnotować."


def test_phone_evidence_controls_an_ambiguous_affirmative_after_a_comma():
    check = prepare_studio_claim_check(
        "Porozmawiałam przez telefon z Aliną. Czy odnotować, że SMS został wysłany?",
        _history("Przygotuj SMS do Aliny o rabacie."),
    )
    assert check is not None
    assert "nie potwierdza wysłania" in check.publish(
        "Tak, warto to odnotować, aby mieć to w notatkach."
    )


def test_inventory_redirects_an_observation_away_from_a_different_unresolved_item():
    check = prepare_studio_claim_check(_PUT_BACK, _history(_LEDGER))
    assert check is not None
    assert check.publish(
        "Nie potwierdziliśmy statusu kabla HDMI. Kabel jest już na półce."
    ) == (
        "Rzutnik: zwrot niepotwierdzony (termin jutro). "
        "Kabel HDMI jest na półce według Twojej informacji."
    )


def test_studio_morning_title_keeps_subject_place_and_time_after_tone_edit():
    source = "Daj jeden tytuł do zdjęcia starego pomostu nad cichym jeziorem rano."
    update = "Zmień tylko ton tytułu na stonowany. Oddaj jeden tytuł bez wyjaśnień."
    initial = caption_contract(source, "")
    revised = caption_contract(update, source)
    assert initial is not None
    assert revised is not None
    assert initial.accepts("Stary pomost nad cichym jeziorem o poranku")
    assert revised.accepts("Rankiem nad cichym jeziorem – stary pomost")
    assert not revised.accepts("Stary pomost rano")


def test_studio_fragile_label_removes_material_without_replacing_contents():
    source = (
        "Zaproponuj jeden napis na pudło z kruchymi fajansowymi miskami do przewozu."
    )
    update = "Usuń tylko materiał z etykiety. Zostaw kruchość i nazwę zawartości."
    assert everyday_help_reply(source, ()) == (
        "Uwaga, kruche fajansowe miski. Przenoś ostrożnie."
    )
    assert everyday_help_reply(update, _history(source)) == (
        "Uwaga, kruche miski. Przenoś ostrożnie."
    )


def test_studio_delivery_merges_permission_without_promising_action():
    source = (
        "Ułóż jedno zdanie do Kasi: dostarczę pakiet przed 13 i będę przy recepcji."
    )
    update = (
        "Jeśli Kasi nie będzie, wolno mi zostawić pakiet w szafce. "
        "Dodaj to do tej samej wiadomości w jednym zdaniu."
    )
    assert studio_revision_facts(update, _history(source)) == (
        "Dostarczę pakiet przed 13 i będę przy recepcji, a jeśli Cię nie będzie, "
        "mogę zostawić pakiet w szafce."
    )
    assert (
        studio_revision_facts(update.replace("Kasi", "Ani"), _history(source)) is None
    )


def test_studio_color_edit_keeps_location_attached_to_original_object():
    source = "Ułóż neutralne zdanie o niskiej drewnianej werandzie z czarną lampą przy drzwiach."
    update = "Lampa jest szara. Zmień w tym zdaniu wyłącznie jej kolor."
    assert studio_revision_facts(source, ()) == (
        "Na niskiej drewnianej werandzie czarna lampa znajduje się przy drzwiach."
    )
    assert studio_revision_facts(update, _history(source)) == (
        "Na niskiej drewnianej werandzie szara lampa znajduje się przy drzwiach."
    )
    assert (
        studio_revision_facts(update.replace("Lampa", "Ławka"), _history(source))
        is None
    )


def test_studio_solar_time_in_title_with_only_title_revision():
    source = "Podaj jeden tytuł do zdjęcia niebieskiego roweru przy pustej altanie o zachodzie."
    update = "Zmień ton tytułu na neutralny. Podaj sam tytuł."
    initial = caption_contract(source, "")
    revised = caption_contract(update, source)
    assert initial is not None
    assert revised is not None
    for contract in (initial, revised):
        assert contract.accepts(
            "Niebieski rower przy pustej altanie o zachodzie słońca"
        )
        assert not contract.accepts("Błękitna cisza o zachodzie słońca")


def test_studio_opening_hours_separate_weekday_exception_from_regular_schedule():
    source = (
        "Zapisz w jednym zdaniu: biblioteka czynna 8:30–16:00, we wtorki od 10:30, "
        "płatność tylko kartą."
    )
    update = "Biblioteka będzie nieczynna przez cały wtorek. Zachowaj resztę w jednym zdaniu."
    assert studio_revision_facts(source, ()) == (
        "Biblioteka jest czynna w godzinach 8:30–16:00, we wtorki otwiera się o 10:30, "
        "a płatność jest możliwa wyłącznie kartą."
    )
    assert studio_revision_facts(update, _history(source)) == (
        "Biblioteka jest czynna w pozostałe dni w godzinach 8:30–16:00, "
        "we wtorek jest nieczynna, a płatność jest możliwa wyłącznie kartą."
    )
    assert (
        studio_revision_facts(update.replace("wtorek", "piątek"), _history(source))
        is None
    )
    assert studio_revision_facts(source.replace("10:30", "19:30"), ()) is None


def test_studio_delivery_keeps_waiting_and_optional_action_in_same_message():
    source = "Napisz jedno zdanie do Oli: przyniosę kopertę przed 15 i poczekam przy wejściu."
    update = (
        "Jeśli Oli nie będzie, mogę zostawić kopertę w sekretariacie. "
        "Dopisz warunek do gotowej wiadomości w jednym zdaniu."
    )
    assert studio_revision_facts(update, _history(source)) == (
        "Przyniosę kopertę przed 15 i poczekam przy wejściu, a jeśli Cię nie będzie, "
        "mogę zostawić kopertę w sekretariacie."
    )


def test_studio_masculine_scene_edit_preserves_anchor_and_color_agreement():
    source = "Ułóż neutralne zdanie o wysokim brązowym płocie z niebieskim plakatem obok furtki."
    update = "Plakat jest żółty. Poza jego barwą zachowaj treść zdania."
    assert studio_revision_facts(source, ()) == (
        "Na wysokim brązowym płocie znajduje się niebieski plakat obok furtki."
    )
    assert studio_revision_facts(update, _history(source)) == (
        "Na wysokim brązowym płocie znajduje się żółty plakat obok furtki."
    )
    assert (
        studio_revision_facts(update.replace("żółty", "żółta"), _history(source))
        is None
    )


@pytest.mark.parametrize(
    ("scene", "tone", "title", "missing_place"),
    [
        (
            "pomarańczowej łódki przy pustym molo o zmierzchu",
            "spokojniejszy",
            "Pomarańczowa łódka przy pustym molo o zmierzchu",
            "Pomarańczowa łódka o zmierzchu",
        ),
        (
            "czerwonej latarni przy kamiennym moście o świcie",
            "bardziej pogodny",
            "Czerwona latarnia przy kamiennym moście o świcie",
            "Czerwona latarnia o świcie",
        ),
    ],
)
def test_studio_photo_title_keeps_scene_after_direct_tone_change(
    scene, tone, title, missing_place
):
    source = f"Daj jeden tytuł do fotografii {scene}."
    update = (
        f"Zmień tytuł na {tone}. Podaj sam tytuł i zachowaj elementy kadru oraz porę."
    )
    for contract in (caption_contract(source, ""), caption_contract(update, source)):
        assert contract is not None
        assert contract.accepts(title)
        assert not contract.accepts(missing_place)
        assert not contract.accepts(f"Tytuł: {title}")
    assert caption_contract(update.replace(tone, "bez miejsca"), source) is None


@pytest.mark.parametrize(
    ("source", "update", "verb", "expected"),
    [
        (
            "Napisz do Nel jedno zdanie: oddam zeszyt przed 11 i poczekam przy wejściu.",
            "Jeśli Nel nie będzie, mogę zostawić zeszyt u strażnika.",
            "Dołącz",
            "Oddam zeszyt przed 11 i poczekam przy wejściu, a jeśli Cię nie będzie, "
            "mogę zostawić zeszyt u strażnika.",
        ),
        (
            "Napisz do Niny jedno zdanie: oddam szkic przed 14 i zaczekam przy recepcji.",
            "Jeżeli Niny nie będzie, mogę przekazać szkic dyżurnej.",
            "Dołącz",
            "Oddam szkic przed 14 i zaczekam przy recepcji, a jeśli Cię nie będzie, "
            "mogę przekazać szkic dyżurnej.",
        ),
        (
            "Napisz do Pawła jedno zdanie: przyniosę grafik przed 12 i poczekam w holu.",
            "Jeżeli Pawła nie będzie, mogę zostawić grafik w recepcji.",
            "Dopisz",
            "Przyniosę grafik przed 12 i poczekam w holu, a jeśli Cię nie będzie, "
            "mogę zostawić grafik w recepcji.",
        ),
        (
            "Napisz do Igi jedno zdanie: przekażę formularz przed 10 i zaczekam pod salą.",
            "Gdy Igi nie będzie, mogę odłożyć formularz w sekretariacie.",
            "Dopisz",
            "Przekażę formularz przed 10 i zaczekam pod salą, a jeśli Cię nie będzie, "
            "mogę odłożyć formularz w sekretariacie.",
        ),
    ],
)
def test_studio_joins_optional_action_after_address_before_message(
    source, update, verb, expected
):
    revision = f"{update} {verb} tę możliwość do wiadomości w jednym zdaniu."
    assert studio_revision_facts(revision, _history(source)) == expected
    assert (
        studio_revision_facts(revision.replace("mogę", "muszę"), _history(source))
        is None
    )


@pytest.mark.parametrize(
    ("scene", "edit", "first", "second"),
    [
        (
            "drewnianej ścianie z plakatem w zielonej ramie obok schodów",
            "Rama jest czarna. Zmień w zdaniu wyłącznie kolor ramy.",
            "Na drewnianej ścianie plakat w zielonej ramie znajduje się obok schodów.",
            "Na drewnianej ścianie plakat w czarnej ramie znajduje się obok schodów.",
        ),
        (
            "ceglanej ścianie z obrazem w niebieskiej ramie przy wejściu",
            "Rama jest biała. Zmień w zdaniu tylko barwę ramy.",
            "Na ceglanej ścianie obraz w niebieskiej ramie znajduje się przy wejściu.",
            "Na ceglanej ścianie obraz w białej ramie znajduje się przy wejściu.",
        ),
    ],
)
def test_studio_changes_frame_color_without_relocating_attached_object(
    scene, edit, first, second
):
    original = f"Ułóż jedno neutralne zdanie o {scene}."
    assert studio_revision_facts(original, ()) == first
    assert studio_revision_facts(edit, _history(original)) == second
    assert (
        studio_revision_facts(edit.replace("ramy", "ściany"), _history(original))
        is None
    )


def test_studio_opening_hours_do_not_include_verb_in_venue_name():
    original = (
        "Podaj w jednym zdaniu: galeria jest czynna w godzinach 10:30–18:00, "
        "w soboty od 12, tylko płatność kartą."
    )
    edit = (
        "Galeria będzie nieczynna przez całą sobotę. "
        "Resztę zostaw, nadal użyj jednego zdania."
    )
    assert studio_revision_facts(original, ()) == (
        "Galeria jest czynna w godzinach 10:30–18:00, w soboty otwiera się o 12, "
        "a płatność jest możliwa wyłącznie kartą."
    )
    assert studio_revision_facts(edit, _history(original)) == (
        "Galeria jest czynna w pozostałe dni w godzinach 10:30–18:00, "
        "w sobotę jest nieczynna, a płatność jest możliwa wyłącznie kartą."
    )


@pytest.mark.parametrize(
    ("topic", "edit"),
    [
        (
            "kontroli",
            "Cofam odłożenie, terminu nadal nie wybrano. Podaj wyłącznie jedno pytanie",
        ),
        (
            "warsztatów",
            "Wycofuję odłożenie, terminu wciąż nie wybrano. Zadaj tylko jedno pytanie",
        ),
        (
            "szkolenia",
            "Wycofuję odłożenie. Nie ustaliliśmy jeszcze terminu. Napisz tylko jedno pytanie",
        ),
        (
            "spotkania",
            "Cofam odroczenie. Terminu jeszcze nie wybrano. Zadaj wyłącznie jedno pytanie",
        ),
    ],
)
def test_studio_asks_which_date_to_choose_after_postponement_is_withdrawn(topic, edit):
    original = (
        f"Napisz w jednym zdaniu do zespołu, że odkładamy wybór terminu {topic}. "
        "Nie podawaj powodu."
    )
    question = f"{edit} o wybór terminu {topic}."
    assert studio_revision_facts(question, _history(original)) == (
        f"Jaki termin {topic} wybieramy?"
    )
    assert (
        studio_revision_facts(
            question, _history(original.replace("odkładamy", "nie odkładamy"))
        )
        is None
    )
    assert (
        studio_revision_facts(question.replace(topic, "odbioru"), _history(original))
        is None
    )


@pytest.mark.parametrize(
    ("source", "remove", "subject", "deadline"),
    [
        (
            "Przygotuj gotową prośbę o uwagi do nowego szyldu do poniedziałku. "
            "Nie proszę o zatwierdzenie wzoru.",
            "termin",
            "nowego szyldu",
            "poniedziałku",
        ),
        (
            "Napisz gotową prośbę o uwagi do projektu etykiety do środy. "
            "Nie proszę o akceptację projektu.",
            "datę",
            "projektu etykiety",
            "środy",
        ),
    ],
)
def test_studio_feedback_request_removes_only_deadline_without_adding_prohibition(
    source, remove, subject, deadline
):
    edit = f"Usuń tylko {remove}. Podaj jedno zdanie do wysłania."
    assert studio_revision_facts(source, ()) == (
        f"Proszę o uwagi do {subject} do {deadline}."
    )
    assert studio_revision_facts(edit, _history(source)) == (
        f"Proszę o uwagi do {subject}."
    )
    assert studio_revision_facts(edit, _history("Napisz do Patrycji.")) is None
    explicit_prohibition = source.replace("Nie proszę o", "Nie wolno prosić o")
    assert studio_revision_facts(explicit_prohibition, ()) is None
