# Praca agentów w Venomie

Venom to aplikacja AI z backendem FastAPI, frontendami Next.js i niezależnymi modułami. To instrukcja dla agentów kodujących. Katalog agentów uruchamianych przez aplikację jest w [docs/SYSTEM_AGENTS_CATALOG.md](docs/SYSTEM_AGENTS_CATALOG.md) ([PL](docs/PL/SYSTEM_AGENTS_CATALOG.md)).

## Kolejność pracy

1. Ustal właściwe repozytorium i worktree. Sprawdź `git rev-parse --show-toplevel`, `git status --short --branch` i zakres zadania. Na lokalnej instalacji uruchamiaj polecenia projektu jawnie w Ubuntu-Venom, w bieżącym worktree.
2. Przeczytaj sekcję przewodnika właściwą dla zadania. Wprowadzaj małe zmiany i zacznij walidację od testu zmienionego obszaru. Polecenia Pythona uruchamiaj z katalogu głównego bieżącego worktree przez `.venv/bin/python`, np. `.venv/bin/python -m pytest -q tests/test_nazwa.py`. Użyj rzeczywistej ścieżki testu.
3. Dla zmian spoza Markdowna przed zakończeniem uruchom `make pr-fast`. Audyt odczytowy i zmiany wyłącznie w plikach `*.md` mogą pominąć bramkę. Przy błędzie najpierw sprawdź przyczynę i powtórz test celowany. Potwierdzony bloker środowiskowy zgłoś zgodnie z przewodnikiem.
4. W raporcie podaj wykonane polecenia, wyniki, pokrycie zmienionych linii z bramki lub `N/A` z uzasadnieniem oraz znane pominięcia i ryzyka.

## Gdzie szukać szczegółów

- [Przewodnik agenta (EN, wersja kanoniczna)](docs/CODING_AGENT_GUIDE.md) i [tłumaczenie PL](docs/PL/CODING_AGENT_GUIDE.md).
- [Mapa repozytorium](docs/TREE.md) i [architektura backendu](docs/BACKEND_ARCHITECTURE.md).
- [Polityka testów](docs/TESTING_POLICY.md), [polityka bezpieczeństwa](docs/SECURITY_POLICY.md) i [wymagane kontrole GitHub](.github/BRANCH_PROTECTION.md).
- [Instrukcje specyficzne dla GitHub Copilot](.github/copilot-instructions.md).

Domyślny język odpowiedzi to polski. Użyj innego języka, gdy użytkownik o niego poprosi albo wymaga tego format.
