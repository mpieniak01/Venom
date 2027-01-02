# chat_operator - Chat Operator Instruction

## Purpose

`chat_operator` is the operator-facing contract for Venom chat workflows. It keeps chat-specific behavior, state, tools, configuration, and lifecycle management out of the general operator manual.

Use this document when you need the operational answer to:

- which chat surfaces Venom exposes,
- which tools the chat can use,
- where chat/session configuration lives,
- how to manage runtime and session state,
- which `make` targets are the supported control surface.

## Quick start

Use this sequence when you want to start the Copilot chat workflow in Venom:

1. Start the local-first runtime:
   ```bash
   make local-first-start MODEL=qwen2.5-coder:7b
   ```
2. Confirm that the runtime is up:
   ```bash
   make local-first-status
   ```
3. Use the local Copilot lane for a normal chat turn:
   ```bash
   make local-first-codex MODEL=qwen2.5-coder:7b PROMPT='Powiedz tylko OK.'
   ```
4. Use the repo-truth lane when the answer must reflect the live repository state:
   ```bash
   make local-first-repo-truth-agent MODEL=qwen2.5-coder:7b PROMPT='Przeanalizuj stan repo i podaj kolejny krok.'
   ```
5. If you need the full runtime contract, continue in `CHAT_SESSION.md`.

Rule of thumb:

- use `local-first-codex` for a regular chat turn,
- use `local-first-repo-truth-agent` when the answer depends on `git status` / `git diff`,
- if you intentionally want `qwen3.5:9b`, install it first in Ollama and pass `MODEL=qwen3.5:9b`,
- keep VS Code Agent-mode on the local-first model contract (`chat.model=qwen3.5:9b`, `chat.utilityModel=qwen3:4b`),
- use `CHAT_SESSION.md` when you need routing, session, or lifecycle detail.

## Venom Agent (`@venom-agent`)

`@venom-agent` is the local VS Code chat participant from `tools/vscode-chat-executor`.
It runs a bounded agentic loop over workspace-local tools:

- `venom_git_status` for read-only git commands,
- `venom_search_code` for ripgrep-based code search,
- `venom_read_file` for line-based file context,
- `venom_exec_safe` when `venom.execution.allowExec=true`.

Behavior notes:

- `venom_git_status` accepts git commands outside the short allowlist after explicit modal confirmation.
- `venom_exec_safe` is opt-in and limited to `pytest`, `ruff check`, `mypy`, `npm test`, and the documented Makefile test targets exposed through `make local-first-help` such as `test`, `test-web-unit`, `test-web-e2e`, `test-web-turbo-smoke`, and `test-web-turbo-smoke-clean`.
- `@venom-agent` is useful for repo-truth, search, and narrow test/lint execution, but it is not a general unrestricted shell.

## Copilot Agent troubleshooting (raw JSON instead of tool execution)

- Ensure `chat.tools.terminal.autoApprove` allows safe read-only git commands (`git status`, `git diff --shortstat`, `git branch --show-current`, `git rev-parse --short HEAD`).

Symptom:

- chat answer shows payload-like JSON such as `{\"name\":\"run_command\", ...}` instead of tool result.

Meaning:

- current chat session is not performing a real tool invocation loop for this turn/model/mode.
- handoff cards in the UI are only suggestions after a response; they are not proof that a subagent actually ran.
- a real delegation must show up in Agent Debug Log / Chat Debug View as an `agent` or `runSubagent` event, followed by returned evidence.

Required operator fix in VS Code session:

1. Ensure the chat is in `Agent` mode (not Ask-only path).
2. Open the tools picker and enable the required tools for this request.
3. Use the workspace local-first model contract for Agent mode:
   - `chat.model=qwen3.5:9b`
   - `chat.utilityModel=qwen3:4b`
4. For `check git status` use `single-command policy`:
   - run only `git status --short --branch` once,
   - do not use `/create-prompt`, `/explain`, or command lists,
   - return command output first, then at most one short next-step line.
5. Re-run the turn with an explicit instruction:
   - `Use subagent handoff now. Delegate repo-truth to Venom Local-First Orchestrator, and only return the subagent evidence.`
6. If the answer still contains raw JSON payload, open:
   - Agent Debug Log,
   - Chat Debug View,
   and verify whether a real tool call was invoked or skipped.

Keep in mind that `@venom-agent` is not limited to the short read-only git allowlist:

- out-of-allowlist git commands can still run after explicit confirmation,
- arbitrary shell execution stays gated behind `venom.execution.allowExec=true` and the narrow safe-exec subset.

If tools are skipped:

- treat the turn as `tool_unavailable_or_unsupported_session`;
- do not accept pseudo-command JSON as a valid result.

## What the chat operator handles

