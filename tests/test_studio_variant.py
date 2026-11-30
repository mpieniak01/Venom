"""Application selection must not create another data/queue namespace."""

from pathlib import Path

import pytest

from scripts.dev.stack_profile import public_plan, resolve


def settings(tmp_path: Path, variant: str, role: str = "dev"):
    (tmp_path / ".env.dev").write_text("ENVIRONMENT_ROLE=dev\n")
    (tmp_path / ".env.preprod").write_text("ENVIRONMENT_ROLE=preprod\n")
    return resolve(tmp_path, {"ENVIRONMENT": role, "VENOM_VARIANT": variant})


@pytest.mark.parametrize("role", ["dev", "preprod"])
def test_application_variant_shares_existing_environment_storage(tmp_path, role):
    full = settings(tmp_path, "venom", role)
    studio = settings(tmp_path, "studio", role)
    for key in [
        "MEMORY_ROOT",
        "STATE_FILE_PATH",
        "VENOM_RUNTIME_STATE_ROOT",
        "DB_SCHEMA",
        "CACHE_NAMESPACE",
        "QUEUE_NAMESPACE",
        "STORAGE_PREFIX",
        "PID_FILE",
        "WEB_PID_FILE",
    ]:
        assert studio[key] == full[key], key
    assert studio["WEB_DIR"] == str(tmp_path / "web-studio")
    assert studio["API_APP"] == "venom_core.studio_main:app"
    assert studio["VENOM_UI_READY_PATH"] == "/chat2"
    assert full["API_APP"] == "venom_core.main:app"
    assert full["NEXT_PUBLIC_FEATURE_CHAT2"] == "false"
    assert full["WEB_DIR"] == str(tmp_path / "web-next")
    assert public_plan(studio)["VENOM_VARIANT"] == "studio"
    assert studio["OLLAMA_NUM_PARALLEL"] == full["OLLAMA_NUM_PARALLEL"] == "1"
    assert studio["OLLAMA_CONTEXT_LENGTH"] == "4096"
    assert studio["OLLAMA_MAX_LOADED_MODELS"] == "1"
    assert "OLLAMA_CONTEXT_LENGTH" not in full


@pytest.mark.parametrize(
    ("endpoint", "expected"),
    [
        ("", "http://127.0.0.1:18800/api/v1/system/services"),
        (
            "http://localhost:8000/api/v1/system/services",
            "http://127.0.0.1:18800/api/v1/system/services",
        ),
        (
            "http://localhost:17700/api/v1/system/services",
            "http://localhost:17700/api/v1/system/services",
        ),
    ],
)
def test_services_endpoint_follows_full_listener(tmp_path, endpoint, expected):
    (tmp_path / ".env.dev").write_text(f"SYSTEM_SERVICES_ENDPOINT={endpoint}\n")
    values = resolve(tmp_path, {"VENOM_VARIANT": "venom", "PORT": "18800"})
    assert values["SYSTEM_SERVICES_ENDPOINT"] == expected


@pytest.mark.parametrize(
    ("host", "loopback"),
    [("0.0.0.0", "127.0.0.1"), ("::", "[::1]")],
)
def test_services_endpoint_uses_loopback_with_lan_display(tmp_path, host, loopback):
    (tmp_path / ".env.dev").touch()
    values = resolve(
        tmp_path,
        {
            "VENOM_VARIANT": "venom",
            "PORT": "18800",
            "HOST": host,
            "HOST_DISPLAY": "192.0.2.5",
        },
    )
    assert values["API_PROXY_TARGET"] == "http://192.0.2.5:18800"
    assert values["SYSTEM_SERVICES_ENDPOINT"] == (
        f"http://{loopback}:18800/api/v1/system/services"
    )


def test_studio_standalone_uses_the_public_build_configuration(tmp_path):
    (tmp_path / ".env.dev").write_text("ENABLE_AUDIO_INTERFACE=true\n")
    config = {
        "VENOM_VARIANT": "studio",
        "PORT": "18800",
        "WEB_APP_VERSION": "1.10.0",
    }
    build = resolve(tmp_path, config)
    start = resolve(tmp_path, {**config, "START_WEB_MODE": "standalone"})
    assert build["START_WEB_MODE"] == "turbo"
    assert public_plan(start)["START_WEB_MODE"] == "standalone"
    for key, value in {
        "NEXT_PUBLIC_APP_VERSION": "1.10.0",
        "NEXT_PUBLIC_ENABLE_AUDIO_INTERFACE": "true",
        "NEXT_PUBLIC_AUDIO_WS_BASE": "ws://127.0.0.1:18800",
        "NEXT_PUBLIC_FEATURE_CHAT2": "true",
    }.items():
        assert build[key] == start[key] == value


@pytest.mark.parametrize("variant,role", [("venom", "dev"), ("studio", "preprod")])
def test_standalone_stack_start_requires_studio_dev(tmp_path, variant, role):
    settings(tmp_path, variant, role)
    with pytest.raises(ValueError, match="requires Studio dev"):
        resolve(
            tmp_path,
            {
                "VENOM_VARIANT": variant,
                "ENVIRONMENT": role,
                "START_WEB_MODE": "standalone",
            },
        )


