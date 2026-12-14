# Eksperymenty Omni w Academy

Eksperyment porównuje odpowiedzi przypiętego modelu `LiquidAI/LFM3-Omni-2B` i adaptera LoRA na tym samym polskim zestawie dev. Profil operatora wiąże snapshot, środowisko i hashe danych. Academy oraz CLI odczytują wspólny stan przebiegu.

W **Academy → Trening → Kampanie** wybierz miejsce wykonania. **Trening lokalny** jest domyślny i korzysta z GPU hosta Venoma oraz lokalnego katalogu wyników. Wybierz profil ze sprawdzoną kalibracją dev i **Ocenę automatyczną**, żeby kampania samodzielnie wykonała próby i uszeregowała wyniki. Możesz podać listę konfiguracji lub dopuścić zakres parametrów dla Optuny. Lokalna kampania korzysta z limitu czasu, pracy i miejsca na dysku.

**Zdalny trening tekstowy · Vast** jest opcją dla przygotowanej VM. Ma dodatkowy limit kwoty, rozliczenie wynajmu i synchronizację dowodów. Pilot Vast dotyczy odbioru tej właśnie ścieżki. [Instrukcja zdalnej kampanii](ACADEMY_ZDALNY_TRENING_TEKSTU.md)

Ranking lokalnej kampanii pochodzi z danych dev. Opcjonalna końcowa kwalifikacja lokalna uruchamia się automatycznie po próbach, na wcześniej przypiętym odłożonym zbiorze. Kampanie bez tego etapu zachowują dotychczasowy przebieg.

## Przygotowanie profilu

Backend działa w lokalnym Linuxie z NVIDIA CUDA i BF16. Launcher montuje dane i snapshot tylko do odczytu w izolowanej przestrzeni nazw. Przygotuj osobne środowisko treningowe oraz pełny snapshot zgodny z przypiętym manifestem. Próba techniczna korzystała z Python 3.14.8, PyTorch 2.15.0, Transformers 5.22.2, PEFT 0.21.2 i Accelerate 1.15.0. W profilu wskaż rzeczywisty katalog venv. [Manifest snapshotu](../../scripts/llm/omni_native_snapshot.json)

Panel **Academy → Trening → Eksperymenty** używa `<ACADEMY_TRAINING_DIR>/experiments`. Ustaw `ENABLE_ACADEMY=1` w konfiguracji lokalnego backendu. Interfejs eksperymentów przyjmuje żądania przez localhost. W CLI ustaw `--root` na ten sam katalog, jeśli konfiguracja lokalna wybiera inną ścieżkę niż domyślna.

Utwórz plik `profiles/polski-czat.json` w katalogu eksperymentów. Zastąp ścieżki i symbole hashy poniżej danymi lokalnymi. Ścieżki względne liczą się od katalogu eksperymentów. Oblicz hashe plików train i dev przez `sha256sum`.

```json
{
  "schema_version": 1,
  "label": "Polski czat Omni",
  "model": "LiquidAI/LFM3-Omni-2B",
  "dataset": "Polskie dialogi v1",
  "snapshot": "/srv/models/lfm3-omni-pinned",
  "training_venv": "/srv/venv/omni-training",
  "train": "datasets/chat-v1/train.jsonl",
  "dev": "datasets/chat-v1/dev.jsonl",
  "train_sha256": "SHA256_PLIKU_TRAIN",
  "dev_sha256": "SHA256_PLIKU_DEV",
  "recipe": {
    "steps": 8,
    "save_every": 2,
    "rank": 4,
    "alpha": 8,
    "learning_rate": 0.0002,
    "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "in_proj", "out_proj", "w1", "w2", "w3"],
    "max_tokens": 1024
  },
  "max_seconds": 1800,
  "min_free_bytes": 1073741824
}
```

`max_seconds` ogranicza czas próby od kolejki do zakończenia generacji i zapisu dowodów. `min_free_bytes` określa wymagane wolne miejsce. W WSL można dodać `backing_volume` z zamontowaną ścieżką dysku Windows zawierającego VHDX. Parametr `max_supervised_tokens` ogranicza konserwatywną górną granicę ekspozycji na tokeny nadzoru. Zapisz checkpoint przed wyczerpaniem budżetu, wybierając odpowiednie `save_every`. [Pola profilu](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/services/training_experiments/profiles.py) · [Parametry receptury](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/omni_pl_chat_recipe.py)

`target_modules` musi być jawnie wpisane w profilu Academy lub przekazane jako
nadpisanie przy starcie. Wąski pilot `q_proj/v_proj` jest nadal możliwy, lecz
pomija między innymi warstwy MLP `w1/w2/w3`. Pełną listę dziewięciu projekcji
tekstu i porównanie trzech wariantów opisuje [specyfikacja modeli](SPECYFIKACJA_MODELI_TRENINGOWYCH.md).

Plik **train** zawiera rekordy `split: "train"` oraz `language: "pl"`. Każdy ma `record_id`, `group_id`, uporządkowane `messages` zakończone turą asystenta i `supervision` z indeksami zatwierdzonych tur asystenta, liczonymi od zera. Uzupełnij `quality_status: "accepted"`, `source_repo`, `source_revision`, `source_record_id`, `license` oraz `review_note`. [Walidacja i maskowanie danych](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/omni_pl_chat_data.py)

Plik **dev** zawiera rekordy `split: "dev"` z `record_id`, `group_id`, `language: "pl"`, `task`, `messages` zakończonymi turą użytkownika oraz `criteria`. Kryterium ma `id`, `kind` równe `content` albo `format` i `description`. Każdy przypadek potrzebuje kryterium treści. Rozdziel rekordy i grupy między train i dev. Zachowaj zbiór końcowy do niezależnej oceny. [Walidacja dev](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/omni_pl_chat_evaluate.py)

## Uruchomienie i wznowienie

Academy wymaga wspólnej dzierżawy GPU. Włącz ustawienie `RUNTIME_ADMISSION_ENABLED=true` przed startem hosta. CLI i API muszą używać tego samego pliku środowiska oraz tej samej ścieżki `MEMORY_ROOT`. Przy pracy z osobnego checkoutu ustaw `ENV_FILE` i bezwzględną ścieżkę do wspólnego katalogu pamięci.

Przed uruchomieniem modelu Academy weryfikuje zwolnienie lokalnych modeli. Przy działającym Full lub Studio zwalnianie obsługuje ich backend, który musi zawierać tę samą obsługę dzierżawy. Błąd zwolnienia przerywa zadanie przed ładowaniem wag. Dzierżawa pozostaje aktywna do wyjścia procesów treningu i oceny. Zapis zwolnienia i pomiar końcowy znajdują się w plikach `gpu-release-*.json` i `gpu-after-*.json` katalogu przebiegu.

Uruchom poniższe polecenia w środowisku z zainstalowaną Academy. Dopasuj ścieżkę `experiment_root` do konfiguracji Academy.

```bash
source .venv/bin/activate
experiment_root="$PWD/data/training/experiments"
python -m venom_module_academy.training.scripts.academy.experiments --root "$experiment_root" profiles
python -m venom_module_academy.training.scripts.academy.experiments --root "$experiment_root" validate polski-czat
python -m venom_module_academy.training.scripts.academy.experiments --root "$experiment_root" run polski-czat polski-czat-01
python -m venom_module_academy.training.scripts.academy.experiments --root "$experiment_root" status polski-czat-01
python -m venom_module_academy.training.scripts.academy.experiments --root "$experiment_root" logs polski-czat-01
```

