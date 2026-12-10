import asyncio
import sys
from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.requests import Request
from starlette.responses import Response

import venom_core.main as main_module
from venom_core.api.routes.system import _iter_routes
from venom_core.nodes.protocol import MessageType


def test_extract_available_local_models_filters_by_provider():
    models = [
        {"provider": "ollama", "name": "m1"},
        {"provider": "vllm", "name": "m2"},
        {"provider": "ollama", "name": ""},
    ]
    assert main_module._extract_available_local_models(models, "ollama") == {"m1"}


def test_extract_available_local_models_casts_name_to_string():
    models = [
        {"provider": "ollama", "name": 123},
        {"provider": "ollama", "name": None},
    ]
    assert main_module._extract_available_local_models(models, "ollama") == {"123"}


def test_extract_available_local_models_skips_missing_name_key():
    models = [
        {"provider": "ollama"},
        {"provider": "ollama", "name": ""},
        {"provider": "ollama", "name": "ok"},
    ]
    assert main_module._extract_available_local_models(models, "ollama") == {"ok"}


def test_main_app_includes_runtime_and_system_routes():
    """Main app should expose the expected runtime/system route prefixes."""
    paths = {
        route.path
        for route in _iter_routes(main_module.app.routes)
        if hasattr(route, "path")
    }

    assert "/api/v1/system/llm-servers" in paths
    assert "/api/v1/system/llm-servers/active" in paths
    assert "/api/v1/system/llm-runtime/options" in paths
    assert "/api/v1/audio/status" in paths
    assert "/api/v1/audio/routes/profile" in paths


def test_select_startup_model_priority_chain():
    available = {"model-a", "model-b"}
    assert (
        main_module._select_startup_model(available, "model-a", "model-b") == "model-a"
    )
    assert (
        main_module._select_startup_model(available, "missing", "model-b") == "model-b"
    )
    assert (
        main_module._select_startup_model({"model-x"}, "missing", "missing")
        == "model-x"
    )


def test_voice_route_config_snapshot_normalizes_values(monkeypatch):
    monkeypatch.setattr(main_module.SETTINGS, "VOICE_ROUTE_PROFILE", "GEMMA4")
    monkeypatch.setattr(main_module.SETTINGS, "AUDIO_DECODER_PROFILE", "HYBRID")
    monkeypatch.setattr(
        main_module.SETTINGS,
        "AUDIO_DECODER_CHAIN",
        "gemma_native,faster_whisper",
    )

    snapshot = main_module._voice_route_config_snapshot()

    assert snapshot["voice_route_profile"] == "gemma4"
    assert snapshot["audio_decoder_profile"] == "hybrid"
    assert snapshot["audio_decoder_chain"] == ["gemma_native", "faster_whisper"]
    assert snapshot["audio_decoder_chain_effective"] == [
        "gemma_native",
        "faster_whisper",
    ]


def test_validate_voice_route_contract_rejects_chat_text_with_decoder_chain():
    with pytest.raises(main_module.HTTPException) as excinfo:
        main_module._validate_voice_route_contract(
            voice_route_profile="chat_tekstowy",
            audio_decoder_profile="hybrid",
            audio_decoder_chain=["gemma_native", "faster_whisper"],
        )
    assert excinfo.value.status_code == 400


def test_validate_voice_route_contract_rejects_gemma4_without_native_first_decoder():
    with pytest.raises(main_module.HTTPException) as excinfo:
        main_module._validate_voice_route_contract(
            voice_route_profile="gemma4",
            audio_decoder_profile="faster_whisper",
            audio_decoder_chain=["faster_whisper"],
        )
    assert excinfo.value.status_code == 400


def test_validate_voice_route_contract_rejects_local_route_native_profile():
    with pytest.raises(main_module.HTTPException) as excinfo:
        main_module._validate_voice_route_contract(
            voice_route_profile="runtime_lokalny",
            audio_decoder_profile="gemma_native",
            audio_decoder_chain=[],
        )
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_build_voice_runtime_snapshot_returns_whisper_fallback_for_non_ollama(
    monkeypatch,
):
    monkeypatch.setattr(
        main_module,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(
            runtime_id="vllm@localhost",
            provider="vllm",
            model_name="gemma4:latest",
            endpoint="http://localhost:8000",
            config_hash="abc123",
        ),
    )

    snapshot = await main_module._build_voice_runtime_snapshot()
    assert snapshot is not None
    assert snapshot["provider"] == "vllm"
    assert snapshot["voice_pipeline"]["profile"] == "whisper_llm_piper_fallback"
    assert snapshot["voice_pipeline"]["stt"] == "faster_whisper"


@pytest.mark.asyncio
async def test_build_voice_runtime_snapshot_returns_pipeline_snapshot(monkeypatch):
    main_module._voice_runtime_snapshot_cache["entry"] = None
    monkeypatch.setattr(
        main_module,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(
            runtime_id="ollama@localhost",
            provider="ollama",
            model_name="gemma4:latest",
            endpoint="http://localhost:11434",
            config_hash="abc123",
        ),
    )

    class DummyCaps:
        def to_dict(self):
            return {"compatibility_profile": "multimodal_audio"}

    class DummyPipeline:
        def to_dict(self):
            return {"stt": "faster_whisper"}

    monkeypatch.setattr(
        main_module,
        "OllamaClient",
        lambda endpoint: SimpleNamespace(endpoint=endpoint),
    )
    monkeypatch.setattr(
        main_module,
        "probe_ollama_runtime_capabilities",
        AsyncMock(return_value=DummyCaps()),
    )
    monkeypatch.setattr(
        main_module,
        "resolve_voice_pipeline",
        lambda _caps: DummyPipeline(),
    )

    snapshot = await main_module._build_voice_runtime_snapshot()

    assert snapshot["runtime_id"] == "ollama@localhost"
    assert snapshot["provider"] == "ollama"
    assert snapshot["runtime_capabilities"]["compatibility_profile"] == (
        "multimodal_audio"
    )
    assert snapshot["voice_pipeline"]["stt"] == "faster_whisper"


@pytest.mark.asyncio
async def test_build_voice_runtime_snapshot_uses_fresh_cache(monkeypatch):
    runtime = SimpleNamespace(
        runtime_id="ollama@localhost",
        provider="ollama",
        model_name="qwen2.5-coder:3b",
        endpoint="http://localhost:11434",
        config_hash="cfg-cache",
    )
    monkeypatch.setattr(main_module, "get_active_llm_runtime", lambda: runtime)

    cache_key = "|".join(
        [runtime.provider, runtime.model_name, runtime.endpoint, runtime.config_hash]
    )
    main_module._voice_runtime_snapshot_cache["entry"] = {
        "key": cache_key,
        "snapshot": {
            "runtime_id": runtime.runtime_id,
            "provider": runtime.provider,
            "model_name": runtime.model_name,
            "endpoint": runtime.endpoint,
            "voice_pipeline": {"stt": "cached"},
        },
        "captured_at": asyncio.get_running_loop().time(),
    }

    probe_mock = AsyncMock()
    monkeypatch.setattr(main_module, "probe_ollama_runtime_capabilities", probe_mock)

    snapshot = await main_module._build_voice_runtime_snapshot()

    assert snapshot["voice_pipeline"]["stt"] == "cached"
    probe_mock.assert_not_called()


@pytest.mark.asyncio
async def test_build_voice_runtime_snapshot_returns_stale_snapshot_on_probe_failure(
    monkeypatch,
):
    runtime = SimpleNamespace(
        runtime_id="ollama@localhost",
        provider="ollama",
        model_name="qwen2.5-coder:3b",
        endpoint="http://localhost:11434",
        config_hash="cfg-stale",
    )
    monkeypatch.setattr(main_module, "get_active_llm_runtime", lambda: runtime)
    cache_key = "|".join(
        [runtime.provider, runtime.model_name, runtime.endpoint, runtime.config_hash]
    )
    main_module._voice_runtime_snapshot_cache["entry"] = {
        "key": cache_key,
        "snapshot": {
            "runtime_id": runtime.runtime_id,
            "provider": runtime.provider,
            "model_name": runtime.model_name,
            "endpoint": runtime.endpoint,
            "voice_pipeline": {"stt": "old"},
        },
        "captured_at": 0.0,
    }

    monkeypatch.setattr(
        main_module, "OllamaClient", lambda endpoint: SimpleNamespace(endpoint=endpoint)
    )
    monkeypatch.setattr(
        main_module,
        "probe_ollama_runtime_capabilities",
        AsyncMock(side_effect=RuntimeError("probe failed")),
    )

    snapshot = await main_module._build_voice_runtime_snapshot()

    assert snapshot["stale"] is True
    assert snapshot["stale_reason"] == "probe failed"
    assert snapshot["voice_pipeline"]["stt"] == "old"


@pytest.mark.asyncio
async def test_build_voice_runtime_snapshot_returns_gemma4_audio_snapshot_enabled(
    monkeypatch,
):
    monkeypatch.setattr(
        main_module,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(
            runtime_id="multi_runtime@localhost",
            provider="multi_runtime",
            model_name="google/gemma-4-E2B-it",
            endpoint="http://127.0.0.1:8014",
            config_hash="cfg123",
        ),
    )
    monkeypatch.setattr(
        main_module,
        "SETTINGS",
        SimpleNamespace(
            GEMMA4_AUDIO_ENABLED=True,
            GEMMA4_AUDIO_SUPPORTS_AUDIO=True,
            GEMMA4_AUDIO_SUPPORTS_TEXT=True,
            GEMMA4_AUDIO_MODEL_ID="google/gemma-4-E2B-it",
            GEMMA4_AUDIO_ENDPOINT="http://127.0.0.1:8014",
        ),
    )

    snapshot = await main_module._build_voice_runtime_snapshot()

    assert snapshot["runtime_id"] == "multi_runtime@localhost"
    assert snapshot["provider"] == "multi_runtime"
    assert snapshot["runtime_capabilities"]["compatibility_profile"] == (
        "multi_runtime_native"
    )
    assert snapshot["runtime_capabilities"]["probe_status"] == "verified"
    assert snapshot["voice_pipeline"]["stt"] == "native_audio"


@pytest.mark.asyncio
async def test_build_voice_runtime_snapshot_returns_gemma4_audio_snapshot_metadata_only(
    monkeypatch,
):
    monkeypatch.setattr(
        main_module,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(
            runtime_id="multi_runtime@localhost",
            provider="multi_runtime",
            model_name="",
            endpoint="",
            config_hash="cfg999",
        ),
    )
    monkeypatch.setattr(
        main_module,
        "SETTINGS",
        SimpleNamespace(
            GEMMA4_AUDIO_ENABLED=False,
            GEMMA4_AUDIO_SUPPORTS_AUDIO=True,
            GEMMA4_AUDIO_SUPPORTS_TEXT=True,
            GEMMA4_AUDIO_MODEL_ID="google/gemma-4-E4B-it",
            GEMMA4_AUDIO_ENDPOINT="http://127.0.0.1:8014",
        ),
    )

    snapshot = await main_module._build_voice_runtime_snapshot()

    assert snapshot["model_name"] == "google/gemma-4-E4B-it"
    assert snapshot["endpoint"] == "http://127.0.0.1:8014"
    assert snapshot["runtime_capabilities"]["probe_status"] == "metadata_only"
    assert snapshot["runtime_capabilities"]["probes"]["health"]["reason"] == (
        "runtime_not_enabled"
    )
    assert snapshot["voice_pipeline"]["stt"] == "faster_whisper"


