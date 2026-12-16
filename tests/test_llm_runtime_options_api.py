"""Testy kontraktu endpointu /api/v1/system/llm-runtime/options."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from venom_core.api.routes import models_adapters, system_llm
from venom_core.services.adapter_metadata_service import ADAPTER_NOT_FOUND_DETAIL
from venom_core.utils.mode_contracts import MODE_CONTRACTS


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(system_llm.router)
    return TestClient(app)


def _runtime_vllm_dir(tmp_path: Path, name: str) -> Path:
    model_dir = tmp_path / name
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    (model_dir / "model.safetensors").write_text("x", encoding="utf-8")
    return model_dir


def _local_model_entry(
    *,
    name: str,
    provider: str,
    path: Path,
    source: str,
    chat_compatible: bool = True,
) -> dict[str, object]:
    return {
        "name": name,
        "provider": provider,
        "path": str(path),
        "source": source,
        "chat_compatible": chat_compatible,
    }


def test_runtime_options_endpoint_returns_contract_snapshot() -> None:
    payload = {
        "status": "success",
        "active": {
            "runtime_id": "openai",
            "active_server": "openai",
            "active_model": "gpt-4o-mini",
            "active_endpoint": "https://api.openai.com/v1",
            "config_hash": "cfg-hash",
            "source_type": "cloud-api",
        },
        "runtimes": [
            {
                "runtime_id": "openai",
                "source_type": "cloud-api",
                "configured": True,
                "available": True,
                "status": "configured",
                "reason": None,
                "active": True,
                "models": [
                    {
                        "id": "gpt-4o-mini",
                        "name": "gpt-4o-mini",
                        "provider": "openai",
                        "runtime_id": "openai",
                        "source_type": "cloud-api",
                        "active": True,
                        "chat_compatible": True,
                    }
                ],
            }
        ],
    }

    with patch.object(
        system_llm,
        "_resolve_runtime_options_payload",
        new=AsyncMock(return_value=payload),
    ):
        response = _client().get("/api/v1/system/llm-runtime/options")
        assert response.status_code == 200
        assert response.json() == payload


@pytest.mark.parametrize("cloud_enabled", [True, False])
def test_resolve_runtime_options_payload_mixed_modes(cloud_enabled) -> None:
    active_runtime = SimpleNamespace(
        provider="vllm",
        model_name="Qwen2.5-7B-Instruct",
        endpoint="http://127.0.0.1:8000/v1",
        config_hash="hash-local",
    )
    llm_controller = SimpleNamespace(
        list_servers=lambda: [
            {"name": "vllm", "status": "online"},
            {"name": "ollama", "status": "offline"},
        ]
    )
    service_monitor = SimpleNamespace(get_all_services=lambda: [])
    local_targets = [
        {
            "runtime_id": "vllm",
            "source_type": "local-runtime",
            "configured": True,
            "available": True,
            "status": "online",
            "reason": None,
            "active": True,
            "models": [],
        }
    ]

    with (
        patch.object(system_llm, "get_active_llm_runtime", return_value=active_runtime),
        patch.object(
            system_llm.system_deps, "get_llm_controller", return_value=llm_controller
        ),
        patch.object(
            system_llm.system_deps, "get_service_monitor", return_value=service_monitor
        ),
        patch.object(
            system_llm.system_deps, "get_model_manager", return_value=object()
        ),
        patch.object(
            system_llm,
            "_local_models_by_runtime",
            new=AsyncMock(return_value=({"vllm": [], "ollama": [], "onnx": []}, [])),
        ),
        patch.object(system_llm, "_local_runtime_targets", return_value=local_targets),
        patch.object(
            system_llm,
            "_load_trainable_model_catalog",
            new=AsyncMock(
                return_value=[
                    {
                        "model_id": "unsloth/Phi-3-mini-4k-instruct",
                        "canonical_model_id": "unsloth/Phi-3-mini-4k-instruct",
                        "coding_eligible": False,
                        "trainable": True,
                    }
                ]
            ),
        ),
        patch.object(
            system_llm,
            "_cloud_runtime_target",
            new=AsyncMock(
                side_effect=[
                    {
                        "runtime_id": "openai",
                        "enabled": cloud_enabled,
                        "source_type": "cloud-api",
                        "configured": True,
                        "available": True,
                        "status": "configured",
                        "reason": None,
                        "active": False,
                        "models": [{"id": "gpt-4o-mini", "name": "gpt-4o-mini"}],
                    },
                    {
                        "runtime_id": "google",
                        "enabled": cloud_enabled,
                        "source_type": "cloud-api",
                        "configured": False,
                        "available": False,
                        "status": "disabled",
                        "reason": "GOOGLE_API_KEY not configured",
                        "active": False,
                        "models": [{"id": "gemini-1.5-pro", "name": "gemini-1.5-pro"}],
                    },
                ]
            ),
        ),
    ):
        payload = _client().get("/api/v1/system/llm-runtime/options").json()

    assert payload["status"] == "success"
    assert payload["active"]["runtime_id"] == "vllm"
    runtimes = {item["runtime_id"]: item for item in payload["runtimes"]}
    assert runtimes["vllm"]["source_type"] == "local-runtime"
    if cloud_enabled:
        assert runtimes["openai"]["configured"] is True
        assert runtimes["google"]["configured"] is False
        assert runtimes["google"]["reason"] == "GOOGLE_API_KEY not configured"
    else:
        assert "openai" not in runtimes
        assert "google" not in runtimes
    assert "model_catalog" in payload
    assert payload["model_audit"]["issues_count"] == 0
    assert "trainable_models" in payload["model_catalog"]
    assert "coding_models" in payload["model_catalog"]
    assert payload["model_catalog"]["trainable_models"][0]["model_id"] == (
        "unsloth/Phi-3-mini-4k-instruct"
    )
    assert payload["feedback_loop"]["requested_alias"] == "code_generation"
    assert payload["active"]["mode_contracts"] == MODE_CONTRACTS


def test_runtime_options_returns_503_when_llm_controller_missing() -> None:
    with patch.object(system_llm.system_deps, "get_llm_controller", return_value=None):
        response = _client().get("/api/v1/system/llm-runtime/options")

    assert response.status_code == 503
    assert "LLMController" in response.json().get("detail", "")


def test_runtime_options_returns_503_when_model_manager_missing() -> None:
    llm_controller = SimpleNamespace(list_servers=lambda: [])
    with (
        patch.object(
            system_llm.system_deps, "get_llm_controller", return_value=llm_controller
        ),
        patch.object(system_llm.system_deps, "get_model_manager", return_value=None),
    ):
        response = _client().get("/api/v1/system/llm-runtime/options")

    assert response.status_code == 503
    assert "ModelManager" in response.json().get("detail", "")


def test_runtime_model_payload_contains_feedback_loop_metadata() -> None:
    payload = system_llm._runtime_model_payload(  # noqa: SLF001
        runtime_id="ollama",
        model_id="qwen2.5-coder:3b",
        name="qwen2.5-coder:3b",
        provider="ollama",
        active=False,
        source_type="local-runtime",
    )
    assert payload["feedback_loop_ready"] is True
    assert payload["feedback_loop_tier"] == "primary"


def test_runtime_model_payload_contains_alias_and_canonical_for_gemma() -> None:
    payload = system_llm._runtime_model_payload(  # noqa: SLF001
        runtime_id="ollama",
        model_id="gemma3:latest",
        name="gemma3:latest",
        provider="ollama",
        active=False,
        source_type="local-runtime",
    )
    assert payload["canonical_model_id"] == "gemma-3-4b-it"
    assert "gemma3:latest" in payload["aliases"]
    assert "gemma-3-4b-it" in payload["aliases"]
    assert payload["ownership_status"] == "unknown"
    assert payload["compatible_runtimes"] == []
    assert payload["model_kind"] == "base_model"
    assert payload["is_adapter_artifact"] is False


def test_runtime_model_payload_marks_adapter_artifact() -> None:
    payload = system_llm._runtime_model_payload(  # noqa: SLF001
        runtime_id="ollama",
        model_id="venom-adapter-self_learning_123:latest",
        name="venom-adapter-self_learning_123:latest",
        provider="ollama",
        active=False,
        source_type="local-runtime",
    )
    assert payload["model_kind"] == "adapter_artifact"
    assert payload["is_adapter_artifact"] is True


def test_build_model_catalog_enriches_compatible_runtimes() -> None:
    runtime_targets = [
        {
            "runtime_id": "vllm",
            "models": [
                {
                    "name": "unsloth/Phi-3-mini-4k-instruct",
                    "chat_compatible": True,
                }
            ],
        }
    ]
    catalog = system_llm._build_model_catalog(  # noqa: SLF001
        runtime_targets=runtime_targets,
        trainable_models=[],
    )
    assert catalog["all_models"][0]["compatible_runtimes"] == ["vllm"]


def test_build_model_catalog_inference_artifacts_come_from_explicit_flag() -> None:
    runtime_targets = [
        {
            "runtime_id": "ollama",
            "models": [
                {
                    "name": "gemma3:4b",
                    "is_adapter_artifact": False,
                    "chat_compatible": True,
                },
                {
                    "name": "venom-adapter-self_learning_abc:latest",
                    "is_adapter_artifact": True,
                    "chat_compatible": True,
                },
            ],
        }
    ]
    catalog = system_llm._build_model_catalog(  # noqa: SLF001
        runtime_targets=runtime_targets,
        trainable_models=[],
    )
    assert [item["name"] for item in catalog["inference_only_artifacts"]] == [
        "venom-adapter-self_learning_abc:latest"
    ]


def test_chat_adapter_catalog_uses_shared_files_with_academy_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_dir = tmp_path / "existing-models"
    adapter_dir = models_dir / "existing-adapter" / "adapter"
    adapter_dir.mkdir(parents=True)
    weights = adapter_dir / "adapter_model.safetensors"
    weights.write_bytes(b"existing adapter weights")
    (adapter_dir.parent / "metadata.json").write_text(
        '{"metadata_version":2,"base_model":"gemma4:12b",'
        '"created_at":"2026-12-13","source_flow":"self_learning"}',
        encoding="utf-8",
    )
    monkeypatch.setattr(system_llm.SETTINGS, "REPO_ROOT", str(tmp_path))
    monkeypatch.setattr(system_llm.SETTINGS, "ACADEMY_MODELS_DIR", models_dir.name)
    monkeypatch.setattr(system_llm.SETTINGS, "ENABLE_ACADEMY", False)

    catalog = system_llm._build_adapter_catalog(  # noqa: SLF001
        model_manager=None,
        runtime_targets=[
            {"runtime_id": "ollama", "models": [{"name": "gemma4:12b"}]},
            {"runtime_id": "vllm", "models": [{"name": "another-model"}]},
        ],
    )

    assert len(catalog["all_adapters"]) == 1
    adapter = catalog["all_adapters"][0]
    assert adapter["adapter_id"] == "existing-adapter"
    assert adapter["adapter_path"] == str(adapter_dir)
    assert adapter["base_model"] == "gemma4:12b"
    assert adapter["is_active"] is False
    assert adapter["compatible_runtimes"] == ["ollama"]
    assert catalog["by_runtime_model"] == {"ollama": {"gemma4:12b": [adapter]}}
    assert weights.read_bytes() == b"existing adapter weights"


def test_runtime_target_payload_contains_adapter_deploy_capability() -> None:
    active_runtime = SimpleNamespace(provider="vllm")
    payload = system_llm._runtime_target_payload(  # noqa: SLF001
        runtime_id="vllm",
        source_type="local-runtime",
        configured=True,
        available=True,
        status="online",
        reason=None,
        models=[],
        active_runtime=active_runtime,
    )
    assert payload["adapter_deploy_supported"] is True
    assert payload["adapter_deploy_mode"] == "vllm_exported_runtime_model"
    assert payload["supports_native_training"] is False
    assert payload["supports_adapter_import_safetensors"] is False
    assert payload["supports_adapter_import_gguf"] is False
    assert payload["supports_adapter_runtime_apply"] is True


def test_runtime_target_payload_contains_onnx_adapter_deploy_capability() -> None:
    active_runtime = SimpleNamespace(provider="onnx")
    payload = system_llm._runtime_target_payload(  # noqa: SLF001
        runtime_id="onnx",
        source_type="local-runtime",
        configured=True,
        available=True,
        status="online",
        reason=None,
        models=[],
        active_runtime=active_runtime,
    )
    assert payload["adapter_deploy_supported"] is True
    assert payload["adapter_deploy_mode"] == "onnx_merge_export_runtime_model"
    assert payload["supports_native_training"] is False
    assert payload["supports_adapter_import_safetensors"] is False
    assert payload["supports_adapter_import_gguf"] is False
    assert payload["supports_adapter_runtime_apply"] is True


@pytest.mark.parametrize(
    "enabled,configured,status,expected_reason",
    [
        (False, True, "running", None),
        (True, True, "running", None),
        (True, False, "disabled", "runtime_disabled_by_profile"),
        (True, True, "offline", "runtime_offline"),
    ],
)
def test_adapter_deployment_capability_depends_on_runtime_availability(
    monkeypatch, enabled, configured, status, expected_reason
):
    monkeypatch.setattr(system_llm.SETTINGS, "ENABLE_ACADEMY", enabled)
    payload = system_llm._runtime_target_payload(
        runtime_id="ollama",
        source_type="local-runtime",
        configured=configured,
        available=True,
        status=status,
        reason=None,
        models=[],
        active_runtime=SimpleNamespace(provider="ollama"),
    )
    assert payload["adapter_deploy_supported"] is (expected_reason is None)
    assert payload["adapter_deploy_reason"] == expected_reason
    assert payload["adapter_deploy_mode"] == "ollama_modelfile"
    assert payload["supports_adapter_runtime_apply"] is True


def test_apply_vllm_runtime_autofix_updates_invalid_config(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "runtime-vllm"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "config.json").write_text("{}", encoding="utf-8")
    (runtime_dir / "model.safetensors").write_text("x", encoding="utf-8")
    settings = SimpleNamespace(
        REPO_ROOT=str(tmp_path),
        VLLM_ENDPOINT="http://127.0.0.1:8000/v1",
        LLM_SERVICE_TYPE="local",
        ACTIVE_LLM_SERVER="vllm",
        LLM_MODEL_NAME="broken-model",
        HYBRID_LOCAL_MODEL="broken-model",
        LAST_MODEL_VLLM="broken-model",
        VLLM_MODEL_PATH="/tmp/missing",
        VLLM_SERVED_MODEL_NAME="broken-model",
        LLM_CONFIG_HASH=None,
    )
    local_models = [
        {
            "name": "good-model",
            "provider": "vllm",
            "path": str(runtime_dir),
            "chat_compatible": True,
        }
    ]
    active_runtime = SimpleNamespace(provider="vllm", model_name="broken-model")
    config = {
        "ACTIVE_LLM_SERVER": "vllm",
        "LLM_MODEL_NAME": "broken-model",
        "LAST_MODEL_VLLM": "good-model",
        "VLLM_MODEL_PATH": "/tmp/missing",
    }

    with (
        patch.object(system_llm, "SETTINGS", settings),
        patch.object(system_llm, "get_active_llm_runtime", return_value=active_runtime),
        patch.object(
            system_llm.config_manager,
            "get_runtime_snapshot",
            return_value={
                "config": config,
                "runtime_live": active_runtime,
                "active_server": "vllm",
                "active_model_id": "broken-model",
            },
        ),
        patch.object(system_llm.config_manager, "update_config") as update_cfg,
        patch.object(system_llm, "compute_llm_config_hash", return_value="cfg-healed"),
    ):
        result = system_llm._apply_vllm_runtime_autofix(local_models=local_models)  # noqa: SLF001

    assert result is not None
    assert result["healed"] is True
    assert result["selected_model"] == "good-model"
    update_cfg.assert_called_once()


@pytest.mark.asyncio
async def test_local_models_by_runtime_skips_non_runtime_vllm_entries(
    tmp_path: Path,
) -> None:
    valid_runtime_dir = _runtime_vllm_dir(tmp_path, "runtime-vllm")
    plain_dir = tmp_path / "plain-folder"
    plain_dir.mkdir(parents=True)

    settings = SimpleNamespace(REPO_ROOT=str(tmp_path))
    active_runtime = SimpleNamespace(provider="vllm", model_name="good-model")
    local_models = [
        _local_model_entry(
            name="good-model",
            provider="vllm",
            path=valid_runtime_dir,
            source="vllm",
        ),
        _local_model_entry(
            name="plain-folder",
            provider="vllm",
            path=plain_dir,
            source="models",
        ),
    ]

    with (
        patch.object(system_llm, "SETTINGS", settings),
        patch.object(system_llm, "get_active_llm_runtime", return_value=active_runtime),
        patch.object(
            system_llm,
            "multi_runtime_available_models",
            side_effect=lambda role="target", settings_obj=None: (
                ["google/gemma-4-E2B-it"]
                if role == "target"
                else ["google/gemma-4-E2B-it-assistant"]
            ),
        ),
    ):
        grouped, audit = await system_llm._local_models_by_runtime(  # noqa: SLF001
            model_manager=object(),
            local_models=local_models,
        )

    assert [model["name"] for model in grouped["vllm"]] == ["good-model"]
    assert any(
        item.get("name") == "plain-folder"
        and item.get("reason") == "not_runtime_loadable_for_vllm"
        for item in audit
    )


@pytest.mark.asyncio
async def test_local_models_by_runtime_reports_unknown_provider_issue(
    tmp_path: Path,
) -> None:
    weird_dir = tmp_path / "weird-model"
    weird_dir.mkdir(parents=True)
    settings = SimpleNamespace(REPO_ROOT=str(tmp_path))
    active_runtime = SimpleNamespace(provider="vllm", model_name="")
    local_models = [
        _local_model_entry(
            name="mystery-model",
            provider="custom-provider",
            path=weird_dir,
            source="custom-source",
        )
    ]

    with (
        patch.object(system_llm, "SETTINGS", settings),
        patch.object(system_llm, "get_active_llm_runtime", return_value=active_runtime),
        patch.object(
            system_llm,
            "multi_runtime_available_models",
            side_effect=lambda role="target", settings_obj=None: (
                ["google/gemma-4-E2B-it"]
                if role == "target"
                else ["google/gemma-4-E2B-it-assistant"]
            ),
        ),
    ):
        grouped, audit = await system_llm._local_models_by_runtime(  # noqa: SLF001
            model_manager=object(),
            local_models=local_models,
        )

    assert grouped["ollama"] == []
    assert grouped["vllm"] == []
    assert grouped["onnx"] == []
    gemma_ids = [m["id"] for m in grouped["multi_runtime"]]
    assert "google/gemma-4-E2B-it" in gemma_ids
    assert "google/gemma-4-E4B-it" not in gemma_ids
    assert audit == [
        {
            "name": "mystery-model",
            "path": str(weird_dir),
            "source": "custom-source",
            "reason": "provider_unknown",
        }
    ]


def test_multi_runtime_static_models_returns_target_models() -> None:
    with patch.object(
        system_llm,
        "multi_runtime_available_models",
        side_effect=lambda role="target", settings_obj=None: (
            ["google/gemma-4-E2B-it"]
            if role == "target"
            else ["google/gemma-4-E2B-it-assistant"]
        ),
    ):
        models = system_llm._multi_runtime_static_models(  # noqa: SLF001
            active_provider="multi_runtime",
            active_model="google/gemma-4-E2B-it",
        )
    ids = [m["id"] for m in models]
    assert ids == ["google/gemma-4-E2B-it"]
    assert len(models) == 1


def test_multi_runtime_static_models_active_flag() -> None:
    with patch.object(
        system_llm,
        "multi_runtime_available_models",
        side_effect=lambda role="target", settings_obj=None: (
            ["google/gemma-4-E2B-it"]
            if role == "target"
            else ["google/gemma-4-E2B-it-assistant"]
        ),
    ):
        models = system_llm._multi_runtime_static_models(  # noqa: SLF001
            active_provider="multi_runtime",
            active_model="google/gemma-4-E2B-it",
        )
    by_id = {m["id"]: m for m in models}
    assert by_id["google/gemma-4-E2B-it"]["active"] is True


def test_multi_runtime_static_models_inactive_when_different_provider() -> None:
    with patch.object(
        system_llm,
        "multi_runtime_available_models",
        side_effect=lambda role="target", settings_obj=None: (
            ["google/gemma-4-E2B-it"]
            if role == "target"
            else ["google/gemma-4-E2B-it-assistant"]
        ),
    ):
        models = system_llm._multi_runtime_static_models(  # noqa: SLF001
            active_provider="ollama",
            active_model="google/gemma-4-E2B-it",
        )
    assert all(not m["active"] for m in models)


def test_multi_runtime_static_models_capabilities() -> None:
    with patch.object(
        system_llm,
        "multi_runtime_available_models",
        side_effect=lambda role="target", settings_obj=None: (
            ["google/gemma-4-E2B-it"]
            if role == "target"
            else ["google/gemma-4-E2B-it-assistant"]
        ),
    ):
        models = system_llm._multi_runtime_static_models(  # noqa: SLF001
            active_provider="multi_runtime",
            active_model="",
        )
    for model in models:
        caps = model.get("capabilities") or []
        assert "text" in caps
        assert "audio" in caps
        assert "voice" in caps
        assert model["chat_compatible"] is True
        assert model["runtime_id"] == "multi_runtime"


@pytest.mark.asyncio
async def test_local_models_by_runtime_injects_multi_runtime_static_models() -> None:
    from unittest.mock import patch

    active_runtime = SimpleNamespace(
        provider="multi_runtime", model_name="google/gemma-4-E2B-it"
    )
    with (
        patch.object(system_llm, "get_active_llm_runtime", return_value=active_runtime),
        patch.object(
            system_llm,
            "multi_runtime_available_models",
            side_effect=lambda role="target", settings_obj=None: (
                ["google/gemma-4-E2B-it"]
                if role == "target"
                else ["google/gemma-4-E2B-it-assistant"]
            ),
        ),
    ):
        grouped, audit = await system_llm._local_models_by_runtime(  # noqa: SLF001
            model_manager=object(),
            local_models=[],
        )

    gemma_models = grouped["multi_runtime"]
    ids = [m["id"] for m in gemma_models]
    assert "google/gemma-4-E2B-it" in ids
    assert "google/gemma-4-E4B-it" not in ids
    assert audit == []


def test_multi_runtime_input_capabilities_present() -> None:
    with patch.object(
        system_llm,
        "multi_runtime_available_models",
        side_effect=lambda role="target", settings_obj=None: (
            ["google/gemma-4-E2B-it"]
            if role == "target"
            else ["google/gemma-4-E2B-it-assistant"]
        ),
    ):
        info = system_llm._multi_runtime_input_capabilities("multi_runtime")  # noqa: SLF001
    assert info["supports_text_input"] is True
    assert info["supports_audio_input"] is True
    assert info["supports_text_output"] is True
    assert info["supports_image_input"] is True
    assert "google/gemma-4-E2B-it" in info["supported_models"]
    assert info["supported_models"] == ["google/gemma-4-E2B-it"]
    assert info["assistant_models"] == ["google/gemma-4-E2B-it-assistant"]
    assert "log_path" in info
    assert "pid_path" in info


def test_multi_runtime_input_capabilities_empty_for_other_runtimes() -> None:
    for runtime in ("ollama", "vllm", "onnx", "openai"):
        result = system_llm._multi_runtime_input_capabilities(runtime)  # noqa: SLF001
        assert result == {}, f"Expected empty dict for runtime={runtime}"


def test_runtime_target_payload_includes_multi_runtime_capabilities() -> None:
    from unittest.mock import patch

    active_runtime = SimpleNamespace(
        provider="multi_runtime", model_name="google/gemma-4-E2B-it"
    )
    with (
        patch.object(
            system_llm,
            "SETTINGS",
            SimpleNamespace(
                GEMMA4_AUDIO_LOG_PATH="logs/gemma4_audio.log",
                GEMMA4_AUDIO_PID_PATH=".venom_runtime/gemma4_audio.pid",
            ),
        ),
        patch.object(
            system_llm,
            "multi_runtime_available_models",
            side_effect=lambda role="target", settings_obj=None: (
                ["google/gemma-4-E2B-it"]
                if role == "target"
                else ["google/gemma-4-E2B-it-assistant"]
            ),
        ),
    ):
        payload = system_llm._runtime_target_payload(  # noqa: SLF001
            runtime_id="multi_runtime",
            source_type="local-runtime",
            configured=True,
            available=True,
            status="online",
            reason=None,
            models=[],
            active_runtime=active_runtime,
        )

    assert payload["supports_text_input"] is True
    assert payload["supports_audio_input"] is True
    assert payload["supports_text_output"] is True
    assert payload["supports_image_input"] is True
    assert payload["supported_models"] == ["google/gemma-4-E2B-it"]
    assert payload["assistant_models"] == ["google/gemma-4-E2B-it-assistant"]
    assert payload["log_path"] == "logs/gemma4_audio.log"
    assert payload["pid_path"] == ".venom_runtime/gemma4_audio.pid"


def test_runtime_target_payload_no_gemma4_fields_for_other_runtimes() -> None:
    active_runtime = SimpleNamespace(provider="ollama", model_name="phi3:latest")
    payload = system_llm._runtime_target_payload(  # noqa: SLF001
        runtime_id="ollama",
        source_type="local-runtime",
        configured=True,
        available=True,
        status="online",
        reason=None,
        models=[],
        active_runtime=active_runtime,
    )
    assert "supports_text_input" not in payload
    assert "supports_audio_input" not in payload
    assert "supported_models" not in payload


def test_resolve_selected_model_for_switch_multi_runtime_prefers_request() -> None:
    request = SimpleNamespace(model="google/gemma-4-E2B-it", model_alias="")
    with patch.object(
        system_llm,
        "multi_runtime_available_models",
        side_effect=lambda role="target", settings_obj=None: (
            ["google/gemma-4-E2B-it"]
            if role == "target"
            else ["google/gemma-4-E2B-it-assistant"]
        ),
    ):
        selected, key = system_llm._resolve_selected_model_for_switch(  # noqa: SLF001
            request=request,
            server_name="multi_runtime",
            config={"LAST_MODEL_GEMMA4_AUDIO": "google/gemma-4-E2B-it"},
            models=[],
        )
    assert selected == "google/gemma-4-E2B-it"
    assert key == "LAST_MODEL_GEMMA4_AUDIO"


def test_resolve_selected_model_for_switch_multi_runtime_invalid_request() -> None:
    request = SimpleNamespace(model="google/gemma-4-unknown", model_alias="")
    with (
        patch.object(
            system_llm,
            "multi_runtime_available_models",
            side_effect=lambda role="target", settings_obj=None: (
                ["google/gemma-4-E2B-it"]
                if role == "target"
                else ["google/gemma-4-E2B-it-assistant"]
            ),
        ),
        pytest.raises(system_llm.HTTPException),
    ):  # noqa: PT011
        system_llm._resolve_selected_model_for_switch(  # noqa: SLF001
            request=request,
            server_name="multi_runtime",
            config={},
            models=[],
        )


@pytest.mark.parametrize("ready", [True, False])
def test_onnx_public_catalog_uses_same_worker_ids_as_activation(
    monkeypatch, tmp_path, ready
):
    import httpx

    from venom_core.config import SETTINGS
    from venom_core.core.llm_server_controller import LlmServerController

    for key, value in {
        "VENOM_RUNTIME_PROFILE": "full",
        "ONNX_LLM_ENABLED": True,
        "ONNX_LLM_ENDPOINT": "http://fixture:8068/v1",
        "LLM_SERVICE_TYPE": "onnx",
        "ACTIVE_LLM_SERVER": "onnx",
        "LLM_MODEL_NAME": "served-exact",
        "REPO_ROOT": str(tmp_path),
        "OPENAI_API_KEY": "",
        "GOOGLE_API_KEY": "",
        "URL_SCHEME_POLICY": "force_http",
    }.items():
        monkeypatch.setattr(SETTINGS, key, value)
    manager = SimpleNamespace(
        list_local_models=AsyncMock(
            return_value=[
                {
                    "name": "obsolete-native-model",
                    "provider": "onnx",
                    "source": "onnx",
                    "path": str(tmp_path / "obsolete-native-model"),
                }
            ]
        )
    )
    monkeypatch.setattr(system_llm.system_deps, "get_model_manager", lambda: manager)
    monkeypatch.setattr(
        system_llm.system_deps,
        "get_llm_controller",
        lambda: LlmServerController(SETTINGS),
    )
    monkeypatch.setattr(system_llm.system_deps, "get_service_monitor", lambda: None)
    monkeypatch.setattr(
        system_llm, "_load_trainable_model_catalog", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        system_llm,
        "_build_adapter_catalog",
        lambda **kwargs: {"all_adapters": [], "by_runtime": {}, "by_runtime_model": {}},
    )
    original = httpx.AsyncClient
    calls = []

    def handler(request):
        calls.append(request.url.path)
        assert request.url.host == "fixture"
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "engine": "onnx-gpu",
                    "device": "cuda" if ready else "cpu",
                },
            )
        assert request.url.path == "/v1/models"
        return httpx.Response(200, json={"data": [{"id": "served-exact"}]})

    monkeypatch.setattr(
        system_llm.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    response = _client().get("/api/v1/system/llm-runtime/options")
    assert response.status_code == 200, response.text
    payload = response.json()
    target = next(r for r in payload["runtimes"] if r["runtime_id"] == "onnx")
    assert target["status"] == ("online" if ready else "degraded")
    assert [m["name"] for m in target["models"]] == (["served-exact"] if ready else [])
    assert all(m["active"] for m in target["models"])
    assert [
        m["name"]
        for m in payload["model_catalog"]["all_models"]
        if m["runtime_id"] == "onnx"
    ] == (["served-exact"] if ready else [])
    assert calls == (["/health", "/v1/models"] if ready else ["/health"])


@pytest.mark.parametrize("provider", ["openai", "google"])
@pytest.mark.asyncio
async def test_disabled_cloud_target_never_probes_or_loads_catalog(
    provider, tmp_path, monkeypatch
):
    from venom_core.services import remote_provider_control as control

    monkeypatch.setattr(control, "_STATE", tmp_path / "provider-control.json")
    control.set_enabled(provider, False)
    monkeypatch.setattr(system_llm, "_check_openai_configured", lambda: True)
    monkeypatch.setattr(system_llm, "_check_google_configured", lambda: True)
    probe = AsyncMock(side_effect=AssertionError("disabled probe"))
    catalog = AsyncMock(side_effect=AssertionError("disabled catalog"))
    monkeypatch.setattr(system_llm, "_probe_cloud_provider", probe)
    monkeypatch.setattr(system_llm, "_catalog_for_cloud_provider", catalog)
    runtime = SimpleNamespace(provider=provider, model_name="fixture")
    target = await system_llm._cloud_runtime_target(
        provider=provider, active_runtime=runtime
    )
    assert target["enabled"] is False
    assert target["configured"] is True
    assert target["status"] == "disabled"
    assert target["models"] == []
    probe.assert_not_called()
    catalog.assert_not_called()


def test_core_adapter_routes_and_polish_chat_without_academy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from venom_core.api.routes import llm_simple, models_adapters
    from venom_core.services import adapter_runtime_service, llm_simple_service

    runtime = SimpleNamespace(
        provider="ollama",
        model_name="gemma3:latest",
        endpoint="http://127.0.0.1:11434/v1",
        config_hash="base-hash",
        service_type="local-runtime",
        host_local=None,
    )
    adapter_root = tmp_path / "models" / "existing-adapter"
    adapter_dir = adapter_root / "adapter"
    adapter_dir.mkdir(parents=True)
    artifact = adapter_dir / "Adapter-F16-LoRA.gguf"
    artifact.write_bytes(b"existing adapter weights")
    (adapter_root / "metadata.json").write_text(
        '{"metadata_version":2,"base_model":"gemma-3-4b-it",'
        '"created_at":"2026-12-13","source_flow":"self_learning"}',
        encoding="utf-8",
    )
    config = {"ACTIVE_LLM_SERVER": "ollama", "LLM_MODEL_NAME": "gemma3:latest"}
    config_manager = Mock()
    config_manager.get_config.side_effect = lambda **_: dict(config)

    def update_config(changes):
        config.update(changes)
        runtime.model_name = config["LLM_MODEL_NAME"]
        runtime.config_hash = config["LLM_CONFIG_HASH"]

    config_manager.update_config.side_effect = update_config
    manager = Mock()
    manager.get_active_adapter_info.return_value = None
    manager.list_local_models = AsyncMock(
        return_value=[
            {"name": "gemma3:latest", "provider": "ollama"},
            {"name": "unrelated:latest", "provider": "ollama"},
        ]
    )

    def activate(*, adapter_id, adapter_path):
        manager.get_active_adapter_info.return_value = {
            "adapter_id": adapter_id,
            "adapter_path": adapter_path,
        }
        return True

    def deactivate():
        manager.get_active_adapter_info.return_value = None
        return True

    manager.activate_adapter.side_effect = activate
    manager.deactivate_adapter.side_effect = deactivate
    manager.create_ollama_modelfile.return_value = "venom-adapter-existing-adapter"
    settings = models_adapters.SETTINGS.model_copy(
        update={
            "ENABLE_ACADEMY": False,
            "REPO_ROOT": str(tmp_path),
            "ACADEMY_MODELS_DIR": "models",
            "ACTIVE_LLM_SERVER": "ollama",
            "LLM_MODEL_NAME": "gemma3:latest",
        }
    )
    monkeypatch.setattr(models_adapters, "SETTINGS", settings)
    monkeypatch.setattr(models_adapters, "get_model_manager", lambda: manager)
    monkeypatch.setattr(adapter_runtime_service, "config_manager", config_manager)
    monkeypatch.setattr(
        adapter_runtime_service, "get_active_llm_runtime", lambda: runtime
    )
    monkeypatch.setattr(llm_simple_service, "get_active_llm_runtime", lambda: runtime)
    monkeypatch.setattr(
        adapter_runtime_service,
        "_ensure_ollama_adapter_gguf",
        Mock(return_value=artifact),
    )
    observed_models = []

    async def stream_polish_reply(*, payload, model_name, **_):
        assert any("co to jest Venom" in msg["content"] for msg in payload["messages"])
        observed_models.append(model_name)
        yield 'data: {"choices":[{"delta":{"content":"Venom to lokalna platforma AI."}}]}\n\n'
        yield "data: [DONE]\n\n"

    monkeypatch.setattr(
        llm_simple_service, "_stream_simple_chunks", stream_polish_reply
    )
    app = FastAPI()
    app.include_router(models_adapters.router)
    app.include_router(llm_simple.router)

    prefix = "/api/v1/models/adapters"
    request = {
        "adapter_id": "existing-adapter",
        "adapter_path": "/untrusted/client/path",
        "runtime_id": "ollama",
        "model_id": "gemma3:latest",
        "deploy_to_chat_runtime": True,
    }
    chat = "/api/v1/llm/simple/stream"
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/v1/academy/adapters").status_code == 404
        before = client.get(prefix).json()[0]
        assert before["adapter_path"] == str(adapter_dir)
        assert before["is_active"] is False
        for changes, reason in [
            ({"runtime_id": ""}, "ADAPTER_RUNTIME_REQUIRED"),
            ({"model_id": "unrelated:latest"}, "ADAPTER_BASE_MODEL_MISMATCH"),
        ]:
            response = client.post(prefix + "/activate", json=request | changes)
            assert response.status_code == 400
            assert response.json()["detail"]["reason_code"] == reason
        manager.activate_adapter.assert_not_called()
        assert (
            client.post(chat, json={"content": "co to jest Venom"}).status_code == 200
        )
        activation = client.post(prefix + "/activate", json=request)
        assert activation.status_code == 200, activation.text
        manager.activate_adapter.assert_called_once_with(
            adapter_id="existing-adapter", adapter_path=str(adapter_dir)
        )
        deployed = activation.json()
        assert deployed["deployed"]
        assert deployed["chat_model"] == "venom-adapter-existing-adapter"
        audit = client.get(
            prefix + "/audit",
            params={"runtime_id": "ollama", "model_id": "gemma3:latest"},
        ).json()["adapters"][0]
        assert audit["is_active"]
        assert audit["category"] == "compatible"
        assert audit["canonical_base_model"] == "gemma-3-4b-it"
        response = client.post(chat, json={"content": "co to jest Venom"})
        assert response.status_code == 200
        assert "Venom to lokalna platforma AI." in response.text
        deactivated = client.post(prefix + "/deactivate").json()
        assert deactivated["rolled_back"]
        assert client.get(prefix).json() == [before]
        assert (
            client.post(chat, json={"content": "co to jest Venom"}).status_code == 200
        )

    assert observed_models == [
        "gemma3:latest",
        "venom-adapter-existing-adapter",
        "gemma3:latest",
    ]
    assert artifact.read_bytes() == b"existing adapter weights"
    with TestClient(app, client=("192.0.2.1", 50000)) as client:
        denied = client.post(prefix + "/activate", json=request)
        assert denied.status_code == 403
        assert client.post(prefix + "/deactivate").status_code == 403
    manager.deactivate_adapter.assert_called_once()


@pytest.mark.parametrize("operation", ["activate", "deactivate"])
def test_adapter_manager_unavailable_is_documented(monkeypatch, operation):
    monkeypatch.setattr(models_adapters, "get_model_manager", lambda: None)
    app = FastAPI()
    app.include_router(models_adapters.router)
    path = f"/api/v1/models/adapters/{operation}"
    assert "503" in app.openapi()["paths"][path]["post"]["responses"]
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        payload = (
            {"adapter_id": "test", "adapter_path": "/test"}
            if operation == "activate"
            else None
        )
        response = client.post(path, json=payload)
    assert response.status_code == 503


@pytest.mark.parametrize(
    ("error", "status", "reason", "message"),
    [
        (ValueError("Invalid adapter"), 400, None, "Invalid adapter"),
        (ValueError(": Invalid adapter"), 400, None, ": Invalid adapter"),
        (
            ValueError("BAD-CODE: Invalid adapter"),
            400,
            None,
            "BAD-CODE: Invalid adapter",
        ),
        (FileNotFoundError(), 404, None, ADAPTER_NOT_FOUND_DETAIL),
        (
            FileNotFoundError("Weights missing"),
            500,
            "ADAPTER_RUNTIME_DEPLOY_ARTIFACT_MISSING",
            "Weights missing",
        ),
        (
            RuntimeError("Adapter failed"),
            500,
            "ADAPTER_ACTIVATION_FAILED",
            "Adapter failed",
        ),
        (
            RuntimeError("BAD-CODE: Adapter failed"),
            500,
            "ADAPTER_ACTIVATION_FAILED",
            "BAD-CODE: Adapter failed",
        ),
        (
            RuntimeError("ADAPTER_RUNTIME_SERVICE_UNAVAILABLE: Engine stopped"),
            503,
            "ADAPTER_RUNTIME_SERVICE_UNAVAILABLE",
            "Engine stopped",
        ),
        (
            HTTPException(409, "Adapter already active"),
            409,
            None,
            "Adapter already active",
        ),
        (
            OSError("Disk unavailable"),
            500,
            "ADAPTER_ACTIVATION_FAILED",
            "Failed to activate adapter: Disk unavailable",
        ),
    ],
)
def test_adapter_activation_preserves_http_error_contract(
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status: int,
    reason: str | None,
    message: str,
) -> None:
    monkeypatch.setattr(
        models_adapters, "get_model_manager", Mock(return_value=object())
    )
    monkeypatch.setattr(
        models_adapters.adapter_audit_service,
        "validate_adapter_runtime_compatibility",
        AsyncMock(),
    )
    monkeypatch.setattr(
        models_adapters.adapter_management_service,
        "activate_adapter",
        Mock(side_effect=error),
    )
    app = FastAPI()
    app.include_router(models_adapters.router)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = client.post(
            "/api/v1/models/adapters/activate",
            json={
                "adapter_id": "polish-adapter",
                "adapter_path": "/client-supplied/adapter",
                "runtime_id": "ollama",
                "deploy_to_chat_runtime": False,
            },
        )

    assert response.status_code == status, response.text
    expected = (
        message
        if reason is None
        else {
            "error": reason,
            "reason_code": reason,
            "message": message,
            "adapter_id": "polish-adapter",
            "requested_runtime_id": "ollama",
        }
    )
    assert response.json() == {"detail": expected}
