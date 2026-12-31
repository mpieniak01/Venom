# Przepływy i API sterowania

[Przewodnik operatora](THE_WORKFLOW_CONTROL.md) · [English](../WORKFLOW_CONTROL_PLANE_API.md)

## API ekranu Przepływy

Korzystaj z API pod tym samym adresem i portem co konsola. Odczyty wykonań uwzględniają reguły widoczności historii przed filtrowaniem i liczeniem. Konfiguracja oraz oba warianty audytu wymagają lokalnego dostępu operatora lub zweryfikowanego pośrednika. Udane odczyty mają nagłówek `Cache-Control: private, no-store`.

| Żądanie | Kontrakt |
| --- | --- |
| `GET /api/v1/workflow/executions` | `ExecutionListResponse` zawiera `items`, `counts`, `total`, `next_cursor`, `as_of` i `active_outside_range`. |
| `GET /api/v1/workflow/executions/{request_id}` | `ExecutionDetail` dotyczy dokładnie jednego UUID. Zwraca oba statusy źródłowe, `display_status`, `termination_reason`, `trace_stale`, kroki w kolejności zapisu, dostępne dane modelu i błędów oraz `task_id`, `can_abort` i `abort_block_reason`. |
| `POST /api/v1/queue/task/{task_id}/abort` | Jedyna operacja zapisu w Przepływach. Po potwierdzeniu użyj UUID powiązanego zadania. Serwer ponownie sprawdza dostęp operatora, źródło żądania, uprawnienia do zapisu i stan kolejki. Po każdej próbie odczytaj ponownie wykonanie i listę. |
| `GET /api/v1/workflow/configuration` | `FlowConfigurationResponse` zawiera `as_of`, `active_runtime`, `settings`, `services`, `warnings` i `section_errors`. |
| `GET /api/v1/workflow/control/audit?resource_type=config&view=summary` | `ControlAuditSummaryResponse` zawiera `entries`, `total_count`, `page` i `page_size`. Dziennik w pamięci procesu przechowuje domyślnie do 1000 wpisów. |

### Filtry i stan wykonań

- Przekaż daty ze strefą czasową. `from` włącza dolną granicę, `to` wyłącza górną. Dla dzisiejszego dnia przelicz obie lokalne północe na UTC.
- Tekst wyszukiwania przekaż wyłącznie w nagłówku `X-Flow-Search` jako UTF-8 z kodowaniem procentowym, do 128 znaków po odkodowaniu. Nie zapisuj go w adresie ani logach.
- Liczniki dotyczą widocznych wpisów po wyszukaniu i ograniczeniu czasu. Opcjonalny `status` zawęża `total` oraz stronę. Dostępne wartości to `PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`, `ABORTED`, `LOST`, `UNKNOWN` i `CONFLICT`.
- `limit` przyjmuje 1–100, domyślnie 30. Przekaż poprzedni `next_cursor` jako `cursor` przy tych samych filtrach. Sortowanie jest malejące po czasie utworzenia i UUID.
- Ukryte lub nieistniejące wykonanie daje 404, błędne filtry lub UUID dają 422, niedostępne źródło śladów daje 503.
- Przerwane zadanie zachowuje status `FAILED` i osobną przyczynę zakończenia. Zadanie oczekujące można przerwać przed startem, trwające wymaga aktywnego uchwytu do anulowania. Po błędzie lub przekroczeniu czasu oczekiwania ustal wynik przed kolejną próbą.

### Konfiguracja i historia zmian

Błąd pojedynczej sekcji jest wskazany w `section_errors` jako `runtime`, `settings` lub `services`. Pozostałe sekcje są dostępne. Dostawcę określa jawne `ACTIVE_PROVIDER`, konkretna nazwa w `LLM_SERVICE_TYPE` albo ustawienie chmury `HYBRID_CLOUD_PROVIDER` w trybie hybrydowym lub chmurowym. Samo ustawienie chmury nie generuje ostrzeżenia `provider_mismatch`. Niezależna kontrola środowiska zgłasza `runtime_drift`. Identyfikatory zawierające adres zastępowane są stabilnym skrótem.

