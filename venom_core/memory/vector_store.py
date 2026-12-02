"""Moduł: vector_store - Baza wektorowa oparta na LanceDB."""

import json
import uuid
from pathlib import Path
from threading import RLock
from typing import Any, Dict, List, Optional, Protocol

from venom_core.config import SETTINGS
from venom_core.memory.embedding_service import EmbeddingService
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)


def _is_ascii_alnum_or(value: str, extra_allowed: str = "") -> bool:
    """Sprawdza czy string składa się tylko z alfanumerycznych ASCII i dozwolonych znaków."""
    if not value:
        return False
    allowed = set(extra_allowed)
    return all(ch.isascii() and (ch.isalnum() or ch in allowed) for ch in value)


class UpsertResult(str):
    """Wynik operacji upsert: zachowuje się jak string + dict-like access."""

    _chunks_count: int
    __slots__ = ("_chunks_count",)

    def __new__(cls, message: str, chunks_count: int):
        obj = str.__new__(cls, message)
        obj._chunks_count = chunks_count
        return obj

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            if key == "message":
                return str(self)
            if key == "chunks_count":
                return self._chunks_count
            raise KeyError(key)
        return str.__getitem__(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def keys(self) -> tuple[str, str]:
        return ("message", "chunks_count")

    def items(self) -> tuple[tuple[str, str], tuple[str, int]]:
        return (("message", str(self)), ("chunks_count", self._chunks_count))

    @property
    def message(self) -> str:
        return str(self)

    @property
    def chunks_count(self) -> int:
        return self._chunks_count


# Stałe dla chunkingu
DEFAULT_CHUNK_SIZE = 500  # Domyślny rozmiar fragmentu tekstu w znakach
DEFAULT_CHUNK_OVERLAP = 50  # Domyślne nakładanie się fragmentów w znakach
MIN_CHUNK_RATIO = 0.5  # Minimalny stosunek długości fragmentu do rozmiaru, aby zaakceptować punkt łamania
MAX_FALLBACK_QUERY_CHARS = 512  # Limit wejścia dla fallbacku leksykalnego
MAX_FALLBACK_QUERY_TOKENS = 16  # Maks. liczba tokenów w fallbacku
MAX_FALLBACK_SCAN_ROWS = 5000  # Nie skanuj ogromnych kolekcji w fallbacku
MAX_EMBEDDING_DIM = 8192  # Twardy limit bezpieczeństwa dla alokacji embeddingów
MAX_DELETE_FILTER_KEY_LENGTH = 64
MAX_DELETE_FILTER_VALUE_LENGTH = 256
LANCEDB_NOT_INITIALIZED_ERROR = "LanceDB connection not initialized"
TASK_PREFERENCE_PROFILE_KEY = "task_preference_profile"
task_preference_mutation_lock = RLock()
_TASK_PREFERENCE_FILTER = (
    f"""regexp_like(metadata, '"{TASK_PREFERENCE_PROFILE_KEY}"[[:space:]]*:')"""
)


def _tokenize_lexical_text(value: str) -> list[str]:
    """Tokenizuje tekst do fallbacku leksykalnego, dopasowując tylko pełne słowa."""
    normalized = "".join(ch.lower() if ch.isalnum() else " " for ch in value)
    return [token for token in normalized.split() if token]


def _validate_filter_key(key: Any) -> str:
    """Waliduje klucz filtra metadanych dla delete_by_metadata."""
    if not isinstance(key, str) or len(key) > MAX_DELETE_FILTER_KEY_LENGTH:
        raise ValueError(f"Nieprawidłowy klucz metadanych: {key}")
    if not _is_ascii_alnum_or(key, "_"):
        raise ValueError(f"Klucz metadanych zawiera niedozwolone znaki: {key}")
    return key


def _validate_filter_value(key: str, value: Any) -> str:
    """Waliduje wartość filtra metadanych i zwraca jej reprezentację string."""
    if not isinstance(value, (str, int, float, bool)):
        raise TypeError(
            f"Nieobsługiwany typ wartości dla klucza {key}: {type(value).__name__}. "
            "Dozwolone typy: str, int, float, bool."
        )
    str_value = str(value)
    if len(str_value) > MAX_DELETE_FILTER_VALUE_LENGTH:
        raise ValueError(
            f"Wartość dla klucza {key} przekracza maksymalną długość {MAX_DELETE_FILTER_VALUE_LENGTH} "
            f"(otrzymano {len(str_value)} znaków)"
        )
    if not _is_ascii_alnum_or(str_value, "_.-"):
        raise ValueError(
            f"Wartość dla klucza {key} zawiera niedozwolone znaki. "
            f"Dozwolone: a-z, A-Z, 0-9, _, -, ."
        )
    return str_value


def _metadata_like_condition(key: str, value: str) -> str:
    """Buduje bezpieczny warunek LIKE do kolumny metadata (JSON string)."""
    safe_value = value.replace("\\", "\\\\").replace("'", "''").replace('"', '\\"')
    return f'metadata LIKE \'%\\"{key}\\": \\"{safe_value}\\"%\''


class _EmbeddingProvider(Protocol):
    def get_embedding(self, text: str) -> list[float]: ...

    def get_embeddings_batch(self, texts: list[str]) -> list[list[float]]: ...

    @property
    def embedding_dimension(self) -> int: ...


class VectorStore:
    """
    Baza wektorowa do przechowywania i wyszukiwania embeddingów.
    Używa LanceDB jako lokalnego embedded database.
    """

    def __init__(
        self,
        db_path: Optional[str] = None,
        embedding_service: Optional[_EmbeddingProvider] = None,
        collection_name: str = "default",
    ):
        """
        Inicjalizacja VectorStore.

        Args:
            db_path: Ścieżka do katalogu bazy danych (domyślnie data/memory/lancedb)
            embedding_service: Serwis embeddingów (domyślnie nowa instancja)
            collection_name: Nazwa domyślnej kolekcji
        """
        self.db_path = Path(db_path or f"{SETTINGS.MEMORY_ROOT}/lancedb")
        self.db_path.mkdir(parents=True, exist_ok=True)

        self.embedding_service = embedding_service or EmbeddingService()
        self.collection_name = collection_name

        # Lazy loading bazy danych
        self._db: Any = None
        self._table: Any = None

        logger.info(f"VectorStore zainicjalizowany: db_path={self.db_path}")

    def _ensure_db_connected(self) -> None:
        """Lazy loading połączenia z bazą danych."""
        if self._db is not None:
            return

        try:
            import lancedb

            logger.info(f"Łączenie z bazą LanceDB: {self.db_path}")
            self._db = lancedb.connect(str(self.db_path))
            logger.info("Połączono z bazą LanceDB pomyślnie")
        except ImportError:
            logger.error(
                "lancedb nie jest zainstalowany. Zainstaluj: pip install lancedb"
            )
            raise

    @staticmethod
    def _validated_embedding_dim(dim: Any) -> int:
        """Waliduje wymiar embeddingu przed alokacją pamięci."""
        if not isinstance(dim, int):
            raise ValueError("Embedding dimension musi być liczbą całkowitą")
        if dim <= 0:
            raise ValueError("Embedding dimension musi być > 0")
        if dim > MAX_EMBEDDING_DIM:
            raise ValueError(
                f"Embedding dimension przekracza limit bezpieczeństwa ({MAX_EMBEDDING_DIM})"
            )
        return dim

    def _get_or_create_table(self, collection_name: Optional[str] = None):
        """
        Pobiera lub tworzy tabelę w bazie.

        Args:
            collection_name: Nazwa kolekcji/tabeli

        Returns:
            Tabela LanceDB
        """
        self._ensure_db_connected()
        col_name = collection_name or self.collection_name

        # Sprawdź czy tabela już istnieje
        if self._db is None:
            raise RuntimeError(LANCEDB_NOT_INITIALIZED_ERROR)
        if col_name in self._db.table_names():
            logger.debug(f"Używanie istniejącej tabeli: {col_name}")
            return self._db.open_table(col_name)

        # Utwórz nową tabelę z przykładowym schematem
        logger.info(f"Tworzenie nowej tabeli: {col_name}")

        # Pobierz wymiar embeddingu
        dim = self._validated_embedding_dim(self.embedding_service.embedding_dimension)

        # Utwórz tabelę z przykładowym rekordem (LanceDB wymaga danych do schematu)
        # Dim jest już zwalidowany w _validated_embedding_dim; używamy jawnej alokacji
        # zamiast mnożenia listy, żeby uniknąć false-positive security hotspot.
        dummy_embedding = [0.0 for _ in range(dim)]
        data = [
            {
                "id": "init",
                "text": "Initialization record",
                "vector": dummy_embedding,
                "metadata": "{}",
            }
        ]

        table = self._db.create_table(col_name, data=data, mode="overwrite")
        logger.info(f"Tabela {col_name} utworzona pomyślnie")

        return table

    def create_collection(self, name: str) -> str:
        """
        Tworzy nową kolekcję (tabelę) w bazie.

        Args:
            name: Nazwa kolekcji

        Returns:
            Komunikat o sukcesie

        Raises:
            ValueError: Jeśli nazwa jest nieprawidłowa
        """
        if not name or not name.strip():
            raise ValueError("Nazwa kolekcji nie może być pusta")

        # Walidacja nazwy (tylko litery, cyfry, _, -)
        if not _is_ascii_alnum_or(name, "_-"):
            raise ValueError("Nazwa kolekcji może zawierać tylko litery, cyfry, _ i -")

        self._get_or_create_table(name)
        return f"Kolekcja '{name}' utworzona pomyślnie"

    def _chunk_text(
        self,
        text: str,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        overlap: int = DEFAULT_CHUNK_OVERLAP,
    ) -> List[str]:
        """
        Dzieli tekst na mniejsze fragmenty z overlapem.

        Args:
            text: Tekst do podziału
            chunk_size: Rozmiar fragmentu w znakach
            overlap: Liczba znaków nakładania się między fragmentami

        Returns:
            Lista fragmentów tekstowych
        """
        if len(text) <= chunk_size:
            return [text]

        chunks = []
        start = 0

        while start < len(text):
            end = start + chunk_size
            chunk = text[start:end]

            # Spróbuj zakończyć na końcu zdania lub słowa
            if end < len(text):
                # Szukaj ostatniej kropki, nowej linii lub spacji
                last_period = chunk.rfind(". ")
                last_newline = chunk.rfind("\n")
                last_space = chunk.rfind(" ")

                best_break = max(last_period, last_newline, last_space)
                # Akceptuj punkt łamania tylko jeśli jest przynajmniej w połowie chunka
                # (zapobiega tworzeniu zbyt małych fragmentów)
                if best_break > chunk_size * MIN_CHUNK_RATIO:
                    chunk = chunk[: best_break + 1]
                    end = start + len(chunk)

            chunks.append(chunk.strip())
            start = end - overlap

        return [c for c in chunks if c]  # Usuń puste fragmenty

    def upsert(
        self,
        text: str,
        metadata: Optional[Dict[str, Any]] = None,
        collection_name: Optional[str] = None,
        chunk_text: bool = True,
        id_override: Optional[str] = None,
    ) -> UpsertResult:
        """
        Zapisuje lub aktualizuje tekst w bazie wektorowej.

        Args:
            text: Tekst do zapisania
            metadata: Opcjonalne metadane (dict)
            collection_name: Nazwa kolekcji (domyślnie self.collection_name)
            chunk_text: Czy podzielić tekst na fragmenty

        Returns:
            UpsertResult – zachowuje się jak dict (`result["chunks_count"]`) i string
            (np. `\"zapisano\" in result.lower()`).

        Raises:
            ValueError: Jeśli tekst jest pusty
        """
        if not text or not text.strip():
            raise ValueError("Tekst nie może być pusty")

        metadata = metadata or {}
        col_name = collection_name or self.collection_name

        # Podziel tekst na fragmenty jeśli potrzeba
        if chunk_text and len(text) > DEFAULT_CHUNK_SIZE:
            chunks = self._chunk_text(text)
            logger.info(f"Tekst podzielony na {len(chunks)} fragmentów")
        else:
            chunks = [text]

        # Generuj embeddingi dla wszystkich fragmentów
        embeddings = self.embedding_service.get_embeddings_batch(chunks)

        # Przygotuj dane do zapisu
        table = self._get_or_create_table(col_name)

        records: list[dict[str, Any]] = []
        for i, (chunk, embedding) in enumerate(zip(chunks, embeddings)):
            record = {
                "id": id_override if id_override and i == 0 else str(uuid.uuid4()),
                "text": chunk,
                "vector": embedding,
                "metadata": json.dumps(metadata),
            }
            records.append(record)

        # Dodaj do tabeli
        table.add(records)

        logger.info(f"Zapisano {len(records)} fragmentów do kolekcji '{col_name}'")
        message = f"Zapisano {len(records)} fragmentów do pamięci"
        return UpsertResult(message=message, chunks_count=len(records))

    def task_preference_metadata(self, entry_id: str) -> dict[str, Any]:
        """Get metadata of a specific preference before merging a partial update."""
        entry_id = _validate_filter_value("id", entry_id)
        self._ensure_db_connected()
        if self._db is None or self.collection_name not in self._db.table_names():
            return {}
        table = self._db.open_table(self.collection_name)
        rows = (
            table.search()
            .where(f"id = '{entry_id}'")
            .select(["metadata"])
            .limit(1)
            .to_list()
        )
        return self._parse_entry_metadata(rows[0]["metadata"]) if rows else {}

    def put_task_preference(
        self, entry_id: str, text: str, metadata: dict[str, Any]
    ) -> None:
        """Store one logical preference so retrying the same save updates it in place."""
        semantic = self._semantic_embedding(text)
        if semantic is None:
            raise RuntimeError("Semantic embeddings are unavailable")
        model, vector = semantic
        table = self._get_or_create_table()
        table.merge_insert(
            "id"
        ).when_matched_update_all().when_not_matched_insert_all().execute(
            [
                {
                    "id": entry_id,
                    "text": text,
                    "metadata": json.dumps({**metadata, "embedding_model": model}),
                    "vector": vector,
                }
            ]
        )

    def search_task_preferences(self, query: str, profile_id: str) -> list[dict]:
        """Rank only preferences owned by the requested profile."""
        profile_id = _validate_filter_value(TASK_PREFERENCE_PROFILE_KEY, profile_id)
        self._ensure_db_connected()
        if self._db is None or self.collection_name not in self._db.table_names():
            return []
        table = self._db.open_table(self.collection_name)
        where = f"""regexp_like(metadata, '"{TASK_PREFERENCE_PROFILE_KEY}"[[:space:]]*:[[:space:]]*"{profile_id}"')"""
        if table.count_rows(where) == 0:
            return []
        semantic = self._semantic_embedding(query)
        if semantic is None:
            return []
        model, vector = semantic
        results = (
            table.search(vector, vector_column_name="vector")
            .where(where, prefilter=True)
            .limit(4)
            .to_list()
        )
        matches = []
        for result in results:
            metadata = self._parse_entry_metadata(result.get("metadata"))
            if (
                metadata.get(TASK_PREFERENCE_PROFILE_KEY) == profile_id
                and metadata.get("embedding_model") == model
            ):
                matches.append({"metadata": metadata, "score": result.get("_distance")})
        return matches

    def _semantic_embedding(self, text: str) -> tuple[str, list[float]] | None:
        semantic = getattr(self.embedding_service, "get_semantic_embedding", None)
        return semantic(text) if callable(semantic) else None

    def search(
        self,
        query: str,
        limit: int = 3,
        collection_name: Optional[str] = None,
        *,
        session_scope: bool = False,
        session_id: str | None = None,
        text_pattern: str | None = None,
    ) -> List[Dict[str, Any]]:
        """
        Wyszukuje najbardziej podobne fragmenty do zapytania.

        Args:
            query: Zapytanie tekstowe
            limit: Maksymalna liczba wyników
            collection_name: Nazwa kolekcji (domyślnie self.collection_name)
            session_scope: Ogranicz wyniki do wpisów globalnych i bieżącej sesji
            session_id: Bieżąca sesja, jeśli ma zostać uwzględniona
            text_pattern: Opcjonalny wzorzec tekstu stosowany przed limitem wyników

        Returns:
            Lista słowników z wynikami (text, metadata, score)

        Raises:
            ValueError: Jeśli zapytanie jest puste
        """
        if not query or not query.strip():
            raise ValueError("Zapytanie nie może być puste (pusty prompt niedozwolony)")

        col_name = collection_name or self.collection_name

        # Sprawdź czy tabela istnieje
        self._ensure_db_connected()
        if self._db is None:
            raise RuntimeError(LANCEDB_NOT_INITIALIZED_ERROR)
        if col_name not in self._db.table_names():
            logger.warning(f"Kolekcja '{col_name}' nie istnieje, zwracam pustą listę")
            return []

        table = self._db.open_table(col_name)

        logger.info(f"Wyszukiwanie w kolekcji '{col_name}' z limitem {limit}")
        where = self._search_filter(session_scope, session_id, text_pattern)

        exact_lookup = bool(text_pattern and session_scope and limit > 0)
        memory_filter = " AND ".join(
            condition
            for condition in (where, f"NOT COALESCE({_TASK_PREFERENCE_FILTER}, false)")
            if condition
        )
        results = self._query_search_results(
            table, query, memory_filter, limit, exact_lookup
        )

        # Przetwórz wyniki
        processed_results: list[dict[str, object]] = []
        for result in results:
            # Pomiń rekord inicjalizacyjny
            if result.get("id") == "init":
                continue

            processed_results.append(
                {
                    "id": result.get("id"),
                    "text": result["text"],
                    "metadata": json.loads(result.get("metadata", "{}")),
                    "score": result.get("_distance"),
                }
            )

        # Fallback: gdy semantyka nic nie zwróci, spróbuj prostego dopasowania leksykalnego.
        if not processed_results and not where:
            processed_results = self._lexical_fallback_search(table, query, limit)

        logger.info(f"Znaleziono {len(processed_results)} wyników")
        return processed_results

    def _query_search_results(
        self, table: Any, query: str, where: str, limit: int, exact_lookup: bool
    ) -> list[dict]:
        if exact_lookup:
            # Zero or one phrase match needs no embedding to decide its rank.
            exact = (
                table.search()
                .where(where)
                .select(["id", "text", "metadata"])
                .limit(2)
                .to_list()
            )
            if len(exact) < 2:
                return exact
        search = table.search(self.embedding_service.get_embedding(query))
        if where:
            search = search.where(where, prefilter=True)
        return search.limit(limit).to_list()

    @staticmethod
    def _search_filter(
        session_scope: bool, session_id: str | None, text_pattern: str | None
    ) -> str:
        filters = []
        if session_scope:
            condition = """metadata NOT LIKE '%"session_id":%'"""
            if session_id:
                value = _validate_filter_value("session_id", session_id)
                condition += " OR " + _metadata_like_condition("session_id", value)
            filters.append(f"({condition})")
        if text_pattern is not None:
            quoted = text_pattern.replace("'", "''")
            filters.append(f"regexp_like(text, '{quoted}')")
        if filters:
            filters.append("id != 'init'")
        return " AND ".join(filters)

    def _lexical_fallback_search(
        self, table: Any, query: str, limit: int
    ) -> List[Dict[str, Any]]:
        """Fallback wyszukiwania przez dopasowanie słów w tekście."""
        if len(query) > MAX_FALLBACK_QUERY_CHARS:
            logger.warning(
                "Pominięto fallback leksykalny: zapytanie zbyt długie (%s znaków)",
                len(query),
            )
            return []

        try:
            row_count = table.count_rows()
            if row_count > MAX_FALLBACK_SCAN_ROWS:
                logger.warning(
                    "Pominięto fallback leksykalny: kolekcja zbyt duża (%s > %s)",
                    row_count,
                    MAX_FALLBACK_SCAN_ROWS,
                )
                return []
        except Exception as exc:
            logger.warning(
                "Pominięto fallback leksykalny: nie udało się policzyć wierszy (%s)",
                exc,
            )
            return []

        query_tokens = _tokenize_lexical_text(query)[:MAX_FALLBACK_QUERY_TOKENS]
        if not query_tokens:
            return []

        rows = table.to_arrow().to_pylist()
        scored: list[tuple[float, Dict[str, Any]]] = []
        for row in rows:
            if row.get("id") == "init":
                continue

            text_value = str(row.get("text") or "")
            text_tokens = set(_tokenize_lexical_text(text_value))
            matched = sum(1 for token in query_tokens if token in text_tokens)
            if matched == 0:
                continue

            meta_raw = row.get("metadata") or "{}"
            try:
                metadata = (
                    json.loads(meta_raw)
                    if isinstance(meta_raw, str)
                    else dict(meta_raw)
                )
            except Exception:
                metadata = {}

            if TASK_PREFERENCE_PROFILE_KEY in metadata:
                continue

            score = matched / len(query_tokens)
            scored.append(
                (
                    score,
                    {
                        "text": text_value,
                        "metadata": metadata,
                        "score": float(score),
                    },
                )
            )

        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:limit]]

    def list_collections(self) -> List[str]:
        """
        Zwraca listę wszystkich kolekcji w bazie.

        Returns:
            Lista nazw kolekcji
        """
        self._ensure_db_connected()
        if self._db is None:
            return []
        return self._db.table_names()

    def delete_collection(self, collection_name: str) -> str:
        """
        Usuwa kolekcję z bazy.

        Args:
            collection_name: Nazwa kolekcji do usunięcia

        Returns:
            Komunikat o sukcesie

        Raises:
            ValueError: Jeśli kolekcja nie istnieje
        """
        self._ensure_db_connected()
        if self._db is None:
            raise RuntimeError(LANCEDB_NOT_INITIALIZED_ERROR)
        if collection_name not in self._db.table_names():
            raise ValueError(f"Kolekcja '{collection_name}' nie istnieje")

        self._db.drop_table(collection_name)
        logger.info(f"Kolekcja '{collection_name}' usunięta")
        return f"Kolekcja '{collection_name}' usunięta pomyślnie"

    def delete_by_metadata(
        self, filters: Dict[str, Any], collection_name: Optional[str] = None
    ) -> int:
        """
        Usuwa rekordy na podstawie dopasowania metadanych (proste wyszukiwanie substringów w kolumnie JSON).

        Args:
            filters: słownik klucz→wartość, który musi wystąpić w metadacie
            collection_name: opcjonalna nazwa kolekcji (domyślna, jeśli None)

        Returns:
            Szacowana liczba usuniętych rekordów (porównanie count przed/po).
        """
        if not filters:
            raise ValueError("filters nie może być puste przy delete_by_metadata")

        table = self._get_or_create_table(collection_name)

        # Walidacja i sanityzacja kluczy i wartości
        # UWAGA: LanceDB (w aktualnej wersji) nie wspiera tutaj zapytań
        # parametryzowanych, więc jako obejście stosujemy bardzo restrykcyjny
        # whitelisting znaków + escapowanie (defense in depth). Nie jest to
        # pełnoprawny zamiennik zapytań parametryzowanych – gdy tylko API
        # LanceDB to umożliwi, ten kod powinien zostać przerobiony na
        # podejście z parametryzacją.
        conditions = []

        for key, value in filters.items():
            if value is None:
                continue
            safe_key = _validate_filter_key(key)
            safe_value = _validate_filter_value(safe_key, value)
            conditions.append(_metadata_like_condition(safe_key, safe_value))

        if not conditions:
            raise ValueError("Brak warunków do usunięcia rekordów")

        where_clause = " AND ".join(conditions)

        try:
            before_count = table.count_rows()
        except Exception:
            before_count = None

        table.delete(where=where_clause)

        try:
            after_count = table.count_rows()
        except Exception:
            after_count = None

        if before_count is not None and after_count is not None:
            deleted = max(before_count - after_count, 0)
        else:
            deleted = 0

        logger.info(
            "Usuwanie z pamięci (collection=%s), usunięto szac. %s rekordów",
            collection_name or self.collection_name,
            deleted,
        )
        return deleted

    def list_entries(
        self,
        collection_name: Optional[str] = None,
        limit: int = 200,
        metadata_filters: Optional[Dict[str, Any]] = None,
        entry_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Zwraca listę wpisów (id, text, metadata) z bazy dla wizualizacji/diagnostyki.

        Args:
            collection_name: nazwa kolekcji (domyślna, jeśli None)
            limit: maksymalna liczba rekordów
            metadata_filters: słownik klucz→wartość, filtr exact match w metadacie

        Returns:
            Lista słowników z polami: id, text, metadata
        """
        table = self._get_or_create_table(collection_name)

        # Bieżąca wersja LanceDB nie wspiera filtrów/limitów w to_arrow,
        # więc pobieramy pełną tabelę i filtrujemy w Pythonie.
        arrow_table = table.to_arrow()
        rows = arrow_table.to_pylist()
        results: List[Dict[str, Any]] = []
        for row in rows:
            meta = self._parse_entry_metadata(row.get("metadata"))
            if not self._entry_matches_filters(
                row=row,
                metadata=meta,
                entry_id=entry_id,
                metadata_filters=metadata_filters,
            ):
                continue
            results.append(self._build_entry_row(row, meta))
            if limit and len(results) >= limit:
                break
        return results

    @staticmethod
    def _parse_entry_metadata(meta_raw: Any) -> Dict[str, Any]:
        payload = meta_raw or "{}"
        try:
            if isinstance(payload, str):
                return json.loads(payload)
            return dict(payload)
        except Exception:
            return {}

    @staticmethod
    def _entry_matches_filters(
        *,
        row: Dict[str, Any],
        metadata: Dict[str, Any],
        entry_id: Optional[str],
        metadata_filters: Optional[Dict[str, Any]],
    ) -> bool:
        if entry_id and row.get("id") != entry_id:
            return False
        if not metadata_filters:
            return True
        for key, val in metadata_filters.items():
            if val is None:
                continue
            if metadata.get(key) != val:
                return False
        return True

    @staticmethod
    def _build_entry_row(
        row: Dict[str, Any], metadata: Dict[str, Any]
    ) -> Dict[str, Any]:
        return {
            "id": row.get("id"),
            "text": row.get("text"),
            "metadata": metadata,
        }

    def delete_entry(self, entry_id: str, collection_name: Optional[str] = None) -> int:
        """Usuwa pojedynczy rekord po id."""
        if not entry_id:
            return 0

        # Walidacja entry_id: bardzo restrykcyjna
        MAX_ID_LENGTH = 128
        if not isinstance(entry_id, str) or len(entry_id) > MAX_ID_LENGTH:
            raise ValueError(
                f"Nieprawidłowy format entry_id: długość {len(entry_id)} przekracza maksymalną {MAX_ID_LENGTH}"
            )

        # Tylko UUID-like lub bezpieczne identyfikatory (alfanumeryczne + dash + underscore)
        if not _is_ascii_alnum_or(entry_id, "_-"):
            raise ValueError(f"entry_id zawiera niedozwolone znaki: {entry_id}")

        col_name = collection_name or self.collection_name
        self._ensure_db_connected()
        if self._db is None or col_name not in self._db.table_names():
            return 0
        table = self._db.open_table(col_name)
        condition = f"id = '{entry_id}'"
        with task_preference_mutation_lock:
            count = table.count_rows(condition)
            if count:
                table.delete(where=condition)
            return count

    def delete_session(
        self, session_id: str, collection_name: Optional[str] = None
    ) -> int:
        """
        Usuwa rekordy powiązane z danym session_id (dev/test cleanup).
        """
        if not session_id:
            return 0

        # Walidacja session_id: bardzo restrykcyjna
        MAX_SESSION_ID_LENGTH = 128
        if not isinstance(session_id, str) or len(session_id) > MAX_SESSION_ID_LENGTH:
            raise ValueError(
                f"Nieprawidłowy session_id: długość {len(session_id)} "
                f"przekracza maksymalną {MAX_SESSION_ID_LENGTH}"
            )

        # Tylko bezpieczne identyfikatory (alfanumeryczne + dash + underscore)
        if not _is_ascii_alnum_or(session_id, "_-"):
            raise ValueError(f"session_id zawiera niedozwolone znaki: {session_id}")

        table = self._get_or_create_table(collection_name)
        # Podwójne escapowanie mimo walidacji (defense in depth)
        safe_id = (
            session_id.replace("\\", "\\\\").replace("'", "''").replace('"', '\\"')
        )
        clause = f'metadata LIKE \'%\\"session_id\\": \\"{safe_id}\\"%\''
        try:
            before = table.count_rows()
        except Exception:
            before = None
        table.delete(where=clause)
        try:
            after = table.count_rows()
        except Exception:
            after = None
        if before is not None and after is not None:
            return max(before - after, 0)
        return 0

    def wipe_collection(self, collection_name: Optional[str] = None) -> int:
        """
        Usuwa wszystkie rekordy z kolekcji (dev/test cleanup).
        """
        table = self._get_or_create_table(collection_name)
        try:
            before = table.count_rows()
        except Exception:
            before = None
        table.delete(where="TRUE")
        try:
            after = table.count_rows()
        except Exception:
            after = None
        if before is not None and after is not None:
            return max(before - after, 0)
        return 0

    def update_metadata(
        self,
        entry_id: str,
        metadata_patch: Dict[str, Any],
        collection_name: Optional[str] = None,
    ) -> bool:
        """
        Aktualizuje metadane rekordu (nadpisuje/uzupełnia), zachowując tekst.
        Implementacja: odczyt -> delete -> upsert z tym samym id.
        """
        if not entry_id:
            return False
        entries = self.list_entries(
            collection_name=collection_name, limit=1, entry_id=entry_id
        )
        if not entries:
            return False
        entry = entries[0]
        text = entry.get("text") or ""
        meta = entry.get("metadata") or {}
        meta.update(metadata_patch or {})
        # usuń stary zapis
        self.delete_entry(entry_id, collection_name=collection_name)
        # wstaw z tym samym id (chunk_text False, aby nie dzielić)
        self.upsert(
            text=text,
            metadata=meta,
            collection_name=collection_name,
            chunk_text=False,
            id_override=entry_id,
        )
        return True
