from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

import services.multi_runtime.main as runtime_main
import venom_core.api.audio_stream as audio_stream_mod
import venom_core.main as core_main
from services.multi_runtime.engine import MultiRuntimeDaemon


def _make_test_daemon(engine_stub) -> MultiRuntimeDaemon:
    """Construct a daemon wired to a pre-built engine stub."""
    daemon = MultiRuntimeDaemon(cache_dir="models_cache/hf")
    daemon._target_engine = engine_stub  # noqa: SLF001
    return daemon


def test_probe_limits_match_supported_generation_length() -> None:
    payload = runtime_main.IntrospectionProbeRequest(
        prompt="test", output_token_ids=[1] * 8192, target_output_token_index=8191
    )
    assert len(payload.output_token_ids) == 8192
    with pytest.raises(ValueError):
        runtime_main.IntrospectionProbeRequest(
            prompt="test", output_token_ids=[1] * 8193
        )
    with pytest.raises(ValueError):
        runtime_main.IntrospectionProbeRequest(
            prompt="test", target_output_token_index=8192
        )


def test_exact_chat_model_is_checked_before_generation(monkeypatch) -> None:
    engine = SimpleNamespace(
        model_id="other/model",
        is_loaded=lambda: True,
        respond=MagicMock(return_value=("ok", 0.1)),
    )
    monkeypatch.setattr(runtime_main, "_daemon", _make_test_daemon(engine))
    client = TestClient(runtime_main.app)
    request = {
        "model": "expected/model",
        "messages": [{"role": "user", "content": "Hi"}],
    }
    response = client.post(
        "/v1/chat/completions", json={**request, "require_exact_model": True}
    )
    assert response.status_code == 503
    assert "runtime_identity_changed" in response.text
    engine.respond.assert_not_called()
    response = client.post(
        "/v1/chat/completions",
        json={**request, "require_exact_model": True, "stream": True},
    )
    assert response.status_code == 200
    assert "runtime_identity_changed" in response.text
    engine.respond.assert_not_called()
    response = client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200
    engine.respond.assert_called_once()


def test_byte_fallback_preserves_raw_token_bytes() -> None:
    from services.multi_runtime.chat_generation import ChatGeneration

    tokenizer = SimpleNamespace(
        decode=lambda *_args, **_kwargs: "\ufffd",
        convert_ids_to_tokens=lambda _id: "<0xF0>",
        all_special_ids=[],
    )
    assert ChatGeneration._token_payload(tokenizer, 1, -0.5)["bytes"] == [240]


def test_extract_text_prompt_from_openai_messages_prefers_latest_user_text() -> None:
    messages = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": [{"type": "text", "text": "pierwszy"}]},
        {"role": "user", "content": "drugi"},
    ]

    assert runtime_main._extract_text_prompt_from_openai_messages(messages) == "drugi"  # noqa: SLF001


def test_extract_image_urls_from_openai_messages() -> None:
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "opisz"}]},
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {"url": "https://example.test/a.png"},
                },
                {"type": "image_url", "image_url": "https://example.test/b.png"},
            ],
        },
    ]
    assert runtime_main._extract_image_urls_from_openai_messages(messages) == [  # noqa: SLF001
        "https://example.test/a.png",
        "https://example.test/b.png",
    ]


def test_extract_transcription_and_answer_from_generation_parses_json_payload() -> None:
    transcription, answer = (
        runtime_main._extract_transcription_and_answer_from_generation(  # noqa: SLF001
            '{"transcription":"Co to jest prostokąt?","answer":"Prostokąt to czworokąt."}'
        )
    )
    assert transcription == "Co to jest prostokąt?"
    assert answer == "Prostokąt to czworokąt."


def test_extract_transcription_and_answer_from_generation_falls_back_to_raw_text() -> (
    None
):
    transcription, answer = (
        runtime_main._extract_transcription_and_answer_from_generation(  # noqa: SLF001
            "To jest zwykła odpowiedź."
        )
    )
    assert transcription is None
    assert answer == "To jest zwykła odpowiedź."