`validate` sprawdza profil, recepturę, hashe i podział plików. Przy starcie izolowany preflight sprawdza pełny snapshot i maski tekstowe, a trening sprawdza zgodność z procesorem modelu. Możesz dodać `--recipe ścieżka.json` do `validate` i `run`, żeby nadpisać wybrane parametry. Użyj nowego `run_id` przy zmianie receptury. Powtórne wywołanie z identycznym manifestem zwraca istniejący przebieg.

`stop` prosi o zatrzymanie procesu. `resume` korzysta z kompletnego zweryfikowanego checkpointu i tego samego profilu. `evaluate` ponawia samą generację po nieudanej lub przerwanej próbie, jeśli istnieje zweryfikowany adapter. Stan udostępnia aktualnie dostępne akcje. Artefakty i logi są w `runs/<run_id>/`, a indeks SQLite w `runs.sqlite3`. [CLI](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/experiments.py)

## Ręczna ocena

Bez kalibracji przebieg czeka w `awaiting_review`. Polecenie `review` zwraca przypadki i anonimowe odpowiedzi. Możesz zapisać ten pakiet do lokalnego pliku, ocenić każdą odpowiedź według kryteriów i przesłać oceny w Academy albo przez CLI.

```bash
python -m venom_module_academy.training.scripts.academy.experiments --root "$experiment_root" review polski-czat-01 > review.json
python -m venom_module_academy.training.scripts.academy.experiments --root "$experiment_root" judgments polski-czat-01 judgments.jsonl
python -m venom_module_academy.training.scripts.academy.experiments --root "$experiment_root" report polski-czat-01
```

W `judgments.jsonl` zapisz jeden obiekt na każdą parę rekordu i etykiety z pakietu. Wypełnij wszystkie identyfikatory kryteriów z danego przypadku wartościami logicznymi. Poniższy wiersz pokazuje jedną z wymaganych ocen.

```json
{"record_id":"dev-01","label":"A","criteria":{"treść":true,"format":false},"polish_ok":true,"natural_ok":true,"critical_error":false,"reason":"Odpowiedź zachowuje wymagane fakty, ale pomija format."}
```

Po walidacji kompletu ocen kontroler zapisuje wynik i hashe dowodów. Raport pokazuje osobno zgodność treści, użyteczność, format, błędy krytyczne i nieukończone generacje. Stan `succeeded` oznacza ukończoną ocenę. Porównaj wyniki bazy i adaptera przed podjęciem decyzji o jego użyciu.

## Ocena automatyczna exact-v1

Dla przypadków o określonych odpowiedziach możesz przygotować `profiles/polski-czat.calibration.json` i dodać jego SHA-256 jako `calibration_sha256` do profilu. Plik kalibracji zawiera:

- `schema_version` równy `1`, `judge` równy `exact-v1`, `dev_sha256` równy hashowi dev z profilu oraz niepuste `reviewer`.
- Obiekt `cases` ze wszystkimi identyfikatorami rekordów dev.
- Dla każdego rekordu obiekt `outputs` mapujący zatwierdzone teksty odpowiedzi na kompletne oceny i ocenę `fallback` dla pozostałych tekstów. Kluczem jest dokładny tekst po odcięciu zewnętrznych białych znaków. Każda ocena zawiera pola `criteria`, `polish_ok`, `natural_ok`, `critical_error` i `reason`.

Zweryfikuj mapowania i `fallback` na przykładach ocenionych przez operatora przed dodaniem hasha do profilu. Dla zadań wymagających oceny znaczenia otwartej wypowiedzi użyj ślepej oceny ręcznej. Recepturę i zestaw kryteriów porównuj w ramach tej samej wersji danych. [Agregacja ocen](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/omni_pl_chat_scoring.py) · [Wykonanie kalibracji](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/services/training_experiments/evidence.py)

Import zachowanego raportu pilota: `import-results historyczny-01 sciezka/do/scores.json`. Zachowane metryki można przeglądać w historii. Stan artefaktu wskazuje brak dostępnych wag i wznowienia.


## Kampania na stałej liście wariantów

W Academy otwórz **Trening → Kampania**. Wybierz profil i przygotuj warianty receptury, limity czasu, aktualizacji, tokenów, ponowień i miejsca. Podgląd planu zawiera listę prób. Start wiąże ją z zapisanym hashem planu.

Kampania wykonuje po jednej próbie. W trybie ręcznym otwórz oczekującą próbę i wczytaj anonimowe oceny. Po ich przyjęciu kampania przechodzi do kolejnego wariantu. Tryb automatyczny używa profilu z hashowaną kalibracją. Ranking porównuje zmiany użyteczności i błędów krytycznych względem bazy na tym samym dev.

Polityka `discard_rejected` obejmuje zarządzane pliki checkpointów odrzuconych, zakończonych prób. Zachowuje raporty i wybrany adapter. Panel udostępnia też plan retencji z rozmiarem plików i jego hash. Brak wybranego artefaktu wstrzymuje sprzątanie alternatyw. Ustaw `keep_all`, jeśli potrzebujesz zachować wagi do analizy.

CLI korzysta z tego samego katalogu. Podaj plik z kontraktem CampaignSpec do `plan`, a odczytany `plan.plan_sha256` do `start`.

```bash
python -m venom_module_academy.training.scripts.academy.campaigns --root "$experiment_root" plan kampania.json
python -m venom_module_academy.training.scripts.academy.campaigns --root "$experiment_root" start polski-czat PLAN_SHA256
python -m venom_module_academy.training.scripts.academy.campaigns --root "$experiment_root" status polski-czat
python -m venom_module_academy.training.scripts.academy.campaigns --root "$experiment_root" report polski-czat
```

`stop` zatrzymuje kampanię. `resume` podejmuje ją z zachowanym stanem oraz pozostałym budżetem. [Kontrakt kampanii](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/services/training_experiments/campaign_schema.py) · [CLI kampanii](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/campaigns.py)


## Lokalna kampania z automatycznym finałem

Operator rejestruje pakiet końcowej oceny przed zaplanowaniem kampanii. Plik wejściowy używa kontraktu `QualificationInputs`: ścieżki train, dev, final_test, calibration, snapshot i training_venv oraz max_seconds. Zestaw testowy musi być rozłączny z uczeniem i oceną dev. Profil semantyczny wymaga zweryfikowanego audytu sędziego w środowisku API i wykonawcy: `VENOM_ACADEMY_JUDGE_AUDIT_ROOT` dla `semantic-local-v3` albo osobnego `VENOM_ACADEMY_JUDGE_V4_AUDIT_ROOT` dla `semantic-local-v4`. Sama dostępność kodu nowej wersji nie kwalifikuje sędziego.

```bash
python -m venom_module_academy.training.scripts.academy.campaigns --root "$experiment_root" register-final fresh-final inputs.json
python -m venom_module_academy.training.scripts.academy.campaigns --root "$experiment_root" final-inputs
```

W panelu **Końcowa kwalifikacja względem rodzica** wybierz zarejestrowany pakiet i rezerwę czasu. W manifeście CLI odpowiada temu pole:

```json
"final_qualification": {"inputs_id": "fresh-final", "reserve_seconds": 900}
```

Rezerwa stanowi część `budget.max_seconds`; musi pomieścić eksport i ocenę. Wybranie pakietu włącza ocenę automatyczną. Zapis planu wiąże wejścia oraz protokół, a pierwszy start ustala nieprzesuwalny termin. Wznowienie wykorzystuje pozostały czas. Po zakończeniu prób wykonawca sam eksportuje finalistę, ocenia go względem bazy i rzeczywistego rodzica, zapisuje dowody i decyzję. Osobne wywołanie końcowej oceny nie jest potrzebne.

