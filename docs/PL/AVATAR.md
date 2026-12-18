# Awatar Venoma

[English](../AVATAR.md) · [Uruchomienie panelu](DASHBOARD_GUIDE.md) · [Pliki źródłowe modeli](../../data/avatar/source/README.md)

W bocznym menu Venoma wybierz **Awatar** pod pozycją **Głos** lub otwórz `/avatar` pod adresem działającego panelu. Możesz tu obracać model 3D, testować mimikę, nakładać efekty i porównywać warianty. Podgląd wymaga WebGL.

**Przed eksperymentem** otwórz **Biblioteka modeli → Archiwum modeli** i wybierz **Zapisz stan modelu** dla wybranego modelu. Dostępny jest jeden zapis na model. Biblioteka i archiwum są lokalne dla profilu przeglądarki oraz adresu aplikacji. Zachowaj też pliki źródłowe poza przeglądarką.

## Pierwsza próba na Tutenchamonie

1. Wybierz **Tutenchamon**. Jeśli widzisz tylko **Tripo 2**, użyj **Dodaj modele** i wskaż `COi-dxl7ccOKYhCDBLQDr_model.fbx` z katalogu `data/avatar/source/`.
2. W sekcji **Materiał** wybierz **Oryginalny** i **Efekt → Bez efektu**. Sprawdź złoto i barwne detale maski. Przeciągnij, aby obejrzeć profil. **Resetuj kamerę** przywraca kadr.
3. Wybierz tryb **Nakładka**, a w polu **Efekt** wybierz **Błękitny hologram**. Zacznij od **35%** siły, by zachować widoczność tekstury. Domyślna siła nakładki wynosi 75%.
4. Wybierz **Ustaw punkt źródłowy**, kliknij policzek i użyj **Zapisz punkt dla modelu**. Przeciągnięcie obraca model. **Zakończ wybór punktu** wyłącza wybieranie.
5. Zmień poświatę i tempo impulsów. W **Bibliotece efektów** wpisz np. „Hologram delikatny” i wybierz **Zapisz jako nowy efekt**. Porównaj go z wyjściowym hologramem w trybie A/B.
6. Aby wrócić do wyglądu sprzed próby, zamknij porównanie i wybierz **Przywróć zapis** w archiwum. Zachowaj wcześniejszy zapis do końca próby.

## Modele i mimika

W nowej bibliotece jest jeden wbudowany model, **Tripo 2**. Pozostałe modele dodajesz z plików. **Dodaj modele** przyjmuje wiele niepustych plików FBX, GLB, glTF i OBJ, do **32 MiB na plik**. Każdy model musi zawierać własne zasoby. Panel nie dobiera osobnych plików MTL, BIN ani obrazów. Import zapisuje plik, a poprawność geometrii sprawdzisz po otwarciu podglądu.

| Model | Jak go rozpoznać | Przód |
| --- | --- | --- |
| Tripo 2 | Wbudowany GLB z rozdzielonymi wargami | +X |
| Mira | `wsPFyoAjIRq-bKeV3-TQq_model.fbx` | +X |
| Vega | `adybemkpPAqaw-QPMMZkV_model.fbx` | +X |
| Tutenchamon | `COi-dxl7ccOKYhCDBLQDr_model.fbx` z teksturami | +X |
| Tripo przed obróbką | `venom-tripo-p2.fbx` | +X |
| Tripo OBJ | `KMqQUO_gguSnJfG9CmgzW_model.obj` bez źródłowego MTL | +Z |

Zachowaj nazwy eksportów FBX przy imporcie. Panel na ich podstawie nadaje nazwy Mira, Vega i Tutenchamon oraz wybiera oryginalny materiał maski. Nazwę importu możesz później zmienić w bibliotece (do 64 znaków). Domyślny przód dla pozostałych importów poza FBX to +Z. Jeśli twarz jest obrócona, zmień **Kierunek przodu modelu**.

