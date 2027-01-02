# chat_operator - Instrukcja operatora czatu

## Cel

`chat_operator` to instrukcja operatorska dla workflow czatu w Venom. Oddziela ona zachowanie czatu, stan, toolsy, konfigurację i zarządzanie cyklem życia od ogólnego podręcznika operatora.

Używaj tego dokumentu, gdy potrzebujesz odpowiedzi operacyjnej na pytania:

- jakie powierzchnie czatu udostępnia Venom,
- jakie toolsy ma obsługiwać czat,
- gdzie leży konfiguracja czatu i sesji,
- jak zarządzać stanem runtime i sesji,
- jakie targety `make` są wspieranym panelem sterowania.

## Szybki start

Użyj tej sekwencji, gdy chcesz rozpocząć workflow Copilot chatu w Venom:

1. Uruchom local-first runtime:
   ```bash
   make local-first-start MODEL=qwen2.5-coder:7b
   ```
2. Potwierdź, że runtime działa:
   ```bash
   make local-first-status
   ```
3. Użyj lokalnego lane Copilot dla zwykłej odpowiedzi:
   ```bash
   make local-first-codex MODEL=qwen2.5-coder:7b PROMPT='Powiedz tylko OK.'
   ```
4. Użyj lane repo-truth, gdy odpowiedź musi odzwierciedlać aktualny stan repo:
   ```bash
   make local-first-repo-truth-agent MODEL=qwen2.5-coder:7b PROMPT='Przeanalizuj stan repo i podaj kolejny krok.'
   ```
5. Jeśli potrzebujesz pełnego kontraktu runtime, przejdź do `CHAT_SESSION.md`.

Zasada praktyczna:

- `local-first-codex` do zwykłej rozmowy,
- `local-first-repo-truth-agent` gdy odpowiedź zależy od `git status` / `git diff`,
- jeśli celowo chcesz `qwen3.5:9b`, doinstaluj go w Ollama i podaj `MODEL=qwen3.5:9b`,
- dla Agent-mode w VS Code trzymaj lokalny kontrakt modeli (`chat.model=qwen3.5:9b`, `chat.utilityModel=qwen3:4b`),
- `CHAT_SESSION.md` gdy potrzebujesz routingu, sesji lub szczegółów cyklu życia.

## Venom Agent (`@venom-agent`)

`@venom-agent` to lokalny participant czatu VS Code z `tools/vscode-chat-executor`.
Uruchamia ograniczoną pętlę agentic na toolach dostępnych w workspace:

- `venom_git_status` dla komend git read-only,
- `venom_search_code` dla wyszukiwania kodu przez ripgrep,
- `venom_read_file` dla kontekstu plików po liniach,
- `venom_exec_safe` gdy `venom.execution.allowExec=true`.

Uwagi o zachowaniu:

- `venom_git_status` może wykonać komendy git poza krótką allowlistą po jawnej modalnej zgodzie.
- `venom_exec_safe` jest opt-in i ograniczony do `pytest`, `ruff check`, `mypy`, `npm test` oraz udokumentowanych targetów testowych Makefile widocznych w `make local-first-help`, takich jak `test`, `test-web-unit`, `test-web-e2e`, `test-web-turbo-smoke` i `test-web-turbo-smoke-clean`.
- `@venom-agent` jest przydatny do repo-truth, search i wąskiego test/lint exec, ale nie jest ogólnym nieograniczonym shellem.

## Troubleshooting Copilot Agent (surowy JSON zamiast wykonania narzedzia)

- Upewnij sie, ze `chat.tools.terminal.autoApprove` dopuszcza bezpieczne komendy read-only git (`git status`, `git diff --shortstat`, `git branch --show-current`, `git rev-parse --short HEAD`).

Objaw:

- odpowiedz czatu pokazuje JSON typu `{\"name\":\"run_command\", ...}` zamiast wyniku narzedzia.

Znaczenie:

- biezaca sesja czatu nie wykonuje realnej petli tool-call dla tego turnu/modelu/trybu.
- karty handoff w UI sa tylko sugestia po odpowiedzi; nie sa dowodem, ze subagent naprawde wystartowal.
- prawdziwa delegacja musi pojawic sie w Agent Debug Log / Chat Debug View jako event `agent` lub `runSubagent`, po ktorym wraca evidence.

Wymagana naprawa operatorska w sesji VS Code:

1. Upewnij sie, ze czat jest w trybie `Agent` (nie tylko Ask).
2. Otworz tools picker i wlacz wymagane narzedzia dla tego requestu.
3. Uzyj lokalnego kontraktu modeli dla Agent mode:
   - `chat.model=qwen3.5:9b`
   - `chat.utilityModel=qwen3:4b`
4. Dla intencji `sprawdz status git` stosuj `single-command policy`:
   - uruchom tylko `git status --short --branch` jeden raz,
   - nie uzywaj `/create-prompt`, `/explain` ani list wielu komend,
   - zwroc najpierw wynik komendy, potem maksymalnie jedna krotka linie nastepnego kroku.
5. Powtorz turn z jawnym poleceniem:
   - `Uzyj teraz handoffu do subagenta. Przekaz repo-truth do Venom Local-First Orchestrator i zwroc tylko evidence subagenta.`
6. Jesli dalej widzisz surowy JSON payload, otworz:
   - Agent Debug Log,
   - Chat Debug View,
   i sprawdz, czy realny tool-call zostal wywolany czy pominiety.

Pamietaj, ze `@venom-agent` nie jest ograniczony do krótkiej read-only allowlisty git:

- komendy git poza allowlistą mogą być uruchomione po jawnej zgodzie,
- arbitralny shell nadal jest blokowany, chyba że `venom.execution.allowExec=true` i komenda należy do wąskiego safe-exec subsetu.

Gdy tool jest pomijany:

- traktuj turn jako `tool_unavailable_or_unsupported_session`;
- nie akceptuj pseudo-JSON komend jako poprawnego wyniku.

## Co obsługuje operator czatu

Przykłady dla Wikipedii, pogody, wiadomości i rachunków oraz mapę narzędzi Full zawiera [katalog umiejętności czatu](UMIEJETNOSCI_CZATU.md).

