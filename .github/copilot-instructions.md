## Copilot Coding Agent — Minimal Operating Contract

Kolejność pracy i zasady walidacji są w [AGENTS.md](../AGENTS.md) i [przewodniku](../docs/CODING_AGENT_GUIDE.md). Poniższe reguły dotyczą GitHub Copilot.

1. Dla workspace Venom trzymaj local-first jako domyślny kontrakt:
   - start od `git status --short`, `git diff --stat` i `#codebase`,
   - traktuj local semantic index jako canonical knowledge base,
   - używaj `.github/agents/*` i `.github/prompts/*` jako jawnych kontraktów ról i promptow,
   - nie dokładaj drugiego, równoległego stosu wiedzy bez jawnej decyzji w planie.
2. Dla repo-truth intentow (`sprawdz status git`, `stan repo`, `git status`, `repo git`) aktywny agent ma najpierw wykonac handoff przez `agent` / `runSubagent` do `Venom Local-First Orchestrator` albo `Venom Full Agent`, a nie uruchamiac bezposrednio `terminal`; po powrocie zwraca evidence, nie plan ani liste komend.
3. Jeśli handoff lub tool nie jest dostępny, odpowiedz jawnie `tool_unavailable_or_unsupported_session` zamiast symulowac routing.
4. Domyslny jezyk odpowiedzi agenta w workspace Venom to polski; angielski uzywaj tylko gdy user poprosi albo dokument/format wymaga angielskiego.
