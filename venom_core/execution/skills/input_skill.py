"""
Moduł: input_skill - Umiejętność motoryczna (kontrola myszy i klawiatury).

Ten skill pozwala na fizyczną interakcję z interfejsem systemu operacyjnego.
"""

import asyncio
import importlib.util
import os
import platform
import sys
from types import ModuleType
from typing import Annotated, Any, Optional, cast

from venom_core.core.autonomy_enforcement import require_desktop_input_permission
from venom_core.execution.agent_contracts import tool_function as kernel_function
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)


def _build_mouseinfo_stub() -> ModuleType:
    """Provide a minimal mouseinfo stub for headless Linux environments."""

    module = ModuleType("mouseinfo")

    class _MouseInfoWindow:  # pragma: no cover - fallback for import-time only
        def __init__(self, *_args, **_kwargs):
            raise RuntimeError(
                "MouseInfo jest niedostępne w tym środowisku bez tkinter."
            )

    module.MouseInfoWindow = _MouseInfoWindow  # type: ignore[attr-defined]
    return module


def _gui_import_errors() -> tuple[type[Exception], ...]:
    """Treat an unreachable optional X11 desktop like an unavailable GUI package."""

    errors: tuple[type[Exception], ...] = (
        ImportError,
        RuntimeError,
        OSError,
        KeyError,
    )
    if platform.system() == "Linux":
        try:
            from Xlib.error import DisplayError  # type: ignore[import-untyped]
        except ImportError:
            return errors
        return (*errors, DisplayError)
    return errors


def _load_pyautogui():
    """Import pyautogui without suppressing real application exits."""

    is_headless_linux = (
        platform.system() == "Linux"
        and not os.environ.get("DISPLAY")
        and not os.environ.get("WAYLAND_DISPLAY")
    )
    if (
        is_headless_linux or importlib.util.find_spec("tkinter") is None
    ) and "mouseinfo" not in sys.modules:
        sys.modules["mouseinfo"] = _build_mouseinfo_stub()

    try:  # pragma: no cover - zależne od środowiska testowego
        import pyautogui  # type: ignore[import-untyped]
    except _gui_import_errors() as exc:
        logger.warning(
            "PyAutoGUI is unavailable in this environment: %s",
            exc,
            exc_info=True,
        )
        return None
    return pyautogui


pyautogui = _load_pyautogui()
FAIL_SAFE_ERROR_MESSAGE = (
    "🛑 FAIL-SAFE AKTYWOWANY! Mysz przesunięta do (0,0) - operacja przerwana"
)