The [chat capabilities catalog (Polish)](PL/UMIEJETNOSCI_CZATU.md) covers Wikipedia, weather, news, calculations and the Full agent tools.

| Surface or intent | What it does | Notes |
| --- | --- | --- |
| Cockpit chat | General assistant conversation in the UI | Default conversational surface |
| `@venom-agent` | Local VS Code participant backed by `tools/vscode-chat-executor` | Workspace-local tools, bounded tool loop, and optional safe exec |
| `GENERAL_CHAT` | Repo state, API scope, docs and scripts analysis | Routes to the LLM unless a tool is required |
| Memory actions | `recall()` and `memorize()` through `MemorySkill` | Used for user preferences and persistent facts |
| Calendar actions | `read_agenda()` and `schedule_task()` through `GoogleCalendarSkill` | Optional, not a primary chat topic |
| Session lifecycle | Session continuity, reset, and persistence | Uses `session_id` and session store files |
| Chat modes | `Direct`, `Normal`, `Complex` | See `CHAT_SESSION.md` for routing details |
| Session hygiene | Summary and memory retention rules | See `MEMORY_LAYER_GUIDE.md` for the memory model |
| Repo analysis | `git status`, `git diff`, branch state, API contract scope | Default operator scenario |
| Docs and script remodeling | Documentation and script changes aligned with the contract | Preferred analysis/remodel workflow |

### Standalone greetings

With personality enabled, a standalone greeting such as “Good morning” can use
a local reply in a new Direct or local Studio Normal conversation. The same
rule applies to the transcript in the existing voice pipeline. The selected
language and style determine the reply, which is saved in the thread without
calling the model. A greeting accompanied by a request, or typed during an
existing conversation, goes through the usual reply path so the previous
instructions stay available. When the native Omni text adapter is selected,
Direct uses its route, including requests pinned by configuration hash alone.
With OpenRouter selected, ordinary Direct greetings go to that provider.

### Calculator in Studio Normal

In local Studio Normal with notes off, type a command such as `Kalkulator: (4 × 13 + 3 × 7) zł`. Venom saves the result `73 zł` in the session history. The command accepts one arithmetic expression and an optional unit. For a fresh one-line correction, enter the revised expression. In the same session you can also ask to adjust or reformat a previous calculation. Studio uses the user-provided values in the active calculation and asks which item, quantity, unit price, or discount basis changed when the correction is ambiguous. The calculator runs locally without calling the model or public sources.

Local Studio Normal with notes off also accepts Polish descriptions. For example, `Rachunek: 2 koce po 15 zł i 3 lampy po 6 zł.` returns an itemized total of 48 zł. In the same conversation, `Zmień cenę lampy z 6 zł na 5 zł.` changes the total to 45 zł. Entering `Wycofaj lampy z rachunku.` leaves 30 zł. Each line needs a product name, an integer quantity and a unit price in PLN. Missing prices, ambiguous scope and delivery charges need clarification. Studio can calculate an explicit discount on a known subset of tickets, for example `Kalkulator: sześć biletów po 17 zł, dwa z nich mają zniżkę po 4 zł. Jaki koszt razem?`. Other discount descriptions may need clarification. Start a complete replacement list with `Nowy rachunek:`. A follow-up such as `Lampy jednak kosztują po 5 zł. Podaj nową sumę.` changes only the named unit price and preserves the other quantities and prices.

### Explicit tools and conversational facts

Use `/kalkulator (7 + 3) × 4` for arithmetic and `/wiki Grąd` for the introduction to an exact Polish Wikipedia article. Studio Normal also recognizes standalone arithmetic and short calculation questions. Wikipedia requires network access. The article extract stays in Polish.

Ask what Venom can do to open application-specific help. When a follow-up refers to facts supplied in the session, the chat uses relevant user statements from the retained history within the runtime context budget. Explicitly enabled notes still contribute when requested. A general research question uses the regular routing.

In orchestrated chat, ordinary questions such as “What is a square?” go to the conversation agent (`KNOWLEDGE_SEARCH`). Requests classified as `FILE_OPERATION` go to the file agent. To select the file agent explicitly, use the `/file` prefix. For a read-only workspace listing in automatic mode, quote the directory, as in `Wypisz pliki w katalogu "docs"`. When the listing parser does not recognize the request, ordinary routing applies. An unquoted `docs` can match the documentation route.

### Vision room memory

In the trusted operator panel, ask in Polish: “Gdzie jest laptop?”, “Kiedy go widziałeś?” or “Co jest w salonie?”. Use “Vision, gdzie jest [name]?” for a custom catalogue name. If several objects match, answer with the displayed number. The selection is scoped to the current conversation, actor and chat mode, and expires after five minutes. Each lookup checks operator access again. Replies follow the configured PL, EN or DE language. The location assigned in the catalogue and the time and source of operator confirmation are shown separately. If Vision is unavailable, the recognized question receives a local availability message. It does not open cameras or disclose records to the language model. Private provider replies and their matching questions remain visible in the trusted operator history. Subsequent model context and summaries omit those turns. They are also excluded from automatic memory indexing and saving as a chat note.