| Powierzchnia lub intencja | Co robi | Uwagi |
| --- | --- | --- |
| Chat Cockpit | Ogólna rozmowa z asystentem w UI | Domyślna powierzchnia konwersacyjna |
| `@venom-agent` | Lokalny participant VS Code oparty o `tools/vscode-chat-executor` | Toolsy workspace, ograniczona pętla i opcjonalny safe exec |
| `GENERAL_CHAT` | Odpowiedzi operacyjne, stan repo, API, docs, skrypty | Idzie do LLM, jeśli nie jest wymagany tool |
| Akcje pamięci | `recall()` i `memorize()` przez `MemorySkill` | Używane dla preferencji i trwałych faktów |
| Akcje kalendarza | `read_agenda()` i `schedule_task()` przez `GoogleCalendarSkill` | Opcjonalne, nie jest to główny temat czatu |
| Cykl życia sesji | Ciągłość, reset i utrwalanie sesji | Wykorzystuje `session_id` i pliki session store |
| Tryby czatu | `Direct`, `Normal`, `Complex` | Szczegóły routingu są w `CHAT_SESSION.md` |
| Higiena sesji | Zasady streszczeń i retencji pamięci | Model pamięci jest opisany w `MEMORY_LAYER_GUIDE.md` |
| Repo analiza | `git status`, `git diff`, zakres kontraktu API | Domyślny przypadek użycia |
| Remodel dokumentacji i skryptów | Zmiana docs i skryptów pod kontrakt czatu | Preferowana forma pracy |

### Samodzielne powitania

Przy włączonej osobowości samodzielne „Dzień dobry” może otrzymać lokalną
odpowiedź w nowej rozmowie Direct albo w lokalnym Studio Normal. Ta sama reguła
działa dla transkrypcji z dotychczasowego toru głosowego. Venom dobiera język
i styl profilu, a odpowiedź zapisuje w wątku bez wywołania modelu. Powitanie
połączone z prośbą lub wpisane w trwającej rozmowie korzysta ze zwykłej ścieżki
odpowiedzi, która uwzględnia wcześniejsze instrukcje. Gdy aktywny jest
natywny adapter tekstowy Omni, Direct używa jego ścieżki także dla żądań
przypiętych samym hashem konfiguracji. Gdy wybrano OpenRouter, zwykłe
powitanie Direct trafia do tego dostawcy.

### Kalkulator w Studio Normal

W lokalnym Studio Normal, przy wyłączonych notatkach, wpisz np. `Kalkulator: (4 × 13 + 3 × 7) zł`. Venom podaje wynik `73 zł` i zapisuje go w historii sesji. Polecenie przyjmuje jedno wyrażenie arytmetyczne i opcjonalną jednostkę. Do obliczenia nie potrzeba odpowiedzi modelu ani danych z sieci. W tej samej sesji można zmienić lub przeformatować poprzedni wynik. Pełne nowe działanie można podać w osobnym poleceniu. Studio korzysta z wartości podanych przez użytkownika i prosi o doprecyzowanie niejednoznacznej pozycji, ilości, ceny jednostkowej lub podstawy rabatu.

W lokalnym Studio Normal przy wyłączonych notatkach można też podać opis. Na przykład `Rachunek: 2 koce po 15 zł i 3 lampy po 6 zł.` daje 48 zł z rozbiciem na pozycje. W tej samej rozmowie `Zmień cenę lampy z 6 zł na 5 zł.` zmienia sumę na 45 zł. Polecenie `Wycofaj lampy z rachunku.` pozostawia 30 zł. Każda pozycja wymaga nazwy, całkowitej ilości i jednostkowej ceny w PLN. Przy braku ceny, niejasnym zakresie lub koszcie dostawy Studio prosi o doprecyzowanie. Studio oblicza jawną zniżkę dla określonej liczby biletów, np. `Kalkulator: sześć biletów po 17 zł, dwa z nich mają zniżkę po 4 zł. Jaki koszt razem?`. Inne opisy rabatów mogą wymagać doprecyzowania. Pełną nową listę można rozpocząć od `Nowy rachunek:`. Kontynuacja typu `Lampy jednak kosztują po 5 zł. Podaj nową sumę.` zmienia tylko wskazaną cenę jednostkową i zachowuje pozostałe ilości oraz ceny.

### Jawne narzędzia i fakty z rozmowy

Użyj `/kalkulator (7 + 3) × 4` do obliczeń, a `/wiki Grąd` do odczytu wstępu z hasła polskiej Wikipedii o dokładnym tytule. Studio Normal rozpoznaje też samodzielne wyrażenia i krótkie pytania o wynik. Wikipedia wymaga dostępu do sieci. Fragment hasła pozostaje po polsku.

Pytanie o możliwości Venoma otwiera pomoc aplikacji. Gdy kolejne pytanie odnosi się do faktów podanych w tej sesji, czat dobiera wcześniejsze wypowiedzi użytkownika w granicach limitu kontekstu runtime. Na jawne żądanie dołącza też włączone notatki. Ogólne pytania badawcze przechodzą przez standardowy routing.

W czacie obsługiwanym przez orkiestrator zwykłe pytania, np. „Co to jest kwadrat?”, trafiają do agenta rozmowy (`KNOWLEDGE_SEARCH`). Zadania sklasyfikowane jako `FILE_OPERATION` trafiają do agenta plików. Aby jawnie wybrać tego agenta, użyj prefiksu `/file`. Aby wyświetlić zawartość katalogu roboczego w trybie automatycznym i tylko do odczytu, podaj katalog w cudzysłowie, np. `Wypisz pliki w katalogu "docs"`. Jeśli parser listowania nie rozpozna polecenia, obowiązuje standardowa klasyfikacja. Nazwa `docs` bez cudzysłowu może wtedy trafić do obsługi dokumentacji.

### Pamięć pomieszczeń Vision

W zaufanym panelu operatora zapytaj „Gdzie jest laptop?”, „Kiedy go widziałeś?” lub „Co jest w salonie?”. Dla własnej nazwy z katalogu użyj „Vision, gdzie jest [nazwa]?”. Przy kilku pasujących obiektach podaj numer z listy. Wybór dotyczy bieżącej rozmowy, aktora i trybu czatu, wygasa po pięciu minutach. Każdy odczyt ponownie sprawdza uprawnienia operatora. Odpowiedź korzysta z ustawionego języka PL, EN lub DE. Przypisane miejsce oraz czas i źródło potwierdzenia przez operatora są podawane oddzielnie. Przy niedostępnym Vision rozpoznane pytanie otrzymuje lokalny komunikat. Odczyt nie otwiera kamer ani nie przekazuje danych katalogu modelowi językowemu. Prywatne odpowiedzi dostawcy wraz z odpowiadającymi im pytaniami są widoczne w historii zaufanego operatora. Kolejne wywołania modeli i streszczenia pomijają te tury. Są również wyłączone z automatycznego indeksowania w pamięci i zapisywania jako notatki czatu.

