"""Serwis do tłumaczenia treści za pomocą aktywnego modelu LLM."""

from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Dict, Optional, TypedDict

import httpx

from venom_core.config import SETTINGS
from venom_core.infrastructure.traffic_control import TrafficControlledHttpClient
from venom_core.services.llm_runtime_selection import get_active_llm_runtime
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)


_LANG_LABELS = {
    "pl": "Polish",
    "en": "English",
    "de": "German",
}


class TranslationService:
    """Lekki serwis tłumaczeń używający aktywnego runtime."""

    class _CacheEntry(TypedDict):
        value: str
        timestamp: float

    def __init__(self, cache_ttl_seconds: int = 86400, max_concurrency: int = 3):
        self._cache: Dict[str, TranslationService._CacheEntry] = {}
        self._cache_ttl_seconds = float(cache_ttl_seconds)
        self._semaphore = asyncio.Semaphore(max_concurrency)

    def _build_cache_key(
        self, text: str, source_lang: Optional[str], target_lang: str, model: str
    ) -> str:
        payload = f"{source_lang or 'auto'}::{target_lang}::{model}::{text}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _resolve_chat_endpoint(self) -> str:
        runtime = get_active_llm_runtime()
        if runtime.service_type == "openai":
            return SETTINGS.OPENAI_CHAT_COMPLETIONS_ENDPOINT
        endpoint = (SETTINGS.LLM_LOCAL_ENDPOINT or "").rstrip("/")
        if not endpoint:
            raise RuntimeError("Brak skonfigurowanego endpointu LLM do tłumaczeń.")
        if endpoint.endswith("/chat/completions"):
            return endpoint
        if endpoint.endswith("/v1"):
            return f"{endpoint}/chat/completions"
        return f"{endpoint}/v1/chat/completions"

    def _resolve_headers(self, runtime=None) -> Dict[str, str]:
        runtime = runtime or get_active_llm_runtime()
        service_type = runtime.service_type
        if service_type == "openai" and SETTINGS.OPENAI_API_KEY:
            return {"Authorization": f"Bearer {SETTINGS.OPENAI_API_KEY}"}
        if service_type == "local" and SETTINGS.LLM_LOCAL_API_KEY:
            return {"Authorization": f"Bearer {SETTINGS.LLM_LOCAL_API_KEY}"}
        return {}

    @staticmethod
    def _normalize_target_lang(target_lang: str) -> str:
        normalized = target_lang.lower()
        if normalized not in _LANG_LABELS:
            raise ValueError(f"Nieobsługiwany język docelowy: {normalized}")
        return normalized

    @staticmethod
    def _resolve_model_name() -> str:
        runtime = get_active_llm_runtime()
        model_name = getattr(runtime, "model_name", "") or ""
        if not model_name:
            raise RuntimeError("Brak ustawionego modelu do tłumaczeń.")
        return model_name

    def _get_cached_value(self, *, cache_key: str, now: float) -> str | None:
        cached = self._cache.get(cache_key)
        if not cached:
            return None
        if now - cached["timestamp"] >= self._cache_ttl_seconds:
            return None
        return cached["value"]

    @staticmethod
    def _build_translation_payload(
        *, text: str, source_lang: Optional[str], target_lang: str, model_name: str
    ) -> dict[str, object]:
        system_prompt = (
            "You are a precise translation assistant. "
            "Translate the user text to the target language. "
            "Preserve names, URLs, formatting, and technical terms. "
            "Return only the translated text without extra commentary."
        )
        source_hint = _LANG_LABELS.get(source_lang or "", "the source language")
        target_label = _LANG_LABELS[target_lang]
        user_prompt = f"Translate from {source_hint} to {target_label}. Text:\n{text}"
        messages = [{"role": "system", "content": system_prompt}]
        if source_lang == "en" and target_lang == "pl":
            # Show how to keep a project name while translating the rest of its title.
            messages.extend(
                [
                    {
                        "role": "user",
                        "content": (
                            "Translate from English to Polish. Text:\n"
                            "DriveNet: Benchmarking General Intelligence for Mobile Robots"
                        ),
                    },
                    {
                        "role": "assistant",
                        "content": (
                            "DriveNet: Ocena ogólnej inteligencji robotów mobilnych"
                        ),
                    },
                ]
            )
        messages.append({"role": "user", "content": user_prompt})
        return {"model": model_name, "messages": messages, "temperature": 0.2}

    @staticmethod
    def _extract_message_content(data: dict[str, object], fallback_text: str) -> str:
        choices = data.get("choices", [])
        if not isinstance(choices, list) or not choices:
            return fallback_text
        first_choice = choices[0]
        if not isinstance(first_choice, dict):
            return fallback_text
        message = first_choice.get("message", {})
        if not isinstance(message, dict):
            return fallback_text
        content = message.get("content", "")
        if not isinstance(content, str):
            return fallback_text
        return content.strip() or fallback_text

    async def translate_text(
        self,
        text: str,
        target_lang: str,
        source_lang: Optional[str] = None,
        use_cache: bool = True,
        allow_fallback: bool = True,
        *,
        request_timeout: float | None = None,
    ) -> str:
        if not text:
            return text
        target_lang = self._normalize_target_lang(target_lang)

        try:
            model_name = self._resolve_model_name()
            cache_key = self._build_cache_key(
                text, source_lang, target_lang, model_name
            )
            now = time.time()
            if use_cache:
                cached_value = self._get_cached_value(cache_key=cache_key, now=now)
                if cached_value is not None:
                    return cached_value

            runtime = get_active_llm_runtime()
            chat_endpoint = self._resolve_chat_endpoint()
            headers = self._resolve_headers(runtime)
            payload = self._build_translation_payload(
                text=text,
                source_lang=source_lang,
                target_lang=target_lang,
                model_name=model_name,
            )

            provider = (
                getattr(runtime, "provider", None)
                or getattr(runtime, "service_type", None)
                or "llm"
            )
            if provider == "ollama":
                payload["reasoning_effort"] = "none"

            async with self._semaphore:
                async with TrafficControlledHttpClient(
                    provider=provider,
                    timeout=(
                        SETTINGS.OPENAI_API_TIMEOUT
                        if request_timeout is None
                        else min(SETTINGS.OPENAI_API_TIMEOUT, request_timeout)
                    ),
                ) as client:
                    response = await client.apost(
                        chat_endpoint, headers=headers, json=payload
                    )
                    data = response.json()
                if not isinstance(data, dict):
                    data = {}
                result = self._extract_message_content(data=data, fallback_text=text)
                if use_cache:
                    self._cache[cache_key] = {"value": result, "timestamp": now}
                return result
        except httpx.HTTPError as exc:
            logger.warning(f"Tłumaczenie HTTP nie powiodło się: {exc}")
            if allow_fallback:
                return text
            raise
        except Exception as exc:
            logger.warning(f"Tłumaczenie nie powiodło się: {exc}")
            if allow_fallback:
                return text
            raise


translation_service = TranslationService()
