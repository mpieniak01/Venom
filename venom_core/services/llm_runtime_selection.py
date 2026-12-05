"""Select the active LLM runtime and diagnose deployment drift."""

from __future__ import annotations

from urllib.parse import urlparse, urlunparse

import httpx

from venom_core.config import SETTINGS
from venom_core.utils.llm_runtime import (
    LLMRuntimeInfo,
    get_configured_llm_runtime,
    infer_local_provider,
    normalize_runtime_http_endpoint,
)
from venom_core.utils.runtime_names import MULTI_RUNTIME_ID, is_multi_runtime


def get_active_llm_runtime(settings=None) -> LLMRuntimeInfo:
    """Resolve the active provider, honoring overrides only for live settings."""

    if settings is None or settings is SETTINGS:
        from venom_core.services.openrouter_runtime import (
            runtime_override as openrouter_override,
        )

        chosen = openrouter_override()
        if chosen is not None:
            return chosen
        from venom_core.services.vast_chat_runtime import runtime_override

        remote = runtime_override()
        if remote is not None:
            return remote
    return get_configured_llm_runtime(settings or SETTINGS)


def get_startup_local_server(settings=None) -> str:
    """Use the same persisted selection as HTTP consumers, without any probe.

    Remote providers need no local LLM daemon. This does not change or clear the
    operator selection, and never performs a generation or reads credentials.
    """
    selected_settings = settings or SETTINGS
    if (
        str(getattr(selected_settings, "VENOM_RUNTIME_PROFILE", "")).strip().lower()
        == "llm_off"
        or str(getattr(selected_settings, "ACTIVE_LLM_SERVER", "")).strip().lower()
        == "none"
    ):
        return "none"
    runtime = get_active_llm_runtime(settings)
    if getattr(runtime, "host_local", None) is False:
        return "none"
    if runtime.provider == "onnx":
        return "onnx"
    if runtime.service_type != "local":
        return "none"
    if is_multi_runtime(runtime.provider):
        return MULTI_RUNTIME_ID
    # A custom OpenAI-compatible endpoint is usable by the API but is not a
    # managed daemon name understood by the startup dispatcher.
    return (
        runtime.provider if runtime.provider in {"ollama", "vllm", "onnx"} else "none"
    )


# ---------------------------------------------------------------------------
# Drift detection (Faza 4 PR 220A)
# ---------------------------------------------------------------------------


def detect_runtime_drift(settings=None) -> dict:
    """Detect inconsistency between ACTIVE_LLM_SERVER, endpoint, and model.

    Drift occurs when the config keys disagree with each other or with what
    get_active_llm_runtime() resolves — e.g. ACTIVE_LLM_SERVER says "ollama"
    but LLM_LOCAL_ENDPOINT points at a vLLM port, or the model name belongs
    to a different provider than the active server.

    Returns a dict with:
      - "drift_detected": bool
      - "active_server": the ACTIVE_LLM_SERVER value
      - "inferred_provider": what infer_local_provider() resolves from endpoint
      - "model_name": current LLM_MODEL_NAME
      - "endpoint": current LLM_LOCAL_ENDPOINT
      - "issues": list of human-readable inconsistency descriptions
    """
    settings = settings or SETTINGS
    active_server = (getattr(settings, "ACTIVE_LLM_SERVER", "") or "").strip().lower()
    endpoint = (getattr(settings, "LLM_LOCAL_ENDPOINT", "") or "").strip()
    model_name = (getattr(settings, "LLM_MODEL_NAME", "") or "").strip()
    service_type = (getattr(settings, "LLM_SERVICE_TYPE", "local") or "local").lower()

    inferred = _build_inferred_provider(
        service_type=service_type,
        endpoint=endpoint,
    )
    issues: list[str] = []
    endpoint_issue = _collect_endpoint_provider_issue(
        service_type=service_type,
        active_server=active_server,
        endpoint=endpoint,
        inferred_provider=inferred,
    )
    if endpoint_issue:
        issues.append(endpoint_issue)

    runtime = get_active_llm_runtime(settings)
    runtime_active_model_id = (runtime.model_name or "").strip()
    runtime_issue = _collect_runtime_provider_issue(
        service_type=service_type,
        active_server=active_server,
        runtime_provider=(runtime.provider or "").strip().lower(),
    )
    if runtime_issue:
        issues.append(runtime_issue)

    daemon_target_model = _resolve_multi_runtime_target_model(
        active_server=active_server,
        runtime_provider=(runtime.provider or "").strip().lower(),
        settings=settings,
    )
    runtime_active_model_id = _reconcile_runtime_model_with_daemon_target(
        runtime_active_model_id=runtime_active_model_id,
        daemon_target_model=daemon_target_model,
        issues=issues,
    )

    return {
        "drift_detected": len(issues) > 0,
        "active_server": active_server,
        "inferred_provider": inferred if service_type == "local" else service_type,
        "model_name": model_name,
        "runtime_active_model_id": runtime_active_model_id,
        "daemon_target_model": daemon_target_model,
        "endpoint": endpoint,
        "issues": issues,
    }


