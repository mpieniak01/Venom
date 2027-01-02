# Przewodnik dla agentów kodujących

To polskie tłumaczenie [kanonicznego przewodnika](../CODING_AGENT_GUIDE.md). Zacznij od [AGENTS.md](../../AGENTS.md), a potem przeczytaj sekcje właściwe dla zadania. [Katalog agentów systemowych](SYSTEM_AGENTS_CATALOG.md) opisuje agentów uruchamianych przez aplikację.

## Zasady bazowe

- Wprowadzaj małe zmiany, które łatwo przetestować i sprawdzić. Obsługuj błędy jawnie i sprawdzaj ją testami w miarę możliwości.
- Utrzymuj poprawność typów (`mypy venom_core`). Rozwiązuj istotne problemy zgłoszone przez Sonar i Snyk.
- Przed edycją ustal gałąź, dokument zadania i objęte nim komponenty. Przed zmianą interfejsu lub dokumentacji sprawdź rzeczywiste źródło danych.
- Uruchamiaj polecenia z katalogu głównego bieżącego worktree. Korzystaj ze środowiska przypisanego do tego checkoutu.
- Domyślnie odpowiadaj po polsku, chyba że użytkownik lub format wymaga innego języka.

## Worktree i zależności

Sprawdź `git rev-parse --show-toplevel` i `git status --short --branch`. Poniższe polecenia uruchom z katalogu głównego bieżącego worktree.

```bash
.venv/bin/python --version
.venv/bin/python -m pytest --version
```

