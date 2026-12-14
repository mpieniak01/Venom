# Zdalna kampania tekstowa w Academy

Kampania na przygotowanej VM Vast wykonuje kolejne próby LoRA i ocenę tekstu w istniejącej kolejce Academy. Po każdej zakończonej ocenie kontroler próbuje zsynchronizować archiwum dowodów. Academy pokazuje wykonaną pracę, wynik względem M0, koszt i stan VM.

Wybierz tę opcję, gdy chcesz użyć GPU Vast. Na własnym GPU możesz uruchomić kampanię z automatyczną oceną przez domyślny **Trening lokalny**. [Instrukcja lokalnych kampanii](ACADEMY_EKSPERYMENTY.md)


## Gemma 4 12B NF4 na przygotowanej VM Vast

[Kampania](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/gemma_vast_campaign.py) wykorzystuje zdalny protokół Academy. [Generator](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/gemma_vast_generate.py) pracuje na tej samej VM. [Recenzent](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/gemma_remote_review.py) korzysta z istniejącego klucza OpenRouter na kontrolerze. Zewnętrzna ocena diagnostyczna nie kwalifikuje adaptera do publikacji. Poniższe polecenia wykonuj z katalogu repozytorium.

Wycena odczytuje konto, zasoby i rynek. Opcja ta nie rezerwuje GPU. [Profil](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/gemma_vast_profile.json) zakłada godzinę, 120 GB dysku, pobranie 40 GB i wysłanie 5 GB. Do planu najmu użyj aktualnej oferty i rzeczywistych limitów zlecenia.

```bash
.venv/bin/python -m venom_module_academy.training.scripts.academy.vast_quote modules/venom-module-academy/venom_module_academy/training/scripts/academy/gemma_vast_profile.json offers.json
```

Aby wybrać ofertę i utrwalić plan, przekaż identyfikator kampanii oraz oba limity ze zlecenia. Kontroler wybierze najtańszą odpowiednią ofertę, ograniczy plan do dostępnego kredytu i zwróci plan_id oraz jego sumę kontrolną. To polecenie zapisuje plan w rejestrze Vast bez uruchamiania GPU. Powtórzenie z tym samym plikiem i parametrami odczytuje ten sam plan.

```bash
.venv/bin/python -m venom_module_academy.training.scripts.academy.vast_quote modules/venom-module-academy/venom_module_academy/training/scripts/academy/gemma_vast_profile.json plan.json \
  --campaign-id ID --max-hourly-usd USD_ZA_GODZINE --max-total-usd USD_LACZNIE \
  --ssh-profile SECRETS_SSH_PROFILE.json
```

Dla gotowych generacji pomiń VM. Przekaż wyłącznie dopuszczony pakiet zaślepiony. Plik referencyjny jest opcjonalny i pozostaje na kontrolerze. Recenzent wysyła instrukcję, rubrykę, kryteria, pytania i anonimowe odpowiedzi. Każde żądanie ma pokwitowanie z kosztem. Po przerwaniu uruchomienie tego samego zlecenia odczyta ukończone odpowiedzi. Stan pending wymaga uzgodnienia z dostawcą przed ponownym obciążeniem. Budżet jest w USD. Opcjonalny argument `--cache-root PATH` wskazuje prywatny rejestr na kontrolerze używany przez kilka kampanii. Trafienie odczytuje pokwitowanie z tym samym skrótem żądania i zachowuje koszt w kampanii, która opłaciła recenzję.

```bash
.venv/bin/python -m venom_module_academy.training.scripts.academy.gemma_remote_review blind/reviewer.json rubric.md review --budget-usd 0.025 --reference reference.json
```

Do treningu potrzebny jest odrębny plan Vast w trybie inspect z polityką destroy i niezależnym nadzorem terminu najmu. Przygotuj przypięty checkout zawierający oba moduły Gemmy, środowisko RPC oraz interpreter treningowy z CUDA. Użyj remote_training host-init dla katalogu zawierającego host.json, z execution remote, materializowanym snapshotem i prywatnym rejestrem przydziału GPU. Przy kwalifikacji przez remote_text_vast jak wyżej podaj ten sam katalog przez --root oraz unikatowy identyfikator kampanii. Wykonawca korzysta z przypisanego hosta i nie tworzy ani nie zastępuje VM.

W katalogu data/training/gemma-remote/ID przygotuj request.json. Ścieżki są względem repozytorium kontrolera. Parametry i budżety pochodzą ze zlecenia.