def test_extract_transcription_and_answer_from_generation_accepts_empty_answer_json() -> (
    None
):
    transcription, answer = (
        runtime_main._extract_transcription_and_answer_from_generation(  # noqa: SLF001
            '{"transcription":"Ile to dwa razy dwa?","answer":""}'
        )
    )
    assert transcription == "Ile to dwa razy dwa?"
    assert answer == ""


def test_extract_transcription_and_answer_from_generation_preserves_falsey_values() -> (
    None
):
    transcription, answer = (
        runtime_main._extract_transcription_and_answer_from_generation(  # noqa: SLF001
            '{"transcription":0,"response":false}'
        )
    )
    assert transcription == "0"
    assert answer == "False"


def test_build_voice_session_record_exposes_native_audio_contract():
    record = audio_stream_mod._build_voice_session_record(
        Path("session-a"),
        {
            "voice_pipeline_mode": "native_multi_runtime",
            "pipeline_id": "multi_runtime_piper",
            "decoder_source": "multi_runtime",
            "native_audio_ms": 123.0,
            "transcription": "Co to?",
            "transcription_used_for_generation": "Co to?",
            "request_id": "req-1",
            "trace_id": "trace-1",
            "audio_hash": "hash-1",
            "execution_trace": [
                "input_router",
                "image_preprocessor",
                "main_generation",
                "audio_output",
            ],
        },
    )

    assert record["voice_session_mode"] == "native_audio"
    assert record["execution_trace_mode"] == "audio_only"
    assert record["execution_trace_annotations"][1]["status"] == "no-op"
    assert record["execution_trace_annotations"][2]["note"] == "model response"
    assert record["trace_inconsistent"] is False
    assert record["request_id"] == "req-1"
    assert record["trace_id"] == "trace-1"
    assert record["audio_hash"] == "hash-1"


def test_whisper_fallback_helpers_expose_runtime_contract():
    capabilities = core_main._build_whisper_fallback_runtime_capabilities("vllm")
    pipeline = core_main._build_whisper_fallback_voice_pipeline("vllm")
    snapshot = core_main._build_whisper_fallback_voice_runtime_snapshot(
        SimpleNamespace(
            runtime_id="vllm@localhost",
            provider="vllm",
            model_name="qwen3.5:latest",
            endpoint="http://localhost:8000",
            config_hash="abc",
        )
    )

    assert capabilities["compatibility_profile"] == "whisper_llm_piper_fallback"
    assert capabilities["fallbacks"]["voice_fallback_pipeline"] == "whisper_llm_piper"
    assert pipeline["stt"] == "faster_whisper"
    assert pipeline["tts"] == "piper"
    assert snapshot["voice_pipeline"]["profile"] == "whisper_llm_piper_fallback"


def test_build_voice_runtime_state_reports_switching_and_failed():
    runtime_snapshot = {
        "runtime_id": "ollama@localhost",
        "provider": "ollama",
        "model_name": "qwen3.5:latest",
    }
    latest_session = {
        "audio_runtime_provider": "ollama",
        "audio_runtime_model": "qwen3.5:latest",
        "pipeline_id": "whisper_llm_piper",
        "created_at": "2026-05-24T09:12:00+00:00",
    }
    runtime_alignment = core_main._build_voice_runtime_alignment(
        runtime_snapshot=runtime_snapshot,
        latest_session=latest_session,
    )

    switching_state = core_main._build_voice_runtime_state(
        runtime_snapshot=runtime_snapshot,
        latest_session=latest_session,
        runtime_alignment=runtime_alignment,
        runtime_switch_gate={"in_progress": True, "to_runtime": "multi_runtime"},
        last_runtime_switch={"reason": "manual switch"},
    )

    failed_state = core_main._build_voice_runtime_state(
        runtime_snapshot=runtime_snapshot,
        latest_session=latest_session,
        runtime_alignment=runtime_alignment,
        runtime_switch_gate={"in_progress": False},
        last_runtime_switch={"reason": "switch error: denied"},
    )

    assert switching_state["switch"]["state"] == "switching"
    assert switching_state["response"]["matches_active"] is True
    assert failed_state["switch"]["state"] == "failed"


