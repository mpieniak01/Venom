import asyncio

import pytest

from tests.helpers.url_fixtures import (
    LOCALHOST_8000,
    LOCALHOST_8001,
    LOCALHOST_8001_V1,
    LOCALHOST_11434,
    http_url,
)
from venom_core.services import llm_runtime_selection
from venom_core.utils import llm_runtime


class DummySettings:
    def __init__(
        self,
        service_type="local",
        mode="LOCAL",
        model_name="model-x",
        endpoint=LOCALHOST_8000,
        azure_endpoint=None,
        active_server="",
        gemma4_endpoint="http://localhost:8014/v1",
        vllm_endpoint=LOCALHOST_8001_V1,
        onnx_endpoint="",
    ):
        self.LLM_SERVICE_TYPE = service_type
        self.AI_MODE = mode
        self.LLM_MODEL_NAME = model_name
        self.LLM_LOCAL_ENDPOINT = endpoint
        self.AZURE_OPENAI_ENDPOINT = azure_endpoint
        self.ACTIVE_LLM_SERVER = active_server
        self.GEMMA4_AUDIO_ENDPOINT = gemma4_endpoint
        self.VLLM_ENDPOINT = vllm_endpoint
        self.ONNX_LLM_ENDPOINT = onnx_endpoint


def test_infer_local_provider_variants():
    assert llm_runtime.infer_local_provider("") == "local"
    assert llm_runtime.infer_local_provider(LOCALHOST_11434) == "ollama"
    assert llm_runtime.infer_local_provider(http_url("vllm.local")) == "vllm"
    assert (
        llm_runtime.infer_local_provider("http://gemma4.local:8014/v1")
        == "multi_runtime"
    )
    assert llm_runtime.infer_local_provider(http_url("onnx.local")) == "onnx"
    assert llm_runtime.infer_local_provider(http_url("lmstudio.local")) == "lmstudio"
    assert llm_runtime.infer_local_provider(LOCALHOST_8001) == "vllm"
    assert llm_runtime.infer_local_provider(http_url("custom.local")) == "local"


def test_runtime_hash_and_id_are_stable():
    hash_1 = llm_runtime.compute_llm_config_hash(
        "OpenAI", "HTTPS://API.EXAMPLE/V1", "Model-X"
    )
    hash_2 = llm_runtime.compute_llm_config_hash(
        "openai", "https://api.example/v1", "model-x"
    )
    assert hash_1 == hash_2
    assert len(hash_1) == 12

    assert (
        llm_runtime.compute_runtime_id("openai", "https://api.example/v1")
        == "openai@https://api.example/v1"
    )
    assert llm_runtime.compute_runtime_id(None, None) == "local@local"


def test_runtime_overrides_use_openrouter_then_vast_then_configured(monkeypatch):
    from unittest.mock import Mock

    from venom_core.services import openrouter_runtime, vast_chat_runtime

    settings = DummySettings(endpoint=LOCALHOST_11434, active_server="ollama")
    monkeypatch.setattr(llm_runtime_selection, "SETTINGS", settings)
    configured = llm_runtime.get_configured_llm_runtime(settings)
    openrouter = llm_runtime.LLMRuntimeInfo(
        provider="openrouter",
        model_name="paid",
        endpoint=None,
        service_type="openrouter",
        mode="CLOUD",
    )
    vast = llm_runtime.LLMRuntimeInfo(
        provider="vast_ollama",
        model_name="remote",
        endpoint=None,
        service_type="local",
        mode="LOCAL",
        host_local=False,
    )
    openrouter_override = Mock(return_value=openrouter)
    vast_override = Mock(return_value=vast)
    monkeypatch.setattr(openrouter_runtime, "runtime_override", openrouter_override)
    monkeypatch.setattr(vast_chat_runtime, "runtime_override", vast_override)

    assert llm_runtime_selection.get_active_llm_runtime() is openrouter
    vast_override.assert_not_called()
    openrouter_override.return_value = None
    assert llm_runtime_selection.get_active_llm_runtime(settings) is vast
    assert llm_runtime_selection.get_startup_local_server() == "none"
    openrouter_override.reset_mock()
    vast_override.reset_mock()
    explicit_settings = DummySettings(endpoint=LOCALHOST_11434, active_server="ollama")
    assert llm_runtime_selection.get_active_llm_runtime(explicit_settings) == configured
    openrouter_override.assert_not_called()
    vast_override.assert_not_called()
    vast_override.return_value = None
    assert llm_runtime_selection.get_active_llm_runtime() == configured