**Spoczynek** oznacza zamknięte usta i otwarte oczy dla przygotowanych modeli. Zmiana lub przywrócenie modelu kończy próbę mowy i porównanie, zeruje mimikę oraz przywraca domyślną oś przodu. Przed przełączeniem zapisz zmiany efektu.

| Suwak | 0% | 100% |
| --- | --- | --- |
| Otwarcie ust | Wargi stykają się | Maksymalne otwarcie |
| Zamknięcie powiek | Oczy otwarte | Oczy zamknięte |

Ręczne ustawienie suwaka, także na 0%, ma pierwszeństwo przed animacją tego kanału. Zmiana stanu zachowuje ustawienie. **Tryb automatyczny** oddaje sterowanie oboma kanałami. **Próba mowy z Piperem** odtwarza polską próbkę z lokalnego Pipera. Żuchwa porusza się zgodnie z czasem trwania fonemów. W sekcji **Porównanie ruchu ust** możesz porównać ten ruch z animacją rytmiczną na tym samym nagraniu. W spoczynku i stanie **Offline** automatyczne mruganie ustaje. Ustawienie systemowe ograniczające ruch wyłącza automatyczną mimikę i ruch impulsów.

## HumanForge jako eksperymentalne źródło twarzy

HumanForge testujemy jako dodatkowy sposób tworzenia naturalnych twarzy z gotową mimiką. W **Awatar → Kreator twarzy** ustaw rysy, karnację, oczy i włosy na podglądzie 3D. Sprawdź ruch ust i powiek, nadaj nazwę i wybierz **Zapisz w bibliotece**. Przeglądarka tworzy GLB z osadzonymi teksturami i mimiką, a Studio otwiera model z oryginalnym materiałem. Model startuje z zamkniętymi ustami i otwartymi oczami. W bibliotece Studio oddziela modele HumanForge od pozostałych.

Przełącznik **Efekty wizualne** w podglądzie Studio tymczasowo ukrywa efekty. Ponowne włączenie przywraca poprzedni wygląd.

## Awatar w rozmowach

W **Awatar → Studio → Podgląd 3D awatara** wybierz **Zapisz do rozmów**, aby opublikować na serwerze Venoma aktualny model, jego orientację, materiał, wygląd oczu i ust oraz konfigurację i widoczność efektów. Klasyczny czat, Chat 2.0 i Orb używają opublikowanego profilu w przeglądarkach i na telefonach połączonych z tą samą instancją Venoma. Przed pierwszym zapisem w rozmowach pojawia się Tripo 2.

Studio przy otwarciu wczytuje profil rozmów wraz z modelem, teksturami, kątami i względną odległością kamery oraz ustawieniami suwaków. Przed zapisem możesz zmienić zbliżenie kółkiem myszy. Odświeżanie profilu w tle pozostawia bieżące eksperymenty bez zmian. Przy braku profilu Studio korzysta z lokalnej biblioteki.

Zmiany w podglądzie Studio możesz sprawdzić przed zapisaniem. **Resetuj kamerę** przywraca domyślny kadr i zachowuje zmiany wyglądu. Ponowne otwarcie Studio wczytuje zapisany profil. Zapis do rozmów obejmuje też spoczynkowe ustawienia ust i powiek. W rozmowie mimiką steruje stan czatu i odtwarzany dźwięk.

Dostępność awatara ustaw osobno dla każdego ekranu w pliku środowiska frontendu, np. `.env.dev` dla lokalnego stosu Venoma.

```dotenv
NEXT_PUBLIC_CHAT_AVATAR_ENABLED=true
NEXT_PUBLIC_CHAT2_AVATAR_ENABLED=true
NEXT_PUBLIC_ORB_AVATAR_ENABLED=false
```

Domyślnie wszystkie trzy flagi są włączone. `CHAT` obejmuje klasyczny czat i kokpit, `CHAT2` dotyczy Chat 2.0, a `ORB` ekranu Głos. `false` odpina scenę 3D od wybranego ekranu. Po zmianie zrestartuj frontend deweloperski lub przebuduj frontend produkcyjny. Studio i zapisany profil pozostają dostępne.