def test_multi_runtime_transcribe_url_follows_service_origin(monkeypatch):
    handler = audio_stream_mod.AudioStreamHandler()
    monkeypatch.setattr(
        handler,
        "_multi_runtime_service_origin",
        lambda: "http://localhost:8014",
    )

    assert (
        handler._multi_runtime_transcribe_url()
        == "http://localhost:8014/audio/transcribe"
    )


@pytest.mark.asyncio
async def test_invoke_multi_runtime_rejects_missing_urls(monkeypatch, tmp_path):
    handler = audio_stream_mod.AudioStreamHandler()
    wav_path = tmp_path / "recording.wav"
    wav_path.write_bytes(b"RIFF....WAVEfmt ")

    monkeypatch.setattr(handler, "_multi_runtime_respond_url", lambda: "")

    with pytest.raises(RuntimeError, match="audio endpoint is not configured"):
        await handler._invoke_multi_runtime(wav_path, 17)


@pytest.mark.asyncio
async def test_audio_status_endpoint_includes_runtime_state(monkeypatch):
    class DummyHandler:
        def get_status(self, operator_agent=None):
            return {
                "enabled": True,
                "connected_clients": 1,
                "active_recordings": 0,
                "message": "ok",
            }

        def get_latest_voice_session(self):
            return {
                "session_id": "session-1",
                "created_at": "2026-05-24T09:12:00+00:00",
                "audio_runtime_provider": "ollama",
                "audio_runtime_model": "qwen3.5:latest",
            }

    monkeypatch.setattr(core_main, "audio_stream_handler", DummyHandler())
    monkeypatch.setattr(core_main, "operator_agent", object())
    monkeypatch.setattr(
        core_main,
        "_build_voice_runtime_snapshot",
        AsyncMock(
            return_value={
                "runtime_id": "ollama@localhost",
                "provider": "ollama",
                "model_name": "qwen3.5:latest",
            }
        ),
    )
    monkeypatch.setattr(
        core_main,
        "get_last_runtime_switch_event",
        lambda: {"at_utc": "2026-05-24T09:00:00+00:00"},
    )
    request = SimpleNamespace(url_for=lambda name: f"https://example.test/{name}")

    status = await core_main.audio_status_endpoint(request)

    assert status["runtime_alignment"]["response_runtime_fresh"] is True
    assert status["runtime_state"]["response"]["matches_active"] is True
    assert status["runtime_state"]["switch"]["state"] == "ready"


@pytest.mark.asyncio
async def test_audio_stream_native_pipeline_missing_engine_and_incomplete_result(
    monkeypatch, tmp_path
):
    handler = audio_stream_mod.AudioStreamHandler()
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    wav_path = session_dir / "recording.wav"
    wav_path.write_bytes(b"wav")
    sent_json = []
    update_calls = []

    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        handler,
        "_send_json",
        AsyncMock(side_effect=lambda _cid, payload: sent_json.append(payload)),
    )

    assert (
        await handler._process_native_multi_runtime_pipeline(
            5, session_dir, wav_path, {}, 0.0, MagicMock()
        )
        is False
    )
    assert sent_json[0]["type"] == "error"

    handler.audio_engine = MagicMock()
    handler.audio_engine.speak = AsyncMock(return_value=b"audio")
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
    sent_json.clear()

    assert (
        await handler._process_native_multi_runtime_pipeline(
            6, session_dir, wav_path, {}, 0.0, MagicMock()
        )
        is False
    )
    assert any(item.get("type") == "error" for item in sent_json)
    assert update_calls[0]["audio_input_status"] == "failed"