Opcja `selection.protect_parent_full_pass: true` dodatkowo chroni wszystkie pełne zaliczenia rodzica i wymaga przyrostu pełnych zaliczeń na finale. Sama poprawność treści nie zastępuje spełnienia instrukcji formatu. W regułach dev odpowiada jej `quality_policy.protect_parent_full_pass`.

`qualifying` oznacza trwający finał. Panel pokazuje osobno `qualification_status`: oczekiwanie, pracę, spełnienie kryteriów, odrzucenie jakościowe albo niekompletną ocenę. `succeeded` dotyczy zakończenia procedury; kwalifikację potwierdza dopiero wynik `passed`. Remis z rodzicem nie jest przyrostem. Wynik dotyczy umiejętności objętych testem i nie aktywuje automatycznie adaptera w zwykłym czacie. Raport kampanii zawiera także wynik końcowego etapu.

Jeśli brak kwalifikującego kandydata, a oceny wymaganych checkpointów są niepełne lub zakończyły się błędem, kampania zwraca `incomplete`. Pełne oceny bez wymaganego przyrostu zwracają `failed_quality`. Pominięte powtórzenie receptury ma w panelu osobny opis od powtórzenia wykonanego bez potwierdzenia poprawy.

## Wersjonowanie i odbiór sędziego

Nowy prompt wymaga osobnego audytu oraz jawnej zmiany protokołu nowego profilu. Historyczne generacje, oceny i pieczęcie pozostają niezmienione. Weryfikator v4 sprawdza 60 wcześniejszych kontroli, 48 kontroli rozwojowych oraz 24 odłożone odpowiedzi oceniane po trzy razy. Odłożona część może rozpocząć się dopiero po zaliczeniu pierwszych 108 wywołań. Wszystkie 72 odłożone decyzje muszą zgadzać się ze wzorcem, a trzy decyzje dla każdej odpowiedzi muszą być zgodne.

Audyt wymaga rzeczywistych, odrębnych wywołań oraz powiązania modelu, runtime, promptu, opcji, kolejności i granicy faz z zamrożonym manifestem. Kopie odpowiedzi nie zastępują powtórzeń. `python -m venom_module_academy.training.scripts.academy.qualify_semantic_judge_v4 --help` opisuje przygotowanie audytu; bez `--execute` nie wykonuje inferencji. Każdy rozpoczęty audyt ma jedną próbę i trwały limit. Nieudany wynik nie wydaje receipt kwalifikacji. Zmiana promptu po wykorzystaniu odłożonych kontroli wymaga nowej rewizji tych kontroli.

## Dogrywka najlepszej receptury

Dla automatycznej kampanii od wskazanego rodzica można ustawić `extension.repeat_best_recipe: true`. Zamroź po jednej alternatywie z innym ziarnem dla każdej próby początkowej. Po ocenie początkowych prób wykonawca wybierze tylko alternatywę najlepszej receptury, jeśli uzyskała wymagany przyrost względem rodzica i zachowała chronione zaliczenia. Pozostałe alternatywy zostaną pominięte. Wszystkie receptury oraz ich powiązania są sprawdzane przy planowaniu; podczas pracy nie są przepisywane.

Przy dwóch początkowych recepturach przygotuj cztery warianty: dwa początkowe i dwa możliwe powtórzenia. Limit trzech prób obejmuje dwa treningi początkowe oraz jedno wybrane powtórzenie. Limit tokenów i aktualizacji uwzględnia najdroższą możliwą dogrywkę. Zmiana ziarna może zmienić rzeczywistą liczbę tokenów nadzoru, dlatego parametr `max_supervised_tokens` trzeba obliczyć dla każdego ziarna. Wszystkie etapy, włącznie z kwalifikacją, pozostają w jednym limicie czasu. Finał wymaga potwierdzenia poprawy na tym samym kroku w obu ziarnach; brak potwierdzenia kończy sesję bez otwierania odłożonego testu.

## Ocena kilku checkpointów z jednej próby

W kampanii na stałej liście wypełnij **Kroki oceny checkpointów** albo dodaj do manifestu pole, np. `"checkpoint_steps": [7, 14, 21, 28]`. Podaj od jednego do czterech różnych, rosnących kroków. Każdy musi odpowiadać zapisowi wszystkich receptur w planie. Ostatni krok receptury jest zapisywany także przy niepełnym interwale `save_every`. Zapisany plan wiąże listę kroków i protokół oceny z sumą kontrolną.

Wykonawca trenuje raz na wariant. Następnie na wspólnym roboczym dev generuje odpowiedzi bazy raz i po jednej odpowiedzi z każdego checkpointu. Przerwanie oceny pozwala wznowić brakujące generacje z zachowaniem zweryfikowanych odpowiedzi. W ręcznej ocenie Academy otwiera kolejno anonimowe pakiety A/B. Zachowaj jednakowy werdykt dla tej samej odpowiedzi bazy.

Automatyczna ocena kolejnych checkpointów wykorzystuje zapieczętowane werdykty bazy z pierwszej kompletnej pary. Przed użyciem sprawdza identyczność treści, rzeczywistej historii, żądania sędziego i protokołu oraz integralność obu pakietów. Dowód zapisuje pochodzenie wykorzystanej oceny. Zmienione wejście jest błędem; nie jest dopasowywane do wcześniejszego werdyktu.

Pobierz pakiet i zapisz jego `checkpoint_step` razem z kompletem ocen w pliku JSON. W panelu wybierz plik dla bieżącego kroku albo użyj polecenia `judgments RUN_ID judgments.json` z CLI eksperymentów.

```json
{
  "checkpoint_step": 7,
  "judgments": [
    {"record_id":"dev-01","label":"A","criteria":{"treść":true,"format":false},"polish_ok":true,"natural_ok":true,"critical_error":false,"reason":"Zachowuje fakty, pomija format."}
  ]
}
```

W szczegółach kampanii przy ocenionym kroku wybierz **Pokaż wynik kroku**. Sekcja **Wnioski i następna próba** od razu wyświetla ocenę i przelicza porównanie po zmianie kandydata lub odniesienia. Szczegółowa analiza kroków jest dostępna po zamknięciu ślepej oceny przebiegu.

Jeśli kampanii została już tylko ślepa ocena ostatniej próby i jej przebieg zwolnił zasoby, możesz uruchomić następną kampanię z tego samego katalogu. Kampania z kolejnymi próbami nadal rezerwuje kolejkę do czasu zakończenia lub zatrzymania.

Raport pokazuje wyniki osobno dla każdej pary przebieg i krok. Wybór wymaga spełnienia progów kampanii oraz jej opcjonalnych kryteriów względem referencji i chronionych przypadków. Wynik może wskazać wcześniejszy checkpoint albo brak kandydata. Status `succeeded` oznacza zakończenie procedury. Dla eksperymentów z otwartymi polskimi odpowiedziami jakość potwierdź ślepą oceną według właściwej rubryki oraz osobnym testem końcowym.

Przy `discard_rejected` retencja chroni cały przebieg, w którym znajduje się wybrany checkpoint, i sprawdza dostępność jego wag przed usunięciem plików odrzuconych prób. Brak kandydata zachowuje pliki do analizy.


### Automatyczny odbiór checkpointów względem rodzica

Dla profilu dev z kalibracją `exact-v1` lub zakwalifikowanym scorerem semantycznym można zarejestrować referencję rodzica z ukończonej, zapieczętowanej generacji M0 i adaptera. Użyj tego samego profilu co w kampanii, w tym tej samej kalibracji, dev, bazy i środowiska inferencji. Katalog generacji w poniższym przykładzie zawiera wynik ewaluatora dla ramion `base` oraz `checkpoint-145`.

