import asyncio
import base64
import io
import json
import os
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from fastapi import HTTPException

import venom_core.api.audio_stream as audio_stream_mod
from venom_core.api.audio_stream import AudioStreamHandler, get_audio_stream_handler
from venom_core.services import runtime_switch_gate as gate
from venom_core.services.session_store import SessionStore
from venom_core.utils.mode_contracts import (
    MODE_CONTRACTS,
    VOICE_EXECUTION_CONTEXT,
    VOICE_HISTORY_SCOPE,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_handler(**kwargs) -> AudioStreamHandler:
    """Return a fresh handler with no audio engine."""
    return AudioStreamHandler(audio_engine=None, **kwargs)


def _add_connection(handler: AudioStreamHandler, cid: int, is_speaking: bool = False):
    """Register a fake connection on the handler."""
    ws = MagicMock()
    ws.send_text = AsyncMock()
    ws.close = AsyncMock()
    handler.active_connections[cid] = {
        "websocket": ws,
        "audio_buffer": [],
        "audio_bytes_buffer": [],
        "is_speaking": is_speaking,
        "sample_rate": 16000,
        "channels": 1,
        "speech_detected": False,
        "recording_format": "pcm16",
        "mime_type": "",
        "audio_config": {},
        "voice_mode": "standard",
    }
    return ws


# ---------------------------------------------------------------------------
# Initialisation
# ---------------------------------------------------------------------------


def test_initialization_defaults():
    """Handler initialises with expected defaults."""
    handler = AudioStreamHandler()
    assert handler.audio_engine is None
    assert handler.vad_threshold == pytest.approx(0.5)
    assert handler.silence_duration == pytest.approx(1.5)
    assert handler.active_connections == {}


def test_initialization_custom_values():
    """Custom constructor arguments are stored correctly."""
    handler = AudioStreamHandler(vad_threshold=0.1, silence_duration=2.0)
    assert handler.vad_threshold == pytest.approx(0.1)
    assert handler.silence_duration == pytest.approx(2.0)


def test_get_status_reports_basic_state():
    """get_status returns state useful for UI and healthchecks."""
    handler = _make_handler(vad_threshold=0.2, silence_duration=1.0)
    cid = 42
    _add_connection(handler, cid, is_speaking=True)

    status = handler.get_status(operator_agent=object())

    assert status["enabled"] is False
    assert status["connected_clients"] == 1
    assert status["active_recordings"] == 1
    assert status["vad_threshold"] == pytest.approx(0.2)
    assert status["silence_duration"] == pytest.approx(1.0)
    assert status["operator_ready"] is True
    assert status["stt_backend"] is None
    assert status["tts_backend"] is None
    assert "dependencies" in status
    assert status["mode_contracts"] == MODE_CONTRACTS


def test_get_status_reports_loaded_backends_and_dependencies(monkeypatch):
    """get_status exposes backend metadata when the engine is ready."""
    handler = _make_handler()

    class DummyWhisper:
        model = object()
        model_size = "base"
        device = "cpu"

    class DummyVoice:
        voice = object()
        model_path = "/tmp/voice.onnx"
        is_fallback_mode = False

    handler.audio_engine = MagicMock()
    handler.audio_engine.whisper = DummyWhisper()
    handler.audio_engine.voice = DummyVoice()
    monkeypatch.setattr(
        audio_stream_mod.shutil, "which", lambda _name: "/usr/bin/ffmpeg"
    )
    monkeypatch.setattr(
        audio_stream_mod.importlib.util,
        "find_spec",
        lambda name: (
            object() if name in {"faster_whisper", "piper", "sounddevice"} else None
        ),
    )

    status = handler.get_status(operator_agent=object())

    assert status["enabled"] is True
    assert status["stt_backend"] == "faster-whisper"
    assert status["stt_ready"] is True
    assert status["tts_backend"] == "piper"
    assert status["tts_ready"] is True
    assert status["tts_fallback"] is False
    assert status["dependencies"] == {
        "ffmpeg": True,
        "faster_whisper": True,
        "piper": True,
        "sounddevice": True,
    }


def test_get_status_includes_live_component_snapshot_metadata(monkeypatch):
    """audio/status should expose live daemon snapshot metadata for voice UI parity checks."""
    handler = _make_handler()
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "GEMMA4_AUDIO_ENDPOINT",
        "http://localhost:8014/v1",
        raising=False,
    )

    class _Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "component_snapshot_version": "f5a5c0de1234abcd",
                "component_snapshot_timestamp_ms": 1_746_050_336_000,
            }

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url):
            assert url.endswith("/v1/daemon/status")
            return _Response()

    monkeypatch.setattr(audio_stream_mod.httpx, "Client", _Client)

    status = handler.get_status(operator_agent=object())

    assert status["live_component_snapshot_version"] == "f5a5c0de1234abcd"
    assert status["live_component_snapshot_timestamp_ms"] == 1_746_050_336_000


def test_coerce_str_returns_default_for_non_string_or_blank():
    assert audio_stream_mod._coerce_str(None, "fallback") == "fallback"
    assert audio_stream_mod._coerce_str("   ", "fallback") == "fallback"
    assert audio_stream_mod._coerce_str(" value ", "fallback") == "value"


def test_resolve_trace_inconsistent_flag_handles_partial_missing_transcription():
    assert (
        audio_stream_mod._resolve_trace_inconsistent_flag(  # noqa: SLF001
            metadata={},
            transcription="co to jest",
            transcription_used_for_generation="",
        )
        is True
    )
    assert (
        audio_stream_mod._resolve_trace_inconsistent_flag(  # noqa: SLF001
            metadata={},
            transcription="",
            transcription_used_for_generation="",
        )
        is False
    )


def test_multi_runtime_voice_flags_reflect_settings(monkeypatch):
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "GEMMA4_AUDIO_REASONING_SUMMARY_ENABLED",
        True,
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "GEMMA4_AUDIO_EMOTION_DETECTION_ENABLED",
        False,
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "GEMMA4_AUDIO_EMOTION_RESPONSE_STYLE_ENABLED",
        True,
        raising=False,
    )

    flags = audio_stream_mod._multi_runtime_voice_flags()

    assert flags == {
        "reasoning_summary_enabled": True,
        "emotion_detection_enabled": False,
        "emotion_response_style_enabled": True,
    }


def test_resolve_audio_decoder_plan_forced_whisper(monkeypatch):
    handler = _make_handler()
    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "VOICE_ROUTE_PROFILE",
        "auto",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "AUDIO_DECODER_PROFILE",
        "faster_whisper",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "AUDIO_DECODER_CHAIN",
        "",
        raising=False,
    )

    plan = handler._resolve_audio_decoder_plan()

    assert plan["selected"] == "faster_whisper"
    assert plan["effective"] == "faster_whisper"
    assert plan["should_try_native"] is False
    assert handler._voice_pipeline_mode() == "intermediary_local_stt"


def test_resolve_audio_decoder_plan_falls_back_when_gemma_selected_without_runtime(
    monkeypatch,
):
    handler = _make_handler()
    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: False)
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "VOICE_ROUTE_PROFILE",
        "auto",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "AUDIO_DECODER_PROFILE",
        "gemma_native",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "AUDIO_DECODER_CHAIN",
        "",
        raising=False,
    )

    plan = handler._resolve_audio_decoder_plan()

    assert plan["selected"] == "gemma_native"
    assert plan["effective"] == "faster_whisper"
    assert plan["should_try_native"] is False
    assert "native voice disabled for active runtime" in plan["fallback_reason"]


def test_resolve_audio_decoder_plan_overrides_chat_text_profile_for_voice_input(
    monkeypatch,
):
    handler = _make_handler()
    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "VOICE_ROUTE_PROFILE",
        "chat_tekstowy",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "AUDIO_DECODER_PROFILE",
        "hybrid",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "AUDIO_DECODER_CHAIN",
        "",
        raising=False,
    )

    plan = handler._resolve_audio_decoder_plan()

    assert plan["selected"] == "gemma_native"
    assert plan["effective"] == "gemma_native"
    assert plan["should_try_native"] is True
    assert "chat_tekstowy profile bypassed" in plan["fallback_reason"]


def test_audio_decoder_chain_forces_whisper_for_runtime_lokalny(monkeypatch):
    handler = _make_handler()
    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "VOICE_ROUTE_PROFILE",
        "runtime_lokalny",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "AUDIO_DECODER_PROFILE",
        "hybrid",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "AUDIO_DECODER_CHAIN",
        "",
        raising=False,
    )

    plan = handler._resolve_audio_decoder_plan()

    assert plan["selected"] == "faster_whisper"
    assert plan["effective"] == "faster_whisper"
    assert plan["should_try_native"] is False


def test_multi_runtime_transcribe_url_follows_service_origin(monkeypatch):
    handler = _make_handler()
    monkeypatch.setattr(
        handler,
        "_multi_runtime_service_origin",
        lambda: "http://localhost:8014",
    )

    assert (
        handler._multi_runtime_transcribe_url()
        == "http://localhost:8014/audio/transcribe"
    )


@pytest.fixture(autouse=True)
def isolate_ollama_audio_capabilities(monkeypatch):
    """Legacy handler tests use mocked Whisper, independent of installed models."""
    monkeypatch.setattr(
        audio_stream_mod.ollama_audio, "supports_audio", AsyncMock(return_value=False)
    )


@pytest.mark.asyncio
async def test_invoke_operator_agent_passes_mode_and_voice_context():
    class DummyAgent:
        def __init__(self):
            self.calls = []

        async def process(self, text, mode="standard", voice_context=None):
            self.calls.append((text, mode, voice_context))
            return "ok"

    agent = DummyAgent()
    result = await audio_stream_mod._invoke_operator_agent(
        agent,
        "hello",
        mode="summary",
        voice_context={"emotion_label": "curious"},
    )

    assert result == "ok"
    assert agent.calls == [("hello", "summary", {"emotion_label": "curious"})]


@pytest.mark.asyncio
async def test_invoke_operator_agent_omits_unsupported_voice_context():
    class DummyAgent:
        def __init__(self):
            self.calls = []

        async def process(self, text, mode="standard"):
            self.calls.append((text, mode))
            return "ok"

    agent = DummyAgent()
    result = await audio_stream_mod._invoke_operator_agent(
        agent,
        "hello",
        mode="action_items",
        voice_context={"emotion_label": "curious"},
    )

    assert result == "ok"
    assert agent.calls == [("hello", "action_items")]


@pytest.mark.asyncio
async def test_invoke_operator_agent_falls_back_when_signature_unavailable(monkeypatch):
    class DummyAgent:
        def __init__(self):
            self.kwargs = {}

        async def process(self, text, **kwargs):
            self.kwargs = kwargs
            return text

    monkeypatch.setattr(
        audio_stream_mod.inspect,
        "signature",
        lambda _fn: (_ for _ in ()).throw(ValueError("no signature")),
    )

    agent = DummyAgent()
    result = await audio_stream_mod._invoke_operator_agent(
        agent,
        "payload",
        mode="deep_analysis",
        voice_context={"reasoning_summary": "x"},
    )

    assert result == "payload"
    assert agent.kwargs["mode"] == "deep_analysis"
    assert agent.kwargs["voice_context"] == {"reasoning_summary": "x"}


