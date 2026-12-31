"""Moduł: audio_stream - WebSocket endpoint dla streamingu audio."""

import asyncio
import base64
import hashlib
import importlib.util
import inspect
import io
import json
import shutil
import time
import uuid
import wave
from contextlib import (
    AbstractAsyncContextManager,
    asynccontextmanager,
    nullcontext,
    suppress,
)
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List, NotRequired, Optional, TypedDict

import anyio
import httpx
import numpy as np
from fastapi import HTTPException, WebSocket, WebSocketDisconnect

from venom_core.api import omni_native_voice
from venom_core.api.dependencies import get_session_store
from venom_core.api.transport_access import allows_operator_conversation
from venom_core.config import SETTINGS
from venom_core.contracts.chat import HistoryMessage
from venom_core.core.ollama_runtime_capabilities import is_gemma4_model_name
from venom_core.perception.audio_engine import AudioEngine
from venom_core.services import ollama_audio, omni_native_dialogue, omni_pilot
from venom_core.services.background_priority import run_drainable_thread
from venom_core.services.chat_audio import (
    MAX_AUDIO_BYTES,
    decode_media_recording,
    decode_pilot_recording,
    validate_pcm,
)
from venom_core.services.conversation_providers import (
    conversation_turn,
    create_conversation_context,
    current_conversation_context,
    finish_conversation_turn,
    handle_conversation_turn,
    has_voice_providers,
    prepare_conversation_turn,
    urgent_conversation_turn,
)
from venom_core.services.llm_runtime_selection import get_active_llm_runtime
from venom_core.services.model_resources import ModelWorkNotDrained, model_operation
from venom_core.services.multi_runtime_models import multi_runtime_available_models
from venom_core.services.omni_native_dialogue import NativeDialogueError, NativeMode
from venom_core.services.private_conversation import public_history
from venom_core.services.runtime_admission import (
    RuntimeAdmissionError,
    get_runtime_admission,
)
from venom_core.services.runtime_switch_gate import (
    assert_runtime_request_allowed,
    get_runtime_switch_gate_status,
    runtime_request_guard,
)
from venom_core.services.session_store import SessionRevision
from venom_core.utils.llm_runtime import LLMRuntimeInfo, compute_runtime_id
from venom_core.utils.logger import get_logger
from venom_core.utils.mode_contracts import (
    VOICE_EXECUTION_CONTEXT,
    VOICE_HISTORY_SCOPE,
    mode_contracts_payload,
)
from venom_core.utils.runtime_names import MULTI_RUNTIME_ID, is_multi_runtime
from venom_core.utils.voice_metadata import (
    build_voice_session_insights,
    build_voice_trace_annotations,
    infer_voice_session_mode,
)

logger = get_logger(__name__)


def _detect_project_root() -> Path:
    this_file = Path(__file__).resolve()
    for parent in this_file.parents:
        if (parent / "pyproject.toml").exists():
            return parent
    return Path.cwd()


PROJECT_ROOT = _detect_project_root()
VOICE_SESSION_ROOT = PROJECT_ROOT / "data" / "audio" / "voice_sessions"
MIN_VOICE_SESSION_DURATION_SEC = 0.25
VOICE_SESSION_WAV_FILENAME = "recording.wav"
VOICE_SESSION_METADATA_FILENAME = "metadata.json"
GEMMA4_AUDIO_HEALTH_TIMEOUT_SEC = 5.0
GEMMA4_AUDIO_REQUEST_TIMEOUT_SEC = 120.0
_NATIVE_REPLY_SEND_TIMEOUT_SECONDS = 10
_NATIVE_SOCKET_CLOSE_TIMEOUT_SECONDS = 2
_MODEL_RELEASE_PREPARE_TIMEOUT_SECONDS = 15
_NATIVE_DRAIN_TIMEOUT_SECONDS = 15
_GEMMA4_12B_Q4_MODEL = "gemma4:12b-it-q4_k_m"
_VOICE_ROUTE_PROFILES = {
    "auto",
    "gemma4",
    "runtime_lokalny",
    "venom-agent",
    "chat_tekstowy",
}
_AUDIO_DECODER_ALIASES = {
    "gemma_native": "gemma_native",
    "native_audio": "gemma_native",
    "multi_runtime": "gemma_native",
    "faster_whisper": "faster_whisper",
    "whisper": "faster_whisper",
    "stt_whisper": "faster_whisper",
}
_AUDIO_DECODER_PROFILES = {
    "auto",
    "gemma_native",
    "faster_whisper",
    "hybrid",
}


def _load_voice_session_metadata(metadata_path: Path) -> dict[str, Any]:
    if not metadata_path.exists():
        return {}
    try:
        return json.loads(metadata_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _is_voice_session_eligible(metadata: dict[str, Any]) -> bool:
    duration_sec = metadata.get("duration_sec")
    samples = metadata.get("samples")
    try:
        if (
            duration_sec is not None
            and float(duration_sec) < MIN_VOICE_SESSION_DURATION_SEC
        ):
            return False
    except Exception:
        pass
    try:
        if samples is not None and int(samples) < 4096:
            return False
    except Exception:
        pass
    return True


def _build_voice_session_record(
    session_dir: Path, metadata: dict[str, Any]
) -> dict[str, Any]:
    voice_pipeline_mode = metadata.get("voice_pipeline_mode")
    pipeline_id = metadata.get("pipeline_id")
    decoder_source = metadata.get("decoder_source")
    native_audio_ms = metadata.get("native_audio_ms")
    execution_trace = metadata.get("execution_trace") or []
    transcription = _coerce_str(metadata.get("transcription"), "")
    transcription_used_for_generation = _coerce_str(
        metadata.get("transcription_used_for_generation"),
        transcription,
    )
    trace_inconsistent = _resolve_trace_inconsistent_flag(
        metadata=metadata,
        transcription=transcription,
        transcription_used_for_generation=transcription_used_for_generation,
    )
    return {
        "session_id": session_dir.name,
        "created_at": metadata.get("created_at"),
        "duration_sec": metadata.get("duration_sec"),
        "sample_rate": metadata.get("sample_rate"),
        "input_format": metadata.get("input_format"),
        "mime_type": metadata.get("mime_type"),
        "voice_mode": metadata.get("voice_mode") or "standard",
        "gain_applied": metadata.get("gain_applied"),
        "peak_before_normalization": metadata.get("peak_before_normalization"),
        "dc_offset": metadata.get("dc_offset"),
        "rms_before_normalization": metadata.get("rms_before_normalization"),
        "rms_after_normalization": metadata.get("rms_after_normalization"),
        "peak_after_normalization": metadata.get("peak_after_normalization"),
        "timings_ms": metadata.get("timings_ms") or {},
        "runtime": metadata.get("runtime") or {},
        "pipeline_id": metadata.get("pipeline_id"),
        "voice_pipeline_mode": metadata.get("voice_pipeline_mode"),
        "audio_runtime_provider": metadata.get("audio_runtime_provider"),
        "audio_runtime_model": metadata.get("audio_runtime_model"),
        "audio_input_status": metadata.get("audio_input_status"),
        "decoder_source": metadata.get("decoder_source"),
        "voice_route_profile": metadata.get("voice_route_profile"),
        "audio_decoder_profile": metadata.get("audio_decoder_profile"),
        "audio_decoder_chain": metadata.get("audio_decoder_chain") or [],
        "decoder_selected": metadata.get("decoder_selected"),
        "decoder_effective": metadata.get("decoder_effective"),
        "decoder_fallback_reason": metadata.get("decoder_fallback_reason"),
        "fallback_reason": metadata.get("fallback_reason"),
        "native_audio_ms": metadata.get("native_audio_ms"),
        "voice_session_mode": metadata.get("voice_session_mode")
        or infer_voice_session_mode(
            voice_pipeline_mode=voice_pipeline_mode,
            pipeline_id=pipeline_id,
            decoder_source=decoder_source,
            native_audio_ms=native_audio_ms,
        ),
        "runtime_log_path": metadata.get("runtime_log_path"),
        "reasoning_summary_enabled": metadata.get("reasoning_summary_enabled"),
        "reasoning_summary_status": metadata.get("reasoning_summary_status"),
        "reasoning_summary": metadata.get("reasoning_summary"),
        "raw_thinking_available": metadata.get("raw_thinking_available"),
        "emotion_detection_enabled": metadata.get("emotion_detection_enabled"),
        "emotion_response_style_enabled": metadata.get(
            "emotion_response_style_enabled"
        ),
        "emotion_source": metadata.get("emotion_source"),
        "emotion_label": metadata.get("emotion_label"),
        "emotion_confidence": metadata.get("emotion_confidence"),
        "transcription": transcription,
        "transcription_used_for_generation": transcription_used_for_generation,
        "trace_inconsistent": trace_inconsistent,
        "request_id": _coerce_str(metadata.get("request_id"), ""),
        "trace_id": _coerce_str(metadata.get("trace_id"), ""),
        "audio_hash": _coerce_str(metadata.get("audio_hash"), ""),
        "response_text": metadata.get("response_text") or "",
        "execution_trace": execution_trace,
        "execution_trace_annotations": metadata.get("execution_trace_annotations")
        or build_voice_trace_annotations(
            execution_trace,
            voice_pipeline_mode=voice_pipeline_mode,
            pipeline_id=pipeline_id,
            decoder_source=decoder_source,
            native_audio_ms=native_audio_ms,
        ),
        "execution_trace_mode": metadata.get("execution_trace_mode")
        or (
            "audio_only"
            if infer_voice_session_mode(
                voice_pipeline_mode=voice_pipeline_mode,
                pipeline_id=pipeline_id,
                decoder_source=decoder_source,
                native_audio_ms=native_audio_ms,
            )
            != "unknown"
            else "unknown"
        ),
        "selected_policy": metadata.get("selected_policy"),
        "selected_image_strategy": metadata.get("selected_image_strategy"),
        "retrieval_used": metadata.get("retrieval_used"),
        "retrieval_context_items": metadata.get("retrieval_context_items"),
        "retrieval_route": metadata.get("retrieval_route"),
        "assistant_used": metadata.get("assistant_used"),
        "economy_mode_activated": metadata.get("economy_mode_activated"),
        "degradation_reasons": metadata.get("degradation_reasons") or [],
        "component_snapshot": metadata.get("component_snapshot") or [],
        "component_snapshot_timestamp_ms": metadata.get(
            "component_snapshot_timestamp_ms"
        ),
        "component_snapshot_version": metadata.get("component_snapshot_version"),
        "execution_context": metadata.get("execution_context"),
        "history_scope": metadata.get("history_scope"),
    }


def _coerce_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _coerce_str(value: Any, default: str) -> str:
    if not isinstance(value, str):
        return default
    text = value.strip()
    return text or default


def _resolve_trace_inconsistent_flag(
    *,
    metadata: dict[str, Any],
    transcription: str,
    transcription_used_for_generation: str,
) -> bool:
    trace_inconsistent = metadata.get("trace_inconsistent")
    if isinstance(trace_inconsistent, bool):
        return trace_inconsistent
    if not transcription and not transcription_used_for_generation:
        return False
    return transcription.strip() != transcription_used_for_generation.strip()


def _multi_runtime_setting(name: str, default: Any) -> Any:
    return getattr(SETTINGS, name, default)


def _multi_runtime_voice_flags() -> dict[str, bool]:
    return {
        "reasoning_summary_enabled": bool(
            _multi_runtime_setting("GEMMA4_AUDIO_REASONING_SUMMARY_ENABLED", False)
        ),
        "emotion_detection_enabled": bool(
            _multi_runtime_setting("GEMMA4_AUDIO_EMOTION_DETECTION_ENABLED", False)
        ),
        "emotion_response_style_enabled": bool(
            _multi_runtime_setting(
                "GEMMA4_AUDIO_EMOTION_RESPONSE_STYLE_ENABLED",
                False,
            )
        ),
    }


def _normalize_voice_route_profile(raw: Any) -> str:
    profile = _coerce_str(raw, "auto").lower()
    return profile if profile in _VOICE_ROUTE_PROFILES else "auto"


def _normalize_audio_decoder_id(raw: Any) -> str:
    decoder = _coerce_str(raw, "").lower()
    return _AUDIO_DECODER_ALIASES.get(decoder, "")


def _normalize_audio_decoder_profile(raw: Any) -> str:
    profile = _coerce_str(raw, "auto").lower()
    return profile if profile in _AUDIO_DECODER_PROFILES else "auto"


def _parse_audio_decoder_chain(raw: Any) -> list[str]:
    if not isinstance(raw, str):
        return []
    chain: list[str] = []
    for part in raw.split(","):
        decoder = _normalize_audio_decoder_id(part)
        if not decoder or decoder in chain:
            continue
        chain.append(decoder)
    return chain


def _build_voice_session_insights_payload(
    *,
    transcript: str = "",
    response: str = "",
    voice_mode: str = "standard",
    pipeline_id: str | None = None,
    reasoning_summary_enabled: bool = False,
    emotion_detection_enabled: bool = False,
    emotion_response_style_enabled: bool = False,
    raw_thinking_available: bool = False,
) -> dict[str, Any]:
    return build_voice_session_insights(
        transcript=transcript,
        response=response,
        voice_mode=voice_mode,
        pipeline_id=pipeline_id,
        reasoning_summary_enabled=reasoning_summary_enabled,
        emotion_detection_enabled=emotion_detection_enabled,
        emotion_response_style_enabled=emotion_response_style_enabled,
        raw_thinking_available=raw_thinking_available,
    )


@asynccontextmanager
async def _voice_input_turn(
    *,
    conversation_id: str | None = None,
    language: str | None = None,
    inherit: bool = True,
    operator_access: bool = False,
):
    """Bind voice safety scope before decoding or recognizing an utterance."""
    parent = current_conversation_context() if inherit else None
    owned = parent is None or parent.actor != "voice"
    context = (
        create_conversation_context(
            "voice",
            conversation_id=conversation_id,
            language=language,
            operator_access=operator_access,
        )
        if owned
        else parent
    )
    assert context is not None
    with conversation_turn(context):
        try:
            await prepare_conversation_turn("", context)
            yield context
        finally:
            if owned:
                await finish_conversation_turn(context)


async def _invoke_operator_agent(
    operator_agent: object | None,
    text: str,
    *,
    mode: str,
    voice_context: dict[str, Any] | None = None,
    conversation_id: str | None = None,
    language: str | None = None,
    legacy_guard: AbstractAsyncContextManager[Any] | None = None,
) -> str:
    """Invoke extensions before legacy GPIO, with a host-owned voice actor."""
    async with _voice_input_turn(
        conversation_id=conversation_id, language=language
    ) as context:
        await prepare_conversation_turn(text, context)
        response = await urgent_conversation_turn(text, context)
        if response is None:
            response = await handle_conversation_turn(text, context)
        if response is not None:
            return response
        if operator_agent is None:
            return ""
        async with legacy_guard or nullcontext():
            return await _invoke_legacy_operator_agent(
                operator_agent,
                text,
                mode=mode,
                voice_context=voice_context,
            )


async def _invoke_legacy_operator_agent(
    operator_agent: object,
    text: str,
    *,
    mode: str,
    voice_context: dict[str, Any] | None = None,
) -> str:
    """Call the operator agent while keeping backward compatibility."""

    process = getattr(operator_agent, "process", None)
    if not callable(process):
        raise RuntimeError("Operator agent does not expose process()")

    kwargs: dict[str, Any] = {}
    try:
        signature = inspect.signature(process)
    except (TypeError, ValueError):
        signature = None

    if signature is not None:
        parameters = signature.parameters
        accepts_kwargs = any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        )
        if accepts_kwargs or "mode" in parameters:
            kwargs["mode"] = mode
        if voice_context is not None and (
            accepts_kwargs or "voice_context" in parameters
        ):
            kwargs["voice_context"] = voice_context
    else:
        kwargs["mode"] = mode
        if voice_context is not None:
            kwargs["voice_context"] = voice_context

    return await process(text, **kwargs)