Awatar domyślnie otwiera się w pływającym oknie. Przeciągnij je za pasek z nazwą modelu. Położenie pozostaje zapisane w bieżącej karcie przeglądarki. Strzałka zwija podgląd, a krzyżyk ukrywa okno. Na komputerze ekran Głos otwiera awatara pod nawigacją w bocznym menu, jeśli jest tam dość miejsca. Po zamknięciu wybierz **Pokaż awatara** nad **Konfiguracją**, a na wąskim ekranie w górnym pasku. W klasycznym czacie i kokpicie przełącznik jest w tych samych miejscach. W trybie pełnoekranowym znajdziesz go w nagłówku czatu. W Chat 2.0 użyj przycisku **Awatar** w nagłówku lub ikony twarzy obok historii na telefonie. Na szerokim ekranie możesz też przypiąć awatara obok rozmowy.

### Wydajność okna rozmowy

Awatar w rozmowie renderuje 8 klatek/s w spoczynku i 4 po 15 sekundach bezczynności. Podczas mrugnięcia tempo chwilowo rośnie do 24 klatek/s, a przy poruszaniu kamerą do 30. Pozostałe wartości bazowe to 12 klatek/s w trybie offline, 15 podczas myślenia, pracy roju i błędu, 20 podczas słuchania i 30 podczas mówienia. Zmiana stanu omija limit pierwszej klatki. Ukryta karta pomija renderowanie. Zwinięcie lub zamknięcie okna zwalnia scenę 3D.

Okno rozmowy ogranicza skalę pikseli do 1,25, wykorzystuje 12 000 próbek dla efektów cząsteczkowych i upraszcza poświatę. Studio na stronie `/avatar` zachowuje skalę do 1,75, 18 000 próbek i pełną poświatę. Studio dostosowuje liczbę klatek do animacji i wstrzymuje renderowanie nieruchomego podglądu. Oba widoki korzystają z tej samej geometrii i mimiki.

### Wcześniejsza próba z osobnym generatorem

Pierwsze próby korzystały z osobnego generatora. Modele z tych prób dodano lokalnie w jednym profilu przeglądarki. Po otwarciu nowej biblioteki można zaimportować je z zachowanych plików.