def test_studio_respects_explicit_ollama_overrides(tmp_path):
    (tmp_path / ".env.dev").write_text(
        "ENVIRONMENT_ROLE=dev\nOLLAMA_CONTEXT_LENGTH=8192\nOLLAMA_NUM_PARALLEL=0\n"
    )
    studio = resolve(tmp_path, {"VENOM_VARIANT": "studio", "OLLAMA_NUM_PARALLEL": "2"})
    assert studio["OLLAMA_CONTEXT_LENGTH"] == "8192"
    assert studio["OLLAMA_NUM_PARALLEL"] == "2"


def test_invalid_application_variant_rejected(tmp_path):
    with pytest.raises(ValueError, match="VENOM_VARIANT"):
        settings(tmp_path, "other")


def test_studio_preserves_environment_separation(tmp_path):
    dev, preprod = settings(tmp_path, "studio"), settings(tmp_path, "studio", "preprod")
    for key in [
        "MEMORY_ROOT",
        "STATE_FILE_PATH",
        "DB_SCHEMA",
        "CACHE_NAMESPACE",
        "QUEUE_NAMESPACE",
        "PID_FILE",
        "WEB_PID_FILE",
    ]:
        assert dev[key] != preprod[key], key


@pytest.mark.parametrize("action", ["start", "stop"])
@pytest.mark.parametrize("source", ["file", "process", "default"])
@pytest.mark.parametrize("keep_ollama", [False, True])
def test_effective_variant_always_controls_engine_snapshot(
    tmp_path, monkeypatch, action, source, keep_ollama
):
    """File-only Studio selection must use the same engine guards as process overrides."""
    import sys
    from contextlib import nullcontext

    from scripts.dev import runtime_teardown as rt
    from scripts.dev import stack_profile as sp
    from scripts.dev import startup_rollback as rollback

    (tmp_path / ".env.dev").write_text(
        "ENVIRONMENT_ROLE=dev\n"
        + ("" if source == "default" else "VENOM_VARIANT=studio\n")
    )
    monkeypatch.chdir(Path.cwd())
    monkeypatch.setattr(sp, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["stack_profile", action])
    monkeypatch.setattr(sp, "preflight", lambda *_: None)
    monkeypatch.setattr(sp, "startup_lock", lambda *_: nullcontext())
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env.dev"))
    monkeypatch.setenv("ENVIRONMENT", "dev")
    monkeypatch.delenv("VENOM_VARIANT", raising=False)
    if source == "process":
        monkeypatch.setenv("VENOM_VARIANT", "venom")
    expected = "studio" if source == "file" else "venom"
    monkeypatch.setenv("VENOM_KEEP_OLLAMA", "1" if keep_ollama else "0")
    shared = rt.EngineOwner("ollama", 123, {}, ("systemctl", "stop", "ollama.service"))
    engines = [shared] if keep_ollama else []
    peers, snapshots, starts, stops = [], [], [], []
    monkeypatch.setattr(
        sp,
        "check_variant_peers",
        lambda root, values: peers.append(values["VENOM_VARIANT"]),
    )
    monkeypatch.setattr(
        rt,
        "engine_owners",
        lambda root, values: snapshots.append(values["VENOM_VARIANT"]) or engines,
    )
    monkeypatch.setattr(sp, "stop", lambda *_: stops.append("application"))
    monkeypatch.setattr(rt, "stop_engines", lambda owners: stops.append(owners))
    monkeypatch.setattr(
        rollback,
        "run_start_stack",
        lambda root, values, engines: starts.append((values, engines)),
    )
    sp.main()
    assert peers == [expected]
    assert snapshots
    assert set(snapshots) == {expected}
    if action == "start":
        assert starts[0][1] == engines  # Rollback must preserve existing Ollama.
        assert starts[0][0].get("API_APP", "venom_core.main:app") == (
            "venom_core.studio_main:app"
            if expected == "studio"
            else "venom_core.main:app"
        )
    else:
        assert stops == ["application", []]


@pytest.mark.parametrize("runtime", ["ollama", "none", "vllm"])
def test_shared_ollama_blocks_start_of_a_second_local_engine(
    tmp_path, monkeypatch, runtime
):
    from scripts.dev import runtime_teardown as rt
    from scripts.dev import stack_profile as sp

    shared = rt.EngineOwner("ollama", 123, {}, ("systemctl", "stop", "ollama.service"))
    monkeypatch.setattr(rt, "engine_owners", lambda *_: [shared])
    values = {
        "ENVIRONMENT": "dev",
        "VENOM_KEEP_OLLAMA": "1",
        "VENOM_STARTED_LOCAL_RUNTIME": runtime,
    }
    if runtime == "vllm":
        with pytest.raises(ValueError, match="different local engine"):
            sp.check_kept_ollama_compatibility(tmp_path, values)
    else:
        sp.check_kept_ollama_compatibility(tmp_path, values)
