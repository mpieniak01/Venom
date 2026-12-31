# Przepływy

Otwórz **Przepływy** pod adresem `/workflow-control`. W osobnych zakładkach możesz prześledzić żądanie, sprawdzić aktualną konfigurację oraz przejrzeć ostatnie operacje konfiguracyjne.

## Jak znaleźć żądanie

1. **Wykonania** domyślnie obejmują dzisiejszy dzień według lokalnej strefy czasowej. Wybierz wszystkie dostępne wpisy, aby zobaczyć także starsze zadania, zwłaszcza te rozpoczęte przed północą.
2. Wyszukaj tekst lub ID żądania. Liczniki obejmują wszystkie widoczne wyniki w wybranym zakresie czasu. Wybierz status, aby zawęzić listę. Ponowne wybranie tego statusu usuwa filtr.
3. Wybierz wykonanie. Oś pokazuje kroki w kolejności zapisu. Udany krok może należeć do zadania, które nadal trwa lub zakończy się błędem. Oczekujące zadanie może już zawierać kroki wyboru ścieżki.
4. Wybierz krok, aby sprawdzić czas, komponent, czynność i dostępne szczegóły. Model zadania dotyczy tego wykonania. **Inspektor** otworzy pełną diagnostykę wskazanego ID.

Nie każda rozmowa, operacja modułu lub pozycja kolejki tworzy ślad. Jeśli ślad jest niedostępny, sprawdź identyfikator i uprawnienia. Jeśli stan zadania oraz śladu są sprzeczne, odśwież dane przed podjęciem działania.

## Jak przerwać zadanie

**Przerwij zadanie** dotyczy jednego powiązanego zadania. Przed potwierdzeniem sprawdź tytuł i ID. Wycofanie się z okna potwierdzenia pozostawia zadanie bez zmian. Serwer ponownie sprawdza uprawnienia i aktualny stan kolejki. Trwające zadanie wymaga aktywnego uchwytu do anulowania.

Jeśli w czasie potwierdzania zadanie już się zakończyło, jego wynik pozostaje zachowany. Po przekroczeniu czasu oczekiwania odśwież dane i sprawdź wynik przed kolejną próbą. Status **Przerwane** wymaga zapisanej przyczyny przerwania. Starszy błąd bez takiej przyczyny pozostaje błędem.

## Konfiguracja przepływu

Zakładka pokazuje aktywne środowisko modelu, wybrane ustawienia efektywne oraz stany usług. Przy błędzie jednej sekcji pozostałe są nadal dostępne. Identyfikatory środowisk zawierające adresy są zastępowane skrótem.

Sprawdź źródło nazwy dostawcy. Jawne `ACTIVE_PROVIDER` lub konkretna nazwa w `LLM_SERVICE_TYPE` opisują skonfigurowanego dostawcę. W trybie hybrydowym lokalna Ollama i Google w `HYBRID_CLOUD_PROVIDER` mogą współistnieć. Ostrzeżenie o rozbieżności środowiska dotyczy aktualnego odczytu. Starsze zadanie mogło korzystać z innego modelu.

Zmiany wprowadzisz w `/models` lub `/config`.

## Historia zmian

Filtruj operacje konfiguracyjne według wyniku. Udany plan oznacza pomyślną walidację. Sprawdź wynik zastosowania zmian, aby ustalić ich skutek. Częściowe zastosowanie i wycofanie zmian to odrębne wyniki operacji.

Dziennik przechowuje w pamięci bieżącego procesu domyślnie do 1000 wpisów łącznie dla wszystkich typów zasobów. Po restarcie lista może być pusta. Historia obejmuje wyłącznie operacje zarejestrowane przez usługę sterowania. Zmiany z innych paneli i przerwania zadań mogą się w niej nie pojawić. Ten widok nie umożliwia cofania zmian.

Szczegóły kontraktów znajdziesz w [dokumentacji API Przepływów](WORKFLOW_CONTROL_PLANE_API.md).
