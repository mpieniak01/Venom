"""Bootstrap helpers for optional agent/service stacks."""

from typing import Any


def initialize_calendar_skill(*, settings: Any, logger: Any) -> Any:
    """Initialize Google Calendar skill or return None when unavailable."""
    if not settings.ENABLE_GOOGLE_CALENDAR:
        logger.info("GoogleCalendarSkill wyłączony w konfiguracji")
        return None

    try:
        from venom_core.execution.skills.google_calendar_skill import (
            GoogleCalendarSkill,
        )

        calendar_skill = GoogleCalendarSkill()
        if calendar_skill.credentials_available:
            logger.info("GoogleCalendarSkill zainicjalizowany dla API")
        else:
            logger.info(
                "GoogleCalendarSkill zainicjalizowany bez credentials - "
                "graceful degradation"
            )
        return calendar_skill
    except Exception as exc:
        logger.warning(f"Nie udało się zainicjalizować GoogleCalendarSkill: {exc}")
        return None