def _reconcile_runtime_model_with_daemon_target(
    *,
    runtime_active_model_id: str,
    daemon_target_model: str | None,
    issues: list[str],
) -> str:
    if not daemon_target_model:
        return runtime_active_model_id
    if runtime_active_model_id and daemon_target_model != runtime_active_model_id:
        issues.append(
            "Configured/runtime model differs from multi_runtime daemon "
            f"target model ('{runtime_active_model_id}' vs '{daemon_target_model}')."
        )
        return runtime_active_model_id
    return daemon_target_model


def _resolve_multi_runtime_target_model(
    *, active_server: str, runtime_provider: str, settings
) -> str | None:
    if not is_multi_runtime(active_server) and not is_multi_runtime(runtime_provider):
        return None
    daemon_status_url = _build_multi_runtime_daemon_status_url(settings)
    if not daemon_status_url:
        return None
    try:
        with httpx.Client(timeout=0.4) as client:
            response = client.get(daemon_status_url)
        if response.status_code >= 400:
            return None
        payload = response.json()
        if not isinstance(payload, dict):
            return None
        target_model = str(payload.get("target_model") or "").strip()
        return target_model or None
    except Exception:
        return None


def _build_multi_runtime_daemon_status_url(settings) -> str | None:
    endpoint = normalize_runtime_http_endpoint(
        getattr(settings, "GEMMA4_AUDIO_ENDPOINT", None)
    )
    if not endpoint:
        endpoint = normalize_runtime_http_endpoint(
            getattr(settings, "LLM_LOCAL_ENDPOINT", None)
        )
    if not endpoint:
        return None
    parsed = urlparse(endpoint)
    base = urlunparse((parsed.scheme, parsed.netloc, "", "", "", ""))
    if not base:
        return None
    return f"{base}/v1/daemon/status"


def _build_inferred_provider(*, service_type: str, endpoint: str) -> str:
    if service_type != "local":
        return service_type
    return infer_local_provider(endpoint) if endpoint else ""


def _collect_endpoint_provider_issue(
    *,
    service_type: str,
    active_server: str,
    endpoint: str,
    inferred_provider: str,
) -> str | None:
    if service_type != "local":
        return None
    if not active_server or not endpoint:
        return None
    if active_server == "onnx":
        return None
    if inferred_provider == active_server:
        return None
    if active_server == "ollama" and inferred_provider == "local":
        return None
    if is_multi_runtime(active_server) and is_multi_runtime(inferred_provider):
        return None
    return (
        f"Configured active server '{active_server}' conflicts with endpoint "
        f"provider '{inferred_provider}' for '{endpoint}'."
    )


def _should_skip_provider_mismatch(
    *, active_server: str, runtime_provider: str
) -> bool:
    if not active_server or not runtime_provider:
        return True
    if runtime_provider == active_server:
        return True
    if active_server == "local" or runtime_provider == "local":
        return True
    if active_server == "onnx" and runtime_provider == "onnx":
        return True
    if is_multi_runtime(active_server) or is_multi_runtime(runtime_provider):
        return True
    return False


def _collect_runtime_provider_issue(
    *,
    service_type: str,
    active_server: str,
    runtime_provider: str,
) -> str | None:
    if service_type != "local":
        return None
    if _should_skip_provider_mismatch(
        active_server=active_server,
        runtime_provider=runtime_provider,
    ):
        return None
    return (
        f"Resolved runtime provider '{runtime_provider}' differs from configured "
        f"ACTIVE_LLM_SERVER '{active_server}'."
    )