Ask “Vision, mapy” for stored map status, “Vision, źródła” for registered sources, “Co widzi Vision w salonie?” for sources with stored local calibration in a room, or “Vision, stan kalibracji” for the saved calibration results. The reply uses stored evidence only. Current source availability, visibility and synchronization, common spatial pose, and source fusion remain unconfirmed.

### Whisper in Studio and Full

`WHISPER_BEAM_SIZE=5` and `WHISPER_COMPUTE_TYPE=int8` are the defaults. With Whisper configured for CUDA, `WHISPER_CPU_FALLBACK=true` permits a retry on CPU after a CUDA failure. The decoder then uses CPU INT8 for the lifetime of that decoder instance, including model reloads.

### Operation proposals in the private Studio pilot

The chat route is off by default. In private development Studio, enable both
`NEXT_PUBLIC_STUDIO_OPERATION_CHAT_PROPOSALS=1` and
`NEXT_PUBLIC_STUDIO_OPERATION_SIMULATOR=1` for the frontend. The local API
requires `VENOM_STUDIO_OPERATION_SIMULATOR=1` and
`VENOM_STUDIO_OPERATION_FILE_PILOT=1` for this pilot.

When no materials are attached, an explicit Polish command such as
`Ustaw wpis ST-01 na 24 cm` opens a preview in the operation panel. The only
supported entry is the test entry `ST-01`, with a whole number from 1 to 10,000 cm.
If the value needs clarification or the entry is unsupported, Studio shows a
notice and keeps the text in the composer without sending it to the model.
A correction invalidates the previous approval. To write the new value,
confirm the current preview in the panel. Other messages follow the ordinary
chat route.

### Public sources in Studio Normal

For Polish questions, Studio Normal routes current weather to the weather
source, recent news and changing facts to public search, and general
encyclopedic questions to Polish Wikipedia. Regional feeds can supply dated
headlines when published articles are unavailable. Short weather follow-ups
can inherit the topic from the preceding user turn. Forecasts are reported
as unavailable. Source queries use the current question, while notes and
private requests stay local. See [Public-source configuration](PL/CHAT_PUBLIC_SOURCES.md).

Studio checks an explicit RSS read before encyclopedia routing. If the request
names a news topic, missing articles do not trigger a generic headline fallback.

In local Studio Normal with Academy qualification off, the Polish request
“Odczytaj pierwszy nagłówek BBC z RSS. Podaj datę i link.” displays the labeled
original title, publication date and link directly from the feed. The reply
states the scope of the read. If the feed yields no headline, Studio reports
that outcome. RSS requires a network-enabled autonomy level.

Set `ACADEMY_QUALIFIED_CHAT_ENABLED` to True to enable Academy reply checks in
Studio and the verified calendar path. The default is False. With the flag
off, Studio uses the ordinary chat path. Studio retains available verified evidence for Wikipedia, RSS, weather and public article excerpts in session history when a reply completes with text and without truncation. Evidence storage also works with Academy checks disabled. Studio refreshes the session history after streaming to display the verified sources attached to the completed reply. With notes disabled, a follow-up about the same fact or its source can use the immediately preceding completed read. A fresh lookup requires a matching request and can be restricted by the user's current instruction.
Standalone Studio at /chat2 uses the ordinary chat controls with the native
text selector disabled.

