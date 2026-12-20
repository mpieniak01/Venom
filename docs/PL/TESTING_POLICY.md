# Polityka testów

Ten dokument jest nadrzędnym źródłem zasad testowania: od codziennej pracy lokalnej, przez gotowość do PR, po walidację pod wydanie.

Bazowe wymagania bezpieczeństwa i kontroli są opisane w `docs/PL/SECURITY_POLICY.md`.


## Drabina testów (od najszybszych do najbardziej restrykcyjnych)

### Poziom 1: Codzienna praca lokalna (codziennie)

Cel: bardzo szybki feedback w trakcie implementacji.

Przed dopisaniem nowych testów sprawdź, czy wymagane pakiety są dostępne w aktualnym środowisku oraz czy są zgodne z polityką zależności CI-lite.

Z katalogu głównego bieżącego worktree uruchom test zmienionego zachowania w przypisanym środowisku. Przykładową ścieżkę zastąp ścieżką lub identyfikatorem odpowiedniego testu.

```bash
.venv/bin/python -m pytest -q tests/test_nazwa.py
```

Gdy zmieniasz frontend, dodaj:

```bash
npm --prefix web-next run lint
```

### Poziom 2: Gałąź gotowa do PR (obowiązkowo przed push)

Cel: szybka walidacja zbliżona do bramek PR.

Uruchom jedną komendę:

```bash
make pr-fast
```

Niezależny check kontraktów architektury (również uruchamiany w `pr-fast`):

```bash
make architecture-drift-check
```

Niezależny check kontraktów lane'ów testowych (również uruchamiany w `pr-fast`):

```bash
make test-lane-contracts-check
```

Kanoniczny check taksonomii testów (również uruchamiany w `pr-fast`):

```bash
make test-catalog-check
```

Regeneracja kanonicznego katalogu po większych refaktorach/rename testów:

```bash
make test-catalog-sync
```

Synchronizacja plików grup pytest z katalogu:

```bash
make test-groups-sync
```

Weryfikacja, że grupy są zsynchronizowane (brak ręcznego dryfu):

```bash
make test-groups-check
```

Upewnij się, że hooki są zainstalowane dla `pre-commit` i `pre-push`:

```bash
make install-hooks
```

Zakres:

- wykrywanie zmienionych plików względem `origin/main` (lub `PR_BASE_REF`)
- backend fast lane: compile check + architecture drift guard + guard kontraktów lane'ów + guard katalogu testów + audit CI-lite + bramka pokrycia zmienionych linii
- frontend fast lane (tylko gdy zmieniono `web-next/**`): lint + unit CI-lite

Kontrakt nazewnictwa lane/group:

- `config/pytest-groups/fast.txt` jest kanoniczną listą szybkiego zakresu backendu.
- Używaj nazewnictwa `fast` w komendach/grupach. `config/pytest-groups/light.txt` pozostaje przestarzałym aliasem kompatybilności do `fast.txt` i nie powinien być edytowany niezależnie.

Kontrakt architektoniczny routerów (backend):

- Routery `venom_core/api/routes/*` powinny być cienką warstwą HTTP i delegować logikę operacyjną do `venom_core/services/*`.
- Test `tests/test_api_routes_import_guard.py` blokuje nowy dryf warstwowy (`routes -> core/infrastructure`) oraz niekontrolowane importy efektów ubocznych.
- Przy dekompozycji routera dopisz testy dla nowego modułu service (gałęzie success/error/retry), aby utrzymać pokrycie zmian po ekstrakcji.

Minimalny kontrakt testów dla runtime selection (Chat + Models):

- backend: `tests/test_llm_runtime_activation_api.py` (aktywacja runtime + walidacja provider/model),
- backend: `tests/test_llm_runtime_options_api.py` (snapshot kontraktu `/api/v1/system/llm-runtime/options`),
- frontend: `web-next/tests/use-runtime.test.ts` (mapowanie opcji runtime/model po stronie panelu Models),
- frontend: `web-next/tests/chat-send-helpers.test.ts` (regresja przepływu wysyłki i przełączenia runtime).

