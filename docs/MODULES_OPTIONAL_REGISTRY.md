# Optional Modules: Authoring and Operations Guide (EN)

This guide describes the universal public model for developing and operating optional modules in Venom, without hard-coded imports in `venom_core/main.py`.

## Finding a module in Full

The first six modules below come from separate repositories. Install the module and check its manifest before enabling it. Add its absolute manifest path (`manifest:/path/to/module.json`) to `API_OPTIONAL_MODULES` alongside the existing entries. Set the corresponding frontend flag to `true` before building the web app. Restart the API and rebuild the frontend after changing these settings.

| Module ID | Route | Frontend flag | What you can do |
| --- | --- | --- | --- |
| `academy` | `/academy` | `NEXT_PUBLIC_FEATURE_ACADEMY` | Prepare datasets and train adapters. |
| `brand_studio` | `/brand-studio` | `NEXT_PUBLIC_FEATURE_BRAND_STUDIO` | Rank topics and draft posts for manual publication. |
| `cooperation_lab` | `/cooperation-lab` | `NEXT_PUBLIC_FEATURE_COOPERATION_LAB` | Compare two sessions of the same model in conversations and strategy games. |
| `smart_home` | `/smart-life` | `NEXT_PUBLIC_FEATURE_SMART_HOME` | Manage Home Assistant devices, scenes and TV. Review activity history. |
| `loona` | `/loona` | `NEXT_PUBLIC_FEATURE_LOONA` | Control the Loona robot. |
| `rider` | `/rider` | `NEXT_PUBLIC_FEATURE_RIDER` | Control Rider-Pi manually. |
| `module_example` | `/module-example` | `NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE` | Try the sample module included in this repository. |

With Smart Life enabled, Chat 2.0 also offers [Remote](STUDIO.md) at `/chat2/pilot`.

## 1. Project goals

- Keep OSS core stable when modules are disabled.
- Enable independent module development and release cadence.
- Enforce compatibility (`module_api_version`, `min_core_version`) at startup.
- Separate backend and frontend feature flags.

## 2. Registry model

There is one supported source for product modules:
- external manifest entries from `API_OPTIONAL_MODULES`.
- core does not maintain a built-in hardcoded module list.

Preferred format (no config duplication from manifest):

`API_OPTIONAL_MODULES=manifest:/home/ubuntu/venom/modules/<module-repo>/module.json`

Examples:
- `API_OPTIONAL_MODULES=manifest:/home/ubuntu/venom/modules/venom-module-example/module.json`
- `API_OPTIONAL_MODULES=manifest:/home/ubuntu/venom/modules/mod-a/module.json,manifest:/home/ubuntu/venom/modules/mod-b/module.json`

Notes:
- legacy `module_id|module.path:router|...` format is no longer supported.
- missing or invalid optional manifests are quarantined per entry; core continues to start.

## 3. Compatibility contract

Core compares module manifest values with:
- `CORE_MODULE_API_VERSION` (default `1.0.0`)
- `CORE_RUNTIME_VERSION` (default `1.12.0`; module ABI, independent of the application version)
- `backend.data_policy` (required):
  - `storage_mode=core_prefixed`
  - `mutation_guard=core_environment_policy`
  - `state_files=[...]` (list of module state files)

If manifest is invalid or contract requirements are not met:
- the affected entry remains inactive with a public diagnostic reason,
- other modules and core remain available; authoring validation still reports the error.

The public HTTP LAN/browser helper and access boundary are documented in
[Trusted HTTP LAN entry](HTTP_LAN_ACCESS.md).

## 4. Module structure (target model only)

### 4.1. Module in a separate repository (target for products)

Required local workspace convention:
- modules collection directory: `/home/ubuntu/venom/modules`
- each module is its own repository inside that collection

Example:
- `/home/ubuntu/venom/modules/venom-module-example`

