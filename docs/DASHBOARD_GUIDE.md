# Venom Dashboard – Launch Instructions

This document describes the Next.js dashboard (`web-next`).

See the [Avatar guide](AVATAR.md) for model imports, expressions, effects and recovery in `/avatar`.

In Full, open **Classic** next to the palette and language selectors in the top bar. On a phone, look next to Settings. Choose **Compact** for rectangular cards and tighter spacing. In [Chat 2.0](CHAT_2.md), use the header or **Options** on mobile. The browser remembers the style for the same site and port. Changing it preserves the palette, language and running application.

Detailed data sources, tests and SCC rules will be documented in the dedicated Frontend Next.js guide (translation in progress).
Inspector has two separate routes:
- Flow Inspector: `/inspector`
- Model Introspection: `/inspector/model-introspection`
Operational details: `docs/MODEL_INTROSPECTION_GUIDE.md`.

---

## 1. web-next (Next.js 16)

### 1.1 Requirements
- Node.js 20+
- Running FastAPI backend (`uvicorn main:app …`) – standard on port 8000
- `.env` environment in root directory (backend) + optional frontend variables (`NEXT_PUBLIC_*`)

### 1.2 Installation and Launch

```bash
npm --prefix web-next install          # one-time
npm --prefix web-next run dev          # http://localhost:3000 (proxy to API)
npm --prefix web-next run dev:turbo    # optional Turbopack mode
```

Stack presets (from repo root):

```bash
make start   # full dev stack: backend + web-next (webpack-safe dev) + active LLM runtime
make start2  # full dev stack: backend + web-next (turbopack) + active LLM runtime
```

Most important frontend environment variables:

```
NEXT_PUBLIC_API_BASE=http://localhost:8000          # when not using built-in proxy
NEXT_PUBLIC_WS_BASE=ws://localhost:8000/ws/events   # telemetry channel
API_PROXY_TARGET=http://localhost:8000              # Next rewriter target (dev)
```

### 1.3 Scripts

| Goal                                 | Command                                              |
|--------------------------------------|------------------------------------------------------|
| Production build                     | `npm --prefix web-next run build`                    |
| Serve build (`next start`)           | `npm --prefix web-next run start`                    |
| Turbopack smoke regression           | `npm --prefix web-next run test:dev:turbo:smoke:clean` |
| Playwright smoke (15 tests)          | `npm --prefix web-next run test:e2e`                 |
| Lint + types                         | `npm --prefix web-next run lint`                     |
| Translation validation               | `npm --prefix web-next run lint:locales`             |

### 1.4 Stack startup modes (recommended)
Use `Makefile` wrappers from repository root (`/home/ubuntu/venom`) to keep backend/frontend/runtime consistent.

```bash
make start                    # full stack (backend + frontend on webpack-safe dev + active LLM runtime)
make start2                   # full stack (backend + frontend on turbopack + active LLM runtime)
make stop                     # stop full stack
make status                   # runtime/process status
```

Light/targeted modes:

```bash
make api-dev                  # backend only (uvicorn --reload)
make web-dev                  # frontend only (webpack fallback)
make web-dev-turbo            # frontend only (turbopack, opt-in mode)
make web-dev-turbo-debug      # turbopack with extended debug logs
make test-web-turbo-smoke-clean # regression smoke for dev:turbo
```

Operational rule:
1. Keep one active `next dev` instance at a time to avoid `.next/dev/lock` conflicts.
2. For full stack launchers use `make start` (webpack-safe) by default; use `make start2` (turbopack) when you need Turbopack flow.

### 1.5 Structure
```
web-next/
├── app/ (Cockpit, Brain, Inspector, Strategy – server components)
├── components/ (layout, UI, overlays)
├── hooks/ (use-api.ts, use-telemetry.ts)
├── lib/ (i18n, formatters, api-client, app-meta)
├── scripts/ (generate-meta.mjs, prepare-standalone.mjs)
└── tests/ (Playwright smoke)
```

### 1.6 Notes
- Interface uses `useTranslation` (PL/EN/DE) and SCC – client components have `"use client"`.
- Real-time updates implemented by `usePolling` (fetch + refresh) and WebSocket (`useTelemetryFeed`).
- Bottom status bar and TopBar overlays have `data-testid`, enabling stable E2E tests.
- Build generates `public/meta.json` (version + commit) – used for environment verification in UI.
- Inspector available in `web-next` (`/inspector`) and renders Mermaid flows with zoom/pan. The separate model-introspection screen lives at `/inspector/model-introspection`.

### 1.7 Cockpit – Operational Panel
Most important blocks in Cockpit (web-next):
- **LLM Servers** – runtime selection (Ollama/vLLM/ONNX), model list for selected runtime, model activation.
- **Slash commands** – `/gpt`, `/gem`, `/<tool>` with autocomplete, forced routing and "Forced" badge.
- **Response language** – PL/EN/DE UI setting is passed to backend and used for result translation.
- **User feedback** – thumbs up/down on response, feedback logs and quality metrics (👍/👎).
- **Hidden prompts** – aggregation, filtering and activation of approved responses.
- **Learning logs** – preview of LLM-only records from `data/learning/requests.jsonl`.

### 1.8 Tools Quickstart
- See [TOOLS_USAGE_GUIDE.md](TOOLS_USAGE_GUIDE.md) for current slash-tool mapping, `forced_tool` routing behavior, and required web-search dependencies in `.venv`.

---

## License

Part of Venom Meta-Intelligence project