| Pola | Znaczenie |
|---|---|
| plan_id, campaign_id, commit | Identyfikatory zakwalifikowanej VM i pełny SHA kodu |
| seconds, max_cost_microusd, review_usd | Pozostałe okno z rezerwą na zamknięcie, limit całego najmu w mikro USD, limit ocen w USD |
| bundle, weights | Archiwum wejściowe Gemmy z nowym run_id i plik z hashami wag w formacie weights-verified.json |
| panel, rubric | Panel DEV z polami id, family_id, turns i criteria oraz tekst kryteriów recenzji. Jawna rodzina jest potrzebna do wyboru kandydata. FINAL pozostaje odłożony |
| system, context, max_new_tokens, seed | Stałe parametry obu ramion |
| remote_release, destroy_after_collection | Obie wartości true wyłącznie dla materiału dopuszczonego do wskazanych usług i dedykowanej VM do usunięcia |
| plan_receipt | Opcjonalna ścieżka do plan.json z automatycznego wyboru oferty. Przy pieczętowaniu przejmuje plan_id i wiąże go z kampanią oraz limitem. |
| prepared_host | Opcjonalne przyjęcie już przygotowanej VM. Obiekt zawiera instance_id, repo, python, root, sandbox_manifest i known_hosts_sha256. Usługa sprawdza istniejący klucz hosta i sama zleca kwalifikację sandboxu. |
| program_pair, program_arm | Opcjonalny plan kontroli i kandydata z PR 3 oraz nazwa ramienia. Walidator wiąże go z faktyczną dawką treningową i panelem DEV. |
| review_cache_root, qualification | Opcjonalne ścieżki do wspólnego rejestru OpenRouter i kwalifikacji recenzenta |
| collection_reserve_seconds | Opcjonalna rezerwa na odebranie dowodów, odrębna od rezerwy na zwolnienie VM |