@pytest.mark.asyncio
async def test_invoke_operator_agent_rejects_missing_process():
    with pytest.raises(RuntimeError, match="process"):
        await audio_stream_mod._invoke_operator_agent(
            object(),
            "hello",
            mode="standard",
        )


# ---------------------------------------------------------------------------
# Singleton helper
# ---------------------------------------------------------------------------


def test_get_audio_stream_handler_returns_same_instance(monkeypatch):
    """get_audio_stream_handler returns the same singleton on repeated calls."""
    monkeypatch.setattr(audio_stream_mod, "audio_stream_handler", None)
    first = get_audio_stream_handler()
    second = get_audio_stream_handler()
    assert first is second


@pytest.mark.asyncio
async def test_native_voice_pipeline_rejects_during_runtime_switch(
    monkeypatch, tmp_path
):
    handler = _make_handler()
    handler.audio_engine = MagicMock()
    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        handler,
        "_multi_runtime_health_ok",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(handler, "_send_json", AsyncMock())
    monkeypatch.setattr(handler, "_update_voice_session_metadata", lambda *a, **k: None)
    monkeypatch.setattr(
        handler,
        "_build_runtime_metadata",
        lambda *_a, **_k: {"llm_service_id": "ollama", "llm_model": "qwen3.5:latest"},
    )
    invoke_multi_runtime = AsyncMock(return_value={"text": "ok"})
    monkeypatch.setattr(handler, "_invoke_multi_runtime", invoke_multi_runtime)

    snapshot = gate.begin_runtime_switch(
        source="ui",
        from_runtime="ollama",
        to_runtime="multi_runtime",
        reason="test",
    )
    try:
        with pytest.raises(HTTPException) as exc_info:
            await handler._process_native_multi_runtime_pipeline(
                connection_id=1,
                session_dir=tmp_path,
                wav_path=tmp_path / "recording.wav",
                timings_ms={},
                total_started_at=0.0,
                operator_agent=object(),
            )
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["code"] == "runtime_switch_in_progress"
        assert invoke_multi_runtime.await_count == 0
    finally:
        gate.finish_runtime_switch(switch_id=snapshot.switch_id)
    # Cleanup
    monkeypatch.setattr(audio_stream_mod, "audio_stream_handler", None)


def test_get_audio_stream_handler_creates_instance(monkeypatch):
    """get_audio_stream_handler creates a new instance when none exists."""
    monkeypatch.setattr(audio_stream_mod, "audio_stream_handler", None)
    handler = get_audio_stream_handler()
    assert isinstance(handler, AudioStreamHandler)
    monkeypatch.setattr(audio_stream_mod, "audio_stream_handler", None)


# ---------------------------------------------------------------------------
# _send_json
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_send_json_calls_websocket_send_text():
    """_send_json serialises data and delegates to websocket.send_text."""
    handler = _make_handler()
    cid = 1
    ws = _add_connection(handler, cid)

    await handler._send_json(cid, {"type": "pong"})

    ws.send_text.assert_called_once()
    sent_payload = json.loads(ws.send_text.call_args[0][0])
    assert sent_payload["type"] == "pong"


@pytest.mark.asyncio
async def test_send_json_missing_connection_is_silent():
    """_send_json does nothing when the connection_id is not registered."""
    handler = _make_handler()
    # No connection registered – must not raise
    await handler._send_json(999, {"type": "ok"})


# ---------------------------------------------------------------------------
# _send_audio
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_send_audio_encodes_base64():
    """_send_audio sends a JSON message with base64-encoded audio."""
    handler = _make_handler()
    cid = 2
    ws = _add_connection(handler, cid)

    audio = np.array([100, 200, 300], dtype=np.int16)
    await handler._send_audio(cid, audio)

    ws.send_text.assert_called_once()
    msg = json.loads(ws.send_text.call_args[0][0])
    assert msg["type"] == "audio_response"
    # Verify that the audio field is valid base64
    decoded = base64.b64decode(msg["audio"])
    assert decoded == audio.tobytes()


@pytest.mark.asyncio
async def test_send_audio_missing_connection_is_silent():
    """_send_audio does nothing when the connection_id is not registered."""
    handler = _make_handler()
    audio = np.zeros(64, dtype=np.int16)
    await handler._send_audio(999, audio)


# ---------------------------------------------------------------------------
# _handle_control_message  (start / stop / ping / invalid JSON)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_multimodal_recording_keeps_media_and_context_scoped_to_connection(
    monkeypatch,
):
    """Keep follow-up context on its original socket and send the native WAV rate."""
    handler = _make_handler()
    ws = _add_connection(handler, 1)
    _add_connection(handler, 2)
    runtime = SimpleNamespace(
        endpoint="http://127.0.0.1:11434", model_name="lfm3-omni:2b"
    )
    pilot = audio_stream_mod.omni_pilot
    monkeypatch.setattr(pilot, "active_pilot_runtime", lambda: runtime)
    monkeypatch.setattr(pilot, "validate_image", lambda image: None)
    seen = []

    async def answer(_runtime, pcm, rate, image, history):
        seen.append((pcm, rate, image, history))
        if not any(pcm):
            return pilot.PilotAnswer(pilot.NO_SPEECH, no_speech=True)
        return pilot.PilotAnswer(
            "Treść", "VEN-401", ("Dokumentacja",), question="Co zrobić?"
        )

    @asynccontextmanager
    async def guard(**_kwargs):
        yield

    monkeypatch.setattr(pilot, "answer", answer)
    monkeypatch.setattr(audio_stream_mod, "runtime_request_guard", guard)
    voices = audio_stream_mod.ollama_audio.OMNI_VOICES
    monkeypatch.setattr(
        audio_stream_mod.ollama_audio,
        "require_local_capability",
        AsyncMock(
            return_value={"capabilities": ["audio", "speech"], "voices": [voices["pl"]]}
        ),
    )
    wav = io.BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x01\x00" * 100)
    synthesis = AsyncMock(return_value=wav.getvalue())
    monkeypatch.setattr(audio_stream_mod.ollama_audio, "synthesize_speech", synthesis)
    pcm = b"\x00\x10" * 100

    async def record(connection, options, samples=pcm):
        await handler._handle_control_message(
            connection, json.dumps({"command": "start_recording", **options}), None
        )
        handler._handle_audio_data(connection, samples, None)
        await handler._handle_control_message(
            connection, '{"command":"stop_recording"}', None
        )

    await record(1, {"multimodal": True, "image": "cG5n"})
    before = handler.active_connections[1]["pilot_history"]
    await record(1, {"multimodal": True}, bytes(len(pcm)))
    assert handler.active_connections[1]["pilot_history"] == before
    assert json.loads(ws.send_text.await_args.args[0]) == {
        "type": "complete",
        "multimodal": True,
        "no_speech": True,
    }
    synthesis.assert_awaited_once()
    await record(1, {"multimodal": True})
    await record(2, {"multimodal": True})
    assert seen[0] == (pcm, 16000, b"png", [])
    assert seen[2][2] is None
    assert seen[2][3][-1]["omni_pilot_code"] == "VEN-401"
    assert seen[3][2:] == (None, [])
    events = [json.loads(call.args[0]) for call in ws.send_text.await_args_list]
    response = next(event for event in events if event["type"] == "response_text")
    assert response["sources"] == ["Dokumentacja"]
    assert response["multimodal"] is True
    assert response["question"] == "Co zrobić?"
    audio = next(event for event in events if event["type"] == "audio_response")
    assert audio["sample_rate"] == 24000
    assert events[-1]["type"] == "complete"
    synthesis.assert_awaited_with(
        runtime.endpoint, runtime.model_name, "Treść", voice=voices["pl"]
    )
    await handler._start_recording(1, {"multimodal": False})
    assert "pilot_history" not in handler.active_connections[1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("capabilities", "voices"),
    [
        (["audio", "vision"], ["female-polish"]),
        (["audio", "vision", "speech"], ["female-german"]),
    ],
)
async def test_multimodal_turn_rejects_missing_polish_speech_before_inference(
    monkeypatch, capabilities, voices
):
    """Check live-model metadata under admission before using any inference."""
    handler = _make_handler()
    ws = _add_connection(handler, 1)
    runtime = SimpleNamespace(
        endpoint="http://127.0.0.1:11434", model_name="lfm3-omni:2b"
    )
    pilot = audio_stream_mod.omni_pilot
    audio = audio_stream_mod.ollama_audio
    monkeypatch.setattr(pilot, "active_pilot_runtime", lambda: runtime)

    guard_active = False
    guard_states = []

    @asynccontextmanager
    async def guard(**_kwargs):
        nonlocal guard_active
        guard_active = True
        try:
            yield
        finally:
            guard_active = False

    async def model_show(model):
        guard_states.append(guard_active)
        return {"capabilities": capabilities, "voices": voices}

    show = AsyncMock(side_effect=model_show)
    monkeypatch.setattr(
        audio, "OllamaClient", lambda _endpoint: SimpleNamespace(get_model_show=show)
    )
    monkeypatch.setattr(audio_stream_mod, "runtime_request_guard", guard)
    answer = AsyncMock()
    synthesis = AsyncMock()
    monkeypatch.setattr(pilot, "answer", answer)
    monkeypatch.setattr(audio, "synthesize_speech", synthesis)

    await handler._start_recording(1, {"multimodal": True})
    handler._handle_audio_data(1, b"\x00\x10" * 100, None)
    await handler._stop_recording(1, None)

    show.assert_awaited_once_with(runtime.model_name)
    assert guard_states == [True]
    answer.assert_not_awaited()
    synthesis.assert_not_awaited()
    assert "pilot_history" not in handler.active_connections[1]
    assert json.loads(ws.send_text.await_args.args[0]) == {
        "type": "error",
        "message": "omni_pilot_failed",
        "multimodal": True,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{"multimodal": True}, {"image": "!"}])
async def test_multimodal_empty_or_invalid_recording_finishes_with_error(options):
    """Clear the pending pilot recording after an invalid or empty submission."""
    handler = _make_handler()
    ws = _add_connection(handler, 1)
    await handler._start_recording(1, options)
    await handler._stop_recording(1, None)
    assert json.loads(ws.send_text.await_args.args[0]) == {
        "type": "error",
        "message": "omni_pilot_failed",
        "multimodal": True,
    }
    assert "pilot_recording" not in handler.active_connections[1]


