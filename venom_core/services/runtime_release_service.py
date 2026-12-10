"""Operator-triggered release of local LLM workers, without deleting model files."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Coroutine
from contextlib import nullcontext
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
import psutil
from fastapi import HTTPException

from venom_core.core.environment_policy import get_environment_policy
from venom_core.services.model_resources import (
    prepare_registered_models,
    release_barrier,
    release_registered_models,
    wait_for_model_work,
)
from venom_core.services.runtime_admission import get_runtime_admission
from venom_core.services.runtime_switch_gate import (
    begin_runtime_switch,
    cancel_runtime_switch_for_release,
    finish_runtime_switch,
    wait_for_runtime_requests_to_drain,
)
from venom_core.utils.llm_runtime import compute_runtime_id
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)

_OLLAMA_UNLOAD_TIMEOUT = 5.0
TRAINING_CLEANUP_HEADER = "X-Venom-Training-Lease"

_LLM_RECOVERY_KINDS = frozenset(
    {
        "maf_generation",
        "maf_stream",
        "maf_validation",
        "simple_chat",
        "simple_chat_stream",
        "simple_chat_non_stream",
        "runtime_switch",
        "runtime_command",
        "runtime_http",
        "llm_cleanup",
    }
)

# These legacy guards only build local request metadata or query capabilities.
# Even when interrupted, neither submits a generation to a daemon.
_METADATA_ONLY_KINDS = frozenset({"maf_validation", "voice_audio_selection"})
_LEGACY_MAF_KINDS = frozenset({"maf_generation", "maf_stream"})

_LOCAL_RUNTIMES = frozenset({"ollama", "multi_runtime", "vllm", "onnx"})


async def _listening(endpoint: str | None) -> bool:
    if not endpoint:
        return False
    parsed = urlsplit(endpoint)
    if parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("runtime_release_local_only")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(parsed.hostname, port), 2
        )
    except ConnectionRefusedError:
        return False
    writer.close()
    await writer.wait_closed()
    return True


async def _unload_ollama(endpoint: str) -> list[str]:
    base = endpoint.rstrip("/").removesuffix("/v1")
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.get(base + "/api/ps")
        response.raise_for_status()
        models = response.json()["models"]
        names = [item["name"] for item in models]
        for name in names:
            response = await client.post(
                base + "/api/generate",
                json={"model": name, "prompt": "", "stream": False, "keep_alive": 0},
            )
            response.raise_for_status()
        deadline = asyncio.get_running_loop().time() + _OLLAMA_UNLOAD_TIMEOUT
        while True:
            response = await client.get(base + "/api/ps")
            response.raise_for_status()
            if not response.json()["models"]:
                break
            if asyncio.get_running_loop().time() >= deadline:
                raise ValueError("runtime_release_models_remaining")
            await asyncio.sleep(0.1)
    return names


async def _stop_worker(controller: Any, server: dict[str, Any]) -> None:
    if not server.get("supports", {}).get("stop"):
        raise ValueError("runtime_release_stop_unsupported")
    result = await controller.stop_for_cleanup(server["name"])
    if not result.ok:
        raise ValueError("runtime_release_stop_failed")
    for _ in range(30):
        if not await _listening(server["endpoint"]):
            return
        await asyncio.sleep(0.1)
    raise ValueError("runtime_release_worker_still_running")


def _release_error_code(error: Exception) -> str:
    # Keep URLs, credentials and provider responses out of API error codes.
    known_codes = {
        "runtime_release_local_only",
        "runtime_release_models_remaining",
        "runtime_release_stop_unsupported",
        "runtime_release_stop_failed",
        "runtime_release_worker_still_running",
    }
    if isinstance(error, ValueError) and str(error) in known_codes:
        return str(error)
    return "runtime_release_" + type(error).__name__


def _ollama_runtime_ids(endpoint: str) -> frozenset[str]:
    root = endpoint.rstrip("/").removesuffix("/v1")
    return frozenset(
        compute_runtime_id("ollama", value) for value in (endpoint, root, root + "/v1")
    )


def _pending_ollama_alias(endpoint: str, pending: frozenset[str]) -> str | None:
    parsed = urlsplit(endpoint)
    hosts = {"localhost": "127.0.0.1", "127.0.0.1": "localhost"}
    alternate = hosts.get(parsed.hostname or "")
    if alternate is None or parsed.username is not None:
        return None
    authority = alternate if parsed.port is None else f"{alternate}:{parsed.port}"
    alias = urlunsplit(parsed._replace(netloc=authority))
    if _ollama_runtime_ids(alias) & pending:
        return alias
    return None


async def _release_ollama_endpoints(
    endpoint: str, pending: frozenset[str]
) -> tuple[list[str], str, set[str]]:
    # localhost and IPv4 loopback may select different listening sockets.
    alias = _pending_ollama_alias(endpoint, pending)
    endpoints = [endpoint, alias] if alias else [endpoint]
    identities: set[str] = set()
    models: dict[str, None] = {}
    state = "stopped"
    for target in endpoints:
        if await _listening(target):
            unloaded = await _unload_ollama(target)
            models.update(dict.fromkeys(unloaded))
            state = "idle"
        identities.update(_ollama_runtime_ids(target))
    return list(models), state, identities


async def _release_server(
    controller: Any,
    server: dict[str, Any],
    pending: frozenset[str],
) -> tuple[dict[str, Any], frozenset[str]]:
    provider = server["name"]
    endpoint = server["endpoint"]
    result: dict[str, Any] = {"runtime": provider, "models": [], "verified": False}
    try:
        if provider == "ollama" and endpoint:
            models, state, identities = await _release_ollama_endpoints(
                endpoint, pending
            )
            result.update(models=models, state=state)
        else:
            if await _listening(endpoint):
                await _stop_worker(controller, server)
            result["state"] = "stopped"
            identities = (
                {
                    compute_runtime_id(provider, value)
                    for value in (endpoint, endpoint.rstrip("/"))
                }
                if endpoint
                else set()
            )
        result["verified"] = True
        return result, frozenset(identities)
    except Exception as exc:
        logger.opt(exception=True).warning(
            "Runtime release failed runtime={}", provider
        )
        result["state"] = "failed"
        result["error"] = _release_error_code(exc)
        return result, frozenset()


def _recover_uncertainty(
    admission,
    include_registered: bool,
    verified_runtime_ids: frozenset[str],
    *,
    verified_legacy_maf: bool,
) -> bool:
    if not admission.enabled:
        return True
    return admission.recover(
        confirm_quiescent=lambda: True,
        allowed_operation_kinds=None if include_registered else _LLM_RECOVERY_KINDS,
        verified_runtime_ids=verified_runtime_ids,
        verified_unidentified_kinds=_METADATA_ONLY_KINDS
        if include_registered
        else frozenset(),
        verified_orphaned_kinds=_LEGACY_MAF_KINDS
        if verified_legacy_maf
        else frozenset(),
    )


class _UnattributedRuntimeWork(HTTPException):
    """The cleanup finished, but existing work could not be reconciled."""


async def _release_all_models(
    controller: Any,
    failures: list[dict[str, Any]],
    runtime_ids: set[str] | None = None,
    *,
    include_registered: bool = True,
) -> dict[str, Any]:
    """Keep failed LLM-only cleanup distinct from unverified global releases."""
    kind = "cleanup" if include_registered else "llm_cleanup"
    unresolved: _UnattributedRuntimeWork
    with get_runtime_admission().operation(kind=kind, mutation=True, _cleanup=True):
        try:
            return await _release_models(
                controller,
                failures,
                runtime_ids,
                include_registered=include_registered,
                for_training=False,
            )
        except _UnattributedRuntimeWork as exc:
            # A completed cleanup must not create another uncertain operation
            # just because it could not reconcile old entries.
            unresolved = exc
    raise unresolved


async def _release_models(
    controller: Any,
    failures: list[dict[str, Any]],
    runtime_ids: set[str] | None,
    *,
    include_registered: bool,
    for_training: bool,
) -> dict[str, Any]:
    """Release only under a host barrier; retain evidence on every partial failure."""
    results = []
    verified_ids: set[str] = set()
    admission = get_runtime_admission()
    selected = _LOCAL_RUNTIMES if runtime_ids is None else frozenset(runtime_ids)
    known_servers = controller.list_servers()
    verify_legacy_maf = (
        not for_training
        and not get_environment_policy().is_preprod
        and admission.has_unidentified_orphans(_LEGACY_MAF_KINDS)
    )
    if verify_legacy_maf:
        # Legacy MAF rows have no endpoint. Verify the complete managed LLM set.
        selected |= {
            server["name"]
            for server in known_servers
            if server["name"] in _LOCAL_RUNTIMES and server.get("endpoint")
        }
    servers = [server for server in known_servers if server["name"] in selected]
    pending = frozenset() if for_training else admission.pending_host_runtime_ids()
    for server in servers:
        result, identities = await _release_server(controller, server, pending)
        results.append(result)
        verified_ids.update(identities)
    local_results = (
        await asyncio.to_thread(release_registered_models) if include_registered else []
    )
    results.extend(
        {
            **row,
            "runtime": row["category"],
            "state": "unloaded" if row["verified"] else "failed",
        }
        for row in local_results + failures
    )
    verified = all(row["verified"] for row in results) and (
        include_registered or bool(results)
    )
    if not verified:
        raise HTTPException(
            status_code=502,
            detail={"code": "runtime_release_failed", "runtimes": results},
        )
    if not for_training and not _recover_uncertainty(
        admission,
        include_registered,
        frozenset(verified_ids),
        verified_legacy_maf=verify_legacy_maf and bool(verified_ids),
    ):
        raise _UnattributedRuntimeWork(
            status_code=502,
            detail={"code": "runtime_release_failed", "runtimes": results},
        )
    result = {"status": "success", "released": True, "runtimes": results}
    if for_training:
        result["training_lease_verified"] = True
    return result


def memory_snapshot() -> dict[str, Any]:
    """Observed process RAM and device VRAM, not a promise of zero GPU use."""
    result: dict[str, Any] = {
        "rss_mib": round(psutil.Process(os.getpid()).memory_info().rss / 1024**2, 1),
        "gpu": [],
    }
    import subprocess

    try:
        output = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        ).stdout
        result["gpu"] = [
            {
                "index": int(parts[0]),
                "used_mib": int(parts[1]),
                "total_mib": int(parts[2]),
            }
            for line in output.splitlines()
            if len(parts := line.split(",")) == 3
        ]
    except (OSError, ValueError, subprocess.SubprocessError):
        result["gpu_available"] = False
    return result


async def _settle_cleanup(
    cleanup: Coroutine[Any, Any, dict[str, Any]],
) -> dict[str, Any]:
    """Caller cancellation cannot reopen admission while cleanup is running."""
    task = asyncio.create_task(cleanup)
    interrupted = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            interrupted = True
    if interrupted:
        raise asyncio.CancelledError
    return result


async def release_all_runtime_models(
    controller: Any,
    *,
    runtime_ids: set[str] | None = None,
    include_registered: bool = True,
    training_capability: str | None = None,
) -> dict[str, Any]:
    """Serialize LLM cleanup; pause in-process owners only for global release."""
    if training_capability is None:
        return await _release_runtime_models(
            controller, runtime_ids, include_registered=include_registered
        )

    async def release_for_training() -> dict[str, Any]:
        # Record cleanup before draining any work, so a timed-out client cannot
        # release the lease while the API still owns the cleanup.
        with get_runtime_admission().training_cleanup(training_capability):
            return await _release_runtime_models(
                controller,
                runtime_ids,
                include_registered=include_registered,
                for_training=True,
            )

    return await _settle_cleanup(release_for_training())


async def _release_runtime_models(
    controller: Any,
    runtime_ids: set[str] | None,
    *,
    include_registered: bool,
    for_training: bool = False,
) -> dict[str, Any]:
    barrier = release_barrier() if include_registered else nullcontext()
    with barrier:
        await cancel_runtime_switch_for_release()
        gate = begin_runtime_switch(
            source="models-release",
            from_runtime="local",
            to_runtime="idle",
            reason="operator_release",
        )
        try:
            await get_runtime_admission().cancel_host_operations(
                kinds=None if include_registered else _LLM_RECOVERY_KINDS
            )
            before = await asyncio.to_thread(memory_snapshot)
            if include_registered:
                await prepare_registered_models()
            if not await wait_for_runtime_requests_to_drain():
                raise HTTPException(
                    status_code=409, detail={"code": "runtime_release_work_not_drained"}
                )
            if include_registered:
                await asyncio.to_thread(wait_for_model_work)
            # Already admitted asynchronous work may have queued children while
            # the first preparation was stopping producers. Reconcile after drain.
            failures = await prepare_registered_models() if include_registered else []
            if include_registered:
                await asyncio.to_thread(wait_for_model_work)
            if for_training:
                result = await _release_models(
                    controller,
                    failures,
                    runtime_ids,
                    include_registered=include_registered,
                    for_training=True,
                )
            else:
                result = await _settle_cleanup(
                    _release_all_models(
                        controller,
                        failures,
                        runtime_ids,
                        include_registered=include_registered,
                    )
                )
            result["memory_before"] = before
            result["memory_after"] = await asyncio.to_thread(memory_snapshot)
            return result
        finally:
            finish_runtime_switch(switch_id=gate.switch_id)