Skrócony wpis audytu obejmuje ID operacji, czas, etykietę inicjatora, typ operacji, typ i ID zasobu, wynik, kod przyczyny oraz czas trwania. W `params` dopuszczalne są jedynie licznik `changes_count` oraz flagi `dry_run` i `confirm_restart`. Odpowiedź pomija bilety i treść wyjątków. Filtr `result` przyjmuje m.in. `success`, `failure`, `rejected`, `partial` i `cancelled`. Klient powinien obsługiwać również nowe wartości. Udane `plan` nie przesądza o wyniku `apply`.

Stronicowanie zaczyna się od `page=1`. Parametr `page_size` przyjmuje 1–100, domyślnie 50. Dostępne są także filtry `operation_type`, `resource_type` i `triggered_by`. Domyślny wariant `view=full` zachowuje pełne parametry i może zawierać bilety wykonania. Awaria dziennika zwraca HTTP 500 i `detail.reason_code=AUDIT_UNAVAILABLE`.

## API sterowania dla dotychczasowych klientów

Poniższe ścieżki mają prefiks `/api/v1/workflow/control`. Pozostają dostępne niezależnie od ekranu Przepływy. Do odczytu konkretnego żądania używaj opisanego wyżej endpointu wykonania.

### Tryby Zastosowania (Apply Modes)

| Tryb | Wartość | Opis |
|------|---------|------|
| HOT_SWAP | `hot_swap` | Zmiana zastosowana natychmiast bez restartu |
| RESTART_REQUIRED | `restart_required` | Zmiana wymaga restartu usługi |
| REJECTED | `rejected` | Zmiana odrzucona z powodu błędu walidacji |

## Endpointy

### 1. Planowanie Zmian (Plan)

**Endpoint:** `POST /plan`

Planuje zmiany konfiguracji i waliduje kompatybilność przed zastosowaniem.

### 2. Zastosowanie Zmian (Apply)

**Endpoint:** `POST /apply`

Aplikuje wcześniej zaplanowane zmiany używając biletu wykonania (execution ticket).

### 3. Stan Systemu (State)

**Endpoint:** `GET /state`

Zwraca stan systemu sterowania. Brak wskazanego żądania może spowodować wybór innego wpisu.

**Parametry zapytania:**
- `request_id` (opcjonalny) - jawny wybór targetu requestu.

Bez `request_id` backend stosuje fallback:
1. najnowszy aktywny request,
2. ostatni request,
3. brak aktywnego targetu.

**Sekcje odpowiedzi (204A):**
1. `system_state`
2. `meta`
3. `workflow_target`
4. `config_fields[]`
5. `runtime_services[]`
6. `execution_steps[]`
7. `graph.nodes[]` / `graph.edges[]`
8. `allowed_actions`

### 4. Brama akcji runtime

**Endpoint:** `POST /runtime/{service_id}/{action}`

Wspólna brama sterowania usługami runtime.

Dostępne akcje:
1. `start`
2. `stop`
3. `restart`

### 5. Brama operacji workflow

**Endpoint:** `POST /workflow/{request_id}/{operation}`

Wspólna brama operacji workflow dla wskazanego requestu.

Dostępne operacje:
1. `pause`
2. `resume`
3. `cancel`
4. `retry`
5. `dry_run`

## Macierz Kompatybilności

Control Plane waliduje kompatybilność między:

1. **Kernel × Runtime**
2. **Runtime × Provider**
3. **Provider × Model**
4. **Embedding × Provider**

Szczegóły pełnych payloadów JSON oraz przykłady odpowiedzi znajdują się w:
`docs/WORKFLOW_CONTROL_PLANE_API.md`.