def test_get_active_llm_runtime_variants():
    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(service_type="openai", endpoint=None)
    )
    assert runtime.provider == "openai"
    assert runtime.endpoint.endswith("/v1")

    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(service_type="google", endpoint=None)
    )
    assert runtime.provider == "google-gemini"

    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(
            service_type="azure", endpoint=None, azure_endpoint="https://azure.example"
        )
    )
    assert runtime.provider == "azure-openai"
    assert runtime.endpoint == "https://azure.example"

    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(service_type="local", endpoint=LOCALHOST_11434)
    )
    assert runtime.provider == "ollama"

    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(
            service_type="local",
            endpoint="http://localhost:8014/v1",
            active_server="ollama",
        )
    )
    assert runtime.provider == "ollama"
    assert runtime.endpoint.endswith("/v1")

    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(
            service_type="local",
            endpoint=LOCALHOST_11434,
            active_server="gemma4_audio",
        )
    )
    assert runtime.provider == "multi_runtime"
    assert runtime.endpoint == "http://localhost:8014/v1"

    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(
            service_type="local",
            endpoint="localhost:8001/v1",
            active_server=" vLlM ",
        )
    )
    assert runtime.provider == "vllm"
    assert runtime.endpoint == "http://localhost:8001/v1"

    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(
            service_type="local",
            endpoint="http://localhost:8014/v1",
            active_server="ollama",
        )
    )
    assert runtime.provider == "ollama"
    assert runtime.endpoint == "http://localhost:11434/v1"

    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(
            service_type="local",
            endpoint="http://localhost:11434/v1",
            active_server="onnx",
        )
    )
    assert runtime.provider == "onnx"
    assert runtime.endpoint is None

    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(service_type="onnx", endpoint=None)
    )
    assert runtime.provider == "onnx"
    assert runtime.endpoint is None


def test_format_runtime_label_and_health_url():
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="vllm",
        model_name="foo/bar",
        endpoint=LOCALHOST_8001_V1,
        service_type="local",
        mode="LOCAL",
    )
    label = llm_runtime.format_runtime_label(runtime)
    assert "bar" in label
    assert "localhost:8001" in label

    assert llm_runtime._build_health_url(runtime).endswith("/v1/models")
    assert (
        llm_runtime._build_health_url(
            llm_runtime.LLMRuntimeInfo(
                provider="vllm",
                model_name="x",
                endpoint="http://localhost:8001/models",
                service_type="local",
                mode="LOCAL",
            )
        )
        == "http://localhost:8001/models"
    )
    assert (
        llm_runtime._build_health_url(
            llm_runtime.LLMRuntimeInfo(
                provider="vllm",
                model_name="x",
                endpoint="http://localhost:8001/v1/",
                service_type="local",
                mode="LOCAL",
            )
        )
        == "http://localhost:8001/v1/models"
    )
    assert llm_runtime._build_health_url(
        llm_runtime.LLMRuntimeInfo(
            provider="ollama",
            model_name="x",
            endpoint=LOCALHOST_11434,
            service_type="local",
            mode="LOCAL",
        )
    ).endswith("/api/tags")
    assert (
        llm_runtime._build_health_url(
            llm_runtime.LLMRuntimeInfo(
                provider="onnx",
                model_name="x",
                endpoint=None,
                service_type="onnx",
                mode="LOCAL",
            )
        )
        is None
    )
    assert (
        llm_runtime._build_health_url(
            llm_runtime.LLMRuntimeInfo(
                provider="multi_runtime",
                model_name="x",
                endpoint="http://localhost:8014/v1",
                service_type="local",
                mode="LOCAL",
            )
        )
        == "http://localhost:8014/health"
    )


def test_format_runtime_label_without_endpoint_uses_local():
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="onnx",
        model_name="acme/model",
        endpoint=None,
        service_type="onnx",
        mode="LOCAL",
    )
    assert llm_runtime.format_runtime_label(runtime) == "model · onnx @ local"