Bezpośrednie wywołanie interpretera działa także w osobnych sesjach powłoki. `.venv` w worktree może być dowiązaniem do współdzielonego środowiska. Sprawdź cel dowiązania przed instalacją lub aktualizacją pakietów. Dla profilu aplikacji użyj [instrukcji Linux lub WSL2](../../README.md#quick-start-on-linux-or-wsl2), a do przygotowania świeżego środowiska CI-lite polecenia `make ci-lite-bootstrap`. Przy zmianach frontendu uruchom `npm --prefix web-next ci`, gdy brakuje zależności lub zmienił się lockfile. W CI uwzględnij też wymagania konkretnego zadania.

W WSL z systemd API i Web działają w oddzielnych zakresach pamięci z limitami odpowiednio 7 GiB i 4 GiB RAM oraz bez swapu. Każdy niezależny zakres testowy ma limit 4 GiB RAM. Uwzględnij całkowity budżet pamięci podczas uruchamiania testów równolegle.

## Kolejność walidacji

Szczegóły walidacji lokalnej, PR i wydania opisuje [polityka testów](TESTING_POLICY.md).

1. Uruchom najmniejszy test zmienionego zachowania. Dla Pythona użyj `.venv/bin/python -m pytest -q`, podając rzeczywisty plik lub identyfikator testu. Przy zmianie frontendu użyj `make test-web-unit` lub `make test-web-e2e`, jeśli zakres obejmuje przebieg od początku do końca.
2. Przy zmianach kodu Pythona lub testów uruchom odpowiednie kontrole `make test-catalog-check`, `make test-groups-check` i `make check-new-code-coverage-diagnostics`. Przy dodawaniu testów zastosuj protokół rejestracji poniżej.
3. Przed zakończeniem zmian obejmujących dowolny plik spoza Markdowna uruchom `make pr-fast`. Szersze kontrole dla PR lub wydania wykonaj zgodnie z [polityką testów](TESTING_POLICY.md).

Przy zadaniu odczytowym lub zmianach wyłącznie w plikach `*.md` można pominąć bramkę. Hook kończący sesję GitHub sprawdza commity względem wspólnego przodka z `PR_BASE_REF` (domyślnie `origin/main`), zmiany w indeksie i katalogu roboczym oraz nieignorowane pliki poza kontrolą wersji. Jeśli Git nie ustali wspólnego przodka, hook uruchomi bramkę, ponieważ wyjątku nie da się potwierdzić.

## Błędy bramki

Usuń błędy w zakresie zadania, ponów odpowiedni test i uruchom ponownie `make pr-fast`. Bramka obejmuje pokrycie zmienionych linii. Do diagnostyki pokrycia służy również samodzielne `make check-new-code-coverage`.

Szybka bramka PR i hook kończący sesję domyślnie używają `ENV_FILE=/dev/null`, dzięki czemu testy symulowane korzystają z ustawień domyślnych kodu. Ustaw jawnie `ENV_FILE`, aby wybrać inną konfigurację testową. Dla testów smoke zależnych od środowiska wybierz jawnie właściwy profil.

Przy potwierdzonym blokerze środowiskowym hooka kończącego sesję GitHub zastosuj udokumentowaną ścieżkę `HARD_GATE_ENV_BLOCKER=1`. Podaj niedziałające polecenie, przyczynę i wpływ w ryzykach lub ograniczeniach PR. Niezaliczoną bramkę zgłoś jako blokadę.

## Raport końcowy

Podaj polecenia i ich wyniki, pokrycie zmienionych linii z `make pr-fast` oraz znane ryzyka i pominięcia wraz z uzasadnieniem. Dla pominiętej bramki oznacz pokrycie jako `N/A`. Opis PR przygotuj według [szablonu](../../.github/pull_request_template.md).

## Bramka Coverage: dlaczego "testy zielone" nadal może failować

`make pr-fast` sprawdza changed-lines coverage względem diffa (`origin/main`), a nie tylko sam status testów.

Gdy coverage gate failuje mimo dopisanych testów:

1. uruchom `make check-new-code-coverage-diagnostics`,
2. sprawdź spójność katalogu i grup:
   - `make test-catalog-check`
   - `make test-groups-check`
3. gdy potrzeba, zsynchronizuj:
   - `make test-catalog-sync`
   - `make test-groups-sync`

Fail `check-file-coverage-floor` jest blokujący. Nie klasyfikuj go jako „stary problem” bez jawnej reprodukcji na czystym `origin/main`.

Triage coverage-floor (wymagany, minimalny):

1. uruchom pełny `make pr-fast` (bez ścieżki decyzyjnej opartej tylko o `grep/head`),
2. potwierdź próg w `config/coverage-file-floor.txt`,
3. odtwórz wynik na czystym `origin/main`,
4. jeśli `origin/main` przechodzi, bieżący diff jest regresją i trzeba go naprawić.

Antywzorce:

1. `git stash && make ... | grep ... | head ...` jako dowód,
2. teza „to stary problem” bez reprodukcji na czystym main.

## Protokół Rejestracji Nowych Testów (obowiązkowy)

Przy dopisywaniu nowych testów dla zmienionego kodu wykonaj w tym samym PR:

1. dodaj plik testu w `tests/`,
2. zarejestruj test w `config/testing/test_catalog.json`,
3. dla pokrycia changed-code ustaw lane:
   - `primary_lane: "new-code"`
   - `allowed_lanes: ["new-code", "ci-lite", "release"]`
4. uruchom `make test-groups-sync`,
5. potwierdź obecność testu w `config/pytest-groups/sonar-new-code.txt`,
6. uruchom `make check-new-code-coverage-diagnostics`.

Znany pitfall (krytyczny):

1. `make pr-fast` uruchamia selekcję nowego kodu z `NEW_CODE_EXCLUDE_SLOW_FASTLANE=1`.
2. Pliki pasujące do slow-patternów z `scripts/resolve_sonar_new_code_tests.py` mogą zostać wycięte z selekcji coverage.
3. Aktualne slow-patterny ścieżek zawierają m.in. `integration` i `benchmark`.
4. Jeśli test ma brać udział w changed-code coverage, unikaj tych tokenów w nazwie/ścieżce testu.

Wymagana konwencja nazewnictwa nowych testów:

1. Używaj neutralnych nazw, np. `tests/test_coding_run_service.py`.
2. Unikaj tokenów slow-pattern w nazwie/ścieżce:
   - `benchmark`
   - `integration`
3. Jeśli test został już dodany z blokującym tokenem, zrób rename w tym samym PR.

Minimalna checklista walidacyjna (kolejność obowiązkowa):

```bash
make test-groups-sync
make test-groups-check
rg "tests/test_<new_name>\\.py" config/pytest-groups/sonar-new-code.txt
make check-new-code-coverage-diagnostics
make pr-fast
```

Zasada interpretacji:

1. Jeśli testu nie ma w `sonar-new-code.txt`, nie przechodź do `make pr-fast`.
2. Najpierw popraw katalog/lane/nazewnictwo, potem uruchom checklistę ponownie.

## Zasada Świadomości Stosu CI

- Przed dodaniem/aktualizacją testów dla CI-lite sprawdź, jakie zależności i narzędzia są dostępne w stosie CI-lite.
- Używaj `requirements-ci-lite.txt`, `config/pytest-groups/ci-lite.txt` oraz `scripts/audit_lite_deps.py` jako źródła prawdy.
- Jeśli test wymaga opcjonalnej paczki, której nie ma gwarantowanej w CI-lite, użyj `pytest.importorskip(...)` albo przenieś test poza lekką ścieżkę.

## Zasada i18n Komunikatów Użytkownika (obowiązkowa)

- Każdy komunikat widoczny dla użytkownika (labelki UI, przyciski, toasty, modale, błędy walidacji, błędy API pokazywane w UI, teksty empty-state) musi być realizowany przez klucze tłumaczeń, bez hardkodowanych stringów.
- Dla nowych lub zmienionych komunikatów trzeba dodać/uzupełnić tłumaczenia we wszystkich wspieranych językach: `pl`, `en`, `de`.
- Zachowuj spójny namespace kluczy i pełną parzystość między plikami locale (bez brakujących kluczy w jednym języku).
- Nie mergujemy zmian powodujących miks języków w UI przez fallback do hardkodu.

## Zmienne środowiskowe (pewne ładowanie)

Jeśli testy zależą od `.env.dev`, parsuj plik jako dane w procesie potomnym:

```bash
.venv/bin/python -m dotenv -f .env.dev run --no-override -- \
  .venv/bin/python -m pytest -q tests/test_nazwa.py
```

Nie wykonuj plików `.env` ani przykładów przez shellowe `source`. Ustawienia
poleceń mogą zawierać niecytowane spacje; shell wykona wtedy wartość jako komendę.

Dla smoke preprod używaj targetu `make`, który ustawia kontrakt środowiskowy:

```bash
make test-preprod-readonly-smoke
```

## Bezpieczne uruchamianie gate (obowiązkowe)

Aby uniknąć fałszywie zielonych raportów:

1. nie łącz `cd` i `make` przez `&` (używaj `&&`),
2. nie oceniaj statusu gate tylko po skróconym logu,
3. przy pipeline (`| tail`) włącz `pipefail` i sprawdź `PIPESTATUS[0]`.

Wzorzec rekomendowany:

```bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
make pr-fast
```

Wzorzec z `tail` (nadal poprawny):

```bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
make pr-fast 2>&1 | tail -n 200
test ${PIPESTATUS[0]} -eq 0
```

Ważne:

1. `... | tail ...` domyślnie zwraca status `tail`, nie komendy źródłowej.
2. Zawsze używaj `set -o pipefail` i sprawdzaj `PIPESTATUS[0]`, gdy log jest pipowany.

## Opcjonalny brief kontekstowy

Jeśli jest dostępny, przeczytaj `test-results/agent-context/preflight-brief.json` (lub `preflight-brief.md`), a następnie `brief.json`, żeby znaleźć grupy testów i polecenia bramek. Gdy brief jest przydatny, możesz wygenerować go przez `make agent-prep`. W razie rozbieżności pierwszeństwo ma bieżący stan repozytorium.

## Najczęstsze pułapki

- Trzymaj rozwój funkcji i niezwiązane poprawki w osobnych zakresach.
- Zapisuj artefakty w przeznaczonych do tego katalogach ignorowanych przez Git.
- Po błędzie bramki usuń przyczynę i powtórz najmniejszy odpowiedni test przed ponownym uruchomieniem bramki.
- Jeśli ta sama bramka zawiedzie dwa razy bez zmiany kodu lub środowiska, zgłoś potwierdzony bloker wraz z dowodami.
- Zapisuj w dokumentacji czynność, która zapobiega powtórzeniu problemu.

## GitHub Coding Agent i właściciel merge

W sesji GitHub Coding Agent pierwszy commit zrób po przygotowaniu pierwszego spójnego fragmentu. Preferuj od jednego do trzech commitów o konkretnym zakresie. Oceniaj postęp na podstawie zmian i wyników walidacji. Jeśli używasz subagentów, ogranicz ich uruchomienia do jednego na etap. Gdy dwie iteracje nie dadzą postępu w kodzie ani testach, zgłoś bloker. Przed przekazaniem pracy wykonaj odpowiednią walidację i podaj dokładne polecenia oraz wyniki. Właściciel merge sprawdza `make pr-fast` na końcowej wersji i scala po zaliczeniu wymaganych kontroli.

## Dokumentacja OpenAI i Codex

Korzystaj z oficjalnego OpenAI Docs MCP, gdy jest dostępny. W pozostałych sesjach sięgnij bezpośrednio do oficjalnej dokumentacji OpenAI. Zachowanie Venoma ustalaj w repozytorium. Rozbieżność między dokumentacją a implementacją zgłoś przed zmianą zachowania.

## Wiedza o danych treningowych

Przed analizą G01–G04 przeczytaj prywatny lokalny
`docs_dev/PL/DANE_TRENINGOWE.md`, jeśli jest dostępny, oraz
`data/training/README.md`. Jeżeli rzeczywiste hashe plików oraz schemat zgadzają
się z zapisem w `data/training/catalog/analyses/`, użyj istniejących ustaleń.
Zmiana modelu wymaga sprawdzenia nowego formatu, masek i protokołu, nie ponownego
pełnego profilowania tych samych źródeł. Przy zmianie danych audytuj zmieniony
zakres; nie nadpisuj zamrożonych wersji ani historycznych dowodów. Status
przygotowania materiału nie jest statusem treningu lub wdrożenia modelu.

## Trening zdalny

Dla treningu i ewaluacji na Vast użyj [checklisty startu i odzyskiwania](VAST_START_I_ODZYSKIWANIE.md). Ustal wymagania VM przed wyborem ofert i ponownie sprawdź dostępność przed utworzeniem maszyny. Operacje projektu wykonuj przygotowanym interpreterem RPC. Przed porównaniem GPU zweryfikuj środowiska z zapisem i tylko do odczytu. Zachowaj identyfikatory zamrożonych danych i zabezpieczone dowody prób. Przed zleceniem usunięcia maszyny przez operatora zweryfikuj lokalne artefakty, a po operacji zapisz potwierdzony stan. Instrukcje lokalnego stosu Venom/Rider dotyczą środowiska lokalnego.

## Ręczny test zero dostawcy (Vast / OpenRouter)

Każde uruchomienie rzeczywistego testu zero wymaga osobnego zlecenia operatora. Wyłącz go z automatycznych testów, bramek PR, CI i Sonar oraz ze startu, wdrożenia i kontroli po zmianie. Dostępne poświadczenia, budżet ani zakończenie pracy nie stanowią zlecenia. W testach automatycznych używaj atrap transportów lub dostawców. [Polityka testu zero](PROVIDER_TEST_ZERO_POLICY.md)

## Jakość i bezpieczeństwo

- [Polityka testów](TESTING_POLICY.md) i [polityka bezpieczeństwa](SECURITY_POLICY.md) określają kontrole lokalne, CI, SonarCloud i skanowanie zależności.
- [Ochrona gałęzi](../../.github/BRANCH_PROTECTION.md) zawiera wykaz wymaganych kontroli GitHub.
- [Hooki GitHub](../../.github/hooks/README.md), [profile agentów](../../.github/agents/), [konfiguracja środowiska Copilot](../../.github/workflows/copilot-setup-steps.yml) i [szablon zadania](../../.github/coding-agent-task-template.md) opisują pracę agenta GitHub.
- Szczegóły integracji zawierają [zarządzanie dostępem](../../.github/CODING_AGENT_ACCESS_MANAGEMENT.md) i [polityka MCP](../../.github/CODING_AGENT_MCP_POLICY.md).
- Przy wyborze komponentu skorzystaj z [architektury backendu](BACKEND_ARCHITECTURE.md) i [mapy repozytorium](TREE.md).

## Miejsce dokumentacji

W `docs/` opisuj działające funkcje, konfigurację, operacje, architekturę i wyniki pomiarów. Zakresy PR, notatki z recenzji, roadmapy i plany realizacji trzymaj lokalnie w `docs_dev/`.