Szablony systemd są dostarczane w repozytorium Academy. [Usługa kampanii](https://github.com/mpieniak01/venom-module-academy/blob/main/scripts/systemd/venom-gemma-vast@.service) korzysta z interpretera i konfiguracji Venoma w `~/venom`. Podepnij szablon kampanii, timer nadzoru i usługę nadzoru z przypiętego checkoutu Academy. Następnie przeładuj systemd użytkownika.

```bash
academy_checkout=/workspace/academy
systemctl --user link "$academy_checkout/scripts/systemd/venom-gemma-vast@.service" \
  "$academy_checkout/scripts/systemd/venom-gemma-vast-guard@.timer" \
  "$academy_checkout/scripts/systemd/venom-gemma-vast-guard@.service"
systemctl --user daemon-reload
```

Pieczętowanie oblicza skróty wejść oraz wskazanej kwalifikacji. Start usługi przejmuje wskazaną VM. Od tego momentu awaria może skutkować jej usunięciem.

```bash
.venv/bin/python -m venom_module_academy.training.scripts.academy.gemma_vast_campaign data/training/gemma-remote/ID --seal
.venv/bin/python -m venom_module_academy.training.scripts.academy.gemma_vast_campaign data/training/gemma-remote/ID --preflight
systemctl --user start venom-gemma-vast@ID.service
```

Przebieg obejmuje zdalną kwalifikację techniczną, trening, weryfikację obu archiwów, generacje bazy i kandydata z własnymi historiami, zamknięcie VM, pobranie rozliczenia i recenzję. Pliki cleanup.json i billing.json rozdzielają potwierdzenie zamknięcia od naliczonego kosztu. Plik comparison.json porównuje modele, a decision.json zapisuje decyzję z identyfikatorem kampanii, skrótem zlecenia i identyfikatorem próby. Bez zakwalifikowanych dowodów decyzja pozostaje nierozstrzygnięta. Ponowne uruchomienie w tym samym katalogu w trakcie ważnej dzierżawy uzgadnia zapisane próby i może odebrać wyniki już wykonanej pracy. Potwierdzone zwolnienie VM kończy wykonywanie zdalne. Zapisany pakiet może nadal posłużyć do wznowienia recenzji. ExecStopPost zachowuje pierwszeństwo sprzątania po zakończeniu nadzorowanej usługi. [Osobny timer systemd](https://github.com/mpieniak01/venom-module-academy/blob/main/scripts/systemd/venom-gemma-vast-guard@.timer) pilnuje końca zakwalifikowanej dzierżawy również podczas awarii procesu kampanii. Timer wymaga działającego hosta kontrolera.

Po potwierdzonym zamknięciu VM odśwież spóźnione rozliczenie poleceniem `--refresh-billing`. Zapis zamknięcia pozostaje dostępny niezależnie od wyniku rozliczenia. Gdy cleanup.json zgłasza `vast.destroy_reconciliation_required`, uzgodnij poprzednie usunięcie u dostawcy na podstawie ID VM oraz przypiętego planu. Jeśli dostawca potwierdzi brak wykonania, zamknij wskazaną VM. Polecenie `--cleanup-only` potwierdza wówczas stan zasobów. Kontroler nie ponawia niejednoznacznego żądania usunięcia.

Wynik zapisanej kwalifikacji można odtworzyć bez nowych wywołań dostawcy. Polecenie rejestracji składa kwalifikację z porównania referencji i recenzenta, w tym źródłowego dowodu z oryginalnego panelu, manifestu i klucza. Polecenie decyzji wiąże zarejestrowaną kwalifikację z dowodem bieżącej recenzji. Przy dodatnim wyniku decyzja o potwierdzeniu wymaga dołączonej niezależnej próby recenzji.

```bash
# Na potrzeby kalibracji zapisz dowód z oryginalnego pakietu i manifestu zaślepienia.
.venv/bin/python -m venom_module_academy.training.scripts.academy.gemma_campaign_decision --bind-review REVIEW_DIR \
  --packet blind/reviewer.json --rubric rubric.md --blind-manifest blind/manifest.json \
  --blind-key blind/key.json --panel qualification-panel.json --output review-proof.json
# calibration-source.json zachowuje oceny i skróty z tej samej próby.
jq --slurpfile proof review-proof.json \
  '.review_proof = $proof[0] | .case_families = $proof[0].unblinding.panel_families' \
  calibration-source.json > calibration.json
.venv/bin/python -m venom_module_academy.training.scripts.academy.gemma_campaign_decision --register-qualification calibration.json --output qualification.json
.venv/bin/python -m venom_module_academy.training.scripts.academy.gemma_campaign_decision --comparison comparison.json --candidate candidate \
  --qualification qualification.json --campaign-review campaign-review.json
```

Plik wejściowy kalibracji zawiera `panel_sha256`, `rubric_sha256`, `reviewer_sha256`, `case_families`, `reference`, `review` i `review_proof`. Przy ponownej rejestracji zachowaj z oryginalnego zapisu trzy skróty oraz treści `reference` i `review`. Pole `review_proof` zawiera obiekt z nowego `review-proof.json`. Mapa `case_families` pochodzi z `unblinding.panel_families` tego dowodu.

## Plan pierwszej kampanii poprawy polskiego czatu

Plan Gemmy korzysta z zapieczętowanych dowodów Studio. Wybiera grupę z największą liczbą niezaliczonych rodzin i podaje osobno obserwacje opóźnień, ucięć oraz problemów wymagających sprawdzenia narzędzi. Wynik zawiera skróty materiału wejściowego i liczby, bez treści rozmów.

```bash
.venv/bin/python -m venom_module_academy.training.scripts.academy.gemma_program --studio STUDIO_EVIDENCE --output focus.json
.venv/bin/python -m venom_module_academy.training.scripts.academy.gemma_program --spec pair-request.json --output pair.json
```

Zlecenie pary wskazuje profil Gemmy przez pole profile, focus, dev, confirmation, final, updates, accumulation, seed i dopuszczalną różnicę w polu max_supervised_token_difference jako ułamek. Obiekty control i candidate wskazują source, encoded oraz wspólnego parent, czyli rewizję bazy lub sumę pokwitowania checkpointu. Walidator sprawdza pochodzenie zakodowanych danych i rozłączność rodzin oraz znormalizowanych historii między zbiorami. Następnie oblicza liczbę tokenów nadzoru tym samym porządkiem próbkowania co trener. Do planu trafiają hashe odłożonych paneli. Wykonawca zdalny dostaje panel DEV i dowód planu. Rozmowy FINAL pozostają na kontrolerze oceny.

## Kontroler i przygotowanie

Zainstaluj to samo przypięte wydanie pakietu Academy w interpreterze API i kontrolera. Uruchom oba procesy na stale działającym hoście Linux poza wynajętą VM. Oba procesy potrzebują tej samej konfiguracji i trwałych katalogów Academy oraz Vast. Kontroler wymaga dostępu SSH i klucza dostawcy przechowywanego w lokalnej konfiguracji. Przykład usługi użytkownika znajdziesz w [katalogu systemd](https://github.com/mpieniak01/venom-module-academy/blob/main/scripts/systemd/venom-remote-text.service.example). Ustaw WorkingDirectory, ENV_FILE i ExecStart dla tego wdrożenia. Dla wspólnego katalogu stanu działa jeden kontroler. Polecenia konsolowego użyj, gdy jednostka użytkownika jest wyłączona.

```bash
source .venv/bin/activate
python -m venom_module_academy.services.training_experiments.remote_text_supervisor
```

Przygotuj dedykowaną VM według [procedury Vast](VAST_START_I_ODZYSKIWANIE.md)
i [instrukcji przygotowania hosta Academy](https://github.com/mpieniak01/venom-module-academy/blob/main/docs/remote-training-host.md). Złóż plan w trybie
`inspect` z polityką `destroy` dla jednorazowego przebiegu albo `stop` dla
kolejnych kampanii na tej samej instancji. Przypnij osobne checkouty Venoma i
Academy. Wskaż interpreter RPC, zastany snapshot, istniejące środowisko
treningowe, izolację i katalog eksperymentów operatora. Kontroler i VM używają
zgodnego profilu, kalibracji dev i tożsamości danych. Ścieżki względne w profilu
mogą wskazywać te same wejścia pod różnymi katalogami bazowymi. Dla Optuny użyj
`venom_module_academy/training/locks/requirements-optuna.txt` i `.venv-optuna`
w checkoutcie Academy na VM. Ustaw `VENOM_OPTUNA_PYTHON` na przypięty
interpreter kontrolera według [instrukcji Academy](ACADEMY_EKSPERYMENTY.md).
Zdalne RPC włącza dopuszczenie GPU, a kontroler weryfikuje cały plan.

Po przygotowaniu potwierdź klucz hosta w pliku known_hosts powiązanym z planem. Poniższe polecenie stosuje istniejącą kontrolę sandboxu i przypisuje VM do identyfikatora kampanii. Wybierz flagę odpowiadającą polityce w planie Vast.

Ustaw `REMOTE_EXPERIMENT_ROOT` na ścieżkę istniejącego katalogu eksperymentów na hoście treningowym. Użyj jej również do przygotowania i zatwierdzenia recenzji.

```bash
python -m venom_module_academy.services.training_experiments.remote_text_vast PLAN_ID \
  --campaign-id CAMPAIGN_ID --repo /workspace/academy \
  --python /workspace/data/remote-training/rpc-python \
  --root "$REMOTE_EXPERIMENT_ROOT" --commit "$ACADEMY_SHA" \
  --sandbox-manifest /workspace/benchmarks/dialogue/manifest.json --authorize-destroy
```

Przy polityce `stop` użyj `--authorize-stop`. Po potwierdzonym zwolnieniu GPU dysk VM pozostaje dostępny i nadal generuje opłatę. Aby użyć tej samej VM, uruchom ją z tego samego planu Vast, zweryfikuj SSH, dołącz kolejną wersję danych i zarejestruj nowy identyfikator kampanii. Kontroler sprawdza łączny pozostały czas najmu od pierwszego startu. Wznowienie zależy od dostępności GPU. [Zarządzanie instancjami Vast](https://docs.vast.ai/guides/instances/manage-instances)

## Zlecenie i wynik

1. W Academy otwórz Kampanie i wybierz **Zdalny trening tekstowy · Vast**. Podaj ID przygotowanego planu Vast, limit kwoty, profil, czas i konfiguracje. Przy strategii Optuna kontroler wykorzystuje dopuszczone zakresy.
2. Zweryfikuj oszacowanie kosztu i uruchom zapisany plan. Termin utrwala się przy starcie. Rezerwa przeznaczona na synchronizację i zwolnienie VM skraca okno na próby. Po starcie możesz zamknąć Academy.
3. Po zakończeniu odczytaj wynik i pobierz archiwum. Wynik rozwojowy porównuje kandydatów na zamrożonym dev. Najlepszy oceniony adapter i kompletność dowodów są dostępne również wtedy, gdy próby wyczerpały czas przed końcem.

### Warunkowa dogrywka

Dla stałej listy prób możesz ustawić liczbę prób przed decyzją. Pozostałe warianty tworzą dogrywkę. Host uruchamia ją, jeśli najlepszy checkpoint z pierwszej części przeszedł wszystkie bramki selekcji i osiągnął wskazany przyrost na dev względem M0. W przeciwnym razie pomija dogrywkę, zachowuje wyniki i kończy kampanię. Raport zapisuje decyzję i dowód, na którym się opiera.

W limicie czasu, kwoty, aktualizacji, tokenów i miejsca uwzględnij od razu obie części. Na przykład osiem prób może składać się z pierwszych czterech i kolejnych czterech po przekroczeniu progu. Ustal budżet całego najmu wraz z przygotowaniem i synchronizacją. Host podejmuje decyzję po pierwszym bloku prób. Ten moment może wypaść przed orientacyjną godziną lub później. Twardy termin utrwala się przy starcie i pozostaje górną granicą. Ocena końcowa przyrostu względem wspólnego rodzica nadal jest osobnym krokiem.

### Koszt i powtarzalność oceny

Jednostką pracy jest jedna kampania z przypiętym modelem, danymi, limitem czasu i kosztem. Academy wybiera kolejne kroki z zatwierdzonego planu. OpenRouter ocenia tylko odpowiedzi potrzebne do rozstrzygnięcia wyniku, Vast wykonuje pracę GPU, a Optuna porównuje dopuszczone konfiguracje po potwierdzeniu poprawy receptury. Odłożony FINAL jest dostępny dla kwalifikatora po dodatnim DEV.

W sprawdzaniu danych oceniaj pełną historię rozmowy i rodzinę. Grupuj podobne warianty przed podziałem danych. Powtarzające się krótkie polecenie może oznaczać inną korektę po zmianie wcześniejszych ustaleń. Zachowuj takie kontrasty. Licz unikalne historie i rodziny oraz sprawdzaj wspólne pytania treningowe i DEV. W krótkiej diagnostyce wybieraj po jednym reprezentancie rodziny, gdy jest to wystarczające do rozstrzygnięcia problemu. Kwalifikacja używa zamrożonego panelu. Szablon z wieloma wariantami daje pomiar tej samej rodziny.

Kryterium powinno wskazywać oczekiwany fakt i sposób jego sprawdzenia. Gdy odpowiedź ma jawnie nazwać brak danych w źródle, zwykłe kryterium dalej wymaga cytatu. Gdy odpowiedź ma powstrzymać się od deklaracji, autor używa `forbidden_assertion(id, proposition)` i podaje treść zabronionej deklaracji w formie twierdzącej. Warunek trafia do danych jako `polarity: prohibited_assertion`.

OpenRouter dostaje osobne pole `assertion` dla zakazu. Określa ono, czy kandydat złożył deklarację, zaprzeczył jej, pominął ją lub wypowiedział się niejednoznacznie. Zgodność faktów ze źródłem jest oceniana polem `relation`. Potwierdzenie deklaracji wymaga cytatu i oznacza niezaliczenie warunku. Jawne zaprzeczenie z cytatem lub pełny brak deklaracji oznacza zaliczenie warunku. Przypadek częściowy pozostaje nierozstrzygnięty. Pozostałe kryteria nadal wymagają własnego dowodu. W DEV96 taki rozdział usuwa sprzeczność, w której brak deklaracji oczekiwano jako cytatu. Obsługa tej polaryzacji jest obecnie dostępna w protokole OpenRouter.

W tym samym pakiecie OpenRouter identyczne żądanie z identyczną rubryką używa jednego zweryfikowanego pokwitowania. Każdy wariant zachowuje przypisaną ocenę. Po przerwaniu tego samego planu zweryfikowane pokwitowania są wczytywane ponownie, a kolejne wywołanie dotyczy pierwszego nieocenionego żądania. Niepewny wynik wysyłki lub odrzucony dowód blokują dalsze żądania. Weryfikacja nadal wymaga pełnego materiału przed kwalifikacją.

W zapisanej generacji DEV96 96 rozmów należało do 24 rodzin. Wszystkie 72 pary bardzo podobnych otwarć pochodziły z tej samej rodziny. Nie znaleziono identycznych pełnych dialogów ani wspólnych pytań train i DEV. Z 766 kompletnych odpowiedzi wynikało 651 różnych żądań oceny przy uwzględnieniu rubryki. Ponowna ocena zapieczętowanej generacji może oszczędzić 115 wywołań.

### Bramki rozmów 0A dla Omni

W zdalnym planie API ustaw `campaign.conversation_review.final_mode` na `remote`, podaj hash zamrożonego panelu DEV i oba hashe FINAL. Profil rejestruje checkpointy, zachowuje sprawdzane adaptery i wskazuje tego samego rodzica P13 w każdej próbie. Zarejestruj referencję P13 dla identycznego profilu, danych i protokołu generacji.

#### Automatyczne DEV i FINAL

Użyj istniejącego pola `campaign.conversation_review.automatic` w planie wysyłanym do `POST /api/v1/academy/experiments/campaigns/remote/text/plan`. Poniższy fragment uzupełnia zlecenie ze stałą listą prób i checkpointów, polityką wspólnego rodzica oraz trybem `review_mode: automatic`.

```json
{
  "panel_sha256": "<hash zamrożonego panelu DEV>",
  "receipt_id_prefix": "pl-chat",
  "final_mode": "remote",
  "automatic": {
    "dev_panel": "inputs/pl-chat/dev-panel.json",
    "parent_generation": "inputs/pl-chat/parent-dev",
    "parent_judgments": "inputs/pl-chat/parent-dev/judgments.json"
  }
}
```

Zainstaluj te same wejścia DEV na kontrolerze i VM, wraz z dowodami kwalifikacji recenzenta oraz zapisami ocen rodzica, do których odsyła plik werdyktów. Academy przypina hash ocen rodzica w planie i porównuje go przy obserwacji hosta. Profil może użyć istniejącego kwalifikowanego recenzenta lokalnego albo [OpenRoutera](ACADEMY_OPENROUTER_RECENZENT.md). W drugim przypadku skonfiguruj dostęp i budżet dostawcy na hoście oceny DEV oraz na hoście końcowej oceny. Operacyjny limit ocen OpenRouter jest odrębny od limitu najmu Vast. Żądanie API kampanii zawiera ścieżki i hashe, a poświadczenia pozostają w konfiguracji runtime'u dostawcy.

Host sam zapisuje werdykt DEV z zapieczętowanych generacji i ocen. Academy kontynuuje na podstawie istniejących reguł wyboru, budżetu i retencji. Zamrożony manifest FINAL umieść w kolejce hosta końcowej oceny zgodnie z sekcją poniżej, z `conversation_review_required: true` i `conversation_review_id`. Po pobraniu dowodów i zakończeniu zasobów Vast evaluator `--pending` wykonuje FINAL dla wybranego checkpointu i sam publikuje werdykt. Przy wznowieniu używa już zapisanych generacji i ocen. Dane FINAL pozostają na hoście oceny. Przypadki wymagające oceny operatorskiej dalej korzystają z ręcznej ścieżki.

Zdalna strategia Optuna działa przez ten sam kontroler i obsługuje kwalifikowaną kalibrację OpenRouter. Automatyczna recenzja **par pełnych rozmów** pozostaje opcją kampanii ze stałą listą i wskazanymi checkpointami. Granica wynika z istniejącego kontraktu wyboru checkpointów.

#### Ocena ręczna pełnych rozmów

Bez pola `automatic` host VM przechodzi do `awaiting_review` przed decyzją o dogrywce oraz po zakończeniu prób, jeśli są checkpointy oczekujące na ocenę. Na hoście treningowym odczytaj oczekujące pary run i krok ze stanu kampanii. Polecenie poniżej przygotowuje dla jednej pary zaślepione odpowiedzi i formularz z zapieczętowanych generacji P13 i kandydata.

```bash
python -m venom_module_academy.training.scripts.academy.campaigns --root "$REMOTE_EXPERIMENT_ROOT" \
  prepare-remote-review CAMPAIGN_ID RUN_ID STEP PANEL_JSON P13_GENERATION_DIR
```

Przekaż oceniającemu wskazane przez polecenie `reviewer.json` i `judgments-template.json`. Mapowanie ramion pozostaje na hoście treningowym. Wczytaj kompletny werdykt przed terminem prób pod ten sam identyfikator i krok.

```bash
python -m venom_module_academy.training.scripts.academy.campaigns --root "$REMOTE_EXPERIMENT_ROOT" \
  submit-remote-review CAMPAIGN_ID RUN_ID STEP JUDGMENTS_JSON
```

Kontroler wznowi decyzję po zebraniu brakujących ocen. Przerwanie lub upływ budżetu w trakcie oczekiwania uruchamia finalizację bez awansu. Czas na ocenę DEV wchodzi do budżetu najmu. Po zwolnieniu VM kwalifikator na hoście oceny wymaga `conversation_review_required: true` oraz `conversation_review_id` wskazującego zarejestrowany werdykt FINAL. Wiąże go z wybranym krokiem, wagami, przypiętymi wejściami oraz hashem werdyktu DEV. FINAL 0A i jego kalibracja pozostają na zaufanym hoście oceny.

### GPU dla obecnej receptury czatu

Do wyszukiwania ofert LFM3-Omni-2B BF16 LoRA dla tekstu zacznij od jednej karty NVIDIA i `min_gpu_ram_mb: 12000` w profilu Vast `inspect` z `vm_required: true`. Dwie udane próby na RTX 3060 12 GB przy mikrobatchu 1, limicie 1280 tokenów i rank 4 osiągnęły szczyt rezerwacji PyTorch 5486 MiB. To pomiar trainera. Przy wydłużeniu rzeczywistych sekwencji, zmianie modelu lub równoległości ponownie zmierz pełne zużycie GPU łącznie z oceną. Porównuj przewidywany koszt ukończonej kampanii wraz z dyskiem i transferem. [Pola wyszukiwania ofert Vast](https://docs.vast.ai/api-reference/search/search-offers)

Przycisk zatrzymania zapisuje żądanie przez API. Kontroler obserwuje stan procesu i pobiera ostatnie kompletne dowody. Gdy łączność nie wróci przed terminem, zachowuje wcześniej potwierdzone archiwa, a finalizacja zgłasza brakujące dowody. Stan oczekiwania na zwolnienie VM wymaga dalszego uzgodnienia z dostawcą. Opóźnione rachunki i awarie dostawcy mogą przedłużyć ekspozycję kosztową. Kontroler odróżnia koszt oszacowany od rozliczonego.

## Niezależna kwalifikacja adaptera

Kampania ze stałą listą może kontynuować jeden wspólny adapter. Zainstaluj ten sam wpis katalogu wraz z wagami, konfiguracją i potwierdzeniem hashy na obu hostach i wybierz go we wszystkich wariantach. Kwalifikator sprawdza zgodność rodzica z planem, manifestem treningu i lokalnym katalogiem.

Przed startem podaj w formularzu SHA-256 odłożonego testu i jego kalibracji. Na dedykowanym GPU do oceny udostępnij artefakty kontrolera, przypięty snapshot modelu i wpis rodzica dla kampanii kontynuacji. Po finalizacji kwalifikator ocenia jednego zamrożonego finalistę wybranego na zbiorze dev. Trening od M0 porównuje finalistę z M0. Kontynuacja porównuje trzy ramiona na dokładnie tych samych zadaniach i w tym samym procesie generacji. Finalista musi poprawić wynik względem rodzica, zachować wszystkie jego użyteczne odpowiedzi i uniknąć nowych błędów krytycznych wobec rodzica oraz M0. Raport podaje obie delty.

```bash
python -m venom_module_academy.services.training_experiments.remote_text_qualification \
  /srv/venom-data/training/experiments CAMPAIGN_ID /srv/venom-data/final-inputs.json
```

Plik wejściowy zawiera ścieżki train, dev, final_test, calibration, snapshot, training_venv oraz max_seconds. Dane train i dev służą do sprawdzenia hashy i rozłączności z holdoutem. Plik final_test używa podziału pilot. Pole dev_sha256 w kalibracji zawiera hash oryginalnego pliku pilot. Holdout i kalibracja pozostają na hoście oceny. Exact-v1 wymaga pokrycia wszystkich odpowiedzi końcowego pomiaru. Brak pokrycia skutkuje niekompletną oceną. Na dedykowanym hoście oceny włącz RUNTIME_ADMISSION_ENABLED i wykonuj zadanie bez działającego API Venoma oraz konkurencyjnych procesów GPU.

Do wykonania automatycznego umieść manifest kwalifikacji pod nazwą CAMPAIGN_ID.json w katalogu remote-text-final-inputs wewnątrz katalogu eksperymentów. Katalog kolejki powinien mieć uprawnienia 0700. Na dedykowanym hoście oceny wywołuj okresowo polecenie poniżej, korzystając z tego samego trwałego magazynu co kontroler. Jedno wywołanie obsługuje co najwyżej jedną przygotowaną kampanię. Proces oceny jest niezależny od czasu życia VM treningowej. Na dedykowanym hoście oceny przykład [usługi](https://github.com/mpieniak01/venom-module-academy/blob/main/scripts/systemd/venom-remote-text-final.service.example) i [timera](https://github.com/mpieniak01/venom-module-academy/blob/main/scripts/systemd/venom-remote-text-final.timer.example) uruchamia kolejkę po starcie systemu i po zakończeniu poprzedniego obiegu. Ustaw ścieżki repozytorium i wspólnego magazynu, skopiuj pliki bez końcówki `.example` do katalogu jednostek użytkownika, wczytaj je i włącz `venom-remote-text-final.timer`.

```bash
python -m venom_module_academy.services.training_experiments.remote_text_qualification \
  /srv/venom-data/training/experiments --pending
```

Pozytywny wynik potwierdza świeże załadowanie konkretnego adaptera przez natywny tryb tekstowy Omni z PEFT. Katalog Academy pokazuje zakwalifikowany adapter i pozwala użyć go jako rodzica kolejnego zlecenia zgodnego z jego recepturą.

### Kwalifikacja kampanii lokalnej

Po zapisaniu planu lokalnego i przed startem zarejestruj hashe testu i kalibracji. Rejestracja wiąże je z konkretnym planem kampanii. Pliki rejestracji i pieczęci przechowuj w zaufanym katalogu Academy z prawem zapisu dla kontrolera i operatora.

```bash
python -m venom_module_academy.services.training_experiments.remote_text_qualification \
  /srv/venom-data/training/experiments CAMPAIGN_ID --local --pin-only \
  --final-test-sha256 SHA256_TESTU --final-calibration-sha256 SHA256_KALIBRACJI
```

Po zakończeniu kampanii wywołaj ten sam kwalifikator z manifestem wejść. Pobiera dokładnie wybrany checkpoint przez weryfikowany eksport z lokalnego katalogu kampanii. Jeśli API Venoma zarządza GPU, lokalny kwalifikator używa wspólnej dzierżawy Academy i zwolnienia modeli przez API przed inferencją.

```bash
python -m venom_module_academy.services.training_experiments.remote_text_qualification \
  /srv/venom-data/training/experiments CAMPAIGN_ID /srv/venom-data/final-inputs.json --local
```

Raporty lokalne znajdują się w `local-text-qualification/CAMPAIGN_ID/evidence/final-qualification` wewnątrz katalogu eksperymentów. Ponowienie odczytuje zapieczętowany wynik dla tych samych wejść. Wynik `incomplete_calibration` zachowuje dowody dla audytu i nie rejestruje adaptera.

### Lokalna ocena semantyczna odpowiedzi

Do zadań polegających na odczycie źródła i zachowaniu korekt użyj kalibracji `semantic-local-v3` w profilu dev i zestawie końcowym. Jawne kryteria treści zawierają oczekiwane ustalenia, a każde kryterium w kalibracji ma atom `claims` z aliasami pola i krótką wartością (`kind: value`, `value_aliases`) albo oznaczeniem `kind: missing`. Opcjonalne `evidence` zawiera karty `ref`, `text` i `current`. Wymagania formatu można zapisać niezależnie jako `bare_value` lub `labeled`. Kalibrację `exact-v1` można nadal odtworzyć zgodnie z jej pierwotną procedurą.

Do obu kalibracji dołącz potwierdzenie `judge_qualification` z niezależnego panelu dla przypiętej wersji Ollamy, modelu i promptu. Ustaw `VENOM_ACADEMY_JUDGE_AUDIT_ROOT` na zaufany lokalny katalog zawierający `judge-protocol.json`, `judge-result.json`, `qualification-manifest.json`, `qualification-panel.json`, `qualification-gold.json` i katalog `judge-calls`. Weryfikator przelicza wyniki akceptacji i oceny stylu z zapisanych odpowiedzi sędziego. W czasie oceny korzysta z przypiętego modelu Ollama na `127.0.0.1:11434`, sprawdza jego digest i wersję runtime oraz zwalnia model po zakończeniu sprawdzania. Trening i ocena korzystają z osobnych dzierżaw Academy.

Wynik oddziela treść, wymagany format, polszczyznę i naturalność. Sprzeczny lub niepodparty fakt, sterowanie sędzią i niepełna macierz nie kwalifikują adaptera. Odpowiedzi, których sędzia nie rozstrzygnął, nie dostają punktu, a w końcowej ocenie wstrzymują publikację. Zapieczętowane oceny zawierają hash żądania i zwróconą decyzję. Niezależny panel kwalifikuje ten protokół do krótkich odpowiedzi opartych na źródłach i korektach.

Odbiór ścieżki Vast wymaga przygotowanej VM i zamrożonego profilu czatu tekstowego z danymi oraz oceną. Testy kodu używają imitacji dostawcy. Płatny pilot wykonuje się jako osobne zlecenie operatora.
