# Praca agentów w Venomie

Venom to aplikacja AI z backendem FastAPI, frontendami Next.js i niezależnymi modułami. To instrukcja dla agentów kodujących. Katalog agentów uruchamianych przez aplikację jest w [docs/SYSTEM_AGENTS_CATALOG.md](docs/SYSTEM_AGENTS_CATALOG.md) ([PL](docs/PL/SYSTEM_AGENTS_CATALOG.md)).

## Polecenia operatora

Operator ustala cel, zakres i moment zakończenia pracy. Agent realizuje zlecenie w ustalonym zakresie. Na polecenie przerwania natychmiast zatrzymuje pracę i odpowiada operatorowi. Nie wznawia jej bez nowego polecenia.

Przed zadaniem pytania sprawdź wcześniejsze odpowiedzi operatora. Nie żądaj ponownego potwierdzenia tych samych czynności przy niezmienionych warunkach. Pytaj tylko o brakujące informacje lub zmianę zakresu. Jeśli wykonanie jest zablokowane, od razu wskaż konkretną przyczynę, co wykonano i czego nie uruchomiono. Nie przedstawiaj odmowy narzędzia jako braku zgody operatora.

## Academy i polski czat

Dla zadań Academy zacznij od [instrukcji modułu](modules/venom-module-academy/AGENTS.md), jeśli moduł jest zainstalowany. To osobne repozytorium. Ustal jego stan niezależnie od hosta. Nazwa wtyczki Venom/Rider nie rozszerza zakresu na robota. Testy Academy korzystają wyłącznie z zaślepek.

## Kolejność pracy

1. Ustal właściwe repozytorium i worktree. Sprawdź `git rev-parse --show-toplevel`, `git status --short --branch` i zakres zadania. Na lokalnej instalacji z Windows używaj `wsl.exe -d Ubuntu-Venom -u ubuntu --cd /home/ubuntu/venom --exec <polecenie>`, podstawiając sprawdzony katalog worktree. W powłoce WSL sprawdź `id -un` przed zmianami w działającym stosie.
2. Przeczytaj sekcję przewodnika właściwą dla zadania. Wprowadzaj małe zmiany i zacznij walidację od testu zmienionego obszaru. Polecenia Pythona uruchamiaj z katalogu głównego bieżącego worktree przez `.venv/bin/python`, np. `.venv/bin/python -m pytest -q tests/test_nazwa.py`. Użyj rzeczywistej ścieżki testu.
3. Dla zmian spoza Markdowna przed zakończeniem uruchom `make pr-fast`. Audyt odczytowy i zmiany wyłącznie w plikach `*.md` mogą pominąć bramkę. Przy błędzie najpierw sprawdź przyczynę i powtórz test celowany. Potwierdzony bloker środowiskowy zgłoś zgodnie z przewodnikiem.
4. W raporcie podaj wykonane polecenia, wyniki, pokrycie zmienionych linii z bramki lub `N/A` z uzasadnieniem oraz znane pominięcia i ryzyka.

## Lokalny stos Venoma

Użytkownik udzielił stałej zgody na zatrzymywanie, uruchamianie, restartowanie i zmianę profilu lokalnego stosu na potrzeby diagnostyki, testów i eksperymentów. Obejmuje to krótką niedostępność panelu i pracę z samym backendem. W Ubuntu-Venom wykonuj te operacje wyłącznie jako `ubuntu`, bez dodatkowego pytania o zgodę. Do uruchomienia samego API użyj `/usr/local/bin/venom-full api`. Po teście przywróć wcześniej aktywny profil lub komponenty, chyba że zadanie wymaga docelowej zmiany.

Przez `/usr/local/bin/venom-full` uruchom `status`, `stack-plan` i `stack-stop-check STOP_SCOPE=api|web|all` przed zatrzymaniem odpowiedniego komponentu. Te kontrole są odczytowe. `stack-plan` porównuje flagi Chat 2.0 i Pilota z uruchomionym frontendem. `stack-stop-check` weryfikuje użytkownika, katalog, plik środowiska i właściciela listenera. Rozbieżność ustal przed wywołaniem `api-stop`, `web-stop` lub `stop`.

Lokalne `make pr-fast` w WSL obejmuje workery i ich potomków jednym limitem 4 GiB RAM, bez swapu, z limitem dwóch rdzeni i 15 minut. Druga bramka dla tego samego użytkownika nie wystartuje równolegle. Ścieżka do logu w `test-results/local-fast/` jest wypisywana na początku. Przed testem wymagającym własnego Webu zatrzymaj działający frontend przez sprawdzoną procedurę albo użyj istniejącego Webu. Standardowe lokalne E2E korzysta z istniejącego stosu.

Zachowaj działający wariant i jego konfigurację. Jawne `VENOM_VARIANT=venom` wyłącza Chat 2.0, również gdy `.env.dev` włącza go w domyślnym profilu. Po wdrożeniu sprawdź zmieniony panel i jego API oraz `/chat2` i `/chat2/pilot`, jeżeli były dostępne przed zmianą.

## Gdzie szukać szczegółów

- [Przewodnik agenta (EN, wersja kanoniczna)](docs/CODING_AGENT_GUIDE.md) i [tłumaczenie PL](docs/PL/CODING_AGENT_GUIDE.md).
- [Mapa repozytorium](docs/TREE.md) i [architektura backendu](docs/BACKEND_ARCHITECTURE.md).
- [Polityka testów](docs/TESTING_POLICY.md), [polityka bezpieczeństwa](docs/SECURITY_POLICY.md) i [wymagane kontrole GitHub](.github/BRANCH_PROTECTION.md).
- [Instrukcje specyficzne dla GitHub Copilot](.github/copilot-instructions.md).

Domyślny język odpowiedzi to polski. Użyj innego języka, gdy użytkownik o niego poprosi albo wymaga tego format.