@pytest.mark.parametrize(
    ("temperature", "top_p", "expected_sampling"),
    [
        (0.2, 0.9, True),
        (0, None, False),
        (0, 0.9, False),
        (None, 0.9, True),
        (None, None, False),
    ],
)
def test_chat_completions_uses_pydantic_payload_and_sampling(
    monkeypatch, temperature, top_p, expected_sampling
) -> None:
    captured: dict[str, object] = {}

    class EngineStub:
        model_id = "google/gemma-4-E2B-it"

        def is_loaded(self) -> bool:
            return True

        def respond(self, _audio, **kwargs):
            captured.update(kwargs)
            generation = kwargs["generation"]
            generation.input_token_ids.extend([11, 12, 13, 14, 15, 16, 17])
            generation.output_token_ids.extend([20, 21, 22])
            return "to jest odpowiedz", 0.25

    daemon = _make_test_daemon(EngineStub())
    monkeypatch.setattr(runtime_main, "_daemon", daemon)

    client = TestClient(runtime_main.app)
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "google/gemma-4-E2B-it",
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "Ile to 5*5?"}]}
            ],
            "max_tokens": 77,
            "temperature": temperature,
            "top_p": top_p,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["choices"][0]["message"]["content"] == "to jest odpowiedz"
    assert captured["max_new_tokens"] == 77
    assert captured["do_sample"] is expected_sampling
    assert captured["temperature"] == temperature
    assert captured["top_p"] == top_p
    assert body["usage"] == {
        "prompt_tokens": 7,
        "completion_tokens": 3,
        "total_tokens": 10,
    }


def test_chat_completions_accepts_image_urls(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class EngineStub:
        model_id = "google/gemma-4-E2B-it"

        def is_loaded(self) -> bool:
            return True

        def respond(self, _audio, **kwargs):
            captured.update(kwargs)
            return "ok", 0.05

    daemon = _make_test_daemon(EngineStub())
    monkeypatch.setattr(runtime_main, "_daemon", daemon)

    async def _fake_image_from_url(_url: str):
        return object()

    monkeypatch.setattr(runtime_main, "_image_from_url", _fake_image_from_url)

    client = TestClient(runtime_main.app)
    response = client.post(
        "/v1/chat/completions",
        json={
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "co jest na obrazku"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "https://example.test/image.png"},
                        },
                    ],
                }
            ]
        },
    )

    assert response.status_code == 200
    assert isinstance(captured.get("images"), list)
    assert len(captured["images"]) == 1


def test_chat_completions_accepts_data_image_urls(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class EngineStub:
        model_id = "google/gemma-4-E2B-it"

        def is_loaded(self) -> bool:
            return True

        def respond(self, _audio, **kwargs):
            captured.update(kwargs)
            return "ok", 0.05

    daemon = _make_test_daemon(EngineStub())
    monkeypatch.setattr(runtime_main, "_daemon", daemon)

    def _fake_image_from_data_field(_data: str):
        return object()

    monkeypatch.setattr(
        runtime_main, "_image_from_data_field", _fake_image_from_data_field
    )

    client = TestClient(runtime_main.app)
    response = client.post(
        "/v1/chat/completions",
        json={
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,Zm9v"},
                        }
                    ],
                }
            ]
        },
    )

    assert response.status_code == 200
    assert isinstance(captured.get("images"), list)
    assert len(captured["images"]) == 1


def test_validate_image_url_rejects_private_hosts() -> None:
    runtime_main._validate_image_url("https://example.com/a.png")  # noqa: SLF001
    try:
        runtime_main._validate_image_url("http://127.0.0.1/a.png")  # noqa: SLF001
    except ValueError as exc:
        assert "Local/private hosts" in str(exc)
    else:
        raise AssertionError("Expected ValueError for private host")


def test_validate_image_url_honors_allowlist(monkeypatch) -> None:
    monkeypatch.setenv(
        "GEMMA4_AUDIO_IMAGE_ALLOWED_HOSTS", "example.com,cdn.example.com"
    )
    runtime_main._validate_image_url("https://example.com/a.png")  # noqa: SLF001
    try:
        runtime_main._validate_image_url("https://evil.example/a.png")  # noqa: SLF001
    except ValueError as exc:
        assert "not allowed by policy" in str(exc)
    else:
        raise AssertionError("Expected ValueError for disallowed host")