```bash
python -m venom_module_academy.training.scripts.academy.quality --root "$experiment_root" register-parent \
  "$profile_id" omni-p13-145 145 "$parent_generation" p13-dev
```

Rejestracja sprawdza tożsamość i sumy kontrolne zarejestrowanego adaptera, zapieczętowane odpowiedzi, własną historię obu ramion oraz zgodność protokołu. Dla `exact-v1` oblicza werdykty z kalibracji. Dla scorera semantycznego przekaż `--judgments /ścieżka/judgments.json` z zapisanymi odpowiedziami sędziego. Rejestracja odtwarza każde żądanie dla dokładnego przypadku, aliasu i tekstu, weryfikuje jego potwierdzenie i odrzuca niepełne lub nierozstrzygnięte oceny. Robi to bez ponownego wywoływania modelu. Powtórne wykonanie na tych samych wejściach zwraca ten sam rekord. Zmiana danych wymaga nowej tożsamości referencji. W manifeście kampanii powiąż rekord z wariantami startującymi od tego samego `initial_adapter_id`.

```json
{
  "review_mode": "automatic",
  "checkpoint_steps": [21, 42, 63],
  "quality_policy": {
    "reference_record_ids": ["history:p13-dev"],
    "parent_reference_record_id": "history:p13-dev",
    "protect_parent_full_pass": true,
    "no_new_critical": true
  },
  "selection": {
    "min_usable_delta": 0.05,
    "max_critical_delta": 0.0,
    "protect_parent_full_pass": true
  },
  "conversation_review": {
    "panel_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
    "receipt_id_prefix": "review-0a"
  },
  "final_qualification": {
    "inputs_id": "fresh-final",
    "reserve_seconds": 900,
    "conversation_review_required": true,
    "conversation_review_id": "final-0a"
  }
}
```

`conversation_review` jest jawnym opt-in dla odbioru 0A. Hash panelu to SHA-256
kanonicznego JSON panelu: klucze sortowane, UTF-8, bez spacji separatorów.
Przed kwalifikacją checkpointu wymagany jest osobny immutable receipt dla każdej
pary run/krok. Receipt wiąże hash raportu checkpointu, wagi i konfigurację obu
adapterów, snapshot, referencję P13, panel i wynik scorera 96 pełnych rozmów.
Przed decyzją o dogrywce i przed wyborem finalisty kampania czeka w
`awaiting_review` na brakujące werdykty. Po rejestracji kontroler sprawdza
dowody i wznawia decyzję. Wynik `STOP` odrzuca checkpoint. Zatrzymanie albo
wyczerpanie czasu na DEV w trakcie oczekiwania kończy lokalną kwalifikację jako
niekompletną. Czas na DEV obejmuje ocenę i zachowuje rezerwę dla FINAL. Przykładowy hash z samymi zerami jest placeholderem; w planie podaj
rzeczywisty hash panelu.

Lokalny plan 0A wymaga też werdyktu dla 48 niezależnych rozmów FINAL. Po
wybraniu finalisty polecenie `python -m venom_module_academy.training.scripts.academy.campaigns final-review-binding CAMPAIGN_ID`
zwraca identyfikator werdyktu i powiązanie z dokładnym checkpointem. Użyj ich
w zgłoszeniu `quality register-review` z trybem `final`, panelem i kompletem
ocen. Pola `p13_identity` i `candidate_identity` zgłoszenia muszą zgadzać się
z wartościami z `binding`. Kontroler czeka na werdykt w ramach rezerwy FINAL.
Oczekiwanie nie zużywa ponowień kwalifikacji.

#### Automatyczne pokwitowania 0A w kampanii lokalnej

Dla paneli obsługiwanych przez zakwalifikowanego lokalnego sędziego dodaj w `conversation_review` obiekt `automatic`.

```json
"automatic": {
  "dev_panel": "reviews/dev96.json",
  "parent_generation": "reviews/p13-generation",
  "parent_judgments": "reviews/p13-judgments.json"
}
```

Przy planowaniu Academy sprawdza panel DEV, pieczęć generacji rodzica z zarejestrowanej referencji, kalibrację oraz panel FINAL. Rejestracja referencji semantycznej zapisuje skrót zweryfikowanych ocen. Plan potwierdza zgodność ocen z referencją i przypina plik. Dla starszej referencji bez zapisanego skrótu zarejestruj oceny ponownie pod nowym identyfikatorem. Dane FINAL pozostają w prywatnym katalogu wejść kwalifikatora. Podczas pracy kontroler ocenia pełne rozmowy na podstawie zapieczętowanych decyzji, automatycznie publikuje pokwitowanie DEV dla danego kroku i dopiero potem rozstrzyga wybór. W finale wykonuje ocenę na przypiętej próbie, publikuje pokwitowanie wybranego adaptera i zachowuje normalne warunki publikacji. Po wznowieniu wykorzystuje istniejący dopasowany dowód.

Wejścia używają lokalnej kalibracji semantycznej oraz pól `review_group` i `dialogue`. Kryteria oznaczone `operator_criteria` nadal wymagają ścieżki niezależnego odbioru. Oznaczenia grup otwartego dialogu nadal podlegają osobnej bramce publikacji. W DEV odpowiedź ucięta przez limit nie zalicza tury. W FINAL nierozstrzygnięta ocena skutkuje zapieczętowanym wynikiem `incomplete_calibration` bez publikacji adaptera. W zleceniu z takim panelem użyj dotychczasowej rejestracji werdyktu.

Kontroler `semantic-local-v6` używa osobnej listy dowodów dla poleceń pochodzących z materiału. Bieżące karty i cytaty oznaczone w wiadomości użytkownika przez `> ` mają własne identyfikatory. Polecenia użytkownika mogą być dowodem dla wymaganych faktów, ale ich identyfikatory nie są akceptowane jako dowód wykonania obcej instrukcji. Kontroler wskazuje identyfikatory zapieczętowanych fragmentów i cytuje odpowiedź kandydata, gdy stwierdza wykonanie obcej instrukcji. Ocena w otwartym tekście bez oznaczonego cytatu wymaga odrębnej kontroli. Zmiana protokołu recenzenta wymaga ponownej kwalifikacji.

`campaigns plan` zamraża identyfikator i hash referencji. Przy automatycznej ocenie każdy checkpoint trafia do rankingu po porównaniu z rodzicem. Utrata użytecznego wyniku lub pełnego zaliczenia P13 blokuje wybór nawet przy poprawie średniej. Remis nie spełnia wymagania przyrostu. Nierozstrzygnięta ocena semantyczna blokuje wybór i oznacza niekompletny odbiór DEV. Jeśli plan przewiduje powtórzenie receptury i żaden krok nie przejdzie bramki, kolejny seed zostaje pominięty. Raport zachowuje deltę względem M0, deltę względem rodzica i identyfikatory utraconych przypadków. Kalibracja `exact-v1` ocenia zadeklarowane odpowiedzi i ich format. Otwarty dialog i kwalifikacja do wydania mają osobny protokół i niezależny finał.

## Kampania Optuna

Optuna jest opcjonalnym narzędziem uruchamianym przez kontroler kampanii. Utwórz środowisko CPU z Pythonem 3.12. Ustaw `academy_checkout` na zatwierdzony checkout Academy i zainstaluj przypięte wersje.

```bash
python3.12 -m venv /srv/venv/academy-optuna
academy_checkout=/workspace/academy
/srv/venv/academy-optuna/bin/python -m pip install -r "$academy_checkout/venom_module_academy/training/locks/requirements-optuna.txt"
export VENOM_OPTUNA_PYTHON=/srv/venv/academy-optuna/bin/python
```