def collect_latest_voice_session_record(
    session_root: Path = VOICE_SESSION_ROOT,
) -> dict[str, Any] | None:
    """Zwraca najnowszą sesję voice z katalogu sesji."""
    if not session_root.exists():
        return None

    candidates: list[tuple[float, Path, dict[str, Any]]] = []
    for session_dir in session_root.iterdir():
        if not session_dir.is_dir():
            continue
        wav_path = session_dir / VOICE_SESSION_WAV_FILENAME
        if not wav_path.exists():
            continue

        metadata_path = session_dir / VOICE_SESSION_METADATA_FILENAME
        stat_source = metadata_path if metadata_path.exists() else wav_path
        try:
            mtime = stat_source.stat().st_mtime
        except OSError:
            continue

        metadata = _load_voice_session_metadata(metadata_path)
        candidates.append((mtime, session_dir, metadata))

    for _mtime, latest_dir, metadata in sorted(
        candidates, key=lambda item: item[0], reverse=True
    ):
        if not _is_voice_session_eligible(metadata):
            continue
        return _build_voice_session_record(latest_dir, metadata)

    return None


def _create_voice_session_dir(connection_id: int) -> Path:
    """Tworzy unikalny katalog sesji voice bez ryzyka kolizji nazw."""
    for _attempt in range(3):
        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
        session_id = f"{timestamp}_{connection_id}_{uuid.uuid4().hex[:8]}"
        session_dir = VOICE_SESSION_ROOT / session_id
        try:
            session_dir.mkdir(parents=True, exist_ok=False)
            return session_dir
        except FileExistsError:
            continue
    raise RuntimeError("Nie udało się utworzyć unikalnego katalogu sesji voice.")


@dataclass
class _PilotRecording:
    image: bytes | None
    size: int = 0
    failed: bool = False
    native_mode: NativeMode | None = None
    native_runtime: LLMRuntimeInfo | None = None
    sample_rate: int = 16000
    recording_format: str = "pcm16"
    mime_type: str = ""


