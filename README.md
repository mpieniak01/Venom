# Venom 1.12.0

[![GitGuardian](https://img.shields.io/badge/security-GitGuardian-blue)](https://www.gitguardian.com/)
[![OpenAPI Contract](https://img.shields.io/github/actions/workflow/status/mpieniak01/Venom/ci.yml?branch=main&logo=swagger&logoColor=white&label=OpenAPI%20Contract)](https://github.com/mpieniak01/Venom/actions/workflows/ci.yml)
[![SonarCloud Quality](https://sonarcloud.io/api/project_badges/measure?project=mpieniak01_Venom&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=mpieniak01_Venom)
[![Known Vulnerabilities](https://snyk.io/test/github/mpieniak01/Venom/badge.svg)](https://snyk.io/test/github/mpieniak01/Venom)

[Wersja polska](README_PL.md) · [Official project website](https://venom.org.pl/) · [Published releases](https://github.com/mpieniak01/Venom/releases)

**Venom** is an open-source AI platform for technical work, automation, and model experiments, designed for a single operator. It brings together text and voice conversations, document and image analysis, memory, and agents that use tools. Start with a question about a document, inspect a repository, trace how a task ran, and keep useful results for later work.

With local Ollama, the model and conversation data can stay on your machine. Full Venom provides tools, a knowledge graph, diagnostics, configuration, and learning experiments. **Studio** provides a separate Chat 2.0 app for everyday conversations, materials, and voice. Both variants share the selected environment's data.

In **Chat 2.0**, open **Drafts** to resume an unsent message, use **Dictate** to edit a transcript before sending, or choose **Voice** for a spoken conversation. In Full, switch between **Classic** and **Compact** next to the palette and language selectors. [Display settings](docs/DASHBOARD_GUIDE.md)

The `main` branch uses version **1.12.0**. Tagged downloads and release history are available under Published releases.

## What Venom provides

| Area | What it is for | Screen or guide |
| --- | --- | --- |
| Conversation and materials | Text, attached text files and images, voice, thread history, and stopping a response. Supported inputs depend on the selected model. | Studio `/chat2`, Full `/chat` and `/voice`. [Chat 2.0](docs/CHAT_2.md) |
| Agents and tools | Planning multi-step tasks, working with code and files, reviewing results, and diagnosing services within operator permissions. | Normal and Complex in Full. [Agent catalog](docs/SYSTEM_AGENTS_CATALOG.md) |
| Knowledge and memory | Explicit notes, RAG retrieval, lessons, and a graph of memory and code relationships. Follow connections between files, functions, and agent experience. | `/brain`. [Memory guide](docs/MEMORY_LAYER_GUIDE.md) |
| Avatar | Preview a 3D model and effects. **Save for conversations** shares the profile across classic chat, Chat 2.0 and Orb on this server. | Full `/avatar`. [Avatar guide](docs/AVATAR.md) |
| Inspector | Request history, flow diagrams, tool steps, and telemetry to inspect what the system executed. | `/inspector`. [Operator workflow](docs/CHAT_OPERATOR.md) |
| Workflows and configuration | Execution and service graphs, configuration plans, compatibility checks, applying changes, and restart requirements. | `/workflow-control` and `/config`. [Workflow Control](docs/THE_WORKFLOW_CONTROL.md) |
| Models and benchmarks | Model and provider catalogs, runtime selection, and quality and speed measurements. | `/models` and `/benchmark`. [Models and integrations](docs/INTEGRATIONS_OVERVIEW.md) |
| Model introspection | Inspect answers and available internal model signals alongside probe readiness. The scope depends on the runtime and configured probes. | `/inspector/model-introspection`. [Guide](docs/MODEL_INTROSPECTION_GUIDE.md) |
| Academy and learning (optional) | Data conversion, dataset preparation, training run and adapter management, and self-learning workflows. Training requires a separately prepared environment and evaluation. | `/academy`. [Academy](docs/THE_ACADEMY.md) |
| Extensions and integrations | MCP tools, service integrations, and modules installed from separate repositories through manifests. Rider-Pi is one example of a local extension. | [Integrations](docs/EXTERNAL_INTEGRATIONS.md) · [Optional modules](docs/MODULES_OPTIONAL_REGISTRY.md) |

In agent workflows, Architect breaks down the task, Researcher gathers information, Coder prepares code, Critic reviews it, and Librarian works with files. The repository also includes Ghost for GUI automation and Apprentice for recording demonstrations. These functions depend on enabled components, permissions, and available tools. [Agent roles](docs/SYSTEM_AGENTS_CATALOG.md) · [GUI automation](docs/GHOST_AGENT.md) · [Learning from demonstrations](docs/THE_APPRENTICE.md)

## Optional modules

Full discovers installed extensions through their manifests. See the [module directory and setup](docs/MODULES_OPTIONAL_REGISTRY.md) for individual API and frontend settings.

- **Smart Life** (`/smart-life`) connects Home Assistant devices, scenes, history and TV controls to Venom. Open **Remote** in Chat 2.0 at `/chat2/pilot`.
- **[Cooperation Lab](https://github.com/mpieniak01/venom-module-cooperation-lab)** (`/cooperation-lab`) studies how model sessions communicate in conversations, games and structured tasks. In a [message-passing study](https://github.com/mpieniak01/venom-module-cooperation-lab/blob/main/docs/R2A_AUDIT.md) with one local model, 136 of 300 receiver responses followed the schema but gave an incorrect route or sum. The study covered 20 cases in five formats with three repetitions each.
- **Academy** (`/academy`) prepares datasets and trains adapters.
- **Brand Studio** (`/brand-studio`) helps rank topics and draft posts for manual publication.
- **Loona** (`/loona`) and **Rider-Pi** (`/rider`) provide controls for the corresponding robots.

## Explore the modules

Local Venom 1.11, December 16, 2026. Chat shows a sample conversation. Select an image to enlarge it.

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>Chat 2.0</strong><br>
      <a href="docs/assets/venom-111-chat2-en.jpeg"><img src="docs/assets/venom-111-chat2-en.jpeg" alt="Compact chat with a sample meeting agenda and voice controls" width="100%"></a><br>
      Compact chat with a sample meeting agenda and voice controls
    </td>
    <td width="50%" valign="top">
      <strong>Avatar</strong><br>
      <a href="docs/assets/venom-111-avatar-en.jpeg"><img src="docs/assets/venom-111-avatar-en.jpeg" alt="Tripo 2 preview with the effect library" width="100%"></a><br>
      Tripo 2 preview with the effect library
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>Smart Life Remote</strong><br>
      <a href="docs/assets/venom-111-pilot-en.jpeg"><img src="docs/assets/venom-111-pilot-en.jpeg" alt="Lights, air purifiers and TV controls in Chat 2.0" width="100%"></a><br>
      Lights, air purifiers and TV controls in Chat 2.0
    </td>
    <td width="50%" valign="top">
      <strong>Cooperation Lab</strong><br>
      <a href="docs/assets/venom-111-cooperation-lab-en.jpeg"><img src="docs/assets/venom-111-cooperation-lab-en.jpeg" alt="Conversation experiment with model selection and turn limits" width="100%"></a><br>
      Conversation experiment with model selection and turn limits
    </td>
  </tr>
</table>

<details>
<summary>Earlier screenshots from Full 1.10</summary>

These screenshots were captured on November 11, 2026 in a local Full 1.10 instance. They show stored data and test scenarios. Click an image to inspect it.

<table>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/assets/venom-110-knowledge.jpeg"><img src="docs/assets/venom-110-knowledge.jpeg" width="100%" alt="Knowledge graph with example agents, files, and lessons" /></a>
      <strong>Knowledge and dependencies</strong><br />
      The built-in demonstration graph shows relationships between agents, files, and lessons.
    </td>
    <td width="50%" valign="top">
      <a href="docs/assets/venom-110-inspector.jpeg"><img src="docs/assets/venom-110-inspector.jpeg" width="100%" alt="Inspector showing E4B test history and the selected request's flow" /></a>
      <strong>Task execution</strong><br />
      A recorded E4B voice trial shows context, the first response chunk, and request completion. Status metrics describe execution. The report evaluates answer quality.
    </td>
  </tr>
</table>

<details>
<summary>View the test instance's model inventory</summary>

[![Installed models in the local test instance](docs/assets/venom-110-models.jpeg)](docs/assets/venom-110-models.jpeg)

**Model management** shows installed models, their capabilities, and status. The inventory in this screenshot belongs to the test instance.

</details>

</details>

## Choose an application

| | Venom Studio | Venom Full |
| --- | --- | --- |
| Where to start | Chat 2.0 at `/chat2` and optional Remote | Chat at `/chat`, voice at `/voice` |
| What it runs | A dedicated web app and a subset of the shared API for chat, materials, voice, and model selection | The full web app and API with agent workflows, tools, configuration, and diagnostics |
| Chat modes | Direct and Normal | Direct, Normal, and Complex |

**Direct** sends the current conversation to the selected model. **Normal** adds routing, and **Complex** uses the full agent workflow for multi-step work. In Chat 2.0, enable **Use notes** in Normal for the current question or use **Save as note** on a selected answer. Conversation history is saved separately. Both applications share server-side data when run in the same environment. [Chat operator guide](docs/CHAT_OPERATOR.md) · [Studio runtime](docs/STUDIO.md)

Agent orchestration uses Microsoft Agent Framework. The quick start uses local Ollama. Direct text chat can also use [OpenRouter](docs/OPENROUTER_LOCAL_MVP.md) or [Ollama on Vast](docs/PL/VAST_START_I_ODZYSKIWANIE.md).

## Quick start on Linux or WSL2

Use Linux x86-64 with **Python 3.14.8**, **Node.js 24.22.0** and **npm 11.19.1**. Install these tools and start Ollama before running the quick start. The [deployment guide](docs/DEPLOYMENT_NEXT.md) covers native build dependencies, audio and installed launchers.

```bash
git clone https://github.com/mpieniak01/Venom.git
cd Venom
python3.14 scripts/bootstrap_dependency_profile.py --profile full --venv "$PWD/.venv"
npm --prefix web-next ci
make ensure-env-file ENVIRONMENT=dev
ollama pull gemma4:e4b
```

Set the following values in `.env.dev` for Ollama on the same Linux host.

```dotenv
ACTIVE_LLM_SERVER=ollama
LLM_SERVICE_TYPE=local
LLM_LOCAL_ENDPOINT=http://127.0.0.1:11434/v1
LLM_MODEL_NAME=gemma4:e4b
```

Start **Studio** and open `/chat2` at the UI address printed by the launcher. With repository defaults it is [http://localhost:3000/chat2](http://localhost:3000/chat2).

```bash
make start-studio PROFILE=full ENVIRONMENT=dev
make status-studio PROFILE=full ENVIRONMENT=dev
```

Stop Studio before starting **Venom Full**. Open [chat](http://localhost:3000/chat) or [voice](http://localhost:3000/voice) using the address printed by the launcher.

```bash
make stop-studio PROFILE=full ENVIRONMENT=dev
make start-venom PROFILE=full ENVIRONMENT=dev
make status-venom PROFILE=full ENVIRONMENT=dev
```

```bash
make stop-venom PROFILE=full ENVIRONMENT=dev
```

The examples use the Full dependency set so audio can be configured later. Application choice, the Full/Light runtime profile, and the dev/preprod environment are independent. Use `dev` for local operation and `preprod` for isolated, read-only verification. [Stack profiles](docs/STACK_PROFILES.md) · [Dependency profiles](docs/DEPENDENCY_PROFILES.md)

Before stopping components, check the selected profile as the same OS user who
started the stack. Compare the planned and running Chat 2.0 and Pilot flags with
`make stack-plan`. Run `make stack-stop-check STOP_SCOPE=all` for both
components or set `STOP_SCOPE` to `api` or `web`. Keep the same stack
variables for the subsequent stop command.

For API-only development, `make api` starts the backend and `make api-stop`
stops it. Use the same profile and environment for both commands. Frontend
requests to the backend pause while the API restarts. Confirm recovery with
`GET /healthz` on the API port and reopen the affected panel.

## Architecture and development

Venom 1.12 uses FastAPI, Next.js, and Microsoft Agent Framework. Studio has its own frontend and a subset of the shared API. Conversation logic, provider contracts, and environment data are shared. Direct sends the response through the selected model adapter. Agent workflows use orchestration and tools. [Backend architecture](docs/BACKEND_ARCHITECTURE.md) · [MAF contract](docs/MAF_RUNTIME_CONTRACT.md)

```text
venom_core/
  api/                 API, contracts, and access control
  core/flows/          Task flows and orchestration
  agents/              Specialized agent roles
  execution/           Model providers, MAF, and tools
  memory/              Notes, vector memory, graphs, and lessons
  learning/            Data preparation and learning workflows
  perception/          Audio and perception
web-next/              Full Venom interface
web-studio/            Separate Chat 2.0 app
modules/               Locally installed modules from separate repositories
```

Available features depend on the installed dependency set. Ollama runs as a separate service, and the CUDA daemon has its own environment. Academy training and additional model engines require separate qualification. [Dependency profiles and deployment status](docs/DEPENDENCY_PROFILES.md)

## Multimodal model evaluation

See the [Academy guide](docs/THE_ACADEMY.md) for training profiles and local
evaluation. Results, datasets and reports from individual hosts stay local.

## Documentation

- **Start and operate** · [Deployment](docs/DEPLOYMENT_NEXT.md) · [Studio](docs/STUDIO.md) · [Full/Light profiles](docs/STACK_PROFILES.md) · [Environments](docs/ENVIRONMENTS_SUPPORT.md) · [Docker](docs/DOCKER_RELEASE_GUIDE.md)
- **Work with Venom** · [Dashboard](docs/DASHBOARD_GUIDE.md) · [Avatar](docs/AVATAR.md) · [Chat operator](docs/CHAT_OPERATOR.md) · [Tools](docs/TOOLS_USAGE_GUIDE.md) · [Memory](docs/MEMORY_LAYER_GUIDE.md) · [Configuration](docs/CONFIG_PANEL.md)
- **Agents and extensions** · [Agent catalog](docs/SYSTEM_AGENTS_CATALOG.md) · [Researcher](docs/THE_RESEARCHER.md) · [Building tools](docs/THE_FORGE.md) · [Integrations](docs/EXTERNAL_INTEGRATIONS.md) · [Optional modules](docs/MODULES_OPTIONAL_REGISTRY.md)
- **Models and experiments** · [Academy](docs/THE_ACADEMY.md) · [Model tuning](docs/MODEL_TUNING_GUIDE.md) · [Voice runtime](docs/VOICE_RUNTIME_CAPABILITIES.md)
- **Providers** · [OpenRouter](docs/OPENROUTER_LOCAL_MVP.md) · [Vast and Ollama](docs/PL/VAST_START_I_ODZYSKIWANIE.md)
- **Development and quality** · [Backend](docs/BACKEND_ARCHITECTURE.md) · [Frontend](docs/FRONTEND_NEXT_GUIDE.md) · [Contributing](docs/CONTRIBUTING.md) · [Testing policy](docs/TESTING_POLICY.md) · [GitHub Actions](https://github.com/mpieniak01/Venom/actions)

## License and contributors

Venom is distributed under the [MIT license](LICENSE). Copyright © 2025–2026 Maciej Pieniak. [Contributors](https://github.com/mpieniak01/Venom/graphs/contributors)
