"""Moduł: audio_engine - silnik audio dla STT i TTS."""

import asyncio
import queue
import re
import subprocess
import threading
import wave
from pathlib import Path
from typing import Any, Optional

import numpy as np

from venom_core.services.model_resources import model_operation, register_model_resource
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)


_POLISH_LENGTH_UNITS = {
    "mm": ("milimetr", "milimetry", "milimetrów", "milimetra"),
    "cm": ("centymetr", "centymetry", "centymetrów", "centymetra"),
    "m": ("metr", "metry", "metrów", "metra"),
    "km": ("kilometr", "kilometry", "kilometrów", "kilometra"),
}
_POLISH_LENGTH = re.compile(
    r"(?<![\w.,/])(?P<sign>[+−-]?)"
    r"(?P<whole>(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|[0-9]+))"
    r"(?P<fraction>[.,][0-9]+)?[ \t\u00a0\u202f]*(?P<unit>mm|cm|km|m)"
    r"(?![\w^]|\.[0-9A-Za-z]|[ \t]*/)"
)


def _expand_polish_lengths(text: str) -> str:
    """Read simple SI lengths aloud while preserving their signed numeric value."""

    def replace(match: re.Match[str]) -> str:
        sign, whole, fraction, unit = match.groups()
        singular, few, many, decimal = _POLISH_LENGTH_UNITS[unit]
        if fraction:
            label = decimal
        elif re.sub(r"\D", "", whole).lstrip("0") == "1":
            label = singular
        elif re.sub(r"\D", "", whole)[-1] in "234" and re.sub(r"\D", "", whole)[
            -2:
        ] not in {"12", "13", "14"}:
            label = few
        else:
            label = many
        return f"{sign}{whole}{fraction or ''} {label}"

    return _POLISH_LENGTH.sub(replace, text)


