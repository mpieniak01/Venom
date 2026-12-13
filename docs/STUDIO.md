# Venom and Studio: application runtimes

Venom and Studio are two application variants in the same repository. Venom
keeps the existing screens and Full API. Studio serves Chat 2.0 from its own
Next.js application and a smaller FastAPI entry point, with an optional Pilot
view for Smart Life. Both reuse the same
conversation code, provider adapters and environment-owned data.

This guide covers the Studio API, standalone web application, launch/switch
lifecycle and verified shutdown. See [ADR-004](adr/ADR-004-studio-runtime-composition.md)
and the [conversation features and limits](CHAT_2.md).

## Choose and switch

Run from the configured repository with its existing dependencies. These examples
assume a stopped development instance using repository defaults. An installed
instance launcher can have different tools, ports and ownership records: use
its configured procedure rather than replacing those settings.

```bash
make start-venom PROFILE=full ENVIRONMENT=dev
make status-venom ENVIRONMENT=dev
make stop-venom ENVIRONMENT=dev

make start-studio PROFILE=full ENVIRONMENT=dev
make status-studio ENVIRONMENT=dev
make stop-studio ENVIRONMENT=dev
```

Stop the current owner before starting the other variant. Both variants own the
same selected environment's data and shared local runtime resources. A running
peer or unverified listener blocks the switch. Return by stopping Studio and
starting Venom in the same environment; no data migration or deletion is needed.

| Selection | Venom | Studio |
| --- | --- | --- |
| UI workspace | `web-next` | `web-studio` |
| ASGI entry | `venom_core.main:app` | `venom_core.studio_main:app` |
| Web routes | Existing application, including optional `/chat2` and Pilot | `/` redirects to `/chat2`. Pilot is available at `/chat2/pilot` when Smart Life is enabled |
| Chat 2.0 flag | Explicit variant sets `false` | Variant enables its conversation entry |
| Server data | Selected environment | Same environment, without a second data root |

Open the UI address reported by the launcher. Repository defaults are UI/API
3000/8000 in dev and 3100/8100 in preprod. Studio has no classic `/chat` page or
link. The optional `/chat2` route inside the existing Venom application remains
a separate compatibility path described in [Chat 2.0](CHAT_2.md).

Application variant, Full/Light and environment are independent selections:

```bash
make start-studio PROFILE=light ENVIRONMENT=dev
make start-studio PROFILE=full ENVIRONMENT=preprod
make stack-plan VENOM_VARIANT=studio PROFILE=full ENVIRONMENT=preprod
```

Stop the active owner before changing environment or profile. Dev/preprod retain
separate configuration, databases, logs, storage, cache/queue namespaces and
provider state. Preprod stays read-only; Studio does not relax that policy.
Prod remains unused. Do not copy private environment files or secrets to switch.

### Smart Life Pilot

Select **Pilot** from **Chat** (`/chat2`) to open `/chat2/pilot` on the same
application origin. The view uses the existing Smart Life panel, including
devices, TV and Ambilight controls, scenes, home history and activity where
the operator has access. Returning to **Chat** restores the current thread and
draft. A dev installation configured on port `3300` serves both routes there.

To enable Pilot, set `NEXT_PUBLIC_FEATURE_SMART_HOME=true` for the frontend
and add `manifest:/path/to/venom/modules/venom-module-smart-life/module.json`
to `API_OPTIONAL_MODULES` for the same environment. Use the manifest from
the module in this repository and keep the existing list entries. Frontend
preparation for the target environment mirrors only Smart Life into
`web-studio`. In Full Venom, the Studio entry is available when Chat 2.0
is enabled. Smart Life also remains available directly at `/smart-life`.

Standalone Studio registers Smart Life under `/api/v1/smart-home`. Reads and
commands use the existing operator permissions, Home Assistant configuration
and environment-owned activity data. Switching between Chat and Pilot uses one
application instance and panel port.
[Smart Life operator guide](../modules/venom-module-smart-life/README.md)

### Pilot on a phone as a PWA

