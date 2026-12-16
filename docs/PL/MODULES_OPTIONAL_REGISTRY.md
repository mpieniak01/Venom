# Moduły Opcjonalne: Przewodnik Tworzenia i Utrzymania (PL)

Ten dokument opisuje uniwersalny, publiczny sposób tworzenia i operacji modułów opcjonalnych w Venom bez dopisywania importów na sztywno w `venom_core/main.py`.

## Gdzie znaleźć moduł w pełnym Venomie

Pierwsze sześć modułów pochodzi z osobnych repozytoriów. Zainstaluj wybrany moduł i sprawdź jego manifest. Dopisz pełną ścieżkę manifestu (`manifest:/ścieżka/do/module.json`) do `API_OPTIONAL_MODULES`, zachowując pozostałe aktywne wpisy. Ustaw odpowiednią flagę frontendu na `true` przed kompilacją. Po zmianie ustawień uruchom ponownie API i przebuduj frontend.

| Identyfikator | Adres | Flaga frontendu | Zastosowanie |
| --- | --- | --- | --- |
| `academy` | `/academy` | `NEXT_PUBLIC_FEATURE_ACADEMY` | Przygotuj dane i trenuj adaptery. |
| `brand_studio` | `/brand-studio` | `NEXT_PUBLIC_FEATURE_BRAND_STUDIO` | Oceń tematy i przygotuj wpisy do ręcznej publikacji. |
| `cooperation_lab` | `/cooperation-lab` | `NEXT_PUBLIC_FEATURE_COOPERATION_LAB` | Porównaj dwie sesje tego samego modelu w rozmowach i grach strategicznych. |
| `smart_home` | `/smart-life` | `NEXT_PUBLIC_FEATURE_SMART_HOME` | Steruj urządzeniami, scenami i telewizorem przez Home Assistant. Sprawdź historię aktywności. |
| `loona` | `/loona` | `NEXT_PUBLIC_FEATURE_LOONA` | Steruj robotem Loona. |
| `rider` | `/rider` | `NEXT_PUBLIC_FEATURE_RIDER` | Steruj ręcznie robotem Rider-Pi. |
| `module_example` | `/module-example` | `NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE` | Wypróbuj przykładowy moduł dołączony do repozytorium. |

Po włączeniu Smart Life w Chat 2.0 dostępny jest też [Pilot](STUDIO.md) pod adresem `/chat2/pilot`.

## 1. Cele projektu

- Utrzymać stabilność OSS core, gdy moduły są wyłączone.
- Umożliwić niezależny rozwój i wydawanie modułów.
- Egzekwować kompatybilność (`module_api_version`, `min_core_version`) podczas startu.
- Rozdzielić flagi backend i frontend.

## 2. Model rejestru

Obsługiwane jest jedno źródło modułów produktowych:
- zewnętrzny manifest z `API_OPTIONAL_MODULES`.
- core nie utrzymuje listy modułów "na sztywno".

Preferowany format wpisu (bez duplikowania danych z manifestu):

`API_OPTIONAL_MODULES=manifest:/home/ubuntu/venom/modules/<repo-modulu>/module.json`

Przykłady:
- `API_OPTIONAL_MODULES=manifest:/home/ubuntu/venom/modules/venom-module-example/module.json`
- `API_OPTIONAL_MODULES=manifest:/home/ubuntu/venom/modules/mod-a/module.json,manifest:/home/ubuntu/venom/modules/mod-b/module.json`

Uwaga:
- format legacy `module_id|module.path:router|...` nie jest już wspierany.
- brak lub niepoprawność manifestu izoluje dany wpis; core i inne moduły nadal startują.

## 3. Kontrakt kompatybilności

Core porównuje manifest modułu z:
- `CORE_MODULE_API_VERSION` (domyślnie `1.0.0`)
- `CORE_RUNTIME_VERSION` (domyślnie `1.11.0`; ABI modułów, niezależne od wersji aplikacji)
- `backend.data_policy` (wymagane):
  - `storage_mode=core_prefixed`
  - `mutation_guard=core_environment_policy`
  - `state_files=[...]` (lista nazw plików stanu modułu)