@pytest.mark.asyncio
async def test_handle_control_message_start_stop(monkeypatch):
    """start_recording sets is_speaking=True; stop_recording triggers processing."""
    handler = _make_handler()
    cid = 123
    handler.active_connections[cid] = {
        "websocket": None,
        "audio_buffer": [np.array([1, 2], dtype=np.int16)],
        "audio_bytes_buffer": [],
        "is_speaking": False,
        "sample_rate": 16000,
        "channels": 1,
        "speech_detected": False,
        "recording_format": "pcm16",
        "mime_type": "",
        "audio_config": {},
        "voice_mode": "standard",
    }

    sent = []
    processed = []

    async def fake_send_json(_cid, payload):
        await asyncio.sleep(0)
        sent.append(payload)

    async def fake_process(_cid, _buffer, _agent, sample_rate=16000):
        await asyncio.sleep(0)
        processed.append(True)

    monkeypatch.setattr(handler, "_send_json", fake_send_json)
    monkeypatch.setattr(handler, "_process_audio_buffer", fake_process)

    await handler._handle_control_message(
        cid, json.dumps({"command": "start_recording"}), None
    )
    assert handler.active_connections[cid]["is_speaking"] is True
    assert sent[-1]["type"] == "recording_started"
    handler.active_connections[cid]["audio_buffer"].append(
        np.array([1, 2, 3], dtype=np.int16)
    )

    await handler._handle_control_message(
        cid, json.dumps({"command": "stop_recording"}), None
    )
    assert processed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "disconnect",
    [
        audio_stream_mod.WebSocketDisconnect(),
        {"type": "websocket.disconnect", "code": 1000},
    ],
)
async def test_handle_websocket_registers_and_cleans_up_connection(disconnect):
    """handle_websocket should register connection state and clean up on disconnect."""
    handler = _make_handler()
    websocket = MagicMock()
    websocket.accept = AsyncMock()
    websocket.receive = AsyncMock(side_effect=[disconnect])

    await handler.handle_websocket(websocket, operator_agent=None)

    websocket.accept.assert_awaited_once()
    websocket.receive.assert_awaited_once()
    assert handler.active_connections == {}


@pytest.mark.asyncio
async def test_handle_websocket_routes_text_and_bytes(monkeypatch):
    """handle_websocket should dispatch text commands and raw bytes."""
    handler = _make_handler()
    websocket = MagicMock()
    websocket.accept = AsyncMock()
    websocket.receive = AsyncMock(
        side_effect=[
            {"text": json.dumps({"command": "ping"})},
            {"bytes": b"pcm-data"},
            audio_stream_mod.WebSocketDisconnect(),
        ]
    )

    control_calls = []
    byte_calls = []

    async def fake_control(connection_id, message, operator_agent):
        control_calls.append((connection_id, message, operator_agent))

    def fake_audio(connection_id, payload, operator_agent):
        byte_calls.append((connection_id, payload, operator_agent))

    monkeypatch.setattr(handler, "_handle_control_message", fake_control)
    monkeypatch.setattr(handler, "_handle_audio_data", fake_audio)

    await handler.handle_websocket(websocket, operator_agent="agent")

    assert control_calls
    assert control_calls[0][1] == json.dumps({"command": "ping"})
    assert byte_calls
    assert byte_calls[0][1] == b"pcm-data"


@pytest.mark.asyncio
async def test_handle_control_message_start_stop_encoded(monkeypatch):
    """Encoded MediaRecorder chunks use the encoded processing path."""
    handler = _make_handler()
    cid = 124
    _add_connection(handler, cid)

    processed = []

    async def fake_send_json(_cid, _payload):
        await asyncio.sleep(0)

    async def fake_process(_cid, chunks, _agent, mime_type=""):
        processed.append((chunks, mime_type))

    monkeypatch.setattr(handler, "_send_json", fake_send_json)
    monkeypatch.setattr(handler, "_process_encoded_audio_buffer", fake_process)

    await handler._handle_control_message(
        cid,
        json.dumps(
            {
                "command": "start_recording",
                "format": "mediarecorder",
                "mime_type": "audio/webm;codecs=opus",
            }
        ),
        None,
    )
    handler._handle_audio_data(cid, b"encoded-audio", operator_agent=None)
    await handler._handle_control_message(
        cid, json.dumps({"command": "stop_recording"}), None
    )

    assert processed == [([b"encoded-audio"], "audio/webm;codecs=opus")]


@pytest.mark.asyncio
async def test_handle_control_message_audio_config_updates_connection(monkeypatch):
    """audio_config primes the connection before recording starts."""
    handler = _make_handler()
    cid = 125
    _add_connection(handler, cid)

    sent = []

    async def fake_send_json(_cid, payload):
        sent.append(payload)

    monkeypatch.setattr(handler, "_send_json", fake_send_json)

    await handler._handle_control_message(
        cid,
        json.dumps(
            {
                "command": "audio_config",
                "sample_rate": 48000,
                "channels": 1,
                "format": "mediarecorder",
                "mime_type": "audio/webm;codecs=opus",
            }
        ),
        None,
    )

    conn = handler.active_connections[cid]
    assert conn["sample_rate"] == 48000
    assert conn["recording_format"] == "mediarecorder"
    assert conn["mime_type"] == "audio/webm;codecs=opus"
    assert conn["audio_config"] == {
        "sample_rate": 48000,
        "channels": 1,
        "format": "mediarecorder",
        "mime_type": "audio/webm;codecs=opus",
    }
    assert sent[-1]["type"] == "audio_config"
    assert sent[-1]["status"] == "ok"


@pytest.mark.asyncio
async def test_handle_control_message_voice_mode_updates_connection(monkeypatch):
    """voice_mode command updates the per-connection processing mode."""
    handler = _make_handler()
    cid = 126
    _add_connection(handler, cid)

    sent = []

    async def fake_send_json(_cid, payload):
        sent.append(payload)

    monkeypatch.setattr(handler, "_send_json", fake_send_json)

    await handler._handle_control_message(
        cid,
        json.dumps({"command": "voice_mode", "mode": "deep_analysis"}),
        None,
    )

    conn = handler.active_connections[cid]
    assert conn["voice_mode"] == "deep_analysis"
    assert sent[-1]["type"] == "voice_mode"
    assert sent[-1]["mode"] == "deep_analysis"


@pytest.mark.asyncio
async def test_process_audio_buffer_uses_voice_mode(monkeypatch, tmp_path):
    """Voice mode should be forwarded to the operator agent."""
    handler = _make_handler()
    cid = 127
    _add_connection(handler, cid)
    handler.active_connections[cid]["voice_mode"] = "action_items"
    monkeypatch.setattr(audio_stream_mod, "VOICE_SESSION_ROOT", tmp_path)
    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: False)
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "VOICE_ROUTE_PROFILE",
        "auto",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "AUDIO_DECODER_PROFILE",
        "auto",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "AUDIO_DECODER_CHAIN",
        "",
        raising=False,
    )

    monkeypatch.setattr(
        handler,
        "_resolve_voice_input_decoder_plan",
        AsyncMock(
            return_value={
                "effective": "faster_whisper",
                "selected": "faster_whisper",
                "should_try_native": False,
                "fallback_reason": "",
                "guarded_voice": False,
            }
        ),
    )

    audio_engine = MagicMock()
    audio_engine.whisper = None
    audio_engine.voice = None
    audio_engine.transcribe_checked = AsyncMock(return_value="co robić dalej?")
    audio_engine.speak = AsyncMock(return_value=np.zeros(16000, dtype=np.int16))
    handler.audio_engine = audio_engine

    operator_agent = MagicMock()
    operator_agent._resolve_chat_service_id.return_value = "chat"
    operator_agent.process = AsyncMock(return_value="Wykonaj krok 1.")

    await handler._process_audio_buffer(
        cid,
        [np.ones(16000, dtype=np.int16)],
        operator_agent=operator_agent,
        sample_rate=16000,
    )

    operator_agent.process.assert_awaited()
    args, kwargs = operator_agent.process.await_args
    assert args[0] == "co robić dalej?"
    assert kwargs["mode"] == "action_items"


@pytest.mark.asyncio
async def test_handle_control_message_ping_responds_pong(monkeypatch):
    """ping command returns a pong response."""
    handler = _make_handler()
    cid = 10
    _add_connection(handler, cid)

    sent = []

    async def fake_send_json(_cid, payload):
        sent.append(payload)

    monkeypatch.setattr(handler, "_send_json", fake_send_json)
    await handler._handle_control_message(cid, json.dumps({"command": "ping"}), None)

    assert any(m.get("type") == "pong" for m in sent)


@pytest.mark.asyncio
async def test_handle_control_message_invalid_json_does_not_raise():
    """Invalid JSON is handled gracefully (no exception propagated)."""
    handler = _make_handler()
    cid = 20
    _add_connection(handler, cid)
    # Must not raise
    await handler._handle_control_message(cid, "not_valid_json{{{", None)


# ---------------------------------------------------------------------------
# _detect_voice_activity
# ---------------------------------------------------------------------------


def test_detect_voice_activity_threshold():
    """VAD returns False for silent audio and True for loud audio."""
    handler = _make_handler(vad_threshold=0.05)
    silent = np.zeros(512, dtype=np.int16)
    loud = np.ones(512, dtype=np.int16) * 5000

    assert bool(handler._detect_voice_activity(silent)) is False
    assert bool(handler._detect_voice_activity(loud)) is True


def test_detect_voice_activity_empty_array_returns_false():
    """VAD returns False for an empty array (edge case)."""
    handler = _make_handler()
    empty = np.array([], dtype=np.int16)
    # Should not raise and should explicitly classify empty chunk as no voice.
    result = handler._detect_voice_activity(empty)
    assert result is False


def test_persist_voice_session_writes_wav_and_metadata(monkeypatch, tmp_path):
    """Voice sessions should be stored on disk for later inspection."""
    handler = _make_handler()
    monkeypatch.setattr(audio_stream_mod, "VOICE_SESSION_ROOT", tmp_path)

    audio, audio_stats = handler._normalize_recorded_audio(
        np.array([0, 32767, -32768], dtype=np.int16)
    )
    session_dir = handler._persist_voice_session(
        connection_id=123,
        audio=audio,
        sample_rate=44100,
        audio_stats=audio_stats,
    )

    wav_path = session_dir / "recording.wav"
    metadata_path = session_dir / "metadata.json"

    assert wav_path.exists()
    assert metadata_path.exists()
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["connection_id"] == 123
    assert metadata["sample_rate"] == 44100
    assert metadata["samples"] == 3
    assert metadata["session_id"] == session_dir.name
    assert metadata["wav_path"] == str(wav_path)
    assert "gain_applied" in metadata
    assert "peak_before_normalization" in metadata
    assert "rms_after_normalization" in metadata