Użyj „Vision, mapy”, aby odczytać stan zapisanych map, „Vision, źródła”, aby zobaczyć zarejestrowane źródła, „Co widzi Vision w salonie?”, aby sprawdzić źródła z zapisaną lokalną kalibracją pomieszczenia, lub „Vision, stan kalibracji”, aby odczytać zapisane wyniki kalibracji. Odpowiedź korzysta z zapisanych dowodów. Aktualna dostępność, widoczność i synchronizacja źródeł oraz wspólna pozycja przestrzenna i fuzja źródeł pozostają niepotwierdzone.

### Whisper w Studio i Full

Domyślne wartości to `WHISPER_BEAM_SIZE=5` i `WHISPER_COMPUTE_TYPE=int8`. Przy konfiguracji Whispera na CUDA opcja `WHISPER_CPU_FALLBACK=true` pozwala powtórzyć odczyt na CPU po błędzie CUDA. Dekoder korzysta wtedy z CPU INT8 do końca życia instancji, także przy ponownym ładowaniu modelu.

### Propozycje operacji w prywatnym pilocie Studio

Obsługa propozycji w czacie jest domyślnie wyłączona. W prywatnym Studio
deweloperskim włącz na frontendzie obie flagi
`NEXT_PUBLIC_STUDIO_OPERATION_CHAT_PROPOSALS=1` i
`NEXT_PUBLIC_STUDIO_OPERATION_SIMULATOR=1`. W lokalnym API ten pilot wymaga
`VENOM_STUDIO_OPERATION_SIMULATOR=1` oraz
`VENOM_STUDIO_OPERATION_FILE_PILOT=1`.

Jeśli do wiadomości nie dołączono materiałów, jawne polskie polecenie takie jak
`Ustaw wpis ST-01 na 24 cm` otwiera podgląd w panelu operacji. Obsługiwany jest
wyłącznie testowy wpis `ST-01` z całkowitą wartością od 1 do 10 000 cm.
Gdy wartość wymaga doprecyzowania albo wpis jest nieobsługiwany, Studio
pokazuje komunikat i zachowuje szkic bez wysyłania go do modelu. Korekta
unieważnia poprzednią zgodę. Aby zapisać nową wartość, zatwierdź aktualny podgląd
w panelu. Pozostałe wiadomości trafiają do zwykłego czatu.

### Źródła publiczne w Studio Normal

W polskim czacie Studio Normal kieruje pytania o bieżącą pogodę do źródła
pogodowego, wiadomości i zmienne fakty do wyszukiwarki, a ogólne pytania
encyklopedyczne do polskiej Wikipedii. Gdy brakuje artykułów, regionalne RSS
może dostarczyć datowane nagłówki. Krótkie dopytanie o pogodę może odziedziczyć
temat z poprzedniej tury. Prognozy są niedostępne. Do źródeł trafia bieżące
pytanie. Notatki i prywatne prośby pozostają lokalnie.
[Konfiguracja źródeł](CHAT_PUBLIC_SOURCES.md)

Jawne polecenie odczytu RSS ma pierwszeństwo przed wyszukiwaniem hasła w
Wikipedii. Jeśli użytkownik wskazał temat wiadomości, brak artykułu nie
uruchamia odczytu ogólnych nagłówków.

W lokalnym Studio Normal z wyłączoną kwalifikacją Academy polecenie
„Odczytaj pierwszy nagłówek BBC z RSS. Podaj datę i link.” pokazuje oznaczony
oryginał, datę publikacji i link bezpośrednio z kanału. Odpowiedź wskazuje
zakres odczytu. Jeśli kanał nie dostarczył pozycji, Studio informuje o braku
odczytu. Dostęp do kanału wymaga poziomu autonomii z dostępem do sieci.

Ustawienie `ACADEMY_QUALIFIED_CHAT_ENABLED` na True włącza sprawdzanie
odpowiedzi Academy w Studio oraz weryfikowany zapis do kalendarza.
Domyślna wartość to False. Po wyłączeniu flagi Studio działa w zwykłym
trybie czatu. Studio zapisuje dostępne zweryfikowane dowody Wikipedii, RSS, pogody oraz fragmentów artykułów w historii sesji, gdy odpowiedź zawiera tekst, zakończyła się i nie została ucięta. Zapis działa też przy wyłączonej kwalifikacji Academy. Po strumieniu Studio odświeża historię sesji, by pokazać powiązane z odpowiedzią dowody. Przy wyłączonych notatkach pytanie o ten sam fakt lub jego źródło może użyć dowodu z bezpośrednio poprzedniego zakończonego odczytu. Nowe wyszukiwanie wynika z bieżącej prośby i podlega aktualnym ograniczeniom użytkownika. Samodzielne Studio pod
adresem /chat2 oferuje zwykły czat z wyłączonym selektorem natywnego tekstu.