Jeśli manifest jest niepoprawny lub niespełniony jest kontrakt:
- dany moduł pozostaje nieaktywny z diagnostyką błędu; core i pozostałe moduły działają,
- wpis musi zostać poprawiony przed uruchomieniem.

## 4. Struktura modułu (jedyny wariant docelowy)

### 4.1. Moduł w osobnym repo (docelowy dla produktów)

Ustalona konwencja lokalizacji:
- katalog kolekcji modułów: `/home/ubuntu/venom/modules`
- każdy moduł jako osobne repo wewnątrz tej kolekcji

Przykład:
- `/home/ubuntu/venom/modules/venom-module-example`

```text
/home/ubuntu/venom/
├─ venom_core/                         # repo core
├─ web-next/                           # frontend core
│  ├─ app/
│  │  └─ [moduleSlug]/page.tsx         # dynamiczny host route modułów
│  ├─ lib/generated/
│  │  └─ optional-modules.generated.ts # auto-generated z module.json
│  ├─ scripts/
│  │  └─ generate-optional-modules.mjs # generator manifestów FE
│  └─ components/layout/
│     └─ sidebar-helpers.ts            # menu pobierane z manifestów modułów
└─ modules/                            # kolekcja repo modułów
   └─ venom-module-example/            # osobne repo modułu (najlepiej private)
      ├─ pyproject.toml
      ├─ README.md
      ├─ module.json                   # metadane modułu (id, wersje, entrypointy)
      ├─ venom_module_<slug>/
      │  ├─ __init__.py
      │  ├─ manifest.py               # metadane modułu (id, wersje, kompatybilność)
      │  ├─ api/
      │  │  ├─ __init__.py
      │  │  ├─ routes.py              # FastAPI router eksportowany do core
      │  │  └─ schemas.py             # Pydantic modele API modułu
      │  ├─ services/
      │  │  └─ service.py             # logika domenowa modułu
      │  └─ connectors/
      │     └─ github.py              # opcjonalne integracje (sekrety tylko z env)
      ├─ web_next/      # frontend modułu (separowany od core)
      │  ├─ page.tsx                   # główny ekran modułu (np. /module-example)
      │  ├─ components/
      │  │  └─ ModuleExamplePanel.tsx
      │  └─ api/
      │     └─ client.ts               # klient do /api/v1/module-example/*
      └─ tests/
         ├─ test_routes.py
         └─ test_service.py
```

W Venom core moduł jest tylko "podpinany":
- instalacja pakietu modułu (pip),
- rejestracja przez `API_OPTIONAL_MODULES`,
- włączenie flag.
- uruchomienie generatora FE (`node web-next/scripts/generate-optional-modules.mjs`).

Jak dodać nowy ekran modułu (w praktyce):
1. W repo modułu tworzysz ekran, np. `web_next_<module_id>/page.tsx`.
2. W `module.json` ustawiasz frontend:
   - `nav_path` (np. `/module-example`)
   - `feature_flag` (np. `NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE`)
   - `component_import` (import względny liczony od `web-next/lib/generated/optional-modules.generated.ts`, np. `../../../modules/venom-module-example/web-next/page`)
3. Generator odświeża `optional-modules.generated.ts`.
4. `web-next/app/[moduleSlug]/page.tsx` i menu pobierają konfigurację z generatora (bez ręcznych zmian route/menu w core).
5. Po wyłączeniu flagi ekran znika z nawigacji i nie jest dostępny przez URL.

I18n modułu (ważne):
- tłumaczenia modułu trzymamy w repo modułu (np. `web_next/i18n/pl.ts`, `en.ts`, `de.ts`),
- nie dopisujemy kluczy modułu do globalnych locale core (`web-next/lib/i18n/locales/*`),
- manifest modułu dostarcza etykiety nawigacji (`frontend.nav_labels`), więc menu działa bez zmian w core.

Wspólna operacja z jednej stacji developerskiej:
- `make modules-status` (status core + wszystkich repo modułów),
- `make modules-branches` (aktywne branche core + moduły),
- `make modules-pull` (pull --ff-only dla core + modułów),
- `make modules-exec CMD='git status -s'` (to samo polecenie w całym workspace).