def test_build_chat_completions_url_variants():
    base_runtime = llm_runtime.LLMRuntimeInfo(
        provider="vllm",
        model_name="x",
        endpoint="http://localhost:8001",
        service_type="local",
        mode="LOCAL",
    )
    assert (
        llm_runtime._build_chat_completions_url(base_runtime)
        == "http://localhost:8001/v1/chat/completions"
    )

    with_v1 = llm_runtime.LLMRuntimeInfo(
        provider="vllm",
        model_name="x",
        endpoint="http://localhost:8001/v1",
        service_type="local",
        mode="LOCAL",
    )
    assert (
        llm_runtime._build_chat_completions_url(with_v1)
        == "http://localhost:8001/v1/chat/completions"
    )

    already_full = llm_runtime.LLMRuntimeInfo(
        provider="vllm",
        model_name="x",
        endpoint="http://localhost:8001/v1/chat/completions",
        service_type="local",
        mode="LOCAL",
    )
    assert (
        llm_runtime._build_chat_completions_url(already_full)
        == "http://localhost:8001/v1/chat/completions"
    )

    assert (
        llm_runtime._build_chat_completions_url(
            llm_runtime.LLMRuntimeInfo(
                provider="vllm",
                model_name="x",
                endpoint=None,
                service_type="local",
                mode="LOCAL",
            )
        )
        is None
    )


@pytest.mark.asyncio
async def test_probe_runtime_status_onnx_without_endpoint_is_offline():
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="onnx",
        model_name="phi",
        endpoint=None,
        service_type="onnx",
        mode="LOCAL",
    )
    status, error = await llm_runtime.probe_runtime_status(runtime)
    assert status == "offline"
    assert "endpointu" in error


@pytest.mark.asyncio
async def test_probe_runtime_status_success(monkeypatch):
    class DummyResponse:
        status_code = 200

    class DummyClient:
        async def __aenter__(self):
            await asyncio.sleep(0)
            return self

        async def __aexit__(self, exc_type, exc, tb):
            await asyncio.sleep(0)
            return None

        async def get(self, _url):
            await asyncio.sleep(0)
            return DummyResponse()

    monkeypatch.setattr(
        llm_runtime.httpx, "AsyncClient", lambda timeout=5.0: DummyClient()
    )
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="vllm",
        model_name="model-x",
        endpoint=LOCALHOST_8001,
        service_type="local",
        mode="LOCAL",
    )

    status, error = await llm_runtime.probe_runtime_status(runtime)

    assert status == "online"
    assert error is None


@pytest.mark.asyncio
async def test_probe_runtime_status_non_local_service_is_ready():
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="openai",
        model_name="gpt-4.1-mini",
        endpoint="https://api.openai.com/v1",
        service_type="openai",
        mode="CLOUD",
    )
    status, error = await llm_runtime.probe_runtime_status(runtime)
    assert status == "ready"
    assert error is None


@pytest.mark.asyncio
async def test_probe_runtime_status_missing_local_endpoint_is_offline():
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="vllm",
        model_name="model-x",
        endpoint=None,
        service_type="local",
        mode="LOCAL",
    )
    status, error = await llm_runtime.probe_runtime_status(runtime)
    assert status == "offline"
    assert error == "Brak endpointu runtime"


@pytest.mark.asyncio
async def test_probe_runtime_status_failure(monkeypatch):
    class DummyClient:
        async def __aenter__(self):
            await asyncio.sleep(0)
            return self

        async def __aexit__(self, exc_type, exc, tb):
            await asyncio.sleep(0)
            return None

        async def get(self, _url):
            await asyncio.sleep(0)
            raise llm_runtime.httpx.HTTPError("boom")

    monkeypatch.setattr(
        llm_runtime.httpx, "AsyncClient", lambda timeout=5.0: DummyClient()
    )
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="vllm",
        model_name="model-x",
        endpoint=LOCALHOST_8001,
        service_type="local",
        mode="LOCAL",
    )

    status, error = await llm_runtime.probe_runtime_status(runtime)

    assert status == "offline"
    assert "boom" in error