def test_image_from_path_blocks_when_policy_disabled(
    tmp_path: Path, monkeypatch
) -> None:
    sample = tmp_path / "a.png"
    sample.write_bytes(b"not-an-image")
    monkeypatch.delenv("GEMMA4_AUDIO_IMAGE_INPUT_DIR", raising=False)
    try:
        runtime_main._image_from_path(str(sample))  # noqa: SLF001
    except ValueError as exc:
        assert "disabled by policy" in str(exc)
    else:
        raise AssertionError("Expected ValueError when local file loading disabled")


def test_image_from_path_rejects_outside_allowed_dir(
    tmp_path: Path, monkeypatch
) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside.png"
    allowed.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(b"not-an-image")
    monkeypatch.setenv("GEMMA4_AUDIO_IMAGE_INPUT_DIR", str(allowed))
    try:
        runtime_main._image_from_path(str(outside))  # noqa: SLF001
    except ValueError as exc:
        assert "outside allowed input directory" in str(exc)
    else:
        raise AssertionError("Expected ValueError for path traversal/outside path")


def test_chat_completions_streams_actual_token_records(monkeypatch) -> None:
    class EngineStub:
        model_id = "actual-model"

        def is_loaded(self) -> bool:
            return True

        def respond(self, _audio, **kwargs):
            generation = kwargs["generation"]
            generation.input_token_ids.extend([1, 2, 3])
            generation.output_token_ids.extend([4, 5])
            record = {"token": "Hello", "token_id": 4, "logprob": -0.5}
            generation.on_chunk("Hello", [record])
            generation.on_chunk(" world", [])
            generation.finish_reason = "length"
            return "Hello world", 0.0

    daemon = MultiRuntimeDaemon(cache_dir="models_cache/hf")
    daemon._target_engine = EngineStub()
    monkeypatch.setattr(runtime_main, "_daemon", daemon)
    client = TestClient(runtime_main.app)
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "alias",
            "messages": [{"role": "user", "content": "hej"}],
            "stream": True,
            "stream_options": {"include_usage": True},
            "logprobs": True,
            "top_logprobs": 2,
        },
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    raw_packets = [
        line.removeprefix("data: ")
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    assert raw_packets[-1] == "[DONE]"
    packets = [json.loads(packet) for packet in raw_packets[:-1]]
    assert packets[0]["model"] == "actual-model"
    assert packets[0]["choices"][0]["delta"]["role"] == "assistant"
    assert packets[1]["choices"][0]["delta"]["content"] == "Hello"
    assert packets[1]["choices"][0]["logprobs"]["content"][0]["token_id"] == 4
    assert packets[2]["choices"][0]["delta"]["content"] == " world"
    assert packets[3]["choices"][0]["finish_reason"] == "length"
    assert packets[4]["usage"] == {
        "prompt_tokens": 3,
        "completion_tokens": 2,
        "total_tokens": 5,
    }
    assert packets[4]["generation"]["input_token_ids"] == [1, 2, 3]
    assert packets[4]["generation"]["output_token_ids"] == [4, 5]


@pytest.mark.asyncio
async def test_chat_completions_does_not_decrement_inflight_when_reservation_fails(
    monkeypatch,
) -> None:
    class EngineStub:
        model_id = "google/gemma-4-E2B-it"

        def is_loaded(self) -> bool:
            return True

        def respond(self, _audio, **kwargs):
            return "ok", 0.01

    daemon = _make_test_daemon(EngineStub())
    monkeypatch.setattr(runtime_main, "_daemon", daemon)

    @asynccontextmanager
    async def _reserve_fail(_daemon):
        raise RuntimeError("reservation failed")
        yield None  # pragma: no cover

    called = {"decrement": 0}

    async def _decrement_track() -> int:
        called["decrement"] += 1
        return 0

    monkeypatch.setattr(runtime_main, "_reserve_ready_engine", _reserve_fail)
    monkeypatch.setattr(runtime_main, "_decrement_respond_inflight", _decrement_track)

    payload = runtime_main.ChatCompletionRequest(
        model="google/gemma-4-E2B-it",
        messages=[runtime_main.ChatCompletionMessage(role="user", content="hej")],
    )

    with pytest.raises(runtime_main.HTTPException, match="reservation failed"):
        await runtime_main.chat_completions(payload)

    assert called["decrement"] == 0


@pytest.mark.asyncio
async def test_respond_returns_503_before_inflight_when_model_not_loaded(
    monkeypatch,
) -> None:
    class EngineStub:
        def is_loaded(self) -> bool:
            return False

    class DaemonStub:
        def active_engine(self):
            return EngineStub()

    monkeypatch.setattr(runtime_main, "get_daemon", lambda: DaemonStub())

    calls = {"inc": 0, "dec": 0}

    async def _increment_ok() -> None:
        calls["inc"] += 1

    async def _decrement_ok() -> int:
        calls["dec"] += 1
        return 0

    monkeypatch.setattr(runtime_main, "_increment_respond_inflight", _increment_ok)
    monkeypatch.setattr(runtime_main, "_decrement_respond_inflight", _decrement_ok)

    request = runtime_main.Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/v1/respond",
            "headers": [],
            "query_string": b"",
        }
    )

    with pytest.raises(runtime_main.HTTPException) as exc_info:
        await runtime_main.respond(request)

    assert exc_info.value.status_code == 503
    assert calls["inc"] == 0
    assert calls["dec"] == 0