def test_persist_encoded_voice_session_with_bytes_input(monkeypatch, tmp_path):
    """Encoded voice sessions should persist bytes input and metadata."""
    handler = _make_handler()
    monkeypatch.setattr(audio_stream_mod, "VOICE_SESSION_ROOT", tmp_path)

    class DummyResult:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(
        audio_stream_mod, "decode_media_recording", lambda *a, **k: DummyResult()
    )
    monkeypatch.setattr(
        handler,
        "_load_wav_int16",
        lambda _path: (np.array([1, 2], dtype=np.int16), 16000),
    )

    session_dir = handler._persist_encoded_voice_session(
        connection_id=321,
        encoded_audio=b"fake-webm-bytes",
        mime_type="audio/webm;codecs=opus",
    )

    metadata = json.loads((session_dir / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["connection_id"] == 321
    assert metadata["input_format"] == "mediarecorder"
    assert metadata["mime_type"] == "audio/webm;codecs=opus"
    assert metadata["sample_rate"] == 16000
    assert metadata["session_id"] == session_dir.name
    assert (session_dir / "original.webm").exists()


def test_persist_encoded_voice_session_with_chunk_list(monkeypatch, tmp_path):
    """Encoded voice sessions should also accept iterables of chunks."""
    handler = _make_handler()
    monkeypatch.setattr(audio_stream_mod, "VOICE_SESSION_ROOT", tmp_path)

    class DummyResult:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(
        audio_stream_mod, "decode_media_recording", lambda *a, **k: DummyResult()
    )
    monkeypatch.setattr(
        handler,
        "_load_wav_int16",
        lambda _path: (np.array([3, 4, 5], dtype=np.int16), 44100),
    )

    session_dir = handler._persist_encoded_voice_session(
        connection_id=322,
        encoded_audio=[b"chunk-a", b"chunk-b"],
        mime_type="audio/ogg",
    )

    metadata = json.loads((session_dir / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["connection_id"] == 322
    assert metadata["sample_rate"] == 44100
    assert metadata["samples"] == 3
    assert (session_dir / "original.bin").exists()


def test_get_latest_voice_session_returns_most_recent_session(monkeypatch, tmp_path):
    """Handler should point UI to the newest stored voice session."""
    handler = _make_handler()
    monkeypatch.setattr(audio_stream_mod, "VOICE_SESSION_ROOT", tmp_path)

    older = tmp_path / "20250101_010101_1"
    newer = tmp_path / "20250102_010101_2"
    tiny = tmp_path / "20250103_010101_3"
    older.mkdir(parents=True)
    newer.mkdir(parents=True)
    tiny.mkdir(parents=True)

    for session_dir, label in ((older, "old"), (newer, "new"), (tiny, "tiny")):
        wav_path = session_dir / "recording.wav"
        wav_path.write_bytes(b"RIFFTEST")
        metadata = {
            "created_at": f"{label}-created",
            "duration_sec": 0.1
            if label == "tiny"
            else (1.5 if label == "old" else 2.5),
            "sample_rate": 44100 if label == "old" else 16000,
            "samples": 1024 if label == "tiny" else 8192,
            "transcription": f"{label}-text",
            "response_text": f"{label}-response",
            "timings_ms": {"stt_ms": 120.0, "total_backend_ms": 450.0},
            "runtime": {"llm_model": "gemma3:4b", "stt_model": "base"},
        }
        (session_dir / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False),
            encoding="utf-8",
        )
        mtime = (
            1_700_000_000
            if label == "old"
            else (1_700_000_100 if label == "new" else 1_700_000_200)
        )
        os.utime(session_dir / "metadata.json", (mtime, mtime))
        os.utime(wav_path, (mtime, mtime))

    latest = handler.get_latest_voice_session()

    assert latest is not None
    assert latest["session_id"] == "20250102_010101_2"
    assert latest["transcription"] == "new-text"
    assert latest["response_text"] == "new-response"
    assert latest["sample_rate"] == 16000
    assert latest["session_id"] == "20250102_010101_2"
    assert latest["timings_ms"] == {"stt_ms": 120.0, "total_backend_ms": 450.0}
    assert latest["runtime"] == {"llm_model": "gemma3:4b", "stt_model": "base"}


def test_collect_latest_voice_session_record_handles_edge_cases(monkeypatch, tmp_path):
    """Collector should skip invalid sessions and preserve defaults."""
    root = tmp_path / "voice_sessions"
    root.mkdir(parents=True)
    monkeypatch.setattr(audio_stream_mod, "VOICE_SESSION_ROOT", root)

    missing = root / "20260101_010101_1"
    missing.mkdir()

    invalid = root / "20260102_010101_2"
    invalid.mkdir()
    (invalid / "recording.wav").write_bytes(b"RIFFTEST")
    (invalid / "metadata.json").write_text("{not-json}", encoding="utf-8")

    tiny = root / "20260103_010101_3"
    tiny.mkdir()
    (tiny / "recording.wav").write_bytes(b"RIFFTEST")
    (tiny / "metadata.json").write_text(
        json.dumps(
            {
                "duration_sec": 0.1,
                "samples": 10,
                "created_at": "tiny",
            }
        ),
        encoding="utf-8",
    )

    valid = root / "20260104_010101_4"
    valid.mkdir()
    wav_path = valid / "recording.wav"
    wav_path.write_bytes(b"RIFFTEST")
    (valid / "metadata.json").write_text(
        json.dumps(
            {
                "duration_sec": 1.0,
                "samples": 8192,
                "voice_mode": "summary",
                "created_at": "valid",
            }
        ),
        encoding="utf-8",
    )

    os.utime(invalid / "metadata.json", (1_700_000_000, 1_700_000_000))
    os.utime((invalid / "recording.wav"), (1_700_000_000, 1_700_000_000))
    os.utime(tiny / "metadata.json", (1_700_000_100, 1_700_000_100))
    os.utime((tiny / "recording.wav"), (1_700_000_100, 1_700_000_100))
    os.utime(valid / "metadata.json", (1_700_000_200, 1_700_000_200))
    os.utime((valid / "recording.wav"), (1_700_000_200, 1_700_000_200))

    latest = audio_stream_mod.collect_latest_voice_session_record(root)

    assert latest is not None
    assert latest["session_id"] == valid.name
    assert latest["voice_mode"] == "summary"
    assert latest["created_at"] == "valid"
    assert "wav_path" not in latest


def test_collect_latest_voice_session_record_returns_none_for_missing_root(tmp_path):
    """Missing root should return None without raising."""
    assert (
        audio_stream_mod.collect_latest_voice_session_record(tmp_path / "missing")
        is None
    )


def test_is_voice_session_eligible_handles_invalid_metadata():
    """Eligibility helper should be tolerant to malformed metadata."""
    assert audio_stream_mod._is_voice_session_eligible(
        {"duration_sec": "bad", "samples": object()}
    )
    assert not audio_stream_mod._is_voice_session_eligible(
        {"duration_sec": 0.1, "samples": 999999}
    )
    assert not audio_stream_mod._is_voice_session_eligible(
        {"duration_sec": 1.0, "samples": 10}
    )


def test_build_voice_session_record_includes_runtime_fields(tmp_path):
    """Collected record should expose added runtime metadata fields."""
    record = audio_stream_mod._build_voice_session_record(
        tmp_path / "session-a",
        {
            "created_at": "2026-05-11T08:00:00Z",
            "duration_sec": 1.25,
            "sample_rate": 16000,
            "input_format": "mediarecorder",
            "mime_type": "audio/webm",
            "voice_mode": "summary",
            "timings_ms": {"stt_ms": 12.0},
            "runtime": {"provider": "multi_runtime"},
            "pipeline_id": "multi_runtime_piper",
            "audio_runtime_provider": "multi_runtime",
            "audio_runtime_model": "google/gemma-4-E2B-it",
            "audio_input_status": "verified",
            "voice_route_profile": "auto",
            "audio_decoder_profile": "hybrid",
            "audio_decoder_chain": ["gemma_native", "faster_whisper"],
            "decoder_selected": "gemma_native",
            "decoder_effective": "gemma_native",
            "decoder_fallback_reason": "",
            "fallback_reason": None,
            "native_audio_ms": 111.0,
            "runtime_log_path": "logs/multi_runtime_service.log",
            "transcription": "piec razy piec",
            "transcription_used_for_generation": "pięć razy pięć",
            "response_text": "25",
            "request_id": "req-1",
            "trace_id": "trace-1",
            "audio_hash": "sha256:abc",
        },
    )

    assert record["session_id"] == "session-a"
    assert record["voice_mode"] == "summary"
    assert record["runtime"] == {"provider": "multi_runtime"}
    assert record["pipeline_id"] == "multi_runtime_piper"
    assert record["audio_runtime_provider"] == "multi_runtime"
    assert record["audio_runtime_model"] == "google/gemma-4-E2B-it"
    assert record["audio_input_status"] == "verified"
    assert record["voice_route_profile"] == "auto"
    assert record["audio_decoder_profile"] == "hybrid"
    assert record["audio_decoder_chain"] == ["gemma_native", "faster_whisper"]
    assert record["decoder_selected"] == "gemma_native"
    assert record["decoder_effective"] == "gemma_native"
    assert record["runtime_log_path"] == "logs/multi_runtime_service.log"
    assert record["transcription"] == "piec razy piec"
    assert record["transcription_used_for_generation"] == "pięć razy pięć"
    assert record["trace_inconsistent"] is True
    assert record["request_id"] == "req-1"
    assert record["trace_id"] == "trace-1"
    assert record["audio_hash"] == "sha256:abc"


def test_build_voice_session_insights_payload_delegates_to_voice_metadata(monkeypatch):
    captured = {}

    def fake_build_voice_session_insights(**kwargs):
        captured.update(kwargs)
        return {"summary": "ok", "emotion_label": "curious"}

    monkeypatch.setattr(
        audio_stream_mod,
        "build_voice_session_insights",
        fake_build_voice_session_insights,
    )

    payload = audio_stream_mod._build_voice_session_insights_payload(
        transcript="ile to jest dwa razy dwa",
        response="dwa razy dwa to cztery",
        voice_mode="summary",
        pipeline_id="multi_runtime_piper",
        reasoning_summary_enabled=True,
        emotion_detection_enabled=True,
        emotion_response_style_enabled=False,
        raw_thinking_available=True,
    )

    assert payload == {"summary": "ok", "emotion_label": "curious"}
    assert captured == {
        "transcript": "ile to jest dwa razy dwa",
        "response": "dwa razy dwa to cztery",
        "voice_mode": "summary",
        "pipeline_id": "multi_runtime_piper",
        "reasoning_summary_enabled": True,
        "emotion_detection_enabled": True,
        "emotion_response_style_enabled": False,
        "raw_thinking_available": True,
    }


def test_create_voice_session_dir_uses_unique_names(monkeypatch, tmp_path):
    """Voice session directories should not collide for rapid consecutive calls."""
    monkeypatch.setattr(audio_stream_mod, "VOICE_SESSION_ROOT", tmp_path)

    first = audio_stream_mod._create_voice_session_dir(17)
    second = audio_stream_mod._create_voice_session_dir(17)

    assert first.exists()
    assert second.exists()
    assert first != second
    assert first.parent == tmp_path
    assert second.parent == tmp_path


def test_create_voice_session_dir_retries_after_collision(monkeypatch, tmp_path):
    """Directory creation should retry on FileExistsError."""
    monkeypatch.setattr(audio_stream_mod, "VOICE_SESSION_ROOT", tmp_path)

    original_mkdir = audio_stream_mod.Path.mkdir
    calls = {"count": 0}

    def flaky_mkdir(path_obj, parents=False, exist_ok=False):
        calls["count"] += 1
        if calls["count"] == 1:
            raise FileExistsError
        return original_mkdir(path_obj, parents=parents, exist_ok=exist_ok)

    monkeypatch.setattr(audio_stream_mod.Path, "mkdir", flaky_mkdir)

    created = audio_stream_mod._create_voice_session_dir(18)

    assert created.exists()
    assert calls["count"] >= 2


def test_get_latest_voice_session_falls_back_to_filesystem(monkeypatch, tmp_path):
    """Handler should fall back to filesystem scan when no in-memory latest exists."""
    handler = _make_handler()
    monkeypatch.setattr(audio_stream_mod, "VOICE_SESSION_ROOT", tmp_path)
    monkeypatch.setattr(
        audio_stream_mod,
        "collect_latest_voice_session_record",
        lambda _root: {"session_id": "from_fs"},
    )

    latest = handler.get_latest_voice_session()

    assert latest is not None
    assert latest["session_id"] == "from_fs"


def test_build_runtime_metadata_and_tts_sample_rate(monkeypatch):
    """Runtime snapshot should surface STT/TTS model fields and sample rate."""
    handler = _make_handler()

    class DummyWhisper:
        model_size = "base"
        device = "cpu"
        compute_type = "int8"

    class DummyVoice:
        model_path = "/tmp/voice.onnx"
        is_fallback_mode = False
        output_sample_rate = 24000

    handler.audio_engine = MagicMock()
    handler.audio_engine.whisper = DummyWhisper()
    handler.audio_engine.voice = DummyVoice()

    operator_agent = MagicMock()
    operator_agent._resolve_chat_service_id.return_value = "local"
    monkeypatch.setattr(
        audio_stream_mod,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(model_name="live-runtime-model"),
    )

    runtime = handler._build_runtime_metadata(operator_agent)

    assert runtime["stt_model"] == "base"
    assert runtime["stt_device"] == "cpu"
    assert runtime["stt_compute_type"] == "int8"
    assert runtime["llm_service_id"] == "local"
    assert runtime["llm_model"] == "live-runtime-model"
    assert runtime["tts_model_path"] == "/tmp/voice.onnx"
    assert runtime["tts_fallback"] is False
    assert runtime["tts_sample_rate"] == 24000

    handler.audio_engine.voice.output_sample_rate = None
    assert handler._get_tts_sample_rate() == 22050


def test_multi_runtime_helper_urls_and_selection(monkeypatch):
    """Gemma4 helper URLs should normalize /v1 origin and selected state."""
    handler = _make_handler()

    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "GEMMA4_AUDIO_ENDPOINT",
        "http://localhost:8014/v1/",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS, "GEMMA4_AUDIO_ENABLED", True, raising=False
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS, "ACTIVE_LLM_SERVER", "gemma4_audio", raising=False
    )

    assert handler._multi_runtime_service_origin() == "http://localhost:8014"
    assert handler._multi_runtime_respond_url() == "http://localhost:8014/v1/respond"
    assert handler._multi_runtime_health_url() == "http://localhost:8014/health"
    assert handler._multi_runtime_runtime_selected() is True

    monkeypatch.setattr(
        audio_stream_mod.SETTINGS, "ACTIVE_LLM_SERVER", "ollama", raising=False
    )
    assert handler._multi_runtime_runtime_selected() is False


@pytest.mark.asyncio
async def test_multi_runtime_health_ok_handles_success_and_failures(monkeypatch):
    """Health check should accept ok/warming and reject invalid responses."""
    handler = _make_handler()
    monkeypatch.setattr(
        handler, "_multi_runtime_health_url", lambda: "http://runtime/health"
    )

    responses = iter(
        [
            SimpleNamespace(status_code=200, json=lambda: {"status": "warming"}),
            SimpleNamespace(status_code=503, json=lambda: {"status": "down"}),
        ]
    )

    class _AsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, _url):
            return next(responses)

    monkeypatch.setattr(audio_stream_mod.httpx, "AsyncClient", _AsyncClient)

    assert await handler._multi_runtime_health_ok() is True
    assert await handler._multi_runtime_health_ok() is False

    monkeypatch.setattr(handler, "_multi_runtime_health_url", lambda: "")
    assert await handler._multi_runtime_health_ok() is False


@pytest.mark.asyncio
async def test_invoke_multi_runtime_builds_request_and_validates_response(
    monkeypatch, tmp_path
):
    """Gemma4 runtime should split transcription and response in native flow."""
    handler = _make_handler()
    wav_path = tmp_path / "recording.wav"
    wav_path.write_bytes(b"RIFF....WAVEfmt ")

    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "SIMPLE_MODE_SYSTEM_PROMPT",
        "system prompt",
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "GEMMA4_AUDIO_MAX_NEW_TOKENS",
        77,
        raising=False,
    )
    monkeypatch.setattr(
        audio_stream_mod.SETTINGS,
        "GEMMA4_AUDIO_MODEL_ID",
        "google/gemma-4-E2B-it",
        raising=False,
    )
    monkeypatch.setattr(
        handler, "_multi_runtime_respond_url", lambda: "http://runtime/v1/respond"
    )
    original_open = Path.open

    def _reject_sync_recording_open(path, *args, **kwargs):
        if path == wav_path:
            raise AssertionError("sync Path.open() should not read recording.wav")
        return original_open(path, *args, **kwargs)

    # AnyIO can lazily import modules here; only the recording read is forbidden.
    monkeypatch.setattr(audio_stream_mod.Path, "open", _reject_sync_recording_open)

    calls = {}

    class _AsyncBinaryFile:
        def __init__(self, path: str):
            self.path = path
            self._payload = b"fake-wave-content"

        async def read(self):
            return self._payload

    class _AsyncOpenContext:
        def __init__(self, path, mode):
            self.path = path
            self.mode = mode

        async def __aenter__(self):
            return _AsyncBinaryFile(str(self.path))

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def _fake_open_file(path, mode):
        calls["open_file"] = (str(path), mode)
        return _AsyncOpenContext(path, mode)

    monkeypatch.setattr(audio_stream_mod.anyio, "open_file", _fake_open_file)

    class _AsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, data=None, files=None):
            calls.setdefault("urls", []).append(url)
            calls.setdefault("payloads", []).append(
                {"url": url, "data": data, "files": files}
            )
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "text": "25",
                    "transcription": "Ile to pięć razy pięć?",
                    "transcription_used_for_generation": "Ile to jest 5 x 5?",
                    "request_id": "req-123",
                    "trace_id": "trace-123",
                    "model": "google/gemma-4-E2B-it",
                    "duration_ms": 123,
                },
                text="",
            )

    monkeypatch.setattr(audio_stream_mod.httpx, "AsyncClient", _AsyncClient)

    result = await handler._invoke_multi_runtime(wav_path, 17)

    assert result["text"] == "Ile to pięć razy pięć?"
    assert result["transcription"] == "Ile to pięć razy pięć?"
    assert result["transcription_used_for_generation"] == "Ile to jest 5 x 5?"
    assert result["response_text"] == "25"
    assert result["trace_id"] == "trace-123"
    assert result["request_id"] == "req-123"
    assert result["connection_id"] == 17
    assert calls["open_file"] == (str(wav_path), "rb")
    assert calls["urls"] == ["http://runtime/v1/respond"]
    respond_payload = next(
        payload
        for payload in calls["payloads"]
        if payload["url"].endswith("/v1/respond")
    )
    request_payload = json.loads(respond_payload["data"]["request"])
    assert request_payload["task"] == "question"
    assert "question" not in request_payload
    assert request_payload["max_new_tokens"] == 77
    assert request_payload["release_after_response"] is True
    assert request_payload["messages"][0]["content"][0] == {
        "type": "audio",
        "path": "recording.wav",
    }
    assert respond_payload["files"]["audio"][0] == "recording.wav"
    assert respond_payload["files"]["audio"][1] == b"fake-wave-content"