@pytest.mark.asyncio
async def test_audio_status_endpoint_includes_latest_session_download_url(monkeypatch):
    class DummyHandler:
        def get_status(self, operator_agent=None):
            return {
                "enabled": True,
                "connected_clients": 1,
                "active_recordings": 0,
                "message": "ok",
            }

        def get_latest_voice_session(self):
            return {"session_id": "session-1", "transcription": "hello"}

    monkeypatch.setattr(main_module, "audio_stream_handler", DummyHandler())
    monkeypatch.setattr(main_module, "operator_agent", object())
    monkeypatch.setattr(main_module, "get_last_runtime_switch_event", lambda: None)
    monkeypatch.setattr(
        main_module,
        "_build_voice_runtime_snapshot",
        AsyncMock(
            return_value={
                "runtime_id": "ollama@localhost",
                "provider": "ollama",
                "model_name": "gemma4:latest",
            }
        ),
    )
    request = SimpleNamespace(url_for=lambda name: f"https://example.test/{name}")

    status = await main_module.audio_status_endpoint(request)

    assert status["enabled"] is True
    assert status["latest_voice_session"]["download_url"] == (
        "https://example.test/download_latest_voice_session"
    )
    assert status["latest_voice_session"]["transcription"] == "hello"
    assert status["runtime_snapshot"]["model_name"] == "gemma4:latest"
    assert status["runtime_alignment"]["active_provider"] == "ollama"
    assert status["runtime_alignment"]["active_model"] == "gemma4:latest"
    assert status["runtime_alignment"]["response_runtime_fresh"] is True
    assert status["runtime_state"]["active"]["runtime_id"] == "ollama@localhost"
    assert status["runtime_state"]["switch"]["state"] == "idle"


@pytest.mark.asyncio
async def test_audio_status_endpoint_returns_disabled_state_without_handler(
    monkeypatch,
):
    monkeypatch.setattr(main_module, "audio_stream_handler", None)
    monkeypatch.setattr(main_module, "get_last_runtime_switch_event", lambda: None)
    monkeypatch.setattr(
        main_module,
        "_build_voice_runtime_snapshot",
        AsyncMock(return_value={"runtime_id": "ollama@localhost"}),
    )
    request = SimpleNamespace(url_for=lambda name: f"https://example.test/{name}")

    status = await main_module.audio_status_endpoint(request)

    assert status["enabled"] is False
    assert status["message"] == "Audio interface is disabled or not initialized."
    assert status["runtime_snapshot"]["runtime_id"] == "ollama@localhost"
    assert status["runtime_state"]["active"]["runtime_id"] == "ollama@localhost"


@pytest.mark.asyncio
async def test_audio_status_endpoint_handles_runtime_snapshot_failure(monkeypatch):
    monkeypatch.setattr(main_module, "audio_stream_handler", None)
    monkeypatch.setattr(main_module, "get_last_runtime_switch_event", lambda: None)
    monkeypatch.setattr(
        main_module,
        "_build_voice_runtime_snapshot",
        AsyncMock(side_effect=RuntimeError("boom")),
    )
    request = SimpleNamespace(url_for=lambda name: f"https://example.test/{name}")

    status = await main_module.audio_status_endpoint(request)

    assert status["enabled"] is False
    assert status["runtime_snapshot"]["error"] == "boom"


@pytest.mark.asyncio
async def test_audio_status_endpoint_marks_latest_session_as_stale_after_runtime_switch(
    monkeypatch,
):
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
                "created_at": "2026-05-24T09:00:00+00:00",
                "audio_runtime_provider": "multi_runtime",
                "audio_runtime_model": "google/gemma-4-E2B-it",
            }

    monkeypatch.setattr(main_module, "audio_stream_handler", DummyHandler())
    monkeypatch.setattr(main_module, "operator_agent", object())
    monkeypatch.setattr(
        main_module,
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
        main_module,
        "get_last_runtime_switch_event",
        lambda: {"at_utc": "2026-05-24T09:10:00+00:00"},
    )
    request = SimpleNamespace(url_for=lambda name: f"https://example.test/{name}")

    status = await main_module.audio_status_endpoint(request)

    assert status["runtime_alignment"]["latest_session_before_runtime_switch"] is True
    assert status["runtime_alignment"]["response_runtime_fresh"] is False
    assert status["runtime_alignment"]["response_runtime_matches_active"] is False


def test_parse_iso_datetime_handles_blank_invalid_and_zulu():
    assert main_module._parse_iso_datetime(None) is None
    assert main_module._parse_iso_datetime("   ") is None
    assert main_module._parse_iso_datetime("not-a-date") is None
    assert main_module._parse_iso_datetime("2026-05-24T09:10:00Z") == datetime(
        2026, 5, 24, 9, 10, tzinfo=UTC
    )


def test_same_runtime_identity_handles_missing_values_and_case_insensitive_match():
    assert main_module._same_runtime_identity(None, "model", "ollama", "model") is None
    assert main_module._same_runtime_identity("ollama", None, "ollama", "model") is None
    assert (
        main_module._same_runtime_identity(
            " Ollama ",
            " Qwen3.5:Latest ",
            "ollama",
            "qwen3.5:latest",
        )
        is True
    )
    assert (
        main_module._same_runtime_identity(
            "ollama",
            "qwen3.5:latest",
            "multi_runtime",
            "qwen3.5:latest",
        )
        is False
    )


def test_build_voice_runtime_alignment_without_latest_session(monkeypatch):
    monkeypatch.setattr(
        main_module,
        "get_last_runtime_switch_event",
        lambda: {"at_utc": "2026-05-24T09:10:00Z"},
    )

    alignment = main_module._build_voice_runtime_alignment(
        runtime_snapshot={"provider": "ollama", "model_name": "qwen3.5:latest"},
        latest_session=None,
    )

    assert alignment["active_provider"] == "ollama"
    assert alignment["active_model"] == "qwen3.5:latest"
    assert alignment["latest_session_created_at"] is None
    assert alignment["last_runtime_switch_at_utc"] == "2026-05-24T09:10:00Z"
    assert alignment["latest_session_before_runtime_switch"] is False
    assert alignment["response_runtime_fresh"] is False
    assert alignment["response_runtime_matches_active"] is None