@pytest.mark.asyncio
async def test_lifespan_waits_for_startup_before_unloading(monkeypatch):
    started = asyncio.Event()
    finish_loading = asyncio.Event()
    events = []

    async def load():
        started.set()
        await finish_loading.wait()
        events.append("loaded")

    daemon = SimpleNamespace(unload_all=lambda: events.append("unloaded"))
    executor = MagicMock()
    monkeypatch.setattr(runtime_main, "_startup_model_loader", load)
    monkeypatch.setattr(runtime_main, "_daemon", daemon)
    monkeypatch.setattr(runtime_main, "_PROBE_EXECUTOR", executor)
    context = runtime_main.lifespan(runtime_main.app)
    await context.__aenter__()
    await started.wait()
    shutdown = asyncio.create_task(context.__aexit__(None, None, None))
    await asyncio.sleep(0)
    assert not shutdown.done()
    assert events == []
    finish_loading.set()
    await asyncio.wait_for(shutdown, timeout=2)
    assert events == ["loaded", "unloaded"]
    executor.shutdown.assert_called_once_with(wait=False, cancel_futures=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("cancellations", [1, 2])
async def test_lifespan_joins_loading_thread_after_shutdown_cancellation(
    monkeypatch, cancellations
):
    import threading

    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    worker_finished = asyncio.Event()
    finish_loading = threading.Event()
    events = []
    loader_task = None

    def load_in_worker():
        loop.call_soon_threadsafe(started.set)
        try:
            if not finish_loading.wait(timeout=5):
                raise TimeoutError("Test did not release the loading worker")
            events.append("loaded")
        finally:
            loop.call_soon_threadsafe(worker_finished.set)

    async def load():
        nonlocal loader_task
        loader_task = asyncio.current_task()
        await asyncio.to_thread(load_in_worker)

    daemon = SimpleNamespace(unload_all=lambda: events.append("unloaded"))
    executor = MagicMock()
    monkeypatch.setattr(runtime_main, "_startup_model_loader", load)
    monkeypatch.setattr(runtime_main, "_daemon", daemon)
    monkeypatch.setattr(runtime_main, "_PROBE_EXECUTOR", executor)
    context = runtime_main.lifespan(runtime_main.app)
    await context.__aenter__()
    await asyncio.wait_for(started.wait(), timeout=5)
    shutdown = asyncio.create_task(context.__aexit__(None, None, None))
    try:
        await asyncio.sleep(0)
        assert loader_task is not None
        for _ in range(cancellations):
            assert shutdown.cancel()
            await asyncio.sleep(0)
            assert loader_task.cancelling() == 0
            assert not shutdown.done()
            assert events == []
            executor.shutdown.assert_not_called()
    finally:
        finish_loading.set()
        await asyncio.wait_for(worker_finished.wait(), timeout=5)
        result = await asyncio.wait_for(
            asyncio.gather(shutdown, return_exceptions=True), timeout=5
        )

    assert isinstance(result[0], asyncio.CancelledError)
    assert events == ["loaded", "unloaded"]
    executor.shutdown.assert_called_once_with(wait=False, cancel_futures=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["startup", "unload"])
async def test_lifespan_shuts_down_probe_executor_after_cleanup_errors(
    monkeypatch, failure
):
    daemon = SimpleNamespace(
        unload_all=MagicMock(
            side_effect=RuntimeError("unload failed") if failure == "unload" else None
        )
    )
    executor = MagicMock()
    monkeypatch.setattr(
        runtime_main,
        "_startup_model_loader",
        AsyncMock(
            side_effect=RuntimeError("startup failed") if failure == "startup" else None
        ),
    )
    monkeypatch.setattr(runtime_main, "_daemon", daemon)
    monkeypatch.setattr(runtime_main, "_PROBE_EXECUTOR", executor)
    with pytest.raises(RuntimeError, match=f"{failure} failed"):
        async with runtime_main.lifespan(runtime_main.app):
            pass
    daemon.unload_all.assert_called_once()
    executor.shutdown.assert_called_once_with(wait=False, cancel_futures=True)


@pytest.mark.asyncio
async def test_lifespan_cleans_up_after_request_context_error(monkeypatch):
    daemon = SimpleNamespace(unload_all=MagicMock())
    executor = MagicMock()
    monkeypatch.setattr(runtime_main, "_startup_model_loader", AsyncMock())
    monkeypatch.setattr(runtime_main, "_daemon", daemon)
    monkeypatch.setattr(runtime_main, "_PROBE_EXECUTOR", executor)
    context_error = ValueError("context error")
    with pytest.raises(ValueError, match="context error"):
        async with runtime_main.lifespan(runtime_main.app):
            raise context_error
    daemon.unload_all.assert_called_once()
    executor.shutdown.assert_called_once()


@pytest.mark.asyncio
async def test_restart_task_retained_until_exec_and_failure_reported(
    monkeypatch, caplog
):
    daemon = SimpleNamespace(unload_all=MagicMock())
    monkeypatch.setattr(runtime_main, "get_daemon", lambda: daemon)
    lock = MagicMock()
    monkeypatch.setattr(
        runtime_main,
        "_acquire_lifecycle_lock_after_drain",
        AsyncMock(return_value=lock),
    )
    monkeypatch.setattr(runtime_main, "_RESTART_TASKS", set())
    executed = MagicMock(side_effect=OSError("exec failed"))
    monkeypatch.setattr(runtime_main.os, "execv", executed)
    response = await runtime_main.daemon_restart()
    assert response.status == "restarting"
    assert len(runtime_main._RESTART_TASKS) == 1
    task = next(iter(runtime_main._RESTART_TASKS))
    result = await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)
    assert isinstance(result[0], OSError)
    executed.assert_called_once_with(
        runtime_main.sys.executable,
        [runtime_main.sys.executable] + runtime_main.sys.argv,
    )
    assert not runtime_main._RESTART_TASKS
    assert "Daemon process restart failed" in caplog.text
    lock.release.assert_called_once()