1. Próby wykonano na [HumanForge 0.9.0, rewizja b629cbc](https://github.com/abdulrehman043/humanforge/tree/b629cbc9106f0565c909c4fa15cd91e5c98b38cf). W lokalnej kopii HumanForge zainstaluj zależności przez `npm ci` i uruchom demo przeglądarkowe przez `npm run demo`. Eksperyment korzystał z lokalnej strony `demo/venom-export.html` i skryptu `demo/venom-export.ts` w kopii roboczej HumanForge.
2. Ustaw wygląd postaci przez parametry HumanForge i przygotuj tekstury 1K. Wspólny skrypt eksperymentu przycina popiersie na płaszczyźnie między kośćmi szyi i głowy, interpoluje dane siatki na krawędzi i zachowuje miękką alfę włosów. Eksport `exportHumanGLB` osadza materiały i tekstury. Lokalna wersja eksportu pomija kwantyzację wierzchołków i zachowuje kanały `jawOpen`, `eyeBlinkLeft` i `eyeBlinkRight`.
3. W **Awatar → Biblioteka modeli → Dodaj modele** wskaż plik GLB. Zostaw kierunek przodu **+Z**, wybierz materiał **Oryginalny** i ustaw **Efekt → Bez efektu**, aby ocenić wygląd bazowy. Zachowaj GLB i ustawienia generatora poza przeglądarką, aby ponowić import lub eksport.
4. W **Mimice eksperymentalnej** zacznij w stanie **Spoczynek**. Przesuń osobno każdy suwak z 0% na 100% i z powrotem. Następnie wybierz nakładki w **Ustawienia efektu → Efekt** z domyślnym źródłem. Sprawdź położenie detali wokół oczu i warg oraz reakcję mimiki przy włączonym efekcie.

| Model w próbie | Plik |
| --- | --- |
| HumanForge – Naturalna twarz | `HumanForge - Naturalna twarz v3.glb` |
| HumanForge – Lena | `HumanForge - Lena.glb` |
| HumanForge – Marek | `HumanForge - Marek.glb` |

### Wynik próby

- **Mimika.** Na wszystkich trzech modelach działało otwieranie ust i domykanie obu powiek. Lena i Marek korzystają ze wspólnego procesu eksportu bez indywidualnych profili mimiki w Venomie.
- **Nakładki powierzchniowe.** Na Lenie i Marku sprawdzono wszystkie osiem efektów na oryginalnym materiale. Impulsy poziomy i pionowy, Srebrny pył i Zaćmienie wyglądały poprawnie bez kalibracji. Sprawdzono jednoczesne działanie obu suwaków ze Srebrnym pyłem.
- **Nakładki dopasowane do rysów.** Cybernetyczna maska, Błękitny hologram, Szafirowa siatka i Supernowa wyświetlały się na obu modelach. Obszary świetlne wypadały za wysoko względem oczu, a linie Błękitnego hologramu miejscami rozmijały się z konturem warg. Dopasowanie tych efektów pozostaje otwarte.

## Materiały i efekty

W **Materiale** wybierz bazę twarzy. **Neuronalny** może działać samodzielnie jako metaliczna powierzchnia. **Dodaj teksturę** obsługuje PNG, JPEG i WebP do **12 MiB** i **4096 × 4096 px**.

W **Ustawieniach efektu** wybierz efekt z biblioteki i ustaw **Tryb efektu**.

- **Nakładka** zachowuje materiał, kadr, oczy i usta. Suwak siły reguluje widoczność detali. Przy 0% widzisz samą bazę, również w porównaniu A/B.
- **Pełna stylizacja** pozwala efektowi zmienić wygląd całej twarzy i kadr. Wyłącz **Efekty wizualne**, aby zobaczyć wybrany materiał.
- **Bez efektu** zachowuje przypisanie do modelu. Kolor efektu można ustawić ręcznie lub przywrócić przyciskiem **Automatyczny**.

Starsze profile bez pola `appearance.effectMode` zachowują poprzedni sposób renderowania. Wybór nowego materiału w takim profilu włącza niezależny tryb nakładki w podglądzie i zachowuje stan włączenia efektu. Aby przenieść wynik do czatu, wybierz **Zapisz do rozmów**.

**Perła** i **Miedź** to materiały całej twarzy. W sekcji **Karnacja** wybierz **Marmur**, **Malachit** lub własną teksturę. Rozwiń sekcje po prawej, aby przejść do ustawień materiału, mimiki i efektów.

**Naturalna** korzysta z wybranej karnacji i dodaje subtelne detale skóry. Zmiana karnacji zachowuje stan efektu. Ustawienia oczu i ust w trybie naturalnym są zapisywane osobno dla każdego modelu i wracają po ponownym wybraniu tego trybu.

W sekcji **Wygląd oczu i ust** wybierz osobno dla **Tęczówek** i **Warg** tryb **Bez zmian**, **Kolor** albo **Tekstura**. Ustaw intensywność, aby dopasować wygląd do materiału modelu. Po zmianie trybu panel pamięta poprzedni kolor i wgrany obraz. Tęczówki korzystają z jednego obrazu dla obu oczu. Dla importu bez rozpoznanego obszaru panel wyłączy jego ustawienia.

W sekcji **Tęczówki → Tekstura** wybierz jedną z dziewięciu [tekstur MakeHuman](../../web-next/public/avatar/irises/README.md). Każdy model pamięta własny wybór. Aby wrócić do wgranej tekstury, kliknij nazwę pliku pod galerią.

W sekcji **Wargi → Tekstura** wybierz **Naturalny róż**, **Brzoskwinia** lub **Ciepły brąz** z [wbudowanej biblioteki tekstur ust](../../web-next/public/avatar/lips/README.md) albo wgraj własny obraz.

Na modelach z rozpoznanym konturem powiek ustaw **Białka oczu** osobno dla każdego modelu. **Auto** zachowuje dotychczasowe rozjaśnianie przy własnej karnacji i aktywnych tęczówkach. **Białe** rozjaśnia białka niezależnie od tęczówki. **Brak** wyłącza nakładkę i odsłania materiał bazowy, który może już mieć białe oczy.

| Efekt w nowej bibliotece | Co widać w podglądzie |
| --- | --- |
| Impuls poziomy / Impuls pionowy | Dwa kierunki fali z różną gradacją |
| Srebrny pył | Drobne refleksy i większe połyskujące ziarna |
| Zaćmienie | Podświetlony kontur profilu i drobiny w cieniu |
| Cybernetyczna maska | Ścieżki na policzkach i asymetryczne światło oczu |
| Szafirowa siatka | Rzędy niebieskich punktów wzdłuż krzywizn twarzy |
| Supernowa | Jasne tęczówki i skupisko niebieskich iskier |
| Błękitny hologram | Półprzezroczysta siatka i świetlne linie skroni, policzków i brody |

### Co i kiedy zapisać

| Zakres | Sposób zapisu |
| --- | --- |
| Materiał, kolor, tekstura, tryb efektu, włączenie i siła nakładki | **Zapisz wygląd modelu** |
| Tryb, kolor, tekstura i intensywność tęczówek oraz warg | **Zapisz wygląd modelu**. **Przywróć oryginał** czyści ustawienia obu obszarów, również w wariancie Naturalna. Aby je odzyskać, przywróć wcześniej zapisany stan modelu |
| Kolor efektu, kierunek i gradacja impulsu, gęstość drobinek, poświata, tempo | **Zapisz jako nowy efekt** tworzy wspólny wariant pod nazwą do 70 znaków i przypisuje go do bieżącego modelu |
| Punkt źródłowy | **Zapisz punkt dla modelu** zapisuje punkt dla pary model–efekt. Zapis nowego efektu również przenosi punkt na ten wariant dla bieżącego modelu |
| Wygląd przed eksperymentem | **Zapisz stan modelu** zachowuje nazwę, wygląd i jeden bieżący efekt wraz z punktem |
| Poza, obrót, kadr, oś przodu i niezapisane zmiany efektu | **Zapisz do rozmów** publikuje obrót, oś przodu, ustawienia ust i powiek oraz efekt |

Aby przesunąć źródło, włącz efekt, wyjdź z porównania i wybierz stan inny niż **Offline**. Punkt steruje częścią efektu zależną od źródła. Przykładowo w **Supernowej** przesuwa skupisko iskier, a tęczówki pozostają na oczach. Aby usunąć własny punkt, wybierz **Przywróć domyślne źródło**, a następnie **Zapisz punkt dla modelu**.

**Porównaj efekty A/B** wymaga dwóch różnych zapisanych efektów. Podgląd startuje z zatrzymaną animacją. Przełączaj **Pokaż A** i **Pokaż B** na tym samym modelu, materiale i przy tej samej sile nakładki. Opcjonalnie wybierz **Odtwarzaj animacje**. **Przypisz A do modelu** lub **Przypisz B do modelu** stosuje widoczny wariant. **Zamknij porównanie** zachowuje wcześniejsze przypisanie.

**Usunięcie efektu** usuwa jego przypisania i punkty na wszystkich modelach w tej bibliotece. Panel wybiera impuls poziomy lub pierwszy dostępny efekt. Przy pustej bibliotece pozostaje materiał bazowy. Starsze profile neuronalne zachowują zastępczy materiał z gliny.

## Archiwum i odzyskiwanie

W **Bibliotece modeli → Archiwum modeli** zapis jest dostępny po zakończeniu A/B i zapisaniu zmian efektu lub wybraniu gotowego wariantu. Kolejny zapis wymaga potwierdzenia zastąpienia poprzedniego. Przy aktualizacji wcześniejszej biblioteki do wersji 8 panel zachowuje zastane ustawienia modeli jako pierwszy zapis. Dla nowych modeli wykonaj go samodzielnie.

| Operacja | Skutek |
| --- | --- |
| Przywróć zapis | Odtwarza zapisaną konfigurację modelu. Jeśli brakuje zapisanego efektu, przywraca też ten efekt do biblioteki |
| Przywróć oryginał | Przywraca nazwę źródłową i oryginalny materiał, usuwa jawne przypisanie efektu. Dla Tripo 2 wczytuje bieżący GLB aplikacji |
| Usuń z biblioteki | Usuwa wpis aktywny, przypisanie i punkty modelu. Plik i wcześniejszy zapis zostają w archiwum. Bieżące ustawienia nie zapisują się przy usuwaniu |
| Usuń trwale | Po potwierdzeniu usuwa z przeglądarki plik i zapis importu wycofanego z biblioteki. Opcja niedostępna dla wbudowanego Tripo 2 |

**Wyczyszczenie danych witryny usuwa również archiwum.** Sprawdź profil, protokół, host i port przed ponownym importem. Adresy `localhost` i `127.0.0.1` mają osobne biblioteki. Po utracie danych możesz ponownie zaimportować [zachowane źródła](../../data/avatar/source/README.md). Same pliki nie zawierają ustawień z przeglądarki. Nowe importy wymagają osobnej kopii na dysku.

Historyczny `tripo-2-rest-gap.glb` z uchylonymi ustami można zaimportować osobno i ręcznie ustawić +X. Aby odtworzyć aktualny Tripo 2 ze źródłowego FBX, po instalacji zależności frontendu uruchom `node data/avatar/source/create-open-mouth.mjs` z katalogu głównego repozytorium. **Generator nadpisuje** `web-next/public/avatar/venom-tripo-p2-open-mouth.glb`. Zachowaj kopię roboczą przed uruchomieniem.

## Diagnostyka

| Objaw | Co sprawdzić |
| --- | --- |
| Brak modelu w podglądzie | Wyjdź ze stanu Offline, zresetuj widok i sprawdź obsługę WebGL oraz geometrię pliku |
| Brak barw maski | Ustaw Oryginalny i Bez efektu. Sprawdź, czy FBX zawiera tekstury |
| Usta lub oczy nie reagują | Sprawdź suwaki ręcznie, potem włącz Tryb automatyczny. Nowy eksport może wymagać kanałów mimiki albo własnego profilu |
| Zapis niedostępny | Zakończ A/B, zapisz punkt i wariant lub ponownie wybierz efekt. Sprawdź komunikat o zapisie wyglądu i wolne miejsce w przeglądarce |
| Biblioteka się nie otwiera | Sprawdź dostęp do IndexedDB. Przy aktualizacji zamknij pozostałe karty panelu i odśwież stronę |

## Informacje dla programistów

[Komponenty awatara](../../web-next/components/avatar/) obsługują podgląd po stronie przeglądarki. `AvatarStudio` łączy biblioteki i stan, `AvatarStage` uruchamia scenę Three.js, `avatar-model.ts` ładuje i normalizuje siatki, a `avatar-scene.ts` steruje materiałami, animacją i efektami. Chat 2.0 i Orb używają wspólnego komponentu `ConversationAvatar` z profilem publikowanym przez `/api/v1/avatar/profile`. Ruch ust w rozmowie wynika z poziomu aktualnie odtwarzanego dźwięku. Osobna próba w Studio obsługuje czasy fonemów Pipera.

### Synchronizacja ust po polsku

W próbie mowy w Studio można porównać animację rytmiczną z lokalnym Piperem, który ustawia otwarcie żuchwy według czasów fonemów zsynchronizowanych z odtwarzanym dźwiękiem. Wybierz Tripo 2, wykonaj próbę w obu trybach, potem powtórz ją na twarzy HumanForge.

Backend szuka głosu w `models/avatar-piper/pl_PL-gosia-medium.onnx`. Inny przygotowany polski głos można wskazać przez `AVATAR_PIPER_MODEL_PATH`. Plik ONNX i jego plik konfiguracji `.onnx.json` muszą leżeć obok siebie. Poniższe polecenia uruchom z katalogu głównego repozytorium po skonfigurowaniu środowiska Pythona z Piperem 1.8. Przygotowanie modelu używa pakietu ONNX w katalogu tymczasowym. Gotowy głos działa bez tego pakietu. [Karta polskiego głosu Gosia](https://huggingface.co/rhasspy/piper-voices/blob/58a8b9408e89ae616f72cdef2df05ebce43aa58d/pl/pl_PL/gosia/medium/MODEL_CARD) · [Przygotowanie głosu w Piperze](https://github.com/OHF-Voice/piper1-gpl/blob/v1.8.0/docs/ALIGNMENTS.md)

```bash
voice_dir=models/avatar-piper
voice=pl_PL-gosia-medium
source_url=https://huggingface.co/rhasspy/piper-voices/resolve/58a8b9408e89ae616f72cdef2df05ebce43aa58d/pl/pl_PL/gosia/medium
patch_dir=$(mktemp -d)
mkdir -p "$voice_dir"
curl -fLSs "$source_url/$voice.onnx" -o "$patch_dir/$voice.onnx"
curl -fLSs "$source_url/$voice.onnx.json" -o "$voice_dir/$voice.onnx.json"
.venv/bin/python -m pip install --target "$patch_dir/python" 'onnx==1.23.2'
PYTHONPATH="$patch_dir/python" .venv/bin/python -m piper.patch_voice_with_alignment \
  "$patch_dir/$voice.onnx" --output "$voice_dir/$voice.onnx"
```

### Sterowanie z tej samej strony

Gdy `AvatarStudio` jest zamontowany, można wywołać metodę lub wysłać zdarzenie na `window`. Poniższe polecenia kolejno ustawiają stan mówienia i przywracają spoczynek. Wykonaj je osobno.

```js
window.venomAvatar?.update({ state: "SPEAKING", jaw: null, blink: null })
```

```js
window.dispatchEvent(new CustomEvent("venom:avatar", {
  detail: { state: "IDLE", jaw: null, blink: null }
}))
```

Stany to `IDLE`, `LISTENING`, `THINKING`, `SPEAKING`, `SWARM`, `ERROR` i `OFFLINE`. Pola `jaw` i `blink` przyjmują liczby w skali 0–1, np. `jaw: 0.5` odpowiada 50%. Liczby skończone są ograniczane do tego zakresu. `null` włącza automatykę danego kanału. Pominięte i niepoprawne wartości zachowują poprzedni stan. Po ustawieniu samego `SPEAKING` żuchwa w trybie automatycznym pozostaje zamknięta i nie słychać dźwięku. Odtwórz próbkę Pipera, aby zsynchronizować ruch ust z mową. Ruch rytmiczny jest dostępny w porównaniu ruchu ust.

### Dane i rozszerzanie

- [Warstwa zapisu](../../web-next/lib/avatar/model-library.ts) używa IndexedDB `venom-avatar-library` w wersji 9. `models` przechowuje aktywne wpisy, `files` oryginalne pliki importów, `model-archive` oryginały i zapisy, `effects` warianty, `effect-assignments` przypisania, a `effect-origins` punkty dla par model–efekt. `localStorage` przechowuje klucz `venom:avatar:active-model`. Identyfikator `tripo-p2-open-mouth` zachowuje zgodność ze starszymi zapisami.
- **Nowy model** najlepiej wyeksportować z kanałami `jawOpen` lub `mouthOpen` oraz `eyeBlink` albo osobnymi kanałami mrugania lewej i prawej powieki. `avatar-face-fit.ts` rozpoznaje zmierzone modele po liczbie wierzchołków i proporcjach. Przy nowej geometrii sprawdź oś przodu, położenie oczu, brody i linię styku warg w 11 punktach. `avatar-face-rig.ts` rozdziela wargi i dodaje ruch powiek podczas wczytywania zgodnych siatek bez własnej mimiki. W Tripo 2 koryguje też domknięcie powiek przy wczytywaniu.
- **Dopasowanie koloru i tekstury** wymaga pomiaru na siatce w spoczynku. Dla każdego oka zapisz wewnętrzne brzegi obu powiek w 21 przekrojach co ćwierć promienia tęczówki. Gdy włączysz kolor lub teksturę tęczówek przy własnej karnacji, widoczna część białka oka otrzyma neutralny odcień. W trybie **Auto** oryginalny materiał zachowuje własną barwę białka. Tryb **Białe** rozjaśnia je również na oryginalnym materiale. Zewnętrzną granicę czerwieni obu warg zapisz w 21 przekrojach od kącika do kącika. Sprawdź widoczność tęczówki i kontur warg przy 0%, 50% i 100% ruchu. Przy pełnej intensywności warg przez pigment nadal prześwituje materiał modelu.
- **Otwieranie ust** uwzględnia krzywiznę styku warg. Zależnie od modelu wargi pozostają złączone na ostatnich 9–18% odcinka od środka do kącika. Podczas wczytywania Tripo 2 ta sama korekta obejmuje skórę i wnętrze ust. Sprawdź kąciki przy 0%, 15%, 50% i 100% otwarcia.
- **Szerokość ust Tripo 2** po wczytaniu wynosi około 85% rozstawu źrenic. Aplikacja przesuwa kąciki do środka po przypisaniu kolorów i tekstur do wierzchołków. Zachowuje kształt środka warg w spoczynku i pliki źródłowe. Podgląd zmniejsza pionowy ruch skóry i wyściółki oraz stopniowo zwęża szczelinę przy kącikach. Ponowne wygenerowanie GLB z FBX nie wymaga ręcznego zwężania ust.
- **Nowy efekt** zarejestruj w [effect-presets.ts](../../web-next/lib/avatar/effect-presets.ts). Przy nowym typie powierzchni dodaj shader `*-surface.ts`, podłącz go w `avatar-scene.ts` i w razie potrzeby w `avatar-sparks.ts`. Uwzględnij punkt źródłowy, nakładkę, profil twarzy i mruganie. Dodaj etykietę w `avatar-effects.tsx` i [tłumaczenia PL, EN, DE](../../web-next/lib/i18n/locales/avatar/). Aby dostarczyć efekt istniejącym bibliotekom, dodaj migrację IndexedDB w kolejnej wersji, zachowując decyzje użytkownika o usunięciu innych efektów.
- **Punkt źródłowy** wyznacza `avatar-source-picking.ts` przez przecięcie promienia z siatką. Pozycja jest zapisana w układzie modelu w spoczynku. Gdy dostępne są indeksy trójkąta i współrzędne barycentryczne, znacznik podąża za deformacją.

### Kontrola po zmianach

Z katalogu głównego repozytorium uruchom kontrolę źródeł i testy komponentów.

```bash
(cd data/avatar/source && sha256sum -c SHA256SUMS)
(cd web-next && node --import tsx --test tests/avatar-state.test.ts tests/avatar-source-picking.test.ts)
```

W panelu sprawdź przód i profil przy 0%, 50% i 100% obu suwaków. Obejrzyj kąciki ust, kontur powiek i położenie świateł na oczach. Zapisz punkt i stan, zmień wygląd, odśwież stronę i przywróć zapis. Sprawdź też A/B oraz usunięcie i przywrócenie testowego importu.
