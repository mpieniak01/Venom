"""Localized acknowledgements for local chat preference commands."""

MESSAGES = {
    "local_only": {
        "pl": "Preferencje można zapisywać z lokalnego czatu w Venomie.",
        "en": "You can save preferences from your local Venom chat.",
        "de": "Du kannst Einstellungen im lokalen Venom-Chat speichern.",
    },
    "disabled": {
        "pl": "Zapamiętywanie z rozmowy jest wyłączone w ustawieniach Osobowości.",
        "en": "Remembering from chat is disabled in Personality settings.",
        "de": "Das Speichern aus dem Chat ist in den Persönlichkeitseinstellungen deaktiviert.",
    },
    "no_proposal": {
        "pl": "W tej rozmowie nie ma propozycji do potwierdzenia.",
        "en": "There is no proposal to confirm in this conversation.",
        "de": "In diesem Gespräch gibt es keinen Vorschlag zum Bestätigen.",
    },
    "cancelled": {
        "pl": "Anulowałem propozycję zapisu.",
        "en": "I cancelled the proposal.",
        "de": "Ich habe den Vorschlag abgebrochen.",
    },
    "conflict": {
        "pl": "Preferencja zmieniła się od czasu propozycji. Poproś o zapis ponownie.",
        "en": "The preference changed after the proposal. Ask to save it again.",
        "de": "Die Einstellung wurde nach dem Vorschlag geändert. Bitte erneut um das Speichern.",
    },
    "explicit": {
        "pl": "Aby zapisać tę preferencję, zacznij poleceniem „Zapamiętaj”.",
        "en": "To save this preference, start with the command “Zapamiętaj”.",
        "de": "Beginne mit „Zapamiętaj“, um diese Einstellung zu speichern.",
    },
    "confirm": {
        "pl": "Czy zapisać tę preferencję? Napisz „Potwierdź zapis preferencji” lub „Anuluj zapis preferencji”.",
        "en": "Save this preference? Enter “Potwierdź zapis preferencji” to confirm or “Anuluj zapis preferencji” to cancel.",
        "de": "Diese Einstellung speichern? Gib zum Bestätigen „Potwierdź zapis preferencji“ oder zum Abbrechen „Anuluj zapis preferencji“ ein.",
    },
    "failed": {
        "pl": "Nie udało się zapisać preferencji.",
        "en": "I couldn't save the preference.",
        "de": "Ich konnte die Einstellung nicht speichern.",
    },
    "saved": {
        "pl": "Zapisałem preferencję.",
        "en": "I saved the preference.",
        "de": "Ich habe die Einstellung gespeichert.",
    },
}


def preference_message(key: str, language: str) -> str:
    locale = language.split(",", 1)[0].split(";", 1)[0].split("-", 1)[0].strip().lower()
    messages = MESSAGES[key]
    return messages.get(locale, messages["pl"])