@pytest.mark.asyncio
async def test_invoke_multi_runtime_prefers_alternate_text_fields(
    monkeypatch, tmp_path
):
    """Gemma4 runtime should accept alternate response text fields."""
    handler = _make_handler()
    wav_path = tmp_path / "recording.wav"
    wav_path.write_bytes(b"RIFF....WAVEfmt ")
    monkeypatch.setattr(
        handler, "_multi_runtime_respond_url", lambda: "http://runtime/v1/respond"
    )

    class _AsyncBinaryFile:
        async def read(self):
            return b"fake-wave-content"

    class _AsyncOpenContext:
        async def __aenter__(self):
            return _AsyncBinaryFile()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def _fake_open_file(path, mode):
        return _AsyncOpenContext()

    monkeypatch.setattr(audio_stream_mod.anyio, "open_file", _fake_open_file)

    class _AsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, data=None, files=None):
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "transcription": "Dwa razy dwa",
                    "transcription_used_for_generation": "To jest to co model użył",
                    "response_text": "42",
                    "generated_text": "41",
                    "message": {"content": "40"},
                },
                text="",
            )

    monkeypatch.setattr(audio_stream_mod.httpx, "AsyncClient", _AsyncClient)

    result = await handler._invoke_multi_runtime(wav_path, 17)

    assert result["text"] == "Dwa razy dwa"
    assert result["transcription"] == "Dwa razy dwa"
    assert result["transcription_used_for_generation"] == "To jest to co model użył"
    assert result["response_text"] == "42"


@pytest.mark.asyncio
async def test_invoke_multi_runtime_raises_when_transcribe_fails(monkeypatch, tmp_path):
    """Native Gemma transcription must be present in /v1/respond payload."""
    handler = _make_handler()
    wav_path = tmp_path / "recording.wav"
    wav_path.write_bytes(b"RIFF....WAVEfmt ")
    monkeypatch.setattr(
        handler, "_multi_runtime_respond_url", lambda: "http://runtime/v1/respond"
    )

    class _AsyncBinaryFile:
        async def read(self):
            return b"fake-wave-content"

    class _AsyncOpenContext:
        async def __aenter__(self):
            return _AsyncBinaryFile()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def _fake_open_file(path, mode):
        return _AsyncOpenContext()

    monkeypatch.setattr(audio_stream_mod.anyio, "open_file", _fake_open_file)

    class _AsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, data=None, files=None):
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "response_text": "41",
                    "transcription": " ",
                },
                text="",
            )

    monkeypatch.setattr(audio_stream_mod.httpx, "AsyncClient", _AsyncClient)

    with pytest.raises(RuntimeError, match="/v1/respond"):
        await handler._invoke_multi_runtime(wav_path, 17)