class WhisperSkill:
    """
    Skill do transkrypcji mowy na tekst (STT) przy użyciu faster-whisper.
    Działa lokalnie na CPU/GPU bez wymagania połączenia internetowego.
    """

    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
        *,
        beam_size: int = 5,
        cpu_fallback: bool = False,
    ):
        """
        Inicjalizacja Whisper STT.

        Args:
            model_size: Rozmiar modelu ('tiny', 'base', 'small', 'medium', 'large')
            device: Urządzenie ('cpu', 'cuda')
            compute_type: Typ obliczeń ('int8', 'float16', 'float32')
        """
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.beam_size = beam_size
        self.cpu_fallback = cpu_fallback
        self.model: Optional[Any] = None
        self._inference_lock = threading.RLock()
        register_model_resource(self, "stt", "release_model_resource")
        logger.info(f"Inicjalizacja WhisperSkill: model={model_size}, device={device}")

    def release_model_resource(self) -> bool:
        with self._inference_lock:
            native = getattr(self.model, "model", None)
            unload = getattr(native, "unload_model", None)
            if callable(unload):
                unload(to_cpu=False)
            self.model = None
        return self.model is None

    def _new_model(self):
        from faster_whisper import WhisperModel

        return WhisperModel(
            self.model_size, device=self.device, compute_type=self.compute_type
        )

    def _switch_to_cpu(self, exc: BaseException) -> bool:
        if not self.cpu_fallback or self.device != "cuda":
            return False
        if not any(
            marker in str(exc).casefold() for marker in ("cuda", "cublas", "cudnn")
        ):
            return False
        logger.warning("Whisper CUDA unavailable, switching to CPU INT8: {}", exc)
        self.model = None
        self.device = "cpu"
        self.compute_type = "int8"
        return True

    @model_operation
    def _load_model(self):
        """Load the selected Whisper model on first use."""
        if self.model is not None:
            return
        try:
            self.model = self._new_model()
        except (RuntimeError, OSError) as exc:
            if not self._switch_to_cpu(exc):
                raise
            self.model = self._new_model()
        logger.info("Model Whisper załadowany pomyślnie, urządzenie={}", self.device)

    def _decode(self, audio: np.ndarray, language: str) -> str:
        model = self.model
        if model is None:
            raise RuntimeError("Model Whisper nie został zainicjalizowany.")
        segments, _ = model.transcribe(
            audio, language=language, beam_size=self.beam_size, vad_filter=False
        )
        return " ".join(segment.text for segment in segments).strip()

    @model_operation
    def _transcribe_buffer_sync(
        self,
        audio_buffer: np.ndarray,
        language: str = "pl",
        sample_rate: int = 16000,
        *,
        raise_on_error: bool = False,
    ) -> str:
        """Synchronously transcribe a preloaded audio buffer."""
        with self._inference_lock:
            return self._transcribe_locked_sync(
                audio_buffer, language, sample_rate, raise_on_error=raise_on_error
            )

    def _transcribe_locked_sync(
        self,
        audio_buffer: np.ndarray,
        language: str,
        sample_rate: int,
        *,
        raise_on_error: bool,
    ) -> str:
        self._load_model()

        try:
            audio_buffer = self._prepare_audio_buffer(
                audio_buffer, sample_rate=sample_rate
            )
            audio_buffer = self._trim_silence(audio_buffer)
            if audio_buffer.size:
                rms = float(np.sqrt(np.mean(np.square(audio_buffer, dtype=np.float32))))
                peak = float(np.max(np.abs(audio_buffer)))
                logger.info(
                    f"Audio STT stats: samples={audio_buffer.size}, sample_rate={sample_rate}, rms={rms:.6f}, peak={peak:.6f}"
                )
            try:
                transcription = self._decode(audio_buffer, language)
            except (RuntimeError, OSError) as exc:
                if not self._switch_to_cpu(exc):
                    raise
                self._load_model()
                transcription = self._decode(audio_buffer, language)
            logger.info(f"Transkrypcja: {transcription}")
            return transcription
        except Exception as e:
            logger.error(f"Błąd podczas transkrypcji: {e}")
            if raise_on_error:
                raise
            return ""

    def _prepare_audio_buffer(
        self, audio_buffer: np.ndarray, sample_rate: int = 16000
    ) -> np.ndarray:
        """Normalize audio to mono float32 and resample to 16 kHz."""
        audio = np.asarray(audio_buffer)
        if audio.size == 0:
            return np.zeros(0, dtype=np.float32)

        if audio.ndim > 1:
            audio = audio.reshape(-1)

        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        elif audio.dtype == np.int32:
            audio = audio.astype(np.float32) / 2147483648.0
        elif audio.dtype == np.uint8:
            audio = (audio.astype(np.float32) - 128.0) / 128.0
        else:
            audio = audio.astype(np.float32, copy=False)

        audio = np.clip(audio, -1.0, 1.0)
        if sample_rate and sample_rate != 16000 and audio.size > 1:
            try:
                from scipy.signal import resample_poly  # type: ignore[import-untyped]

                audio = resample_poly(audio.astype(np.float32), 16000, int(sample_rate))
            except Exception:
                target_len = max(1, int(round(len(audio) * 16000 / sample_rate)))
                src_idx = np.linspace(0.0, 1.0, num=len(audio), endpoint=True)
                dst_idx = np.linspace(0.0, 1.0, num=target_len, endpoint=True)
                audio = np.interp(dst_idx, src_idx, audio.astype(np.float64)).astype(
                    np.float32
                )

        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        if 0.0 < peak < 0.1:
            audio = audio * (0.9 / peak)
            audio = np.clip(audio, -1.0, 1.0)

        return np.ascontiguousarray(audio, dtype=np.float32)

    def _trim_silence(
        self, audio: np.ndarray, threshold: float = 0.015, pad_samples: int = 1600
    ) -> np.ndarray:
        """Wytnij ciszę z początku i końca przed transkrypcją."""
        if audio.size == 0:
            return audio

        magnitude = np.abs(audio)
        active = np.flatnonzero(magnitude >= threshold)
        if active.size == 0:
            return audio

        start = max(0, int(active[0]) - pad_samples)
        end = min(audio.size, int(active[-1]) + pad_samples + 1)
        return audio[start:end]

    def _load_audio_file(self, file_path: str) -> tuple[np.ndarray, int]:
        """Load audio from file and return raw mono samples plus sample rate."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Plik audio nie istnieje: {file_path}")

        try:
            with wave.open(str(path), "rb") as wf:
                sample_rate = wf.getframerate()
                channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                frames = wf.readframes(wf.getnframes())

            if sampwidth == 1:
                audio = np.frombuffer(frames, dtype=np.uint8).astype(np.int16)
                audio = (audio - 128) << 8
            elif sampwidth == 2:
                audio = np.frombuffer(frames, dtype=np.int16)
            elif sampwidth == 4:
                audio = (np.frombuffer(frames, dtype=np.int32) >> 16).astype(np.int16)
            else:
                raise ValueError(f"Nieobsługiwana głębia bitowa WAV: {sampwidth}")

            mono_audio = (
                audio.reshape(-1, channels).mean(axis=1) if channels > 1 else audio
            )
            return np.ascontiguousarray(mono_audio, dtype=np.int16), sample_rate
        except Exception:
            # Fallback do ffmpeg, który obsługuje także mp3/ogg/flac/m4a.
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-i",
                    str(path),
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-f",
                    "s16le",
                    "pipe:1",
                ],
                check=True,
                capture_output=True,
            )
            audio = np.frombuffer(result.stdout, dtype=np.int16)
            return np.ascontiguousarray(audio, dtype=np.int16), 16000

    async def transcribe(
        self, audio_buffer: np.ndarray, language: str = "pl", sample_rate: int = 16000
    ) -> str:
        """
        Transkrybuje audio na tekst.

        Args:
            audio_buffer: Bufor audio (numpy array, 16kHz, mono)
            language: Język transkrypcji ('pl', 'en', etc.)

        Returns:
            Transkrybowany tekst
        """
        return await asyncio.to_thread(
            self._transcribe_buffer_sync, audio_buffer, language, sample_rate
        )

    async def transcribe_checked(
        self, audio_buffer: np.ndarray, language: str = "pl", sample_rate: int = 16000
    ) -> str:
        """Distinguish successful silence from inference failure for remote callers."""
        return await asyncio.to_thread(
            self._transcribe_buffer_sync,
            audio_buffer,
            language,
            sample_rate,
            raise_on_error=True,
        )

    def transcribe_file(self, file_path: str, language: str = "pl") -> str:
        """Transcribe an audio file from disk."""
        audio_buffer, sample_rate = self._load_audio_file(file_path)
        return self._transcribe_buffer_sync(
            audio_buffer, language=language, sample_rate=sample_rate
        )


class _TtsCudaUnavailableError(RuntimeError):
    """Piper returned a session without the requested CUDA provider."""


class VoiceSkill:
    """
    Skill do syntezy mowy (TTS) przy użyciu piper-tts.
    Bardzo szybki, działa na ONNX lokalnie.
    """

    def __init__(
        self,
        model_path: Optional[str] = None,
        speaker_id: int = 0,
        use_cuda: bool = False,
    ):
        """
        Inicjalizacja Piper TTS.

        Args:
            model_path: Ścieżka do modelu ONNX (np. 'en_US-lessac-medium.onnx')
            speaker_id: ID głosu (dla modeli multi-speaker)
        """
        self.model_path = model_path
        self.speaker_id = speaker_id
        self.use_cuda = use_cuda
        self.load_error_code: str | None = None
        self.voice: Optional[Any] = None
        register_model_resource(self, "tts", "release_model_resource")
        self.output_sample_rate = 22050
        self.audio_queue: queue.Queue[Optional[np.ndarray]] = queue.Queue()
        self._playback_thread: Optional[threading.Thread] = None
        self._stop_playback = threading.Event()

        # Walidacja modelu i ustawienie trybu fallback
        self.is_fallback_mode = self._validate_model_path()

    def _validate_model_path(self) -> bool:
        """
        Waliduje ścieżkę do modelu i określa czy należy użyć trybu fallback.

        Returns:
            True jeśli tryb fallback jest wymagany, False w przeciwnym razie
        """
        if not self.model_path:
            logger.warning(
                "Brak ścieżki do modelu TTS. VoiceSkill będzie działał w trybie mock."
            )
            return True

        model_file = Path(self.model_path)
        if not model_file.exists():
            logger.warning(
                f"Model TTS nie istnieje: {self.model_path}. VoiceSkill będzie działał w trybie mock."
            )
            return True

        logger.info(f"Inicjalizacja VoiceSkill: model_path={self.model_path}")
        return False

    def release_model_resource(self) -> bool:
        self.stop_playback_sync()
        self.voice = None
        return self.voice is None

    def _load_piper_voice(self):
        import piper

        voice = piper.PiperVoice.load(self.model_path, use_cuda=self.use_cuda)
        if (
            self.use_cuda
            and "CUDAExecutionProvider" not in voice.session.get_providers()
        ):
            raise _TtsCudaUnavailableError("tts_cuda_unavailable")
        return voice

    @model_operation
    def _load_model(self):
        """Load once; an error never enables a silent CPU inference fallback."""
        if self.voice is not None or self.is_fallback_mode:
            return
        try:
            self.voice = self._load_piper_voice()
        except ModuleNotFoundError as exc:
            self.load_error_code = "tts_dependency_unavailable"
            if exc.name == "piper":
                self.load_error_code = "tts_package_missing"
            logger.error("Piper TTS import failed ({}): {}", self.load_error_code, exc)
        except ImportError as exc:
            self.load_error_code = "tts_dependency_unavailable"
            logger.error("Piper TTS dependency failed: {}", exc)
        except _TtsCudaUnavailableError as exc:
            self.load_error_code = "tts_cuda_unavailable"
            logger.error("Piper TTS CUDA provider unavailable: {}", exc)
        except Exception as exc:
            self.load_error_code = "tts_model_load_failed"
            logger.error("Piper TTS model load failed: {}", exc)
        else:
            self.load_error_code = None
            logger.info("Model Piper TTS załadowany pomyślnie (CUDA={})", self.use_cuda)
            return
        self.is_fallback_mode = True

    @model_operation
    async def speak(self, text: str) -> Optional[np.ndarray]:
        """
        Syntetyzuje mowę z tekstu.

        Args:
            text: Tekst do wypowiedzenia

        Returns:
            Audio stream (numpy array) lub None w przypadku błędu
        """
        if not text.strip():
            return None

        # Usuń markdown i formatowanie (nie nadaje się do TTS)
        text = self._clean_text_for_speech(text)

        try:
            await asyncio.to_thread(self._load_model)

            voice = self.voice
            if voice is None or self.is_fallback_mode:
                if self.use_cuda:
                    # A requested GPU execution cannot become a silent mock success.
                    return None
                # Mock mode - zwróć ciszę
                logger.warning("TTS w trybie mock (fallback) - zwracam ciszę")
                return np.zeros(16000, dtype=np.int16)  # 1 sekunda ciszy

            config = getattr(voice, "config", None)
            if getattr(config, "espeak_voice", "") == "pl":
                text = _expand_polish_lengths(text)
            audio_stream = await asyncio.to_thread(self._synthesize_with_piper, text)

            if isinstance(audio_stream, (bytes, bytearray, memoryview)):
                audio_stream = np.frombuffer(audio_stream, dtype=np.int16)
            else:
                audio_stream = np.asarray(audio_stream)
            if audio_stream.dtype != np.int16:
                if np.issubdtype(audio_stream.dtype, np.floating):
                    audio_stream = np.clip(audio_stream * 32768.0, -32768, 32767)
                audio_stream = audio_stream.astype(np.int16, copy=False)

            logger.info(f"Syntetyzowano mowę: {text[:50]}...")
            return audio_stream

        except Exception as e:
            logger.error(f"Błąd podczas syntezy mowy: {e}")
            return None

    @model_operation
    def _synthesize_with_piper(self, text: str) -> np.ndarray:
        """Dostosowuje aktualne API piper-tts do kontraktu PCM int16."""
        voice = self.voice
        if voice is None:
            return np.zeros(0, dtype=np.int16)

        try:
            from piper.config import SynthesisConfig

            syn_config = SynthesisConfig(speaker_id=self.speaker_id)
        except Exception:
            syn_config = None

        chunks = list(voice.synthesize(text, syn_config=syn_config))
        if not chunks:
            return np.zeros(0, dtype=np.int16)

        first_chunk = chunks[0]
        self.output_sample_rate = int(
            getattr(first_chunk, "sample_rate", 22050) or 22050
        )
        arrays = [
            np.asarray(chunk.audio_int16_array, dtype=np.int16) for chunk in chunks
        ]
        return np.concatenate(arrays) if arrays else np.zeros(0, dtype=np.int16)

    def _clean_text_for_speech(self, text: str) -> str:
        """
        Czyści tekst z markdown i formatowania.

        Args:
            text: Surowy tekst

        Returns:
            Oczyszczony tekst gotowy do TTS
        """
        # Usuń bloki kodu
        text = re.sub(r"```[\s\S]*?```", "", text)
        text = re.sub(r"`[^`]+`", "", text)

        # Usuń markdown formatting
        text = re.sub(r"[*_~#]", "", text)

        # Usuń linki markdown
        text = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", text)

        # Zamień wielokrotne spacje na pojedyncze
        text = re.sub(r"\s+", " ", text)

        return text.strip()

    async def start_playback_queue(self):
        """Uruchamia wątek do odtwarzania kolejki audio."""
        if self._playback_thread is None or not self._playback_thread.is_alive():
            self._stop_playback.clear()
            self._playback_thread = threading.Thread(
                target=self._playback_worker, daemon=True
            )
            self._playback_thread.start()
            await asyncio.sleep(0)
            logger.info("Wątek odtwarzania audio uruchomiony")

    def _playback_worker(self):
        """Worker do odtwarzania audio z kolejki."""
        try:
            import sounddevice as sd

            while not self._stop_playback.is_set():
                try:
                    audio_data = self.audio_queue.get(timeout=1.0)
                    if audio_data is not None:
                        # Odtwórz audio
                        sd.play(audio_data, samplerate=22050)
                        sd.wait()
                except queue.Empty:
                    continue
                except Exception as e:
                    logger.error(f"Błąd podczas odtwarzania audio: {e}")

        except ImportError:
            logger.error(
                "sounddevice nie jest zainstalowany. Użyj: pip install sounddevice"
            )

    async def stop_playback_queue(self):
        """Zatrzymuje wątek odtwarzania."""
        self._stop_playback.set()
        if self._playback_thread:
            await asyncio.to_thread(self._playback_thread.join, 2.0)
            logger.info("Wątek odtwarzania audio zatrzymany")

    def stop_playback_sync(self) -> None:
        """Synchronous helper używany przy przełączaniu modelu TTS."""
        self._stop_playback.set()
        if self._playback_thread and self._playback_thread.is_alive():
            self._playback_thread.join(timeout=2.0)
        self._playback_thread = None
        while not self.audio_queue.empty():
            try:
                self.audio_queue.get_nowait()
            except queue.Empty:
                break


class AudioEngine:
    """
    Główny silnik audio łączący STT i TTS.
    Zapewnia interfejs wysokiego poziomu dla agentów.
    """

    def __init__(
        self,
        whisper_model_size: str = "base",
        tts_model_path: Optional[str] = None,
        device: str = "cpu",
        tts_use_cuda: bool = False,
        *,
        whisper_beam_size: int = 5,
        whisper_compute_type: str = "int8",
        whisper_cpu_fallback: bool = False,
    ):
        """
        Inicjalizacja silnika audio.

        Args:
            whisper_model_size: Rozmiar modelu Whisper
            tts_model_path: Ścieżka do modelu TTS
            device: Urządzenie ('cpu', 'cuda')
        """
        self.whisper = WhisperSkill(
            model_size=whisper_model_size,
            device=device,
            compute_type=whisper_compute_type,
            beam_size=whisper_beam_size,
            cpu_fallback=whisper_cpu_fallback,
        )
        self.voice = VoiceSkill(model_path=tts_model_path, use_cuda=tts_use_cuda)
        logger.info("AudioEngine zainicjalizowany")

    async def listen(
        self, audio_buffer: np.ndarray, language: str = "pl", sample_rate: int = 16000
    ) -> str:
        """
        Transkrybuje audio na tekst.

        Args:
            audio_buffer: Bufor audio
            language: Język transkrypcji

        Returns:
            Transkrybowany tekst
        """
        return await self.whisper.transcribe(
            audio_buffer, language=language, sample_rate=sample_rate
        )

    async def transcribe_checked(
        self, audio_buffer: np.ndarray, language: str = "pl", sample_rate: int = 16000
    ) -> str:
        """Use the shared STT model, preserving errors instead of reporting silence."""
        return await self.whisper.transcribe_checked(
            audio_buffer, language=language, sample_rate=sample_rate
        )

    def transcribe_file(self, file_path: str, language: str = "pl") -> str:
        """Synchronously transcribe an audio file from disk."""
        return self.whisper.transcribe_file(file_path, language=language)

    @model_operation
    async def set_tts_model_path(self, model_path: Optional[str]) -> dict[str, bool]:
        """
        Przełącza model TTS i opcjonalnie podgrzewa nowy głos.

        Returns:
            Stan po przełączeniu.
        """
        current_voice = self.voice
        previous_model_path = str(getattr(current_voice, "model_path", "") or "")
        await asyncio.to_thread(current_voice.stop_playback_sync)

        self.voice = VoiceSkill(model_path=model_path, use_cuda=current_voice.use_cuda)
        loaded = False
        if not self.voice.is_fallback_mode:
            try:
                await asyncio.to_thread(self.voice._load_model)
                loaded = self.voice.voice is not None
            except Exception as exc:
                logger.warning(f"Nie udało się załadować nowego modelu TTS: {exc}")
        return {
            "tts_loaded": loaded,
            "tts_fallback": bool(self.voice.is_fallback_mode),
            "tts_model_changed": previous_model_path
            != str(getattr(self.voice, "model_path", "") or ""),
        }

    @model_operation
    async def warmup(self) -> dict[str, bool]:
        """Preload STT/TTS models so first user-facing request is faster."""
        warmup_state = {"whisper_loaded": False, "tts_loaded": False}

        try:
            await asyncio.to_thread(self.whisper._load_model)
            warmup_state["whisper_loaded"] = self.whisper.model is not None
        except Exception as exc:
            logger.warning(f"Nie udało się podgrzać Whisper: {exc}")

        try:
            if not self.voice.is_fallback_mode:
                await asyncio.to_thread(self.voice._load_model)
                warmup_state["tts_loaded"] = self.voice.voice is not None
            else:
                warmup_state["tts_loaded"] = False
        except Exception as exc:
            logger.warning(f"Nie udało się podgrzać Piper: {exc}")

        return warmup_state

    async def speak(self, text: str) -> Optional[np.ndarray]:
        """
        Syntetyzuje mowę z tekstu.

        Args:
            text: Tekst do wypowiedzenia

        Returns:
            Audio stream
        """
        return await self.voice.speak(text)

    async def process_voice_command(
        self, audio_buffer: np.ndarray, language: str = "pl", sample_rate: int = 16000
    ) -> str:
        """
        Przetwarza komendę głosową (STT).

        Args:
            audio_buffer: Bufor audio z mikrofonem
            language: Język

        Returns:
            Transkrybowany tekst komendy
        """
        text = await self.listen(
            audio_buffer, language=language, sample_rate=sample_rate
        )
        logger.info(f"Komenda głosowa: {text}")
        return text