Na prośbę o link do użytego źródła Studio może zwrócić sam sprawdzony URL
z poprzedniego odczytu. Gdy w zapisanym dowodzie jest kilka możliwych adresów,
Studio informuje o niejednoznaczności. [Kontynuowanie odczytu źródła w Studio](STUDIO.md#rachunki-i-sprawdzone-źródła-w-trybie-normal).

Flaga `ACADEMY_GEMMA_STUDIO_PLAIN_STREAMING_ENABLED` domyślnie jest wyłączona.
Przy włączonej kwalifikacji Academy dla lokalnej Gemmy 12B Q4_K_M kieruje
rozpoznane szkice Studio Normal do natywnego strumienia Ollamy `/api/chat`,
jeśli mogą być ponowione po ucięciu. Jawna prośba o odpowiedź bez strumienia
wciąż korzysta ze ścieżki pełnego szkicu. Gdy włączono `ACADEMY_GEMMA_STUDIO_SEMANTIC_REVIEW_ENABLED`, szkic kwalifikujący się do przeglądu przechodzi ścieżką pełnej odpowiedzi także przy włączonym natywnym strumieniu. `ACADEMY_GEMMA_STUDIO_PROVENANCE_ENABLED` może oddzielić wcześniejsze fakty użytkownika od szkiców asystenta. Obie flagi domyślnie są wyłączone.

Flaga ACADEMY_GEMMA_REVIEW_RETRY_ENABLED włącza pilotaż dla krótkich
zaproszeń na przegląd bez ustalania terminu. Domyślnie jest wyłączona. Wymaga
włączonej kwalifikacji Academy, lokalnej Gemmy 12B Q4_K_M i trybu Studio bez
notatek. Po ucięciu Studio dopuszcza jedno ponowienie i sprawdza jego treść
względem polecenia. W pierwszym pełnym szkicu może też usunąć dopisaną
informację o wysłaniu materiału, prośbę o opinie, pytanie o dostępność lub
obietnicę ustalenia terminu lub późniejszego kontaktu. Rozpoznaje też jawnie
zamówione uwagi i odróżnia możliwość dołączenia gotowego PDF po uzyskaniu
zgody od jego wysłania. Ta kontrola działa w rozmowie bez wcześniejszej
tury użytkownika. Dla jawnych, rozpoznanych korekt Studio korzysta z faktów
użytkownika w ostatniej turze historii. Przy zadaniu z czasem pyta, czy dana
liczba obejmuje dwie czynności łącznie, czy każdą z osobna. W rozpoznanych
przypadkach zachowuje też drugą opcję lub metodę podziału po korekcie.
Rozpoznana prośba i jej wycofanie są zapisywane oddzielnie od potwierdzenia
wykonania.

Przy włączonej fladze `ACADEMY_GEMMA_STUDIO_ORDINARY_REPAIR_ENABLED`
lokalna Gemma w Studio Normal może obsłużyć rozpoznane prośby o codzienną
pomoc przed generowaniem odpowiedzi. Dotyczy to np. gier słownych dla pary,
doboru pokrowca według wymiarów i krótkiej próby znanego fragmentu. Jeśli
polecenie nie pasuje do lokalnej reguły, Studio korzysta ze zwykłej ścieżki
modelu. Niektóre prośby otrzymują dodatkowe wskazówki dotyczące ograniczeń
i formy odpowiedzi. Kontrola zachowuje jawną liczbę zdań przy prośbie
o jedną czynność.

Przy rozpoznanym pytaniu o wykres nagrania Studio może wyjaśnić, jak sprawdzić
obecność sygnału bez odtwarzania. Z samego wykresu nie da się ocenić
zrozumiałości mowy. Studio uwzględnia jawny zakaz użycia słuchawek.

Weryfikowany zapis do kalendarza zwraca sukces po potwierdzeniu parametrów
przez Google. Gdy Google zwróci identyfikator, ale parametry pozostaną
niepotwierdzone, formularz pokaże identyfikator i użyje tego samego klucza
przy ponowieniu. Serwer sprawdzi istniejące wydarzenie przed nowym zapisem.
Błąd bez znanego identyfikatora kończy się statusem error.

### Kampanie Academy

W lokalnym czacie pełnego Venoma wpisz `/academy`, aby zobaczyć komendy kampanii. Ta ścieżka wymaga włączonego Academy i działa lokalnie niezależnie od wybranego modelu. `start` wymaga identyfikatora i hasha zapisanego planu. `start` i `resume` czekają, gdy kolejka jest wstrzymana lub osiągnęła limit zadań. `stop` jest dostępne podczas pauzy. [Polecenia kampanii Academy](ACADEMY_EKSPERYMENTY.md#sterowanie-kampanią-z-czatu-venom)

### Czego ten operator nie obsługuje

- generowania kodu i zmian w repo,
- researchu i web browsing,
- routingu slash tooli poza czatem,
- polityki release/deploy.

Domyślny zakres rozmowy to:

1. stan gałęzi git,
2. zakres kontraktu API,
3. analiza i przemodelowanie dokumentacji,
4. analiza i przemodelowanie skryptów,
5. dopiero potem reszta tematów pomocniczych.

Te obszary mają własne toolsy, agentów i dokumenty workflow.

## Kanoniczne odnośniki

- [THE_CHAT.md](THE_CHAT.md)
- [CHAT_SESSION.md](CHAT_SESSION.md)
- [TOOLS_USAGE_GUIDE.md](TOOLS_USAGE_GUIDE.md)
- [CONFIG_PANEL.md](CONFIG_PANEL.md)
- [RUNTIME_PROFILES.md](RUNTIME_PROFILES.md)
- [MEMORY_LAYER_GUIDE.md](MEMORY_LAYER_GUIDE.md)

Te dokumenty zawierają szczegóły techniczne. Ten dokument jest operacyjnym punktem wejścia.

## Gdzie leży konfiguracja

### Stan sesji i UI

- `web-next/lib/session.tsx`
- `web-next/components/cockpit/cockpit-home.tsx`
- klucze `localStorage` przeglądarki:
  - `venom-session-id`
  - `venom-next-build-id`
  - `venom-backend-boot-id`

### Stan sesji i pamięci po stronie backendu

Po włączeniu zapamiętywania w **Konfiguracja → Osobowość** w lokalnej sesji operatora wpisz „Zapamiętaj, że wolę krótkie odpowiedzi w punktach”. „Tym razem odpowiedz szczegółowo” zmienia tylko bieżącą odpowiedź. Stałe ustawienia zmienisz lub usuniesz w **Osobowości**. Wskazówkę zadaniową, np. „przy wdrożeniach wolę krótką checklistę”, usuń przez **Graf wiedzy → Pamięć**. Usunięty wpis przestaje wpływać na kolejne tury.

- `venom_core/core/orchestrator/session_handler.py`
- `venom_core/services/session_store.py`
- `data/memory/session_store.json`
- `data/memory/state_dump.json`
- `data/memory/lancedb`

W Chat 2.0 historia wątku jest zapisywana w Studio i Full. W Normal zaznacz **Użyj notatek**, aby odczytać notatki dla bieżącego pytania. Opcja domyślnie jest wyłączona. **Zapisz jako notatkę** indeksuje wybraną ukończoną odpowiedź w Direct lub Normal.

W Direct, zapisując salę i godzinę wydarzenia, podaj jego nazwę w cudzysłowie. W kolejnych wiadomościach możesz użyć tej nazwy, aby zaproponować, zatwierdzić lub odrzucić zmianę. Aby odczytać aktualne ustalenia i oczekujące propozycje, napisz w tym samym wątku np. `Dla „Ceramika”: Podaj aktualne ustalenia.`.

W trybie Direct w panelu Głos w Full zwolnienie przycisku nagrywania wysyła ostatni fragment dźwięku. Wybór toru głosowego pozostaje zablokowany podczas oczekiwania na serwer, przetwarzania tury i odtwarzania odpowiedzi. Tor można zmienić po zakończeniu tych czynności.

W rozmowie głosowej Studio i w trybie Direct w panelu Głos w Full selektor trybu odpowiedzi Omni udostępnia eksperymentalne opcje **Natywny tekst i mowa** oraz **Natywna mowa**. Wymagają one lokalnego Ollama z aktywnym LFM3-Omni-2B i przypiętego zestawu plików modelu bez dowiązań, wskazanego przez `OMNI_NATIVE_SNAPSHOT` na hoście Linux z CUDA. Oba tryby przyjmują polskie nagranie do 30 sekund i opcjonalny obraz. Aby po błędzie wrócić do standardowej ścieżki, wybierz **Dotychczasowy tor głosowy**. Venom zachowuje wybrany tryb po błędzie tury.

W polskiej rozmowie głosowej w Studio lub Full Direct pytanie o komunikat z ekranu bez obrazu może zwrócić lokalną prośbę o zdjęcie lub zrzut. Odpowiedź ma `response_source: missing_visual_input` i powstaje bez generowania przez model. Dotyczy zwykłego żądania Direct na lokalnej Ollamie bez notatek i własnych instrukcji systemowych. Wcześniejsza rozmowa niezwiązana z widokiem nie blokuje tej odpowiedzi. Dołączone materiały lub historia, która może zawierać treść komunikatu, trafiają zwykłą ścieżką.

Gdy bezpośrednia tura głosowa ma `polish_voice`, aktywny jest kwalifikowany lokalny Omni, żądanie zawiera zwykły tekst bez notatek i nie obowiązuje własny prompt systemowy ani kontekst, Venom może lokalnie odpowiedzieć na ograniczoną grupę jawnych polskich faktów. Taka odpowiedź ma `response_source: polish_voice_facts`. Jeśli choć jeden warunek nie jest spełniony albo resolver nie potrafi bezpiecznie ustalić odpowiedzi, żądanie przechodzi zwykłą ścieżką promptu i modelu.

### Toolsy czatu i konfiguracja runtime

- `venom_core/memory/memory_skill.py`
- `venom_core/execution/skills/google_calendar_skill.py`
- `venom_core/services/config_manager.py`
- `venom_core/services/runtime_controller.py`
- `config/chat_operator/venom_operator_tool_profile.json`
- `config/chat_operator/agent_state_registry.json`
- `.env`
- `.env.dev`
- `config/env-history/`

### Istotne klucze środowiskowe

- `AI_MODE`
- `LLM_LOCAL_ENDPOINT`
- `LLM_MODEL_NAME`
- `ENABLE_GOOGLE_CALENDAR`
- `GOOGLE_CALENDAR_CREDENTIALS_PATH`
- `GOOGLE_CALENDAR_TOKEN_PATH`
- `VENOM_CALENDAR_ID`
- `MEMORY_ROOT`

## Jak zarządzać runtime czatu

Środowisko local-first powinno być zarządzane przez jawne i powtarzalne targety `make`, a nie przez jednorazowe komendy shellowe.

### Natywny adapter tekstowy Omni

W trybie Direct na `/chat2` wybierz adapter tekstowy Omni i użyj akcji
wczytania i sprawdzenia. Przed uruchomieniem API skonfiguruj katalog adapterów,
snapshot modelu i środowisko PEFT. Akcja przywracania wczytuje poprzedni adapter.
Osobna akcja powrotu do zwykłego runtime wyłącza nakładkę, także po zmianie
runtime działającego pod nakładką.

Klucze środowiskowe i procedurę odbioru opisuje [instrukcja runtime Omni](OMNI_NATIVE_TEXT_RUNTIME.md).

### Synchronizacja wyboru silnika i modelu

Po starcie stosu formularze czatu pokazują aktywny silnik i model zgłoszone przez runtime. Zmiany potwierdzone przez backend automatycznie aktualizują otwarte formularze. Niezatwierdzony wybór jest zachowywany, dopóki aktywny silnik i model się nie zmienią. Zmiana któregokolwiek z nich resetuje ten wybór. Aktywny model jest widoczny także przed pojawieniem się jego wpisu w katalogu. Jeśli wybrany model lokalny zniknie z katalogu, przed wysłaniem wybierz inny model.

Dane runtime są współdzielone w obrębie karty przeglądarki. Odświeżanie wyzwalają zdarzenia runtime i powrót do widocznej karty. Zapasowe interwały wynoszą 60 sekund dla aktywnego runtime oraz 120 sekund dla katalogu.

### Cykl życia runtime

1. Start lokalnego runtime czatu:
   ```bash
   make local-first-start MODEL=qwen2.5-coder:7b
   ```
2. Sprawdź stan runtime:
   ```bash
   make local-first-status
   ```
3. Uruchom lokalny kanał Codex:
   ```bash
   make local-first-codex MODEL=qwen2.5-coder:7b PROMPT='Powiedz tylko OK.'
   ```
4. Uruchom lane agenta repo-truth-first (wstrzykuje realny preflight `git status`/`git diff` do promptu):
   ```bash
   make local-first-repo-truth-agent MODEL=qwen2.5-coder:7b PROMPT='Przeanalizuj stan repo i podaj kolejny krok.'
   ```
   - intencje repo-truth są teraz kierowane do execution-first lane Git, więc `sprawdz status git` ma zwracać evidence zamiast planu/listy komend.
5. Zwolnij pamięć modelu:
   ```bash
   make local-first-unload MODEL=qwen2.5-coder:7b
   ```
6. Zatrzymaj local-first runtime:
   ```bash
   make local-first-stop
   ```

Przy włączonej kontroli dostępu do silnika czat, głos, benchmarki i zmiany modelu korzystają ze wspólnej kolejki według kolejności zgłoszeń. Oczekujące żądania są przechowywane w pamięci i znikają przy restarcie.

Nadzorca może automatycznie odzyskać silnik, jeśli potwierdzi, że przerwane operacje należą do skonfigurowanego lokalnego endpointu i wszystkie aktywne żądania się zakończyły. Użyj **Recover LLM**, gdy endpoint lub właściciel wymaga ręcznej weryfikacji. Dev i preprod zachowują kwarantannę dla generowania bez przypisanego endpointu. [Kwarantanna i odzyskiwanie runtime](../RUNTIME_ADMISSION.md)

Po przerwaniu `runtime_startup` nadzorca musi potwierdzić zakończenie procesu właściciela. Sprawdza procesy robocze bez wyładowania modelu Ollama. Aktywny proces na innym lokalnym endpoincie może opóźnić odzyskanie, bo kontrola obejmuje cały host. Nadzorca ponawia ją po 15 sekundach. Mieszane grupy operacji startu i generowania wymagają ręcznej weryfikacji.

### Diagnostyka Full

W trybie Normal użyj **Sprawdź Venoma**, **Sprawdź Rider-Pi** lub **Sprawdź Venoma i Rider-Pi**. Odczyt wymaga dostępu operatora. Raport podaje źródło, czas pomiaru, zakres odczytu i następny krok. Końcówka logu jest ograniczona do 16 KiB. Raport zawiera liczniki ostrzeżeń i błędów.

W trybie Normal polecenie **Wypisz pliki i katalogi w katalogu głównym workspace** pokazuje aktualne pozycje z workspace Venoma. Aby wskazać podkatalog, użyj np. **Wypisz pliki w katalogu "docs"**. Odczyt dotyczy jednego poziomu i wymaga uprawnień operatora oraz odczytu plików.

**Jak sprawdzić Venoma i Rider-Pi?** zwraca polecenia z tej sekcji. Gdy API jest niedostępne, launcher sprawdzi właścicieli procesów na hoście.

```bash
make status VENOM_VARIANT=venom PROFILE=full ENVIRONMENT=dev
curl --fail --max-time 5 'http://127.0.0.1:8000/api/v1/system/services'
curl --fail --max-time 5 'http://127.0.0.1:8000/api/v1/rider/status?section=overview'
```

Jeśli token dostępu Ridera jest włączony, do ręcznej sondy statusu użyj uwierzytelnionego lokalnego klienta.

Dla profilu z innym portem użyj portu jego API. Jeśli stos uruchomiono z własnym plikiem środowiska, przekaż ten sam `ENV_FILE` do polecenia `make status`. Częściowy odczyt wymienia dostępne sekcje i braki. Oś `lx` opisuje składową liniową, a `az` obrotową. ACK dokumentuje przyjęcie komendy. Fizyczny skutek wymaga odrębnego pomiaru.

### Walidacja i probki

1. Probe modeli do pracy z feedbackiem:
   ```bash
   make local-first-feedback-probe
   ```
2. Macierz stabilności tool-call:
   ```bash
   make local-first-tool-flake-probe
   ```
3. Diagnostyka lokalnego chatu:
   ```bash
   make local-first-chat-diagnostics
   ```
   - macierz można nadpisać przez `MODELS`, `CHANNELS`, `PROMPT_VARIANTS`, `IGNORE_RULES`
   - `SHELL_ONLY=1` uruchamia prosty baseline repo bez wywołań modeli
4. Probe higieny outputu Copilot (wykrywanie wycieku surowego JSON tool-call do odpowiedzi asystenta):
   ```bash
   make local-first-copilot-chat-output-probe
   ```
   - domyślne źródło kontraktu: `config/chat_operator/copilot_chat_output_contract.json`
   - domyślny raport wejściowy: `test-results/234/chat_diagnostics.json`
5. Gate higieny outputu Copilot (ponawia diagnostykę i wymusza brak surowego JSON tool-call w odpowiedzi asystenta):
   ```bash
   make local-first-copilot-chat-output-gate
   ```
6. Probe sesji/modelu Copilot Agent (walidacja modelu i ustawień dla stabilnego tool-loop):
   ```bash
   make local-first-copilot-agent-session-probe
   ```
7. Repo-truth preflight probe (twardy preflight prawdziwego `git status` przed odpowiedzia agenta):
   ```bash
   make local-first-repo-truth-preflight-probe MODEL=qwen2.5-coder:7b
   ```
7. Walidacja konfiguracji agentów i promptów:
   ```bash
   make local-first-agent-config-validate
   ```
8. Probe evidencji z VS Code Agent Debug Log (wyeksportuj JSON sesji z panelu Agent Debug Log, potem zwaliduj evidence local tool-loop):
   ```bash
   make local-first-vscode-agent-log-probe LOG_FILE=/absolute/path/to/agent-session.json
   ```
6. Probe kontraktu terminala (`VSCODE_AGENT`):
   ```bash
   make local-first-vscode-agent-probe
   ```
7. Probe ustawień utility modeli (`chat.utilityModel` / `chat.utilitySmallModel`):
   ```bash
   make local-first-utility-models-probe
   ```
   - domyślne źródło kontraktu: `config/chat_operator/vscode_chat_models_contract.json`
   - opcjonalny override lokalny: `make local-first-utility-models-probe SETTINGS_FILE=.vscode/settings.json`
8. Probe workspace context (`AGENTS.md`, podlinkowane przewodniki agentów, `#codebase`, metadata local index):
   ```bash
   make local-first-workspace-context-probe
   ```
   - domyślne źródło kontraktu: `config/chat_operator/vscode_workspace_context_contract.json`
   - opcjonalny override lokalny: `make local-first-workspace-context-probe SETTINGS_FILE=.vscode/settings.json`
9. Decision gate (finalny kontrakt modeli i routingu):
   ```bash
   make local-first-decision-gate
   ```
   - domyślne źródło kontraktu: `config/chat_operator/decision_gate_contract.json`
   - opcjonalny override: `make local-first-decision-gate CONTRACT_FILE=...`
   - tryb strict (FAIL gdy brak exact repo-truth run): `make local-first-decision-gate STRICT_REPO_TRUTH=1`
10. Probe kontraktu pelnego agenta:
   ```bash
   make local-first-full-agent-contract-probe
   ```
   - domyślne źródło kontraktu: `config/chat_operator/venom_full_agent_contract.json`
   - opcjonalny override: `make local-first-full-agent-contract-probe CONTRACT_FILE=...`
11. Probe debug loopu pelnego agenta:
    ```bash
    make local-first-full-agent-debug-probe
    ```
    - domyślne źródło kontraktu: `config/chat_operator/venom_full_agent_debug_contract.json`
    - opcjonalny override: `make local-first-full-agent-debug-probe CONTRACT_FILE=... SETTINGS_FILE=...`
12. Probe implementacyjnego handoffu:
    ```bash
    make local-first-full-agent-handoff-probe
    ```
    - domyślne źródło kontraktu: `config/chat_operator/venom_full_agent_handoff_contract.json`
    - opcjonalny override: `make local-first-full-agent-handoff-probe CONTRACT_FILE=...`
13. Probe użycia tooli pełnego agenta:
    ```bash
    make local-first-full-agent-tool-probe
    ```
    - domyślne źródło kontraktu: `config/chat_operator/venom_full_agent_tool_contract.json`
    - opcjonalny override: `make local-first-full-agent-tool-probe CONTRACT_FILE=...`
14. Finalny gate pełnego agenta:
    ```bash
    make local-first-full-agent-gate
    ```
    - agreguje personę, użycie tooli, debug i handoff pełnego agenta
    - opcjonalny override: `make local-first-full-agent-gate PERSONA_REPORT=... TOOL_REPORT=... DEBUG_REPORT=... HANDOFF_REPORT=...`
15. PR237 probe gotowosci srodowiska i indeksu repo:
    ```bash
    make local-first-env-index-readiness-probe
    ```
    - domyslne zrodlo kontraktu: `config/chat_operator/venom_agent_decision_contract.json`
16. PR237 probe evidence decyzji agenta:
   ```bash
   make local-first-agent-decision-evidence-probe
   ```
   - waliduje schema evidence (`repo_truth`, `tools_used`, `decision`, `next_step`) z lane repo-truth-first
17. PR238G probe rejestru stanu agenta:
   ```bash
   make local-first-agent-state-registry-probe
   ```
   - zbiera kanoniczny rejestr stanu agenta i środowiska oraz live snapshot repo truth
18. PR237 probe policy enforcement:
   ```bash
   make local-first-policy-enforcement-probe
   ```
   - waliduje repo-level hook wiring i skrypt polityki repo-truth
19. PR237 finalny gate decyzji:
   ```bash
   make local-first-agent-decision-gate
   ```
   - agreguje probe gotowosci srodowiska/indeksu, evidence decyzji, policy enforcement i rejestr stanu
20. Audit driftu dokumentacji operatora czatu:
   ```bash
   make chat-operator-docs-drift-audit
   ```
    - sprawdza, czy dokumentacja operatora używa wyłącznie komend obecnych w canonical `make help` i `make local-first-help`

### Zarządzanie profilem shella

Jeśli zmienne local-first mają zostać w shellu na stałe, używaj:

1. `make local-first-profile-status`
2. `make local-first-profile-print`
3. `make local-first-profile-backup`
4. `make local-first-profile-restore`
5. `make local-first-profile-install`
6. `make local-first-profile-remove`

## Skrócony Makefile

- `make local-first-start MODEL=qwen2.5-coder:7b` - start Ollama i preload wybranego modelu
- `make local-first-status` - sprawdzenie, czy local-first działa
- `make local-first-codex MODEL=... PROMPT=...` - wykonanie lokalnego promptu Codex
- `make local-first-repo-truth-agent MODEL=... PROMPT=...` - uruchomienie agenta z obowiązkowym kontekstem preflight prawdy repo z terminala
- `make local-first-unload MODEL=...` - zwolnienie jednego modelu z pamięci
- `make local-first-stop` - zatrzymanie local-first runtime
- `make local-first-feedback-probe` - pomiar zachowania modeli dla pracy feedback/review
- `make local-first-tool-flake-probe` - test stabilności wywołań narzędzi
- `make local-first-chat-diagnostics` - porównanie prawdziwości odpowiedzi i użycia narzędzi
- `make local-first-copilot-chat-output-probe` - wykrywanie wycieku surowego JSON tool-call do odpowiedzi asystenta w lane Copilot
- `make local-first-copilot-agent-session-probe` - walidacja kontraktu modelu i ustawień Agent-mode VS Code (`chat.model`, utility modele, flagi AGENTS.md)
- `make local-first-copilot-chat-output-gate` - ponowienie diagnostyki i FAIL, gdy odpowiedź asystenta zawiera surowy JSON tool-call
- `make local-first-local-agent-tool-loop-probe` - walidacja local-agent-first tool loop (`qwen2.5-coder:7b` + kanal `agent` + exact run repo-truth)
- `make local-first-local-agent-tool-loop-gate` - FAIL, gdy local-agent lane nie ma exact tool-loop run albo wycieka pseudo payload narzedzia
- `make local-first-repo-truth-preflight-probe MODEL=...` - wymuszenie preflightu prawdy repo (`git status`/`git diff`) przed walidacja odpowiedzi agenta
- `make local-first-agent-config-validate` - walidacja agentów, promptów i instrukcji
- `make local-first-vscode-agent-probe` - weryfikacja kontraktu środowiska terminala dla `VSCODE_AGENT`
- `make local-first-utility-models-probe` - walidacja rozdziału utility modeli w ustawieniach czatu (z opcjonalnym `SETTINGS_FILE=...`)
- `make local-first-workspace-context-probe` - walidacja kontraktu workspace context (`AGENTS.md`, podlinkowane przewodniki agentów, `#codebase`, metadata local-index-first)
- `make local-first-decision-gate` - walidacja finalnych decyzji modeli operatora/utility i routingu main window vs Agents window
- `make local-first-decision-gate STRICT_REPO_TRUTH=1` - twardy gate, ktory failuje, gdy model ma zero exact runow repo-truth
- `make local-first-full-agent-contract-probe` - walidacja persony pelnego agenta Venom, tooli, handoffow i debug contract
- `make local-first-full-agent-debug-probe` - walidacja debug loopu pelnego agenta, debug views i ustawienia lokalnego logowania
- `make local-first-full-agent-handoff-probe` - walidacja handoffu implementacyjnego, izolacji worktree i powrotu do review
- `make local-first-full-agent-tool-probe` - walidacja kontraktu tool-loop pełnego agenta dla prawdy repo, search, read, edit, terminal i subagentów
- `make local-first-full-agent-gate` - walidacja finalnego kontraktu PR236 across personę, tools, debug i handoff
- `make local-first-env-index-readiness-probe` - walidacja PR237 gotowosci capability srodowiska i indeksu repo dla workflow decyzyjnego
- `make local-first-agent-decision-evidence-probe` - walidacja PR237 schema evidence decyzji z lane repo-truth-first
- `make local-first-policy-enforcement-probe` - walidacja PR237 hookow policy i skryptu enforcement dla repo-truth
- `make local-first-agent-decision-gate` - agregacja probe PR237 (readiness + evidence + policy) do jednego PASS/FAIL gate

## Pelny agent Venom

`Venom Full Agent` to persona implementacyjna dla PR236.

Uzywaj jej, gdy potrzebujesz jednego agenta, ktory:

1. startuje od prawdy repo,
2. analizuje kod i diffy,
3. edytuje pliki z uzyciem tooli,
4. moze przekazac zadanie do `Venom Release Guard` i `Venom Hard Gate Engineer`,
5. jest debugowany przez Agent Debug Log i Chat Debug View.

Kontrakt tooli:

1. `search/codebase` i `search/usages` sa pierwsza linia dla analizy.
2. `read` jest wymagane przed stwierdzaniem stanu repo.
3. `edit` sluzy do najmniejszego bezpiecznego wycinka zmian, nie do spekulatywnego przepisywania.
4. `terminal` sluzy do prawdziwych komend, testow i prawdy git.
5. `runSubagent` sluzy tylko do dobrze ograniczonych zadan, ktore da sie rozdzielic.
   - Dla intencji repo-truth lokalny orchestrator ma delegowac do `Venom Full Agent`, zamiast odpowiadac planem.
6. Jesli tool jest niedostepny, trzeba to powiedziec wprost i uzyc jawnego fallbacku zamiast wymyslac wynik.
7. zaczynaj od zrodel prawdy i dopiero potem przechodz do zmiany.

Oczekiwania debug loopu:

1. Otwieraj Agent Debug Log dla sesji wieloetapowych.
2. Otwieraj Chat Debug View do sprawdzenia surowych payloadow request/response.
3. Trzymaj `github.copilot.chat.agentDebugLog.fileLogging.enabled` wlaczone w ustawieniach workspace, gdy chcesz trwałych logow debug.
4. Uzywaj komend VS Code `Show Agent Debug Logs` i `Developer: Show Chat Debug View`, gdy chcesz otworzyc te powierzchnie z palety polecen.

Oczekiwania implementacyjnego handoffu:

1. Uzywaj local agent mode do planowania, dopoki zadanie nie jest wystarczajaco konkretne.
2. Handoffuj do Copilot CLI w izolowanym worktree dla dluzszych przebiegow implementacyjnych.
3. Wracaj do main VS Code window do review i przygotowania merge.
4. Trzymaj `Venom Release Guard` i `Venom Hard Gate Engineer` jako sciezki stabilizacji i finalnego gate.
5. Handoff steps: plan in main VS Code window, handoff to Copilot CLI worktree, implement in isolated worktree, review in main VS Code window.

Kontrakt pelnego agenta znajduje sie w:

- `.github/agents/venom-full-agent.agent.md`
- `docs/CHAT_OPERATOR.md`
- `docs/PL/CHAT_OPERATOR.md`
- `config/chat_operator/venom_full_agent_contract.json`
- `scripts/dev/236_full_agent_contract_probe.py`
- `scripts/dev/236_full_agent_gate.py`

## Powiązane dokumenty

- Podręcznik operatora EN: [../OPERATOR_MANUAL.md](../OPERATOR_MANUAL.md)
- Podręcznik operatora PL: [OPERATOR_MANUAL.md](OPERATOR_MANUAL.md)
- Chat internals EN: [../THE_CHAT.md](../THE_CHAT.md), [../CHAT_SESSION.md](../CHAT_SESSION.md)
- Chat internals PL: [THE_CHAT.md](THE_CHAT.md), [CHAT_SESSION.md](CHAT_SESSION.md)

### Rachunki i procenty w Studio Normal

Użyj `Rachunek:` dla nazwanych pozycji z ilościami i cenami za sztukę w złotych. Polecenie bez prefiksu może zostać rozpoznane, jeśli zawiera pytanie o sumę, a pierwsza pozycja ma ilość i jawną cenę jednostkową. Ilość może być zapisana słownie. Pozostałe sformułowania trafiają do zwykłej obsługi Studio. Jeśli w rozpoznanym rachunku brakuje ceny, zapytaj o sumę znanych pozycji, aby wyświetlić sprawdzoną kwotę i brakujące pole. Polecenie `Kalkulator: 100*18/72 %` zwraca wynik procentowy.

### Dowody dostawy w Studio

Przy aktualizacji dotyczącej wskazanych adresatów Studio może użyć dwóch poprzednich tur użytkownika, aby połączyć wysyłkę z późniejszymi potwierdzeniami. Wysłanie, odbiór i odczyt to oddzielne fakty. Nowe pytanie o harmonogram lub zadanie nie dziedziczy stanu dostawy.

Izolowane wywołania przez temporary_routes zachowują globalny wybór modelu. Dla HTTP 429 wyłącznie potwierdzone odrzucenie typu `provider_rate_limit` (`temporarily rate-limited` z prawidłową liczbą sekund w `Retry-After`) zwalnia dostęp do runtime, ale rezerwacja budżetu pozostaje do rozliczenia. Przy włączonej kontroli dostępu już pierwsza odpowiedź `rate limit exceeded` może spowodować kwarantannę runtime mimo nagłówka `Retry-After`.

### Anulowanie strumienia Multi Runtime

Anulowanie strumienia przerywa dostarczanie danych klientowi. Rezerwacja runtime pozostaje zajęta do faktycznego zakończenia workera generowania; nowa generacja lub zmiana modelu może do tego czasu oczekiwać.
