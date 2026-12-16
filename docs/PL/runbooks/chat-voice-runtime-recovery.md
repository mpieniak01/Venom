# Czat i voice: admission oraz środowisko CUDA

## Start GPU

API uruchamiane przez `scripts/dev/start_stack.sh` korzysta z wrappera
`scripts/llm/with_gpu_libraries.py`. Wrapper przed startem procesu dodaje biblioteki
`nvidia/*/lib` z venv wybranego interpretera oraz sterownik WSL do ścieżki loadera.
Nie importuje Torch, nie instaluje pakietów i nie zmienia globalnego środowiska.
Obejmuje to układ CUDA 13 `nvidia/cu13/lib`.

Whisper/CTranslate2 może równolegle wymagać ABI cuBLAS 12. Przypięty dodatek
`requirements-voice-cuda.txt` dostarcza tę bibliotekę do istniejącego venv GPU.
Ustawienie `AUDIO_DEVICE=cuda` wybiera GPU dla STT. Biblioteki cuBLAS 12 i 13
mają osobne nazwy SONAME i pozostają dostępne przez ten sam wrapper.

Dla syntezy GPU ustaw `TTS_USE_CUDA=true`. Załadowany głos musi mieć
`CUDAExecutionProvider`; niepowodzenie nie może być przedstawione jako poprawna
synteza ciszy. Wybór jest zachowany przy przełączaniu modelu TTS. Status audio
udostępnia `tts_device`, `tts_execution_providers` i `tts_error_code`.
`tts_dependency_unavailable` oznacza także błąd biblioteki natywnej, np. CUDA,
nie tylko brak samego pakietu Piper. Nie zastępuj lokalnej instalacji GPU CPU
w celu usunięcia błędu loadera.

## Kolejka i automatyczne odzyskiwanie

Przy `RUNTIME_ADMISSION_ENABLED=true` sprawdź `GET /api/v1/system/models/resources`.
Pole `runtime_queue` pokazuje bieżącą pracę, czas trwania, liczbę oczekujących
i przekroczenia czasu. Pole `runtime` opisuje trwałe operacje i wyłącznego
właściciela. Samo czekanie w kolejce nie tworzy trwałego wpisu.

Czat, głos, agenci, benchmarki i zmiany silnika dzielą kolejkę FIFO. Mieści
32 oczekujących przez maksymalnie 60 s. Limit zewnętrznej asynchronicznej
generacji wynosi 300 s. Zmiana modelu podczas oczekiwania wymaga ponownego
wysłania pytania. Proces treningowy Academy może czekać do 30 s przed próbą
uzyskania wyłączności. Aktywnego treningu nie wolno przerwać w celu obsługi czatu.

Po restarcie i podczas pracy API nadzorca sprawdza przerwane generacje hosta.
Dla rozpoznanej lokalnej Ollamy sprawdza wyładowanie modeli i brak procesu
runnera. Dla vLLM i multi_runtime wymaga zatrzymanego serwera i braku procesu
roboczego. Nie uruchamia ponownie treningu ani przerwanych pytań.
`runtime_recovery` pokazuje m.in. `exclusive_owner`, `busy`, `worker_not_idle`,
`recovered` i `idle`. Przy `unknown_target`, `manual_verification_required`
lub powtarzającym się `verification_failed` ustal konkretny proces i adres
silnika. Nie usuwaj blokady na podstawie czasu oczekiwania.

## HTTP 409 i ręczne odzyskiwanie poza API

`runtime_busy` może oznaczać trwałą kwarantannę po niepewnym zakończeniu pracy.
Odczytaj snapshot admission, proces właściciela oraz ledger w trybie read-only.
Nie usuwaj wpisów SQL ani pliku bazy na podstawie samego wieku/PID.

Dla osieroconej operacji hosta wymagane są wszystkie dowody:

1. API zostało kontrolowanie zatrzymane, a poprzedni proces już nie działa.
2. Ledger nie zawiera lease eksperymentu ani nowej/obcej operacji. Zapisana
   tożsamość konkretnej operacji jest porównana ponownie pod blokadą hosta.
3. Backend obsługujący operację jest bezczynny: dla Ollama `/api/ps` zwraca
   pustą listę i nie działa runner. Pozostałe generacyjne workery są zatrzymane.
   Samo rozłączenie klienta, `empty_cache()` lub brak PID API nie wystarcza.
4. Zaufany callback ponownie sprawdza te warunki w publicznym
   `get_runtime_admission().recover(confirm_quiescent=...)`. Proces recovery
   musi następnie zakończyć się przed startem API: blokada namespace jest
   utrzymywana przez cały czas życia tego procesu.
5. Po starcie przez istniejący launcher potwierdź `available/0`, spójny runtime,
   odpowiedź czatu i rzeczywistą syntezę GPU. Ping/pong voice nie potwierdza
   rozpoznawania mowy ani odpowiedzi modelu.

MAF zwalnia admission po rzeczywistym odrzuceniu HTTP przed generacją. Retry
nie może zamaskować wcześniejszego niepewnego żądania. Strumień bez jawnego końca,
timeout i anulowanie nadal wymagają potwierdzenia bezczynności przed recovery.