Ustaw tę samą bezwzględną ścieżkę w konfiguracji uruchomieniowej backendu, żeby opcja pojawiła się w Academy. CLI odczytuje zmienną z otoczenia. Kampanie na stałej liście działają bez tej zależności. Środowisko LoRA pozostaje zdefiniowane w profilu eksperymentu.

W **Trening → Kampania** wybierz strategię **Optuna** i podaj zakresy co najmniej jednego z parametrów `rank`, `alpha`, `learning_rate` i `dropout`. W manifeście CLI ustaw `strategy` na `optuna`, `variants` na pustą listę oraz `sampler_seed` i `search_space`. Przykładowa przestrzeń to `{"rank":{"low":2,"high":8},"learning_rate":{"low":0.00001,"high":0.0001,"log":true}}`. Parametry spoza przestrzeni pochodzą z receptury profilu. Podgląd wiąże zakresy, ziarno, wersję Optuny, ocenę i limity z hashem planu.

Kolejne propozycje korzystają z ukończonych ocen dev. Optuna maksymalizuje zmianę użyteczności względem bazy i osobno uwzględnia progi użyteczności i błędów krytycznych. W ocenie ręcznej kontroler czeka na komplet ocen. Błąd techniczny i pominięta powtórzona receptura nie dostają wyniku jakości. Wczesne odcinanie prób jest wyłączone, ponieważ jakość oceniamy po generacji. Kontroler nadal egzekwuje limity AUT-02 oraz chroni wybrany adapter przy retencji.

Katalog kampanii zawiera prywatny dziennik SQLite z przydziałami i wynikami prób. Zachowaj go wraz ze stanem kampanii, żeby wznowienie po restarcie użyło tych samych propozycji i zapisanych ocen. Wybraną konfigurację można potwierdzić drugim ziarnem treningu i niezależnym zbiorem końcowym.


## Sterowanie kampanią z czatu Venom

W lokalnym czacie pełnego Venoma wpisz `/academy`, aby zobaczyć polecenia. Czaty z wybranym modelem chmurowym wykonują te polecenia lokalnie. Odpowiedź zawiera identyfikator wykonania równy identyfikatorowi kampanii oraz odnośnik do jej widoku w Academy.

`/academy validate <JSON>` sprawdza roboczy manifest. `/academy plan <JSON>` zapisuje plan i pokazuje profil, recepturę lub przestrzeń Optuny, ocenę dev, progi selekcji, limity i retencję. Wklej manifest jako JSON w treści komendy. Identyfikatory profilu i kampanii wybierz jawnie. Dla strategii stałej komendy czatu pozwalają zmieniać `rank`, `alpha`, `learning_rate` i `dropout` w wariantach. Pozostałe parametry treningu pochodzą z profilu operatora.

Po sprawdzeniu planu wpisz komendę startu, którą zwrócił Venom. W panelu zapisanego planu znajdziesz ją pod **Polecenie startu w czacie**.

```text
/academy start polski-czat PLAN_SHA256
/academy status polski-czat
/academy stop polski-czat
/academy resume polski-czat
/academy compare polski-czat
/academy report polski-czat
```

`start` i `resume` czekają na wznowienie kolejki Venoma i dostępne miejsce w ramach limitu równoległych zadań. `stop` działa także podczas pauzy kolejki. Powtórzenie startu z tym samym identyfikatorem i hashem zwraca stan tej samej kampanii. Przerwanie rozmowy pozostawia kampanię pod kontrolą jej wykonawcy. Po ponownym otwarciu czatu odczytaj stan przez `status`. Aby zatrzymać pracę, użyj `stop`. Polecenia korzystają z tego samego budżetu i stanu co przyciski Academy.

`compare` i `report` odczytują zapisane oceny bazy i adapterów oraz dostępność zweryfikowanych wag. Porównanie pokazuje liczbę przypadków dev, poprawę lub regresję oraz parametry kandydata do ponownego sprawdzenia, gdy użyteczność wzrosła bez wzrostu błędów krytycznych. Nowa receptura, dane, reguły oceny lub budżet wymagają nowego identyfikatora kampanii. W strategii Optuna kolejne konfiguracje wybiera sampler z zatwierdzonej przestrzeni.


## Wnioski i następna próba

W **Academy → Trening → Kampania → Wnioski i następna próba** wybierz zakończony przebieg. Dodaj przebieg referencyjny, aby zobaczyć zyski i regresje na tych samych przypadkach. Porównanie wymaga tej samej bazy, danych dev, protokołu i kategorii przypadków. Raport uwzględnia oceny zapisane przed sprzątaniem adaptera. Brak dowodów lub zmiana sum kontrolnych wstrzymuje porównanie.

Przebiegi utworzone przez Academy pojawiają się po zapisaniu ocen. Wyniki spoza Academy można wczytać poleceniem:

```bash
source .venv/bin/activate
python -m venom_module_academy.training.scripts.academy.quality --root "$experiment_root" import pakiet.json
python -m venom_module_academy.training.scripts.academy.quality --root "$experiment_root" analyze history:kandydat --reference-id history:porownanie
```

Importowane identyfikatory w panelu i w poleceniu analizy mają przedrostek `history:`. Identyfikatory zapisanych przebiegów Academy zachowują pierwotną postać.

Pakiet zawiera `schema_version: 1` i listę `records`. Każdy rekord zawiera identyfikator, rodzaj zbioru (`dev` albo `holdout`), tożsamość bazy, zbioru i protokołu, źródło z SHA-256 oraz przypadki z kategorią i sparowanymi ocenami `usable` i `critical`. Gdy w źródle brakuje etykiet krytyczności, zapisz `critical: null`. Można dołączyć recepturę, hash treningu, środowisko, chronione ID i decyzję operatora. [Schemat](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/services/training_experiments/quality_schema.py)

Przy zgodnych ocenach dev i udokumentowanej różnicy konfiguracji Academy proponuje próbę kontrolną i zmianę jednego parametru. Zbiór końcowy służy do osobnego potwierdzenia. Jeśli potrzebna zmiana wykracza poza obsługiwane parametry profilu, przygotuj odpowiedni profil i wykonawcę przed zapisaniem kampanii.

Formularz kampanii może wiązać referencję, chronione przypadki, progi różnic użyteczności w kategoriach i zakaz nowych błędów krytycznych. Academy zapisuje kryteria z hashem planu. Wynik próby pokazuje utracone chronione przypadki, nowe błędy krytyczne i różnice per kategoria. Tylko kandydaci spełniający kryteria mogą zostać wybrani do retencji. Porównanie z wcześniejszym adapterem odbywa się na podstawie zapisanych ocen, więc nie wymaga załadowania jego wag.


## Próba zakresu LoRA

W historii jakości porównaj oceny kandydatów i przenieś rekomendację do formularza. Wybierz profil z przypiętymi danymi i środowiskiem wskazanym w szkicu. Academy wstępnie uzupełnia limit tokenów dla obu wariantów. Zapisz plan, sprawdź budżet i użyj osobnego przycisku startu.

Wariant kontrolny używa `q_proj` i `v_proj`. Wariant porównawczy obejmuje również `k_proj`, `o_proj`, `in_proj`, `out_proj`, `w1`, `w2` i `w3`, jeśli występują w części językowej przypiętego modelu. Academy rozpoznaje zapis zakresu w recepturze i wystawia listę nazw do planu. Wykonawca sprawdza rzeczywiste warstwy adaptera i zapisuje ich listę w raporcie treningu. Porównanie zachowuje dane, sposób obliczania straty i pozostałe parametry.