Repozytorium Academy zawiera testy katalogu modeli treningowych i własnego UI. Wspólny kontrakt opcji runtime nadal sprawdza Venom.

- backend: `tests/academy_rest/test_academy_models_module.py` (klasyfikacja `source_type/cost_tier`, sortowanie `priority_bucket`, dynamiczna `runtime_compatibility`),
- backend: `tests/test_llm_runtime_options_api.py` (kontrakt `model_catalog.trainable_models` w `/api/v1/system/llm-runtime/options`),
- backend: `tests/academy_rest/test_academy_api_contracts.py` (guard aktywacji adaptera przy niekompatybilnym runtime),
- frontend: `web-next/tests/academy-training-picker.test.ts` (sekcje i kolejnosc pseudo-selecta: local -> cloud free -> cloud other),
- frontend: `web-next/tests/cockpit-i18n-and-inspector-utils.test.ts` + testy chat selectora (regresja komunikatow i blokad adapter/runtime).

Pełny kontrakt routerów oraz widoków uruchamia CI modułu Academy.

- backend: `tests/academy_rest/test_academy_models_module.py` utrzymuje klasyfikację `model_catalog.trainable_models`, gating rodzin runtime i zasady kanonicznych metadanych adaptera,
- backend: `tests/academy_rest/test_academy_api_contracts.py` utrzymuje kontrakty end-to-end Academy (`training`, `self-learning`, aktywacja/dezaktywacja adaptera, structured errors),
- backend: `tests/academy_rest/test_academy_self_learning_routes.py` utrzymuje mapowanie błędów self-learning do `reason_code`,
- frontend: `web-next/tests/academy-training-picker.test.ts` i `web-next/tests/self-learning-ui.component.test.tsx` utrzymują jawną semantykę wyboru `server + model + base_model`,
- frontend: `web-next/tests/self-learning-panel-error.test.tsx` i `web-next/tests/academy-api.test.ts` utrzymują structured błędy w UI,
- frontend/browser: [Academy Playwright smoke](https://github.com/mpieniak01/venom-module-academy/blob/codex/academy-extraction-pr2/web-next/tests/academy-smoke.spec.ts) utrzymuje kanoniczny flow `repo_readmes -> canonical adapter metadata -> activate -> chat`.

Zasady:

- testy nie mogą utrwalać fallbacku do `ACADEMY_DEFAULT_BASE_MODEL`, `LAST_MODEL_*` ani `LLM_MODEL_NAME` jako poprawnego zachowania Academy,
- adapter bez kanonicznego `metadata.json` jest nieważnym artefaktem i w testach powinien być reprezentowany jako stan blocked/removed, nie repairable,
- Chat, Training i Self-learning muszą wyprowadzać wybór runtime/modelu z `/api/v1/system/llm-runtime/options`, a nie z oddzielnych hardcodowanych fixture.

Kontrakt skip dla precondition środowiska (197B):

- Dla testów wymagających działających usług stan środowiska musi być klasyfikowany reason-code:
  - `stack_not_started`
  - `stack_degraded`
  - `runtime_model_unavailable`
- `stack_not_started` i `stack_degraded` oznaczają niespełniony precondition środowiska, a nie regresję produktu:
  - preflight E2E zwraca ścieżkę skip (stan diagnostyczny mapowany na skip),
  - funkcjonalne testy E2E wykonują skip, gdy runtime/model nie jest gotowy,
  - testy backendowe wymagające żywego stacka używają `@pytest.mark.requires_stack` i wykonują skip przy braku precondition.
- Czerwony test (`fail`) jest zarezerwowany dla regresji funkcjonalnej przy spełnionym precondition (`ready`).

Model taksonomii testów (źródło kanoniczne: `config/testing/test_catalog.json`):

- `domain`: zakres domenowy/systemowy (np. `academy`, `workflow`, `providers`, `runtime`)
- `test_type`: `unit`, `route_contract`, `service_contract`, `integration`, `perf`, `gate`
- `intent`: regression/contract/gate/security/performance
- `legacy_targeted`: historyczne testy typu PR-gate/coverage-wave; muszą mieć przypisaną domenę

Kontrakt jednego źródła prawdy:

- `config/testing/test_catalog.json` jest kanonicznym źródłem metadanych testów i uprawnień lane.
- `config/testing/test_catalog.yaml` pozostaje symlinkiem kompatybilności do `test_catalog.json` dla starszych narzędzi.
- Pliki grup pytest są generowane/synchronizowane z katalogu (`make test-groups-sync`).
- Ręczna edycja wygenerowanych grup nie jest wspierana; używaj komendy sync.

Przy dodawaniu nowego testu (`tests/**/test_*.py`) uruchom:

```bash
make test-catalog-sync
make test-groups-sync
make test-catalog-check
make pr-fast
```

### Poziom 3: Jakość pod PR (obowiązkowo przed merge)

Cel: zgodność z wymaganiami CI i Sonar.

Minimalny zestaw przed `PR-ready` (kopiuj 1:1):

```bash
pre-commit run --all-files
mypy venom_core
make check-new-code-coverage
```

Kontrakt bramek vs telemetrii:

- `make check-new-code-coverage` to gate blokujący merge.
- `make test-intelligence-report` to telemetria/trend i nie blokuje merge.
- `make check-new-code-coverage-diagnostics` to opcjonalna diagnostyka manualna (pomocniczy output, bez roli gate).

Domyślna bramka pokrycia:

- diff base: `origin/main`
- minimalne pokrycie zmienionych linii: `80%`

Przydatne opcje:

```bash
NEW_CODE_CHANGED_LINES_MIN=80 make check-new-code-coverage
NEW_CODE_DIFF_BASE=origin/main make check-new-code-coverage
NEW_CODE_AUTO_INCLUDE_CHANGED=1 make check-new-code-coverage
```

Opcjonalny lekki raport intelligence (wpływ czasu testów + kandydaci flaky):

```bash
make test-intelligence-report
```

Raport dopisuje punkt trendu do `test-results/sonar/test-intelligence-history.jsonl`.
Skalibrowane domyślne progi (zadanie 179):
- `TEST_INTEL_SLOW_THRESHOLD=1.8` (próg kandydata do demotion z ci-lite)
- `TEST_INTEL_FAST_THRESHOLD=0.1` (próg kandydata do promotion z new-code)
- `TEST_INTEL_MIN_TESTS_PROMOTION=3` (ogranicza szum dla bardzo małych plików)

Przykład ręcznego override:

```bash
TEST_INTEL_SLOW_THRESHOLD=2.0 TEST_INTEL_FAST_THRESHOLD=0.08 make test-intelligence-report
```

Zachowanie runu new-code coverage:

- bazowe grupy testów: `config/pytest-groups/ci-lite.txt` + `config/pytest-groups/sonar-new-code.txt`
- automatyczne dołączanie testów zmienionych/powiązanych jest domyślnie aktywne (`NEW_CODE_AUTO_INCLUDE_CHANGED=1`)
- wzorzec auto-include dla zmienionych testów: `tests/**/test_*.py`
- resolver listy: `scripts/resolve_sonar_new_code_tests.py` (selekcja katalogowa + metadane: `selection_reason`, `domain`, `legacy_targeted`)
- źródło sync grup: `scripts/sync_pytest_groups_from_catalog.py` (`test_catalog.json` -> `ci-lite/new-code/fast/long/heavy`)
- gdy lokalnie nie ma `ripgrep` (`rg`), resolver używa fallbacku Python (bez blokowania runu)
- w CI backend-lite doinstalowuje `ripgrep` dla szybszego wyboru i czytelnych logów

Kontrakt deterministyczności (dlaczego to nie flakuje):

- PR do `main` używa `NEW_CODE_TIME_BUDGET_SEC=90` jako miękkiego budżetu szacowanego kosztu testów opcjonalnych; testy obowiązkowe pozostają wybrane. Main generuje pełny raport backendowy Sonara.
- `config/coverage-file-floor.txt`: testy-kotwice dla floor są zawsze dołączane.
- `ripgrep` (`rg`) w CI: stabilny i szybki resolver + czytelne logi.
- `scripts/check_test_catalog.py` dodatkowo waliduje grupy release (`fast/long/heavy`) względem uprawnień lane w katalogu.
- Lokalny guard (`make test-catalog-check`, uruchamiany w `make pr-fast`) blokuje nowe/zmienione testy zostawione wyłącznie w `release` lane.
- Ten guard jest celowo lokalny (na GitHub CI jest wyłączony), żeby łapać błąd wcześniej i nie generować szumu na pipeline po push.

Jak sprawdzić pokrycie lokalnie przed push:

```bash
make check-new-code-coverage
```

Na wyjściu sprawdzaj:

- werdykt changed-lines (`changed-lines coverage`)
- werdykt floor per plik (`OK: coverage floors passed for ... files`)
- artefakty: `test-results/sonar/python-coverage.xml`, `test-results/sonar/python-junit.xml`

Szybki triage (gdy gate failuje):

- fail changed-lines coverage: dołącz brakujące testy lub włącz `NEW_CODE_AUTO_INCLUDE_CHANGED=1`.
- fail coverage floors: brakuje testów-kotwic dla modułu z `config/coverage-file-floor.txt`.
- lokalnie brak `rg`: log pokaże fallback; przy rozjeździe z CI doinstaluj `ripgrep`.

Snapshot jakości (referencja, 2026-02-28):

- Sonar new-code coverage: `90.22%` (wymagane: `>=80%`)
- Sonar overall coverage: `86.9%`
- Quality Gate: `Passed`

### Poziom 4: Walidacja pod wydanie (gdy potrzebna)

Cel: wyższa pewność dla większych zmian lub przed release.

Backend:

```bash
make pytest
```

`make pytest` uruchamia grupy backendu w kolejności `fast` -> `long` -> `heavy`.
Domyślnie używa odpowiednio 4, 2 i 1 workera. Te wartości nie są jeszcze
potwierdzonym optimum dla każdego obciążenia hosta.

- `fast` i `long` wykluczają `performance` oraz `manual_llm`; `heavy` dopuszcza
  symulowane przypadki performance. Wszystkie grupy wykluczają oznaczone testy
  live, direct runtime oraz Docker i korzystają z listy `manual-long-running.txt`.
- `make test-group-plan` pokazuje pliki, filtry i workery bez wykonania testów.
  Pojedyncze grupy uruchamiają `make test-group-fast`, `make test-group-long`
  oraz `make test-group-heavy`. Wynik zawiera czas ścienny każdej grupy,
  JUnit i `summary.json` w `test-results/test-groups/run-*`.
- Raport podaje liczbę wybranych/wykonanych przypadków i pominięć pytest;
  nie zna liczby przypadków wykluczonych selektorem. `unknown` w inwentarzu nie
  jest dowodem, że test nie korzysta ze sprzętu ani procesów potomnych.
- `PYTEST_FAST_WORKERS`, `PYTEST_LONG_WORKERS`, `PYTEST_HEAVY_WORKERS`,
  `PYTEST_TEST_TIMEOUT_SECONDS` i `PYTEST_GROUP_TIMEOUT_SECONDS` przyjmują
  dodatnie liczby. Zachowany jest zewnętrzny `PYTEST_ADDOPTS`.

Dla GitHub PR do `main` backend uruchamia `check-new-code-coverage` z miękkim
budżetem selekcji 90 s na szacowane koszty plików. Baseline, zakwalifikowane
zmienione i bezpośrednio powiązane testy oraz kotwice progów pokrycia są
obowiązkowe, nawet gdy przekroczą ten budżet. Budżet nie jest limitem czasu
ściennego całej bramki ani gwarancją wykonania w 10 minut. Próg 80% pokrycia
zmienionych linii i progi poszczególnych plików pozostają bez zmian; fallback
może dobrać dodatkowe testy. Push na `main` oraz ręczne uruchomienie CI na
`main` generują pełny raport backendowy Sonara; osobna regresja symulowana
obejmuje główne grupy po pushu na `main` i według harmonogramu.

Testy fizyczne są domyślnie pomijane. Ich jawne uruchomienie wymaga istniejącego
lokalnego Venoma, gotowości właściwych zasobów i najwyżej jednego workera;
bezpośrednie testy modelu bez host admission pozostają zablokowane. Fizyczne
E2E przez panel jest pomijane do czasu potwierdzenia powiązania panelu z API.
Stan i przyczyny pominięć należy raportować oddzielnie od zaliczonych przypadków.
Pominięty lub częściowy profil E2E zwraca kod 2, a pełne powodzenie kod 0.

Manualne testy operatora dla LLM:

```bash
make test-llm-manual
```

Manualne testy wydajności:

```bash
make test-perf
```

Audyt czasu long/heavy (>120s):

```bash
make test-duration-audit
```

Frontend:

```bash
npm --prefix web-next run build
npm --prefix web-next run test:e2e
```

Pakiet raportów Sonar:

```bash
make sonar-reports
```

Artefakty:

- `test-results/sonar/python-coverage.xml`
- `test-results/sonar/python-junit.xml`
- `web-next/coverage/lcov.info` (`npm --prefix web-next run test:unit:coverage`)

Scenariusze performance/latency:

- `docs/PL/TESTING_CHAT_LATENCY.md`
- `npm --prefix web-next run test:perf`
- `pytest tests/perf/test_chat_pipeline.py -m performance`
- `./scripts/run-locust.sh`

Uwagi:
- Testy konfiguracji środowiska oraz testy obciążeniowe/latency LLM są manualne (nie są częścią automatycznej regresji).
- Bramki regresyjne mają potwierdzać deterministyczne zachowanie produktu, a nie przepustowość benchmarkową.

## CI i Sonar (referencja)

Wymagane bramki na PR:

- Forbidden Paths Guard (job CI `forbidden-paths`)
- Architecture drift guard (job CI `architecture-drift-guard`)
- Backend lite (pytest): kontrakty lane + guard katalogu/grup + smoke readonly preprod + gate changed-lines coverage
- Frontend lite (lint): lint + unit CI-lite
- OpenAPI Contract (export + TS codegen)
- Quick validator (syntax + CI-lite deps)
- SonarCloud Scan (bugi, podatności, utrzymywalność, duplikacje)
- Sonar importuje LCOV z testów jednostkowych i komponentowych rdzenia. Zakres określa `web-next/.c8rc.json`. Moduły opcjonalne są poza pomiarem.

## Kryteria jakości i typowe obszary wpadek

To są najczęściej powracające problemy jakościowe w repo i wskaźniki, którymi je mierzymy.

### 1) Błędy bezpieczeństwa

Typowe wpadki:

- logowanie danych sterowanych przez użytkownika w route'ach backendu
- regexy podatne na backtracking (DoS)
- nieprzejrzane Security Hotspots w Sonar

Wskaźniki:

- Sonar `Security Hotspots Reviewed`: cel `100%` w zakresie PR
- Sonar `Vulnerabilities` i `Bugs`: brak nowych `Critical/High`

### 2) Kod spaghetti / zbyt złożone ścieżki

Typowe wpadki:

- wysoka złożoność kognitywna (`brain-overload`)
- długie drzewa warunków w route'ach i orkiestracji
- mieszanie walidacji, logiki i mapowania odpowiedzi w jednej funkcji

Wskaźniki:

- Python complexity check: `ruff check venom_core --select C901`
- heurystyczny audyt ślepego kodu (Python): `make audit-dead-code`
- próg Sonar dla Cognitive Complexity na funkcję: `<= 15`
- brak nowych `Critical` maintainability w zakresie PR

### 3) Zbyt głębokie zagnieżdżenia

Typowe wpadki:

- głęboko zagnieżdżone bloki/callbacki obniżające czytelność i testowalność

Wskaźniki:

- brak nowych otwartych issue Sonar o nadmiernym zagnieżdżeniu w zakresie PR
- preferowanie guard clauses / early return przy refaktorze

### 4) Słabe pokrycie new code

Typowe wpadki:

- testy przechodzą, ale zmienione linie są niepokryte
- nowe testy nie trafiają do lekkiej grupy Sonar

Wskaźniki:

- lokalna bramka changed-lines: `make check-new-code-coverage`
- minimalny próg wymuszony: `NEW_CODE_CHANGED_LINES_MIN=80` (domyślnie)
- rekomendowany bufor przed push: `>= 80%`
- referencyjna gałąź Sonar dla new-code: `main` (`sonar.newCode.referenceBranch=main`)
- polityka triage anomalii: `docs/PL/QUALITY_FALSE_GREEN_TRIAGE.md`

### 5) Rozjazd optional dependencies w CI-lite

Typowe wpadki:

- test importuje opcjonalną paczkę, której nie ma w środowisku CI-lite
- brak paczki kończy się `ERROR`/`FAILED` zamiast jawnego `skipped`
- nowy test trafia do runu bez zdefiniowanej polityki zależności

Wskaźniki:

- testy z opcjonalną biblioteką używają `pytest.importorskip(...)`, jeśli dependency nie jest obowiązkowe dla CI-lite
- lekkie zależności systemowe pomocne dla szybkich bramek (np. `ripgrep`) są instalowane w jobie CI-lite
- backend-lite pokazuje jawne `skipped` (a nie import error) dla testów optional-dependency

## Procedura triage dla dead-code (audyt heurystyczny)

Stosuj, gdy `make audit-dead-code` albo `make audit-dead-code-full` raportuje znaleziska.

Kontrakt środowiska dla narzędzi:
- uruchamiaj wyłącznie z repozytoryjnego virtualenv: `source .venv/bin/activate`
- ścieżka vulture jest manualna (bez gate CI): `make audit-dead-code-vulture-install`
- nie instaluj globalnych pakietów Pythona poza `.venv`

1. Potwierdź, czy symbol faktycznie jest nieużywany:
- wyszukaj odwołania w repo (`rg "<nazwa_symbolu>"`)
- sprawdź ścieżki dynamiczne (dekoratory, lookup po stringu, mapy pluginów/rejestry)
2. Jeśli symbol jest faktycznie martwy, usuń go w tym samym PR.
3. Jeśli musi pozostać, dodaj możliwie wąski wyjątek do `config/dead_code_allowlist.txt`:
- preferuj regułę dokładną `path/to/file.py:symbol`
- wildcard `dir/*:symbol` stosuj tylko, gdy to uzasadniona grupa równoważnych przypadków
4. Każdy wpis allowlisty musi mieć krótkie uzasadnienie w opisie PR (owner + warunek usunięcia wyjątku).
5. Ten audyt nie jest samodzielnym blockerem release; jest sygnałem do review. Blokujemy tylko potwierdzone defekty lub naruszenia polityk.
6. Dla wyjątków specyficznych dla vulture używaj `config/dead_code_vulture_allowlist.txt` (`path.py:symbol`, `dir/*:symbol` albo `path.py:line`).
7. `make audit-dead-code-full` jest narzędziem manualnym operatora; nie jest domyślną bramką CI.

### Matryca komend audytu dead-code

Ta matryca rozróżnia ścieżkę heurystyczną od ścieżki vulture.

| Komenda | Ścieżka skryptu | Heurystyka | Vulture | Hard gate CI |
| --- | --- | --- | --- | --- |
| `make audit-dead-code` | `scripts/dev/dead_code_audit.py` | Tak | Nie | Nie |
| `make audit-dead-code-vulture-install` | instalacja pip w `.venv` (`vulture==2.14`) | Nie | Nie | Nie |
| `make audit-dead-code-full` | `scripts/dev/dead_code_audit.py --with-vulture` | Tak | Tak | Nie |

Dodatkowe zasady:
- uruchamiaj z repozytoryjnego virtualenv: `source .venv/bin/activate`
- brak globalnej instalacji pakietów Pythona
- allowlisty:
  - heurystyka: `config/dead_code_allowlist.txt`
  - vulture: `config/dead_code_vulture_allowlist.txt`

## Polityka artefaktów testowych

Nie commitujemy artefaktów wyników testów.

Ignorowane wg polityki:

- `**/test-results/`
- `perf-artifacts/`
- `playwright-report/`
- lokalne artefakty Sonar generowane przez `make sonar-reports`

## Definition of Done (bramki jakości)

Zmiana jest `Done` dopiero po przejściu wszystkich bramek dla zakresu PR:

1. Szybka bramka PR lokalnie:
   - `make pr-fast`
2. Statyczna jakość:
   - `pre-commit run --all-files`
   - `mypy venom_core`
   - `ruff check venom_core --select C901` (brak naruszeń złożoności w zmienionym zakresie)
3. Bramka pokrycia new code:
   - `make check-new-code-coverage`
   - changed-lines coverage `>= 80%`
4. Bramka SonarCloud na PR:
   - brak nowych `Critical/High` bugów/podatności
   - brak nowych otwartych blockerów maintainability w zakresie PR
   - Security Hotspots w zakresie PR przejrzane (`100%`)
5. Gdy zmieniasz frontend:
   - `npm --prefix web-next run lint`
   - `npm --prefix web-next run test:unit:ci-lite`

## Polityka Optional Dependencies (CI-lite)

Stosuj poniższą regułę dla testów uruchamianych przez `make check-new-code-coverage`:

1. Doinstaluj paczkę w CI-lite, gdy jest lekka i szeroko przydatna dla szybkich bramek.
2. Użyj `pytest.importorskip("package")`, gdy paczka jest ciężka, środowiskowa lub opcjonalna z założenia.
3. Brak opcjonalnej paczki nie może wywracać backend-lite surowym import error.

Przykłady aktualnie egzekwowane:

- `tests/test_mcp_manager.py` używa `pytest.importorskip("mcp")`
- `tests/test_model_discovery.py` używa `pytest.importorskip("bs4")` w ścieżce scrapingowej
- job backend-lite instaluje `ripgrep` dla `scripts/resolve_sonar_new_code_tests.py`

## Wspólna regresja przed publikacją poprawek

Przy równoległych poprawkach runtime, testów i interfejsu przypisz workerom rozłączne pliki. Jeden koordynator odpowiada za wspólne metadane testów i integrację Git. Przed commitem zatrzymaj wszystkie zapisy plików śledzonych: pre-commit może tymczasowo odłożyć także niezapisane w commicie zmiany innego workera.

Po celowanych testach każdej spójnej zmiany wykonaj regresję połączonego commitu przed publikacją gałęzi wydania:

- `make pr-fast`, `mypy venom_core`, kontrolę katalogu/grup i backendowy zestaw odpowiadający main (`make sonar-reports-backend`). Pominięte testy zależne od środowiska raportuj osobno.
- Lint, TypeScript, wszystkie testy jednostkowe i komponentowe frontendu, build i odpowiednie scenariusze Playwright. CSS sprawdzaj w prawdziwej przeglądarce: jasny/ciemny motyw, wąski/szeroki ekran i fokus klawiatury. Asercje nazw klas nie potwierdzają zgodności wyglądu.
- Zgodność publicznych aliasów, obsługę Promise/błędów callbacków, kolejność SSE, budżety timeout i migawki stanu podczas `await`. Zachowaj sekwencyjny retry/backoff, jeśli następna operacja zależy od poprzedniej.

Przy rozdzielaniu złożonych asercji zachowaj każdy pierwotny warunek. Dane niezwiązane z oczekiwanym wyjątkiem przygotuj przed `pytest.raises`, aby tylko właściwa operacja mogła spełnić test. Fixtures i `monkeypatch` mają przywracać stan globalny; celowo dodany atrybut musi zniknąć przy teardown.

Zapisz testowaną rewizję, polecenia, rzeczywiste kody wyjścia i pominięcia środowiskowe. Potwierdź zgodność końcowego drzewa wydania z drzewem integracji. Bramki usługi wymagają obsługiwanego kontekstu PR; sam upload, niedostępna bramka i pominięty zestaw nie oznaczają PASS. Uwagi reguł chroniących rzeczywisty kontrakt wymagają indywidualnych dowodów zamiast globalnych wyłączeń lub obniżania progów.