```text
/home/ubuntu/venom/
├─ venom_core/                         # core repository
├─ web-next/                           # core frontend
│  ├─ app/
│  │  └─ [moduleSlug]/page.tsx         # dynamic host route
│  ├─ lib/generated/
│  │  └─ optional-modules.generated.ts # auto-generated from module.json
│  ├─ scripts/
│  │  └─ generate-optional-modules.mjs # frontend manifest generator
│  └─ components/layout/
│     └─ sidebar-helpers.ts            # menu from module manifests
└─ modules/                            # module repository collection
   └─ venom-module-example/            # separate module repo (preferably private)
      ├─ pyproject.toml
      ├─ README.md
      ├─ module.json                   # module metadata (id, versions, entrypoints)
      ├─ venom_module_<slug>/
      │  ├─ __init__.py
      │  ├─ manifest.py               # module metadata helpers
      │  ├─ api/
      │  │  ├─ __init__.py
      │  │  ├─ routes.py              # FastAPI router exported to core
      │  │  └─ schemas.py             # Pydantic API schemas
      │  ├─ services/
      │  │  └─ service.py             # module domain logic
      │  └─ connectors/
      │     └─ github.py              # optional integrations (env secrets only)
      ├─ web_next/                     # module frontend (separate from core web-next)
      │  ├─ page.tsx                  # main module screen (e.g. /module-example)
      │  ├─ components/
      │  │  └─ ModuleExamplePanel.tsx
      │  ├─ i18n/
      │  │  ├─ pl.ts
      │  │  ├─ en.ts
      │  │  └─ de.ts
      │  └─ api/
      │     └─ client.ts
      └─ tests/
         ├─ test_routes.py
         └─ test_service.py
```

In Venom core, module integration should stay limited to:
- module package installation,
- module registration through `API_OPTIONAL_MODULES`,
- enabling feature flags,
- frontend generator run (`node web-next/scripts/generate-optional-modules.mjs`).

How to add a new module screen:
1. Create screen in module repo, e.g. `web_next_<module_id>/page.tsx`.
2. In `module.json` set frontend metadata:
   - `nav_path` (e.g. `/module-example`)
   - `feature_flag` (e.g. `NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE`)
   - `component_import` (relative import from `web-next/lib/generated/optional-modules.generated.ts`, e.g. `../../../modules/venom-module-example/web-next/page`)
3. Run generator to refresh `optional-modules.generated.ts`.
4. `web-next/app/[moduleSlug]/page.tsx` and navigation consume generated manifest (no manual core route/menu edits).
5. When flag is disabled, screen disappears from navigation and is unavailable by URL.

Module i18n (important):
- keep module translations in module repo (e.g. `web_next/i18n/pl.ts`, `en.ts`, `de.ts`),
- do not add module-specific keys to core global locales (`web-next/lib/i18n/locales/*`),
- use `frontend.nav_labels` in module manifest for localized navigation labels.

Single workstation operations:
- `make modules-status` (core + modules status),
- `make modules-branches` (active branches in core + modules),
- `make modules-pull` (`pull --ff-only` for core + modules),
- `make modules-exec CMD='git status -s'` (same command across workspace).

### 4.2. Minimal required module files

1. `api/routes.py` exposing `router`.
2. `api/schemas.py` with request/response models.
3. `services/service.py` with domain logic.
4. `pyproject.toml` (installable package metadata).
5. `README.md` with env/flag setup.
6. Module tests (`tests/*`).

### 4.3. Optional conversation provider

`backend.conversation_provider_import` may declare an import such as
`venom_module_example.conversation:create_provider`. The factory receives the
host app after module startup and returns a provider with async
`handle(text, context) -> str | None`. Providers remain outside the model kernel;
disabling their module unregisters and closes them.

The host owns the frozen `ConversationContext` and binds it through a ContextVar.
Actor, target device and deadline are not LLM arguments. Conversation identifiers
provide correlation, not operator authorization.

Optional hooks:

- Sync `accepts(text, context) -> bool`: cheap text prefilter with no model loading
  or actuation. Unmatched text falls through to ordinary chat, even after the turn
  deadline. Providers without this hook retain deadline checks for every call.
- Async `prepare(text, context)`: bind domain safety scope before planning or ASR.
  Empty voice text prepares a snapshot before recognition; it does not authorize
  a future command.
- Async `urgent(text, context) -> str | None`: trusted safety-only handling before
  classification, such as STOP. Ordinary handling stays after policy checks and
  respects an explicitly requested `forced_tool`.
- Async `finish(context)` and `close()`: release turn and module resources.
- Optional `list_tools()`: return typed tool metadata without global kernel
  plugin sharing.

