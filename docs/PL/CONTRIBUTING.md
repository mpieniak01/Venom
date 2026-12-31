# Contributing to Venom 🧬

Dziękujemy, że chcesz pomóc w rozwoju projektu! Poniżej znajdziesz zasady, wskazówki i instrukcje, jak możesz się zaangażować.

## Spis treści

- [Jak zgłosić błąd / feature request](#how-to-report-bugs-or-request-features)
- [Jak zaproponować zmianę / kod](#how-to-contribute-code)
- [Standard commitów i formatowania](#code-style-and-commit-messages)
- [Testy i CI](#tests-and-ci)
- [Kod zachowania i etyka](#code-of-conduct)
- [Kontakt / pytania](#contact)

---

## How to report bugs or request features

- Sprawdź, czy podobny issue już istnieje.
- Jeśli nie — otwórz nowy issue, podając:
  - opis kroku do reprodukcji (jeśli to bug),
  - wersję Pythona i system,
  - opcjonalnie stack trace / logi,
  - oczekiwany rezultat vs. aktualny.

---

## How to contribute code

1. Sforkuj repo → utwórz branch `feat/`, `fix/` albo `chore/`.
2. Zrób zmiany, uruchom `make lint && make test` (lub lokalnie `pre-commit run --all-files && pytest`).
3. Dodaj tests / dokumentację, jeśli zmieniasz API / logikę.
4. Użyj standardowych commit-message (zobacz niżej).
5. Zrób PR — jeśli wszystko przejdzie, zmergujemy do `main`.

---

## Code style and commit messages

Używaj `make format` lub `ruff format --target-version py313`, aby zachować zgodność z formatterem pre-commit. Python 3.14 pozostaje celem lintowania i środowiska uruchomieniowego. Formatter zachowuje nawiasy przy grupach wyjątków.

- Kod w Pythonie: **PEP-8 / Black + Ruff + isort**.
- Przed commitem uruchom `pre-commit install`.
- Commit message:
  - format: `type(scope): krótki opis` (np. `feat(core): add orchestrator`)
  - typy: `feat`, `fix`, `chore`, `docs`, `test`, `refactor`.
  - pierwszy wiersz ≤ 50 znaków, potem pusta linia, potem szczegóły.

---

## Tests and CI

- Wszystkie zasady uruchamiania testów są opisane w `docs/PL/TESTING_POLICY.md`.
- Wszystkie nowo dodawane funkcjonalności muszą mieć testy (pytest).
- Testy wrzucamy do katalogu `/tests`.
- CI Lite na PR najpierw sprawdza szybkie bramki jakości (lint + wybrane testy unit).
- SonarCloud jest wymaganą bramką PR.
- Snyk jest uruchamiany okresowo, aby wychwytywać nowe CVE w zależnościach i kontenerach.

### Minimalny lokalny checklist przed PR

- `pre-commit run --all-files`
- `mypy venom_core`
- `make check-new-code-coverage`

---

## Code of Conduct

Wszyscy współpracownicy zobowiązują się do **szacunku, uprzejmości i konstruktywnej współpracy**.
Nie tolerujemy: hejtu, obelg, nękania, spamowania.
Jeśli coś Cię niepokoi — otwórz issue lub skontaktuj się bezpośrednio.

---

## Contact

Autor / Maintainer: **Mac_** (mpieniak01)
Email / kontakt w GitHub – przez Issues / Discussions.

Dzięki za wkład — każdy PR i pomysł pomaga rozwijać Venom!