@pytest.mark.asyncio
async def test_invoke_multi_runtime_raises_when_respond_url_missing(
    monkeypatch, tmp_path
):
    handler = _make_handler()
    wav_path = tmp_path / "recording.wav"
    wav_path.write_bytes(b"RIFF....WAVEfmt ")

    monkeypatch.setattr(handler, "_multi_runtime_respond_url", lambda: "")

    with pytest.raises(RuntimeError, match="audio endpoint is not configured"):
        await handler._invoke_multi_runtime(wav_path, 17)


@pytest.mark.asyncio
async def test_invoke_multi_runtime_uses_message_content_when_other_fields_empty(
    monkeypatch, tmp_path
):
    """Fallback to message.content when response_text/generated_text are blank."""
    handler = _make_handler()
    wav_path = tmp_path / "recording.wav"
    wav_path.write_bytes(b"RIFF....WAVEfmt ")
    monkeypatch.setattr(
        handler, "_multi_runtime_respond_url", lambda: "http://runtime/v1/respond"
    )

    class _AsyncBinaryFile:
        async def read(self):
            return b"fake-wave-content"

    class _AsyncOpenContext:
        async def __aenter__(self):
            return _AsyncBinaryFile()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def _fake_open_file(path, mode):
        return _AsyncOpenContext()

    monkeypatch.setattr(audio_stream_mod.anyio, "open_file", _fake_open_file)

    class _AsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, data=None, files=None):
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "transcription": "transkrypcja",
                    "transcription_used_for_generation": "transkrypcja",
                    "text": " ",
                    "response_text": "",
                    "generated_text": " ",
                    "message": {"content": "40"},
                },
                text="",
            )

    monkeypatch.setattr(audio_stream_mod.httpx, "AsyncClient", _AsyncClient)

    result = await handler._invoke_multi_runtime(wav_path, 17)
    assert result["text"] == "transkrypcja"
    assert result["transcription"] == "transkrypcja"
    assert result["response_text"] == "40"


@pytest.mark.asyncio
async def test_invoke_multi_runtime_raises_for_http_and_empty_text(
    monkeypatch, tmp_path
):
    """Gemma4 runtime should reject HTTP errors and empty text payloads."""
    handler = _make_handler()
    wav_path = tmp_path / "recording.wav"
    wav_path.write_bytes(b"RIFF....WAVEfmt ")
    monkeypatch.setattr(
        handler, "_multi_runtime_respond_url", lambda: "http://runtime/v1/respond"
    )

    class _HttpErrorClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, data=None, files=None):
            return SimpleNamespace(status_code=503, json=lambda: {}, text="down")

    monkeypatch.setattr(audio_stream_mod.httpx, "AsyncClient", _HttpErrorClient)

    with pytest.raises(RuntimeError, match="Gemma4 audio runtime HTTP 503: down"):
        await handler._invoke_multi_runtime(wav_path, 7)

    class _EmptyTextClient(_HttpErrorClient):
        async def post(self, url, data=None, files=None):
            return SimpleNamespace(
                status_code=200,
                json=lambda: {"text": "", "transcription": "x"},
                text="",
            )

    monkeypatch.setattr(audio_stream_mod.httpx, "AsyncClient", _EmptyTextClient)

    with pytest.raises(RuntimeError, match="returned an empty response"):
        await handler._invoke_multi_runtime(wav_path, 8)


@pytest.mark.asyncio
async def test_process_native_multi_runtime_pipeline_handles_selection_and_health_check(
    monkeypatch, tmp_path
):
    """Native pipeline should stay native even if health precheck is false."""
    handler = _make_handler()
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    wav_path = session_dir / "recording.wav"
    wav_path.write_bytes(b"wav")
    timings_ms = {}

    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: False)
    assert (
        await handler._process_native_multi_runtime_pipeline(
            1, session_dir, wav_path, timings_ms, 0.0, MagicMock()
        )
        is False
    )

    handler.audio_engine = MagicMock()
    handler.audio_engine.speak = AsyncMock(
        return_value=np.array([1, 2], dtype=np.int16)
    )
    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        handler,
        "_multi_runtime_runtime_snapshot",
        lambda: {"audio_runtime_provider": "multi_runtime"},
    )
    monkeypatch.setattr(
        handler, "_multi_runtime_health_ok", AsyncMock(return_value=False)
    )
    update_calls = []
    monkeypatch.setattr(
        handler,
        "_update_voice_session_metadata",
        lambda _dir, payload: update_calls.append(payload),
    )
    monkeypatch.setattr(handler, "_build_runtime_metadata", lambda _agent: {"llm": "x"})
    monkeypatch.setattr(handler, "_connection_voice_mode", lambda _cid: "standard")
    invoke_multi_runtime = AsyncMock(
        return_value={"text": "test", "response_text": "test"}
    )
    monkeypatch.setattr(handler, "_invoke_multi_runtime", invoke_multi_runtime)
    monkeypatch.setattr(handler, "_send_json", AsyncMock())
    monkeypatch.setattr(handler, "_send_audio", AsyncMock())

    assert (
        await handler._process_native_multi_runtime_pipeline(
            2, session_dir, wav_path, timings_ms, 0.0, MagicMock()
        )
        is True
    )
    assert invoke_multi_runtime.await_count == 1
    assert update_calls[0]["pipeline_id"] == "multi_runtime_piper"
    assert update_calls[0]["audio_input_status"] == "verified"
    assert update_calls[0]["decoder_source"] == "multi_runtime"
    assert update_calls[0]["fallback_reason"] == ""


@pytest.mark.asyncio
async def test_process_native_multi_runtime_pipeline_success(monkeypatch, tmp_path):
    """Native pipeline success should update metadata and send TTS response."""
    handler = _make_handler()
    handler.audio_engine = MagicMock()
    handler.audio_engine.speak = AsyncMock(
        return_value=np.array([1, 2], dtype=np.int16)
    )
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    wav_path = session_dir / "recording.wav"
    wav_path.write_bytes(b"wav")
    timings_ms = {}
    sent_json = []
    sent_audio = []
    update_calls = []

    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        handler,
        "_multi_runtime_runtime_snapshot",
        lambda: {"audio_runtime_provider": "multi_runtime"},
    )
    monkeypatch.setattr(
        handler, "_multi_runtime_health_ok", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(
        handler,
        "_invoke_multi_runtime",
        AsyncMock(return_value={"text": "piec razy piec", "response_text": "25"}),
    )
    monkeypatch.setattr(
        handler,
        "_update_voice_session_metadata",
        lambda _dir, payload: update_calls.append(payload),
    )
    monkeypatch.setattr(handler, "_build_runtime_metadata", lambda _agent: {"llm": "x"})
    monkeypatch.setattr(handler, "_connection_voice_mode", lambda _cid: "summary")
    monkeypatch.setattr(
        handler,
        "_send_json",
        AsyncMock(side_effect=lambda cid, payload: sent_json.append(payload)),
    )
    monkeypatch.setattr(
        handler,
        "_send_audio",
        AsyncMock(side_effect=lambda cid, audio: sent_audio.append(audio)),
    )
    monkeypatch.setattr(handler, "_elapsed_ms", lambda _started: 12.5)

    result = await handler._process_native_multi_runtime_pipeline(
        3, session_dir, wav_path, timings_ms, 0.0, MagicMock()
    )

    assert result is True
    assert sent_json[0] == {"type": "processing", "status": "native_audio"}
    assert sent_json[1]["type"] == "transcription"
    assert sent_json[1]["text"] == "piec razy piec"
    assert sent_json[2] == {"type": "response_text", "text": "25"}
    assert sent_json[-1] == {"type": "complete"}
    assert len(sent_audio) == 1
    assert update_calls[0]["pipeline_id"] == "multi_runtime_piper"
    assert update_calls[0]["audio_input_status"] == "verified"
    assert update_calls[0]["decoder_source"] == "multi_runtime"
    assert update_calls[0]["fallback_reason"] == ""
    assert update_calls[0]["transcription"] == "piec razy piec"
    assert update_calls[0]["execution_context"] == VOICE_EXECUTION_CONTEXT
    assert update_calls[0]["history_scope"] == VOICE_HISTORY_SCOPE
    assert update_calls[1]["pipeline_id"] == "multi_runtime_piper"


@pytest.mark.asyncio
async def test_process_native_multi_runtime_pipeline_reports_error_on_native_failure(
    monkeypatch, tmp_path
):
    """Native multi_runtime failure should stop the pipeline instead of falling back."""
    handler = _make_handler()
    handler.audio_engine = MagicMock()
    handler.audio_engine.speak = AsyncMock(
        return_value=np.array([1, 2], dtype=np.int16)
    )
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    wav_path = session_dir / "recording.wav"
    wav_path.write_bytes(b"wav")
    timings_ms = {}
    sent_json = []
    update_calls = []

    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        handler,
        "_multi_runtime_runtime_snapshot",
        lambda: {"audio_runtime_provider": "multi_runtime"},
    )
    monkeypatch.setattr(
        handler, "_multi_runtime_health_ok", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(
        handler,
        "_invoke_multi_runtime",
        AsyncMock(side_effect=RuntimeError("native boom")),
    )
    monkeypatch.setattr(
        handler,
        "_update_voice_session_metadata",
        lambda _dir, payload: update_calls.append(payload),
    )
    monkeypatch.setattr(handler, "_build_runtime_metadata", lambda _agent: {"llm": "x"})
    monkeypatch.setattr(
        handler,
        "_send_json",
        AsyncMock(side_effect=lambda cid, payload: sent_json.append(payload)),
    )
    monkeypatch.setattr(handler, "_send_audio", AsyncMock())

    result = await handler._process_native_multi_runtime_pipeline(
        4, session_dir, wav_path, timings_ms, 0.0, MagicMock()
    )

    assert result is False
    assert any(item.get("type") == "error" for item in sent_json)
    assert update_calls[0]["audio_input_status"] == "failed"
    assert update_calls[0]["pipeline_id"] == "multi_runtime_piper"


@pytest.mark.asyncio
async def test_process_native_multi_runtime_pipeline_reports_error_without_audio_engine(
    monkeypatch, tmp_path
):
    handler = _make_handler()
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    wav_path = session_dir / "recording.wav"
    wav_path.write_bytes(b"wav")
    sent_json = []

    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        handler,
        "_send_json",
        AsyncMock(side_effect=lambda _cid, payload: sent_json.append(payload)),
    )

    result = await handler._process_native_multi_runtime_pipeline(
        5, session_dir, wav_path, {}, 0.0, MagicMock()
    )

    assert result is False
    assert sent_json[0]["type"] == "error"
    assert "Audio engine not available" in sent_json[0]["message"]


