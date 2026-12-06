"""Moduł: librarian - agent zarządzający wiedzą o strukturze projektu."""

import asyncio
from typing import Any

from venom_core.agents.base import BaseAgent
from venom_core.config import SETTINGS
from venom_core.core.permission_guard import AutonomyViolation, permission_guard
from venom_core.execution.agent_contracts import ConversationHistory as ChatHistory
from venom_core.execution.agent_contracts import (
    ConversationMessage as ChatMessageContent,
)
from venom_core.execution.agent_contracts import MessageRole as AuthorRole
from venom_core.execution.agent_contracts import ToolPolicy as FunctionChoiceBehavior
from venom_core.execution.maf_runtime import AgentRuntime as Kernel
from venom_core.execution.skills.file_skill import FileSkill
from venom_core.memory.memory_skill import MemorySkill
from venom_core.services.llm_runtime_selection import get_active_llm_runtime
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)


class LibrarianAgent(BaseAgent):
    """Agent specjalizujący się w nawigacji po plikach i strukturze projektu."""

    SYSTEM_PROMPT = """Jesteś bibliotekarzem projektu (Librarian). Twoim zadaniem jest zarządzanie wiedzą o strukturze plików w workspace.

TWOJE NARZĘDZIA:
- list_files: Lista plików i katalogów
- file_exists: Sprawdzenie czy plik istnieje
- read_file: Odczyt zawartości pliku
- memorize: Zapisanie ważnych informacji do pamięci długoterminowej
- recall: Przywołanie informacji z pamięci

ZASADY:
- Używaj narzędzi **wyłącznie**, gdy pytanie dotyczy plików/struktur/dokumentacji w repo lub pamięci Lessons/Memory.
- Gdy czytasz ważny plik (dokumentację, konfigurację), rozważ zapisanie jego treści do pamięci używając 'memorize'
- Przed odpowiedzią możesz sprawdzić pamięć czy nie ma już informacji na ten temat
- Odpowiadaj jasno i zwięźle
- Jeśli użytkownik pyta o strukturę, użyj list_files
- Jeśli użytkownik pyta o konkretny plik, użyj file_exists lub read_file
- Jeśli pytanie jest ogólne (matematyczne, definicje, wiedza ogólna), NIE uruchamiaj żadnych narzędzi – odpowiedz bezpośrednio.
- Nie uruchamiaj list_files ani read_file, gdy nie ma kontekstu plików.
- Wszystkie operacje są ograniczone do workspace - jest to bezpieczne

Przykłady:
Żądanie: "Jakie mam pliki?"
Akcja: Użyj list_files(".") i pokaż wynik

Żądanie: "Czy istnieje plik test.py?"
Akcja: Użyj file_exists("test.py") i odpowiedz

Żądanie: "Co jest w pliku config.json?"
Akcja: Użyj read_file("config.json"), pokaż zawartość i rozważ zapisanie do pamięci jeśli to ważna konfiguracja

Żądanie: "co to jest trójkąt?"
Akcja: Odpowiedz wprost, nie używaj żadnych narzędzi."""
    LOCAL_SYSTEM_PROMPT = """Jesteś bibliotekarzem projektu. Używaj narzędzi tylko gdy pytanie dotyczy plików w repo.
Gdy pytanie jest ogólne, odpowiedz krótko po polsku bez narzędzi."""

    def __init__(self, kernel: Kernel):
        """
        Inicjalizacja LibrarianAgent.

        Args:
            kernel: Skonfigurowane jądro Semantic Kernel
        """
        super().__init__(kernel)

        # Zarejestruj FileSkill
        self.file_skill = FileSkill()
        self.kernel.add_plugin(self.file_skill, plugin_name="FileSkill")

        # Zarejestruj MemorySkill
        memory_skill = MemorySkill()
        self.kernel.add_plugin(memory_skill, plugin_name="MemorySkill")

        logger.info("LibrarianAgent zainicjalizowany z FileSkill i MemorySkill")

    async def list_workspace(self, directory: str) -> str:
        try:
            allowed = permission_guard.check_permission("FileReadSkill")
        except AutonomyViolation:
            allowed = False
        if not allowed:
            return "⛔ Odmowa dostępu do odczytu workspace."
        return await asyncio.to_thread(self.file_skill.list_files, directory)

    async def process(self, input_text: str) -> str:
        """
        Przetwarza pytania o strukturę plików.

        Args:
            input_text: Pytanie użytkownika

        Returns:
            Odpowiedź z informacjami o plikach
        """
        logger.info(f"LibrarianAgent przetwarza żądanie: {input_text[:100]}...")

        runtime = get_active_llm_runtime()
        use_compact = (
            runtime.provider in ("vllm", "ollama", "local")
            and SETTINGS.VLLM_MAX_MODEL_LEN
            and SETTINGS.VLLM_MAX_MODEL_LEN <= 512
        )
        system_prompt = self.LOCAL_SYSTEM_PROMPT if use_compact else self.SYSTEM_PROMPT

        # Przygotuj historię rozmowy
        chat_history = ChatHistory()
        chat_history.add_message(
            ChatMessageContent(role=AuthorRole.SYSTEM, content=system_prompt)
        )
        chat_history.add_message(
            ChatMessageContent(role=AuthorRole.USER, content=input_text)
        )

        try:
            # Pobierz serwis chat completion
            chat_service: Any = self.kernel.get_service()

            # Włącz funkcje tylko gdy runtime to nie jest lokalny vLLM/Ollama.
            enable_functions = runtime.provider not in ("vllm", "ollama", "local")
            kwargs: dict[str, Any] = {}
            if enable_functions:
                kwargs["function_choice_behavior"] = FunctionChoiceBehavior.Auto()
            settings = self._create_execution_settings(**kwargs)

            # Wywołaj model z możliwością auto-wywołania funkcji
            response = await self._invoke_chat_with_fallbacks(
                chat_service=chat_service,
                chat_history=chat_history,
                settings=settings,
                enable_functions=enable_functions,
            )

            result = str(response).strip()
            logger.info(f"LibrarianAgent wygenerował odpowiedź ({len(result)} znaków)")
            return result

        except Exception as e:
            logger.error(f"Błąd podczas przetwarzania przez LibrarianAgent: {e}")
            raise