@pytest.mark.asyncio
async def test_probe_runtime_status_degraded_for_http_error_code(monkeypatch):
    class DummyResponse:
        status_code = 503

    class DummyClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def get(self, _url):
            return DummyResponse()

    monkeypatch.setattr(
        llm_runtime.httpx, "AsyncClient", lambda timeout=5.0: DummyClient()
    )
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="vllm",
        model_name="model-x",
        endpoint=LOCALHOST_8001,
        service_type="local",
        mode="LOCAL",
    )
    status, error = await llm_runtime.probe_runtime_status(runtime)
    assert status == "degraded"
    assert error == "HTTP 503"


@pytest.mark.asyncio
async def test_probe_runtime_status_generic_exception_falls_back_to_offline(
    monkeypatch,
):
    class DummyClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def get(self, _url):
            raise RuntimeError("unexpected")

    monkeypatch.setattr(
        llm_runtime.httpx, "AsyncClient", lambda timeout=5.0: DummyClient()
    )
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="vllm",
        model_name="model-x",
        endpoint=LOCALHOST_8001,
        service_type="local",
        mode="LOCAL",
    )
    status, error = await llm_runtime.probe_runtime_status(runtime)
    assert status == "offline"
    assert "unexpected" in error


@pytest.mark.asyncio
async def test_warmup_local_runtime_status_paths(monkeypatch):
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="vllm",
        model_name="model-x",
        endpoint=LOCALHOST_8001,
        service_type="local",
        mode="LOCAL",
    )

    class DummyResponse:
        def __init__(self, status_code):
            self.status_code = status_code

    class DummyClient:
        def __init__(self, status_code):
            self._status_code = status_code

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def post(self, _url, json):
            assert json["model"] == "model-x"
            return DummyResponse(self._status_code)

    monkeypatch.setattr(
        llm_runtime.httpx, "AsyncClient", lambda timeout=5.0: DummyClient(200)
    )
    assert (
        await llm_runtime.warmup_local_runtime(
            runtime,
            prompt="warmup",
            timeout_seconds=5.0,
            max_tokens=8,
        )
        is True
    )

    monkeypatch.setattr(
        llm_runtime.httpx, "AsyncClient", lambda timeout=5.0: DummyClient(500)
    )
    assert (
        await llm_runtime.warmup_local_runtime(
            runtime,
            prompt="warmup",
            timeout_seconds=5.0,
            max_tokens=8,
        )
        is False
    )

    non_local = llm_runtime.LLMRuntimeInfo(
        provider="openai",
        model_name="gpt-4.1-mini",
        endpoint="https://api.openai.com/v1",
        service_type="openai",
        mode="CLOUD",
    )
    assert (
        await llm_runtime.warmup_local_runtime(
            non_local,
            prompt="warmup",
            timeout_seconds=5.0,
            max_tokens=8,
        )
        is False
    )


def test_runtime_drift_helper_branches(monkeypatch):
    assert (
        llm_runtime_selection._build_multi_runtime_daemon_status_url(  # noqa: SLF001
            DummySettings(endpoint="", gemma4_endpoint="")
        )
        is None
    )
    assert (
        llm_runtime_selection._build_inferred_provider(  # noqa: SLF001
            service_type="openai",
            endpoint="http://ignored",
        )
        == "openai"
    )

    assert (
        llm_runtime_selection._collect_endpoint_provider_issue(  # noqa: SLF001
            service_type="local",
            active_server="onnx",
            endpoint="http://localhost:8001/v1",
            inferred_provider="vllm",
        )
        is None
    )
    assert (
        llm_runtime_selection._collect_endpoint_provider_issue(  # noqa: SLF001
            service_type="local",
            active_server="ollama",
            endpoint="http://custom.local",
            inferred_provider="local",
        )
        is None
    )
    assert (
        llm_runtime_selection._build_multi_runtime_daemon_status_url(  # noqa: SLF001
            DummySettings(
                endpoint="http://localhost:8014/v1",
                gemma4_endpoint="http://localhost:8014/v1",
            )
        )
        == "http://localhost:8014/v1/daemon/status"
    )
    assert (
        llm_runtime_selection._collect_runtime_provider_issue(  # noqa: SLF001
            service_type="local",
            active_server="local",
            runtime_provider="vllm",
        )
        is None
    )
    assert (
        llm_runtime_selection._collect_runtime_provider_issue(  # noqa: SLF001
            service_type="local",
            active_server="vllm",
            runtime_provider="ollama",
        )
        is not None
    )