Matched commands use the original monotonic deadline from turn creation
(30 seconds by default), including time spent planning or recognizing speech.
The host does not renew it after recognition or inference. Expired matched
commands fail with `conversation_deadline`; normal chat and TTS receive no new
blanket timeout. Cleanup still runs after expiry with its separate bounded budget.
Cancelling the host task propagates `CancelledError`; disabling only a provider
produces a typed provider error so task status and voice errors can complete.
The host deadline also bounds a provider that suppresses cancellation. Its child
task remains tracked until actual completion; explicit `drain()` observes cleanup
without adding an unbounded wait to the module lifecycle.

Registered conversation providers require transcription before generation. Voice
uses the shared checked Whisper engine and the existing host routing pipeline,
including emergency routing when a provider's ordinary tools are off. Metadata
preserves the selected decoder and records `decoder_effective=faster_whisper`,
`guarded_voice=true` and the reason. ASR errors, silence and cancellation do not
fall back to native generation or execute commands. Provider STOP also works
without a legacy operator agent. With no registered providers the native single
`/v1/respond` path is unchanged; combined model output is never routed to providers.
All host STT paths use `transcribe_checked` on normalized samples, including a
fallback chosen after provider registration changes. Encoded audio is not decoded
a second time through file transcription; ASR errors remain explicit.

## 5. Module lifecycle (recommended)

1. Develop module in separate repository/package.
2. Publish installable artifact (wheel/source package).
3. Install artifact in runtime environment.
4. Register module via `API_OPTIONAL_MODULES` using `manifest:/.../module.json`.
5. Enable backend feature flag.
6. Enable frontend feature flag (if UI exists).
7. Validate health and logs.
8. Roll back by disabling flag or removing module manifest entry.

## 6. Module Example: management and toggles

`module_example` is a reference module and should follow full separate-repo model (`/home/ubuntu/venom/modules/venom-module-example`).
Operationally, external module model (4.1) is the standard.

Enable backend:
- `FEATURE_MODULE_EXAMPLE=true`

Enable frontend navigation:
- `NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE=true`

Module API base path:
- `/api/v1/module-example/*`

Safe disable:
- set `FEATURE_MODULE_EXAMPLE=false` (backend off),
- set `NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE=false` (hide UI entry),
- optionally remove related entry from `API_OPTIONAL_MODULES`.

## 7. Operational runbook (quick checklist)

1. Check flags:
- backend: `FEATURE_*`
- frontend: `NEXT_PUBLIC_FEATURE_*`
2. Check manifest:
- `API_OPTIONAL_MODULES` points to existing `module.json`.
- only `manifest:/.../module.json` format is accepted.
3. Check import path:
- `module.path:router` is importable in runtime.
4. Check compatibility:
- `MODULE_API_VERSION` and `MIN_CORE_VERSION` match core.
5. Check logs:
- module is loaded/skipped with explicit reason.

## 8. Testing and quality gates

Minimum module platform verification:
- `tests/test_module_registry.py`
- `web-next/tests/sidebar-navigation-optional-modules.test.ts`

Required hard gates for code changes:
- `make pr-fast`
- `make check-new-code-coverage`

## 9. Scope boundary

This mechanism provides modular infrastructure only.
It does not move private/business logic into OSS core.

## 10. Module Release Readiness (mandatory)

Before releasing an optional module to a shared environment:

1. Manifest:
- `module.json` contains `backend.data_policy`:
  - `storage_mode=core_prefixed`
  - `mutation_guard=core_environment_policy`
  - `state_files=[...]` (complete list of module state files).

2. Mutation guard:
- mutating module endpoints (`POST/PUT/PATCH/DELETE`) call a core-based guard (`ensure_module_mutation_allowed` or equivalent module-layer adapter).

3. Storage namespace:
- module writes state only through environment-policy namespaced paths (`STORAGE_PREFIX`/`ENVIRONMENT_ROLE`), without default global paths like `/tmp/<module>`.

4. Validation:
- module and core contract tests pass,
- `make pr-fast` passes in the core repository.

Optional router lifecycle handlers must be async and cooperate with cancellation.
Synchronous on_startup/on_shutdown handlers are rejected before entering the module
context, with module_lifecycle_async_required; they are never moved to host threads
that could continue changing resources after a timeout. Convert these callbacks to
async implementations with bounded nonblocking I/O. Core lifecycle is unchanged.