In Full Venom builds with the PWA manifest and Chat 2.0 enabled, open the
panel's configured HTTPS address on the phone, for example `https://venom-host:3443/chat2`. The phone needs a
connection to the computer running Venom on the trusted LAN. If the panel uses
a local CA, install its public CA certificate on the phone and verify that the
browser opens the address without a certificate warning. On an iPhone, enable
full SSL/TLS trust after manually installing the certificate.
[Trust settings on iPhone](https://support.apple.com/en-ie/102390)

Use the web app installation option in Chrome on Android. In Safari on iPhone,
use the share menu to add the site to the Home Screen. Open Venom and select
**Pilot**. Chat, device state and Smart Home commands require a connection to
the running Venom stack.
[Chrome on Android](https://support.google.com/chrome/answer/9658361?co=GENIE.Platform%3DAndroid&hl=en) ·
[Safari on iPhone](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Guides/Installing#add_to_home_screen)

The PWA uses the existing Web and API. The local HTTPS deployment uses Full/dev.
If devices load but a command returns 403, check the panel's HTTPS address and
the `Origin` policy.
[HTTPS entry and 403 troubleshooting](HTTP_LAN_ACCESS.md#https-for-the-pwa-and-pilot)

### One Ollama service for Studio and model tests

In dev, configure a local `OLLAMA_SYSTEMD_UNIT` and its scope, then set
`VENOM_KEEP_OLLAMA=1` in the same `.env.dev`. Stopping Studio or Venom leaves
the verified Ollama service running. The next application start can reuse it.
Stop shared Ollama explicitly before starting a different local engine.

```bash
make stop-studio ENVIRONMENT=dev
make ollama-start ENVIRONMENT=dev
ollama list
make start-studio ENVIRONMENT=dev
```

`make ollama-start` starts the service on its own. In Studio, use the chat
picker to select an engine and model, then click **Apply model**. The application
saves that selection and restores it on restart. Let the launcher read the
operator's saved selection. Use `make ollama-stop` to stop the service explicitly.

## Shared contracts, separate artifacts

Studio mounts a subset of the existing route functions, schemas and dependencies.
Direct, supported Normal/MAF, runtime/model selection, OpenRouter quotes,
materials, session history, scoped Stop and STT/TTS retain the same admission,
origin, budget and cancellation rules. When enabled, Studio registers the shared
Smart Life router as an optional module. The other Full endpoints are available
in Full Venom.
Shared theme persistence still uses `GET`/`POST /api/v1/config/runtime` with
the existing Full localhost guard; a separate configuration screen is not copied.

`MEMORY_ROOT`, state files, SessionStore, material IDs and saved provider state
remain owned by the environment. Switching does not migrate, clone or erase them.
The frontend uses the shared providers/controller and browser storage keys.
Browser drafts and active sessions are origin-local: another UI origin has
separate browser storage. A thread with server-side history survives a build
change or restart. The Studio conversation list is also scoped to the browser
origin. Browser storage is not a backup of server history.

Studio shares Chat 2.0 components, fonts and global styles, but has its own route
tree, Next build output, dev cache and public assets. It reuses the installed
`web-next/node_modules` tree, without a second dependency installation. Preparation
writes Studio metadata and copies the required audio-capture worklet from the
shared source, refreshing it on change. Both apps use the same streaming proxy
and artifact lifecycle.

When an explicit build is needed, run from the repository while that UI is stopped:

```bash
make web-build VENOM_VARIANT=studio PROFILE=full ENVIRONMENT=dev
make start-studio PROFILE=full ENVIRONMENT=dev START_WEB_MODE=standalone
```

This option is available for Studio in dev. The regular `make start-studio`
uses Turbopack for development. Both commands use the same dev data.

A prepared artifact must match its sources/shared inputs, public configuration,
Node version and environment. Starting it does not implicitly rebuild it. Do not
rebuild the active UI's artifact. See [UI lifecycle](PL/WEB_LIFECYCLE.md).

## Studio for everyday use

Studio preloads the selected local Ollama model before reporting API readiness
when `LLM_WARMUP_ON_STARTUP` is enabled. The attempt takes up to 30 seconds.
If the model is unavailable, startup logs the result and the user can select
a runtime in chat. Startup does not warm remote providers.

The Studio launcher defaults to a 4096-token context, one concurrent
generation and one resident Ollama model. Explicit settings take precedence.
Venom also defaults to one concurrent generation and retains its context
profile for longer tasks. Dev and preprod retain their own data and write policy.

| Mode | Resource usage |
|---|---|
| Direct | Shared response stream and SessionStore history. Images and files on attachment. Indexing through explicit note ingest. |
| Normal | Lightweight local Ollama text chat with history. Explicit note lookup uses LanceDB, with a scoped name lookup when a source is unambiguous. Semantic search loads embeddings on demand. |
| Voice | The first transcription or synthesis loads the AudioEngine. Later turns reuse it. |
| MAF and tools | The first request for this path initializes the Orchestrator and agents. |
| Venom Full | Full screens and API for multistep tasks, development and diagnostics. Notes and history are shared in the same environment. |

```bash
make start-studio PROFILE=full ENVIRONMENT=dev
```

In Chat 2.0, enable **Use notes** in Normal for a single question. It is off by
default. **Save as note** stores a selected response, including in Direct.
Conversation history is saved automatically. A profile can disable these actions
with `CHAT_NOTES_ENABLED=false`. Set `NEXT_PUBLIC_STUDIO_LIGHT_NORMAL=0` at build
time to use the orchestration path for Normal in a standalone build.

### Embeddings in a separate process

For occasional semantic searches on Linux or WSL, `STUDIO_EMBEDDING_PROCESS=1`
uses an on-demand subprocess. It exits after `STUDIO_EMBEDDING_IDLE_SECONDS`.
Zero selects 120 seconds in this mode. The next semantic search pays the
model startup cost. The option defaults to off for smooth successive lookups.

### Calculations and verified sources in Normal mode

Studio stores a calculator result with the answer so a follow-up can correct
one part of a bill while keeping the other confirmed amounts. If a price
change omits the item or its new value, Studio asks for the missing detail.

For a Polish Wikipedia lookup, Studio retains the verified excerpts with the
conversation. A follow-up based on that read can reuse the excerpts after a
restart. When asked for only the source used, Studio returns the verified
address if it can identify a single link from the saved evidence. An absent
article, an unavailable lookup and an ambiguous link produce distinct replies.

In Studio Normal, verified calculator results and source links are attached to the completed reply. Source links open in a separate tab. The Gemma Studio flags `ACADEMY_GEMMA_STUDIO_PROVENANCE_ENABLED` and `ACADEMY_GEMMA_STUDIO_SEMANTIC_REVIEW_ENABLED` default to disabled. Enable them individually for a recorded comparison. Semantic review can require an additional model call.

## Verified stop

Use the owning variant's stop command and environment. `stop-venom`/`stop-studio`
retire verified UI/API owners and configured/recorded owned local engines.
Identity and ownership records are checked before signalling. Foreign, replaced
or unverifiable records cause an error instead of adoption by process name or
port. Resolve an ownership conflict before switching variants.

Legacy `make stop` remains the narrower environment API/UI stop. It is not the
explicit variant teardown contract. Do not substitute global process-name kills.
Local stop does not destroy provider accounts or rented cloud instances; a
cancelled paid request can retain pending costs under its provider contract.

Studio API shutdown drains existing queued/active work and native cleanup before releasing
owned resources. PID status alone does not prove model memory was released.
Receipt guards assume serialized launcher writers; they are not a general atomic
filesystem compare-and-swap protocol.

## Qualification boundary

Fake tests verify code/lifecycle contracts, not a real microphone, model quality,
paid execution or production deployment. This guide does not assert that a build,
release gate or real-provider qualification was run. Use recorded acceptance for
the tested revision. Each real provider Test Zero requires a separate instruction
under the [provider policy](PROVIDER_TEST_ZERO_POLICY.md).

[Polska instrukcja](PL/STUDIO.md)

Local qualification and measured limits: [Studio acceptance](STUDIO_ACCEPTANCE.md).
