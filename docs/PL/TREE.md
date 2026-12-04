## Repozytoria projektu

| Repozytorium | Typ | Co tu zapisujemy |
| --- | --- | --- |
| [Venom](https://github.com/mpieniak01/Venom) | GitHub | Kod backendu, Studio, Academy, testy produktu i publiczną dokumentację. |
| [Rider-Pi](https://github.com/mpieniak01/Rider-Pi) | GitHub | Kod uruchamiany na Raspberry Pi, obsługę sprzętu i wdrożenie na urządzeniu. |
| [Moduł Rider](https://github.com/mpieniak01/venom-module-rider) | GitHub | Integrację Ridera po stronie Venoma. |
| [Smart Life](https://github.com/mpieniak01/venom-module-smart-life), [Brand Studio](https://github.com/mpieniak01/venom-module-brand-studio), [Cooperation Lab](https://github.com/mpieniak01/venom-module-cooperation-lab) | GitHub | Kod, testy i dokumentację poszczególnych modułów opcjonalnych. |
| `data/training/docs/` | Lokalny Git, bez zdalnego repozytorium | Instrukcje treningu, opisy modeli, rejestr prób i zasady retencji. |

Instalację i obsługę Smart Life, także przez telefon w zaufanej sieci lokalnej, opisuje [README modułu](https://github.com/mpieniak01/venom-module-smart-life#readme).

Zmianę kodu wydajemy w repozytorium, które jest jej właścicielem. Kod Academy
należy do Venoma. Robocze plany, opisy PR i prywatne notatki projektu trafiają
do `docs_dev/`. Dane treningowe, logi, wyniki przebiegów i wagi modeli
przechowujemy w `data/training/` poza lokalnym Gitem dokumentacji.

## Aktualna struktura platformy (v1.8.x)

```text
~/venom
├── venom_core/                  # backendowy core platformy
│   ├── api/routes/              # endpointy REST API
│   ├── core/flows/              # przepływy biznesowe i orkiestracja
│   ├── agents/                  # wyspecjalizowani agenci AI
│   ├── execution/               # warstwa wykonawcza i routing modeli
│   ├── perception/              # percepcja (desktop_sensor, audio)
│   ├── memory/                  # pamięć długoterminowa (wektory, graf, workflow)
│   └── infrastructure/          # integracje sprzęt/chmura/broker
├── web-next/                    # frontend Next.js
└── modules/                     # workspace modułów opcjonalnych (osobne repo modułów)
```

Referencyjne drzewo szczegółowe (widok rozszerzony):

```text
~/venom                          # ROOT projektu Venom (repo)
├── .venv/                       # środowisko wirtualne Pythona
├── .env                         # konfiguracja / sekrety (poza Gitem)
├── requirements.txt             # domyślne minimalne zależności API/cloud
├── requirements-full.txt        # pełny legacy zestaw zależności
├── README.md                    # opis projektu (może być pusty na start)
│
├── docs/                        # dokumentacja (angielska, domyślna)
│   ├── PL/                      # dokumentacja po polsku
│   ├── SECURITY_POLICY.md       # oficjalna polityka bezpieczeństwa runtime i autonomii
│   ├── THE_WORKFLOW_CONTROL.md  # kompozytor workflow i przepływ operatorski
│   └── VENOM_DIAGRAM.md
├── docs_dev/                    # dokumentacja deweloperska lokalnie (ignorowana)
│   ├── _backlog/
│   ├── _done/
│   └── _to_do/
│
├── data/                        # dane runtime (nie kod)
│   └── memory/
│       └── lessons_learned.json # pamięć błędów / wniosków
│
├── web-next/                    # Next.js Dashboard (aktywny frontend w v1.0)
│   ├── app/                     # App Router
│   ├── components/              # komponenty React/Shadcn UI
│   ├── lib/                     # utils, types, api clients
│   └── public/                  # static assets
│
├── tests/                       # testy (API, core, itd.)
│   ├── __init__.py
│   └── test_healthz.py          # np. test endpointu /healthz
│
├── logs/                        # logi Venoma
│   └── venom.log                # (tworzone przez logger, nie ręcznie)
│
├── workspace/                   # roboczy katalog na pliki, które Venom tworzy/obrabia
│
├── scripts/                     # narzędzia CLI / pomocnicze skrypty
│   └── genesis.py               # skrypt do tworzenia struktury (GENESIS)
│
└── venom_core/                  # pakiet Pythona – organizm Venoma
    ├── __init__.py
    ├── main.py                  # FastAPI, /healthz, / (UI), spinanie warstw
    ├── config.py                # Settings (Pydantic): ścieżki, modele, ENV
    │
    ├── core/                    # [WARSTWA 1: META] – MÓZG
    │   ├── __init__.py
    │   ├── orchestrator.py      # cykl życia zadania (Orchestrator pipeline)
    │   ├── intent_manager.py    # klasyfikacja intencji (code/research/arch)
    │   ├── policy_engine.py     # etyka, autonomia, poziomy domen
    │   ├── state_manager.py     # stan organizmu, log zadań
    │   ├── model_registry.py    # rejestr modeli (Ollama + HF Hub)
    │   ├── model_manager.py     # lifecycle, wersjonowanie i aktywacja modeli lokalnych
    │   ├── model_router.py      # routing między LLM lokalnym a chmurą
    │   ├── llm_server_controller.py # zarządzanie serwerami LLM (Ollama/vLLM/ONNX)
    │   ├── prompt_manager.py    # zarządzanie template'ami promptów
    │   ├── service_monitor.py   # monitorowanie usług systemowych (status, CPU/RAM)
    │   ├── tracer.py            # RequestTracer (śledzenie kroków i mermaid)
    │   └── dream_engine.py      # [v2.0] System aktywnego śnienia (przesunięty)
    │
    ├── agents/                  # [WARSTWA 2: AGENT SERVICES] – SPECJALIŚCI
    │   ├── __init__.py
    │   ├── architect.py         # planowanie architektury
    │   ├── librarian.py         # struktura repo / plików
    │   ├── coder.py             # generacja kodu
    │   ├── strategist.py        # [v2.0] Strategy Supervisor (Roadmap, KPI)
    │   ├── critic.py            # testy / review
    │   ├── documenter.py        # generowanie dokumentacji
    │   ├── publisher.py         # release notes i publikacja
    │   ├── ghost_agent.py       # wizualna automatyzacja GUI
    │   ├── apprentice.py        # nauka przez obserwację
    │   ├── professor.py         # system edukacji użytkownika
    │   └── oracle.py            # analiza grafu wiedzy (GraphRAG)
    │
    ├── execution/               # [WARSTWA 3: RĘCE] – Semantic Kernel / tools
    │   ├── __init__.py
    │   ├── kernel_builder.py    # konfiguracja SK, rejestracja skills
    │   └── skills/
    │       ├── __init__.py
    │       ├── file_skill.py    # operacje na plikach (safe I/O)
    │       ├── shell_skill.py   # komendy w sandboxie
    │       └── git_skill.py     # obsługa gita (status/diff/commit)
    │
    ├── skills/                  # [WARSTWA 3: NARZĘDZIA MCP] – import z Git (MCP)
    │   ├── mcp_manager_skill.py # zarządzanie importem MCP
    │   ├── mcp/
    │   │   ├── proxy_generator.py # generator proxy MCP
    │   │   └── _repos/            # klony repozytoriów MCP (runtime)
    │   └── custom/              # generowane wrappery MCP (runtime; może pojawić się po pierwszym imporcie)
    │
    ├── perception/              # [WARSTWA 3: ZMYSŁY] – OCZY + ANTENA
    │   ├── __init__.py
    │   ├── eyes.py              # modele vision (Ollama / OpenAI) [Florence-2 v2.0]
    │   ├── audio_engine.py      # silnik audio (Whisper STT + Piper TTS)
    │   └── antenna.py           # web search, scraping
    │
    ├── memory/                  # [WARSTWA 5: HIPOKAMP] – PAMIĘĆ
    │   ├── __init__.py
    │   ├── graph_store.py       # integracja z GraphRAG
    │   ├── vector_store.py      # LanceDB / inne wektorowe storage
    │   └── lessons_store.py     # API do data/memory/lessons_learned.json
    │
    ├── infrastructure/          # [WARSTWA 4: METABOLIZM] – SILNIKI
    │   ├── __init__.py
    │   ├── docker_habitat.py    # zarządzanie kontenerami / sandboxami
    │   ├── message_broker.py    # Redis + ARQ (Hive)
    │   └── hardware_pi.py       # most do Rider-Pi (API, heartbeat)
    │
    └── utils/                   # NARZĘDZIA WSPÓLNE
        ├── __init__.py
        ├── logger.py            # konfiguracja Loguru/Rich
        └── helpers.py           # drobne helpery (ID, czas, konwersje, itd.)
```