@pytest.mark.asyncio
async def test_voice_replay_reads_audio_off_event_loop(monkeypatch, tmp_path):
    import threading

    from scripts.dev import multi_runtime_voice_session_replay as replay

    audio_path = tmp_path / "recording.wav"
    audio_path.write_bytes(b"recorded wav")
    event_loop_thread = threading.get_ident()
    read_threads = []
    original_read = Path.read_bytes

    def read_bytes(path):
        read_threads.append(threading.get_ident())
        return original_read(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    response = MagicMock(status_code=200)
    response.json.return_value = {"ok": True}
    client = AsyncMock()
    client.post.return_value = response
    context = AsyncMock()
    context.__aenter__.return_value = client
    monkeypatch.setattr(replay.httpx, "AsyncClient", lambda **kwargs: context)
    args = SimpleNamespace(
        session_dir=None,
        audio=str(audio_path),
        base_url="http://localhost:8900",
        task="question",
        question="",
        system_prompt="",
        max_new_tokens=8,
        timeout=5,
    )
    assert await replay._run(args) == 0
    assert read_threads
    assert all(thread != event_loop_thread for thread in read_threads)
    assert client.post.call_args.kwargs["files"]["audio"] == (
        "recording.wav",
        b"recorded wav",
        "audio/wav",
    )


def test_chat_generation_streamer_uses_full_vocabulary_logprobs() -> None:
    torch = pytest.importorskip("torch")
    pytest.importorskip("transformers")
    from services.multi_runtime.chat_generation import ChatGeneration

    class TinyTokenizer:
        all_special_ids = [0]

        def decode(self, ids, *, skip_special_tokens, **_kwargs):
            tokens = {0: "<eos>", 1: "A", 2: " B", 3: " C"}
            return "".join(
                tokens[i] for i in ids if not (skip_special_tokens and i == 0)
            )

    chunks = []
    capture = ChatGeneration(
        include_logprobs=True,
        top_logprobs=1,
        on_chunk=lambda text, records: chunks.append((text, records)),
    )
    options = capture.generate_options(TinyTokenizer())
    streamer = options["streamer"]
    processor = options["logits_processor"][0]
    stopper = options["stopping_criteria"][0]
    prompt = torch.tensor([[2, 1, 3]])
    streamer.put(prompt)
    assert capture.input_token_ids == [2, 1, 3]
    assert not stopper(prompt, None)
    capture.cancel_event.set()
    assert stopper(prompt, None)

    logits = torch.tensor([[0.0, 1.0, 2.0, 3.0]])
    assert processor(prompt, logits) is logits
    streamer.put(torch.tensor([2]))
    processor(prompt, logits)
    streamer.put(torch.tensor([0]))
    streamer.end()
    capture.finalize(
        SimpleNamespace(generation_config=SimpleNamespace(eos_token_id=0)), 2
    )

    assert capture.output_token_ids == [2, 0]
    assert capture.text == " B"
    assert capture.finish_reason == "stop"
    assert "".join(text for text, _ in chunks) == capture.text
    records = [record for _, packet in chunks for record in packet]
    assert records == capture.logprobs
    expected = float(logits[0].log_softmax(dim=0)[2])
    assert records[0]["logprob"] == pytest.approx(expected)
    assert records[0]["token_id"] == 2
    assert records[0]["top_logprobs"][0]["token_id"] == 3
    assert records[0]["top_logprobs"][0]["logprob"] < 0
    assert records[1]["special_token"] is True


@pytest.mark.asyncio
async def test_chat_stream_disconnect_signals_generation_without_releasing_engine(
    monkeypatch,
) -> None:
    from threading import Event

    from services.multi_runtime.chat_generation import ChatGeneration

    active = Event()
    done = Event()
    captured = ChatGeneration()

    class EngineStub:
        model_id = "actual-model"

        def is_loaded(self) -> bool:
            return True

        def respond(self, _audio, **kwargs):
            generation = kwargs["generation"]
            active.set()
            assert generation.cancel_event.wait(timeout=3)
            assert runtime_main._respond_inflight_requests > 0
            done.set()
            return "", 0.0

    daemon = _make_test_daemon(EngineStub())
    stream = runtime_main._stream_chat_generation(
        daemon,
        runtime_main.ChatCompletionRequest(stream=True),
        [],
        "hej",
        [],
        captured,
        "chatcmpl-test",
        0,
    )
    await anext(stream)
    assert await asyncio.to_thread(active.wait, 3)
    await stream.aclose()
    assert captured.cancel_event.is_set()
    assert await asyncio.to_thread(done.wait, 3)
    deadline = asyncio.get_running_loop().time() + 3
    while (
        runtime_main._respond_inflight_requests
        and asyncio.get_running_loop().time() < deadline
    ):
        await asyncio.sleep(0.01)
    assert runtime_main._respond_inflight_requests == 0