class InputSkill:
    """
    Skill do sterowania myszą i klawiaturą.

    UWAGA BEZPIECZEŃSTWA:
    - PyAutoGUI Fail-Safe jest ZAWSZE aktywny (ruch myszy do (0,0) przerywa)
    - Wszystkie operacje są logowane
    - Zalecane jest ustawienie opóźnień między akcjami
    """

    def __init__(self, safety_delay: float = 0.5):
        """
        Inicjalizacja InputSkill.

        Args:
            safety_delay: Opóźnienie między akcjami (sekundy) dla bezpieczeństwa
        """
        resolved_pg = sys.modules.get("pyautogui", pyautogui)
        if resolved_pg is None:  # pragma: no cover - informacyjnie
            raise RuntimeError(
                "PyAutoGUI nie jest dostępne w tym środowisku. "
                "Zainstaluj pakiet lub uruchom w trybie z interfejsem graficznym."
            )

        self.pg = cast(Any, resolved_pg)
        self.safety_delay = max(0.0, float(safety_delay))
        self.system = platform.system()

        # Aktywuj PyAutoGUI Fail-Safe (ruch do rogu (0,0) przerywa)
        self.pg.FAILSAFE = True

        # Ustaw minimalne opóźnienie
        self.pg.PAUSE = max(0.1, safety_delay)

        # Pobierz rozdzielczość ekranu z tolerancją dla mocków/testów
        self.screen_width, self.screen_height = self._resolve_screen_size()

        logger.info(
            f"InputSkill zainicjalizowany (System: {self.system}, "
            f"Ekran: {self.screen_width}x{self.screen_height}, "
            f"Delay: {safety_delay}s, FailSafe: AKTYWNY)"
        )

    @kernel_function(
        name="mouse_click",
        description="Wykonuje kliknięcie myszą w określonych współrzędnych. UWAGA: To fizycznie porusza kursorem!",
    )
    async def mouse_click(
        self,
        x: Annotated[int, "Współrzędna X na ekranie"],
        y: Annotated[int, "Współrzędna Y na ekranie"],
        button: Annotated[str, "Przycisk myszy: 'left', 'right', 'middle'"] = "left",
        double: Annotated[bool, "Czy wykonać podwójne kliknięcie"] = False,
        move_duration: Annotated[
            float, "Czas ruchu kursora w sekundach (0 = natychmiast)"
        ] = 0.3,
    ) -> str:
        """
        Wykonuje kliknięcie myszą.

        Args:
            x: Współrzędna X
            y: Współrzędna Y
            button: Przycisk myszy ('left', 'right', 'middle')
            double: Czy podwójne kliknięcie
            move_duration: Czas ruchu kursora

        Returns:
            Komunikat o wyniku operacji

        Raises:
            pyautogui.FailSafeException: Jeśli mysz zostanie przesunięta do (0,0)
        """
        try:
            require_desktop_input_permission()

            # Walidacja współrzędnych
            if not self._validate_coordinates(x, y):
                return f"❌ Nieprawidłowe współrzędne: ({x}, {y})"
            if move_duration < 0:
                return "❌ Czas ruchu kursora nie może być ujemny"

            # Walidacja przycisku
            if button not in ["left", "right", "middle"]:
                return f"❌ Nieprawidłowy przycisk: {button}"

            logger.info(
                f"Klikanie myszą: ({x}, {y}), przycisk={button}, double={double}"
            )

            # Przesuń mysz
            self.pg.moveTo(x, y, duration=move_duration)

            # Czekaj chwilę
            await self._pause(0.1)

            # Kliknij
            if double:
                self.pg.doubleClick(button=button)
            else:
                self.pg.click(button=button)

            # Czekaj safety delay
            await self._pause(self.safety_delay)

            return f"✅ Kliknięto w ({x}, {y}) przyciskiem {button}"

        except self.pg.FailSafeException:
            error_msg = FAIL_SAFE_ERROR_MESSAGE
            logger.warning(error_msg)
            return error_msg
        except Exception as e:
            error_msg = f"❌ Błąd podczas klikania: {e}"
            logger.error(error_msg, exc_info=True)
            return error_msg

    def _resolve_screen_size(self) -> tuple[int, int]:
        """Zwraca rozmiar ekranu tolerując różne typy odpowiedzi pyautogui."""

        size = self.pg.size()

        # Standardowy przypadek: tuple/list
        if isinstance(size, (tuple, list)) and len(size) >= 2:
            return int(size[0]), int(size[1])

        # Obiekt z atrybutami width/height (np. pyautogui.Size)
        if hasattr(size, "width") and hasattr(size, "height"):
            return int(size.width), int(size.height)

        # Spróbuj wymusić iterowalność (np. MagicMock może zachowywać się niestandardowo)
        try:
            seq = list(size)
            if len(seq) >= 2:
                return int(seq[0]), int(seq[1])
        except TypeError:
            # size might not be iterable in some edge cases
            logger.debug(f"Could not convert screen size to tuple: {size}")

        raise RuntimeError("PyAutoGUI zwróciło nieprawidłowy rozmiar ekranu")

    async def _pause(self, delay: float) -> None:
        """Nieblokujące opóźnienie dla metod async."""
        await asyncio.sleep(max(0.0, float(delay)))

    @kernel_function(
        name="keyboard_type",
        description="Wpisuje tekst używając klawiatury. UWAGA: Wpisuje w aktywnym oknie!",
    )
    async def keyboard_type(
        self,
        text: Annotated[str, "Tekst do wpisania"],
        interval: Annotated[float, "Opóźnienie między literami (sekundy)"] = 0.05,
    ) -> str:
        """
        Wpisuje tekst używając klawiatury.

        Args:
            text: Tekst do wpisania
            interval: Opóźnienie między literami (symuluje ludzkie pisanie)

        Returns:
            Komunikat o wyniku operacji

        Raises:
            pyautogui.FailSafeException: Jeśli mysz zostanie przesunięta do (0,0)
        """
        try:
            require_desktop_input_permission()

            if not text:
                return "❌ Brak tekstu do wpisania"
            if interval < 0:
                return "❌ Opóźnienie między literami nie może być ujemne"

            logger.info(f"Wpisywanie tekstu: '{text[:50]}...' (długość: {len(text)})")

            # Wpisz tekst
            self.pg.write(text, interval=interval)

            # Czekaj safety delay
            await self._pause(self.safety_delay)

            return f"✅ Wpisano tekst ({len(text)} znaków)"

        except self.pg.FailSafeException:
            error_msg = FAIL_SAFE_ERROR_MESSAGE
            logger.warning(error_msg)
            return error_msg
        except Exception as e:
            error_msg = f"❌ Błąd podczas pisania: {e}"
            logger.error(error_msg, exc_info=True)
            return error_msg

    @kernel_function(
        name="keyboard_hotkey",
        description="Wykonuje skrót klawiszowy (np. 'ctrl+s', 'alt+tab'). UWAGA: Działa w aktywnym oknie!",
    )
    async def keyboard_hotkey(
        self,
        keys: Annotated[
            str,
            "Skrót klawiszowy rozdzielony '+' (np. 'ctrl+s', 'win+r', 'alt+f4')",
        ],
    ) -> str:
        """
        Wykonuje skrót klawiszowy.

        Args:
            keys: Skrót klawiszowy (np. 'ctrl+s', 'alt+tab', 'win+r')

        Returns:
            Komunikat o wyniku operacji

        Raises:
            pyautogui.FailSafeException: Jeśli mysz zostanie przesunięta do (0,0)
        """
        try:
            require_desktop_input_permission()

            if not keys:
                return "❌ Brak klawiszy do naciśnięcia"

            # Parsuj klawisze
            key_list = [k.strip().lower() for k in keys.split("+")]

            logger.info(f"Wykonywanie skrótu: {keys}")

            # Wykonaj hotkey
            self.pg.hotkey(*key_list)

            # Czekaj safety delay
            await self._pause(self.safety_delay)

            return f"✅ Wykonano skrót: {keys}"

        except self.pg.FailSafeException:
            error_msg = FAIL_SAFE_ERROR_MESSAGE
            logger.warning(error_msg)
            return error_msg
        except Exception as e:
            error_msg = f"❌ Błąd podczas wykonywania skrótu '{keys}': {e}"
            logger.error(error_msg, exc_info=True)
            return error_msg

    @kernel_function(
        name="get_mouse_position",
        description="Zwraca aktualną pozycję kursora myszy.",
    )
    async def get_mouse_position(self) -> str:
        """
        Zwraca aktualną pozycję kursora myszy.

        Returns:
            Pozycja kursora w formacie "X,Y"
        """
        try:
            x, y = self.pg.position()
            return f"Pozycja myszy: ({x}, {y})"
        except Exception as e:
            error_msg = f"❌ Błąd podczas pobierania pozycji myszy: {e}"
            logger.error(error_msg)
            return error_msg

    @kernel_function(
        name="take_screenshot",
        description="Robi zrzut ekranu i zwraca jego wymiary.",
    )
    async def take_screenshot(
        self,
        region: Annotated[
            Optional[str],
            "Opcjonalny region w formacie 'x,y,width,height' lub None dla całego ekranu",
        ] = None,
    ) -> str:
        """
        Robi zrzut ekranu.

        Args:
            region: Opcjonalny region (x,y,width,height) lub None

        Returns:
            Komunikat z informacją o zrzucie
        """
        try:
            if region:
                parsed_region = self._parse_screenshot_region(region)
                if isinstance(parsed_region, str):
                    return parsed_region
                screenshot = self.pg.screenshot(region=parsed_region)
            else:
                screenshot = self.pg.screenshot()

            width, height = screenshot.size
            logger.info(f"Zrobiono zrzut ekranu: {width}x{height}")

            return f"✅ Zrzut ekranu: {width}x{height} pikseli"

        except Exception as e:
            error_msg = f"❌ Błąd podczas robienia zrzutu: {e}"
            logger.error(error_msg)
            return error_msg

    def _parse_screenshot_region(self, region: str) -> tuple[int, int, int, int] | str:
        """Parsuje i waliduje region zrzutu ekranu."""
        try:
            parts = [int(p.strip()) for p in region.split(",")]
        except ValueError:
            return "❌ Region musi zawierać liczby całkowite: x,y,width,height"

        if len(parts) != 4:
            return "❌ Region musi być w formacie: x,y,width,height"

        x, y, width, height = parts
        if width <= 0 or height <= 0:
            return "❌ Szerokość i wysokość regionu muszą być > 0"
        if x < 0 or y < 0:
            return "❌ Współrzędne regionu nie mogą być ujemne"
        if x + width > self.screen_width or y + height > self.screen_height:
            return (
                "❌ Region wykracza poza ekran "
                f"({self.screen_width}x{self.screen_height})"
            )

        return (x, y, width, height)

    def _validate_coordinates(self, x: int, y: int) -> bool:
        """
        Waliduje współrzędne.

        Args:
            x: Współrzędna X
            y: Współrzędna Y

        Returns:
            True jeśli współrzędne są prawidłowe
        """
        # Współrzędne ekranu są 0-based: (0,0) do (width-1, height-1)
        # Używamy >= dla górnej granicy aby wykluczyć wartości równe width/height
        if x < 0 or x >= self.screen_width:
            logger.warning(f"X poza zakresem: {x} (zakres: 0-{self.screen_width - 1})")
            return False

        if y < 0 or y >= self.screen_height:
            logger.warning(f"Y poza zakresem: {y} (zakres: 0-{self.screen_height - 1})")
            return False

        return True

    def get_screen_size(self) -> tuple[int, int]:
        """
        Zwraca rozmiar ekranu.

        Returns:
            Tuple (width, height)
        """
        return (self.screen_width, self.screen_height)
