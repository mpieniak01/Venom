"""Moduł: embedding_service - Serwis do generowania embeddingów tekstowych."""

import gc
import hashlib
import os
from contextlib import contextmanager
from functools import lru_cache
from threading import RLock
from time import monotonic
from typing import Any, List, Optional

from venom_core.config import SETTINGS
from venom_core.services.model_resources import model_operation, register_model_resource
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)
LOCAL_EMBEDDING_DIMENSION = 384
DEFAULT_LOCAL_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
_KNOWN_LOCAL_EMBEDDING_DIMS = {
    "sentence-transformers/all-MiniLM-L6-v2": 384,
    "intfloat/multilingual-e5-base": 768,
}


def configured_embedding_service_type() -> str:
    if SETTINGS.FORCE_LOCAL_MODEL or SETTINGS.AI_MODE == "LOCAL":
        return "local"
    return SETTINGS.LLM_SERVICE_TYPE


class EmbeddingService:
    """
    Serwis do generowania embeddingów tekstowych.
    Obsługuje tryb lokalny (sentence-transformers) oraz OpenAI API.
    """

    def __init__(self, service_type: Optional[str] = None, *, idle_seconds: int = 0):
        """
        Inicjalizacja serwisu embeddingów.

        Args:
            service_type: Typ serwisu ("local" lub "openai"). Domyślnie z SETTINGS.
            idle_seconds: Czas bezczynności lokalnego modelu. Zero wyłącza limit.
        """
        self.service_type = (
            configured_embedding_service_type()
            if service_type is None
            else service_type or SETTINGS.LLM_SERVICE_TYPE
        )
        self._model_load_lock = RLock()
        self._idle_seconds = idle_seconds if self.service_type == "local" else 0
        self._last_use: float | None = None
        self._model: Optional[Any] = None
        register_model_resource(self, "embeddings", "release_model_resource")
        self._client: Optional[Any] = None
        self._local_fallback_mode = False
        self._local_model_name = (
            os.getenv("EMBEDDING_MODEL")
            or getattr(SETTINGS, "EMBEDDING_MODEL", "")
            or SETTINGS.INTENT_EMBED_MODEL_NAME
            or DEFAULT_LOCAL_EMBEDDING_MODEL
        ).strip()
        if not self._local_model_name:
            self._local_model_name = DEFAULT_LOCAL_EMBEDDING_MODEL
        logger.info(f"EmbeddingService inicjalizowany z typem: {self.service_type}")
        # Zachowaj kompatybilność z testami: expose cached getter z cache_info/cache_clear.
        self._get_embedding_cached = lru_cache(maxsize=1000)(
            self._get_embedding_impl_wrapper
        )

    @contextmanager
    def _record_activity(self):
        if not self._idle_seconds:
            yield
            return
        with self._model_load_lock:
            try:
                yield
            finally:
                if self._model is not None:
                    self._last_use = monotonic()

    def release_if_idle(self) -> bool:
        if not self._idle_seconds or not self._model_load_lock.acquire(blocking=False):
            return False
        try:
            if (
                self._last_use is None
                or monotonic() - self._last_use < self._idle_seconds
            ):
                return False
            self.release_model_resource()
        finally:
            self._model_load_lock.release()
        # Zbierz cykle obiektu modelu. Wagi mogą trafić do cache alokatora CUDA.
        gc.collect()
        logger.info("Studio: zwolniono model embeddingów po bezczynności")
        return True

    def release_model_resource(self) -> bool:
        with self._model_load_lock:
            self._model = None
            self._last_use = None
            self._get_embedding_cached.cache_clear()
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:
                    logger.exception("Failed to close embedding client")
                    return False
                self._client = None
            return True

    @model_operation
    def _ensure_model_loaded(self) -> None:
        """Share one first-use initialization between concurrent callers."""
        with self._model_load_lock:
            self._load_model()

    def _load_model(self) -> None:
        """Lazy loading modelu embeddingów; caller holds the owner lock."""
        if self._model is not None or self._client is not None:
            return

        if self.service_type == "local":
            try:
                from sentence_transformers import SentenceTransformer

                model_name = self._local_model_name
                logger.info(f"Ładowanie lokalnego modelu embeddingów: {model_name}")
                self._model = SentenceTransformer(model_name)
                logger.info("Model embeddingów załadowany pomyślnie")
            except ImportError:
                logger.error(
                    "sentence-transformers nie jest zainstalowany. Zainstaluj: pip install sentence-transformers"
                )
                raise
            except Exception as exc:
                logger.warning(
                    "Nie udało się załadować lokalnego modelu embeddingów (%s). "
                    "Przechodzę na fallback deterministyczny 384-dim.",
                    exc,
                )
                self._local_fallback_mode = True
        elif self.service_type == "openai":
            try:
                from openai import OpenAI

                if not SETTINGS.OPENAI_API_KEY:
                    raise ValueError(
                        "OPENAI_API_KEY jest wymagany dla service_type='openai'"
                    )

                logger.info("Inicjalizacja klienta OpenAI do embeddingów")
                self._client = OpenAI(api_key=SETTINGS.OPENAI_API_KEY)
                logger.info("Klient OpenAI zainicjalizowany pomyślnie")
            except ImportError:
                logger.error(
                    "openai nie jest zainstalowany. Zainstaluj: pip install openai"
                )
                raise
        else:
            raise ValueError(
                f"Nieznany typ serwisu embeddingów: {self.service_type}. Dostępne: local, openai"
            )

    @model_operation
    def _get_embedding_impl(self, text: str) -> List[float]:
        """
        Wewnętrzna implementacja generowania embeddingu (bez cache).

        Args:
            text: Tekst do zakodowania

        Returns:
            Lista floatów reprezentująca embedding
        """
        self._ensure_model_loaded()

        if self.service_type == "local":
            if self._local_fallback_mode:
                return self._generate_fallback_embedding(text)
            if self._model is None:
                raise RuntimeError("Model embeddingów nie został załadowany")
            embedding = self._model.encode(text, convert_to_numpy=True)
            return embedding.tolist()
        elif self.service_type == "openai":
            if self._client is None:
                raise RuntimeError("Klient OpenAI nie został zainicjalizowany")
            response = self._client.embeddings.create(
                model="text-embedding-3-small", input=text
            )
            return response.data[0].embedding
        else:  # pragma: no cover - nieobsługiwane typy
            raise ValueError(f"Nieobsługiwany typ serwisu: {self.service_type}")

    def _get_embedding_impl_wrapper(self, text: str) -> List[float]:
        """Opakowanie funkcji z cache LRU (kompatybilne z testami)."""
        return self._get_embedding_impl(text)

    @staticmethod
    def _generate_fallback_embedding(text: str) -> List[float]:
        """
        Generuje deterministyczny embedding 384-dim bez zależności od sieci/modelu.
        """
        values: List[float] = []
        seed = text.encode("utf-8")
        counter = 0
        while len(values) < LOCAL_EMBEDDING_DIMENSION:
            block = hashlib.sha256(seed + counter.to_bytes(4, "little")).digest()
            counter += 1
            for byte in block:
                values.append((byte / 127.5) - 1.0)
                if len(values) == LOCAL_EMBEDDING_DIMENSION:
                    break
        return values

    def get_embedding(self, text: str) -> List[float]:
        """
        Generuje embedding dla podanego tekstu z cache'owaniem.

        Args:
            text: Tekst do zakodowania

        Returns:
            Lista floatów reprezentująca embedding

        Raises:
            ValueError: Jeśli tekst jest pusty
        """
        if not text or not text.strip():
            raise ValueError("Tekst nie może być pusty")

        text_normalized = text.strip()

        logger.debug(f"Generowanie embeddingu dla tekstu ({len(text)} znaków)")
        with self._record_activity():
            return self._get_embedding_cached(text_normalized)

    def get_semantic_embedding(self, text: str) -> tuple[str, list[float]] | None:
        """Return one local model vector and its identity for semantic decisions."""
        if self.service_type != "local":
            return None
        with self._record_activity():
            vector = self._get_embedding_cached(text.strip())
            if self._local_fallback_mode:
                return None
            return self._local_model_name, vector

    @model_operation
    def get_embeddings_batch(self, texts: List[str]) -> List[List[float]]:
        """
        Generuje embeddingi dla wielu tekstów (batch processing).

        Args:
            texts: Lista tekstów do zakodowania

        Returns:
            Lista embeddingów

        Raises:
            ValueError: Jeśli lista tekstów jest pusta
        """
        if not texts:
            raise ValueError("Lista tekstów nie może być pusta")

        logger.info(f"Generowanie embeddingów dla {len(texts)} tekstów")

        with self._record_activity():
            return self._encode_batch(texts)

    def _encode_batch(self, texts: List[str]) -> List[List[float]]:
        self._ensure_model_loaded()

        if self.service_type == "local":
            if self._local_fallback_mode:
                return [self._generate_fallback_embedding(text) for text in texts]
            if self._model is None:
                raise RuntimeError("Model embeddingów nie został załadowany")
            # Batch encoding dla lepszej wydajności
            embeddings = self._model.encode(texts, convert_to_numpy=True)
            return [emb.tolist() for emb in embeddings]
        elif self.service_type == "openai":
            if self._client is None:
                raise RuntimeError("Klient OpenAI nie został zainicjalizowany")
            # OpenAI też wspiera batch
            response = self._client.embeddings.create(
                model="text-embedding-3-small", input=texts
            )
            return [item.embedding for item in response.data]
        else:  # pragma: no cover - nieobsługiwane typy
            raise ValueError(f"Nieobsługiwany typ serwisu: {self.service_type}")

    def clear_cache(self):
        """Czyści cache embeddingów."""
        self._get_embedding_cached.cache_clear()
        logger.info("Cache embeddingów wyczyszczony")

    @property
    def embedding_dimension(self) -> int:
        """
        Zwraca wymiar embeddingu dla używanego modelu.

        Returns:
            Liczba wymiarów embeddingu
        """
        if self.service_type == "local":
            # Zwracamy znany wymiar bez ładowania modelu, aby uniknąć zależności od sieci.
            model = self._model
            if model is None:
                return _KNOWN_LOCAL_EMBEDDING_DIMS.get(
                    self._local_model_name, LOCAL_EMBEDDING_DIMENSION
                )
            return model.get_sentence_embedding_dimension()
        elif self.service_type == "openai":
            # text-embedding-3-small ma 1536 wymiarów
            return 1536
        self._ensure_model_loaded()
        raise ValueError(f"Nieobsługiwany typ serwisu: {self.service_type}")

    @property
    def local_model_name(self) -> str:
        """Nazwa lokalnego modelu embeddingów skonfigurowanego dla trybu `local`."""
        return self._local_model_name