When asked for the link to the source used, Studio can return just the
verified URL from the preceding read. If the saved evidence supplies several
plausible addresses, Studio reports the ambiguity. [Source follow-ups in Studio](STUDIO.md#calculations-and-verified-sources-in-normal-mode).

`ACADEMY_GEMMA_STUDIO_PLAIN_STREAMING_ENABLED` defaults to False. With Academy
reply checks enabled on local Gemma 12B Q4_K_M, it uses Ollama's native
`/api/chat` stream for eligible Studio Normal drafts that support a retry
after truncation. An explicit non-streaming request still uses the complete
draft path. When `ACADEMY_GEMMA_STUDIO_SEMANTIC_REVIEW_ENABLED` is enabled, an eligible draft uses the complete response path even when native streaming is enabled. `ACADEMY_GEMMA_STUDIO_PROVENANCE_ENABLED` can distinguish prior user facts from assistant drafts in eligible requests. Both flags default to disabled.

The ACADEMY_GEMMA_REVIEW_RETRY_ENABLED flag enables a pilot for short
invitations to review material without setting a date. It defaults to False
and requires Academy reply checks, local Gemma 12B Q4_K_M, and Studio with
notes disabled. Studio allows one additional attempt after truncation and
checks the retried draft against the request. For the first complete draft,
it can also remove an unrequested claim that material was sent, a request for
feedback, a question about availability, or a promise to arrange a date or
follow up. It keeps explicitly requested feedback and distinguishes a ready
PDF that may be attached after approval from a completed transfer. This
first-draft check applies when the conversation has no previous user turn.
For supported follow-ups, Studio uses facts from the preceding user turn.
It asks whether an ambiguous duration covers both tasks or each task.
In supported cases it also retains the other option or the portioning
method after a correction. It also keeps a recognized request or withdrawal
separate from confirmation that the action occurred.

A verified calendar write reports success only when Google confirms the event
parameters. If Google returns an event ID with unconfirmed parameters, the
form shows that ID and retries the same submission with the same key. The
server checks the existing event before issuing a new write. A failure without
a known event ID returns error.

With `ACADEMY_GEMMA_STUDIO_ORDINARY_REPAIR_ENABLED` enabled, local Gemma
in Studio Normal can handle recognized everyday requests before model
generation. Examples include word games for two, sizing a case from
measurements, and short practice with a familiar passage. Unmatched requests
follow the ordinary model path. Some requests get additional guidance about
constraints and formats. A request for one action retains the user's explicit
sentence count.

For recognized questions about a recording's waveform, Studio can explain how
to check for a signal without playback. The waveform alone cannot establish
whether speech is intelligible. Studio respects a stated ban on headphones.

### Academy campaigns

In the local Full Venom chat, type `/academy` to see campaign commands. Enable Academy to use this route. The commands execute locally with the selected model left idle. `start` requires the ID and hash of a saved plan. `start` and `resume` wait while the task queue is paused or at its configured capacity. `stop` is available during a pause. [Academy campaign commands](PL/ACADEMY_EKSPERYMENTY.md#sterowanie-kampanią-z-czatu-venom)

### What it does not own

- code generation and repo changes,
- research and web browsing,
- slash-tool routing outside chat,
- release or deployment policy.

Default chat scope:

1. git branch and repository status,
2. API contract scope,
3. documentation remodeling,
4. script remodeling,
5. only then auxiliary topics such as calendar.

Those concerns are routed through the dedicated tools, agents, and workflow docs.

## Canonical references

- [THE_CHAT.md](THE_CHAT.md)
- [CHAT_SESSION.md](CHAT_SESSION.md)
- [TOOLS_USAGE_GUIDE.md](TOOLS_USAGE_GUIDE.md)
- [CONFIG_PANEL.md](CONFIG_PANEL.md)
- [RUNTIME_PROFILES.md](RUNTIME_PROFILES.md)
- [MEMORY_LAYER_GUIDE.md](MEMORY_LAYER_GUIDE.md)

Use those documents for deeper technical detail. Use this document as the operator entrypoint.

## Where configuration lives

### Session and UI state

- `web-next/lib/session.tsx`
- `web-next/components/cockpit/cockpit-home.tsx`
- browser `localStorage` keys:
  - `venom-session-id`
  - `venom-next-build-id`
  - `venom-backend-boot-id`

### Backend session and memory state

Enable remembering in **Configuration → Personality** in a local operator session. Enter the Polish command “Zapamiętaj, że wolę krótkie odpowiedzi w punktach” to save a preference. “Tym razem odpowiedz szczegółowo” overrides it for the current response. Edit or clear standing preferences in **Personality**. Delete task-specific entries, such as a deployment checklist preference, in **Knowledge Graph → Memory**. A deleted entry stops influencing subsequent turns.

- `venom_core/core/orchestrator/session_handler.py`
- `venom_core/services/session_store.py`
- `data/memory/session_store.json`
- `data/memory/state_dump.json`
- `data/memory/lancedb`

Chat 2.0 saves thread history in both Studio and Full. In Normal, select **Use notes** to retrieve notes for the current question. This option is off by default. **Save as note** indexes the selected completed answer in Direct or Normal.

In Direct, give an event a name in quotes when recording its room and time. Subsequent messages can refer to that name to propose, accept or reject changes. To retrieve the current arrangements and any pending proposals, ask for the current arrangements for that event in the same thread, for example `Dla „Ceramika”: Podaj aktualne ustalenia.`.

In Full Direct Voice, releasing the record button sends the last audio chunk. The pipeline selector stays locked while Venom waits for the server, processes the turn or plays back audio. You can switch pipelines once the turn is idle.

In Studio voice conversation and Full Direct Voice, the Omni response-mode picker offers experimental **Native text and speech** and **Native speech** when local Ollama uses LFM3-Omni-2B and a pinned snapshot with regular files is configured through `OMNI_NATIVE_SNAPSHOT` on a Linux CUDA host. Either mode accepts a Polish recording of up to 30 seconds, with an optional image. To return to the standard voice path after a native error, select **Existing voice pipeline**. Venom keeps the selected mode when a turn fails.

In Polish voice conversation in Studio or Full Direct, a request to read a screen notice without an image can return a local request for a photo or screenshot. This response reports `response_source: missing_visual_input` and uses no model generation. It applies to a plain Direct request on host-local Ollama with notes and custom system instructions disabled. An unrelated prior turn does not prevent the response. Referenced materials or history that may contain the notice stay on the ordinary path.

When a direct voice request sets `polish_voice`, the active model is the qualified local Omni runtime, the request is plain text without notes, and no custom system prompt or context applies, Venom may answer a bounded set of explicit Polish facts locally. Such replies report `response_source: polish_voice_facts`. If the request does not meet every condition or the fact resolver cannot safely answer it, the request follows the regular model prompt and response path.

### Chat tools and runtime config

- `venom_core/memory/memory_skill.py`
- `venom_core/execution/skills/google_calendar_skill.py`
- `venom_core/services/config_manager.py`
- `venom_core/services/runtime_controller.py`
- `config/chat_operator/venom_operator_tool_profile.json`
- `config/chat_operator/agent_state_registry.json`
- `.env`
- `.env.dev`
- `config/env-history/`

### Relevant environment keys

- `AI_MODE`
- `LLM_LOCAL_ENDPOINT`
- `LLM_MODEL_NAME`
- `ENABLE_GOOGLE_CALENDAR`
- `GOOGLE_CALENDAR_CREDENTIALS_PATH`
- `GOOGLE_CALENDAR_TOKEN_PATH`
- `VENOM_CALENDAR_ID`
- `MEMORY_ROOT`

## How to manage chat runtime

The chat surface should be managed with explicit, repeatable `make` targets instead of ad-hoc shell commands.

### Native Omni text adapter

In Direct chat at `/chat2`, choose an Omni text adapter and use the load and
verify action. Before starting the API, set `OMNI_NATIVE_TEXT_CATALOG_ROOT`
to the Academy experiments catalog, `OMNI_NATIVE_SNAPSHOT` to the pinned
model snapshot, and `OMNI_NATIVE_TEXT_ENV` to the PEFT environment. The restore action reloads the
previous adapter. Use the separate return to ordinary runtime action to disable
the overlay, including after a change to the underlying runtime.

See the [native Omni runtime guide](PL/OMNI_NATIVE_TEXT_RUNTIME.md) for the
environment keys and runtime acceptance procedure.

### Synchronization of engine and model selectors

After stack startup, the chat controls display the active engine and model reported by the runtime. Changes confirmed by the backend update open forms automatically. A pending selection is retained while the active engine and model stay the same, and is reset when either changes. An active model is displayed even if its catalogue entry is not yet available. Select another model before sending if a pending local model disappears from the catalogue.

The runtime data are shared within each browser tab. Runtime events and returning to a visible tab trigger refreshes. The fallback intervals are 60 seconds for the active runtime and 120 seconds for the catalogue.

### Runtime lifecycle

1. Start local-first chat runtime:
   ```bash
   make local-first-start MODEL=qwen2.5-coder:7b
   ```
2. Check runtime state:
   ```bash
   make local-first-status
   ```
3. Run the local Codex-backed chat lane:
   ```bash
   make local-first-codex MODEL=qwen2.5-coder:7b PROMPT='Powiedz tylko OK.'
   ```
4. Run repo-truth-first agent lane (injects real `git status`/`git diff` preflight into the prompt):
   ```bash
   make local-first-repo-truth-agent MODEL=qwen2.5-coder:7b PROMPT='Przeanalizuj stan repo i podaj kolejny krok.'
   ```
   - repo-truth intents are routed to the execution-first git lane, so `sprawdz status git` should return evidence instead of a plan/list of commands.
5. Unload model memory:
   ```bash
   make local-first-unload MODEL=qwen2.5-coder:7b
   ```
6. Stop local-first runtime:
   ```bash
   make local-first-stop
   ```

With runtime admission enabled, chat, voice, benchmarks and model changes share one first-in, first-out queue. Pending work is held in memory and cleared on restart.

When the supervisor verifies an interrupted batch belongs to a configured local endpoint and all active work has drained, it can recover the runtime automatically. Use **Recover LLM** when the endpoint or owner needs manual verification. Dev and preprod retain quarantine for unattributed generation. [Runtime admission and recovery](RUNTIME_ADMISSION.md)

After an interrupted `runtime_startup`, the supervisor must verify that the owner process exited. It checks the workers without unloading Ollama. A runner on another local endpoint can delay recovery because this check covers the entire host. The supervisor retries after 15 seconds. Mixed batches of startup and generation operations require manual verification.

### Full diagnostics

In Normal, use **Check Venom**, **Check Rider-Pi**, or **Check Venom and Rider-Pi**. Operator access is required for reads. The report includes sources, observation times, available sections, and a next step. The Venom log sample is limited to 16 KiB.

**How to check Venom and Rider-Pi?** shows the commands. Use the same API port and `ENV_FILE` as the running stack.

```bash
make status VENOM_VARIANT=venom PROFILE=full ENVIRONMENT=dev
curl --fail --max-time 5 'http://127.0.0.1:8000/api/v1/system/services'
curl --fail --max-time 5 'http://127.0.0.1:8000/api/v1/rider/status?section=overview'
```

For manual Rider status checks, use an authenticated local client when the Rider access token is enabled.

When the API is unavailable, the launcher reports process ownership on the host. A partial report identifies missing sections. The `lx` axis describes linear motion and `az` angular motion. An ACK records command receipt. A separate observation is required to verify the physical effect.

### Validation and probes

1. Feedback-model probe:
   ```bash
   make local-first-feedback-probe
   ```
2. Tool-flake matrix:
   ```bash
   make local-first-tool-flake-probe
   ```
3. Local chat truth/tool diagnostics:
   ```bash
   make local-first-chat-diagnostics
   ```
   - override matrix with `MODELS`, `CHANNELS`, `PROMPT_VARIANTS`, `IGNORE_RULES`
   - use `SHELL_ONLY=1` for a simple repo baseline without model calls
4. Copilot output hygiene probe (detect raw tool-call JSON leakage in assistant messages):
   ```bash
   make local-first-copilot-chat-output-probe
   ```
   - default contract source: `config/chat_operator/copilot_chat_output_contract.json`
   - default input report: `test-results/234/chat_diagnostics.json`
5. Copilot output hygiene gate (rerun diagnostics + enforce no raw tool-call JSON in assistant output):
   ```bash
   make local-first-copilot-chat-output-gate
   ```
6. Copilot Agent session/model probe (validate chat model and required settings for tool-loop stability):
   ```bash
   make local-first-copilot-agent-session-probe
   ```
7. Repo-truth preflight probe (hard preflight with real `git status` before agent response):
   ```bash
   make local-first-repo-truth-preflight-probe MODEL=qwen2.5-coder:7b
   ```
8. Agent and prompt config validation:
   ```bash
   make local-first-agent-config-validate
   ```
9. VS Code Agent Debug Log evidence probe (export session JSON from Agent Debug Log panel, then validate local tool-loop evidence):
   ```bash
   make local-first-vscode-agent-log-probe LOG_FILE=/absolute/path/to/agent-session.json
   ```
6. Terminal contract probe (`VSCODE_AGENT`):
   ```bash
   make local-first-vscode-agent-probe
   ```
7. Utility-model settings probe (`chat.utilityModel` / `chat.utilitySmallModel`):
   ```bash
   make local-first-utility-models-probe
   ```
   - default contract source: `config/chat_operator/vscode_chat_models_contract.json`
   - optional local override: `make local-first-utility-models-probe SETTINGS_FILE=.vscode/settings.json`
8. Workspace-context probe (`AGENTS.md`, linked coding-agent guides, `#codebase`, local index metadata):
   ```bash
   make local-first-workspace-context-probe
   ```
   - default contract source: `config/chat_operator/vscode_workspace_context_contract.json`
   - optional local override: `make local-first-workspace-context-probe SETTINGS_FILE=.vscode/settings.json`
9. Decision gate (final model/routing contract):
   ```bash
   make local-first-decision-gate
   ```
   - default contract source: `config/chat_operator/decision_gate_contract.json`
   - optional override: `make local-first-decision-gate CONTRACT_FILE=...`
   - strict mode (fail when there is no exact repo-truth run): `make local-first-decision-gate STRICT_REPO_TRUTH=1`
10. Full agent contract probe:
   ```bash
   make local-first-full-agent-contract-probe
   ```
   - default contract source: `config/chat_operator/venom_full_agent_contract.json`
   - optional override: `make local-first-full-agent-contract-probe CONTRACT_FILE=...`
11. Full agent debug loop probe:
    ```bash
    make local-first-full-agent-debug-probe
    ```
    - default contract source: `config/chat_operator/venom_full_agent_debug_contract.json`
    - optional override: `make local-first-full-agent-debug-probe CONTRACT_FILE=... SETTINGS_FILE=...`
12. Full agent handoff probe:
    ```bash
    make local-first-full-agent-handoff-probe
    ```
    - default contract source: `config/chat_operator/venom_full_agent_handoff_contract.json`
    - optional override: `make local-first-full-agent-handoff-probe CONTRACT_FILE=...`
13. Full agent tool-usage probe:
    ```bash
    make local-first-full-agent-tool-probe
    ```
    - default contract source: `config/chat_operator/venom_full_agent_tool_contract.json`
    - optional override: `make local-first-full-agent-tool-probe CONTRACT_FILE=...`
14. Full agent gate:
    ```bash
    make local-first-full-agent-gate
    ```
    - aggregates full-agent persona, tool-usage, debug, and handoff probes
    - optional override: `make local-first-full-agent-gate PERSONA_REPORT=... TOOL_REPORT=... DEBUG_REPORT=... HANDOFF_REPORT=...`
15. PR237 env/index readiness probe:
    ```bash
    make local-first-env-index-readiness-probe
    ```
    - default contract source: `config/chat_operator/venom_agent_decision_contract.json`
16. PR237 agent decision evidence probe:
   ```bash
   make local-first-agent-decision-evidence-probe
   ```
   - validates evidence schema (`repo_truth`, `tools_used`, `decision`, `next_step`) from repo-truth-first lane
17. PR238G agent state registry probe:
   ```bash
   make local-first-agent-state-registry-probe
   ```
   - captures the canonical agent/environment state registry and live repo truth snapshot
18. PR237 policy enforcement probe:
   ```bash
   make local-first-policy-enforcement-probe
   ```
   - validates repo-level hook wiring and policy gate script for repo-truth workflow
19. PR237 final decision gate:
   ```bash
   make local-first-agent-decision-gate
   ```
   - aggregates env/index readiness, decision evidence, policy enforcement, and state registry probes
20. Chat operator docs drift audit:
   ```bash
   make chat-operator-docs-drift-audit
   ```
    - validates that operator docs only mention commands present in canonical `make help` and `make local-first-help`

### Shell profile management

If the local-first environment variables need to persist in the shell, manage them with:

1. `make local-first-profile-status`
2. `make local-first-profile-print`
3. `make local-first-profile-backup`
4. `make local-first-profile-restore`
5. `make local-first-profile-install`
6. `make local-first-profile-remove`

## Short Makefile cheat sheet

- `make local-first-start MODEL=qwen2.5-coder:7b` - start Ollama and preload the chosen model
- `make local-first-status` - check whether the local-first runtime is up
- `make local-first-codex MODEL=... PROMPT=...` - execute a local Codex prompt
- `make local-first-repo-truth-agent MODEL=... PROMPT=...` - run agent with mandatory repo-truth preflight context from terminal
- `make local-first-unload MODEL=...` - unload one model from memory
- `make local-first-stop` - stop the local-first runtime
- `make local-first-feedback-probe` - measure model behavior for feedback/review work
- `make local-first-tool-flake-probe` - run the tool-call stability matrix
- `make local-first-chat-diagnostics` - compare repo truthfulness and tool-use behavior
- `make local-first-copilot-chat-output-probe` - detect raw tool-call JSON leakage in assistant output from the Copilot lane
- `make local-first-copilot-agent-session-probe` - validate VS Code Agent-mode model/settings contract (`chat.model`, utility models, AGENTS.md context flags)
- `make local-first-copilot-chat-output-gate` - rerun diagnostics and fail when assistant output contains raw tool-call JSON
- `make local-first-local-agent-tool-loop-probe` - validate local-agent-first tool loop (`qwen2.5-coder:7b` + `agent` channel + exact repo-truth run)
- `make local-first-local-agent-tool-loop-gate` - fail when local-agent lane has no exact tool-loop run or leaks pseudo tool payload
- `make local-first-repo-truth-preflight-probe MODEL=...` - enforce repo-truth preflight (`git status`/`git diff`) before agent output validation
- `make local-first-agent-config-validate` - validate agents, prompts, and instructions
- `make local-first-vscode-agent-probe` - verify terminal env contract for `VSCODE_AGENT`
- `make local-first-utility-models-probe` - validate utility-model split contract for chat settings (with optional `SETTINGS_FILE=...` override)
- `make local-first-workspace-context-probe` - validate workspace context contract (`AGENTS.md`, linked coding-agent guides, `#codebase`, local-index-first metadata)
- `make local-first-decision-gate` - validate final operator/utility model choices and main-window vs Agents-window routing
- `make local-first-decision-gate STRICT_REPO_TRUTH=1` - strict gate that fails when there are zero exact repo-truth model runs
- `make local-first-full-agent-contract-probe` - validate the Venom full-agent persona, tools, handoffs, and debug contract
- `make local-first-full-agent-debug-probe` - validate the Venom full-agent debug loop contract, debug views, and local logging setting
- `make local-first-full-agent-handoff-probe` - validate the Venom full-agent implementation handoff, worktree isolation, and return path
- `make local-first-full-agent-tool-probe` - validate the Venom full-agent tool-loop contract for repo truth, search, read, edit, terminal, and subagent usage
- `make local-first-full-agent-gate` - validate the final PR236 contract across persona, tools, debug, and handoff probes
- `make local-first-env-index-readiness-probe` - validate PR237 environment capability and repo index readiness for decision workflow
- `make local-first-agent-decision-evidence-probe` - validate PR237 decision evidence schema from repo-truth-first agent lane
- `make local-first-policy-enforcement-probe` - validate PR237 policy hook wiring and session-end enforcement script
- `make local-first-agent-decision-gate` - aggregate PR237 readiness, evidence, and policy probes into one PASS/FAIL gate

## Venom full agent

`Venom Full Agent` is the implementation persona for PR236.

Use it when you need a single agent that:

1. starts from repo truth,
2. analyzes code and diffs,
3. edits files with tool support,
4. can hand off to `Venom Release Guard` and `Venom Hard Gate Engineer`,
5. is debugged through Agent Debug Log and Chat Debug View.

Tool contract:

1. `search/codebase` and `search/usages` are the first-line tools for analysis.
2. `read` is required before claiming repository state.
3. `edit` is for the smallest safe change set, not speculative rewrites.
4. `terminal` is for real commands, tests, and git truth.
5. `runSubagent` is for bounded work only when the task can be split cleanly.
   - For repo-truth intents, the local-first orchestrator must delegate to `Venom Full Agent` instead of answering with a plan.
6. If a tool is unavailable, say so and fall back explicitly instead of inventing results.
7. start from repo truth before making changes.

Debug loop expectations:

1. Open Agent Debug Log for multi-step sessions.
2. Open Chat Debug View to inspect raw request/response payloads.
3. Keep `github.copilot.chat.agentDebugLog.fileLogging.enabled` enabled in workspace settings when you want persistent debug logs.
4. Use the VS Code commands `Show Agent Debug Logs` and `Developer: Show Chat Debug View` when you need to open those surfaces from the command palette.

Implementation handoff expectations:

1. Use local agent mode for planning until the task is specific enough.
2. Handoff to Copilot CLI in an isolated worktree for longer implementation runs.
3. Return to the main VS Code window for review and merge preparation.
4. Keep `Venom Release Guard` and `Venom Hard Gate Engineer` as the stabilization and final-gate paths.
5. Handoff steps: plan in main VS Code window, handoff to Copilot CLI worktree, implement in isolated worktree, review in main VS Code window.

The full-agent contract lives in:

- `.github/agents/venom-full-agent.agent.md`
- `docs/CHAT_OPERATOR.md`
- `docs/PL/CHAT_OPERATOR.md`
- `config/chat_operator/venom_full_agent_contract.json`
- `scripts/dev/236_full_agent_contract_probe.py`
- `scripts/dev/236_full_agent_gate.py`

## Related docs

- EN operator manual: [OPERATOR_MANUAL.md](OPERATOR_MANUAL.md)
- PL operator manual: [PL/OPERATOR_MANUAL.md](PL/OPERATOR_MANUAL.md)
- EN chat internals: [THE_CHAT.md](THE_CHAT.md), [CHAT_SESSION.md](CHAT_SESSION.md)
- PL chat internals: [PL/THE_CHAT.md](PL/THE_CHAT.md), [PL/CHAT_SESSION.md](PL/CHAT_SESSION.md)

### Bills and percentages in Studio Normal

Use `Rachunek:` for named items with quantities and unit prices in PLN. Unprefixed requests with an explicit total question can also match when the opening item has a quantity and a clear unit price, including quantities written in words. Other wording continues through normal Studio routing. When a verified bill has an item with an unknown price, ask for the known subtotal to see the verified amount and the missing field. Use `Kalkulator: 100*18/72 %` for an explicit percentage result.

### Delivery evidence in Studio

For an update about named recipients, Studio can use the two preceding user turns to link the original dispatch and later confirmations. Sending, receipt and reading remain separate facts. A new question about a schedule or task does not inherit the delivery status.

Isolated requests via temporary_routes keep the global selection unchanged. For HTTP 429, only a confirmed provider refusal classified as `provider_rate_limit` (`temporarily rate-limited` with a valid numeric `Retry-After`) releases runtime admission but retains the budget reservation for reconciliation. With admission enabled, even the first `rate limit exceeded` response can quarantine the runtime despite a `Retry-After` header.

### Cancelled Multi Runtime streams

Cancelling a stream stops delivery to the client; the runtime reservation remains held until the generation worker actually exits. A new generation or model switch may wait until that cleanup finishes.