### 4.2. Minimalny zestaw plików modułu (wymagany)

1. `api/routes.py` z obiektem `router`.
2. `api/schemas.py` z modelami request/response.
3. `services/service.py` z logiką modułu.
4. `pyproject.toml` (instalacja jako pakiet).
5. `README.md` z instrukcją env/flag.
6. Testy modułu (`tests/*`).

### 4.3. Opcjonalny provider rozmów

`backend.conversation_provider_import` może wskazywać import, np.
`venom_module_example.conversation:create_provider`. Fabryka otrzymuje aplikację
hosta po starcie modułu i zwraca provider z asynchronicznym
`handle(text, context) -> str | None`. Provider istnieje poza kernelem modelu;
wyłączenie modułu usuwa go z rejestru i zamyka jego zasoby.

Host tworzy niezmienny `ConversationContext` i wiąże go przez ContextVar.
Actor, urządzenie docelowe i deadline nie są argumentami LLM. Identyfikatory
rozmowy służą korelacji, a nie potwierdzaniu zgody operatora.

Opcjonalne hooki:

- Synchroniczny `accepts(text, context) -> bool`: szybkie dopasowanie tekstu bez
  ładowania modeli i aktuacji. Niedopasowany tekst przechodzi do zwykłego czatu,
  także po deadline tury. Provider bez tego hooka zachowuje kontrolę deadline dla
  każdego wywołania.
- Asynchroniczny `prepare(text, context)`: wiązanie zakresu bezpieczeństwa przed
  planowaniem lub ASR. Pusty tekst głosowy przygotowuje snapshot przed rozpoznaniem;
  nie jest zgodą na przyszłe polecenie.
- Asynchroniczny `urgent(text, context) -> str | None`: zaufana ścieżka operacji
  bezpieczeństwa przed klasyfikacją, np. STOP. Zwykłe `handle` pozostaje po kontroli
  polityki i respektuje jawnie wskazane `forced_tool`.
- Asynchroniczne `finish(context)` i `close()`: zwolnienie zasobów tury i modułu.
- Opcjonalny `list_tools()`: metadane typowanych narzędzi bez współdzielenia
  pluginów w globalnym kernelu.

Dopasowane polecenia używają pierwotnego monotonicznego deadline od utworzenia tury
(domyślnie 30 sekund), razem z czasem planowania i rozpoznawania mowy. Host nie
odnawia go po ASR ani inferencji. Wygasłe dopasowane polecenie kończy się
`conversation_deadline`; zwykły czat i TTS nie otrzymują nowego wspólnego timeoutu.
Sprzątanie działa także po wygaśnięciu z osobnym ograniczonym budżetem.
Anulowanie zadania hosta propaguje `CancelledError`; wyłączenie tylko providera
daje typowany błąd, który pozwala zakończyć status zadania i obsłużyć błąd głosu.
Deadline hosta ogranicza także provider, który tłumi anulowanie. Zadanie potomne
pozostaje śledzone do rzeczywistego zakończenia; jawne `drain()` odbiera wynik
sprzątania bez dodawania nieograniczonego oczekiwania do cyklu życia modułu.

Zarejestrowane providery rozmów wymagają transkrypcji przed generowaniem odpowiedzi.
Głos korzysta ze wspólnego silnika Whisper z jawną obsługą błędów i istniejącego
routingu hosta, także dla STOP przy wyłączonych zwykłych narzędziach providera.
Metadane zachowują wybrany dekoder i zapisują `decoder_effective=faster_whisper`,
`guarded_voice=true` oraz powód. Błąd ASR, cisza i anulowanie nie przechodzą do
natywnej generacji ani wykonania poleceń. STOP działa też bez starego agenta
operatora. Bez zarejestrowanych providerów natywna ścieżka z jednym `/v1/respond`
pozostaje bez zmian; wynik łącznej generacji modelu nigdy nie trafia do providerów.
Każda hostowa ścieżka STT używa `transcribe_checked` na znormalizowanych próbkach,
także po zmianie rejestracji providera podczas wyboru dekodera. Zakodowane audio
nie jest ponownie dekodowane przez transkrypcję pliku; błędy ASR pozostają jawne.