@pytest.mark.asyncio
async def test_process_native_multi_runtime_pipeline_reports_incomplete_result(
    monkeypatch, tmp_path
):
    handler = _make_handler()
    handler.audio_engine = MagicMock()
    handler.audio_engine.speak = AsyncMock(
        return_value=np.array([1, 2], dtype=np.int16)
    )
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    wav_path = session_dir / "recording.wav"
    wav_path.write_bytes(b"wav")
    timings_ms = {}
    sent_json = []
    update_calls = []

    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        handler,
        "_multi_runtime_runtime_snapshot",
        lambda: {"audio_runtime_provider": "multi_runtime"},
    )
    monkeypatch.setattr(
        handler, "_multi_runtime_health_ok", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(
        handler,
        "_invoke_multi_runtime",
        AsyncMock(return_value={"text": "", "response_text": ""}),
    )
    monkeypatch.setattr(
        handler,
        "_update_voice_session_metadata",
        lambda _dir, payload: update_calls.append(payload),
    )
    monkeypatch.setattr(handler, "_build_runtime_metadata", lambda _agent: {"llm": "x"})
    monkeypatch.setattr(
        handler,
        "_send_json",
        AsyncMock(side_effect=lambda _cid, payload: sent_json.append(payload)),
    )
    monkeypatch.setattr(handler, "_send_audio", AsyncMock())

    result = await handler._process_native_multi_runtime_pipeline(
        6, session_dir, wav_path, timings_ms, 0.0, MagicMock()
    )

    assert result is False
    assert any(item.get("type") == "error" for item in sent_json)
    assert update_calls[0]["audio_input_status"] == "failed"
    assert update_calls[0]["fallback_reason"] == ""


# ---------------------------------------------------------------------------
# _process_audio_buffer – no audio engine path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_process_audio_buffer_no_engine_sends_error(monkeypatch):
    """Without an audio engine _process_audio_buffer sends an error message."""
    handler = _make_handler()  # audio_engine=None
    cid = 30
    _add_connection(handler, cid)

    sent = []

    async def fake_send_json(_cid, payload):
        sent.append(payload)

    monkeypatch.setattr(handler, "_send_json", fake_send_json)

    audio_buffer = [np.array([1, 2, 3], dtype=np.int16)]
    await handler._process_audio_buffer(cid, audio_buffer, operator_agent=None)

    types = [m.get("type") for m in sent]
    assert "error" in types or "processing" in types


@pytest.mark.asyncio
async def test_process_encoded_audio_buffer_without_audio_engine_sends_error(
    monkeypatch, tmp_path
):
    """Encoded pipeline should fail cleanly when the engine is missing."""
    handler = _make_handler()
    cid = 32
    _add_connection(handler, cid)
    monkeypatch.setattr(audio_stream_mod, "VOICE_SESSION_ROOT", tmp_path)

    session_dir = tmp_path / "session"
    session_dir.mkdir(parents=True)
    (session_dir / "recording.wav").write_bytes(b"RIFFTEST")

    sent = []

    async def fake_send_json(_cid, payload):
        sent.append(payload)

    monkeypatch.setattr(handler, "_send_json", fake_send_json)
    monkeypatch.setattr(
        handler, "_persist_encoded_voice_session", lambda *a, **k: session_dir
    )
    monkeypatch.setattr(
        handler,
        "_load_wav_int16",
        lambda _path: (np.array([1, 2], dtype=np.int16), 16000),
    )
    monkeypatch.setattr(
        handler,
        "_normalize_recorded_audio",
        lambda audio: (audio, {"gain_applied": 1.0, "peak_before_normalization": 0.1}),
    )
    monkeypatch.setattr(handler, "_write_wav", lambda *a, **k: None)

    await handler._process_encoded_audio_buffer(
        cid,
        [b"encoded-chunk"],
        operator_agent=None,
        mime_type="audio/webm;codecs=opus",
    )

    assert any(msg.get("type") == "error" for msg in sent)


@pytest.mark.asyncio
async def test_handle_audio_data_auto_finalizes_on_silence(monkeypatch):
    """Silent chunks should auto-finalize a recording even without stop_recording."""
    handler = _make_handler(vad_threshold=0.1, silence_duration=0.0)
    cid = 77
    _add_connection(handler, cid, is_speaking=True)
    handler.active_connections[cid]["audio_buffer"] = [np.ones(32, dtype=np.int16)]
    handler.active_connections[cid]["speech_detected"] = True

    processed = []

    async def fake_process(
        connection_id, audio_buffer, operator_agent, sample_rate=16000
    ):
        processed.append(
            (connection_id, len(audio_buffer), operator_agent, sample_rate)
        )

    monkeypatch.setattr(handler, "_process_audio_buffer", fake_process)

    handler._handle_audio_data(cid, np.zeros(32, dtype=np.int16), operator_agent=None)
    await asyncio.sleep(0.05)

    assert processed
    assert handler.active_connections[cid]["is_speaking"] is False
    assert handler.active_connections[cid]["audio_buffer"] == []


@pytest.mark.asyncio
async def test_schedule_silence_finalize_reraises_cancelled_error(monkeypatch):
    """Cancelled silence-finalize tasks should clean up and propagate cancellation."""
    handler = _make_handler(vad_threshold=0.1, silence_duration=60.0)
    cid = 78
    _add_connection(handler, cid, is_speaking=True)
    handler.active_connections[cid]["audio_buffer"] = [np.ones(32, dtype=np.int16)]
    handler.active_connections[cid]["speech_detected"] = True

    handler._schedule_silence_finalize(cid, operator_agent=None, sample_rate=16000)
    task = handler.active_connections[cid]["silence_finalize_task"]
    assert isinstance(task, asyncio.Task)

    await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert handler.active_connections[cid]["silence_finalize_task"] is None


@pytest.mark.asyncio
async def test_native_full_direct_sends_generated_pcm_and_retains_context(
    monkeypatch, tmp_path
):
    handler = _make_handler()
    ws = _add_connection(handler, 1)
    second_ws = _add_connection(handler, 2)
    runtime = SimpleNamespace(provider="ollama", model_name="lfm3-omni:2b")
    native = audio_stream_mod.omni_native_dialogue
    voice = audio_stream_mod.omni_native_voice
    monkeypatch.setattr(audio_stream_mod, "get_active_llm_runtime", lambda: runtime)
    monkeypatch.setattr(voice, "get_active_llm_runtime", lambda: runtime)
    monkeypatch.setattr(native, "native_dialogue_available", lambda _: True)
    monkeypatch.setattr(audio_stream_mod.omni_pilot, "validate_image", lambda _: None)
    synth = AsyncMock()
    cascade = AsyncMock()
    monkeypatch.setattr(audio_stream_mod.ollama_audio, "synthesize_speech", synth)
    monkeypatch.setattr(audio_stream_mod.omni_pilot, "answer", cascade)
    store = SessionStore(str(tmp_path / "native-history.json"))
    saved = AsyncMock(wraps=voice.persist_turn)
    monkeypatch.setattr(voice, "persist_turn", saved)
    monkeypatch.setattr(audio_stream_mod, "get_session_store", lambda: store)

    @asynccontextmanager
    async def guard(**_kwargs):
        yield

    monkeypatch.setattr(voice, "runtime_request_guard", guard)
    pcm = b"\x00\x10" * 100
    wav = io.BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        stream.writeframes(pcm)

    clear_during_generation = False

    async def generate(_runtime, samples, _rate, _image, _history, *, mode):
        if clear_during_generation:
            store.clear_session(handler.active_connections[1]["direct_session_id"])
        if not any(samples):
            return native.NativeDialogueResult(mode, None, None, True, {})
        text = "Wynik" if mode == "interleaved" else None
        return native.NativeDialogueResult(
            mode, text, wav.getvalue(), False, {}, generation_count=1
        )

    model = AsyncMock(side_effect=generate)
    monkeypatch.setattr(native, "generate_native_turn", model)

    async def turn(connection_id, mode, samples, *, reconfigure=False, **options):
        await handler._handle_control_message(
            connection_id, '{"command":"voice_mode","mode":"direct"}', None
        )
        await handler._start_recording(
            connection_id, {"generation_mode": mode, **options}
        )
        handler._handle_audio_data(connection_id, samples, None)
        await handler._stop_recording(connection_id, None)
        if reconfigure:
            await handler._apply_audio_config(
                connection_id,
                {
                    "sample_rate": 48000,
                    "format": "mediarecorder",
                    "mime_type": "audio/webm",
                },
            )
        await handler.active_connections[connection_id]["native_task"]
        if reconfigure:
            await handler._apply_audio_config(
                connection_id, {"sample_rate": 16000, "format": "pcm16"}
            )

    await turn(1, "interleaved", pcm, image="cG5n", reconfigure=True)
    model.assert_awaited_with(runtime, pcm, 16000, b"png", [], mode="interleaved")
    await turn(1, "interleaved", bytes(len(pcm)))
    await turn(1, "interleaved", pcm)
    model.assert_awaited_with(
        runtime,
        pcm,
        16000,
        b"png",
        [
            {"role": "user", "pcm": pcm, "sample_rate": 16000},
            {"role": "assistant", "content": "Wynik"},
        ],
        mode="interleaved",
    )
    await turn(2, "audio", pcm)
    model.assert_awaited_with(runtime, pcm, 16000, None, [], mode="audio")
    events = [json.loads(call.args[0]) for call in ws.send_text.await_args_list]
    assert sum(event["type"] == "audio_response" for event in events) == 2
    assert (
        next(event for event in events if event.get("no_speech"))["generation_count"]
        == 0
    )
    assert events[-1]["generation_count"] == 1
    event = next(event for event in events if event["type"] == "audio_response")
    assert event["sample_rate"] == 24000
    assert base64.b64decode(event["audio"]) == pcm
    second_events = [
        json.loads(call.args[0]) for call in second_ws.send_text.await_args_list
    ]
    assert (
        next(event for event in second_events if event["type"] == "response_text")[
            "text"
        ]
        is None
    )
    assert saved.await_count == 3
    clear_during_generation = True
    await turn(1, "interleaved", pcm)
    last_event = json.loads(ws.send_text.await_args.args[0])
    assert last_event["reason_code"] == "omni_native_session_cleared"
    conn = handler.active_connections[1]
    session_id = conn["direct_session_id"]
    assert store.get_history(session_id) == []

    from venom_core.services import direct_voice

    clear_during_generation = False
    old_text = audio_stream_mod.HistoryMessage(
        role="user", content="Treść sprzed resetu"
    )
    monkeypatch.setattr(
        direct_voice,
        "complete_direct_turn",
        AsyncMock(return_value=("Direct", [old_text])),
    )
    await handler._reply_to_voice_transcript(
        1,
        old_text.content,
        operator_agent=None,
        runtime_metadata={},
        session_dir=tmp_path,
        pipeline_id="test",
    )
    assert conn["direct_history"] == [old_text]
    assert not store.clear_session(session_id)
    await turn(1, "interleaved", pcm)
    model.assert_awaited_with(runtime, pcm, 16000, None, [], mode="interleaved")
    assert "direct_history" not in conn
    cascade.assert_not_awaited()
    synth.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_full_reset_drains_before_ack_and_does_not_save(
    monkeypatch, tmp_path
):
    handler = _make_handler()
    ws = _add_connection(handler, 1)
    runtime = SimpleNamespace(provider="ollama", model_name="lfm3-omni:2b")
    native = audio_stream_mod.omni_native_dialogue
    voice = audio_stream_mod.omni_native_voice
    monkeypatch.setattr(audio_stream_mod, "get_active_llm_runtime", lambda: runtime)
    monkeypatch.setattr(native, "native_dialogue_available", lambda _: True)
    store = SessionStore(str(tmp_path / "native-history.json"))
    monkeypatch.setattr(audio_stream_mod, "get_session_store", lambda: store)
    started = asyncio.Event()
    drained = asyncio.Event()

    async def run(*_args):
        started.set()
        try:
            await asyncio.Future()
        finally:
            drained.set()

    monkeypatch.setattr(voice, "run_turn", run)
    saved = AsyncMock()
    monkeypatch.setattr(voice, "persist_turn", saved)
    await handler._apply_voice_mode(1, {"mode": "direct"})
    await handler._start_recording(1, {"generation_mode": "audio"})
    handler._handle_audio_data(1, b"\x00\x10" * 100, None)
    await handler._stop_recording(1, None)
    await asyncio.wait_for(started.wait(), timeout=1)
    await handler._handle_control_message(
        1, '{"command":"reset_native_dialogue","cancel_id":"one"}', None
    )
    assert drained.is_set()
    conn = handler.active_connections[1]
    assert conn["direct_session_id"]
    conn["direct_history"] = []
    assert json.loads(ws.send_text.await_args.args[0]) == {
        "type": "native_dialogue_reset",
        "cancel_id": "one",
        "cancelled": True,
    }
    saved.assert_not_awaited()
    events = [json.loads(call.args[0]) for call in ws.send_text.await_args_list]
    assert not any(event["type"] == "audio_response" for event in events)
    await handler._handle_control_message(1, '{"command":"end_native_dialogue"}', None)
    assert "direct_session_id" not in conn
    assert "direct_history" not in conn


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "phase", ["save", "send", "send_timeout", "ack_timeout", "ack_disconnect"]
)
async def test_native_full_late_cancellation_waits_for_committed_reply(
    monkeypatch, tmp_path, phase
):
    handler = _make_handler()
    ws = _add_connection(handler, 1)
    conn = handler.active_connections[1]
    if phase in {"send_timeout", "ack_timeout"}:
        monkeypatch.setattr(audio_stream_mod, "_NATIVE_REPLY_SEND_TIMEOUT_SECONDS", 0.2)
    if phase in {"ack_timeout", "ack_disconnect"}:

        async def fail_ack(packet):
            if json.loads(packet)["type"] == "native_dialogue_reset":
                if phase == "ack_disconnect":
                    raise audio_stream_mod.WebSocketDisconnect(1006)
                await asyncio.Future()

        ws.send_text.side_effect = fail_ack
    native = audio_stream_mod.omni_native_dialogue
    runtime = SimpleNamespace(provider="ollama", model_name="lfm3-omni:2b")
    monkeypatch.setattr(audio_stream_mod, "get_active_llm_runtime", lambda: runtime)
    monkeypatch.setattr(native, "native_dialogue_available", lambda _: True)
    store = SessionStore(str(tmp_path / "native-history.json"))
    monkeypatch.setattr(audio_stream_mod, "get_session_store", lambda: store)
    started = asyncio.Event()
    release_write = Event()
    release_send = asyncio.Event()
    loop = asyncio.get_running_loop()
    append = store.append_turn_once

    def append_turn(*args, **kwargs):
        if phase == "save":
            loop.call_soon_threadsafe(started.set)
            assert release_write.wait(timeout=5)
        return append(*args, **kwargs)

    send_audio = handler._send_audio

    async def send_turn(*args, **kwargs):
        if phase != "save":
            started.set()
            await release_send.wait()
        await send_audio(*args, **kwargs)

    monkeypatch.setattr(store, "append_turn_once", append_turn)
    monkeypatch.setattr(handler, "_send_audio", send_turn)
    wav = io.BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\\x00\\x10" * 100)
    result = native.NativeDialogueResult(
        "interleaved",
        "Zapisana odpowiedź",
        wav.getvalue(),
        False,
        {},
        generation_count=1,
    )
    monkeypatch.setattr(
        audio_stream_mod.omni_native_voice, "run_turn", AsyncMock(return_value=result)
    )
    await handler._apply_voice_mode(1, {"mode": "direct"})
    await handler._start_recording(1, {"generation_mode": "interleaved"})
    handler._handle_audio_data(1, b"\\x00\\x10" * 100, None)
    await handler._stop_recording(1, None)
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        cancel = asyncio.create_task(
            handler._handle_control_message(
                1, '{"command":"reset_native_dialogue","cancel_id":"late"}', None
            )
        )
        await asyncio.sleep(0)
        assert not cancel.done()
    finally:
        release_write.set()
        if phase != "send_timeout":
            release_send.set()
    await asyncio.wait_for(cancel, timeout=2)
    assert (
        store.get_history(conn["direct_session_id"])[-1]["content"]
        == "Zapisana odpowiedź"
    )
    events = [json.loads(call.args[0]) for call in ws.send_text.await_args_list]
    if phase in {"send_timeout", "ack_timeout", "ack_disconnect"}:
        ws.close.assert_awaited_once_with(
            code=1011, reason="native_reply_delivery_failed"
        )
        assert 1 not in handler.active_connections
        if phase == "send_timeout":
            assert events[-1]["type"] == "response_text"
            assert not any(event["type"] == "native_dialogue_reset" for event in events)
            return
    assert [event["type"] for event in events[-4:]] == [
        "response_text",
        "audio_response",
        "complete",
        "native_dialogue_reset",
    ]
    assert events[-1] == {
        "type": "native_dialogue_reset",
        "cancel_id": "late",
        "cancelled": False,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["reset", "disconnect"])