def test_reconcile_runtime_model_with_daemon_target_preserves_runtime_on_mismatch():
    issues: list[str] = []
    resolved = llm_runtime_selection._reconcile_runtime_model_with_daemon_target(  # noqa: SLF001
        runtime_active_model_id="runtime-model",
        daemon_target_model="daemon-model",
        issues=issues,
    )
    assert resolved == "runtime-model"
    assert len(issues) == 1


def test_resolve_multi_runtime_target_model_edges(monkeypatch):
    class DummyBadJsonResponse:
        status_code = 200

        def json(self):
            return []

    class DummyErrResponse:
        status_code = 500

        def json(self):
            return {"target_model": "x"}

    class DummyClient:
        def __init__(self, response):
            self._response = response

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return None

        def get(self, _url):
            return self._response

    settings = DummySettings(active_server="gemma4_audio")
    monkeypatch.setattr(
        llm_runtime_selection.httpx,
        "Client",
        lambda timeout=0.4: DummyClient(DummyBadJsonResponse()),
    )
    assert (
        llm_runtime_selection._resolve_multi_runtime_target_model(  # noqa: SLF001
            active_server="gemma4_audio",
            runtime_provider="multi_runtime",
            settings=settings,
        )
        is None
    )

    monkeypatch.setattr(
        llm_runtime_selection.httpx,
        "Client",
        lambda timeout=0.4: DummyClient(DummyErrResponse()),
    )
    assert (
        llm_runtime_selection._resolve_multi_runtime_target_model(  # noqa: SLF001
            active_server="gemma4_audio",
            runtime_provider="multi_runtime",
            settings=settings,
        )
        is None
    )


@pytest.mark.parametrize(
    "endpoint", ["http://127.0.0.1:11666/v1", "http://custom.local:12666/v1"]
)
def test_explicit_ollama_preserves_a_valid_custom_endpoint(endpoint):
    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(endpoint=endpoint, active_server="ollama")
    )
    assert runtime.provider == "ollama"
    assert runtime.endpoint == endpoint
    assert runtime.runtime_id == "ollama@" + endpoint


def test_explicit_ollama_without_an_endpoint_retains_default():
    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(endpoint=None, active_server="ollama")
    )
    assert runtime.endpoint == "http://localhost:11434/v1"


def test_simple_url_reaches_the_configured_private_ollama_listener():
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.request import urlopen

    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"model":"private-listener"}')

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        endpoint = f"http://127.0.0.1:{server.server_port}/v1"
        runtime = llm_runtime_selection.get_active_llm_runtime(
            DummySettings(endpoint=endpoint, active_server="ollama")
        )
        url = llm_runtime._build_chat_completions_url(runtime)
        with urlopen(url, timeout=2) as response:
            assert json.load(response) == {"model": "private-listener"}
        assert paths == ["/v1/chat/completions"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize(
    "service_type,active_server", [("local", "onnx"), ("onnx", "")]
)
def test_onnx_runtime_requires_explicit_component_endpoint(service_type, active_server):
    settings = DummySettings(
        service_type=service_type,
        active_server=active_server,
        onnx_endpoint="http://localhost:18083/v1",
    )
    runtime = llm_runtime_selection.get_active_llm_runtime(settings)
    assert runtime.provider == "onnx"
    assert runtime.endpoint == settings.ONNX_LLM_ENDPOINT
    assert llm_runtime._build_health_url(runtime) == "http://localhost:18083/health"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"status": "ok", "engine": "onnx-gpu", "device": "cuda"}, "online"),
        ({"engine": "onnx-gpu", "device": "cpu"}, "degraded"),
        ({"engine": "ollama", "device": "cuda"}, "degraded"),
        ([], "degraded"),
    ],
)
async def test_onnx_health_checks_actual_worker_device(monkeypatch, payload, expected):
    class Response:
        status_code = 200

        def json(self):
            return payload

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, url):
            assert url == "http://localhost:18083/health"
            return Response()

    monkeypatch.setattr(llm_runtime.httpx, "AsyncClient", Client)
    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(service_type="onnx", onnx_endpoint="http://localhost:18083/v1")
    )
    status, error = await llm_runtime.probe_runtime_status(runtime)
    assert status == expected
    assert (error is None) == (expected == "online")


