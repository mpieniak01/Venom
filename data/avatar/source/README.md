# Materiały źródłowe awatara Venom

[Instrukcja panelu Awatar](../../../docs/PL/AVATAR.md) opisuje pracę z modelami, materiałami, efektami i archiwum przeglądarki. Poniżej znajdziesz pliki potrzebne do odtworzenia modeli poza tym archiwum.

- `KMqQUO_gguSnJfG9CmgzW_model.obj` — oryginalny eksport siatki. Odwołuje się do `model.mtl`, którego nie było w przekazanych plikach.
- `csbHIv58qDctn0KQIUNuC_preview.png` — podgląd wyglądu głowy.
- `venom-avatar-kit.zip` — oryginalne archiwum prototypu 0.3 z `index.html` i dokumentacją.

Plik `data/avatar/source/venom-tripo-p2.fbx` z [materiałów projektu](https://chatgpt.com/s/t_6b203f471210819180247d362e098839) służy do odtworzenia modelu. Pozostaje poza katalogiem publicznym frontendu.

Jedynym wbudowanym modelem jest **Tripo 2** (`web-next/public/avatar/venom-tripo-p2-open-mouth.glb`). W spoczynku ma zamknięte usta i otwarte oczy. Generator prowadzi końce rozcięcia wzdłuż unoszącej się linii warg. Aby odtworzyć GLB z oryginalnego FBX, uruchom `node data/avatar/source/create-open-mouth.mjs` z katalogu głównego repozytorium po zainstalowaniu zależności frontendu.

## Powrót do stanu sprzed eksperymentu

W panelu **Awatar → Biblioteka modeli → Archiwum modeli** można przywrócić model z oryginalnym materiałem lub jeden zapisany stan dla danego modelu. Zapis obejmuje nazwę, karnację, własną teksturę, nakładkę, jej siłę i przypisany efekt wraz z punktem źródłowym. Najpierw zapisz zmodyfikowany efekt. Zmiana modelu i przywracanie zerują mimikę. Przywracanie Tripo 2 w panelu korzysta z bieżącego GLB.

Przy pierwszym otwarciu biblioteki w wersji 8 poprzednie ustawienia istniejących modeli trafiają do zapisu. Nowe importy zachowują oryginalny plik. Przed eksperymentem wybierz „Zapisz stan modelu”. Usunięcie z listy modeli pozostawia plik i zapis w archiwum. Trwałe usunięcie importu z archiwum wymaga potwierdzenia. Dane przeglądarki są lokalne dla profilu i adresu aplikacji. Ich wyczyszczenie usuwa również zapisy.

Niezależne kopie poniższych źródeł są poza katalogiem publicznym. Po utracie biblioteki zaimportuj je przez „Dodaj modele”, zachowując nazwy plików. Nie nadpisuj źródeł wersjami roboczymi.

| Model | Plik | Przód |
|---|---|---|
| Tripo 2 przed obróbką | `venom-tripo-p2.fbx` | +X |
| Tripo 2 z poprzednim uchyleniem ust | `tripo-2-rest-gap.glb` | +X (ustaw ręcznie po imporcie) |
| Mira | `wsPFyoAjIRq-bKeV3-TQq_model.fbx` | +X |
| Vega | `adybemkpPAqaw-QPMMZkV_model.fbx` | +X |
| Tutenchamon z osadzonymi teksturami | `COi-dxl7ccOKYhCDBLQDr_model.fbx` | +X |
| Tripo OBJ | `KMqQUO_gguSnJfG9CmgzW_model.obj` | +Z |

Mira, Vega, Tutenchamon, Tripo OBJ i oryginalny Tripo P2 FBX otrzymują ruch powiek i ust podczas wczytywania. Panel rozpoznaje siatkę po liczbie wierzchołków i proporcjach. Pliki źródłowe pozostają bez zmian. Wartość 0% otwarcia ust zachowuje pierwotny styk warg. Profile w `web-next/components/avatar/avatar-face-fit.ts` zawierają pomiary oczu i wysokość styku warg w 11 punktach od lewego do prawego kącika. Nowy eksport o innej geometrii wymaga własnych pomiarów lub wbudowanych kanałów mimiki.

Sprawdź integralność kopii poleceniem `sha256sum -c SHA256SUMS` w katalogu `data/avatar/source`.
