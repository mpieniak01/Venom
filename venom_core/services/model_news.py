"""Preparation and localization of entries from model news feeds."""

import asyncio

from venom_core.config import SETTINGS
from venom_core.services.translation_service import TranslationService
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)


def _trim_papers_summaries(items: list[dict], item_type: str) -> None:
    if item_type != "papers" or not items:
        return
    max_summary_chars = SETTINGS.NEWS_SUMMARY_MAX_CHARS
    for item in items:
        summary = item.get("summary")
        if summary and len(summary) > max_summary_chars:
            trimmed = summary[:max_summary_chars].rstrip()
            item["summary"] = f"{trimmed}..."


async def _translate_news_field(
    translator: TranslationService, text: str, target_lang: str, timeout_per_call: float
) -> str:
    if not text:
        return text
    try:
        return await asyncio.wait_for(
            translator.translate_text(
                text,
                target_lang=target_lang,
                source_lang="en",
                allow_fallback=True,
                request_timeout=timeout_per_call,
            ),
            # Bound queue wait as well as inference when refreshes overlap.
            timeout=2 * timeout_per_call,
        )
    except Exception:
        return text


async def _translate_news_item(
    translator: TranslationService,
    item: dict,
    target_lang: str,
    timeout_per_call: float,
) -> dict:
    title = item.get("title") or ""
    summary = item.get("summary") or ""
    translated_title, translated_summary = await asyncio.gather(
        _translate_news_field(translator, title, target_lang, timeout_per_call),
        _translate_news_field(translator, summary, target_lang, timeout_per_call),
    )
    translated_item = dict(item)
    translated_item["title"] = translated_title
    translated_item["summary"] = translated_summary
    return translated_item


async def prepare_model_news(
    items: list[dict],
    target_lang: str,
    item_type: str,
    translator: TranslationService | None,
) -> tuple[list[dict], str | None]:
    """Prepare papers and translate news using the budget for the feed kind."""
    _trim_papers_summaries(items, item_type)
    if target_lang == "en" or not items:
        return items, None

    if translator is None:
        return items, "translator_unavailable"

    try:
        timeout_per_call = max(
            SETTINGS.TRANSLATION_TIMEOUT_PAPERS
            if item_type == "papers"
            else SETTINGS.TRANSLATION_TIMEOUT_NEWS,
            0.5,
        )
        translated_items = await asyncio.gather(
            *(
                _translate_news_item(translator, item, target_lang, timeout_per_call)
                for item in items
            )
        )
        return translated_items, None
    except Exception as exc:
        logger.warning(f"Nie udało się przetłumaczyć newsów: {exc}")
        return items, str(exc)