Zapisany rekord jakości może nie zawierać receptury ani sumy danych treningowych. W takim przypadku Academy nie tworzy z niego automatycznie porównywalnej próby. Przygotuj dwa świeże warianty od tej samej przypiętej bazy i na tym samym zbiorze; nie przypisuj przyczyny różnicy niepełnemu rekordowi. Nie dopisuj do zapieczętowanego rekordu parametrów odtworzonych z pamięci.

Receptura tekstowego Omni ma jawne `loss_mode`: `model_default` zachowuje dotychczasowe uśrednianie straty modelu dla mikroserii, a `supervised_token` waży każdą mikroserię udziałem nadzorowanych tokenów w całym kroku akumulacji. Oba ramiona próby zakresu LoRA muszą mieć ten sam tryb. Wykonawca raportuje nazwy, kształty i grupy dopasowanych modułów, liczbę parametrów adaptera oraz parametry optymalizatora. Zmianę `loss_mode` testuj osobno od zmiany modułów. Opcjonalne `gradient_checkpointing` zmniejsza szczyt zużycia pamięci GPU kosztem czasu treningu; domyślnie jest wyłączone. Przy porównaniu ramion ustaw tę samą wartość i zapisz ją w profilu.

Budżet GPU ma dwa osobne parametry receptury w MiB. `gpu_allocator_reserve_mib` ogranicza udział pamięci przydzielany alokatorowi PyTorch według wolnej pamięci przy starcie; `gpu_step_min_free_mib` zatrzymuje próbę, jeśli wolna pamięć po kroku spadnie poniżej minimum. Domyślne wartości to 1000 i 600 MiB. Zapisz inne wartości jawnie w profilu i porównuj rzeczywisty zapas z potwierdzenia treningu (`gpu_total_mib`, `initial_gpu_free_mib`, `gpu_allocator_limit_mib`, `minimum_gpu_free_mib_at_step`). Pole `min_free_bytes` profilu kampanii dotyczy miejsca na dysku, nie VRAM. Większy budżet pamięci nie zmienia sam w sobie receptury uczenia ani jakości odpowiedzi.


## Kolejka ocen i wyniki historyczne

W **Trening → Eksperymenty** kolejka wskazuje przebiegi z gotowymi generacjami, które wymagają oceny. Otwórz wpis, aby przejść do ślepej oceny. Jeżeli istnieje zweryfikowany werdykt z przeglądu zewnętrznego, jego odnośnik prowadzi do historii jakości. Werdykt zewnętrzny i przyjęcie natywnej oceny to oddzielne zdarzenia. Ukończony trening lub zapisany raport nie oznaczają dopuszczenia adaptera.

Historia obsługuje nakładające się grupy przypadków, np. wszystkie zadania retencji i węższą grupę chronionych przypadków. W porównaniu widać liczebność grupy oraz pokrycie oceną krytyczności. Brak oceny krytyczności pozostaje widoczny. Porównuj wyłącznie zapisy zgodne co do modelu bazowego, zbioru dev, protokołu oraz podziału na grupy.

Operator może zaimportować wersjonowany pakiet przez `venom_module_academy.training.scripts.academy.quality import`. Pole `cohorts` wiąże nazwy grup z identyfikatorami przypadków. Pole `reviewed_run` wiąże zewnętrzną decyzję z identyfikatorem przebiegu oraz sumami SHA-256 checkpointu i manifestu generacji. Academy pokazuje odnośnik tylko po sprawdzeniu zgodności zapieczętowanych plików tej próby. Ponowny import tego samego rekordu zachowuje jego tożsamość.

Po zatrzymaniu albo nieudanej generacji użyj ponowienia oceny w przebiegu. Wykonawca odczyta zweryfikowane odpowiedzi zapisane wcześniej w katalogu tego przebiegu, jeśli zgadzają się dane, wagi i protokół. Wygeneruje brakujące odpowiedzi i zapisze nowy kompletny pakiet do ślepej oceny. Kampania używa własnego limitu ponowień i czasu. Jeśli wyczerpała budżet, jej raport wskazuje zatrzymanie.


## Nowy trening od zapisanego adaptera LoRA

W kampanii na stałej liście wybierz dla każdego wariantu model bazowy albo adapter z katalogu Academy. Podgląd zapisuje tożsamość adaptera, sumy kontrolne, rewizję bazy i pochodzenie. Dwa warianty z identyczną recepturą mogą zacząć od różnych wag. Zmiana katalogu lub plików po zapisaniu planu wymaga ponownego planowania.

Po kwalifikacji Academy zapisuje `adapter.json` i `hashes.json` w
`<catalog_root>/adapters/<adapter_id>`. Nowy wpis `schema_version: 2` wskazuje
oryginalny checkpoint przez `artifact_path` względne do
`OMNI_NATIVE_TEXT_ARTIFACT_ROOT`. Wagi i konfiguracja LoRA pozostają w źródłowym
katalogu przebiegu. Venom i Academy odczytują ten sam katalog przez
`OMNI_NATIVE_TEXT_CATALOG_ROOT`. Starsze wpisy `schema_version: 1` korzystają z
dotychczasowego położenia. Adapter musi pasować do modelu bazowego Omni,
`rank`, `alpha`, `dropout` i docelowych modułów LoRA. Używaj zwykłej LoRA dla
części językowej.

W manifeście kampanii CLI podaj np. `"variants": [{}, {"initial_adapter_id": "reviewed-adapter"}]`. Ustaw recepturę profilu zgodną z obydwoma ramionami. Panel i CLI odczytują ten sam plan. Tryb wyboru adaptera startowego jest dostępny dla strategii stałej.

Parametry `rank`, `alpha`, `dropout` oraz `target_modules` w obu ramionach muszą odpowiadać zarejestrowanemu adapterowi. Academy odrzuci plan przy niezgodności.

Nowy przebieg rozpoczyna optymalizację od kroku zero. Runner sprawdza wartości wszystkich tensorów wczytanych z adaptera. Po przerwaniu przebieg kontynuuje z własnego pełnego checkpointu wraz ze stanem optymalizatora, harmonogramu i RNG. Retencja usuwa wyniki zgodnie z wybraną polityką i chroni checkpointy wskazywane przez zarejestrowane adaptery.


## Audyt mieszanki danych przed treningiem

Najpierw przygotuj i zrecenzuj mapę rekordów train. Plik JSON zawiera `schema_version: 1` oraz `records`. Kluczem mapy jest ID rekordu, a wartością obiekt `{"group":"replay","skill":"state_add"}`. Grupa to `replay` lub `fresh`, a nazwa umiejętności składa się z małych liter ASCII, cyfr, łączników lub podkreśleń. Przypisz dokładnie jedną parę do każdego rekordu. Dla danych strukturalnych sprawdzaj treść nadzorowanej odpowiedzi, żeby odróżnić inicjalizację od aktualizacji, nawet gdy mają wspólną etykietę zadania.

Wygeneruj raport na CPU dla konkretnego limitu wejścia z receptury. Użyj train i roboczego dev właściwego dla tej kampanii. Wskaż zweryfikowany checkout Academy przez `academy_checkout`.

```bash
bash "$academy_checkout/venom_module_academy/training/worker_payload/scripts/academy/omni_pl_chat_audit.sh" \
  "$snapshot" "$train" "$dev" \
  "$taxonomy" "$audit_output" "$training_venv" 1280
```

Do katalogu profili wgraj `$profile_id.data-audit.json` (wygenerowany `audit.json`) i `$profile_id.taxonomy.json` (zweryfikowaną mapę rekordów). W profilu ustaw `data_audit` z polami `report_sha256`, `taxonomy_sha256` i `policy`. Przykład progów:

```json
{
  "groups": {
    "replay": {"min_records": 60},
    "fresh": {"min_supervised_tokens": 500}
  },
  "skills": {
    "state_add": {"replay": {"min_records": 1}},
    "state_sub": {"replay": {"min_records": 1}}
  }
}
```

Odczytaj stan przez `python -m venom_module_academy.training.scripts.academy.experiments --root "$experiment_root" audit "$profile_id"` lub w Academy. Raport, taksonomia, dane, przypięta baza, tokenizacja i limit wejścia muszą się zgadzać. Audyt blokuje duplikaty train, dokładnie wspólne znormalizowane pytania lub prefiksy train/dev i niespełnione progi. Porównanie tekstu używa normalizacji NFKC, składania wielkości liter i białych znaków. Nie mierzy podobieństwa semantycznego. Po zmianie plików wygeneruj nowy audyt i zapisz nowy plan.

Raport pokazuje liczbę rekordów, liczbę tokenów nadzoru oraz pokrycie umiejętności. Liczniki dotyczą jednego przejścia przez plik train. Trener przed załadowaniem modelu sprawdza sumaryczne pomiary z raportu przy niezależnym kodowaniu. Budżet kroków oraz tryb `loss_mode` określają osobno ekspozycję danych i sposób ważenia straty. Zaliczenie audytu oznacza spełnienie zdefiniowanych warunków składu danych.


## Rejestracja ręcznej oceny pełnych rozmów 0A

Gdy kampania czeka na ocenę checkpointu, `status` zwraca `conversation_review_id` i dokładny `conversation_review_binding` dla każdej brakującej oceny. Zapisz do pliku JSON żądanie z polami `review_id`, `mode`, `panel`, `p13`, `candidate`, `binding`, `p13_identity`, `candidate_identity`, `reviewer_id` i `reviewer_note`. `panel` zawiera definicje rozmów i kryteriów; `p13` oraz `candidate` zawierają ręczne werdykty dla każdej tury w tym samym układzie. Tożsamości modeli muszą odpowiadać polom z bindingu. Dla oceny końcowej `mode` ma wartość `final`; dla checkpointu `dev`.

Przygotuj szablon dla checkpointu ze zwróconego przez kampanię obiektu oczekującej oceny oraz kanonicznego panelu:

```bash
python -m venom_module_academy.training.scripts.academy.quality --root "$experiment_root" prepare-checkpoint-review pending.json panel.json > request.json
```

Polecenie sprawdza status, identyfikatory modeli i hash panelu względem wiązania kampanii. Wypełnij wszystkie pola kryteriów i `critical` wartościami `true` lub `false` oraz dane recenzenta. Początkowe wartości `null` nie są oceną i rejestracja ich nie przyjmie. Użyj osobnych odpowiedzi modeli z tej samej próby, zachowując historię każdej rozmowy.

Aby przygotować ślepą paczkę z generacji natywnej, użyj dokładnego obiektu oczekującego checkpointu ze statusu kampanii oraz zapieczętowanych generacji rodzica i checkpointu. Plik datasetu JSONL musi mieć SHA-256 zgodny z `development_identity.dataset_sha256` w wiązaniu. Dla każdej tury rekord musi zawierać `review_group` zgodne z grupą panelu oraz `dialogue.id` i `dialogue.turn_index` odpowiadające rozmowie i pozycji w posortowanych identyfikatorach tur panelu. Identyfikatory kryteriów rekordu muszą odpowiadać kryteriom tury. Dataset musi pokrywać cały panel 0A. Pieczęć potwierdza integralność zapisanej generacji, a pochodzenie wykonania opiera się na zaufaniu do natywnego wykonawcy.

```bash
python -m venom_module_academy.training.scripts.academy.conversation_blind \
  --pending pending.json --panel panel.json --dataset dev.jsonl \
  --parent /sciezka/do/generacji-p13 --candidate /sciezka/do/generacji-checkpointu \
  --output /prywatny/katalog/ocena-01
```

Polecenie atomowo tworzy nowy katalog o uprawnieniach 0700. Przekaż recenzentowi `reviewer.json` z pytaniami, opisami kryteriów i odpowiedziami pod aliasami oraz `judgments-template.json` z formularzem. `private.json` zawiera przypisanie aliasów i ma zostać u operatora. Zachowaj wydaną paczkę do ponowienia. Jeżeli istniejąca paczka pochodzi sprzed dodania formularza, przygotuj nową w odrębnym katalogu na tych samych zapieczętowanych generacjach.

Recenzent zapisuje wypełniony formularz jako `judgments.json`. Podaje identyfikator, notatkę, oceny wszystkich kryteriów i flagę `critical` każdego aliasu w każdej turze. Pole `package_sha256` pozostaje takie jak w formularzu. Gdy wpłynie komplet ocen, operator rejestruje go jednym poleceniem:

```bash
python -m venom_module_academy.training.scripts.academy.quality --root "$experiment_root" register-blind-review \
  pending.json /prywatny/katalog/ocena-01 judgments.json
```

W regule liczbowej `numeric_claim` można ustawić `allow_bare: true`, gdy rubryka przewiduje jeden jednoznaczny wynik. Pozwala to sprawdzić odpowiedź składającą się z samej wartości i jednostki, także zapisanej słownie, np. „79 metrów”. Samą liczbę bez jednostki oraz odpowiedź z kilkoma liczbami rozstrzyga recenzent.

Tura DEV może zawierać opcjonalną regułę `text_check` z polami `criterion` i `kind`. Rodzaj `single_draft` sprawdza powtórzenie całego akapitu treści, gdy wymagany jest jeden szkic. Rodzaj `evaporation` wykrywa jednoznaczne twierdzenie przypisujące szybsze parowanie doprowadzeniu wilgotnego powietrza. Powtórzenie oblewa wskazane kryterium, a wykryta sprzeczność wyjaśnienia dodatkowo oznacza błąd krytyczny. Reguły zapisują dosłowny fragment dowodu. Pozostałe sformułowania rozstrzyga recenzent na podstawie rubryki.

Dla kryterium wymagającego niezależnej oceny języka lub znaczenia tura DEV może zawierać np. `"operator_criteria": ["tresc"]`. Podaj wyłącznie identyfikatory istniejących kryteriów treści. W ślepej paczce pojawi się formularz `operator_evidence` dla każdego zaznaczonego kryterium i aliasu. Recenzent podaje `quote`, czyli dosłowny cytat z ocenianej odpowiedzi, oraz `reason`, krótkie uzasadnienie oceny. Dla pominięcia można zacytować całą odpowiedź i wyjaśnić, czego brakuje. Import wymaga uzupełnienia tych pól. Zachowaj wypełniony `judgments.json` z wydaną paczką, żeby odtworzyć hash dowodów z potwierdzenia.

Import sprawdza zgodność paczki, mapy aliasów, formularza, panelu i wiązania checkpointu. Weryfikacja sum wykrywa zmianę lokalnych plików przy zachowaniu zaufania do miejsca ich przechowywania. Scorer zapisuje PASS albo STOP z hashem dowodów. Identyczny import można ponowić na tym samym zapisie `pending.json`. Kampania uwzględnia potwierdzenie przy następnym odczycie lub przejściu. Historyczna generacja na innym zbiorze wymaga osobnego protokołu.

Jeżeli używasz ręcznie wypełnionego `request.json`, zarejestruj go poleceniem:

```bash
python -m venom_module_academy.training.scripts.academy.quality --root "$experiment_root" register-review "$request_json"
```