@pytest.mark.parametrize(
    "endpoint",
    [
        "",
        "file:///model.onnx",
        "http://localhost:bad/v1",
        "http://localhost:99999/v1",
        "http://[bad/v1",
        "http://user:secret@localhost/v1",
        "http://localhost/v1?token=x",
        "http://localhost/v1#other",
    ],
)
def test_invalid_onnx_endpoint_has_no_health_or_inference_target(endpoint):
    assert llm_runtime.resolve_local_worker_endpoint(endpoint) is None
    assert llm_runtime.build_onnx_worker_health_url(endpoint) is None


@pytest.mark.parametrize(
    "policy,scheme", [("force_http", "http"), ("force_https", "https")]
)
def test_onnx_active_runtime_and_health_use_same_url_policy(
    monkeypatch, policy, scheme
):
    from venom_core.config import SETTINGS

    monkeypatch.setattr(SETTINGS, "URL_SCHEME_POLICY", policy)
    runtime = llm_runtime_selection.get_active_llm_runtime(
        DummySettings(service_type="onnx", onnx_endpoint="http://127.0.0.1:8068/v1/")
    )
    assert runtime.endpoint == f"{scheme}://127.0.0.1:8068/v1"
    assert llm_runtime._build_health_url(runtime) == f"{scheme}://127.0.0.1:8068/health"


@pytest.mark.parametrize(
    ("service_type", "provider", "expected"),
    [
        ("local", "ollama", "ollama"),
        ("local", "vllm", "vllm"),
        ("local", "gemma4_audio", "multi_runtime"),
        ("local", "multi_runtime", "multi_runtime"),
        ("onnx", "onnx", "onnx"),
        ("openrouter", "openrouter", "none"),
        ("openai", "openai", "none"),
        ("local", "vast_ollama", "none"),
        ("local", "local", "none"),
    ],
)
def test_startup_server_uses_effective_selection(
    monkeypatch, service_type, provider, expected
):
    from types import SimpleNamespace

    settings = DummySettings()
    runtime = SimpleNamespace(service_type=service_type, provider=provider)
    selected = []

    def resolve(value):
        selected.append(value)
        return runtime

    monkeypatch.setattr(llm_runtime_selection, "get_active_llm_runtime", resolve)
    assert llm_runtime_selection.get_startup_local_server(settings) == expected
    assert selected == [settings]


def test_llm_off_startup_does_not_resolve_or_probe(monkeypatch):
    settings = DummySettings()
    settings.VENOM_RUNTIME_PROFILE = "llm_off"

    def unexpected(_settings):
        raise AssertionError("llm_off must not resolve a model")

    monkeypatch.setattr(llm_runtime_selection, "get_active_llm_runtime", unexpected)
    assert llm_runtime_selection.get_startup_local_server(settings) == "none"


@pytest.mark.asyncio
async def test_remote_ollama_never_starts_host_or_runs_startup_generation(monkeypatch):
    runtime = llm_runtime.LLMRuntimeInfo(
        provider="ollama",
        model_name="remote-model",
        endpoint="https://remote.invalid/v1",
        service_type="local",
        mode="LOCAL",
        host_local=False,
    )
    monkeypatch.setattr(
        llm_runtime_selection, "get_active_llm_runtime", lambda _settings=None: runtime
    )
    assert llm_runtime_selection.get_startup_local_server(DummySettings()) == "none"

    def unexpected_http(*_args, **_kwargs):
        raise AssertionError("startup must never call a remote provider")

    monkeypatch.setattr(llm_runtime.httpx, "AsyncClient", unexpected_http)
    assert not await llm_runtime.warmup_local_runtime(runtime, "fixture", 1.0, 1)


@pytest.mark.parametrize("active_server", ["none", "NONE", " none "])
def test_explicit_none_startup_never_resolves_or_starts_local_runtime(
    monkeypatch, active_server
):
    settings = DummySettings(
        active_server=active_server, endpoint="http://localhost:11434/v1"
    )

    def unexpected(_settings):
        raise AssertionError("explicit none must not resolve a local model")

    monkeypatch.setattr(llm_runtime_selection, "get_active_llm_runtime", unexpected)
    assert llm_runtime_selection.get_startup_local_server(settings) == "none"