class AudioStreamHandler:
    """
    Handler do obsługi streaming audio przez WebSocket.
    Obsługuje VAD (Voice Activity Detection) i dwukierunkowy przepływ audio.
    """

    def __init__(
        self,
        audio_engine: Optional[AudioEngine] = None,
        vad_threshold: float = 0.5,
        silence_duration: float = 1.5,
    ):
        """
        Inicjalizacja handlera.

        Args:
            audio_engine: Silnik audio (STT/TTS)
            vad_threshold: Próg dla Voice Activity Detection (0-1)
            silence_duration: Ile sekund ciszy oznacza koniec wypowiedzi
        """
        self.audio_engine = audio_engine
        self.vad_threshold = vad_threshold
        self.silence_duration = silence_duration
        self.active_connections: Dict[int, AudioStreamHandler._ConnectionState] = {}
        self.resources_suspended = False
        self._voice_accept_epoch: object | None = object()
        self._native_tasks: set[asyncio.Task[None]] = set()
        self._native_contexts = omni_native_voice.NativeTurnContexts()
        self._daemon_snapshot_meta_cache: dict[str, Any] = {
            "captured_at": 0.0,
            "payload": {},
        }
        self._daemon_snapshot_meta_refreshing = False
        from venom_core.services.model_resources import register_model_resource

        register_model_resource(self, "voice_sessions", "release_model_resource")
        logger.info("AudioStreamHandler zainicjalizowany")

    async def prepare_model_release(self) -> None:
        """Stop microphone consumers before releasing STT/TTS model objects."""
        if self._voice_accept_epoch is None:
            raise ModelWorkNotDrained()
        was_suspended = self.resources_suspended
        self.resources_suspended = True
        self._voice_accept_epoch = None
        try:
            async with asyncio.timeout(_MODEL_RELEASE_PREPARE_TIMEOUT_SECONDS):
                for connection_id, state in tuple(self.active_connections.items()):
                    await self._cancel_native_dialogue(connection_id, state)
                    timer = state.get("silence_finalize_task")
                    if timer is not None:
                        timer.cancel()
                        await asyncio.shield(
                            asyncio.gather(timer, return_exceptions=True)
                        )
                    with suppress(RuntimeError):
                        await state["websocket"].close(
                            code=1012, reason="model_resources_released"
                        )
                    self.active_connections.pop(connection_id, None)
                if self._native_tasks:
                    await asyncio.wait(tuple(self._native_tasks))
        except TimeoutError as exc:
            self.resources_suspended = was_suspended
            raise ModelWorkNotDrained() from exc
        except (ModelWorkNotDrained, asyncio.CancelledError):
            self.resources_suspended = was_suspended
            raise
        finally:
            self._voice_accept_epoch = object()

    def release_model_resource(self) -> bool:
        return not self.active_connections and all(
            task.done() for task in self._native_tasks
        )

    class _ConnectionState(TypedDict):
        websocket: WebSocket
        operator_access: NotRequired[bool]
        audio_buffer: List[np.ndarray]
        audio_bytes_buffer: List[bytes]
        is_speaking: bool
        silence_finalize_task: asyncio.Task[None] | None
        sample_rate: int
        channels: int
        speech_detected: bool
        recording_format: str
        mime_type: str
        audio_config: dict[str, object]
        voice_mode: str
        detect_empty_input: NotRequired[bool]
        pilot_recording: NotRequired[_PilotRecording]
        pilot_history: NotRequired[list[dict[str, object]]]
        native_task: NotRequired[asyncio.Task[None]]
        native_saving: NotRequired[bool]
        native_committed: NotRequired[bool]
        discard_native_audio: NotRequired[bool]
        direct_history: NotRequired[list[HistoryMessage]]
        direct_history_revision: NotRequired[SessionRevision]
        direct_session_id: NotRequired[str]

    def get_status(self, operator_agent: object | None = None) -> dict:
        """Zwraca stan kanału audio dla healthchecków i UI."""
        audio_engine = self.audio_engine
        whisper = getattr(audio_engine, "whisper", None) if audio_engine else None
        voice = getattr(audio_engine, "voice", None) if audio_engine else None
        whisper_loaded = bool(getattr(whisper, "model", None))
        voice_loaded = bool(getattr(voice, "voice", None))
        tts_session = getattr(getattr(voice, "voice", None), "session", None)
        dependencies = {
            "ffmpeg": shutil.which("ffmpeg") is not None,
            "faster_whisper": importlib.util.find_spec("faster_whisper") is not None,
            "piper": importlib.util.find_spec("piper") is not None,
            "sounddevice": importlib.util.find_spec("sounddevice") is not None,
        }
        return {
            "enabled": audio_engine is not None,
            "connected_clients": len(self.active_connections),
            "active_recordings": sum(
                1 for state in self.active_connections.values() if state["is_speaking"]
            ),
            "vad_threshold": self.vad_threshold,
            "silence_duration": self.silence_duration,
            "operator_ready": operator_agent is not None,
            "stt_backend": "faster-whisper" if whisper else None,
            "stt_ready": whisper_loaded,
            "whisper_model_size": getattr(whisper, "model_size", None),
            "whisper_device": getattr(whisper, "device", None),
            "tts_backend": "piper" if voice else None,
            "tts_ready": voice_loaded
            and not bool(getattr(voice, "is_fallback_mode", False)),
            "tts_model_path": getattr(voice, "model_path", None),
            "tts_fallback": getattr(voice, "is_fallback_mode", None),
            "tts_error_code": getattr(voice, "load_error_code", None),
            "tts_device": "cuda" if getattr(voice, "use_cuda", False) else "cpu",
            "tts_execution_providers": tts_session.get_providers()
            if tts_session is not None
            else [],
            "dependencies": dependencies,
            "mode_contracts": mode_contracts_payload(),
            "runtime_switch_gate": get_runtime_switch_gate_status(),
            **self._multi_runtime_runtime_snapshot(),
        }

    def get_latest_voice_session(self) -> dict[str, object] | None:
        """Zwraca metadane ostatniej zapisanej sesji głosowej."""
        return collect_latest_voice_session_record(VOICE_SESSION_ROOT)

    @model_operation
    async def _accept_connection(self, websocket: WebSocket) -> int:
        epoch = self._voice_accept_epoch
        await websocket.accept()
        if epoch is None or epoch is not self._voice_accept_epoch:
            raise HTTPException(409, detail={"code": "model_resources_releasing"})
        self.resources_suspended = False
        connection_id = id(websocket)
        self.active_connections[connection_id] = {
            "websocket": websocket,
            "operator_access": isinstance(websocket, WebSocket)
            and allows_operator_conversation(websocket),
            "audio_buffer": [],
            "audio_bytes_buffer": [],
            "is_speaking": False,
            "silence_finalize_task": None,
            "sample_rate": 16000,
            "channels": 1,
            "speech_detected": False,
            "recording_format": "pcm16",
            "mime_type": "",
            "audio_config": {},
            "voice_mode": "standard",
        }

        return connection_id

    async def handle_websocket(
        self,
        websocket: WebSocket,
        operator_agent=None,
    ):
        """
        Obsługuje połączenie WebSocket dla audio.

        Args:
            websocket: Połączenie WebSocket
            operator_agent: Agent do przetwarzania komend głosowych (opcjonalny)
        """
        try:
            connection_id = await self._accept_connection(websocket)
        except HTTPException:
            with suppress(RuntimeError, OSError, WebSocketDisconnect):
                async with asyncio.timeout(_NATIVE_SOCKET_CLOSE_TIMEOUT_SECONDS):
                    await websocket.close(code=1013, reason="model_resources_releasing")
            return

        logger.info(f"Nowe połączenie audio WebSocket: {connection_id}")

        try:
            while True:
                # Odbierz wiadomość
                data = await websocket.receive()
                if data.get("type") == "websocket.disconnect":
                    raise WebSocketDisconnect(
                        data.get("code", 1000), data.get("reason")
                    )

                if "text" in data:
                    # Komenda sterująca (JSON)
                    await self._handle_control_message(
                        connection_id, data["text"], operator_agent
                    )

                elif "bytes" in data:
                    # Audio blob
                    self._handle_audio_data(
                        connection_id, data["bytes"], operator_agent
                    )

        except WebSocketDisconnect:
            logger.info(f"Rozłączono WebSocket audio: {connection_id}")
        except ModelWorkNotDrained:
            await self._close_native_delivery(
                connection_id, self.active_connections.get(connection_id)
            )
        except Exception as e:
            logger.error(f"Błąd w WebSocket audio: {e}")
        finally:
            conn = self.active_connections.pop(connection_id, None)
            if conn is not None:
                self._native_contexts.discard(connection_id)
                with suppress(ModelWorkNotDrained):
                    await self._cancel_native_dialogue(connection_id, conn)

    @model_operation
    async def _handle_control_message(
        self, connection_id: int, message: str, operator_agent
    ) -> None:
        """
        Obsługuje wiadomości sterujące (JSON).

        Args:
            connection_id: ID połączenia
            message: Wiadomość JSON
            operator_agent: Agent operatora
        """
        if self.resources_suspended or connection_id not in self.active_connections:
            return
        import json

        try:
            data = json.loads(message)
        except json.JSONDecodeError:
            logger.warning("Nieprawidłowa wiadomość sterująca audio")
            return

        if not isinstance(data, dict):
            return
        command = data.get("command")
        if command == "start_recording":
            await self._start_recording(connection_id, data)
            return
        if command == "audio_config":
            await self._apply_audio_config(connection_id, data)
            return
        if command == "voice_mode":
            await self._apply_voice_mode(connection_id, data)
            return
        if command == "stop_recording":
            await self._stop_recording(connection_id, operator_agent)
            return
        if command in ("reset_native_dialogue", "end_native_dialogue"):
            await self._reset_native_dialogue(connection_id, data)
            return
        if command == "ping":
            await self._send_json(connection_id, {"type": "pong"})

    async def _start_recording(self, connection_id: int, data: dict[str, Any]) -> None:
        """Reset the connection buffers and capture the mode and optional pilot image."""
        conn = self.active_connections[connection_id]
        conn["audio_buffer"] = []
        conn["audio_bytes_buffer"] = []
        conn["is_speaking"] = True
        self._cancel_silence_finalize_task(conn)
        audio_config = conn["audio_config"]
        conn["sample_rate"] = _coerce_int(
            data.get("sample_rate") or audio_config.get("sample_rate"), 16000
        )
        conn["detect_empty_input"] = data.get("detect_empty_input") is True
        conn["speech_detected"] = False
        conn["recording_format"] = _coerce_str(
            data.get("format") or audio_config.get("format"), "pcm16"
        )
        conn["mime_type"] = _coerce_str(
            data.get("mime_type") or audio_config.get("mime_type"), ""
        )
        conn["channels"] = _coerce_int(
            data.get("channels") or audio_config.get("channels"), 1
        )
        conn["audio_config"] = {
            "sample_rate": conn["sample_rate"],
            "channels": conn["channels"],
            "format": conn["recording_format"],
            "mime_type": conn["mime_type"],
        }
        conn.pop("pilot_recording", None)
        conn.pop("discard_native_audio", None)
        if not await self._configure_native_recording(connection_id, conn, data):
            return
        conn.pop("native_committed", None)
        if "generation_mode" in data:
            conn.pop("pilot_history", None)
        elif data.get("multimodal") is True or "image" in data:
            try:
                image = (
                    omni_pilot.decode_image(data["image"]) if "image" in data else None
                )
                conn["pilot_recording"] = _PilotRecording(image=image)
            except ValueError:
                conn["pilot_recording"] = _PilotRecording(image=None, failed=True)
        else:
            conn.pop("pilot_history", None)
        logger.info(
            "Rozpoczęto nagrywanie: %s config=%s", connection_id, conn["audio_config"]
        )
        await self._send_json(
            connection_id, {"type": "recording_started", "status": "ok"}
        )

    async def _configure_native_recording(
        self, connection_id: int, conn: _ConnectionState, data: dict[str, Any]
    ) -> bool:
        """Confirm the requested native mode and bind it to the recording's model."""
        mode = None
        reason = None
        if conn.get("native_task") is not None:
            reason = "omni_native_busy"
        elif "generation_mode" in data:
            try:
                mode = omni_native_voice.parse_mode(data["generation_mode"])
                if (
                    mode is None
                    or conn["voice_mode"] != "direct"
                    or conn["channels"] != 1
                ):
                    raise ValueError("native voice requires Direct and mono")
                runtime = get_active_llm_runtime()
                if not omni_native_dialogue.native_dialogue_available(runtime):
                    reason = "omni_native_unavailable"
                else:
                    image = (
                        omni_pilot.decode_image(data["image"])
                        if "image" in data
                        else None
                    )
                    conn["pilot_recording"] = _PilotRecording(
                        image=image,
                        native_mode=mode,
                        native_runtime=runtime,
                        sample_rate=conn["sample_rate"],
                        recording_format=conn["recording_format"],
                        mime_type=conn["mime_type"],
                    )
            except (HTTPException, ValueError):
                reason = "omni_native_invalid_input"
        else:
            self._native_contexts.discard(connection_id)
        if reason is None:
            return True
        conn["is_speaking"] = False
        conn["discard_native_audio"] = True
        await self._native_voice_error(connection_id, reason, mode)
        return False

    async def _apply_audio_config(
        self, connection_id: int, data: dict[str, Any]
    ) -> None:
        conn = self.active_connections[connection_id]
        conn["audio_config"] = {
            "sample_rate": _coerce_int(data.get("sample_rate"), 16000),
            "channels": _coerce_int(data.get("channels"), 1),
            "format": _coerce_str(data.get("format"), "pcm16"),
            "mime_type": _coerce_str(data.get("mime_type"), ""),
        }
        if data.get("sample_rate"):
            conn["sample_rate"] = _coerce_int(data.get("sample_rate"), 16000)
        if data.get("format"):
            conn["recording_format"] = _coerce_str(data.get("format"), "pcm16")
        if data.get("mime_type"):
            conn["mime_type"] = _coerce_str(data.get("mime_type"), "")
        logger.info(
            "Ustawiono audio_config dla %s: %s", connection_id, conn["audio_config"]
        )
        await self._send_json(
            connection_id,
            {
                "type": "audio_config",
                "status": "ok",
                "config": conn["audio_config"],
            },
        )

    async def _apply_voice_mode(self, connection_id: int, data: dict[str, Any]) -> None:
        conn = self.active_connections[connection_id]
        voice_mode = _coerce_str(data.get("mode"), "standard")
        if voice_mode != "direct":
            await self._cancel_native_dialogue(connection_id, conn)
        conn["voice_mode"] = voice_mode
        logger.info("Ustawiono voice_mode dla %s: %s", connection_id, voice_mode)
        await self._send_json(
            connection_id,
            {
                "type": "voice_mode",
                "status": "ok",
                "mode": voice_mode,
            },
        )

    async def _stop_recording(self, connection_id: int, operator_agent) -> None:
        """Consume the pending recording using its selected voice path."""
        conn = self.active_connections[connection_id]
        conn["is_speaking"] = False
        self._cancel_silence_finalize_task(conn)
        logger.info(
            "Zakończono nagrywanie: %s (pcm_chunks=%s, encoded_chunks=%s, format=%s)",
            connection_id,
            len(conn["audio_buffer"]),
            len(conn["audio_bytes_buffer"]),
            conn["recording_format"],
        )
        if conn.get("discard_native_audio"):
            return
        pilot = conn.pop("pilot_recording", None)
        if pilot is not None:
            if pilot.native_mode is None:
                await self._finish_pilot_recording(connection_id, conn, pilot)
            else:
                chunks = conn["audio_bytes_buffer"]
                conn["audio_bytes_buffer"] = []
                task = asyncio.create_task(
                    self._finish_native_recording(connection_id, conn, pilot, chunks)
                )
                conn["native_task"] = task
                self._native_tasks.add(task)
                task.add_done_callback(self._native_tasks.discard)
            return
        if conn["audio_bytes_buffer"] and conn["recording_format"] != "pcm16":
            await self._process_encoded_audio_buffer(
                connection_id,
                conn["audio_bytes_buffer"],
                operator_agent,
                mime_type=_coerce_str(conn.get("mime_type"), ""),
            )
            conn["audio_bytes_buffer"] = []
            return
        if conn.get("detect_empty_input") and not conn["audio_buffer"]:
            await self._send_json(
                connection_id, {"type": "complete", "status": "no_transcript"}
            )
            return
        if conn["audio_buffer"]:
            await self._process_audio_buffer(
                connection_id,
                conn["audio_buffer"],
                operator_agent,
                sample_rate=_coerce_int(conn.get("sample_rate"), 16000),
            )
            conn["audio_buffer"] = []

    async def _native_voice_error(
        self, connection_id: int, reason: str, mode: NativeMode | None
    ) -> None:
        await self._send_json(
            connection_id,
            {
                "type": "error",
                "message": reason,
                "reason_code": reason,
                "multimodal": True,
                "generation_mode": mode,
            },
        )

    async def _reset_native_dialogue(
        self, connection_id: int, data: dict[str, Any]
    ) -> None:
        conn = self.active_connections[connection_id]
        if data["command"] == "end_native_dialogue":
            await self._cancel_native_dialogue(connection_id, conn)
            conn.pop("direct_history", None)
            conn.pop("direct_history_revision", None)
            conn.pop("direct_session_id", None)
            return
        cancel_id = data.get("cancel_id")
        if not isinstance(cancel_id, str) or not 1 <= len(cancel_id) <= 128:
            await self._cancel_native_dialogue(connection_id, conn)
            return
        if conn.get("native_saving") or conn.get("native_committed"):
            await self._drain_native_task(conn, cancel=False)
        cancelled = not conn.get("native_committed", False)
        if cancelled:
            await self._cancel_native_dialogue(connection_id, conn)
        if self.active_connections.get(connection_id) is not conn:
            return
        try:
            async with asyncio.timeout(_NATIVE_REPLY_SEND_TIMEOUT_SECONDS):
                await self._send_json(
                    connection_id,
                    {
                        "type": "native_dialogue_reset",
                        "cancel_id": cancel_id,
                        "cancelled": cancelled,
                    },
                    strict=True,
                )
        except (RuntimeError, OSError, WebSocketDisconnect):
            await self._close_native_delivery(connection_id, conn)

    async def _close_native_delivery(
        self, connection_id: int, conn: _ConnectionState | None
    ) -> None:
        if conn is None or self.active_connections.get(connection_id) is not conn:
            return
        self.active_connections.pop(connection_id)
        self._native_contexts.discard(connection_id)
        with suppress(RuntimeError, OSError, WebSocketDisconnect):
            async with asyncio.timeout(_NATIVE_SOCKET_CLOSE_TIMEOUT_SECONDS):
                await conn["websocket"].close(
                    code=1011, reason="native_reply_delivery_failed"
                )

    async def _drain_native_task(self, conn: _ConnectionState, *, cancel: bool) -> None:
        task = conn.get("native_task")
        if task is None:
            return
        if cancel and not conn.get("native_saving"):
            task.cancel()
        # A deadline must not cancel or forget an in-progress disk write.
        _, pending = await asyncio.wait((task,), timeout=_NATIVE_DRAIN_TIMEOUT_SECONDS)
        if pending:
            raise ModelWorkNotDrained()
        if conn.get("native_task") is task:
            conn.pop("native_task", None)

    async def _cancel_native_dialogue(
        self, connection_id: int, conn: _ConnectionState
    ) -> None:
        await self._drain_native_task(conn, cancel=True)
        conn.pop("native_committed", None)
        self._native_contexts.discard(connection_id)
        pilot = conn.get("pilot_recording")
        if pilot is not None and pilot.native_mode is not None:
            conn.pop("pilot_recording", None)
            conn["is_speaking"] = False
            conn["discard_native_audio"] = True
            conn["audio_bytes_buffer"] = []

    async def _native_pcm(
        self, pilot: _PilotRecording, chunks: list[bytes]
    ) -> tuple[bytes, int]:
        if pilot.failed or not chunks:
            raise NativeDialogueError("omni_native_invalid_input")
        if pilot.image is not None:
            await asyncio.to_thread(omni_pilot.validate_image, pilot.image)
        content = b"".join(chunks)
        if pilot.recording_format == "pcm16":
            pcm, rate = content, pilot.sample_rate
        else:
            media_type = pilot.mime_type.split(";", 1)[0].strip().lower()
            input_format = omni_native_voice.PILOT_AUDIO_FORMATS.get(media_type)
            if input_format is None:
                raise NativeDialogueError("omni_native_invalid_input")
            pcm, rate = await run_drainable_thread(
                decode_pilot_recording, content, input_format
            )
        if not 8000 <= rate <= 96000:
            raise NativeDialogueError("omni_native_invalid_input")
        validate_pcm(pcm, rate)
        return pcm, rate

    async def _finish_native_recording(
        self,
        connection_id: int,
        conn: _ConnectionState,
        pilot: _PilotRecording,
        chunks: list[bytes],
    ) -> None:
        mode, runtime = pilot.native_mode, pilot.native_runtime
        try:
            if mode is None or runtime is None:
                raise NativeDialogueError("omni_native_unavailable")
            await self._native_dialogue_turn(
                connection_id, conn, pilot, chunks, mode, runtime
            )
        except NativeDialogueError as exc:
            await self._native_voice_error(connection_id, exc.reason_code, mode)
        except HTTPException as exc:
            await self._native_voice_error(
                connection_id, omni_native_voice.error_code(exc), mode
            )
        except ValueError:
            await self._native_voice_error(
                connection_id, "omni_native_invalid_input", mode
            )
        except Exception:
            logger.exception("Native Omni voice turn failed")
            await self._native_voice_error(connection_id, "omni_native_failed", mode)
        finally:
            if conn.get("native_task") is asyncio.current_task():
                conn.pop("native_task", None)

    @staticmethod
    def _direct_history(
        conn: _ConnectionState, revision: SessionRevision
    ) -> list[HistoryMessage]:
        if conn.get("direct_history_revision") is not revision:
            conn.pop("direct_history", None)
            conn["direct_history_revision"] = revision
        return conn.get("direct_history", [])

    async def _native_dialogue_turn(
        self,
        connection_id: int,
        conn: _ConnectionState,
        pilot: _PilotRecording,
        chunks: list[bytes],
        mode: NativeMode,
        runtime: LLMRuntimeInfo,
    ) -> None:
        session_id = conn.setdefault(
            "direct_session_id", f"voice-direct-{uuid.uuid4()}"
        )
        store = get_session_store()
        revision = store.session_revision(session_id)
        pcm, rate = await self._native_pcm(pilot, chunks)
        rows = public_history(
            store.get_history(session_id, limit=omni_pilot.MAX_HISTORY_ROWS)
        )
        image, retained, _ = self._native_contexts.inputs(
            connection_id, runtime, mode, pilot.image, rows
        )
        history = [
            {"role": turn.role, "content": turn.content}
            for turn in self._direct_history(conn, revision)[
                -omni_pilot.MAX_HISTORY_ROWS :
            ]
        ] + retained
        await self._send_json(
            connection_id,
            {"type": "processing", "status": "thinking", "generation_mode": mode},
        )
        result = await omni_native_voice.run_turn(
            runtime, pcm, rate, image, history, mode
        )
        meta = {
            "multimodal": True,
            "generation_mode": mode,
            "pipeline_id": omni_native_voice.PIPELINE,
            "session_id": session_id,
            "has_image": image is not None,
            "generation_count": result.generation_count,
        }
        if result.no_speech:
            await self._send_json(
                connection_id, {"type": "complete", "no_speech": True, **meta}
            )
            return
        if not result.wav:
            raise NativeDialogueError("omni_native_failed")
        with wave.open(io.BytesIO(result.wav), "rb") as output:
            audio = np.frombuffer(output.readframes(output.getnframes()), dtype="<i2")
            output_rate = output.getframerate()
        conn["native_saving"] = True
        try:
            request_id = await omni_native_voice.persist_turn(
                store, session_id, mode, result.text, expected_revision=revision
            )
        except HTTPException:
            self._native_contexts.discard(connection_id)
            conn.pop("direct_history", None)
            raise
        finally:
            conn.pop("native_saving", None)
        conn["native_committed"] = True
        if self.active_connections.get(connection_id) is not conn:
            return
        if mode == "interleaved" and result.text:
            self._native_contexts.remember(
                connection_id,
                runtime,
                image,
                pcm,
                rate,
                result.text,
                request_id=request_id,
            )
        try:
            async with asyncio.timeout(_NATIVE_REPLY_SEND_TIMEOUT_SECONDS):
                await self._send_json(
                    connection_id,
                    {"type": "response_text", "text": result.text, **meta},
                    strict=True,
                )
                await self._send_audio(
                    connection_id, audio, sample_rate=output_rate, strict=True
                )
                await self._send_json(
                    connection_id,
                    {
                        "type": "complete",
                        "model_revision": result.model_revision,
                        "timings_ms": result.timings_ms,
                        "peak_reserved_mib": result.peak_reserved_mib,
                        **meta,
                    },
                    strict=True,
                )
        except (RuntimeError, OSError, WebSocketDisconnect):
            await self._close_native_delivery(connection_id, conn)

    async def _pilot_error(self, connection_id: int) -> None:
        await self._send_json(
            connection_id,
            {"type": "error", "message": "omni_pilot_failed", "multimodal": True},
        )

    async def _finish_pilot_recording(
        self, connection_id: int, conn: _ConnectionState, pilot: _PilotRecording
    ) -> None:
        """Validate a pilot turn, then send its grounded response and native speech."""
        chunks = conn["audio_bytes_buffer"]
        conn["audio_bytes_buffer"] = []
        if pilot.failed or not chunks:
            await self._pilot_error(connection_id)
            return
        runtime = omni_pilot.active_pilot_runtime()
        if runtime is None:
            await self._pilot_error(connection_id)
            return
        started = time.perf_counter()
        session_dir: Path | None = None
        try:
            if pilot.image is not None:
                await asyncio.to_thread(omni_pilot.validate_image, pilot.image)
            await self._send_json(
                connection_id, {"type": "processing", "status": "decode"}
            )
            if conn["recording_format"] == "pcm16":
                pcm, rate = b"".join(chunks), conn["sample_rate"]
            else:
                session_dir = await asyncio.to_thread(
                    self._persist_encoded_voice_session,
                    connection_id,
                    chunks,
                    conn["mime_type"],
                )
                pcm_data, rate = self._load_wav_int16(
                    session_dir / VOICE_SESSION_WAV_FILENAME
                )
                pcm = pcm_data.tobytes()
            if not 8000 <= rate <= 96000:
                raise ValueError("omni_pilot_invalid_sample_rate")
            validate_pcm(pcm, rate)
            history = conn.get("pilot_history", [])
            await self._send_json(
                connection_id, {"type": "processing", "status": "thinking"}
            )
            async with runtime_request_guard(
                request_kind="voice_omni_pilot",
                runtime_identity=compute_runtime_id("ollama", runtime.endpoint),
                provider="ollama",
                model=runtime.model_name,
            ):
                if omni_pilot.active_pilot_runtime() != runtime:
                    raise RuntimeError("omni_pilot_runtime_changed")
                endpoint = runtime.endpoint or ""
                show = await ollama_audio.require_local_capability(
                    endpoint, runtime.model_name, "speech"
                )
                if not ollama_audio.supports_omni_voice(show, "pl"):
                    raise RuntimeError("ollama_omni_voice_unavailable")
                result = await omni_pilot.answer(
                    runtime, pcm, rate, pilot.image, history
                )
                if result.no_speech:
                    await self._send_json(
                        connection_id,
                        {"type": "complete", "multimodal": True, "no_speech": True},
                    )
                    return
                wav = await ollama_audio.synthesize_speech(
                    endpoint,
                    runtime.model_name,
                    result.text,
                    voice=ollama_audio.OMNI_VOICES["pl"],
                )
            with wave.open(io.BytesIO(wav), "rb") as source:
                audio = np.frombuffer(
                    source.readframes(source.getnframes()), dtype="<i2"
                )
                output_rate = source.getframerate()
        except Exception:
            logger.exception("Multimodal voice turn failed")
            await self._pilot_error(connection_id)
            return

        conn["pilot_history"] = (
            history
            + omni_pilot.conversation_pair(result, has_image=pilot.image is not None)
        )[-omni_pilot.MAX_HISTORY_ROWS :]
        if session_dir is not None:
            self._update_voice_session_metadata(
                session_dir,
                {
                    "pipeline_id": "omni_pilot",
                    "has_image": pilot.image is not None,
                    "documentation_code": result.code,
                    "question": result.question,
                    "tool": result.tool,
                    "tool_status": result.tool_status,
                    "sources": result.sources,
                    "response_text": result.text,
                    "timings_ms": {"total_backend_ms": self._elapsed_ms(started)},
                },
            )
        await self._send_json(
            connection_id,
            {
                "type": "response_text",
                "text": result.text,
                "sources": result.sources,
                "question": result.question,
                "multimodal": True,
            },
        )
        await self._send_audio(connection_id, audio, sample_rate=output_rate)
        await self._send_json(connection_id, {"type": "complete", "multimodal": True})

    def _handle_audio_data(
        self, connection_id: int, audio_bytes: bytes, operator_agent
    ):
        """
        Obsługuje dane audio (blob).

        Args:
            connection_id: ID połączenia
            audio_bytes: Surowe dane audio
            operator_agent: Agent operatora
        """
        if self.resources_suspended or connection_id not in self.active_connections:
            return

        conn = self.active_connections[connection_id]
        if conn.get("discard_native_audio") or conn.get("native_task") is not None:
            return
        pilot = conn.get("pilot_recording")
        if pilot is not None:
            pilot.size += len(audio_bytes)
            if pilot.size > MAX_AUDIO_BYTES:
                pilot.failed = True
                conn["audio_bytes_buffer"] = []
            if not pilot.failed:
                conn["audio_bytes_buffer"].append(audio_bytes)
            return
        if conn.get("recording_format") != "pcm16":
            conn["audio_bytes_buffer"].append(audio_bytes)
            conn["speech_detected"] = True
            self._cancel_silence_finalize_task(conn)
            logger.debug(
                f"Odebrano encoded audio chunk: {len(audio_bytes)} B od {connection_id}"
            )
            return

        # Konwertuj bytes na numpy array
        # Zakładamy: 16-bit PCM, mono, 16kHz
        audio_data = np.frombuffer(audio_bytes, dtype=np.int16)
        logger.debug(
            f"Odebrano audio chunk: {audio_data.size} próbek od {connection_id}"
        )

        # Dodaj do bufora
        conn["audio_buffer"].append(audio_data)

        # Sprawdź VAD (czy użytkownik nadal mówi)
        is_voice = self._detect_voice_activity(audio_data)
        if is_voice:
            conn["speech_detected"] = True
            self._cancel_silence_finalize_task(conn)
        elif conn["is_speaking"] and conn["speech_detected"]:
            self._schedule_silence_finalize(
                connection_id,
                operator_agent,
                sample_rate=_coerce_int(conn.get("sample_rate"), 16000),
            )

    def _detect_voice_activity(self, audio_data: np.ndarray) -> bool:
        """
        Prosta detekcja aktywności głosowej na podstawie RMS.

        Args:
            audio_data: Fragment audio

        Returns:
            True jeśli wykryto głos
        """
        try:
            if audio_data.size == 0:
                return False

            # Oblicz RMS (Root Mean Square)
            rms = np.sqrt(np.mean(audio_data.astype(float) ** 2))

            # Normalizuj do 0-1
            normalized_rms = rms / 32768.0  # 16-bit audio max

            # Porównaj z progiem
            is_voice = normalized_rms > self.vad_threshold

            return bool(is_voice)

        except Exception:
            return False

    def _cancel_silence_finalize_task(self, conn: Any | None) -> None:
        if not conn:
            return
        task = conn.get("silence_finalize_task")
        if isinstance(task, asyncio.Task) and not task.done():
            task.cancel()
        conn["silence_finalize_task"] = None

    def _schedule_silence_finalize(
        self,
        connection_id: int,
        operator_agent,
        sample_rate: int = 16000,
    ) -> None:
        conn = self.active_connections.get(connection_id)
        if not conn:
            return
        existing_task = conn.get("silence_finalize_task")
        if isinstance(existing_task, asyncio.Task) and not existing_task.done():
            return

        async def finalize_after_silence() -> None:
            try:
                await asyncio.sleep(self.silence_duration)
                current = self.active_connections.get(connection_id)
                if (
                    not current
                    or not current["is_speaking"]
                    or not current["audio_buffer"]
                    or not current["speech_detected"]
                    or self._detect_voice_activity(current["audio_buffer"][-1])
                ):
                    return
                current["is_speaking"] = False
                audio_buffer = list(current["audio_buffer"])
                current["audio_buffer"] = []
                await self._process_audio_buffer(
                    connection_id,
                    audio_buffer,
                    operator_agent,
                    sample_rate=sample_rate,
                )
            finally:
                current = self.active_connections.get(connection_id)
                if current and current.get("silence_finalize_task") is task:
                    current["silence_finalize_task"] = None

        task = asyncio.create_task(finalize_after_silence())
        conn["silence_finalize_task"] = task

    def _connection_voice_mode(self, connection_id: int) -> str:
        conn = self.active_connections.get(connection_id)
        if not conn:
            return "standard"
        voice_mode = conn["voice_mode"]
        return str(voice_mode).strip() or "standard"

    def _voice_contract_payload(self, connection_id: int) -> dict[str, str]:
        mode = self._connection_voice_mode(connection_id)
        return {
            "execution_context": "direct"
            if mode == "direct"
            else VOICE_EXECUTION_CONTEXT,
            "history_scope": "connection" if mode == "direct" else VOICE_HISTORY_SCOPE,
            "voice_mode": mode,
        }

    def _multi_runtime_runtime_snapshot(self) -> dict[str, Any]:
        return self._multi_runtime_runtime_snapshot_with_meta(
            self._multi_runtime_daemon_snapshot_meta()
        )

    async def _multi_runtime_runtime_snapshot_live(self) -> dict[str, Any]:
        daemon_snapshot_meta = await self._refresh_multi_runtime_daemon_snapshot_meta()
        return self._multi_runtime_runtime_snapshot_with_meta(daemon_snapshot_meta)

    def _multi_runtime_runtime_snapshot_with_meta(
        self, daemon_snapshot_meta: dict[str, Any]
    ) -> dict[str, Any]:
        endpoint = _coerce_str(_multi_runtime_setting("GEMMA4_AUDIO_ENDPOINT", ""), "")
        log_path = _coerce_str(_multi_runtime_setting("GEMMA4_AUDIO_LOG_PATH", ""), "")
        pid_path = _coerce_str(_multi_runtime_setting("GEMMA4_AUDIO_PID_PATH", ""), "")
        return {
            "audio_runtime_provider": MULTI_RUNTIME_ID,
            "audio_runtime_model": _coerce_str(
                _multi_runtime_setting("GEMMA4_AUDIO_MODEL_ID", ""), ""
            ),
            "audio_runtime_endpoint": endpoint,
            "audio_runtime_enabled": bool(
                _multi_runtime_setting("GEMMA4_AUDIO_ENABLED", False)
            ),
            "audio_runtime_selected": self._multi_runtime_runtime_selected(),
            "audio_runtime_supports_audio": bool(
                _multi_runtime_setting("GEMMA4_AUDIO_SUPPORTS_AUDIO", True)
            ),
            "audio_runtime_supports_text": bool(
                _multi_runtime_setting("GEMMA4_AUDIO_SUPPORTS_TEXT", True)
            ),
            "audio_runtime_supports_image": True,
            "audio_runtime_supports_unified_multimodal_respond": True,
            "audio_runtime_runtime_mode": "processor_model",
            "audio_runtime_image_token_budget": _coerce_int(
                _multi_runtime_setting("GEMMA4_AUDIO_IMAGE_TOKEN_BUDGET", 280),
                280,
            ),
            "assistant_models": multi_runtime_available_models(role="assistant"),
            "audio_runtime_log_path": log_path,
            "audio_runtime_pid_path": pid_path,
            **daemon_snapshot_meta,
        }

    def _multi_runtime_daemon_snapshot_meta(self) -> dict[str, Any]:
        """Return cached snapshot metadata without blocking the event loop."""
        now = time.monotonic()
        cached_at = float(self._daemon_snapshot_meta_cache.get("captured_at") or 0.0)
        if now - cached_at > 3.0:
            if not self._schedule_multi_runtime_daemon_snapshot_meta_refresh():
                self._refresh_multi_runtime_daemon_snapshot_meta_sync()
        cached_payload = self._daemon_snapshot_meta_cache.get("payload")
        return dict(cached_payload) if isinstance(cached_payload, dict) else {}

    def _schedule_multi_runtime_daemon_snapshot_meta_refresh(self) -> bool:
        if self._daemon_snapshot_meta_refreshing:
            return True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False

        self._daemon_snapshot_meta_refreshing = True

        async def _refresh() -> None:
            try:
                await self._refresh_multi_runtime_daemon_snapshot_meta()
            finally:
                self._daemon_snapshot_meta_refreshing = False

        loop.create_task(_refresh())
        return True

    def _refresh_multi_runtime_daemon_snapshot_meta_sync(self) -> dict[str, Any]:
        origin = self._multi_runtime_service_origin()
        if not origin:
            return {}
        status_url = f"{origin}/v1/daemon/status"
        payload: dict[str, Any] = {}
        try:
            with httpx.Client(timeout=2.0) as client:
                response = client.get(status_url)
            response.raise_for_status()
            payload = self._parse_live_component_snapshot_meta(response.json())
        except Exception as exc:
            logger.debug(
                "Nie udało się pobrać live component snapshot metadata z %s: %s",
                status_url,
                exc,
            )
        self._daemon_snapshot_meta_cache = {
            "captured_at": time.monotonic(),
            "payload": payload,
        }
        return dict(payload)

    async def _refresh_multi_runtime_daemon_snapshot_meta(self) -> dict[str, Any]:
        origin = self._multi_runtime_service_origin()
        if not origin:
            return {}

        now = time.monotonic()
        cached_at = float(self._daemon_snapshot_meta_cache.get("captured_at") or 0.0)
        cached_payload = self._daemon_snapshot_meta_cache.get("payload")
        if now - cached_at <= 3.0 and isinstance(cached_payload, dict):
            return dict(cached_payload)

        status_url = f"{origin}/v1/daemon/status"
        payload: dict[str, Any] = {}
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                response = await client.get(status_url)
            response.raise_for_status()
            payload = self._parse_live_component_snapshot_meta(response.json())
        except Exception as exc:
            logger.debug(
                "Nie udało się pobrać live component snapshot metadata z %s: %s",
                status_url,
                exc,
            )

        self._daemon_snapshot_meta_cache = {
            "captured_at": now,
            "payload": payload,
        }
        return dict(payload)

    def _parse_live_component_snapshot_meta(self, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            return {}
        version = _coerce_str(data.get("component_snapshot_version"), "")
        timestamp_ms = _coerce_int(
            data.get("component_snapshot_timestamp_ms"),
            0,
        )
        return {
            "live_component_snapshot_version": version or None,
            "live_component_snapshot_timestamp_ms": (
                timestamp_ms if timestamp_ms > 0 else None
            ),
        }

    def _multi_runtime_service_origin(self) -> str:
        endpoint = _coerce_str(_multi_runtime_setting("GEMMA4_AUDIO_ENDPOINT", ""), "")
        if not endpoint:
            return ""
        endpoint = endpoint.rstrip("/")
        if endpoint.endswith("/v1"):
            return endpoint[:-3].rstrip("/")
        return endpoint

    def _multi_runtime_respond_url(self) -> str:
        origin = self._multi_runtime_service_origin()
        return f"{origin}/v1/respond" if origin else ""

    def _multi_runtime_transcribe_url(self) -> str:
        origin = self._multi_runtime_service_origin()
        return f"{origin}/audio/transcribe" if origin else ""

    def _multi_runtime_health_url(self) -> str:
        origin = self._multi_runtime_service_origin()
        return f"{origin}/health" if origin else ""

    def _multi_runtime_runtime_enabled(self) -> bool:
        return bool(_multi_runtime_setting("GEMMA4_AUDIO_ENABLED", False))

    def _multi_runtime_runtime_selected(self) -> bool:
        if not self._multi_runtime_runtime_enabled():
            return False
        try:
            runtime = get_active_llm_runtime()
            if is_multi_runtime(getattr(runtime, "provider", "")):
                return True
        except Exception:
            # Compatibility fallback for early bootstrap and partial runtime init.
            pass
        active_server = _coerce_str(_multi_runtime_setting("ACTIVE_LLM_SERVER", ""), "")
        return is_multi_runtime(active_server)

    def _voice_pipeline_mode(self, decoder_plan: dict[str, Any] | None = None) -> str:
        """Resolve voice pipeline contract for current runtime selection.

        Contract:
        - multi_runtime (Gemma4): native voice pipeline allowed.
        - ollama/vllm/onnx/other: always local intermediary STT -> LLM -> TTS.
        """
        decoder_plan = decoder_plan or self._resolve_audio_decoder_plan()
        return (
            "native_multi_runtime"
            if decoder_plan["effective"] == "gemma_native"
            else "intermediary_local_stt"
        )

    def _voice_route_profile(self) -> str:
        return _normalize_voice_route_profile(
            _multi_runtime_setting("VOICE_ROUTE_PROFILE", "auto")
        )

    def _audio_decoder_profile(self) -> str:
        return _normalize_audio_decoder_profile(
            _multi_runtime_setting("AUDIO_DECODER_PROFILE", "auto")
        )

    def _audio_decoder_chain(self) -> list[str]:
        route_profile = self._voice_route_profile()
        configured_chain = _parse_audio_decoder_chain(
            _multi_runtime_setting("AUDIO_DECODER_CHAIN", "")
        )
        if configured_chain:
            if route_profile in {"runtime_lokalny", "venom-agent"}:
                return [
                    item for item in configured_chain if item == "faster_whisper"
                ] or ["faster_whisper"]
            return configured_chain
        profile = self._audio_decoder_profile()
        if profile == "gemma_native":
            return (
                ["faster_whisper"]
                if route_profile in {"runtime_lokalny", "venom-agent"}
                else ["gemma_native"]
            )
        if profile == "faster_whisper":
            return ["faster_whisper"]
        if profile == "hybrid":
            return (
                ["faster_whisper"]
                if route_profile in {"runtime_lokalny", "venom-agent"}
                else ["gemma_native", "faster_whisper"]
            )
        if route_profile in {"runtime_lokalny", "venom-agent"}:
            return ["faster_whisper"]
        if self._multi_runtime_runtime_selected():
            return ["gemma_native", "faster_whisper"]
        return ["faster_whisper"]

    def _voice_route_runtime_config(self) -> dict[str, Any]:
        profile = self._voice_route_profile()
        decoder_profile = self._audio_decoder_profile()
        chain = self._audio_decoder_chain()
        return {
            "voice_route_profile": profile,
            "audio_decoder_profile": decoder_profile,
            "audio_decoder_chain": chain,
        }

    def _voice_route_contract_error(self) -> str:
        config = self._voice_route_runtime_config()
        profile = str(config["voice_route_profile"])
        chain = list(config["audio_decoder_chain"])
        if profile == "gemma4" and not chain:
            return (
                "voice route contract invalid: gemma4 requires non-empty audio "
                "decoder chain"
            )
        if profile == "gemma4" and chain[0] != "gemma_native":
            return (
                "voice route contract invalid: gemma4 requires gemma_native as "
                "the first decoder"
            )
        if profile in {"runtime_lokalny", "venom-agent"} and any(
            decoder != "faster_whisper" for decoder in chain
        ):
            return (
                f"voice route contract invalid: {profile} supports only "
                "faster_whisper decoder"
            )
        return ""

    def _build_audio_decoder_plan(
        self,
        *,
        chain: list[str],
        selected: str,
        effective: str,
        should_try_native: bool,
        fallback_reason: str,
    ) -> dict[str, Any]:
        return {
            "chain": chain,
            "selected": selected,
            "effective": effective,
            "should_try_native": should_try_native,
            "fallback_reason": fallback_reason,
        }

    def _resolve_audio_decoder_plan(self) -> dict[str, Any]:
        profile = self._voice_route_profile()
        runtime_selected = self._multi_runtime_runtime_selected()
        if profile == "chat_tekstowy":
            # Voice input should remain processable even when text-chat profile is staged.
            # We override to a safe decoder path instead of hard-failing the session.
            chain = (
                ["gemma_native", "faster_whisper"]
                if runtime_selected
                else ["faster_whisper"]
            )
            selected = chain[0]
            fallback_reason = (
                "voice input override: chat_tekstowy profile bypassed for "
                "audio transcription"
            )
            if selected == "gemma_native" and runtime_selected:
                return self._build_audio_decoder_plan(
                    chain=chain,
                    selected=selected,
                    effective="gemma_native",
                    should_try_native=True,
                    fallback_reason=fallback_reason,
                )
            return self._build_audio_decoder_plan(
                chain=chain,
                selected=selected,
                effective="faster_whisper",
                should_try_native=False,
                fallback_reason=fallback_reason,
            )

        contract_error = self._voice_route_contract_error()
        if contract_error:
            return self._build_audio_decoder_plan(
                chain=[],
                selected="",
                effective="none",
                should_try_native=False,
                fallback_reason=contract_error,
            )
        chain = self._audio_decoder_chain() or ["faster_whisper"]
        selected = chain[0]
        if selected == "gemma_native" and runtime_selected:
            return self._build_audio_decoder_plan(
                chain=chain,
                selected=selected,
                effective="gemma_native",
                should_try_native=True,
                fallback_reason="",
            )
        if selected == "gemma_native":
            return self._build_audio_decoder_plan(
                chain=chain,
                selected=selected,
                effective="faster_whisper",
                should_try_native=False,
                fallback_reason=self._voice_pipeline_fallback_reason(),
            )
        return self._build_audio_decoder_plan(
            chain=chain,
            selected=selected,
            effective="faster_whisper",
            should_try_native=False,
            fallback_reason="audio decoder profile forced faster_whisper",
        )

    async def _resolve_voice_input_decoder_plan(self) -> dict[str, Any]:
        """Select a decoder permitted by the route profile and runtime admission."""
        plan = self._resolve_audio_decoder_plan()
        guarded = await has_voice_providers()
        runtime = get_active_llm_runtime()
        # Admission understands nested host work; a snapshot can report our own
        # provider preparation as busy. Foreign experiment ownership still blocks
        # generation and leaves urgent commands on the independent STT path.
        native_audio = False
        if (
            runtime.provider == "ollama"
            # This model can report success with an unrelated transcription.
            and runtime.model_name.casefold() != _GEMMA4_12B_Q4_MODEL
            and plan.get("effective") == "faster_whisper"
            and (
                not is_gemma4_model_name(runtime.model_name)
                or ollama_audio.is_host_ollama(runtime)
            )
            and ollama_audio.allows_native_route(
                route_profile=self._voice_route_profile(),
                decoder_profile=self._audio_decoder_profile(),
                decoder_chain=str(_multi_runtime_setting("AUDIO_DECODER_CHAIN", "")),
            )
        ):
            try:
                with get_runtime_admission().operation(kind="voice_audio_selection"):
                    if runtime.model_name == ollama_audio.OMNI_MODEL_ID:
                        native_audio = ollama_audio.is_host_ollama(runtime)
                    else:
                        native_audio = await ollama_audio.supports_audio(
                            runtime.endpoint or "", runtime.model_name
                        )
            except RuntimeAdmissionError:
                pass
        if native_audio:
            return {
                **plan,
                "effective": "ollama_audio",
                "selected": "ollama_audio",
                "should_try_native": False,
                "guarded_voice": guarded,
                "fallback_reason": "",
            }
        if not guarded:
            return plan
        reason = "guarded conversation: host shared Whisper routes providers before generation"
        if plan.get("fallback_reason"):
            reason += f"; {plan['fallback_reason']}"
        return {
            **plan,
            "effective": "faster_whisper",
            "should_try_native": False,
            "guarded_voice": True,
            "fallback_reason": reason,
        }

    def _voice_pipeline_fallback_reason(self) -> str:
        active_server = ""
        try:
            runtime = get_active_llm_runtime()
            active_server = _coerce_str(getattr(runtime, "provider", ""), "")
        except Exception:
            active_server = _coerce_str(
                _multi_runtime_setting("ACTIVE_LLM_SERVER", ""), ""
            )
        if not active_server:
            return "native voice disabled: ACTIVE_LLM_SERVER is empty"
        return f"native voice disabled for active runtime: {active_server}"

    async def _multi_runtime_health_ok(self) -> bool:
        health_url = self._multi_runtime_health_url()
        if not health_url:
            return False
        try:
            timeout = httpx.Timeout(GEMMA4_AUDIO_HEALTH_TIMEOUT_SEC, connect=2.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.get(health_url)
            if response.status_code != 200:
                return False
            payload = response.json()
            status = str(payload.get("status") or "").strip().lower()
            return status in {"ok", "warming"}
        except Exception:
            return False

    async def _invoke_multi_runtime(
        self,
        wav_path: Path,
        connection_id: int,
    ) -> dict[str, Any]:
        respond_url = self._multi_runtime_respond_url()
        if not respond_url:
            raise RuntimeError("Gemma4 audio endpoint is not configured")

        prompt = (
            "Odpowiedz po polsku na wypowiedź użytkownika z nagrania. "
            "Jeśli to polecenie, wykonaj je krótko i bez dodatkowych komentarzy."
        )
        payload = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "audio", "path": str(wav_path.name)},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
            "task": "question",
            "system_prompt": _coerce_str(
                _multi_runtime_setting("SIMPLE_MODE_SYSTEM_PROMPT", ""), ""
            ),
            "max_new_tokens": _coerce_int(
                _multi_runtime_setting("GEMMA4_AUDIO_MAX_NEW_TOKENS", 128), 128
            ),
            "release_after_response": True,
        }

        timeout = httpx.Timeout(GEMMA4_AUDIO_REQUEST_TIMEOUT_SEC, connect=5.0)
        async with await anyio.open_file(wav_path, "rb") as audio_file:
            audio_bytes = await audio_file.read()
            audio_hash = hashlib.sha256(audio_bytes).hexdigest()
            files = {
                "audio": (wav_path.name, audio_bytes, "audio/wav"),
            }
            async with httpx.AsyncClient(timeout=timeout) as client:
                data = {
                    "request": json.dumps(payload, ensure_ascii=False),
                }
                response = await client.post(respond_url, data=data, files=files)

        if response.status_code >= 400:
            raise RuntimeError(
                f"Gemma4 audio runtime HTTP {response.status_code}: {response.text}"
            )

        data = response.json()
        transcription = _coerce_str(data.get("transcription"), "")
        transcription_used_for_generation = _coerce_str(
            data.get("transcription_used_for_generation"), ""
        )
        if not transcription:
            transcription = transcription_used_for_generation
        if not transcription:
            raise RuntimeError(
                "Gemma4 audio runtime returned an empty transcription in /v1/respond"
            )
        response_text = _coerce_str(data.get("text"), "")
        if not response_text:
            response_text = _coerce_str(data.get("response_text"), "")
        if not response_text:
            response_text = _coerce_str(data.get("generated_text"), "")
        if not response_text:
            message = data.get("message")
            if isinstance(message, dict):
                response_text = _coerce_str(message.get("content"), "")
        if not response_text:
            raise RuntimeError("Gemma4 audio runtime returned an empty response")

        return {
            "text": transcription,
            "transcription": transcription,
            "transcription_used_for_generation": (
                transcription_used_for_generation or transcription
            ),
            "response_text": response_text,
            "model": _coerce_str(
                data.get("model")
                or _multi_runtime_setting("GEMMA4_AUDIO_MODEL_ID", ""),
                "",
            ),
            "request_id": _coerce_str(
                data.get("request_id"),
                _coerce_str(data.get("trace_id"), ""),
            ),
            "trace_id": _coerce_str(
                data.get("trace_id"),
                _coerce_str(data.get("request_id"), ""),
            ),
            "audio_hash": audio_hash,
            "duration_ms": data.get("duration_ms"),
            "connection_id": connection_id,
            "reasoning_summary": data.get("reasoning_summary"),
            "reasoning_summary_status": data.get("reasoning_summary_status"),
            "raw_thinking_available": data.get("raw_thinking_available"),
            "emotion_label": data.get("emotion_label"),
            "emotion_confidence": data.get("emotion_confidence"),
            "emotion_source": data.get("emotion_source"),
            "execution_trace": data.get("execution_trace") or [],
            "selected_policy": data.get("selected_policy"),
            "selected_image_strategy": data.get("selected_image_strategy"),
            "retrieval_used": bool(data.get("retrieval_used", False)),
            "retrieval_context_items": data.get("retrieval_context_items"),
            "retrieval_route": data.get("retrieval_route"),
            "assistant_used": bool(data.get("assistant_used", False)),
            "economy_mode_activated": bool(data.get("economy_mode_activated", False)),
            "degradation_reasons": data.get("degradation_reasons") or [],
            "component_snapshot": data.get("component_snapshot") or [],
            "component_snapshot_timestamp_ms": data.get(
                "component_snapshot_timestamp_ms"
            ),
            "component_snapshot_version": data.get("component_snapshot_version"),
        }

    async def _process_native_multi_runtime_pipeline(
        self,
        connection_id: int,
        session_dir: Path,
        wav_path: Path,
        timings_ms: dict[str, float],
        total_started_at: float,
        operator_agent,
        *,
        decoder_selected: str = "gemma_native",
    ) -> bool:
        async with _voice_input_turn(
            conversation_id=session_dir.name,
            operator_access=self._voice_operator_access(connection_id),
        ):
            return await self._process_native_multi_runtime_in_turn(
                connection_id,
                session_dir,
                wav_path,
                timings_ms,
                total_started_at,
                operator_agent,
                decoder_selected=decoder_selected,
            )

    @staticmethod
    def _native_runtime_result_metadata(
        runtime_result: dict[str, Any],
    ) -> dict[str, Any]:
        """Project shared runtime-result metadata for successful and incomplete turns."""
        return {
            "execution_trace": runtime_result.get("execution_trace") or [],
            "selected_policy": runtime_result.get("selected_policy"),
            "selected_image_strategy": runtime_result.get("selected_image_strategy"),
            "retrieval_used": runtime_result.get("retrieval_used"),
            "retrieval_context_items": runtime_result.get("retrieval_context_items"),
            "retrieval_route": runtime_result.get("retrieval_route"),
            "assistant_used": runtime_result.get("assistant_used"),
            "economy_mode_activated": runtime_result.get("economy_mode_activated"),
            "degradation_reasons": runtime_result.get("degradation_reasons") or [],
            "component_snapshot": runtime_result.get("component_snapshot") or [],
            "component_snapshot_timestamp_ms": runtime_result.get(
                "component_snapshot_timestamp_ms"
            ),
            "component_snapshot_version": runtime_result.get(
                "component_snapshot_version"
            ),
        }

    @staticmethod
    def _native_runtime_success_metadata(
        runtime_result: dict[str, Any],
        *,
        transcription: str,
        response_text: str,
        decoder_selected: str,
        voice_mode: str,
        native_audio_ms: float,
    ) -> dict[str, Any]:
        insights = _build_voice_session_insights_payload(
            transcript=transcription,
            response=response_text,
            voice_mode=voice_mode,
            pipeline_id="multi_runtime_piper",
            **_multi_runtime_voice_flags(),
            raw_thinking_available=bool(
                runtime_result.get("raw_thinking_available", False)
            ),
        )
        return {
            "pipeline_id": "multi_runtime_piper",
            "audio_runtime_provider": MULTI_RUNTIME_ID,
            "audio_runtime_model": _coerce_str(runtime_result.get("model"), ""),
            "audio_input_status": "verified",
            "decoder_source": "multi_runtime",
            "decoder_selected": decoder_selected,
            "decoder_effective": "gemma_native",
            "decoder_fallback_reason": "",
            "fallback_reason": "",
            "request_id": _coerce_str(runtime_result.get("request_id"), ""),
            "trace_id": _coerce_str(runtime_result.get("trace_id"), ""),
            "audio_hash": _coerce_str(runtime_result.get("audio_hash"), ""),
            "transcription_used_for_generation": _coerce_str(
                runtime_result.get("transcription_used_for_generation"),
                "",
            )
            or transcription,
            "native_audio_ms": native_audio_ms,
            "transcription": transcription,
            "transcription_length": len(transcription or ""),
            "response_text": response_text,
            "response_length": len(response_text or ""),
            "conversation_provider_handled": False,
            **AudioStreamHandler._native_runtime_result_metadata(runtime_result),
            **insights,
        }

    async def _process_native_multi_runtime_in_turn(
        self,
        connection_id: int,
        session_dir: Path,
        wav_path: Path,
        timings_ms: dict[str, float],
        total_started_at: float,
        operator_agent,
        *,
        decoder_selected: str = "gemma_native",
    ) -> bool:
        turn = current_conversation_context()
        if turn is None or turn.actor != "voice":
            raise RuntimeError("voice_context_required")
        if await has_voice_providers():
            return False
        if not self._multi_runtime_runtime_selected():
            return False
        if not await self._ensure_native_audio_engine_available(connection_id):
            return False

        snapshot = await self._multi_runtime_runtime_snapshot_live()
        if not await self._multi_runtime_health_ok():
            logger.warning(
                "multi_runtime health precheck failed for connection_id=%s; attempting native pipeline anyway",
                connection_id,
            )

        await self._send_json(
            connection_id, {"type": "processing", "status": "native_audio"}
        )

        async with runtime_request_guard(
            request_kind="voice_native_runtime",
            runtime_identity=compute_runtime_id(
                MULTI_RUNTIME_ID, snapshot.get("audio_runtime_endpoint")
            )
            if snapshot.get("audio_runtime_endpoint")
            else None,
            provider=MULTI_RUNTIME_ID,
            model=_coerce_str(snapshot.get("audio_runtime_model"), ""),
        ):
            native_started_at = time.perf_counter()
            try:
                runtime_result = await self._invoke_multi_runtime(
                    wav_path, connection_id
                )
            except Exception as exc:
                timings_ms["native_audio_ms"] = self._elapsed_ms(native_started_at)
                self._persist_native_runtime_failure(
                    connection_id=connection_id,
                    session_dir=session_dir,
                    snapshot=snapshot,
                    timings_ms=timings_ms,
                    operator_agent=operator_agent,
                    decoder_selected=decoder_selected,
                )
                logger.warning(
                    "Gemma4 audio runtime failed for connection_id=%s: %s",
                    connection_id,
                    exc,
                )
                await self._send_json(
                    connection_id,
                    {
                        "type": "error",
                        "message": "Gemma4 native audio pipeline failed. Check runtime status.",
                    },
                )
                return False

            timings_ms["native_audio_ms"] = self._elapsed_ms(native_started_at)
            transcription = _coerce_str(
                runtime_result.get("transcription"), ""
            ) or _coerce_str(runtime_result.get("text"), "")
            response_text = _coerce_str(runtime_result.get("response_text"), "")
            # Combined runtime output is never forwarded to actuating providers.
            if not transcription or not response_text:
                self._persist_native_runtime_incomplete_result(
                    connection_id=connection_id,
                    session_dir=session_dir,
                    snapshot=snapshot,
                    timings_ms=timings_ms,
                    runtime_result=runtime_result,
                    transcription=transcription,
                    response_text=response_text,
                    operator_agent=operator_agent,
                    decoder_selected=decoder_selected,
                )
                await self._send_json(
                    connection_id,
                    {
                        "type": "error",
                        "message": "Gemma4 native audio pipeline returned an incomplete result.",
                    },
                )
                return False
            self._update_voice_session_metadata(
                session_dir,
                {
                    **snapshot,
                    **self._native_runtime_success_metadata(
                        runtime_result,
                        transcription=transcription,
                        response_text=response_text,
                        decoder_selected=decoder_selected,
                        voice_mode=self._connection_voice_mode(connection_id),
                        native_audio_ms=timings_ms["native_audio_ms"],
                    ),
                    "timings_ms": timings_ms,
                    "runtime": self._build_runtime_metadata(operator_agent),
                    **self._voice_contract_payload(connection_id),
                },
            )

        await self._send_json(
            connection_id,
            {"type": "transcription", "text": transcription, "confidence": 1.0},
        )
        await self._send_json(
            connection_id, {"type": "response_text", "text": response_text}
        )
        await self._send_json(connection_id, {"type": "processing", "status": "tts"})

        tts_started_at = time.perf_counter()
        audio_engine = self.audio_engine
        if audio_engine is None:
            raise RuntimeError("audio_engine_unavailable")
        audio_response = await audio_engine.speak(response_text)
        timings_ms["tts_ms"] = self._elapsed_ms(tts_started_at)
        timings_ms["total_backend_ms"] = self._elapsed_ms(total_started_at)
        self._update_voice_session_metadata(
            session_dir,
            {
                "timings_ms": timings_ms,
                "runtime": self._build_runtime_metadata(operator_agent),
                "pipeline_id": "multi_runtime_piper",
            },
        )

        if audio_response is not None:
            await self._send_audio(connection_id, audio_response)

        await self._send_json(connection_id, {"type": "complete"})
        return True

    async def _ensure_native_audio_engine_available(self, connection_id: int) -> bool:
        if self.audio_engine:
            return True
        logger.error("AudioEngine nie jest dostępny dla natywnego toru multi_runtime")
        await self._send_json(
            connection_id,
            {
                "type": "error",
                "message": "Audio engine not available for native multi_runtime pipeline",
            },
        )
        return False

    def _base_native_runtime_metadata(
        self,
        *,
        snapshot: dict[str, Any],
        connection_id: int,
        timings_ms: dict[str, float],
        operator_agent,
        decoder_selected: str = "gemma_native",
    ) -> dict[str, Any]:
        return {
            **snapshot,
            "pipeline_id": "multi_runtime_piper",
            "decoder_source": "multi_runtime",
            "decoder_selected": decoder_selected,
            "decoder_effective": "gemma_native",
            "decoder_fallback_reason": "",
            "fallback_reason": "",
            "native_audio_ms": timings_ms.get("native_audio_ms"),
            "timings_ms": timings_ms,
            "runtime": self._build_runtime_metadata(operator_agent),
            **self._voice_contract_payload(connection_id),
        }

    def _persist_native_runtime_failure(
        self,
        *,
        connection_id: int,
        session_dir: Path,
        snapshot: dict[str, Any],
        timings_ms: dict[str, float],
        operator_agent,
        decoder_selected: str = "gemma_native",
    ) -> None:
        payload = {
            **self._base_native_runtime_metadata(
                snapshot=snapshot,
                connection_id=connection_id,
                timings_ms=timings_ms,
                operator_agent=operator_agent,
                decoder_selected=decoder_selected,
            ),
            "audio_input_status": "failed",
            **_build_voice_session_insights_payload(
                transcript="",
                response="",
                voice_mode=self._connection_voice_mode(connection_id),
                pipeline_id="multi_runtime_piper",
                **_multi_runtime_voice_flags(),
                raw_thinking_available=False,
            ),
        }
        self._update_voice_session_metadata(session_dir, payload)

    def _persist_native_runtime_incomplete_result(
        self,
        *,
        connection_id: int,
        session_dir: Path,
        snapshot: dict[str, Any],
        timings_ms: dict[str, float],
        runtime_result: dict[str, Any],
        transcription: str,
        response_text: str,
        operator_agent,
        decoder_selected: str = "gemma_native",
    ) -> None:
        payload = {
            **self._base_native_runtime_metadata(
                snapshot=snapshot,
                connection_id=connection_id,
                timings_ms=timings_ms,
                operator_agent=operator_agent,
                decoder_selected=decoder_selected,
            ),
            "audio_input_status": "failed",
            "transcription": transcription,
            "transcription_length": len(transcription),
            "response_text": response_text,
            "response_length": len(response_text),
            **AudioStreamHandler._native_runtime_result_metadata(runtime_result),
            **_build_voice_session_insights_payload(
                transcript=transcription,
                response=response_text,
                voice_mode=self._connection_voice_mode(connection_id),
                pipeline_id="multi_runtime_piper",
                **_multi_runtime_voice_flags(),
                raw_thinking_available=bool(
                    runtime_result.get("raw_thinking_available", False)
                ),
            ),
        }
        self._update_voice_session_metadata(session_dir, payload)

    @staticmethod
    async def _transcribe_ollama_voice(
        runtime: LLMRuntimeInfo, wav_path: Path, *, native_speech: bool
    ) -> str | ollama_audio.OllamaAudioResponseError:
        endpoint = runtime.endpoint or ""
        async with runtime_request_guard(
            request_kind="voice_ollama_audio",
            provider="ollama",
            model=runtime.model_name,
            runtime_identity=compute_runtime_id("ollama", runtime.endpoint),
        ):
            if native_speech:
                show = await ollama_audio.require_local_capability(
                    endpoint, runtime.model_name, "audio"
                )
                if not ollama_audio.supports_omni_voice(show, "pl"):
                    raise RuntimeError("ollama_omni_voice_unavailable")
            try:
                return await ollama_audio.transcribe_audio(
                    endpoint, runtime.model_name, wav_path
                )
            except ollama_audio.OllamaAudioResponseError as exc:
                # The daemon finished its request despite the invalid ASR payload.
                return exc

    async def _process_ollama_voice_pipeline(
        self,
        *,
        connection_id: int,
        session_dir: Path,
        wav_path: Path,
        timings_ms: dict[str, float],
        total_started_at: float,
        operator_agent,
    ) -> bool:
        """Return false if the host can retry transcription through Whisper."""
        runtime = get_active_llm_runtime()
        native_speech = (
            runtime.model_name == ollama_audio.OMNI_MODEL_ID
            and ollama_audio.is_host_ollama(runtime)
        )
        pipeline_id = "ollama_omni_voice" if native_speech else "ollama_audio_llm_piper"
        started_at = time.perf_counter()
        try:
            transcription = await self._transcribe_ollama_voice(
                runtime, wav_path, native_speech=native_speech
            )
            if isinstance(transcription, ollama_audio.OllamaAudioResponseError):
                raise transcription
        except Exception as exc:
            invalid_asr = isinstance(exc, ollama_audio.OllamaAudioResponseError)
            can_retry = invalid_asr and not native_speech
            retry_with_whisper = can_retry and self.audio_engine is not None
            if retry_with_whisper and ollama_audio.is_host_ollama(runtime):
                timings_ms["ollama_stt_ms"] = self._elapsed_ms(started_at)
                logger.warning("Ollama ASR failed, using Whisper: {}", exc)
                return False
            self._update_voice_session_metadata(
                session_dir,
                {
                    "pipeline_id": pipeline_id,
                    "audio_input_status": "failed",
                    "decoder_source": "ollama",
                    "decoder_effective": "ollama_audio",
                },
            )
            raise
        timings_ms["stt_ms"] = self._elapsed_ms(started_at)
        self._update_voice_session_metadata(
            session_dir,
            {
                "pipeline_id": pipeline_id,
                "voice_pipeline_mode": "native_ollama_audio",
                "decoder_source": "ollama",
                "decoder_selected": "ollama_audio",
                "decoder_effective": "ollama_audio",
                "audio_input_status": "verified" if transcription else "empty",
                "audio_runtime_provider": "ollama",
                "audio_runtime_model": runtime.model_name,
                "transcription": transcription,
                "transcription_length": len(transcription),
                "timings_ms": timings_ms,
            },
        )
        await self._run_whisper_llm_pipeline(
            connection_id=connection_id,
            session_dir=session_dir,
            transcription=transcription,
            timings_ms=timings_ms,
            total_started_at=total_started_at,
            operator_agent=operator_agent,
            pipeline_id=pipeline_id,
            native_speech_runtime=runtime if native_speech else None,
        )
        return True

    async def _handle_decoder_plan_pre_stt(
        self,
        *,
        connection_id: int,
        session_dir: Path,
        wav_path: Path,
        timings_ms: dict[str, float],
        total_started_at: float,
        operator_agent,
        decoder_plan: dict[str, Any],
    ) -> bool:
        """Dispatch native decoder plans before falling back to shared STT."""
        if decoder_plan["effective"] == "ollama_audio":
            finished = await self._process_ollama_voice_pipeline(
                connection_id=connection_id,
                session_dir=session_dir,
                wav_path=wav_path,
                timings_ms=timings_ms,
                total_started_at=total_started_at,
                operator_agent=operator_agent,
            )
            if finished:
                return True
            decoder_plan.update(
                effective="faster_whisper",
                should_try_native=False,
                fallback_reason="ollama_asr_invalid_or_incomplete",
            )

        if decoder_plan["effective"] == "none":
            self._update_voice_session_metadata(
                session_dir,
                {
                    "pipeline_id": "none",
                    "audio_input_status": "failed",
                    "decoder_source": "none",
                    "decoder_effective": "none",
                    "decoder_fallback_reason": decoder_plan["fallback_reason"],
                    "fallback_reason": decoder_plan["fallback_reason"],
                },
            )
            await self._send_json(
                connection_id,
                {"type": "error", "message": decoder_plan["fallback_reason"]},
            )
            return True

        if not decoder_plan["should_try_native"]:
            self._update_voice_session_metadata(
                session_dir,
                {
                    "decoder_fallback_reason": decoder_plan["fallback_reason"],
                    "fallback_reason": decoder_plan["fallback_reason"],
                    "guarded_voice": decoder_plan.get("guarded_voice", False),
                },
            )

        if decoder_plan[
            "should_try_native"
        ] and await self._process_native_multi_runtime_pipeline(
            connection_id,
            session_dir,
            wav_path,
            timings_ms,
            total_started_at,
            operator_agent,
            decoder_selected=decoder_plan["selected"],
        ):
            return True
        return False

    @model_operation
    async def _process_audio_buffer(
        self,
        connection_id: int,
        audio_buffer: List[np.ndarray],
        operator_agent,
        sample_rate: int = 16000,
    ):
        async with _voice_input_turn(
            inherit=False, operator_access=self._voice_operator_access(connection_id)
        ):
            return await self._process_audio_buffer_in_turn(
                connection_id, audio_buffer, operator_agent, sample_rate=sample_rate
            )

    async def _process_audio_buffer_in_turn(
        self,
        connection_id: int,
        audio_buffer: List[np.ndarray],
        operator_agent,
        sample_rate: int = 16000,
    ):
        """
        Przetwarza bufor audio (STT -> Agent -> TTS).

        Args:
            connection_id: ID połączenia
            audio_buffer: Lista fragmentów audio
            operator_agent: Agent do przetwarzania
        """
        turn = current_conversation_context()
        if turn is None or turn.actor != "voice":
            raise RuntimeError("voice_context_required")
        decoder_plan = await self._resolve_voice_input_decoder_plan()
        if not decoder_plan.get("guarded_voice"):
            assert_runtime_request_allowed(request_kind="voice_chat")
        try:
            total_started_at = time.perf_counter()
            timings_ms: dict[str, float] = {}
            # Wyślij status
            await self._send_json(
                connection_id, {"type": "processing", "status": "stt"}
            )

            # Połącz wszystkie fragmenty
            full_audio = np.concatenate(audio_buffer)
            normalized_audio, audio_stats = self._normalize_recorded_audio(full_audio)
            session_dir = self._persist_voice_session(
                connection_id=connection_id,
                audio=normalized_audio,
                sample_rate=sample_rate,
                audio_stats=audio_stats,
            )
            route_config = self._voice_route_runtime_config()
            self._update_voice_session_metadata(
                session_dir,
                {
                    "conversation_id": turn.conversation_id,
                    "conversation_task_id": turn.task_id,
                    "runtime": self._build_runtime_metadata(operator_agent),
                    "voice_pipeline_mode": self._voice_pipeline_mode(decoder_plan),
                    "voice_route_profile": route_config["voice_route_profile"],
                    "audio_decoder_profile": route_config["audio_decoder_profile"],
                    "audio_decoder_chain": route_config["audio_decoder_chain"],
                    "decoder_selected": decoder_plan["selected"],
                    "decoder_effective": decoder_plan["effective"],
                    "guarded_voice": decoder_plan.get("guarded_voice", False),
                },
            )
            logger.info(f"Zapisano sesję audio: {session_dir}")

            if await self._handle_decoder_plan_pre_stt(
                connection_id=connection_id,
                session_dir=session_dir,
                wav_path=session_dir / VOICE_SESSION_WAV_FILENAME,
                timings_ms=timings_ms,
                total_started_at=total_started_at,
                operator_agent=operator_agent,
                decoder_plan=decoder_plan,
            ):
                return

            # STT
            if not self.audio_engine:
                logger.warning("AudioEngine nie jest dostępny")
                self._update_voice_session_metadata(
                    session_dir,
                    {
                        "pipeline_id": "whisper_llm_piper",
                        "audio_input_status": "failed",
                        "decoder_source": "faster_whisper",
                        "decoder_selected": decoder_plan["selected"],
                        "decoder_effective": "faster_whisper",
                        "decoder_fallback_reason": decoder_plan["fallback_reason"],
                        "fallback_reason": decoder_plan["fallback_reason"],
                    },
                )
                await self._send_json(
                    connection_id,
                    {
                        "type": "error",
                        "message": "Audio engine not available",
                    },
                )
                return

            stt_started_at = time.perf_counter()
            try:
                transcription = await self.audio_engine.transcribe_checked(
                    normalized_audio,
                    language="pl",
                    sample_rate=sample_rate,
                )
            except Exception:
                self._update_voice_session_metadata(
                    session_dir,
                    {
                        "pipeline_id": "whisper_llm_piper",
                        "audio_input_status": "failed",
                        "decoder_source": "faster_whisper",
                        "decoder_selected": decoder_plan["selected"],
                        "decoder_effective": "faster_whisper",
                        "decoder_fallback_reason": decoder_plan["fallback_reason"],
                        "fallback_reason": decoder_plan["fallback_reason"],
                        "timings_ms": timings_ms,
                        "voice_mode": self._connection_voice_mode(connection_id),
                    },
                )
                raise
            timings_ms["stt_ms"] = self._elapsed_ms(stt_started_at)
            self._update_voice_session_metadata(
                session_dir,
                {
                    "pipeline_id": "whisper_llm_piper",
                    "transcription": transcription,
                    "transcription_length": len(transcription or ""),
                    "timings_ms": timings_ms,
                    "voice_mode": self._connection_voice_mode(connection_id),
                    "audio_input_status": (
                        "fallback"
                        if not decoder_plan["should_try_native"]
                        else "verified"
                    ),
                    "decoder_source": "faster_whisper",
                    "decoder_selected": decoder_plan["selected"],
                    "decoder_effective": "faster_whisper",
                    "decoder_fallback_reason": decoder_plan["fallback_reason"],
                    "runtime_log_path": _coerce_str(
                        _multi_runtime_setting("GEMMA4_AUDIO_LOG_PATH", ""), ""
                    ),
                },
            )

            await self._run_whisper_llm_pipeline(
                connection_id=connection_id,
                session_dir=session_dir,
                transcription=transcription,
                timings_ms=timings_ms,
                total_started_at=total_started_at,
                operator_agent=operator_agent,
                empty_agent_response_log_suffix="",
            )

        except Exception as e:
            logger.error(f"Błąd podczas przetwarzania bufora audio: {e}")
            await self._send_json(connection_id, {"type": "error", "message": str(e)})

    @model_operation
    async def _process_encoded_audio_buffer(
        self,
        connection_id: int,
        audio_chunks: List[bytes],
        operator_agent,
        mime_type: str = "",
    ):
        async with _voice_input_turn(
            inherit=False, operator_access=self._voice_operator_access(connection_id)
        ):
            return await self._process_encoded_audio_buffer_in_turn(
                connection_id, audio_chunks, operator_agent, mime_type=mime_type
            )

    async def _process_encoded_audio_buffer_in_turn(
        self,
        connection_id: int,
        audio_chunks: List[bytes],
        operator_agent,
        mime_type: str = "",
    ):
        """Przetwarza nagranie z MediaRecorder przez ffmpeg -> WAV -> STT."""
        turn = current_conversation_context()
        if turn is None or turn.actor != "voice":
            raise RuntimeError("voice_context_required")
        decoder_plan = await self._resolve_voice_input_decoder_plan()
        if not decoder_plan.get("guarded_voice"):
            assert_runtime_request_allowed(request_kind="voice_chat")
        try:
            total_started_at = time.perf_counter()
            timings_ms: dict[str, float] = {}
            await self._send_json(
                connection_id, {"type": "processing", "status": "decode"}
            )
            decode_started_at = time.perf_counter()
            session_dir = await asyncio.to_thread(
                self._persist_encoded_voice_session,
                connection_id,
                audio_chunks,
                mime_type,
            )
            timings_ms["decode_ms"] = self._elapsed_ms(decode_started_at)
            wav_path = session_dir / VOICE_SESSION_WAV_FILENAME
            normalize_started_at = time.perf_counter()
            audio, sample_rate = self._load_wav_int16(wav_path)
            # A tap or digital silence should never be amplified and sent to Omni.
            connection = self.active_connections.get(connection_id)
            if (
                connection is not None
                and connection.get("detect_empty_input")
                and (
                    audio.size < sample_rate * MIN_VOICE_SESSION_DURATION_SEC
                    or np.max(np.abs(audio.astype(np.int32)), initial=0) <= 16
                )
            ):
                await self._send_json(
                    connection_id, {"type": "complete", "status": "no_transcript"}
                )
                return
            audio, audio_stats = self._normalize_recorded_audio(audio)
            self._write_wav(wav_path, audio, sample_rate)
            timings_ms["normalize_ms"] = self._elapsed_ms(normalize_started_at)
            route_config = self._voice_route_runtime_config()
            self._update_voice_session_metadata(
                session_dir,
                {
                    "conversation_id": turn.conversation_id,
                    "conversation_task_id": turn.task_id,
                    **audio_stats,
                    "sample_rate": sample_rate,
                    "samples": int(audio.size),
                    "duration_sec": float(audio.size / sample_rate)
                    if sample_rate
                    else 0.0,
                    "timings_ms": timings_ms,
                    "runtime": self._build_runtime_metadata(operator_agent),
                    "voice_mode": self._connection_voice_mode(connection_id),
                    "voice_pipeline_mode": self._voice_pipeline_mode(decoder_plan),
                    "voice_route_profile": route_config["voice_route_profile"],
                    "audio_decoder_profile": route_config["audio_decoder_profile"],
                    "audio_decoder_chain": route_config["audio_decoder_chain"],
                    "decoder_selected": decoder_plan["selected"],
                    "decoder_effective": decoder_plan["effective"],
                    "guarded_voice": decoder_plan.get("guarded_voice", False),
                },
            )
            logger.info(f"Zapisano sesję audio MediaRecorder: {session_dir}")

            if await self._handle_decoder_plan_pre_stt(
                connection_id=connection_id,
                session_dir=session_dir,
                wav_path=wav_path,
                timings_ms=timings_ms,
                total_started_at=total_started_at,
                operator_agent=operator_agent,
                decoder_plan=decoder_plan,
            ):
                return

            if not self.audio_engine:
                logger.warning("AudioEngine nie jest dostępny")
                self._update_voice_session_metadata(
                    session_dir,
                    {
                        "pipeline_id": "whisper_llm_piper",
                        "audio_input_status": "failed",
                        "decoder_source": "faster_whisper",
                        "decoder_selected": decoder_plan["selected"],
                        "decoder_effective": "faster_whisper",
                        "decoder_fallback_reason": decoder_plan["fallback_reason"],
                        "fallback_reason": decoder_plan["fallback_reason"],
                        "timings_ms": timings_ms,
                    },
                )
                await self._send_json(
                    connection_id,
                    {"type": "error", "message": "Audio engine not available"},
                )
                return

            await self._send_json(
                connection_id, {"type": "processing", "status": "stt"}
            )
            stt_started_at = time.perf_counter()
            try:
                transcription = await self.audio_engine.transcribe_checked(
                    audio, language="pl", sample_rate=sample_rate
                )
            except Exception:
                self._update_voice_session_metadata(
                    session_dir,
                    {
                        "pipeline_id": "whisper_llm_piper",
                        "audio_input_status": "failed",
                        "decoder_source": "faster_whisper",
                        "decoder_selected": decoder_plan["selected"],
                        "decoder_effective": "faster_whisper",
                        "decoder_fallback_reason": decoder_plan["fallback_reason"],
                        "fallback_reason": decoder_plan["fallback_reason"],
                        "timings_ms": timings_ms,
                    },
                )
                raise
            timings_ms["stt_ms"] = self._elapsed_ms(stt_started_at)
            self._update_voice_session_metadata(
                session_dir,
                {
                    "pipeline_id": "whisper_llm_piper",
                    "transcription": transcription,
                    "transcription_length": len(transcription or ""),
                    "timings_ms": timings_ms,
                    "audio_input_status": (
                        "fallback"
                        if not decoder_plan["should_try_native"]
                        else "verified"
                    ),
                    "decoder_source": "faster_whisper",
                    "decoder_selected": decoder_plan["selected"],
                    "decoder_effective": "faster_whisper",
                    "decoder_fallback_reason": decoder_plan["fallback_reason"],
                    "runtime_log_path": _coerce_str(
                        _multi_runtime_setting("GEMMA4_AUDIO_LOG_PATH", ""), ""
                    ),
                },
            )

            await self._run_whisper_llm_pipeline(
                connection_id=connection_id,
                session_dir=session_dir,
                transcription=transcription,
                timings_ms=timings_ms,
                total_started_at=total_started_at,
                operator_agent=operator_agent,
                empty_agent_response_log_suffix=" (encoded)",
            )
        except Exception as e:
            logger.error(f"Błąd podczas przetwarzania encoded audio: {e}")
            await self._send_json(connection_id, {"type": "error", "message": str(e)})

    def _voice_operator_access(self, connection_id: int) -> bool:
        connection = self.active_connections.get(connection_id)
        return connection is not None and connection.get("operator_access") is True

    async def _reply_to_voice_transcript(
        self,
        connection_id: int,
        transcription: str,
        *,
        operator_agent: object | None,
        runtime_metadata: dict[str, Any],
        session_dir: Path,
        pipeline_id: str,
    ) -> str:
        if self._connection_voice_mode(connection_id) == "direct":
            from venom_core.services.direct_voice import complete_direct_turn

            connection = self.active_connections[connection_id]
            session_id = connection.setdefault(
                "direct_session_id", f"voice-direct-{uuid.uuid4()}"
            )
            revision = get_session_store().session_revision(session_id)
            response_text, history = await complete_direct_turn(
                transcription,
                self._direct_history(connection, revision),
                session_id=session_id,
            )
            connection["direct_history"] = history
            return response_text

        voice_context = _build_voice_session_insights_payload(
            transcript=transcription,
            response="",
            voice_mode=self._connection_voice_mode(connection_id),
            pipeline_id=pipeline_id,
            **_multi_runtime_voice_flags(),
            raw_thinking_available=False,
        )
        voice_context.update(
            {
                "execution_context": VOICE_EXECUTION_CONTEXT,
                "history_scope": VOICE_HISTORY_SCOPE,
            }
        )
        return await _invoke_operator_agent(
            operator_agent,
            transcription,
            mode=self._connection_voice_mode(connection_id),
            voice_context=voice_context,
            conversation_id=session_dir.name,
            legacy_guard=runtime_request_guard(
                request_kind="voice_fallback_llm",
                provider=_coerce_str(runtime_metadata.get("llm_provider"), ""),
                model=_coerce_str(runtime_metadata.get("llm_model"), ""),
            ),
        )

    async def _synthesize_native_voice(
        self, runtime: LLMRuntimeInfo, text: str
    ) -> bytes | None:
        try:
            async with runtime_request_guard(
                request_kind="voice_ollama_audio",
                provider="ollama",
                model=runtime.model_name,
                runtime_identity=compute_runtime_id("ollama", runtime.endpoint),
            ):
                if get_active_llm_runtime() != runtime:
                    return None
                return await ollama_audio.synthesize_speech(
                    runtime.endpoint or "",
                    runtime.model_name,
                    text,
                    voice=ollama_audio.OMNI_VOICES["pl"],
                )
        except HTTPException as exc:
            if exc.status_code != 409 or not isinstance(exc.detail, dict):
                raise
            code = exc.detail.get("code")
            if code in ("runtime_switch_in_progress", "runtime_changed_while_waiting"):
                return None
            raise

    async def _run_whisper_llm_pipeline(
        self,
        *,
        connection_id: int,
        session_dir: Path,
        transcription: str,
        timings_ms: dict[str, float],
        total_started_at: float,
        operator_agent: object | None,
        empty_agent_response_log_suffix: str = "",
        pipeline_id: str = "whisper_llm_piper",
        native_speech_runtime: LLMRuntimeInfo | None = None,
    ) -> None:
        """Run shared whisper->agent->tts pipeline for PCM and encoded audio."""
        if not transcription:
            await self._send_json(
                connection_id,
                {"type": "transcription", "text": "", "confidence": 0.0},
            )
            await self._send_json(
                connection_id, {"type": "complete", "status": "no_transcript"}
            )
            return

        await self._send_json(
            connection_id,
            {"type": "transcription", "text": transcription, "confidence": 1.0},
        )
        await self._send_json(
            connection_id, {"type": "processing", "status": "thinking"}
        )
        agent_started_at = time.perf_counter()
        runtime_metadata = self._build_runtime_metadata(operator_agent)
        response_text = await self._reply_to_voice_transcript(
            connection_id,
            transcription,
            operator_agent=operator_agent,
            runtime_metadata=runtime_metadata,
            session_dir=session_dir,
            pipeline_id=pipeline_id,
        )
        timings_ms["llm_ms"] = self._elapsed_ms(agent_started_at)
        self._update_voice_session_metadata(
            session_dir,
            {
                "pipeline_id": pipeline_id,
                "response_text": response_text,
                "response_length": len(response_text or ""),
                **_build_voice_session_insights_payload(
                    transcript=transcription,
                    response=response_text,
                    voice_mode=self._connection_voice_mode(connection_id),
                    pipeline_id=pipeline_id,
                    **_multi_runtime_voice_flags(),
                    raw_thinking_available=False,
                ),
                "timings_ms": timings_ms,
                # In fallback whisper->LLM path, this pair must reflect the LLM that
                # actually generated the response, not the native multi_runtime daemon.
                "audio_runtime_provider": runtime_metadata.get("llm_provider"),
                "audio_runtime_model": runtime_metadata.get("llm_model"),
                "runtime": runtime_metadata,
                **self._voice_contract_payload(connection_id),
            },
        )
        if not response_text:
            if operator_agent is None:
                await self._send_json(connection_id, {"type": "complete"})
                return
            logger.warning(
                "Agent zwrócił pustą odpowiedź dla connection_id=%s%s",
                connection_id,
                empty_agent_response_log_suffix,
            )
            await self._send_json(
                connection_id,
                {
                    "type": "error",
                    "message": "Agent returned empty response. Check runtime status.",
                },
            )
            return

        await self._send_json(
            connection_id, {"type": "response_text", "text": response_text}
        )
        await self._send_json(connection_id, {"type": "processing", "status": "tts"})
        audio_engine = self.audio_engine
        if audio_engine is None and native_speech_runtime is None:
            logger.warning("Brak audio_engine podczas etapu TTS; pomijam speak().")
            await self._send_json(connection_id, {"type": "complete"})
            return
        tts_started_at = time.perf_counter()
        audio_response = None
        sample_rate = None
        wav = (
            await self._synthesize_native_voice(native_speech_runtime, response_text)
            if native_speech_runtime is not None
            else None
        )
        if wav is not None:
            with wave.open(io.BytesIO(wav), "rb") as source:
                audio_response = np.frombuffer(
                    source.readframes(source.getnframes()), dtype="<i2"
                )
                sample_rate = source.getframerate()
        elif audio_engine is not None:
            audio_response = await audio_engine.speak(response_text)
        timings_ms["tts_ms"] = self._elapsed_ms(tts_started_at)
        timings_ms["total_backend_ms"] = self._elapsed_ms(total_started_at)
        self._update_voice_session_metadata(
            session_dir,
            {
                "timings_ms": timings_ms,
                "runtime": self._build_runtime_metadata(operator_agent),
            },
        )
        if audio_response is not None:
            if sample_rate is None:
                await self._send_audio(connection_id, audio_response)
            else:
                await self._send_audio(
                    connection_id, audio_response, sample_rate=sample_rate
                )

        await self._send_json(connection_id, {"type": "complete"})

    def _persist_encoded_voice_session(
        self,
        connection_id: int,
        encoded_audio: bytes | list[bytes],
        mime_type: str = "",
    ) -> Path:
        """Zapisuje oryginalne MediaRecorder audio i dekoduje je do WAV 16 kHz."""
        session_dir = _create_voice_session_dir(connection_id)
        session_id = session_dir.name

        original_suffix = ".webm" if "webm" in mime_type.lower() else ".bin"
        original_path = session_dir / f"original{original_suffix}"
        with open(original_path, "wb") as original_file:
            if isinstance(encoded_audio, (bytes, bytearray, memoryview)):
                original_file.write(bytes(encoded_audio))
            else:
                for chunk in encoded_audio:
                    original_file.write(chunk)
        wav_path = session_dir / VOICE_SESSION_WAV_FILENAME

        decode_media_recording(original_path, wav_path)

        audio, sample_rate = self._load_wav_int16(wav_path)
        metadata = {
            "session_id": session_id,
            "connection_id": connection_id,
            "input_format": "mediarecorder",
            "mime_type": mime_type,
            "original_path": str(original_path),
            "sample_rate": sample_rate,
            "samples": int(audio.size),
            "duration_sec": float(audio.size / sample_rate) if sample_rate else 0.0,
            "created_at": datetime.now(UTC).isoformat(),
            "wav_path": str(wav_path),
            "gain_applied": 1.0,
            "peak_before_normalization": 0.0,
            "dc_offset": 0.0,
        }
        self._update_voice_session_metadata(session_dir, metadata)
        return session_dir

    def _persist_voice_session(
        self,
        connection_id: int,
        audio: np.ndarray,
        sample_rate: int,
        audio_stats: dict[str, float] | None = None,
    ) -> Path:
        """Zapisuje surowe nagranie i zwraca katalog sesji."""
        session_dir = _create_voice_session_dir(connection_id)
        session_id = session_dir.name

        audio_int16 = np.asarray(audio)
        if audio_int16.dtype != np.int16:
            if np.issubdtype(audio_int16.dtype, np.floating):
                audio_int16 = np.clip(audio_int16 * 32768.0, -32768, 32767)
            audio_int16 = audio_int16.astype(np.int16, copy=False)

        wav_path = session_dir / VOICE_SESSION_WAV_FILENAME
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(audio_int16.tobytes())

        metadata = {
            "session_id": session_id,
            "connection_id": connection_id,
            "sample_rate": sample_rate,
            "samples": int(audio_int16.size),
            "duration_sec": float(audio_int16.size / sample_rate)
            if sample_rate
            else 0.0,
            "created_at": datetime.now(UTC).isoformat(),
            "wav_path": str(wav_path),
            "gain_applied": 1.0,
            "peak_before_normalization": 0.0,
            "dc_offset": 0.0,
        }
        if audio_stats:
            metadata.update(audio_stats)
        self._update_voice_session_metadata(session_dir, metadata)
        return session_dir

    def _load_wav_int16(self, wav_path: Path) -> tuple[np.ndarray, int]:
        """Wczytuje mono/stereo WAV jako int16 mono."""
        with wave.open(str(wav_path), "rb") as wf:
            channels = wf.getnchannels()
            sample_rate = wf.getframerate()
            audio = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
        if channels > 1 and audio.size:
            audio = audio.reshape(-1, channels).mean(axis=1).astype(np.int16)
        return audio, sample_rate

    def _write_wav(self, wav_path: Path, audio: np.ndarray, sample_rate: int) -> None:
        """Zapisuje PCM int16 mono do WAV."""
        audio_int16 = np.asarray(audio, dtype=np.int16)
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(audio_int16.tobytes())

    def _normalize_recorded_audio(
        self, audio: np.ndarray
    ) -> tuple[np.ndarray, dict[str, float]]:
        """Normalizuje pełne nagranie bez per-chunk artefaktów."""
        audio_int16 = np.asarray(audio, dtype=np.int16)
        if audio_int16.size == 0:
            return audio_int16, {"gain_applied": 1.0, "peak_before_normalization": 0.0}

        float_audio = audio_int16.astype(np.float32) / 32768.0
        dc_offset = float(np.mean(float_audio))
        float_audio = float_audio - dc_offset
        peak_before = float(np.max(np.abs(float_audio))) if float_audio.size else 0.0
        target_peak = 0.6
        gain = 1.0
        if peak_before > 0:
            gain = min(12.0, max(1.0, target_peak / peak_before))
            float_audio = np.clip(float_audio * gain, -1.0, 1.0)

        normalized = np.clip(float_audio * 32767.0, -32768, 32767).astype(np.int16)
        return normalized, {
            "gain_applied": float(gain),
            "peak_before_normalization": float(peak_before),
            "peak_after_normalization": float(np.max(np.abs(float_audio)))
            if float_audio.size
            else 0.0,
            "rms_before_normalization": float(
                np.sqrt(np.mean(np.square(audio_int16.astype(np.float32) / 32768.0)))
            )
            if audio_int16.size
            else 0.0,
            "rms_after_normalization": float(
                np.sqrt(np.mean(np.square(float_audio.astype(np.float32))))
            )
            if float_audio.size
            else 0.0,
            "dc_offset": float(dc_offset),
        }

    def _elapsed_ms(self, started_at: float) -> float:
        """Zwraca czas etapu w milisekundach, zaokrąglony dla metadanych UI."""
        return round((time.perf_counter() - started_at) * 1000.0, 1)

    def _build_runtime_metadata(self, operator_agent=None) -> dict[str, Any]:
        """Buduje snapshot runtime STT/LLM/TTS dla sesji głosowej."""
        audio_engine = self.audio_engine
        whisper = getattr(audio_engine, "whisper", None) if audio_engine else None
        voice = getattr(audio_engine, "voice", None) if audio_engine else None
        service_id = None
        if operator_agent is not None and hasattr(
            operator_agent, "_resolve_chat_service_id"
        ):
            try:
                service_id = operator_agent._resolve_chat_service_id()
            except Exception:
                service_id = None
        runtime_provider = _coerce_str(
            getattr(SETTINGS, "ACTIVE_LLM_SERVER", ""),
            "",
        )
        runtime_model = getattr(SETTINGS, "LLM_MODEL_NAME", None)
        try:
            runtime = get_active_llm_runtime()
            runtime_provider = _coerce_str(
                getattr(runtime, "provider", ""),
                runtime_provider,
            )
            runtime_model = getattr(runtime, "model_name", runtime_model)
        except Exception as exc:
            logger.debug(
                "Nie udało się pobrać live runtime dla metadata audio: %s",
                exc,
            )
        return {
            "stt_model": getattr(whisper, "model_size", None),
            "stt_device": getattr(whisper, "device", None),
            "stt_compute_type": getattr(whisper, "compute_type", None),
            "llm_service_id": service_id,
            "llm_provider": runtime_provider,
            "llm_model": runtime_model,
            "tts_model_path": getattr(voice, "model_path", None),
            "tts_fallback": getattr(voice, "is_fallback_mode", None),
            "tts_sample_rate": self._get_tts_sample_rate(),
            **self._multi_runtime_runtime_snapshot(),
        }

    def _update_voice_session_metadata(
        self, session_dir: Path, payload: dict[str, Any]
    ) -> None:
        """Dopisuje metadane do metadata.json."""
        metadata_path = session_dir / VOICE_SESSION_METADATA_FILENAME
        current: dict[str, Any] = {}
        if metadata_path.exists():
            try:
                current = json.loads(metadata_path.read_text(encoding="utf-8"))
            except Exception:
                current = {}
        current.update(payload)
        metadata_path.write_text(
            json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    async def _send_json(
        self, connection_id: int, data: dict[str, Any], *, strict: bool = False
    ) -> None:
        """
        Wysyła JSON przez WebSocket.

        Args:
            connection_id: ID połączenia
            data: Dane do wysłania
        """
        import json

        try:
            conn = self.active_connections.get(connection_id)
            if conn:
                await conn["websocket"].send_text(json.dumps(data))
            elif strict:
                raise WebSocketDisconnect(1006)
        except Exception as e:
            if strict:
                raise
            logger.error(f"Błąd podczas wysyłania JSON: {e}")

    async def _send_audio(
        self,
        connection_id: int,
        audio_data: np.ndarray,
        *,
        sample_rate: int | None = None,
        strict: bool = False,
    ):
        """
        Wysyła audio przez WebSocket.

        Args:
            connection_id: ID połączenia
            audio_data: Dane audio (numpy array)
        """
        try:
            conn = self.active_connections.get(connection_id)
            if conn:
                # Konwertuj do bytes
                audio_bytes = audio_data.tobytes()

                # Zakoduj jako base64 (dla JSON) lub wyślij bezpośrednio jako bytes
                # Tutaj używamy JSON dla prostoty
                import json

                message = {
                    "type": "audio_response",
                    "audio": base64.b64encode(audio_bytes).decode("utf-8"),
                    "sample_rate": sample_rate or self._get_tts_sample_rate(),
                    "format": "int16",
                    "channels": 1,
                    "bytes": len(audio_bytes),
                }

                await conn["websocket"].send_text(json.dumps(message))
            elif strict:
                raise WebSocketDisconnect(1006)

        except Exception as e:
            if strict:
                raise
            logger.error(f"Błąd podczas wysyłania audio: {e}")

    def _get_tts_sample_rate(self) -> int:
        """Zwraca sample rate ostatniej syntezy TTS."""
        voice = getattr(self.audio_engine, "voice", None) if self.audio_engine else None
        return int(getattr(voice, "output_sample_rate", 22050) or 22050)


# Singleton instance
audio_stream_handler: Optional[AudioStreamHandler] = None


def get_audio_stream_handler() -> AudioStreamHandler:
    """
    Pobiera globalną instancję AudioStreamHandler.

    Returns:
        AudioStreamHandler instance
    """
    global audio_stream_handler
    if audio_stream_handler is None:
        audio_stream_handler = AudioStreamHandler()
    return audio_stream_handler