async def test_native_socket_stops_waiting_but_tracks_detached_write(
    monkeypatch, action
):
    handler = _make_handler()
    native = audio_stream_mod.omni_native_dialogue
    runtime = SimpleNamespace(provider="ollama", model_name="lfm3-omni:2b")
    monkeypatch.setattr(audio_stream_mod, "get_active_llm_runtime", lambda: runtime)
    monkeypatch.setattr(native, "native_dialogue_available", lambda _: True)
    monkeypatch.setattr(audio_stream_mod, "_NATIVE_DRAIN_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(
        audio_stream_mod, "_MODEL_RELEASE_PREPARE_TIMEOUT_SECONDS", 0.05
    )
    started = asyncio.Event()
    finish = asyncio.Event()

    async def save(_cid, conn, _pilot, _chunks):
        conn["native_saving"] = True
        started.set()
        await finish.wait()

    monkeypatch.setattr(handler, "_finish_native_recording", save)
    socket = SimpleNamespace(
        accept=AsyncMock(), close=AsyncMock(), send_text=AsyncMock()
    )
    connection_id = id(socket)

    async def receive():
        await handler._apply_voice_mode(connection_id, {"mode": "direct"})
        await handler._start_recording(
            connection_id, {"generation_mode": "interleaved"}
        )
        handler._handle_audio_data(connection_id, b"\\x00\\x10" * 100, None)
        await handler._stop_recording(connection_id, None)
        await started.wait()
        if action == "reset":
            return {"text": '{"command":"reset_native_dialogue","cancel_id":"late"}'}
        return {"type": "websocket.disconnect", "code": 1006}

    socket.receive = AsyncMock(side_effect=receive)
    try:
        await asyncio.wait_for(handler.handle_websocket(socket), timeout=1)
        assert not handler.active_connections
        [write] = handler._native_tasks
        assert not write.done()
        assert not handler.release_model_resource()
        assert all(
            json.loads(call.args[0])["type"] != "native_dialogue_reset"
            for call in socket.send_text.await_args_list
        )
        if action == "reset":
            socket.close.assert_awaited_once_with(
                code=1011, reason="native_reply_delivery_failed"
            )
        else:
            socket.close.assert_not_awaited()
        with pytest.raises(HTTPException, match="model_resources_work_not_drained"):
            await handler.prepare_model_release()
    finally:
        finish.set()
        await asyncio.gather(*handler._native_tasks, return_exceptions=True)
    await handler.prepare_model_release()
    assert handler.release_model_resource()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("voice_mode", "requested", "available", "reason"),
    [
        ("standard", "interleaved", True, "omni_native_invalid_input"),
        ("direct", "text", True, "omni_native_invalid_input"),
        ("direct", "audio", False, "omni_native_unavailable"),
    ],
)
async def test_native_full_rejects_unsupported_start_without_cascade(
    monkeypatch, voice_mode, requested, available, reason
):
    handler = _make_handler()
    ws = _add_connection(handler, 1)
    native = audio_stream_mod.omni_native_dialogue
    monkeypatch.setattr(audio_stream_mod, "get_active_llm_runtime", lambda: object())
    monkeypatch.setattr(native, "native_dialogue_available", lambda _: available)
    cascade = AsyncMock()
    monkeypatch.setattr(handler, "_process_audio_buffer", cascade)
    await handler._apply_voice_mode(1, {"mode": voice_mode})
    await handler._start_recording(1, {"generation_mode": requested})
    handler._handle_audio_data(1, b"\x00\x10" * 100, None)
    await handler._stop_recording(1, None)
    event = json.loads(ws.send_text.await_args.args[0])
    assert event["type"] == "error"
    assert event["reason_code"] == reason
    assert "native_task" not in handler.active_connections[1]
    cascade.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("samples, level", [(0, 0), (1600, 3000), (16000, 4)])
async def test_empty_voice_input_completes_before_inference(
    monkeypatch, tmp_path, samples, level
):
    handler = _make_handler()
    _add_connection(handler, 1)
    send = AsyncMock()
    monkeypatch.setattr(handler, "_send_json", send)
    await handler._start_recording(
        1, {"format": "mediarecorder", "detect_empty_input": True}
    )
    if samples:
        handler.active_connections[1]["audio_bytes_buffer"] = [b"encoded"]
        monkeypatch.setattr(
            handler, "_persist_encoded_voice_session", lambda *_: tmp_path
        )
        monkeypatch.setattr(
            handler,
            "_load_wav_int16",
            lambda _: (np.full(samples, level, np.int16), 16000),
        )
    await handler._stop_recording(1, None)
    send.assert_called_with(1, {"type": "complete", "status": "no_transcript"})