## 5. Cykl życia modułu (rekomendacja)

1. Rozwijaj moduł w osobnym repozytorium/pakiecie.
2. Publikuj artefakt instalowalny (wheel/source package).
3. Instaluj artefakt w środowisku runtime.
4. Rejestruj moduł przez `API_OPTIONAL_MODULES` wskazując `manifest:/.../module.json`.
5. Włącz flagę backendową.
6. Włącz flagę frontendową (jeśli moduł ma UI).
7. Zweryfikuj health i logi.
8. Rollback: wyłącz flagę lub usuń wpis z manifestu.

## 6. Module Example: status i przełączanie
`module_example` traktujemy jako moduł referencyjny platformy i kierujemy do pełnej separacji repo (`/home/ubuntu/venom/modules/venom-module-example`).
W praktyce operacyjnej obowiązuje model modułu zewnętrznego (4.1).

Włączenie backend:
- `FEATURE_MODULE_EXAMPLE=true`

Włączenie nawigacji frontend:
- `NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE=true`

Bazowa ścieżka API modułu:
- `/api/v1/module-example/*`

Bezpieczne wyłączenie:
- ustaw `FEATURE_MODULE_EXAMPLE=false` (backend off),
- ustaw `NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE=false` (ukrycie wpisu w UI),
- opcjonalnie usuń odpowiadający wpis z `API_OPTIONAL_MODULES`.

## 7. Runbook operacyjny (szybka lista)

1. Sprawdź flagi:
- backend: `FEATURE_*`
- frontend: `NEXT_PUBLIC_FEATURE_*`
2. Sprawdź manifest:
- `API_OPTIONAL_MODULES` wskazuje istniejące `module.json`.
- akceptowany jest tylko format `manifest:/.../module.json`.
3. Sprawdź import:
- `module.path:router` da się zaimportować w runtime.
4. Sprawdź kompatybilność:
- `MODULE_API_VERSION` i `MIN_CORE_VERSION` pasują do core.
5. Sprawdź logi:
- moduł załadowany/pominięty z jednoznacznym powodem.

## 8. Testy i quality gates

Minimalna walidacja platformy modułów:
- `tests/test_module_registry.py`
- `web-next/tests/sidebar-navigation-optional-modules.test.ts`

Wymagane hard gate dla zmian w kodzie:
- `make pr-fast`
- `make check-new-code-coverage`

## 9. Granica zakresu

Ten mechanizm dostarcza infrastrukturę modułową.
Nie przenosi prywatnej logiki biznesowej do OSS core.

## 10. Module Release Readiness (obowiązkowe)

Przed wydaniem modułu optional do środowiska współdzielonego:

1. Manifest:
- `module.json` zawiera `backend.data_policy`:
  - `storage_mode=core_prefixed`
  - `mutation_guard=core_environment_policy`
  - `state_files=[...]` (pełna lista plików stanu modułu).

2. Guard mutacji:
- endpointy mutujące modułu (`POST/PUT/PATCH/DELETE`) wywołują guard oparty o core (`ensure_module_mutation_allowed` lub równoważny adapter warstwy modułu).

3. Namespace storage:
- moduł zapisuje stan tylko przez ścieżki namespacowane względem polityki środowiskowej (`STORAGE_PREFIX`/`ENVIRONMENT_ROLE`), bez domyślnych globalnych ścieżek typu `/tmp/<moduł>`.

4. Walidacja:
- testy kontraktowe modułu i core przechodzą,
- `make pr-fast` przechodzi na repo core.

Handlery cyklu życia opcjonalnego routera muszą być async i współpracować z
anulowaniem. Synchroniczne on_startup/on_shutdown są odrzucane przed otwarciem
kontekstu modułu, z module_lifecycle_async_required. Nie są przenoszone do wątku,
który mógłby zmieniać zasoby po timeout. Należy zastąpić je async z ograniczonym
czasowo, nieblokującym I/O. Cykl życia samego core pozostaje bez zmian.

Publiczny kontrakt HTTP LAN, UUID przeglądarki i granica dostępu operatora:
[Wejście HTTP LAN](HTTP_LAN_ACCESS.md).