def test_whisper_fallback_runtime_helpers_expose_expected_contract():
    capabilities = main_module._build_whisper_fallback_runtime_capabilities("vllm")
    pipeline = main_module._build_whisper_fallback_voice_pipeline("vllm")
    snapshot = main_module._build_whisper_fallback_voice_runtime_snapshot(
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
    assert capabilities["probes"]["voice_contract"]["status"] == "metadata_only"
    assert pipeline["stt"] == "faster_whisper"
    assert pipeline["tts"] == "piper"
    assert snapshot["voice_pipeline"]["profile"] == "whisper_llm_piper_fallback"
    assert snapshot["runtime_capabilities"]["fallbacks"]["tts"] == "piper"


def test_build_voice_runtime_state_reports_switching_and_failure():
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
    runtime_alignment = main_module._build_voice_runtime_alignment(
        runtime_snapshot=runtime_snapshot,
        latest_session=latest_session,
    )

    switching_state = main_module._build_voice_runtime_state(
        runtime_snapshot=runtime_snapshot,
        latest_session=latest_session,
        runtime_alignment=runtime_alignment,
        runtime_switch_gate={"in_progress": True, "to_runtime": "multi_runtime"},
        last_runtime_switch={"reason": "manual switch"},
    )

    failed_state = main_module._build_voice_runtime_state(
        runtime_snapshot=runtime_snapshot,
        latest_session=latest_session,
        runtime_alignment=runtime_alignment,
        runtime_switch_gate={"in_progress": False},
        last_runtime_switch={"reason": "switch error: denied"},
    )

    assert switching_state["switch"]["state"] == "switching"
    assert switching_state["selected"]["source"] == "switch_target"
    assert switching_state["response"]["pipeline_id"] == "whisper_llm_piper"
    assert switching_state["response"]["matches_active"] is True
    assert failed_state["switch"]["state"] == "failed"


@pytest.mark.asyncio
async def test_audio_status_endpoint_includes_runtime_alignment_for_matching_session(
    monkeypatch,
):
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

    monkeypatch.setattr(main_module, "audio_stream_handler", DummyHandler())
    monkeypatch.setattr(main_module, "operator_agent", object())
    monkeypatch.setattr(
        main_module,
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
        main_module,
        "get_last_runtime_switch_event",
        lambda: {"at_utc": "2026-05-24T09:00:00+00:00"},
    )
    request = SimpleNamespace(url_for=lambda name: f"https://example.test/{name}")

    status = await main_module.audio_status_endpoint(request)

    assert status["runtime_snapshot"]["provider"] == "ollama"
    assert status["runtime_alignment"]["latest_session_before_runtime_switch"] is False
    assert status["runtime_alignment"]["response_runtime_fresh"] is True
    assert status["runtime_alignment"]["response_runtime_matches_active"] is True
    assert status["runtime_state"]["response"]["matches_active"] is True


@pytest.mark.asyncio
async def test_download_latest_voice_session_validates_session_path(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(main_module, "VOICE_SESSION_ROOT", tmp_path)
    session_dir = tmp_path / "20260101_010101_1"
    session_dir.mkdir(parents=True)
    wav_path = session_dir / "recording.wav"
    wav_path.write_bytes(b"RIFFTEST")
    monkeypatch.setattr(
        main_module,
        "_get_latest_voice_session_record",
        lambda: {"session_id": session_dir.name},
    )

    class DummyFileResponse:
        def __init__(self, *, path, media_type, filename):
            self.path = path
            self.media_type = media_type
            self.filename = filename

    monkeypatch.setattr(main_module, "FileResponse", DummyFileResponse)

    response = await main_module.download_latest_voice_session()

    assert response.path == str(wav_path.resolve())
    assert response.media_type == "audio/wav"
    assert response.filename == "recording.wav"


@pytest.mark.asyncio
async def test_download_latest_voice_session_rejects_path_traversal(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(main_module, "VOICE_SESSION_ROOT", tmp_path)
    monkeypatch.setattr(
        main_module,
        "_get_latest_voice_session_record",
        lambda: {"session_id": "../evil"},
    )

    with pytest.raises(main_module.HTTPException) as excinfo:
        await main_module.download_latest_voice_session()

    assert excinfo.value.status_code == 400


def test_get_latest_voice_session_record_prefers_handler(monkeypatch):
    class DummyHandler:
        def get_latest_voice_session(self):
            return {"session_id": "from-handler"}

    monkeypatch.setattr(main_module, "audio_stream_handler", DummyHandler())
    monkeypatch.setattr(
        main_module,
        "collect_latest_voice_session_record",
        lambda _root: {"session_id": "from-fs"},
    )

    latest = main_module._get_latest_voice_session_record()

    assert latest == {"session_id": "from-handler"}


def test_get_latest_voice_session_record_falls_back_to_filesystem(monkeypatch):
    class DummyHandler:
        def get_latest_voice_session(self):
            return None

    monkeypatch.setattr(main_module, "audio_stream_handler", DummyHandler())
    monkeypatch.setattr(
        main_module,
        "collect_latest_voice_session_record",
        lambda _root: {"session_id": "from-fs"},
    )

    latest = main_module._get_latest_voice_session_record()

    assert latest == {"session_id": "from-fs"}


def test_resolve_tts_model_path_validates_location_suffix_and_existence(
    monkeypatch, tmp_path
):
    piper_root = tmp_path / "data" / "models" / "piper"
    piper_root.mkdir(parents=True)
    valid_model = piper_root / "pl_PL-test.onnx"
    valid_model.write_text("fake")
    invalid_suffix = piper_root / "pl_PL-test.bin"
    invalid_suffix.write_text("fake")

    monkeypatch.setattr(main_module, "_get_piper_models_root", lambda: piper_root)

    resolved = main_module._resolve_tts_model_path("pl_PL-test.onnx")
    assert resolved == valid_model.resolve()

    with pytest.raises(main_module.HTTPException) as exc_suffix:
        main_module._resolve_tts_model_path("pl_PL-test.bin")
    assert exc_suffix.value.status_code == 404

    outside = tmp_path / "outside.onnx"
    outside.write_text("fake")
    prepared_str = str(outside.resolve())
    with pytest.raises(main_module.HTTPException) as exc_outside:
        main_module._resolve_tts_model_path(prepared_str)
    assert exc_outside.value.status_code == 404

    with pytest.raises(main_module.HTTPException) as exc_missing:
        main_module._resolve_tts_model_path("missing.onnx")
    assert exc_missing.value.status_code == 404


@pytest.mark.asyncio
async def test_list_audio_tts_models_prefers_audio_engine_model_path(monkeypatch):
    monkeypatch.setattr(
        main_module,
        "_list_available_tts_models",
        lambda: [{"id": "m1", "label": "m1", "path": "/tmp/m1.onnx"}],
    )
    monkeypatch.setattr(
        main_module,
        "audio_engine",
        SimpleNamespace(voice=SimpleNamespace(model_path="/tmp/runtime.onnx")),
    )
    monkeypatch.setattr(main_module.SETTINGS, "TTS_MODEL_PATH", "/tmp/settings.onnx")

    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    payload = await main_module.list_audio_tts_models(request)

    assert payload["models"][0]["id"] == "m1"
    assert payload["current_model_path"] == "/tmp/runtime.onnx"


@pytest.mark.asyncio
async def test_get_audio_route_profile_returns_snapshot(monkeypatch):
    monkeypatch.setattr(main_module.SETTINGS, "VOICE_ROUTE_PROFILE", "auto")
    monkeypatch.setattr(main_module.SETTINGS, "AUDIO_DECODER_PROFILE", "hybrid")
    monkeypatch.setattr(
        main_module.SETTINGS, "AUDIO_DECODER_CHAIN", "gemma_native,faster_whisper"
    )

    payload = await main_module.get_audio_route_profile()

    assert payload["voice_route_profile"] == "auto"
    assert payload["audio_decoder_profile"] == "hybrid"
    assert payload["audio_decoder_chain_effective"] == [
        "gemma_native",
        "faster_whisper",
    ]


@pytest.mark.asyncio
async def test_update_audio_route_profile_updates_config_and_settings(monkeypatch):
    updates: list[dict[str, object]] = []
    fake_config_manager = SimpleNamespace()

    def _update_config(payload):
        updates.append(payload)
        return {"success": True, "message": "ok"}

    fake_config_manager.update_config = _update_config
    import venom_core.services.config_manager as config_manager_module

    monkeypatch.setattr(config_manager_module, "config_manager", fake_config_manager)
    monkeypatch.setattr(main_module.SETTINGS, "VOICE_ROUTE_PROFILE", "auto")
    monkeypatch.setattr(main_module.SETTINGS, "AUDIO_DECODER_PROFILE", "auto")
    monkeypatch.setattr(main_module.SETTINGS, "AUDIO_DECODER_CHAIN", "")

    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    payload = main_module.AudioRouteProfileUpdateRequest(
        voice_route_profile="gemma4",
        audio_decoder_profile="hybrid",
        audio_decoder_chain=["gemma_native", "faster_whisper"],
    )

    result = await main_module.update_audio_route_profile(payload, request)

    assert result["status"] == "success"
    assert updates[-1]["VOICE_ROUTE_PROFILE"] == "gemma4"
    assert updates[-1]["AUDIO_DECODER_PROFILE"] == "hybrid"
    assert updates[-1]["AUDIO_DECODER_CHAIN"] == "gemma_native,faster_whisper"
    assert main_module.SETTINGS.VOICE_ROUTE_PROFILE == "gemma4"
    assert main_module.SETTINGS.AUDIO_DECODER_PROFILE == "hybrid"


@pytest.mark.asyncio
async def test_update_audio_route_profile_returns_500_on_config_persist_failure(
    monkeypatch,
):
    fake_config_manager = SimpleNamespace(
        update_config=lambda _payload: {"success": False, "message": "write failed"}
    )
    import venom_core.services.config_manager as config_manager_module

    monkeypatch.setattr(config_manager_module, "config_manager", fake_config_manager)
    monkeypatch.setattr(main_module.SETTINGS, "VOICE_ROUTE_PROFILE", "auto")
    monkeypatch.setattr(main_module.SETTINGS, "AUDIO_DECODER_PROFILE", "auto")
    monkeypatch.setattr(main_module.SETTINGS, "AUDIO_DECODER_CHAIN", "")

    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    payload = main_module.AudioRouteProfileUpdateRequest(
        voice_route_profile="gemma4",
        audio_decoder_profile="hybrid",
        audio_decoder_chain=["gemma_native", "faster_whisper"],
    )

    with pytest.raises(main_module.HTTPException) as excinfo:
        await main_module.update_audio_route_profile(payload, request)

    assert excinfo.value.status_code == 500
    assert main_module.SETTINGS.VOICE_ROUTE_PROFILE == "auto"
    assert main_module.SETTINGS.AUDIO_DECODER_PROFILE == "auto"
    assert main_module.SETTINGS.AUDIO_DECODER_CHAIN == ""


@pytest.mark.asyncio
async def test_update_audio_route_profile_rejects_invalid_contract(monkeypatch):
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    payload = main_module.AudioRouteProfileUpdateRequest(
        voice_route_profile="chat_tekstowy",
        audio_decoder_profile="hybrid",
        audio_decoder_chain=["gemma_native"],
    )

    with pytest.raises(main_module.HTTPException) as excinfo:
        await main_module.update_audio_route_profile(payload, request)

    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_update_audio_route_profile_rejects_local_route_native_chain(monkeypatch):
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    payload = main_module.AudioRouteProfileUpdateRequest(
        voice_route_profile="runtime_lokalny",
        audio_decoder_profile="auto",
        audio_decoder_chain=["gemma_native", "faster_whisper"],
    )

    with pytest.raises(main_module.HTTPException) as excinfo:
        await main_module.update_audio_route_profile(payload, request)

    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_update_audio_route_profile_rejects_unknown_profile_and_decoder(
    monkeypatch,
):
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    bad_profile = main_module.AudioRouteProfileUpdateRequest(
        voice_route_profile="gemmaX",
        audio_decoder_profile="auto",
        audio_decoder_chain=[],
    )
    with pytest.raises(main_module.HTTPException) as exc_profile:
        await main_module.update_audio_route_profile(bad_profile, request)
    assert exc_profile.value.status_code == 400
    assert "Unsupported voice_route_profile" in str(exc_profile.value.detail)

    bad_decoder = main_module.AudioRouteProfileUpdateRequest(
        voice_route_profile="auto",
        audio_decoder_profile="decoderX",
        audio_decoder_chain=[],
    )
    with pytest.raises(main_module.HTTPException) as exc_decoder:
        await main_module.update_audio_route_profile(bad_decoder, request)
    assert exc_decoder.value.status_code == 400
    assert "Unsupported audio_decoder_profile" in str(exc_decoder.value.detail)


@pytest.mark.asyncio
async def test_update_audio_route_profile_rejects_unknown_decoder_chain_entries(
    monkeypatch,
):
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    payload = main_module.AudioRouteProfileUpdateRequest(
        voice_route_profile="auto",
        audio_decoder_profile="auto",
        audio_decoder_chain=["faster_whisper", "unknown_decoder"],
    )
    with pytest.raises(main_module.HTTPException) as excinfo:
        await main_module.update_audio_route_profile(payload, request)
    assert excinfo.value.status_code == 400
    assert "Unsupported audio_decoder_chain entries" in str(excinfo.value.detail)


@pytest.mark.asyncio
async def test_list_audio_tts_models_falls_back_to_settings(monkeypatch):
    monkeypatch.setattr(main_module, "_list_available_tts_models", lambda: [])
    monkeypatch.setattr(main_module, "audio_engine", None)
    monkeypatch.setattr(main_module.SETTINGS, "TTS_MODEL_PATH", "/tmp/settings.onnx")

    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    payload = await main_module.list_audio_tts_models(request)

    assert payload["models"] == []
    assert payload["current_model_path"] == "/tmp/settings.onnx"


@pytest.mark.asyncio
async def test_update_audio_tts_model_reloads_global_engine_and_syncs_handler(
    monkeypatch, tmp_path
):
    model_path = tmp_path / "pl_PL-gosia-medium.onnx"
    model_path.write_text("fake")
    monkeypatch.setattr(main_module, "_resolve_tts_model_path", lambda _m: model_path)

    config_updates: list[dict[str, str]] = []
    fake_config_manager = SimpleNamespace(
        update_config=lambda payload: config_updates.append(payload)
    )
    import venom_core.services.config_manager as config_manager_module

    monkeypatch.setattr(config_manager_module, "config_manager", fake_config_manager)

    global_engine_calls: list[str] = []

    async def _global_reload(path: str):
        global_engine_calls.append(path)
        return {"tts_loaded": True, "tts_fallback": False}

    global_engine = SimpleNamespace(
        set_tts_model_path=AsyncMock(side_effect=_global_reload),
        voice=SimpleNamespace(model_path=str(model_path)),
    )
    handler = SimpleNamespace(audio_engine=None)

    monkeypatch.setattr(main_module, "audio_engine", global_engine)
    monkeypatch.setattr(main_module, "audio_stream_handler", handler)

    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    payload = main_module.AudioTtsModelUpdateRequest(model="pl_PL-gosia-medium.onnx")
    response = await main_module.update_audio_tts_model(payload, request)

    assert config_updates == [{"TTS_MODEL_PATH": str(model_path)}]
    assert global_engine_calls == [str(model_path)]
    assert handler.audio_engine is global_engine
    assert response["status"] == "success"
    assert response["effective_tts_model_path"] == str(model_path)
    assert response["handler_reload_state"] == {
        "tts_loaded": True,
        "tts_fallback": False,
    }


@pytest.mark.asyncio
async def test_update_audio_tts_model_uses_handler_engine_when_global_missing(
    monkeypatch, tmp_path
):
    model_path = tmp_path / "pl_PL-darkman-medium.onnx"
    model_path.write_text("fake")
    monkeypatch.setattr(main_module, "_resolve_tts_model_path", lambda _m: model_path)

    import venom_core.services.config_manager as config_manager_module

    monkeypatch.setattr(
        config_manager_module,
        "config_manager",
        SimpleNamespace(update_config=lambda _payload: None),
    )

    handler_calls: list[str] = []

    async def _handler_reload(path: str):
        handler_calls.append(path)
        return {"tts_loaded": True, "tts_fallback": False}

    handler_engine = SimpleNamespace(
        set_tts_model_path=AsyncMock(side_effect=_handler_reload),
        voice=SimpleNamespace(model_path=str(model_path)),
    )
    handler = SimpleNamespace(audio_engine=handler_engine)

    monkeypatch.setattr(main_module, "audio_engine", None)
    monkeypatch.setattr(main_module, "audio_stream_handler", handler)

    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    payload = main_module.AudioTtsModelUpdateRequest(model=str(model_path))
    response = await main_module.update_audio_tts_model(payload, request)

    assert handler_calls == [str(model_path)]
    assert response["reload_state"] == {"tts_loaded": False, "tts_fallback": True}
    assert response["handler_reload_state"] == {
        "tts_loaded": True,
        "tts_fallback": False,
    }
    assert response["effective_tts_model_path"] == str(model_path)


@pytest.mark.asyncio
async def test_update_audio_tts_model_blocks_non_localhost(monkeypatch, tmp_path):
    model_path = tmp_path / "pl_PL-mc_speech-medium.onnx"
    model_path.write_text("fake")
    monkeypatch.setattr(main_module, "_resolve_tts_model_path", lambda _m: model_path)

    request = SimpleNamespace(client=SimpleNamespace(host="10.0.0.7"))
    payload = main_module.AudioTtsModelUpdateRequest(model=str(model_path))

    with pytest.raises(main_module.HTTPException) as excinfo:
        await main_module.update_audio_tts_model(payload, request)

    assert excinfo.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt_lifespan", [False, True])
async def test_lifespan_schedules_audio_warmup_task(monkeypatch, interrupt_lifespan):
    """Check audio warmup and teardown on both normal and exceptional exit."""

    class DummyApp:
        def __init__(self):
            self.state = SimpleNamespace()

    async def noop_async(*args, **kwargs):
        return None

    def noop_sync(*args, **kwargs):
        return None

    monkeypatch.setattr(main_module, "validate_environment_policy", noop_sync)
    monkeypatch.setattr(main_module, "_initialize_observability", noop_async)
    monkeypatch.setattr(main_module, "_initialize_model_services", noop_sync)
    monkeypatch.setattr(main_module, "_initialize_calendar_skill", noop_sync)
    monkeypatch.setattr(main_module, "_initialize_node_manager", noop_async)
    monkeypatch.setattr(main_module, "_initialize_orchestrator", noop_sync)
    monkeypatch.setattr(main_module, "_ensure_storage_dirs", lambda: "/tmp")
    monkeypatch.setattr(main_module, "_initialize_memory_stores", noop_sync)
    monkeypatch.setattr(main_module, "_initialize_academy", noop_sync)
    monkeypatch.setattr(main_module, "_initialize_token_economist", noop_sync)
    monkeypatch.setattr(main_module, "_initialize_gardener_and_git", noop_async)
    monkeypatch.setattr(main_module, "_initialize_background_scheduler", noop_async)
    monkeypatch.setattr(main_module, "_initialize_documenter_and_watcher", noop_async)
    monkeypatch.setattr(main_module, "_initialize_avatar_stack", noop_async)
    monkeypatch.setattr(main_module, "_initialize_shadow_stack", noop_async)
    monkeypatch.setattr(main_module, "_initialize_ghost_agent_if_enabled", noop_sync)
    monkeypatch.setattr(main_module, "setup_router_dependencies", noop_sync)
    monkeypatch.setattr(main_module, "_ensure_local_llm_ready", noop_async)
    shutdown = AsyncMock()
    monkeypatch.setattr(main_module, "_shutdown_runtime_components", shutdown)
    monkeypatch.setattr(main_module, "audio_engine", object())

    warmup_calls = []

    async def fake_warmup_audio_engine_if_enabled(*, audio_engine, logger):
        warmup_calls.append(audio_engine)
        return {"whisper_loaded": True, "tts_loaded": True}

    monkeypatch.setattr(
        main_module,
        "rt_warmup_audio_engine_if_enabled",
        fake_warmup_audio_engine_if_enabled,
    )

    app = DummyApp()
    expected_exit = (
        pytest.raises(RuntimeError, match="lifespan interrupted")
        if interrupt_lifespan
        else nullcontext()
    )
    with expected_exit:
        async with main_module.lifespan(app):
            assert hasattr(app.state, "startup_audio_task")
            await app.state.startup_audio_task
            if interrupt_lifespan:
                raise RuntimeError("lifespan interrupted")

    shutdown.assert_awaited_once()
    assert warmup_calls == [main_module.audio_engine]


@pytest.mark.asyncio
async def test_handle_node_message_returns_false_when_manager_missing(monkeypatch):
    monkeypatch.setattr(main_module, "node_manager", None)
    message = SimpleNamespace(
        message_type=MessageType.HEARTBEAT, payload={"node_id": "node-1"}
    )
    assert await main_module._handle_node_message(message, "node-1") is False


@pytest.mark.asyncio
async def test_handle_node_message_heartbeat(monkeypatch):
    manager = SimpleNamespace(update_heartbeat=AsyncMock())
    monkeypatch.setattr(main_module, "node_manager", manager)
    message = SimpleNamespace(
        message_type=MessageType.HEARTBEAT,
        payload={"node_id": "node-1", "cpu_usage": 0.2, "memory_usage": 0.3},
    )
    assert await main_module._handle_node_message(message, "node-1") is True
    manager.update_heartbeat.assert_awaited_once()


@pytest.mark.asyncio
async def test_handle_node_message_response(monkeypatch):
    manager = SimpleNamespace(handle_response=AsyncMock())
    monkeypatch.setattr(main_module, "node_manager", manager)
    message = SimpleNamespace(
        message_type=MessageType.RESPONSE,
        payload={"request_id": "r1", "node_id": "node-1", "success": True},
    )
    assert await main_module._handle_node_message(message, "node-1") is True
    manager.handle_response.assert_awaited_once()


@pytest.mark.asyncio
async def test_handle_node_message_disconnect_and_unknown(monkeypatch):
    manager = SimpleNamespace(update_heartbeat=AsyncMock(), handle_response=AsyncMock())
    monkeypatch.setattr(main_module, "node_manager", manager)

    disconnect = SimpleNamespace(message_type=MessageType.DISCONNECT, payload={})
    unknown = SimpleNamespace(message_type="OTHER", payload={})

    assert await main_module._handle_node_message(disconnect, "node-1") is False
    assert await main_module._handle_node_message(unknown, "node-1") is True


@pytest.mark.asyncio
async def test_wait_for_runtime_online(monkeypatch):
    mock_probe = AsyncMock(
        side_effect=[
            ("offline", {}),
            ("offline", {}),
            ("online", {}),
        ]
    )
    monkeypatch.setattr(main_module, "probe_runtime_status", mock_probe)
    monkeypatch.setattr(main_module.asyncio, "sleep", AsyncMock())

    runtime = SimpleNamespace(provider="ollama")
    status = await main_module._wait_for_runtime_online(
        runtime, attempts=5, delay_seconds=0
    )
    assert status == "online"
    assert mock_probe.call_count == 3


@pytest.mark.asyncio
async def test_wait_for_runtime_online_returns_offline_after_exhausted_attempts(
    monkeypatch,
):
    monkeypatch.setattr(
        main_module,
        "probe_runtime_status",
        AsyncMock(side_effect=[("offline", {}), ("offline", {})]),
    )
    monkeypatch.setattr(main_module.asyncio, "sleep", AsyncMock())

    runtime = SimpleNamespace(provider="ollama")
    status = await main_module._wait_for_runtime_online(
        runtime, attempts=2, delay_seconds=0
    )
    assert status == "offline"


@pytest.mark.asyncio
async def test_start_local_runtime_if_needed_paths(monkeypatch):
    runtime = SimpleNamespace(provider="ollama")

    monkeypatch.setattr(
        main_module,
        "probe_runtime_status",
        AsyncMock(return_value=("online", {})),
    )
    assert await main_module._start_local_runtime_if_needed(runtime) == "online"

    monkeypatch.setattr(
        main_module,
        "probe_runtime_status",
        AsyncMock(return_value=("offline", {})),
    )
    monkeypatch.setattr(main_module, "_start_configured_local_server", AsyncMock())
    monkeypatch.setattr(
        main_module, "_wait_for_runtime_online", AsyncMock(return_value="online")
    )
    assert await main_module._start_local_runtime_if_needed(runtime) == "online"

    monkeypatch.setattr(
        main_module,
        "_wait_for_runtime_online",
        AsyncMock(return_value="offline"),
    )
    assert await main_module._start_local_runtime_if_needed(runtime) == "offline"


@pytest.mark.asyncio
async def test_synchronize_startup_local_model_updates_config(monkeypatch):
    fake_model_manager = SimpleNamespace(
        list_local_models=AsyncMock(
            return_value=[
                {"provider": "ollama", "name": "model-1"},
                {"provider": "ollama", "name": "model-2"},
            ]
        )
    )
    monkeypatch.setattr(main_module, "model_manager", fake_model_manager)

    fake_config_manager = SimpleNamespace(
        get_config=lambda mask_secrets=False: {
            "LLM_MODEL_NAME": "missing-model",
            "LAST_MODEL_OLLAMA": "model-2",
            "PREVIOUS_MODEL_OLLAMA": "model-1",
            "HYBRID_LOCAL_MODEL": "model-2",
        },
        update_config=MagicMock(),
    )

    import venom_core.services.config_manager as config_manager_module
    import venom_core.utils.llm_runtime as llm_runtime_module

    monkeypatch.setattr(config_manager_module, "config_manager", fake_config_manager)
    monkeypatch.setattr(
        llm_runtime_module,
        "compute_llm_config_hash",
        lambda server, endpoint, model: f"{server}:{endpoint}:{model}",
    )
    monkeypatch.setattr(main_module.SETTINGS, "ACTIVE_LLM_SERVER", "ollama")
    monkeypatch.setattr(main_module.SETTINGS, "LLM_MODEL_NAME", "missing-model")
    monkeypatch.setattr(main_module.SETTINGS, "HYBRID_LOCAL_MODEL", "missing-model")
    monkeypatch.setattr(main_module.SETTINGS, "LLM_CONFIG_HASH", "")

    runtime = SimpleNamespace(provider="ollama", endpoint="http://localhost:11434")
    await main_module._synchronize_startup_local_model(runtime)

    assert fake_config_manager.update_config.call_count >= 2


@pytest.mark.asyncio
async def test_synchronize_startup_local_model_prefers_daemon_target(monkeypatch):
    fake_model_manager = SimpleNamespace(
        list_local_models=AsyncMock(
            return_value=[
                {"provider": "ollama", "name": "model-a"},
                {"provider": "ollama", "name": "model-b"},
            ]
        )
    )
    monkeypatch.setattr(main_module, "model_manager", fake_model_manager)

    updates_calls = []

    def _update_config(payload):
        updates_calls.append(payload)

    fake_config_manager = SimpleNamespace(
        get_runtime_snapshot=lambda mask_secrets=False: {
            "config": {
                "LLM_MODEL_NAME": "legacy-model",
                "LAST_MODEL_OLLAMA": "model-a",
                "PREVIOUS_MODEL_OLLAMA": "",
                "HYBRID_LOCAL_MODEL": "model-a",
            },
            "active_server": "ollama",
            "active_model_id": "legacy-model",
            "daemon_target_model": "model-b",
        },
        update_config=_update_config,
    )

    import venom_core.services.config_manager as config_manager_module
    import venom_core.utils.llm_runtime as llm_runtime_module

    monkeypatch.setattr(config_manager_module, "config_manager", fake_config_manager)
    monkeypatch.setattr(
        llm_runtime_module,
        "compute_llm_config_hash",
        lambda server, endpoint, model: f"{server}:{endpoint}:{model}",
    )

    runtime = SimpleNamespace(provider="ollama", endpoint="http://localhost:11434")
    await main_module._synchronize_startup_local_model(runtime)

    assert any(call.get("LLM_MODEL_NAME") == "model-b" for call in updates_calls)


def test_resolve_startup_runtime_context_falls_back_when_snapshot_incomplete():
    fake_config_manager = SimpleNamespace(
        get_runtime_snapshot=lambda mask_secrets=False: {
            "config": {"LLM_MODEL_NAME": "x"},
            "active_server": "ollama",
            "active_model_id": "",
            "daemon_target_model": "model-b",
        },
        get_config=lambda mask_secrets=False: {"LLM_MODEL_NAME": "fallback-model"},
    )
    runtime = SimpleNamespace(provider="vllm", model_name="runtime-model")

    config, server_name, active_model, daemon_target_model = (
        main_module._resolve_startup_runtime_context(
            config_manager=fake_config_manager,
            runtime=runtime,
        )
    )

    assert config == {"LLM_MODEL_NAME": "fallback-model"}
    assert server_name == "vllm"
    assert active_model == "runtime-model"
    assert daemon_target_model == ""


@pytest.mark.asyncio
async def test_start_configured_local_server_runs_stop_and_start(monkeypatch):
    calls = []

    class DummyController:
        def has_server(self, _name):
            return True

        def list_servers(self):
            return [
                {"name": "other", "supports": {"stop": True}},
                {"name": "ollama", "supports": {"stop": True}},
            ]

        async def run_action(self, name, action):
            await asyncio.sleep(0)
            calls.append((name, action))

    monkeypatch.setattr(main_module, "llm_controller", DummyController())
    await main_module._start_configured_local_server("ollama")
    assert ("other", "stop") in calls
    assert ("ollama", "start") in calls


@pytest.mark.asyncio
async def test_start_configured_local_server_noop_when_server_missing(monkeypatch):
    class DummyController:
        def has_server(self, _name):
            return False

    monkeypatch.setattr(main_module, "llm_controller", DummyController())
    await main_module._start_configured_local_server("ollama")


@pytest.mark.asyncio
async def test_start_configured_local_server_noop_without_controller_or_name(
    monkeypatch,
):
    monkeypatch.setattr(main_module, "llm_controller", None)
    await main_module._start_configured_local_server("ollama")

    class DummyController:
        def has_server(self, _name):
            return True

    monkeypatch.setattr(main_module, "llm_controller", DummyController())
    await main_module._start_configured_local_server("")


@pytest.mark.asyncio
async def test_start_configured_local_server_handles_run_action_exception(monkeypatch):
    class DummyController:
        def has_server(self, _name):
            return True

        def list_servers(self):
            return [{"name": "other", "supports": {"stop": True}}]

        async def run_action(self, _name, _action):
            raise RuntimeError("boom-start")

    monkeypatch.setattr(main_module, "llm_controller", DummyController())
    await main_module._start_configured_local_server("ollama")


@pytest.mark.asyncio
async def test_start_configured_local_server_skips_empty_and_same_entries(monkeypatch):
    calls = []

    class DummyController:
        def has_server(self, _name):
            return True

        def list_servers(self):
            return [
                {"name": "", "supports": {"stop": True}},
                {"name": "ollama", "supports": {"stop": True}},
                {"name": "other", "supports": {"stop": False}},
                {"name": "vllm", "supports": {"stop": True}},
            ]

        async def run_action(self, name, action):
            calls.append((name, action))

    monkeypatch.setattr(main_module, "llm_controller", DummyController())
    await main_module._start_configured_local_server("ollama")

    assert ("ollama", "start") in calls
    assert ("vllm", "stop") in calls
    assert ("other", "stop") not in calls


@pytest.mark.asyncio
async def test_synchronize_startup_local_model_handles_exception(monkeypatch):
    monkeypatch.setattr(
        main_module,
        "model_manager",
        SimpleNamespace(list_local_models=AsyncMock(side_effect=RuntimeError("boom"))),
    )
    runtime = SimpleNamespace(provider="ollama", endpoint="http://localhost:11434")
    await main_module._synchronize_startup_local_model(runtime)


@pytest.mark.asyncio
async def test_synchronize_startup_local_model_handles_settings_assignment_failures(
    monkeypatch,
):
    fake_model_manager = SimpleNamespace(
        list_local_models=AsyncMock(
            return_value=[{"provider": "ollama", "name": "model-1"}]
        )
    )
    monkeypatch.setattr(main_module, "model_manager", fake_model_manager)

    fake_config_manager = SimpleNamespace(
        get_config=lambda mask_secrets=False: {
            "LLM_MODEL_NAME": "missing-model",
            "LAST_MODEL_OLLAMA": "missing-model",
            "PREVIOUS_MODEL_OLLAMA": "",
            "HYBRID_LOCAL_MODEL": "missing-model",
        },
        update_config=MagicMock(),
    )

    import venom_core.services.config_manager as config_manager_module
    import venom_core.utils.llm_runtime as llm_runtime_module

    monkeypatch.setattr(config_manager_module, "config_manager", fake_config_manager)
    monkeypatch.setattr(
        llm_runtime_module,
        "compute_llm_config_hash",
        lambda server, endpoint, model: f"{server}:{endpoint}:{model}",
    )

    class BrokenSettings:
        ACTIVE_LLM_SERVER = "ollama"
        LLM_MODEL_NAME = "missing-model"
        HYBRID_LOCAL_MODEL = "missing-model"
        LLM_CONFIG_HASH = ""

        def __setattr__(self, name, value):
            if name in {
                "LLM_MODEL_NAME",
                "HYBRID_LOCAL_MODEL",
                "LLM_CONFIG_HASH",
                "ACTIVE_LLM_SERVER",
            }:
                raise RuntimeError(f"cannot assign {name}")
            object.__setattr__(self, name, value)

    monkeypatch.setattr(main_module, "SETTINGS", BrokenSettings())

    runtime = SimpleNamespace(provider="ollama", endpoint="http://localhost:11434")
    await main_module._synchronize_startup_local_model(runtime)

    assert fake_config_manager.update_config.call_count >= 2


@pytest.mark.asyncio
async def test_receive_node_handshake_parsing(monkeypatch):
    handshake_payload = '{"message_type":"HANDSHAKE","payload":{"node_name":"n1","token":"t","capabilities":{}}}'
    ws_ok = MagicMock()
    ws_ok.receive_text = AsyncMock(return_value=handshake_payload)
    ws_ok.close = AsyncMock()
    handshake = await main_module._receive_node_handshake(ws_ok)
    assert handshake is not None
    ws_ok.close.assert_not_awaited()

    ws_bad = MagicMock()
    ws_bad.receive_text = AsyncMock(
        return_value='{"message_type":"RESPONSE","payload":{}}'
    )
    ws_bad.close = AsyncMock()
    assert await main_module._receive_node_handshake(ws_bad) is None
    ws_bad.close.assert_awaited_once_with(
        code=1003, reason="Expected HANDSHAKE message"
    )


@pytest.mark.asyncio
async def test_run_node_message_loop_handles_json_error_and_disconnect(monkeypatch):
    ws = MagicMock()
    ws.receive_text = AsyncMock(
        side_effect=[
            "{bad-json",
            '{"message_type":"DISCONNECT","payload":{}}',
        ]
    )

    async def fake_handle(message, _node_id):
        await asyncio.sleep(0)
        return message.message_type != MessageType.DISCONNECT

    monkeypatch.setattr(main_module, "_handle_node_message", fake_handle)
    await main_module._run_node_message_loop(ws, "node-1")


def test_initialize_model_services_success_path(monkeypatch, tmp_path):
    class DummyModelManager:
        def __init__(self, models_dir):
            self.models_dir = models_dir

    class DummyRegistry:
        pass

    class DummyBenchmark:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(main_module, "service_monitor", object())
    monkeypatch.setattr(main_module, "llm_controller", object())
    monkeypatch.setattr(
        "venom_core.core.model_manager.ModelManager", DummyModelManager, raising=True
    )
    monkeypatch.setattr(
        "venom_core.core.model_registry.ModelRegistry", DummyRegistry, raising=True
    )
    monkeypatch.setattr(
        "venom_core.services.benchmark.BenchmarkService", DummyBenchmark, raising=True
    )
    monkeypatch.setattr(
        main_module.SETTINGS, "ACADEMY_MODELS_DIR", str(tmp_path), raising=False
    )
    main_module._initialize_model_services()
    assert main_module.model_manager is not None
    assert main_module.benchmark_service is not None


def test_initialize_calendar_skill_disabled(monkeypatch):
    monkeypatch.setattr(
        main_module.SETTINGS, "ENABLE_GOOGLE_CALENDAR", False, raising=False
    )
    monkeypatch.setattr(main_module, "google_calendar_skill", "placeholder")
    main_module._initialize_calendar_skill()
    assert main_module.google_calendar_skill == "placeholder"


def test_initialize_calendar_skill_sets_global_on_success(monkeypatch):
    monkeypatch.setattr(main_module, "google_calendar_skill", None)
    monkeypatch.setattr(
        main_module,
        "initialize_calendar_skill",
        lambda **_kwargs: {"ready": True},
    )
    main_module._initialize_calendar_skill()
    assert main_module.google_calendar_skill == {"ready": True}


def test_parse_node_message(monkeypatch):
    payload = '{"message_type":"HANDSHAKE","payload":{"node_name":"n1","token":"t","capabilities":{}}}'
    parsed = main_module._parse_node_message(payload)
    assert parsed.message_type.value == "HANDSHAKE"
    assert parsed.payload["node_name"] == "n1"


def test_initialize_model_services_handles_missing_monitor(monkeypatch, tmp_path):
    class DummyModelManager:
        def __init__(self, models_dir):
            self.models_dir = models_dir

    monkeypatch.setattr(main_module, "service_monitor", None)
    monkeypatch.setattr(
        "venom_core.core.model_manager.ModelManager", DummyModelManager, raising=True
    )
    monkeypatch.setattr(
        main_module.SETTINGS, "ACADEMY_MODELS_DIR", str(tmp_path), raising=False
    )
    monkeypatch.setattr(main_module, "model_registry", "sentinel")
    monkeypatch.setattr(main_module, "benchmark_service", "sentinel")

    main_module._initialize_model_services()

    assert main_module.model_manager is not None
    assert main_module.model_registry == "sentinel"
    assert main_module.benchmark_service is None


def test_initialize_model_services_initializes_coding_guard(monkeypatch, tmp_path):
    class DummyCodingBenchmarkService:
        def __init__(self, storage_dir):
            self.storage_dir = storage_dir

    class DummyRuntimeExclusiveGuard:
        pass

    monkeypatch.setattr(main_module, "service_monitor", object())
    monkeypatch.setattr(main_module, "llm_controller", object())
    monkeypatch.setattr(
        main_module,
        "initialize_model_services",
        lambda **_kwargs: ("mm", "mr", "bs"),
    )
    monkeypatch.setattr(
        "venom_core.services.benchmark_coding.CodingBenchmarkService",
        DummyCodingBenchmarkService,
        raising=True,
    )
    monkeypatch.setattr(
        "venom_core.services.runtime_exclusive_guard.RuntimeExclusiveGuard",
        DummyRuntimeExclusiveGuard,
        raising=True,
    )
    monkeypatch.setattr(
        main_module.SETTINGS, "STORAGE_PREFIX", str(tmp_path), raising=False
    )

    main_module._initialize_model_services()

    assert isinstance(main_module.coding_benchmark_service, DummyCodingBenchmarkService)
    assert isinstance(main_module.runtime_exclusive_guard, DummyRuntimeExclusiveGuard)
    assert (
        main_module.coding_benchmark_service.storage_dir
        == f"{tmp_path}/data/benchmarks/coding"
    )


def test_initialize_model_services_handles_coding_init_error(monkeypatch):
    class BrokenCodingBenchmarkService:
        def __init__(self, storage_dir):  # noqa: ARG002
            raise RuntimeError("cannot init coding service")

    monkeypatch.setattr(main_module, "service_monitor", object())
    monkeypatch.setattr(main_module, "llm_controller", object())
    monkeypatch.setattr(
        main_module,
        "initialize_model_services",
        lambda **_kwargs: ("mm", "mr", "bs"),
    )
    monkeypatch.setattr(
        "venom_core.services.benchmark_coding.CodingBenchmarkService",
        BrokenCodingBenchmarkService,
        raising=True,
    )

    main_module._initialize_model_services()

    assert main_module.coding_benchmark_service is None
    assert main_module.runtime_exclusive_guard is None


@pytest.mark.asyncio
async def test_initialize_observability_success(monkeypatch, tmp_path):
    class DummyTracer:
        def __init__(self, watchdog_timeout_minutes, trace_file_path):
            self.watchdog_timeout_minutes = watchdog_timeout_minutes
            self.trace_file_path = trace_file_path

        async def start_watchdog(self):
            return None

    class DummyRegistry:
        pass

    class DummyMonitor:
        def __init__(self, registry, event_broadcaster=None):
            self.registry = registry
            self.event_broadcaster = event_broadcaster

    class DummyController:
        def __init__(self, _settings):
            self.ready = True

    marker = {"called": False}

    monkeypatch.setattr(
        main_module,
        "init_metrics_collector",
        lambda: marker.__setitem__("called", True),
    )
    monkeypatch.setattr(main_module, "RequestTracer", DummyTracer)
    monkeypatch.setattr(main_module, "ServiceRegistry", DummyRegistry)
    monkeypatch.setattr(main_module, "ServiceHealthMonitor", DummyMonitor)
    monkeypatch.setattr(main_module, "LlmServerController", DummyController)
    monkeypatch.setattr(
        main_module.SETTINGS, "MEMORY_ROOT", str(tmp_path), raising=False
    )
    monkeypatch.setattr(
        "venom_core.utils.logger.set_event_broadcaster",
        lambda _broadcaster: None,
        raising=True,
    )

    await main_module._initialize_observability()

    assert marker["called"] is True
    assert isinstance(main_module.request_tracer, DummyTracer)
    assert isinstance(main_module.service_registry, DummyRegistry)
    assert isinstance(main_module.service_monitor, DummyMonitor)
    assert isinstance(main_module.llm_controller, DummyController)


@pytest.mark.asyncio
async def test_initialize_observability_handles_component_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "init_metrics_collector", lambda: None)
    monkeypatch.setattr(
        "venom_core.utils.logger.set_event_broadcaster",
        lambda _broadcaster: None,
        raising=True,
    )
    monkeypatch.setattr(
        main_module.SETTINGS, "MEMORY_ROOT", str(tmp_path), raising=False
    )

    class FailingTracer:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("tracer-boom")

    monkeypatch.setattr(main_module, "RequestTracer", FailingTracer)
    monkeypatch.setattr(
        main_module,
        "ServiceRegistry",
        lambda: (_ for _ in ()).throw(RuntimeError("registry-boom")),
    )
    monkeypatch.setattr(
        main_module,
        "LlmServerController",
        lambda _settings: (_ for _ in ()).throw(RuntimeError("controller-boom")),
    )

    await main_module._initialize_observability()

    assert main_module.request_tracer is None
    assert main_module.service_registry is None
    assert main_module.service_monitor is None
    assert main_module.llm_controller is None


def test_resolve_audit_channel_for_path_known_and_fallback():
    assert (
        main_module._resolve_audit_channel_for_path("/api/v1/queue/items")
        == "Queue API"
    )
    assert (
        main_module._resolve_audit_channel_for_path("/api/v1/unknown/endpoint")
        == "System Services API"
    )


def test_resolve_audit_actor_prefers_headers_then_state_then_client():
    with_header = SimpleNamespace(
        headers={"X-User": "alice"},
        state=SimpleNamespace(user="state-user"),
        client=SimpleNamespace(host="127.0.0.1"),
    )
    assert main_module._resolve_audit_actor(with_header) == "alice"

    with_state = SimpleNamespace(
        headers={},
        state=SimpleNamespace(user="state-user"),
        client=SimpleNamespace(host="127.0.0.1"),
    )
    assert main_module._resolve_audit_actor(with_state) == "state-user"

    with_client = SimpleNamespace(
        headers={},
        state=SimpleNamespace(user=""),
        client=SimpleNamespace(host="127.0.0.2"),
    )
    assert main_module._resolve_audit_actor(with_client) == "127.0.0.2"

    empty = SimpleNamespace(headers={}, state=SimpleNamespace(user=""), client=None)
    assert main_module._resolve_audit_actor(empty) == "unknown"


def test_resolve_audit_actor_without_state_attribute_uses_client():
    request = SimpleNamespace(headers={}, client=SimpleNamespace(host="10.0.0.7"))
    assert main_module._resolve_audit_actor(request) == "10.0.0.7"


def test_resolve_audit_actor_prefers_authenticated_header_over_others():
    request = SimpleNamespace(
        headers={
            "X-Authenticated-User": "auth-user",
            "X-User": "plain-user",
            "X-Admin-User": "admin-user",
        },
        state=SimpleNamespace(user="state-user"),
        client=SimpleNamespace(host="10.0.0.9"),
    )
    assert main_module._resolve_audit_actor(request) == "auth-user"


def test_resolve_audit_actor_with_state_without_user_attr_uses_client():
    request = SimpleNamespace(
        headers={},
        state=SimpleNamespace(),
        client=SimpleNamespace(host="10.0.0.8"),
    )
    assert main_module._resolve_audit_actor(request) == "10.0.0.8"


def test_resolve_audit_status_buckets():
    assert main_module._resolve_audit_status(200) == "success"
    assert main_module._resolve_audit_status(404) == "warning"
    assert main_module._resolve_audit_status(503) == "failure"


def test_resolve_http_autonomy_policy_variants():
    assert main_module._resolve_http_autonomy_policy("GET", 200) == (
        "not_applicable_read_only",
        True,
    )
    assert main_module._resolve_http_autonomy_policy("POST", 201) == ("allowed", True)
    assert main_module._resolve_http_autonomy_policy("DELETE", 403) == (
        "blocked",
        False,
    )
    assert main_module._resolve_http_autonomy_policy("TRACE", 200) == ("unknown", None)


def test_resolve_audit_autonomy_snapshot_falls_back_on_guard_error(monkeypatch):
    monkeypatch.setattr(
        main_module.permission_guard,
        "get_current_level",
        lambda: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert main_module._resolve_audit_autonomy_snapshot() == (-1, "UNKNOWN")


def test_resolve_audit_autonomy_snapshot_success(monkeypatch):
    monkeypatch.setattr(main_module.permission_guard, "get_current_level", lambda: 10)
    monkeypatch.setattr(
        main_module.permission_guard, "get_current_level_name", lambda: "SANDBOXED"
    )
    assert main_module._resolve_audit_autonomy_snapshot() == (10, "SANDBOXED")


def _build_request(
    *,
    method: str,
    path: str,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> Request:
    scope = {
        "type": "http",
        "http_version": "1.1",
        "scheme": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    return Request(scope)


@pytest.mark.asyncio
async def test_audit_http_requests_publishes_for_regular_api_calls(monkeypatch):
    stream = SimpleNamespace(publish=MagicMock())
    monkeypatch.setattr(main_module, "get_audit_stream", lambda: stream)
    monkeypatch.setattr(main_module.permission_guard, "get_current_level", lambda: 20)
    monkeypatch.setattr(
        main_module.permission_guard, "get_current_level_name", lambda: "AUTONOMOUS"
    )
    request = _build_request(
        method="GET",
        path="/api/v1/queue/items",
        headers=[(b"x-user", b"tester")],
    )

    async def _call_next(_request):
        return Response(status_code=201)

    response = await main_module.audit_http_requests(request, _call_next)
    assert response.status_code == 201
    stream.publish.assert_called_once()
    payload = stream.publish.call_args.kwargs
    assert payload["source"] == "core.http"
    assert payload["actor"] == "tester"
    assert payload["action"] == "http.get"
    assert payload["status"] == "success"
    assert payload["details"]["api_channel"] == "Queue API"
    assert payload["details"]["current_autonomy_level"] == 20
    assert payload["details"]["current_autonomy_level_name"] == "AUTONOMOUS"
    assert payload["details"]["autonomy_policy_check"] == "not_applicable_read_only"
    assert payload["details"]["autonomy_policy_compliant"] is True


@pytest.mark.asyncio
async def test_audit_http_requests_marks_mutating_forbidden_as_policy_blocked(
    monkeypatch,
):
    stream = SimpleNamespace(publish=MagicMock())
    monkeypatch.setattr(main_module, "get_audit_stream", lambda: stream)
    monkeypatch.setattr(main_module.permission_guard, "get_current_level", lambda: 10)
    monkeypatch.setattr(
        main_module.permission_guard, "get_current_level_name", lambda: "SANDBOXED"
    )
    request = _build_request(method="POST", path="/api/v1/tasks")

    async def _call_next(_request):
        return Response(status_code=403)

    response = await main_module.audit_http_requests(request, _call_next)
    assert response.status_code == 403
    stream.publish.assert_called_once()
    payload = stream.publish.call_args.kwargs
    assert payload["action"] == "http.post"
    assert payload["status"] == "warning"
    assert payload["details"]["autonomy_policy_check"] == "blocked"
    assert payload["details"]["autonomy_policy_compliant"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "expected_status"),
    [(400, "warning"), (503, "failure")],
)
async def test_audit_http_requests_maps_non_success_statuses(
    monkeypatch, status_code: int, expected_status: str
):
    stream = SimpleNamespace(publish=MagicMock())
    monkeypatch.setattr(main_module, "get_audit_stream", lambda: stream)
    request = _build_request(method="GET", path="/api/v1/system/status")

    async def _call_next(_request):
        return Response(status_code=status_code)

    response = await main_module.audit_http_requests(request, _call_next)
    assert response.status_code == status_code
    stream.publish.assert_called_once()
    assert stream.publish.call_args.kwargs["status"] == expected_status


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/healthz"),
        ("GET", "/api/v1/audit/stream"),
        ("OPTIONS", "/api/v1/queue/items"),
        ("HEAD", "/api/v1/queue/items"),
    ],
)
async def test_audit_http_requests_skips_non_audited_paths_and_methods(
    monkeypatch, method: str, path: str
):
    stream = SimpleNamespace(publish=MagicMock())
    monkeypatch.setattr(main_module, "get_audit_stream", lambda: stream)
    request = _build_request(method=method, path=path)

    async def _call_next(_request):
        return Response(status_code=200)

    response = await main_module.audit_http_requests(request, _call_next)
    assert response.status_code == 200
    stream.publish.assert_not_called()


@pytest.mark.asyncio
async def test_audit_http_requests_swallows_publish_errors(monkeypatch):
    stream = SimpleNamespace(
        publish=MagicMock(side_effect=RuntimeError("audit-publish-failed"))
    )
    monkeypatch.setattr(main_module, "get_audit_stream", lambda: stream)
    request = _build_request(method="GET", path="/api/v1/system/status")

    async def _call_next(_request):
        return Response(status_code=200)

    response = await main_module.audit_http_requests(request, _call_next)
    assert response.status_code == 200
    stream.publish.assert_called_once()


def test_storage_and_memory_store_initialization(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    memory = tmp_path / "memory"
    monkeypatch.setattr(main_module.SETTINGS, "WORKSPACE_ROOT", str(workspace))
    monkeypatch.setattr(main_module.SETTINGS, "MEMORY_ROOT", str(memory))

    class DummyVectorStore:
        pass

    class DummyGraphStore:
        def load_graph(self):
            return None

    class DummyLessonsStore:
        def __init__(self, vector_store):
            self.vector_store = vector_store
            self.lessons = ["l1", "l2"]

    monkeypatch.setattr(main_module, "VectorStore", DummyVectorStore)
    monkeypatch.setattr(main_module, "CodeGraphStore", DummyGraphStore)
    monkeypatch.setattr(main_module, "LessonsStore", DummyLessonsStore)
    monkeypatch.setattr(
        main_module, "orchestrator", SimpleNamespace(lessons_store=None)
    )

    created_workspace = main_module._ensure_storage_dirs()
    main_module._initialize_memory_stores()

    assert created_workspace.exists()
    assert memory.exists()
    assert main_module.vector_store is not None
    assert main_module.graph_store is not None
    assert main_module.lessons_store is not None
    assert main_module.orchestrator.lessons_store is main_module.lessons_store


@pytest.mark.asyncio
async def test_initialize_gardener_and_git(monkeypatch, tmp_path):
    class DummyGardener:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.started = False

        async def start(self):
            await asyncio.sleep(0)
            self.started = True

    class DummyGitSkill:
        def __init__(self, workspace_root):
            self.workspace_root = workspace_root

    monkeypatch.setattr(main_module, "GardenerAgent", DummyGardener)
    monkeypatch.setattr(main_module, "GitSkill", DummyGitSkill)
    monkeypatch.setattr(main_module, "graph_store", object())
    monkeypatch.setattr(main_module, "orchestrator", object())
    monkeypatch.setattr(main_module, "event_broadcaster", object())

    await main_module._initialize_gardener_and_git(tmp_path)

    assert main_module.gardener_agent is not None
    assert main_module.gardener_agent.started is True
    assert str(tmp_path) == main_module.git_skill.workspace_root


@pytest.mark.asyncio
async def test_initialize_gardener_and_git_exception_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "graph_store", object())
    monkeypatch.setattr(main_module, "orchestrator", object())
    monkeypatch.setattr(main_module, "event_broadcaster", object())
    monkeypatch.setattr(
        main_module, "GardenerAgent", MagicMock(side_effect=RuntimeError("gardener"))
    )
    monkeypatch.setattr(
        main_module, "GitSkill", MagicMock(side_effect=RuntimeError("git"))
    )

    await main_module._initialize_gardener_and_git(tmp_path)

    assert main_module.gardener_agent is None
    assert main_module.git_skill is None


@pytest.mark.asyncio
async def test_initialize_node_manager_guard_paths(monkeypatch):
    # Feature disabled: function returns early.
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_NEXUS", False)
    monkeypatch.setattr(main_module, "node_manager", None)
    await main_module._initialize_node_manager()
    assert main_module.node_manager is None

    # Feature enabled with empty token: warning path + early return.
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_NEXUS", True)
    monkeypatch.setattr(
        main_module.SETTINGS,
        "NEXUS_SHARED_TOKEN",
        SimpleNamespace(get_secret_value=lambda: ""),
    )
    await main_module._initialize_node_manager()
    assert main_module.node_manager is None


@pytest.mark.asyncio
async def test_initialize_node_manager_exception_branch(monkeypatch):
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_NEXUS", True)
    monkeypatch.setattr(
        main_module.SETTINGS,
        "NEXUS_SHARED_TOKEN",
        SimpleNamespace(get_secret_value=lambda: "token"),
    )
    monkeypatch.setattr(main_module.SETTINGS, "NEXUS_HEARTBEAT_TIMEOUT", 10)
    failing_module = SimpleNamespace(
        NodeManager=MagicMock(side_effect=RuntimeError("node-manager-boom"))
    )
    monkeypatch.setitem(sys.modules, "venom_core.core.node_manager", failing_module)

    await main_module._initialize_node_manager()
    assert main_module.node_manager is None


@pytest.mark.asyncio
async def test_initialize_background_scheduler_registers_jobs(monkeypatch):
    class DummyScheduler:
        def __init__(self, event_broadcaster):
            self.event_broadcaster = event_broadcaster
            self.job_ids = []
            self.started = False

        async def start(self):
            await asyncio.sleep(0)
            self.started = True

        def add_interval_job(self, func, minutes, job_id, description):
            self.job_ids.append(job_id)

    class DummyTracer:
        def clear_old_traces(self, days):
            assert days == 7

    async def _noop(_event_broadcaster):
        await asyncio.sleep(0)
        return None

    created_tasks: list[asyncio.Task] = []
    original_create_task = asyncio.create_task

    def _create_task_proxy(coro):
        task = original_create_task(coro)
        created_tasks.append(task)
        return task

    monkeypatch.setattr(main_module, "BackgroundScheduler", DummyScheduler)
    monkeypatch.setattr(main_module.job_scheduler, "consolidate_memory", _noop)
    monkeypatch.setattr(main_module.job_scheduler, "check_health", _noop)
    monkeypatch.setattr(
        main_module.job_scheduler, "cleanup_runtime_files", lambda **_: {}
    )
    monkeypatch.setattr(
        main_module.asyncio, "to_thread", AsyncMock(side_effect=[True, {}])
    )
    monkeypatch.setattr(main_module.asyncio, "create_task", _create_task_proxy)
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_MEMORY_CONSOLIDATION", True)
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_HEALTH_CHECKS", True)
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_RUNTIME_RETENTION_CLEANUP", True)
    monkeypatch.setattr(
        main_module.SETTINGS, "MEMORY_CONSOLIDATION_INTERVAL_MINUTES", 5
    )
    monkeypatch.setattr(main_module.SETTINGS, "HEALTH_CHECK_INTERVAL_MINUTES", 3)
    monkeypatch.setattr(main_module.SETTINGS, "RUNTIME_RETENTION_DAYS", 7)
    monkeypatch.setattr(main_module.SETTINGS, "RUNTIME_RETENTION_INTERVAL_MINUTES", 11)
    monkeypatch.setattr(
        main_module.SETTINGS, "RUNTIME_RETENTION_TARGETS", ["./logs", "./data"]
    )
    monkeypatch.setattr(main_module, "vector_store", object())
    monkeypatch.setattr(main_module, "event_broadcaster", object())
    monkeypatch.setattr(main_module, "request_tracer", DummyTracer())

    await main_module._initialize_background_scheduler()

    assert main_module.background_scheduler is not None
    assert main_module.background_scheduler.started is True
    assert "consolidate_memory" in main_module.background_scheduler.job_ids
    assert "check_health" in main_module.background_scheduler.job_ids
    assert "cleanup_traces" in main_module.background_scheduler.job_ids
    assert "cleanup_runtime_files" in main_module.background_scheduler.job_ids
    assert len(created_tasks) == 1
    assert main_module.startup_runtime_retention_task is created_tasks[0]
    await asyncio.gather(*created_tasks)
    await asyncio.sleep(0)
    assert main_module.startup_runtime_retention_task is None


@pytest.mark.asyncio
async def test_initialize_background_scheduler_skips_startup_retention_when_recent(
    monkeypatch,
):
    class DummyScheduler:
        def __init__(self, event_broadcaster):
            self.event_broadcaster = event_broadcaster
            self.job_ids = []

        async def start(self):
            await asyncio.sleep(0)

        def add_interval_job(self, func, minutes, job_id, description):
            self.job_ids.append(job_id)

    monkeypatch.setattr(main_module, "BackgroundScheduler", DummyScheduler)
    monkeypatch.setattr(main_module.job_scheduler, "consolidate_memory", AsyncMock())
    monkeypatch.setattr(main_module.job_scheduler, "check_health", AsyncMock())
    monkeypatch.setattr(
        main_module.job_scheduler, "cleanup_runtime_files", lambda **_: {}
    )
    monkeypatch.setattr(
        main_module.asyncio,
        "to_thread",
        AsyncMock(side_effect=[False]),
    )
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_MEMORY_CONSOLIDATION", False)
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_HEALTH_CHECKS", False)
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_RUNTIME_RETENTION_CLEANUP", True)
    monkeypatch.setattr(main_module.SETTINGS, "RUNTIME_RETENTION_DAYS", 7)
    monkeypatch.setattr(main_module.SETTINGS, "RUNTIME_RETENTION_INTERVAL_MINUTES", 11)
    monkeypatch.setattr(main_module.SETTINGS, "RUNTIME_RETENTION_TARGETS", ["./logs"])
    monkeypatch.setattr(main_module.SETTINGS, "REPO_ROOT", ".")
    monkeypatch.setattr(main_module, "request_tracer", None)
    monkeypatch.setattr(main_module, "vector_store", None)
    monkeypatch.setattr(main_module, "event_broadcaster", object())
    monkeypatch.setattr(main_module, "startup_runtime_retention_task", None)

    await main_module._initialize_background_scheduler()

    assert main_module.background_scheduler is not None
    assert "cleanup_runtime_files" in main_module.background_scheduler.job_ids
    assert main_module.startup_runtime_retention_task is None


@pytest.mark.asyncio
async def test_shutdown_runtime_components_cancels_startup_retention_task(monkeypatch):
    task = asyncio.create_task(asyncio.sleep(10))
    monkeypatch.setattr(main_module, "startup_runtime_retention_task", task)

    monkeypatch.setattr(
        main_module.llm_simple_routes,
        "release_onnx_simple_client",
        MagicMock(side_effect=RuntimeError("boom")),
    )
    monkeypatch.setattr(
        main_module.tasks_routes,
        "release_onnx_task_runtime",
        MagicMock(side_effect=RuntimeError("boom")),
    )

    monkeypatch.setattr(main_module, "request_tracer", None)
    monkeypatch.setattr(main_module, "desktop_sensor", None)
    monkeypatch.setattr(main_module, "shadow_agent", None)
    monkeypatch.setattr(main_module, "node_manager", None)
    monkeypatch.setattr(main_module, "background_scheduler", None)
    monkeypatch.setattr(main_module, "file_watcher", None)
    monkeypatch.setattr(main_module, "gardener_agent", None)
    monkeypatch.setattr(main_module, "hardware_bridge", None)
    monkeypatch.setattr(main_module, "audio_engine", None)
    monkeypatch.setattr(main_module, "event_broadcaster", None)
    monkeypatch.setattr(
        main_module, "state_manager", SimpleNamespace(shutdown=AsyncMock())
    )

    assert not hasattr(main_module, "hardware_bridge_health")
    assert not hasattr(main_module, "dream_engine")
    with monkeypatch.context() as legacy_state:
        legacy_state.setattr(main_module, "hardware_bridge_health", None, raising=False)
        legacy_state.setattr(main_module, "dream_engine", None, raising=False)
        await main_module._shutdown_runtime_components()
    assert not hasattr(main_module, "hardware_bridge_health")
    assert not hasattr(main_module, "dream_engine")
    assert main_module.startup_runtime_retention_task is None
    assert task.cancelled() is True


def test_clear_startup_runtime_retention_task_sets_none(monkeypatch):
    monkeypatch.setattr(main_module, "startup_runtime_retention_task", object())
    main_module._clear_startup_runtime_retention_task()
    assert main_module.startup_runtime_retention_task is None


@pytest.mark.asyncio
async def test_shutdown_runtime_components_handles_done_task_and_stops_all(monkeypatch):
    done_task = asyncio.create_task(asyncio.sleep(0))
    await done_task
    monkeypatch.setattr(main_module, "startup_runtime_retention_task", done_task)

    monkeypatch.setattr(
        main_module.llm_simple_routes,
        "release_onnx_simple_client",
        MagicMock(return_value=None),
    )
    monkeypatch.setattr(
        main_module.tasks_routes,
        "release_onnx_task_runtime",
        MagicMock(return_value=None),
    )

    monkeypatch.setattr(
        main_module, "request_tracer", SimpleNamespace(stop_watchdog=AsyncMock())
    )
    monkeypatch.setattr(
        main_module, "desktop_sensor", SimpleNamespace(stop=AsyncMock())
    )
    monkeypatch.setattr(main_module, "shadow_agent", SimpleNamespace(stop=AsyncMock()))
    monkeypatch.setattr(main_module, "node_manager", SimpleNamespace(stop=AsyncMock()))
    monkeypatch.setattr(
        main_module, "background_scheduler", SimpleNamespace(stop=AsyncMock())
    )
    monkeypatch.setattr(main_module, "file_watcher", SimpleNamespace(stop=AsyncMock()))
    monkeypatch.setattr(
        main_module, "gardener_agent", SimpleNamespace(stop=AsyncMock())
    )
    monkeypatch.setattr(
        main_module, "hardware_bridge", SimpleNamespace(disconnect=AsyncMock())
    )
    monkeypatch.setattr(
        main_module, "state_manager", SimpleNamespace(shutdown=AsyncMock())
    )

    await main_module._shutdown_runtime_components()

    main_module.request_tracer.stop_watchdog.assert_awaited_once()
    main_module.desktop_sensor.stop.assert_awaited_once()
    main_module.shadow_agent.stop.assert_awaited_once()
    main_module.node_manager.stop.assert_awaited_once()
    main_module.background_scheduler.stop.assert_awaited_once()
    main_module.file_watcher.stop.assert_awaited_once()
    main_module.gardener_agent.stop.assert_awaited_once()
    main_module.hardware_bridge.disconnect.assert_awaited_once()
    main_module.state_manager.shutdown.assert_awaited_once()
    assert main_module.startup_runtime_retention_task is None


@pytest.mark.asyncio
async def test_initialize_documenter_and_watcher(monkeypatch, tmp_path):
    class DummyDocumenter:
        def __init__(self, workspace_root, git_skill, event_broadcaster):
            self.workspace_root = workspace_root
            self.git_skill = git_skill
            self.event_broadcaster = event_broadcaster

        async def handle_code_change(self, _change):
            await asyncio.sleep(0)
            return None

    class DummyWatcher:
        def __init__(self, workspace_root, on_change_callback, event_broadcaster):
            self.workspace_root = workspace_root
            self.on_change_callback = on_change_callback
            self.event_broadcaster = event_broadcaster
            self.started = False

        async def start(self):
            await asyncio.sleep(0)
            self.started = True

    monkeypatch.setattr(main_module, "DocumenterAgent", DummyDocumenter)
    monkeypatch.setattr(main_module, "FileWatcher", DummyWatcher)
    monkeypatch.setattr(main_module, "git_skill", object())
    monkeypatch.setattr(main_module, "event_broadcaster", object())

    await main_module._initialize_documenter_and_watcher(tmp_path)

    assert main_module.documenter_agent is not None
    assert main_module.file_watcher is not None
    assert main_module.file_watcher.started is True
    assert main_module.file_watcher.on_change_callback is not None


@pytest.mark.asyncio
async def test_initialize_documenter_and_watcher_exception_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(
        main_module, "DocumenterAgent", MagicMock(side_effect=RuntimeError("doc"))
    )
    monkeypatch.setattr(
        main_module, "FileWatcher", MagicMock(side_effect=RuntimeError("watch"))
    )
    monkeypatch.setattr(main_module, "git_skill", object())
    monkeypatch.setattr(main_module, "event_broadcaster", object())

    await main_module._initialize_documenter_and_watcher(tmp_path)

    assert main_module.documenter_agent is None
    assert main_module.file_watcher is None


@pytest.mark.asyncio
async def test_avatar_stack_helpers(monkeypatch):
    class DummyAudio:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class DummyBridge:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def connect(self):
            await asyncio.sleep(0)
            return True

    class DummyKernelBuilder:
        def build_kernel(self):
            return object()

    class DummyOperator:
        def __init__(self, kernel, hardware_bridge):
            self.kernel = kernel
            self.hardware_bridge = hardware_bridge

    class DummyAudioHandler:
        def __init__(self, audio_engine, vad_threshold, silence_duration):
            self.audio_engine = audio_engine
            self.vad_threshold = vad_threshold
            self.silence_duration = silence_duration

    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_AUDIO_INTERFACE", True)
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_IOT_BRIDGE", True)
    monkeypatch.setattr(main_module, "AudioEngine", DummyAudio)
    monkeypatch.setattr(main_module, "HardwareBridge", DummyBridge)
    monkeypatch.setattr(
        "venom_core.execution.kernel_builder.KernelBuilder",
        DummyKernelBuilder,
        raising=True,
    )
    monkeypatch.setattr(main_module, "OperatorAgent", DummyOperator)
    monkeypatch.setattr(main_module, "AudioStreamHandler", DummyAudioHandler)
    monkeypatch.setattr(main_module, "extract_secret_value", lambda _secret: "pw")

    audio = main_module._initialize_audio_engine_if_enabled()
    bridge = await main_module._initialize_hardware_bridge_if_enabled()
    operator = main_module._initialize_operator_agent_if_possible(audio, bridge)
    handler = main_module._initialize_audio_stream_handler_if_possible(audio, operator)

    assert audio is not None
    assert bridge is not None
    assert operator is not None
    assert handler is not None


@pytest.mark.asyncio
async def test_ensure_local_llm_ready_local_and_non_local(monkeypatch):
    local_runtime = SimpleNamespace(service_type="local")
    cloud_runtime = SimpleNamespace(service_type="openai")

    sync_mock = AsyncMock()
    start_mock = AsyncMock()
    warmup_mock = AsyncMock()
    monkeypatch.setattr(main_module, "_synchronize_startup_local_model", sync_mock)
    monkeypatch.setattr(main_module, "_start_local_runtime_if_needed", start_mock)
    monkeypatch.setattr(main_module, "warmup_local_runtime", warmup_mock)
    monkeypatch.setattr(main_module.SETTINGS, "VENOM_RUNTIME_PROFILE", "light")

    monkeypatch.setattr(main_module, "get_active_llm_runtime", lambda: cloud_runtime)
    await main_module._ensure_local_llm_ready()
    sync_mock.assert_not_awaited()

    monkeypatch.setattr(main_module, "get_active_llm_runtime", lambda: local_runtime)
    monkeypatch.setattr(main_module.SETTINGS, "LLM_WARMUP_ON_STARTUP", False)
    await main_module._ensure_local_llm_ready()
    sync_mock.assert_awaited()
    start_mock.assert_awaited()

    sync_mock.reset_mock()
    start_mock.reset_mock()
    warmup_mock.reset_mock()
    monkeypatch.setattr(main_module.SETTINGS, "VENOM_RUNTIME_PROFILE", "llm_off")
    await main_module._ensure_local_llm_ready()
    sync_mock.assert_not_awaited()
    start_mock.assert_not_awaited()
    warmup_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_initialize_avatar_stack_assigns_globals(monkeypatch):
    monkeypatch.setattr(
        main_module, "_initialize_audio_engine_if_enabled", lambda: "audio"
    )
    monkeypatch.setattr(
        main_module,
        "_initialize_hardware_bridge_if_enabled",
        AsyncMock(return_value="bridge"),
    )
    monkeypatch.setattr(
        main_module,
        "_initialize_operator_agent_if_possible",
        lambda audio, bridge: f"operator:{audio}:{bridge}",
    )
    monkeypatch.setattr(
        main_module,
        "_initialize_audio_stream_handler_if_possible",
        lambda audio, operator: f"stream:{audio}:{operator}",
    )

    await main_module._initialize_avatar_stack()

    assert main_module.audio_engine == "audio"
    assert main_module.hardware_bridge == "bridge"
    assert main_module.operator_agent == "operator:audio:bridge"
    assert main_module.audio_stream_handler == "stream:audio:operator:audio:bridge"


@pytest.mark.asyncio
async def test_initialize_shadow_stack_disabled(monkeypatch):
    monkeypatch.setattr(
        main_module.SETTINGS, "ENABLE_PROACTIVE_MODE", False, raising=False
    )
    monkeypatch.setattr(main_module, "shadow_agent", "old")
    monkeypatch.setattr(main_module, "desktop_sensor", "old")
    monkeypatch.setattr(main_module, "notifier", "old")

    await main_module._initialize_shadow_stack()

    assert main_module.shadow_agent == "old"
    assert main_module.desktop_sensor == "old"
    assert main_module.notifier == "old"


@pytest.mark.asyncio
async def test_initialize_shadow_stack_exception_sets_none(monkeypatch):
    monkeypatch.setattr(
        main_module.SETTINGS, "ENABLE_PROACTIVE_MODE", True, raising=False
    )
    monkeypatch.setattr(
        main_module, "orchestrator", SimpleNamespace(task_dispatcher=SimpleNamespace())
    )
    monkeypatch.setattr(main_module, "lessons_store", object())
    monkeypatch.setattr(
        main_module, "event_broadcaster", SimpleNamespace(broadcast_event=AsyncMock())
    )

    with patch(
        "venom_core.agents.shadow.ShadowAgent", side_effect=RuntimeError("shadow-fail")
    ):
        await main_module._initialize_shadow_stack()

    assert main_module.shadow_agent is None
    assert main_module.desktop_sensor is None
    assert main_module.notifier is None


@pytest.mark.asyncio
async def test_initialize_background_scheduler_exception_sets_none(monkeypatch):
    monkeypatch.setattr(main_module, "background_scheduler", None)
    monkeypatch.setattr(main_module, "startup_runtime_retention_task", None)
    monkeypatch.setattr(main_module, "event_broadcaster", MagicMock())

    with patch(
        "venom_core.main.BackgroundScheduler",
        side_effect=RuntimeError("scheduler-fail"),
    ):
        await main_module._initialize_background_scheduler()

    assert main_module.background_scheduler is None


def test_initialize_audio_engine_disabled_returns_none(monkeypatch):
    monkeypatch.setattr(
        main_module.SETTINGS, "ENABLE_AUDIO_INTERFACE", False, raising=False
    )
    assert main_module._initialize_audio_engine_if_enabled() is None


def test_initialize_audio_engine_exception_returns_none(monkeypatch):
    monkeypatch.setattr(
        main_module.SETTINGS, "ENABLE_AUDIO_INTERFACE", True, raising=False
    )
    monkeypatch.setattr(
        main_module, "AudioEngine", MagicMock(side_effect=RuntimeError("audio-fail"))
    )
    assert main_module._initialize_audio_engine_if_enabled() is None


@pytest.mark.asyncio
async def test_initialize_hardware_bridge_disabled_returns_none(monkeypatch):
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_IOT_BRIDGE", False, raising=False)
    assert await main_module._initialize_hardware_bridge_if_enabled() is None


@pytest.mark.asyncio
async def test_initialize_hardware_bridge_exception_returns_none(monkeypatch):
    monkeypatch.setattr(main_module.SETTINGS, "ENABLE_IOT_BRIDGE", True, raising=False)
    monkeypatch.setattr(main_module, "extract_secret_value", lambda _value: "pw")
    monkeypatch.setattr(
        main_module,
        "HardwareBridge",
        MagicMock(side_effect=RuntimeError("bridge-fail")),
    )
    assert await main_module._initialize_hardware_bridge_if_enabled() is None


def test_release_identity_matches_api_frontend_and_containers():
    """Keep API, package and container release identifiers in sync."""
    import json
    import tomllib
    from pathlib import Path

    from venom_core.version import APP_VERSION

    root = Path(__file__).resolve().parents[1]
    release = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["poetry"][
        "version"
    ]
    assert main_module.app.version == APP_VERSION == release
    for name in ("package.json", "package-lock.json"):
        package = json.loads((root / "web-next" / name).read_text())
        assert package["version"] == release
        if "packages" in package:
            assert package["packages"][""]["version"] == release
    for name in ("backend.Dockerfile", "frontend.Dockerfile"):
        versions = [
            line.removeprefix("ARG APP_VERSION=")
            for line in (root / "docker" / name).read_text().splitlines()
            if line.startswith("ARG APP_VERSION=")
        ]
        assert versions
        assert all(version == release for version in versions)


@pytest.mark.asyncio
async def test_explicit_none_skips_backend_startup_runtime_preparation(monkeypatch):
    monkeypatch.setattr(main_module.SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(main_module.SETTINGS, "ACTIVE_LLM_SERVER", "none")

    def unexpected():
        raise AssertionError("explicit none must not resolve or probe a runtime")

    monkeypatch.setattr(main_module, "get_active_llm_runtime", unexpected)
    sync = AsyncMock()
    start = AsyncMock()
    warmup = AsyncMock()
    monkeypatch.setattr(main_module, "_synchronize_startup_local_model", sync)
    monkeypatch.setattr(main_module, "_start_local_runtime_if_needed", start)
    monkeypatch.setattr(main_module, "warmup_local_runtime", warmup)
    await main_module._ensure_local_llm_ready()
    sync.assert_not_awaited()
    start.assert_not_awaited()
    warmup.assert_not_awaited()
