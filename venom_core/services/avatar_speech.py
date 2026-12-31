"""Local Polish speech with jaw cues aligned to its generated PCM."""

from __future__ import annotations

import io
import threading
import wave
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from piper import PiperVoice

from venom_core.services.model_resources import model_operation, register_model_resource

_JAW_BY_PHONEME = {
    "a": 0.63,
    "ɛ": 0.43,
    "ɔ": 0.32,
    "i": 0.21,
    "ɨ": 0.25,
    "u": 0.19,
    "e": 0.38,
    "o": 0.30,
    "y": 0.22,
    "w": 0.14,
    "f": 0.12,
    "v": 0.12,
    "p": 0.0,
    "b": 0.0,
    "m": 0.0,
}


class AvatarSpeechUnavailable(RuntimeError):
    """A local Polish voice with usable phoneme alignment could not be used."""


def _phoneme_jaw(phoneme: str) -> float:
    symbol = next(iter(phoneme), "")
    return _JAW_BY_PHONEME.get(symbol, 0.15 if symbol.isalpha() else 0.0)


def _sentence_cues(alignments, sample_count: int, sample_rate: int):
    if not alignments or sum(item.num_samples for item in alignments) != sample_count:
        raise AvatarSpeechUnavailable(
            "Polski głos Piper nie zwrócił czasów fonemów zgodnych z nagraniem."
        )
    position = 0
    max_transition = int(sample_rate * 0.025)
    for index, alignment in enumerate(alignments):
        samples = int(alignment.num_samples)
        if samples <= 0:
            continue
        edge = max(1, min(max_transition, samples // 4))
        phoneme = alignment.phoneme
        if phoneme in {"ˈ", "ˌ"} and index + 1 < len(alignments):
            # eSpeak stress tokens borrow the following vowel/consonant shape.
            phoneme = alignments[index + 1].phoneme
        jaw = _phoneme_jaw(phoneme)
        if samples <= 2 * edge:
            yield position + samples // 2, jaw
        else:
            yield position + edge, jaw
            yield position + samples - edge, jaw
        position += samples


class AvatarSpeech:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model_path: Path | None = None
        self._voice: PiperVoice | None = None
        register_model_resource(self, "tts", "release_model_resource")

    def release_model_resource(self) -> bool:
        with self._lock:
            self._voice = None
            self._model_path = None
        return True

    def _load_voice(self, path: Path) -> PiperVoice:
        from piper import PiperVoice

        if not path.is_file():
            raise AvatarSpeechUnavailable("Lokalny polski głos Piper jest niedostępny.")
        voice = PiperVoice.load(path)
        if voice.config.espeak_voice.lower().replace("_", "-").split("-")[0] != "pl":
            raise AvatarSpeechUnavailable("Skonfigurowany głos Piper nie jest polski.")
        self._voice = voice
        self._model_path = path
        return voice

    @model_operation
    def synthesize(self, model_path: Path, text: str):
        with self._lock:
            if self._voice is None or self._model_path != model_path:
                voice = self._load_voice(model_path)
            else:
                voice = self._voice
            chunks = list(voice.synthesize(text, include_alignments=True))
        if not chunks or not 8000 <= chunks[0].sample_rate <= 96000:
            raise AvatarSpeechUnavailable(
                "Piper nie wygenerował prawidłowego nagrania."
            )

        sample_rate = chunks[0].sample_rate
        pause = sample_rate // 10
        output = io.BytesIO()
        sample_offset = 0
        cues = {0: 0.0}
        with wave.open(output, "wb") as wav:
            wav.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
            for index, chunk in enumerate(chunks):
                if (chunk.sample_rate, chunk.sample_channels, chunk.sample_width) != (
                    sample_rate,
                    1,
                    2,
                ):
                    raise AvatarSpeechUnavailable(
                        "Piper zwrócił niespójny format audio."
                    )
                pcm = chunk.audio_int16_bytes
                if index:
                    wav.writeframesraw(bytes(pause * 2))
                    sample_offset += pause
                    cues[sample_offset] = 0.0
                for position, jaw in _sentence_cues(
                    chunk.phoneme_alignments, len(pcm) // 2, sample_rate
                ):
                    cues[sample_offset + position] = jaw
                wav.writeframesraw(pcm)
                sample_offset += len(pcm) // 2
                cues[sample_offset] = 0.0
        return output.getvalue(), [
            {"time_ms": position * 1000 / sample_rate, "jaw": jaw}
            for position, jaw in cues.items()
        ]
