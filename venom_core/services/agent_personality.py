"""One host-owned profile for conversational style and simple greetings."""

from dataclasses import dataclass
from typing import cast
from unicodedata import normalize

from venom_core.config import (
    SETTINGS,
    PersonalityLanguage,
    PersonalityPresence,
    PersonalityStyle,
)
from venom_core.services.config_manager import config_manager

_LANGUAGES = {"pl": "Polish", "en": "English", "de": "German"}
_GREETINGS = {
    "dzień dobry": "pl",
    "dzien dobry": "pl",
    "cześć": "pl",
    "czesc": "pl",
    "hello": "en",
    "hi": "en",
    "good morning": "en",
    "guten tag": "de",
    "guten morgen": "de",
    "hallo": "de",
}
_REPLIES = {
    "pl": ("Cześć! W czym mogę pomóc?", "Dzień dobry. W czym mogę pomóc?"),
    "en": ("Hi! How can I help?", "Hello. How can I help?"),
    "de": ("Hallo! Wie kann ich helfen?", "Guten Tag. Wie kann ich helfen?"),
}


@dataclass(frozen=True)
class AgentPersonality:
    style: PersonalityStyle
    language: PersonalityLanguage
    presence: PersonalityPresence

    @property
    def revision(self) -> str:
        return f"1:{self.style}:{self.language}:{self.presence}"

    def reacts_to_presence(self) -> bool:
        return self.style != "off" and self.presence != "off"

    def presence_greeting(self) -> tuple[str, str] | None:
        if not self.reacts_to_presence() or self.presence != "face_and_voice":
            return None
        language = "pl" if self.language == "auto" else self.language
        return language, self._reply(language)

    def instructions(self) -> str:
        if self.style == "off":
            return ""
        tone = (
            "friendly and concise"
            if self.style == "friendly"
            else "professional and concise"
        )
        language = _LANGUAGES.get(self.language, "the user's language")
        return (
            f"By default, respond in {language} and use a {tone} tone. "
            "Follow the user's explicit instructions on language, format and level of detail."
        )

    def greeting(
        self, content: str, *, output_language: str | None = None
    ) -> str | None:
        if self.style == "off" or len(content) > 80:
            return None
        text = (
            " ".join(normalize("NFC", content).casefold().split()).rstrip(".!").rstrip()
        )
        language = _GREETINGS.get(text)
        if language is None:
            return None
        selected = language if self.language == "auto" else self.language
        if output_language is not None and output_language in _REPLIES:
            selected = output_language
        return self._reply(selected)

    def _reply(self, language: str) -> str:
        return _REPLIES[language][1 if self.style == "professional" else 0]


def current_personality() -> AgentPersonality:
    saved_language = config_manager.operator_preferences()["AGENT_PERSONALITY_LANGUAGE"]
    language = (
        cast(PersonalityLanguage, saved_language)
        if saved_language in (*_LANGUAGES, "auto")
        else SETTINGS.AGENT_PERSONALITY_LANGUAGE
    )
    return AgentPersonality(
        SETTINGS.AGENT_PERSONALITY_STYLE,
        language,
        SETTINGS.AGENT_PERSONALITY_PRESENCE,
    )


def with_personality(system_prompt: str) -> str:
    return "\n\n".join(
        filter(None, (system_prompt, current_personality().instructions()))
    )