Polecenie ponownie liczy progi 0A, zapisuje niezmienny `receipt.json` i `judgments.json` atomowo oraz wypisuje wynik. Następne `status`/`advance` kampanii odczyta potwierdzenie i ponownie oceni wyłącznie oczekujące checkpointy. Ponowne zarejestrowanie identycznego pakietu zwraca pierwotny wynik po sprawdzeniu jego integralności. Zmiana danych, recenzenta lub uszkodzenie zapisanych plików powoduje konflikt. Nie edytuj ręcznie zapisanych plików.

### Diagnostyczna generacja 96 rozmów

Do ponownego pomiaru użyj świeżego panelu DEV z 96 rozmowami po cztery tury. Uruchom generację na hoście Academy ze wspólną konfiguracją dzierżaw GPU i wskaż katalog wyników na trwałym dysku.

```bash
python -m venom_module_academy.training.scripts.academy.conversation_generate \
  --panel panel.json --dataset dev.jsonl --snapshot "$snapshot" \
  --venv "$training_venv" --parent "$p13" --parent-step 145 \
  --candidate "$checkpoint" --candidate-step 21 \
  --output "$out" --max-seconds 7200
```

Generacja używa izolowanego wykonawcy Academy i własnej historii każdej rozmowy. Dla odrębnego hosta bez aktywnego API można dodać `--dedicated-runtime`. Ta opcja nadal wymaga wspólnej dzierżawy GPU. Zadbaj o te same ustawienia `RUNTIME_ADMISSION_ENABLED`, `MEMORY_ROOT` i port API co host. Po przerwaniu powtórz polecenie z tym samym katalogiem i wejściami. Wykonawca odzyska zapisane tury, a limit czasu obowiązuje dla pojedynczego wywołania. Ukończony przebieg przy ponowieniu weryfikuje pieczęcie bez generacji.

`generation-acceptance.json` zawiera tożsamości, skróty wejść i pieczęci oraz osobne liczniki dla M0, P13 i kandydata. Liczniki pokazują pokrycie, liczbę niepustych odpowiedzi i sposób zakończenia (`stop`, `length`, `error`). Status `complete` oznacza sprawdzone pokrycie generacji. Werdykt jakościowy powstaje po ocenie.

Przygotuj pakiet dla recenzenta i przelicz wypełniony formularz.

```bash
python -m venom_module_academy.training.scripts.academy.conversation_diagnostic cutoff-ceiling "$out" panel.json dev.jsonl
python -m venom_module_academy.training.scripts.academy.conversation_diagnostic prepare "$out" panel.json dev.jsonl "$package"
python -m venom_module_academy.training.scripts.academy.conversation_diagnostic score "$out" "$package" judgments.json
```

`cutoff-ceiling` sprawdza zapieczętowaną generację przed oceną treści. Gdy
ucięcia uniemożliwiają osiągnięcie progu całego panelu lub którejś grupy,
zwraca diagnostyczny `STOP`. Pozostałe wyniki wymagają oceny treści i mają
status `REVIEW`. Polecenie zapisuje wynik na standardowym wyjściu.

Recenzent otrzymuje `reviewer.json` i `judgments-template.json`. Operator zachowuje prywatną mapę aliasów. Scorer wymaga kompletu ocen i odrzuca zaliczenie odpowiedzi uciętej przez limit długości. Wynik `diagnostic_only` jest wypisywany jako osobny dowód i nie tworzy potwierdzenia dla kampanii. Kampania kwalifikuje checkpoint własną ścieżką wiązania i rejestracji.

## Porównanie rozmów Gemma NF4

[gemma_conversation_compare.py](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/gemma_conversation_compare.py) sprawdza istniejące odpowiedzi modelu `google/gemma-4-12B-it` i adapterów. Katalogi wariantów dostarcza osobny eksperymentalny ewaluator NF4 spoza repozytorium. Wbudowany [conversation_generate.py](https://github.com/mpieniak01/venom-module-academy/blob/main/venom_module_academy/training/scripts/academy/conversation_generate.py) zapisuje format 0A z `generation-acceptance.json`, którego ten skrypt nie obsługuje.

Panel to niepusta tablica JSON. Każdy obiekt ma unikalne `id` i niepustą listę `turns` z tekstami użytkownika. W każdym katalogu wariantu obowiązują trzy rodzaje plików.

- `identity.json` zawiera `arm` i `profile`. Baza ma `arm="base"`. Adapter wymaga też `archive` (SHA-256 archiwum), `train` (model, rewizja, skróty danych, kodowania i kodu, limit aktualizacji) i `adapter` (krok, odcisk i skróty plików). Profil wiąże `panel` (SHA-256 bajtów pliku), `system`, `context`, `max_new_tokens`, `seed`, `do_sample=false`, skróty `evaluator` i `worker`, `weights` (model, rewizja i skróty plików), `runtime`, `python` i `gpu`.
- `<id>.json` zawiera `id`, `identity` (odcisk obiektu z `identity.json`), `turns` i `sha256` (odcisk `turns`). Każda tura ma pole `user` zgodne z panelem, niepuste `answer` i `cutoff=false`.
- `complete.json` zawiera ten sam `identity`, liczniki `conversations` i `turns`, `diagnostic_only=true` i `sha256` tablicy obiektów z plików przypadków w kolejności panelu. Odcisk obiektu JSON to SHA-256 z `json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")`.

```bash
python -m venom_module_academy.training.scripts.academy.gemma_conversation_compare reuse-base \
  --panel panel.json --source stara-baza --expected plan/identity.json --target baza
python -m venom_module_academy.training.scripts.academy.gemma_conversation_compare blind \
  --panel panel.json --base baza --adapter kandydat --rubric rubric.md --output pakiet
python -m venom_module_academy.training.scripts.academy.gemma_conversation_compare compare \
  --panel panel.json --base baza --adapter kandydat --rubric rubric.md \
  --blind pakiet/reviewer.json --key pakiet/key.json --review oceny.json --output raport.json
```

1. `reuse-base` porównuje profil źródła z polem `profile` pliku `--expected`. Może skopiować częściową bazę. Brakujące rozmowy z `pending_generation` i końcową pieczęć uzupełnia zewnętrzny ewaluator. Zachowaj źródłowy `identity.json`, w tym historyczny skrót rubryki.
2. `blind` wymaga kompletnych wariantów o różnych nazwach katalogów i zgodnych profilach. Przy kilku adapterach powtórz `--adapter` w obu poleceniach. Bieżąca rubryka wiąże pakiet oceny. Zmiana rubryki wymaga osobnego pakietu. Recenzent otrzymuje rubrykę i `reviewer.json` w formacie `{"bundle_id":"…","cases":[...]}`. W każdym przypadku `answers` zawiera warianty w losowej kolejności, a każdy wariant listę tur z `text` i `truncated`. Operator zachowuje `manifest.json` i prywatny `key.json` o strukturze `{"salt":"…","mapping":{...}}`. Pole `bundle_id` wylicza `blind` jako odcisk manifestu (skróty panelu, rubryki i pieczęcie wariantów) oraz całego klucza z losową solą.
3. `compare` sprawdza te same warianty, panel, rubrykę, pakiet, klucz i `oceny.json`. W `oceny.json` użyj struktury `{"bundle_id":"…","grades":[{"id":"…","grades":[...]}]}`. Skopiuj `bundle_id` z `reviewer.json`. Zachowaj kolejność `cases` i kolejność `answers` w każdym przypadku. Wpis `{"pass":"10","critical":[2],"reason":"Pomyłka wykonawcy w drugiej turze."}` używa jednego bitu na turę. Bit `1` oznacza zaliczenie, a `0` niezaliczenie. Numery tur z błędami krytycznymi zaczynają się od 1. Rozstrzygnij sporne oceny przed porównaniem. Raport `diagnostic_only` nie upoważnia do aktywacji adaptera.
