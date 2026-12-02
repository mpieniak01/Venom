# Głos i możliwości multimodalne silników

Aktualizacja: 2026-12-01.

## Chat głosowy

Ekran /voice nagrywa dźwięk w przeglądarce i przesyła go przez /ws/audio.
Wybór ścieżki wynika z aktywnego silnika i możliwości wybranego modelu:

- Automatyczna trasa z pustym łańcuchem dekoderów może wybrać ollama_audio_llm_piper dla modeli Ollama deklarujących audio.
- Gdy automatyczna trasa lokalnego wejścia Ollama zwróci niepełną lub nieprawidłową transkrypcję, dostępny Whisper podejmuje próbę w tej samej turze przed wygenerowaniem odpowiedzi. Wybrany model rozmowy pozostaje aktywny. Próba dotyczy wejścia audio z syntezą Piper.
- Automatyczna trasa Full dla gemma4:12b-it-q4_K_M używa Whisper do transkrypcji, Gemmy do odpowiedzi i Pipera do syntezy. Ten konkretny model zwracał błędną treść mimo technicznego powodzenia transkrypcji Ollama.
- Modele tekstowe korzystają z whisper_llm_piper.
- Osobny silnik multi_runtime zachowuje własną ścieżkę audio.

Ollama otrzymuje pełny kontener WAV zakodowany base64 w messages[].images. Tekst użytkownika jest pusty, a instrukcja transkrypcji trafia do osobnej wiadomości systemowej. Dane to mono PCM16, 16 kHz; inne częstotliwości nagrania są przeliczane. Nie zastępuj nagrania nazwą pliku, surowym PCM ani oczekiwaną transkrypcją.

Transkrypcja Ollama trafia do wspólnego mechanizmu rozmowy i autoryzacji dostawców, tak samo jak tekst z Whisper. Piper generuje odpowiedź głosową. Obsługa wejścia audio nie oznacza generowania audio przez model ani zgody na wykonanie polecenia. Wspólna kontrola dostępu do silnika pozostaje aktywna; zajęta generacja pozwala użyć Whisper do odczytania pilnego polecenia.

Status rozróżnia deklarację z metadanych od wykonanego przetwarzania nagrania. Zapytanie tekstowe nie potwierdza obsługi audio. Metadane sesji zapisują ścieżkę, transkrypcję, odpowiedź i czasy etapów. Błąd lub cisza kończą stan oczekiwania interfejsu bez wymyślania wypowiedzi.

Jakość rozpoznawania polskiego zależy od nagrania i wag. Po aktualizacji sprawdź prawdziwe próbki; samo przyjęcie żądania przez API nie potwierdza jakości transkrypcji.

## Role modeli i pamięć

Model codzienny pozostaje lekki, aby zachować VRAM na wizję. Lokalny profil zachowuje Gemma2:2b i adapter, większą Gemma4 do zadań multimodalnych oraz chińskie alternatywy eksperymentalne. Jednocześnie pracuje jeden silnik i jedna generacja LLM.

Neutralna rola code_generation domyślnie używa qwen2.5-coder:3b. FEEDBACK_LOOP_PRIMARY_MODEL i lista FEEDBACK_LOOP_FALLBACK_MODELS pozwalają zmieniać modele bez przypinania funkcji do ich rodzin. Budżety określają FEEDBACK_LOOP_MIN_RAM_GB, FEEDBACK_LOOP_MIN_VRAM_MB i FEEDBACK_LOOP_MAX_CONTEXT. Historyczny alias OpenCodeInterpreter-Qwen2.5-7B pozostaje odczytywany dla zgodności, bez wymagania instalacji modelu 7B.

Lokalny katalog wycofuje Codestral, tagi Ollama Gemma3 oraz Qwen2.5-Coder 7B. Wagi innych silników i adaptery treningowe pozostają zachowane.

## Weryfikacja

tests/test_ollama_voice_input.py sprawdza WAV, żądania i wybór ścieżki; testy czasów sesji w interfejsie sprawdzają raportowanie etapów. Odbiór działającego stosu wymaga dodatkowo rzeczywistego nagrania przez /ws/audio, sensownej transkrypcji i odpowiedzi oraz pliku audio Piper. Prywatne nagrania i surowe dowody sesji nie trafiają do Git.

Endpoint Ollama /v1/chat/completions steruje rozumowaniem przez reasoning_effort (none wyłącza myślenie), a natywny /api/chat przez think. Nie mieszaj tych formatów żądań. Dokumentacja: https://github.com/ollama/ollama/blob/main/docs/api/openai-compatibility.mdx.

Natywne audio Ollama wymaga automatycznej trasy (VOICE_ROUTE_PROFILE=auto), profilu dekodera auto/hybrid i pustego AUDIO_DECODER_CHAIN. Profile runtime_lokalny oraz venom-agent zachowują Whisper; profil gemma4 jest przeznaczony dla osobnego demona. Jawny łańcuch i błędny kontrakt nie są nadpisywane przez metadane modelu.

## Osobowość Venoma

W pełnym Venomie ustawienia znajdują się w zakładce **Konfiguracja → Osobowość**. Studio korzysta z tych samych ustawień backendu. Zmiana stylu i reakcji na obecność wymaga restartu backendu. Preferencje języka, długości i formatu są odczytywane od następnej tury.

- AGENT_PERSONALITY_STYLE przyjmuje off, friendly albo professional. Domyślne off zachowuje dotychczasowe zachowanie.
- AGENT_PERSONALITY_LANGUAGE przyjmuje auto, pl, en albo de. Konkretna prośba o język w bieżącym pytaniu ma pierwszeństwo. Głos Ridera używa języka skonfigurowanego dla jego toru syntezy.
- AGENT_PERSONALITY_PRESENCE przyjmuje off, face albo face_and_voice. Tryby obecności wymagają włączonej kamery i lokalnego detektora osób Pi. Gest korzysta z uruchomionego renderera LCD. Głos korzysta z syntezy Venoma w ustawionym języku (auto wybiera polski) i z odtwarzacza Pi. Aktywna mowa użytkownika ma pierwszeństwo.

Czat Direct, lokalne Studio Normal i transkrypcja z dotychczasowego toru głosowego korzystają ze wspólnej reguły dla samodzielnych powitań w nowej rozmowie. Przy wcześniejszych wiadomościach, dodatkowej treści, własnym prompcie systemowym lub jawnym limicie odpowiedzi Venom używa zwykłej ścieżki. Żądania przypięte do natywnego runtime Omni oraz rozliczane przez OpenRouter zachowują własne kontrakty.

Po włączeniu zapamiętywania w **Osobowości** lokalny operator może powiedzieć w czacie „Zapamiętaj, że wolę krótkie odpowiedzi w punktach”. „Tym razem odpowiedz szczegółowo” obowiązuje przez jedną odpowiedź. Ustawienie wartości domyślnej w panelu usuwa stałą preferencję. Sformułowanie „Zapamiętaj, że przy wdrożeniach wolę krótką checklistę” tworzy wpis kontekstowy, który można usunąć przez **Graf wiedzy → Pamięć**.

Głos z transkrypcją Ridera używa zapisanych preferencji do zwykłej odpowiedzi tekstowej. Zapis z rozmowy wymaga lokalnej sesji operatora. Zmiana języka odpowiedzi nie zmienia głosu syntezatora.
