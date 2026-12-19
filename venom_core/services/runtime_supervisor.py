"""Reconcile interrupted host generations without cancelling other runtime owners."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

import psutil

from venom_core.services import runtime_admission
from venom_core.services.runtime_admission import RuntimeAdmissionError
from venom_core.services.runtime_release_service import (
    _LLM_RECOVERY_KINDS,
    _listening,
    _ollama_runtime_ids,
    _pending_ollama_alias,
    _unload_ollama,
)
from venom_core.services.runtime_switch_gate import get_runtime_switch_gate_snapshot
from venom_core.utils.llm_runtime import compute_runtime_id
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)

_GENERATIONS = _LLM_RECOVERY_KINDS - {
    "runtime_command",
    "runtime_switch",
    "runtime_startup",
    "llm_cleanup",
}
_PROBE_TIMEOUT = 15
_STARTUP = frozenset({"runtime_startup"})


def _no_ollama_runner() -> bool:
    for process in psutil.process_iter(["name", "cmdline"]):
        name = (process.info["name"] or "").lower()
        if name.startswith("ollama_llama"):
            return False
        if name in {"ollama", "ollama.exe"}:
            command = process.info["cmdline"]
            if not command or "runner" in command:
                return False
    return True


def _local_endpoint(endpoint: str) -> bool:
    parsed = urlsplit(endpoint)
    return (
        parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        and parsed.scheme in {"http", "https"}
        and parsed.username is None
        and not parsed.query
        and not parsed.fragment
    )


def _ollama_targets(
    endpoint: str, pending: frozenset[str]
) -> dict[str, tuple[str, str]]:
    return {
        identity: ("ollama", target)
        for target in (endpoint, _pending_ollama_alias(endpoint, pending))
        if target
        for identity in pending & _ollama_runtime_ids(target)
    }


def _targets(controller: Any, pending: frozenset[str]) -> dict[str, tuple[str, str]]:
    """Match the entire batch before touching even one model. Never probe a ledger URL."""
    matched = {}
    for server in controller.list_servers():
        provider = server["name"]
        endpoint = server.get("endpoint")
        if not endpoint or provider not in {"ollama", "vllm", "multi_runtime"}:
            continue
        if not _local_endpoint(endpoint):
            continue
        if provider == "ollama":
            matched.update(_ollama_targets(endpoint, pending))
        else:
            identity = compute_runtime_id(provider, endpoint)
            if identity in pending:
                matched[identity] = (provider, endpoint)
    return matched


def _worker_absent(provider: str) -> bool:
    # A worker can survive a closed listener. Check child engines as well.
    markers = ("vllm",) if provider == "vllm" else ("multi_runtime", "multi-runtime")
    for process in psutil.process_iter(["name", "cmdline"]):
        name = (process.info["name"] or "").lower()
        command = process.info["cmdline"] or []
        if any(m in name for m in markers):
            return False
        if name.startswith(("python", "uvicorn")) and (
            not command or any(m in arg.lower() for m in markers for arg in command)
        ):
            return False
    return True


async def _verify(targets: set[tuple[str, str]], *, unload: bool = True) -> bool:
    # Never stop a running vLLM or multi-runtime service in the background.
    for provider, endpoint in targets:
        if provider != "ollama" and (
            await _listening(endpoint)
            or not await asyncio.to_thread(_worker_absent, provider)
        ):
            return False
    ollama = [endpoint for provider, endpoint in targets if provider == "ollama"]
    for endpoint in ollama:
        if unload and await _listening(endpoint):
            await _unload_ollama(endpoint)
    return not ollama or await asyncio.to_thread(_no_ollama_runner)


async def reconcile(controller: Any) -> str:
    admission = runtime_admission.get_runtime_admission()
    state = admission.snapshot()
    if "owner" in state:
        return "exclusive_owner"
    if state["status"] != "quarantined":
        return "idle"
    if state.get("code") or controller is None:
        return "verification_unavailable"
    if (
        get_runtime_switch_gate_snapshot().in_progress
        or admission.queue.snapshot()["active"]
    ):
        return "busy"
    # This operation submits no inference. Failure preserves the original
    # uncertain records without producing a new one on every retry.
    with admission.operation(
        kind="llm_cleanup", mutation=True, _cleanup=True, confirm_quiescent=lambda: True
    ):
        # Startup only synchronizes model metadata. Verify its abandoned
        # process and idle worker without unloading a running model. Never
        # combine this recovery with a batch of interrupted generations.
        pending = admission.recovery_targets(_STARTUP)
        kinds = _STARTUP if pending else _GENERATIONS
        if not pending:
            pending = admission.recovery_targets(_GENERATIONS)
        if not pending:
            return "manual_verification_required"
        matched = _targets(controller, pending)
        if pending != matched.keys():
            return "unknown_target"
        async with asyncio.timeout(_PROBE_TIMEOUT):
            verified = await _verify(set(matched.values()), unload=kinds != _STARTUP)
        if verified and admission.recover(
            confirm_quiescent=lambda: verified,
            allowed_operation_kinds=kinds,
            verified_runtime_ids=pending,
        ):
            return "recovered"
        return "worker_not_idle"


async def check_runtime(controller: Any) -> str:
    admission = runtime_admission.get_runtime_admission()
    try:
        status = await reconcile(controller)
    except RuntimeAdmissionError:
        status = "busy"
    except Exception as error:
        status = "verification_failed"
        if admission.recovery_status != status:
            logger.warning("runtime verification failed: {}", type(error).__name__)
    if admission.recovery_status != status and status != "idle":
        logger.info("runtime reconciliation: {}", status)
    admission.recovery_status = status
    return status


async def _start(startup: Callable[[], Awaitable[None]]) -> None:
    admission = runtime_admission.get_runtime_admission()
    async with admission.queued("runtime_startup", generation=False):
        # Commands and warmup own the durable entries. Waiting for a
        # readiness probe must not leave a phantom generation on shutdown.
        await startup()


async def _try_start(startup: Callable[[], Awaitable[None]]) -> bool:
    task = asyncio.create_task(_start(startup))
    try:
        await task
    except asyncio.CancelledError:
        # An operator may cancel startup without shutting down the monitor.
        supervisor = asyncio.current_task()
        if supervisor is None or supervisor.cancelling():
            raise
    except RuntimeAdmissionError:
        return False
    except Exception as error:
        logger.warning("runtime startup failed: {}", type(error).__name__)
    return True


async def supervise(controller: Any, startup: Callable[[], Awaitable[None]]) -> None:
    """Defer startup during a lease or quarantine; don't restart an operator-stopped model."""
    admission = runtime_admission.get_runtime_admission()
    if not getattr(admission, "enabled", False):
        await startup()
        return
    needs_start = True
    while True:
        status = await check_runtime(controller)
        if needs_start and status in {"idle", "recovered"}:
            needs_start = not await _try_start(startup)
        await asyncio.sleep(5 if status == "idle" else 15)
