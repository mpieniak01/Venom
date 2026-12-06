"""Tests for config_manager service."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from venom_core.services.config_manager import (
    VALID_THEME_IDS,
    ConfigManager,
    ConfigUpdateRequest,
)


@pytest.fixture
def config_manager(tmp_path: Path) -> ConfigManager:
    manager = ConfigManager()
    manager.project_root = tmp_path
    manager.env_file = tmp_path / ".env"
    manager.env_history_dir = tmp_path / "config" / "env-history"
    manager.env_history_dir.mkdir(parents=True, exist_ok=True)
    return manager


def test_get_config_masks_secrets(config_manager: ConfigManager):
    config_manager.env_file.write_text(
        "OPENAI_API_KEY=secret1234\nLLM_MODEL_NAME=model\n", encoding="utf-8"
    )

    masked = config_manager.get_config(mask_secrets=True)
    assert masked["OPENAI_API_KEY"] == "secr**1234"
    assert masked["LLM_MODEL_NAME"] == "model"

    unmasked = config_manager.get_config(mask_secrets=False)
    assert unmasked["OPENAI_API_KEY"] == "secret1234"


def test_get_effective_config_with_sources_uses_defaults(config_manager: ConfigManager):
    config_manager.env_file.write_text("AI_MODE=HYBRID\n", encoding="utf-8")

    config, sources = config_manager.get_effective_config_with_sources(
        mask_secrets=False
    )

    assert config["AI_MODE"] == "HYBRID"
    assert sources["AI_MODE"] == "env"
    assert config["ENABLE_ACADEMY"] in {"true", "false"}
    assert sources["ENABLE_ACADEMY"] == "default"
    assert config["UI_THEME_DEFAULT"] in VALID_THEME_IDS
    assert sources["UI_THEME_DEFAULT"] == "default"


def test_get_runtime_snapshot_merges_live_runtime_and_persisted_config(
    config_manager: ConfigManager,
):
    config_manager.env_file.write_text(
        "LLM_MODEL_NAME=persisted-model\nACTIVE_LLM_SERVER=vllm\n",
        encoding="utf-8",
    )

    runtime = SimpleNamespace(
        provider="vllm",
        model_name="live-model",
        endpoint="http://localhost:8001/v1",
        runtime_id="vllm@http://localhost:8001/v1",
        config_hash="abc123",
        to_payload=lambda: {
            "provider": "vllm",
            "model": "live-model",
            "endpoint": "http://localhost:8001/v1",
            "runtime_id": "vllm@http://localhost:8001/v1",
            "config_hash": "abc123",
        },
    )

    with patch(
        "venom_core.services.llm_runtime_selection.get_active_llm_runtime",
        return_value=runtime,
    ):
        snapshot = config_manager.get_runtime_snapshot(mask_secrets=False)

    assert snapshot["active_model_id"] == "live-model"
    assert snapshot["active_server"] == "vllm"
    assert snapshot["runtime"]["provider"] == "vllm"
    assert snapshot["config"]["LLM_MODEL_NAME"] == "persisted-model"
    assert snapshot["config"]["ACTIVE_LLM_SERVER"] == "vllm"


def test_get_runtime_snapshot_respects_secret_masking(config_manager: ConfigManager):
    config_manager.env_file.write_text(
        "OPENAI_API_KEY=super-secret-key\nLLM_MODEL_NAME=persisted-model\n",
        encoding="utf-8",
    )
    runtime = SimpleNamespace(
        provider="vllm",
        model_name="live-model",
        endpoint="http://localhost:8001/v1",
        runtime_id="vllm@http://localhost:8001/v1",
        config_hash="abc123",
        to_payload=lambda: {"provider": "vllm", "model": "live-model"},
    )
    with patch(
        "venom_core.services.llm_runtime_selection.get_active_llm_runtime",
        return_value=runtime,
    ):
        snapshot = config_manager.get_runtime_snapshot(mask_secrets=True)
    assert snapshot["config"]["OPENAI_API_KEY"].startswith("supe**")


def test_get_config_reflects_env_file_updates(config_manager: ConfigManager):
    config_manager.env_file.write_text("LLM_MODEL_NAME=old-model\n", encoding="utf-8")
    assert (
        config_manager.get_config(mask_secrets=False)["LLM_MODEL_NAME"] == "old-model"
    )

    config_manager.env_file.write_text(
        "LLM_MODEL_NAME=new-model-updated\n", encoding="utf-8"
    )
    assert (
        config_manager.get_config(mask_secrets=False)["LLM_MODEL_NAME"]
        == "new-model-updated"
    )


def test_update_config_writes_and_backs_up(config_manager: ConfigManager):
    config_manager.env_file.write_text(
        "# header\nLLM_MODEL_NAME=old\n", encoding="utf-8"
    )

    result = config_manager.update_config(
        {"LLM_MODEL_NAME": "new", "ENABLE_HIVE": "true"}
    )

    assert result["success"] is True
    assert "LLM_MODEL_NAME" in result["changed_keys"]
    env_contents = config_manager.env_file.read_text(encoding="utf-8")
    assert env_contents.count("LLM_MODEL_NAME=new") == 1
    assert any(config_manager.env_history_dir.iterdir())


def test_update_config_rejects_invalid_key(config_manager: ConfigManager):
    result = config_manager.update_config({"NOT_ALLOWED": "x"})
    assert result["success"] is False
    assert "Błąd walidacji" in result["message"]


def test_config_update_request_validates_ranges():
    with pytest.raises(ValueError) as exc:
        ConfigUpdateRequest(
            updates={
                "REDIS_PORT": "70000",
                "SHADOW_CONFIDENCE_THRESHOLD": "2.0",
                "ENABLE_HIVE": "maybe",
                "REDIS_DB": "-1",
                "AI_MODE": "WRONG",
                "LLM_SERVICE_TYPE": "bad",
            }
        )

    message = str(exc.value)
    assert "REDIS_PORT" in message
    assert "SHADOW_CONFIDENCE_THRESHOLD" in message
    assert "ENABLE_HIVE" in message
    assert "REDIS_DB" in message
    assert "AI_MODE" in message
    assert "LLM_SERVICE_TYPE" in message


def test_config_update_request_rejects_non_dict_updates():
    with pytest.raises(ValueError) as exc:
        ConfigUpdateRequest(updates=["bad", "payload"])  # type: ignore[arg-type]

    assert "musi być mapą klucz->wartość" in str(exc.value)


def test_config_update_request_validates_theme_id():
    with pytest.raises(ValueError) as exc:
        ConfigUpdateRequest(updates={"UI_THEME_DEFAULT": "custom-theme"})

    assert "UI_THEME_DEFAULT" in str(exc.value)


def test_config_update_request_rejects_theme_with_wrong_case():
    with pytest.raises(ValueError) as exc:
        ConfigUpdateRequest(updates={"UI_THEME_DEFAULT": "Venom-Dark"})

    assert "UI_THEME_DEFAULT" in str(exc.value)


def test_config_update_request_rejects_invalid_gemma4_audio_enabled_value():
    with pytest.raises(ValueError) as exc:
        ConfigUpdateRequest(updates={"GEMMA4_AUDIO_ENABLED": "enabled"})

    assert "GEMMA4_AUDIO_ENABLED" in str(exc.value)


def test_update_config_accepts_supported_theme(config_manager: ConfigManager):
    config_manager.env_file.write_text("AI_MODE=LOCAL\n", encoding="utf-8")

    result = config_manager.update_config({"UI_THEME_DEFAULT": "venom-light"})

    assert result["success"] is True
    assert "UI_THEME_DEFAULT" in result["changed_keys"]
    env_contents = config_manager.env_file.read_text(encoding="utf-8")
    assert "UI_THEME_DEFAULT=venom-light" in env_contents


def test_update_config_normalizes_legacy_theme_alias(config_manager: ConfigManager):
    config_manager.env_file.write_text("AI_MODE=LOCAL\n", encoding="utf-8")

    result = config_manager.update_config({"UI_THEME_DEFAULT": "venom-light-dev"})

    assert result["success"] is True
    env_contents = config_manager.env_file.read_text(encoding="utf-8")
    assert "UI_THEME_DEFAULT=venom-light" in env_contents
    assert "venom-light-dev" not in env_contents


def test_cleanup_old_backups_removes_excess(config_manager: ConfigManager):
    for idx in range(3):
        (config_manager.env_history_dir / f".env-20250101-00000{idx}").write_text(
            "LLM_MODEL_NAME=backup\n", encoding="utf-8"
        )

    config_manager._cleanup_old_backups(max_keep=1)
    remaining = list(config_manager.env_history_dir.glob(".env-*"))
    assert len(remaining) == 1


def test_restore_backup_replaces_env(config_manager: ConfigManager):
    config_manager.env_file.write_text("LLM_MODEL_NAME=current\n", encoding="utf-8")
    backup_file = config_manager.env_history_dir / ".env-20250101-000000"
    backup_file.write_text("LLM_MODEL_NAME=restored\n", encoding="utf-8")

    result = config_manager.restore_backup(".env-20250101-000000")

    assert result["success"] is True
    assert "restart_required" in result
    restored = config_manager.env_file.read_text(encoding="utf-8").strip()
    assert restored == "LLM_MODEL_NAME=restored"


def test_restore_backup_rejects_invalid_name(config_manager: ConfigManager):
    result = config_manager.restore_backup("../.env")
    assert result["success"] is False
    assert "Nieprawidłowa nazwa" in result["message"]


def test_get_backup_list_returns_metadata(config_manager: ConfigManager):
    for idx in range(2):
        (config_manager.env_history_dir / f".env-20250101-00000{idx}").write_text(
            "LLM_MODEL_NAME=backup\n", encoding="utf-8"
        )

    backups = config_manager.get_backup_list(limit=5)
    assert len(backups) == 2
    assert backups[0]["filename"].startswith(".env-")


def test_personality_profile_uses_validated_operator_configuration(config_manager):
    config_manager.env_file.write_text("AI_MODE=LOCAL\n", encoding="utf-8")
    updates = {
        "AGENT_PERSONALITY_STYLE": "professional",
        "AGENT_PERSONALITY_LANGUAGE": "de",
    }
    result = config_manager.update_config(updates)
    assert result["success"]
    assert result["restart_required"] == ["backend"]
    assert all(
        config_manager.get_config()[key] == value for key, value in updates.items()
    )
    assert not config_manager.update_config({"AGENT_PERSONALITY_STYLE": "invalid"})[
        "success"
    ]


def test_personality_runtime_api_persists_profile_and_exposes_restart(
    config_manager, monkeypatch
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from venom_core.api.routes import system_config
    from venom_core.config import Settings
    from venom_core.services import agent_personality

    config_manager.env_file.write_text("AI_MODE=LOCAL\n", encoding="utf-8")
    monkeypatch.setattr(system_config, "config_manager", config_manager)
    app = FastAPI()
    app.include_router(system_config.router)
    path = "/api/v1/config/runtime"
    style = "AGENT_PERSONALITY_STYLE"
    updates = {"updates": {style: "professional"}}

    with TestClient(app, client=("192.0.2.9", 50000)) as remote:
        assert remote.post(path, json=updates).status_code == 403
    with TestClient(app, client=("127.0.0.1", 50000)) as editor:
        assert editor.get(path).json()["config"][style] == "off"
        saved = editor.post(path, json=updates)
        assert saved.status_code == 200
        assert saved.json()["status"] == "success"
        assert saved.json()["updated_keys"] == [style]
        assert saved.json()["restart_required"] == ["backend"]
        rejected = editor.post(path, json={"updates": {style: "invalid"}})
        assert rejected.json()["status"] == "error"
        assert rejected.json()["restart_required"] == []
        assert editor.get(path).json()["config"][style] == "professional"

    loaded = Settings(_env_file=config_manager.env_file)
    monkeypatch.setattr(agent_personality, "SETTINGS", loaded)
    assert agent_personality.current_personality().greeting("Dzień dobry!") == (
        "Dzień dobry. W czym mogę pomóc?"
    )


def test_public_config_read_waits_for_preference_writer(config_manager):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError
    from threading import Event

    key = "AGENT_PERSONALITY_REPLY_FORMAT"
    config_manager.env_file.write_text(f"{key}=default\n", encoding="utf-8")
    started = Event()

    def read():
        started.set()
        return config_manager.get_config()[key]

    with ThreadPoolExecutor() as pool:
        with config_manager.update_lock:
            reader = pool.submit(read)
            assert started.wait(5)
            with pytest.raises(TimeoutError):
                reader.result(timeout=0.1)
            assert config_manager.update_config({key: "bullets"})["success"]
        assert reader.result(timeout=5) == "bullets"
