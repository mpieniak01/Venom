"""Endpointy instalacji i wyboru modeli (local models)."""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

import psutil
from fastapi import APIRouter, BackgroundTasks, HTTPException

from venom_core.api.model_schemas.model_requests import (
    ModelInstallRequest,
    ModelSwitchRequest,
)
from venom_core.api.model_schemas.model_validators import validate_model_name_basic
from venom_core.api.routes.models_dependencies import get_model_manager
from venom_core.api.routes.models_utils import (
    infer_model_provider,
    resolve_model_provider,
    resolve_ollama_selection,
    update_last_model,
)
from venom_core.config import SETTINGS
from venom_core.core.model_manager import DEFAULT_MODEL_SIZE_GB
from venom_core.services.config_manager import config_manager
from venom_core.services.feedback_loop_policy import (
    FEEDBACK_LOOP_REQUESTED_ALIAS,
    classify_feedback_loop_tier,
    evaluate_feedback_loop_guard,
    feedback_loop_policy,
    is_feedback_loop_alias,
    resolve_feedback_loop_model,
)
from venom_core.services.llm_runtime_selection import get_active_llm_runtime
from venom_core.services.model_runtime_inventory import (
    annotate_runtime_models,
    runtime_inventory,
)
from venom_core.services.ollama_runtime_policy import enforce_single_loaded_ollama_model
from venom_core.services.runtime_admission import admitted_operation
from venom_core.services.runtime_switch_telemetry import (
    assert_runtime_switch_ownership_token,
    assert_runtime_switch_source_allowed,
    emit_runtime_model_event,
)
from venom_core.utils.llm_runtime import compute_llm_config_hash, probe_runtime_status
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1", tags=["models"])
MODEL_MANAGER_UNAVAILABLE_DETAIL = "ModelManager nie jest dostępny"
GENAI_CONFIG_FILENAME = "genai_config.json"


@dataclass(frozen=True)
class InstallPlan:
    requested_alias: str | None
    resolution_reason: str
    resolved_model_id: str
    install_candidates: list[str]


def _parse_duration_to_seconds(raw: str | None, default_seconds: float) -> float:
    value = str(raw or "").strip().lower()
    if not value:
        return default_seconds
    multiplier = 1.0
    if value.endswith("ms"):
        multiplier = 0.001
        value = value[:-2]
    elif value.endswith("s"):
        multiplier = 1.0
        value = value[:-1]
    elif value.endswith("m"):
        multiplier = 60.0
        value = value[:-1]
    elif value.endswith("h"):
        multiplier = 3600.0
        value = value[:-1]
    try:
        parsed = float(value)
    except ValueError:
        return default_seconds
    if parsed <= 0:
        return default_seconds
    return parsed * multiplier


async def _installed_model_names(model_manager) -> set[str]:
    try:
        models = await model_manager.list_local_models()
    except Exception:
        return set()
    names: set[str] = set()
    for model in models:
        name = str(model.get("name") or "").strip()
        if name:
            names.add(name)
    return names


async def _feedback_loop_primary_allowed(model_manager) -> bool:
    usage_reader = getattr(model_manager, "get_usage_metrics", None)
    vram_total_mb: float | None = None
    if callable(usage_reader):
        try:
            usage = await usage_reader()
            raw_vram = usage.get("vram_total_mb")
            if raw_vram is not None:
                vram_total_mb = float(raw_vram)
        except Exception:
            vram_total_mb = None
    try:
        ram_total_gb = round(float(psutil.virtual_memory().total) / float(1024**3), 2)
    except Exception:
        ram_total_gb = None
    guard = evaluate_feedback_loop_guard(
        model_id=feedback_loop_policy().primary,
        settings=SETTINGS,
        ram_total_gb=ram_total_gb,
        vram_total_mb=vram_total_mb,
    )
    return bool(guard.allowed)


async def _pull_with_retry(
    *,
    model_manager,
    model_name: str,
    max_attempts: int,
    timeout_seconds: float,
    backoff_seconds: float,
) -> bool:
    for attempt in range(1, max_attempts + 1):
        try:
            logger.info(
                "Install attempt %s/%s for model '%s'",
                attempt,
                max_attempts,
                model_name,
            )
            pull_result = await asyncio.wait_for(
                model_manager.pull_model(model_name),
                timeout=timeout_seconds,
            )
            if pull_result:
                logger.info("Install completed for model '%s'", model_name)
                return True
            logger.warning(
                "Install failed for model '%s' on attempt %s/%s",
                model_name,
                attempt,
                max_attempts,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "Install timeout for model '%s' on attempt %s/%s",
                model_name,
                attempt,
                max_attempts,
            )
        except asyncio.CancelledError:
            logger.warning("Install task cancelled for model '%s'", model_name)
            raise
        except Exception as exc:
            logger.warning(
                "Install exception for model '%s' on attempt %s/%s: %s",
                model_name,
                attempt,
                max_attempts,
                exc,
            )
        if attempt < max_attempts and backoff_seconds > 0:
            await asyncio.sleep(backoff_seconds * attempt)
    return False


def _resolve_onnx_runtime_path(model_path: str | None) -> str | None:
    if not model_path:
        return None
    path = Path(model_path)
    if path.is_file() and path.name == GENAI_CONFIG_FILENAME:
        return str(path.parent)
    if path.is_dir():
        direct = path / GENAI_CONFIG_FILENAME
        if direct.exists():
            return str(path)
        matches = sorted(
            path.rglob(GENAI_CONFIG_FILENAME),
            key=lambda p: (len(p.parts), str(p)),
        )
        if matches:
            return str(matches[0].parent)
    return model_path


def _ensure_model_exists(models: list[dict], model_name: str) -> None:
    if any(m["name"] == model_name for m in models):
        return
    raise HTTPException(status_code=404, detail=f"Model {model_name} nie znaleziony")


def _resolve_onnx_runtime_dir(model: dict) -> Path | None:
    raw_path = model.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    resolved = _resolve_onnx_runtime_path(raw_path)
    if not isinstance(resolved, str) or not resolved.strip():
        return None
    path = Path(resolved)
    return path if path.exists() else None


def _read_decoder_filename(config_path: Path) -> tuple[str, str | None]:
    decoder_filename = "model.onnx"
    try:
        payload = json.loads(config_path.read_text("utf-8"))
    except Exception as exc:
        return decoder_filename, f"Nieprawidłowy genai_config.json: {exc}"

    if not isinstance(payload, dict):
        return decoder_filename, None

    model_cfg = payload.get("model")
    if not isinstance(model_cfg, dict):
        return decoder_filename, None

    decoder_cfg = model_cfg.get("decoder")
    if not isinstance(decoder_cfg, dict):
        return decoder_filename, None

    raw_name = decoder_cfg.get("filename")
    if isinstance(raw_name, str) and raw_name.strip():
        decoder_filename = raw_name.strip()
    return decoder_filename, None


def _validate_onnx_chat_compatibility(model: dict) -> tuple[bool, str | None]:
    runtime_dir = _resolve_onnx_runtime_dir(model)
    if runtime_dir is None:
        return False, "Brak ścieżki runtime ONNX lub katalog modelu nie istnieje."
    if not runtime_dir.is_dir():
        return False, "Ścieżka runtime ONNX nie wskazuje katalogu modelu."

    config_path = runtime_dir / GENAI_CONFIG_FILENAME
    if not config_path.exists():
        return False, "Brak genai_config.json w katalogu modelu ONNX."

    decoder_filename, decoder_err = _read_decoder_filename(config_path)
    if decoder_err:
        return False, decoder_err

    decoder_path = runtime_dir / decoder_filename
    if not decoder_path.exists():
        return False, f"Brak pliku dekodera ONNX: {decoder_filename}"
    if not decoder_path.is_file():
        return False, f"Plik dekodera ONNX ma nieprawidłowy typ: {decoder_filename}"
    return True, None


def _annotate_chat_compatibility(models: list[dict]) -> None:
    """Annotate discovered models with chat and activation capabilities before returning them."""
    for model in models:
        provider = str(
            infer_model_provider(model) or model.get("provider") or ""
        ).lower()
        model["provider"] = provider or model.get("provider")

        compatible = provider in {"onnx", "vllm", "ollama"}
        reason: str | None = None
        if provider == "onnx":
            compatible, reason = _validate_onnx_chat_compatibility(model)
        elif provider == "ollama" and model.get("chat_compatible") is False:
            compatible = False
        elif provider == "vllm":
            raw_path = model.get("path")
            if (
                isinstance(raw_path, str)
                and raw_path
                and raw_path.startswith("ollama://")
            ):
                compatible = False
                reason = "Model vLLM wskazuje nieprawidłową ścieżkę typu ollama://."

        model["chat_compatible"] = compatible
        model["chat_block_reason"] = reason
        model["activation_supported"] = compatible and provider in {
            "onnx",
            "vllm",
            "ollama",
        }


def _ensure_model_chat_compatible(model: dict) -> None:
    compatible = model.get("chat_compatible")
    if compatible is False:
        detail = model.get("chat_block_reason") or "Model niezgodny z profilem czatu."
        raise HTTPException(status_code=400, detail=str(detail))


def _ensure_runtime_provider_match(
    *,
    model_name: str,
    models: list[dict],
    active_provider: str,
) -> str | None:
    model_provider = resolve_model_provider(models, model_name)
    if active_provider in {"ollama", "vllm"} and model_provider:
        if model_provider != active_provider:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Model {model_name} należy do {model_provider}, "
                    f"ale aktywny runtime to {active_provider}"
                ),
            )
    return model_provider


def _ensure_registered_version(model_manager, model_name: str) -> None:
    if model_name in model_manager.versions:
        return
    model_manager.register_version(version_id=model_name, base_model=model_name)


def _update_runtime_settings(
    *,
    active_provider: str,
    model_name: str,
    model_path: str | None = None,
) -> None:
    try:
        SETTINGS.LLM_MODEL_NAME = model_name
        SETTINGS.HYBRID_LOCAL_MODEL = model_name
        SETTINGS.ACTIVE_LLM_SERVER = active_provider
        if active_provider == "onnx":
            SETTINGS.LLM_SERVICE_TYPE = "onnx"
            if model_path:
                SETTINGS.ONNX_LLM_MODEL_PATH = model_path
        else:
            SETTINGS.LLM_SERVICE_TYPE = "local"
    except Exception:
        logger.warning("Nie udało się zaktualizować SETTINGS w pamięci.")


def _update_config_for_active_model(
    *,
    active_provider: str,
    model_name: str,
    model_path: str | None = None,
) -> None:
    updates = {
        "LLM_MODEL_NAME": model_name,
        "HYBRID_LOCAL_MODEL": model_name,
        "ACTIVE_LLM_SERVER": active_provider,
    }
    if active_provider == "onnx":
        updates["LLM_SERVICE_TYPE"] = "onnx"
        updates["LAST_MODEL_ONNX"] = model_name
        if model_path:
            updates["ONNX_LLM_MODEL_PATH"] = model_path
    else:
        updates["LLM_SERVICE_TYPE"] = "local"
    config_manager.update_config(updates)
    runtime_info = get_active_llm_runtime()
    endpoint_for_hash = None if active_provider == "onnx" else runtime_info.endpoint
    config_hash = compute_llm_config_hash(
        active_provider, endpoint_for_hash, model_name
    )
    config_manager.update_config({"LLM_CONFIG_HASH": config_hash})
    try:
        SETTINGS.LLM_CONFIG_HASH = config_hash
    except Exception:
        logger.warning("Nie udało się zaktualizować LLM_CONFIG_HASH w SETTINGS.")


def _resolve_provider_bucket(models: List[dict]) -> Dict[str, List[dict]]:
    provider_buckets: Dict[str, List[dict]] = {}

    for model in models:
        provider = infer_model_provider(model) or "vllm"
        model.setdefault("provider", provider)
        provider_buckets.setdefault(provider, []).append(model)

    return provider_buckets


def _feedback_loop_already_installed_response(resolved) -> dict:
    resolved_model_id = str(resolved.resolved_model_id or "").strip()
    return {
        "success": True,
        "already_installed": True,
        "model_name": resolved_model_id,
        "requested_model_alias": resolved.requested_model_alias,
        "resolved_model_id": resolved_model_id,
        "resolution_reason": resolved.resolution_reason,
        "feedback_loop_ready": True,
        "feedback_loop_tier": classify_feedback_loop_tier(resolved_model_id),
        "message": f"Model feedback-loop jest już zainstalowany: {resolved_model_id}",
    }


def _standard_already_installed_response(requested_name: str) -> dict:
    tier = classify_feedback_loop_tier(requested_name)
    return {
        "success": True,
        "already_installed": True,
        "model_name": requested_name,
        "requested_model_alias": None,
        "resolved_model_id": requested_name,
        "resolution_reason": "exact",
        "feedback_loop_ready": tier in {"primary", "fallback"},
        "feedback_loop_tier": tier,
        "message": f"Model {requested_name} jest już zainstalowany",
    }


def _feedback_loop_fallback_candidates(policy) -> list[str]:
    candidates = list(policy.fallbacks)
    if candidates:
        return candidates
    raise HTTPException(
        status_code=400,
        detail=(
            "Brak dostępnych modeli fallback dla feedback-loop przy "
            "aktywnym ograniczeniu zasobów."
        ),
    )


async def _resolve_install_plan(
    *,
    requested_name: str,
    installed_names: set[str],
    model_manager,
) -> tuple[dict | None, InstallPlan]:
    if is_feedback_loop_alias(requested_name):
        policy = feedback_loop_policy()
        primary_allowed = await _feedback_loop_primary_allowed(model_manager)
        resolved = resolve_feedback_loop_model(
            requested_model=requested_name,
            available_models=installed_names,
            prefer_feedback_loop_default=False,
            exact_only=False,
            primary_allowed=primary_allowed,
        )
        if resolved.resolved_model_id and resolved.resolved_model_id in installed_names:
            logger.info(
                "Feedback-loop install skipped (already installed): alias=%s resolved=%s reason=%s",
                resolved.requested_model_alias,
                resolved.resolved_model_id,
                resolved.resolution_reason,
            )
            return _feedback_loop_already_installed_response(resolved), InstallPlan(
                requested_alias=resolved.requested_model_alias,
                resolution_reason=resolved.resolution_reason,
                resolved_model_id=str(resolved.resolved_model_id),
                install_candidates=[str(resolved.resolved_model_id)],
            )

        if primary_allowed:
            candidates = list(policy.candidates)
            resolved_model_id = policy.primary
            resolution_reason = "exact"
        else:
            candidates = _feedback_loop_fallback_candidates(policy)
            resolved_model_id = candidates[0]
            resolution_reason = "resource_guard"
        logger.info(
            "Feedback-loop install plan: alias=%s candidates=%s reason=%s",
            FEEDBACK_LOOP_REQUESTED_ALIAS,
            candidates,
            resolution_reason,
        )
        return None, InstallPlan(
            requested_alias=resolved.requested_model_alias,
            resolution_reason=resolution_reason,
            resolved_model_id=resolved_model_id,
            install_candidates=candidates,
        )

    if requested_name in installed_names:
        return _standard_already_installed_response(requested_name), InstallPlan(
            requested_alias=None,
            resolution_reason="exact",
            resolved_model_id=requested_name,
            install_candidates=[requested_name],
        )

    return None, InstallPlan(
        requested_alias=None,
        resolution_reason="exact",
        resolved_model_id=requested_name,
        install_candidates=[requested_name],
    )


def _install_started_response(*, plan: InstallPlan) -> dict:
    tier = classify_feedback_loop_tier(plan.resolved_model_id)
    return {
        "success": True,
        "message": f"Pobieranie modelu {plan.resolved_model_id} rozpoczęte w tle",
        "model_name": plan.resolved_model_id,
        "requested_model_alias": plan.requested_alias,
        "resolved_model_id": plan.resolved_model_id,
        "resolution_reason": plan.resolution_reason,
        "feedback_loop_ready": tier in {"primary", "fallback"},
        "feedback_loop_tier": tier,
        "install_candidates": plan.install_candidates,
    }


@router.get(
    "/models",
    responses={
        503: {"description": MODEL_MANAGER_UNAVAILABLE_DETAIL},
        500: {"description": "Błąd serwera podczas listowania modeli"},
    },
)
async def list_models():
    """
    Zwraca liste modeli wraz z ich statusem.
    """
    model_manager = get_model_manager()
    if model_manager is None:
        raise HTTPException(status_code=503, detail=MODEL_MANAGER_UNAVAILABLE_DETAIL)

    try:
        models = await model_manager.list_local_models()
        runtime_info = get_active_llm_runtime()
        runtime_snapshot = config_manager.get_runtime_snapshot(mask_secrets=False)
        runtime_config = runtime_snapshot["config"]
        runtime_status, runtime_error = await probe_runtime_status(runtime_info)
        runtime_payload = runtime_info.to_payload()
        runtime_payload["status"] = runtime_status
        if runtime_error:
            runtime_payload["error"] = runtime_error
        runtime_payload["configured_models"] = {
            "local": runtime_snapshot["active_model_id"],
            "hybrid_local": runtime_config.get("HYBRID_LOCAL_MODEL") or None,
            "cloud": runtime_config.get("HYBRID_CLOUD_MODEL") or None,
        }

        resolve_ollama = getattr(model_manager, "_resolve_ollama_tags_url", None)
        ollama_endpoint = (
            resolve_ollama()
            if callable(resolve_ollama)
            else str(
                getattr(SETTINGS, "OLLAMA_ENDPOINT", "") or "http://127.0.0.1:11434"
            )
        )
        observations = await runtime_inventory(
            {
                "ollama": ollama_endpoint,
                "vllm": str(getattr(SETTINGS, "VLLM_ENDPOINT", "") or ""),
                "onnx": str(getattr(SETTINGS, "ONNX_LLM_ENDPOINT", "") or ""),
            }
        )
        annotate_runtime_models(
            models, observations, runtime_info.provider, runtime_info.model_name or ""
        )
        for model in models:
            model_name = str(model.get("name") or "").strip()
            tier = classify_feedback_loop_tier(model_name)
            model["feedback_loop_ready"] = tier in {"primary", "fallback"}
            model["feedback_loop_tier"] = tier

        _annotate_chat_compatibility(models)
        provider_buckets = _resolve_provider_bucket(models)

        return {
            "success": True,
            "models": models,
            "count": len(models),
            "active": runtime_payload,
            "providers": provider_buckets,
            "engine_statuses": observations,
        }
    except Exception as exc:
        logger.error(f"Błąd podczas listowania modeli: {exc}")
        raise HTTPException(status_code=500, detail=f"Błąd serwera: {str(exc)}")


@router.post(
    "/models/install",
    responses={
        503: {"description": MODEL_MANAGER_UNAVAILABLE_DETAIL},
        400: {"description": "Brak miejsca na dysku lub nieprawidłowe dane"},
        500: {"description": "Błąd serwera podczas inicjalizacji instalacji"},
    },
)
async def install_model(
    request: ModelInstallRequest, background_tasks: BackgroundTasks
):
    """
    Uruchamia pobieranie modelu w tle.
    """
    model_manager = get_model_manager()
    if model_manager is None:
        raise HTTPException(status_code=503, detail=MODEL_MANAGER_UNAVAILABLE_DETAIL)

    if not model_manager.check_storage_quota(additional_size_gb=DEFAULT_MODEL_SIZE_GB):
        raise HTTPException(
            status_code=400,
            detail=("Brak miejsca na dysku. Usuń nieużywane modele lub zwiększ limit."),
        )

    try:
        requested_name = str(request.name or "").strip()
        installed_names = await _installed_model_names(model_manager)
        immediate_response, plan = await _resolve_install_plan(
            requested_name=requested_name,
            installed_names=installed_names,
            model_manager=model_manager,
        )
        if immediate_response is not None:
            return immediate_response

        timeout_seconds = _parse_duration_to_seconds(
            getattr(SETTINGS, "OLLAMA_LOAD_TIMEOUT", "10m"),
            default_seconds=600.0,
        )
        max_attempts = max(1, int(getattr(SETTINGS, "OLLAMA_RETRY_MAX_ATTEMPTS", 2)))
        backoff_seconds = max(
            0.0, float(getattr(SETTINGS, "OLLAMA_RETRY_BACKOFF_SECONDS", 0.35))
        )

        async def pull_task():
            logger.info(
                "Install attempt started: requested=%s alias=%s candidates=%s",
                requested_name,
                plan.requested_alias,
                plan.install_candidates,
            )
            for candidate in plan.install_candidates:
                installed_now = await _installed_model_names(model_manager)
                if candidate in installed_now:
                    logger.info(
                        "Install skipped for already installed model: %s", candidate
                    )
                    return
                success = await _pull_with_retry(
                    model_manager=model_manager,
                    model_name=candidate,
                    max_attempts=max_attempts,
                    timeout_seconds=timeout_seconds,
                    backoff_seconds=backoff_seconds,
                )
                if success:
                    logger.info(
                        "Install result success: requested=%s resolved=%s",
                        requested_name,
                        candidate,
                    )
                    return
            logger.error(
                "Install result failure: requested=%s candidates=%s",
                requested_name,
                plan.install_candidates,
            )

        background_tasks.add_task(pull_task)

        return _install_started_response(plan=plan)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Błąd podczas inicjalizacji pobierania modelu: {exc}")
        raise HTTPException(status_code=500, detail=f"Błąd serwera: {str(exc)}")


def _canonical_switch_request(
    request: ModelSwitchRequest, models: list[dict], provider: str
) -> ModelSwitchRequest:
    if provider != "ollama":
        return request
    canonical = resolve_ollama_selection(request.name, models)
    return request.model_copy(update={"name": canonical})


@router.post(
    "/models/switch",
    responses={
        503: {"description": MODEL_MANAGER_UNAVAILABLE_DETAIL},
        404: {"description": "Model nie został znaleziony"},
        400: {"description": "Model niezgodny z aktywnym runtime"},
        500: {"description": "Błąd serwera podczas zmiany modelu"},
    },
)
@admitted_operation("model_switch", mutation=True)
async def switch_model(request: ModelSwitchRequest):
    """
    Zmienia aktywny model dla okreslonej roli.
    """
    model_manager = get_model_manager()
    if model_manager is None:
        raise HTTPException(status_code=503, detail=MODEL_MANAGER_UNAVAILABLE_DETAIL)

    switch_source = assert_runtime_switch_source_allowed(request.switch_source)
    assert_runtime_switch_ownership_token(request.ownership_token)

    try:
        models = await model_manager.list_local_models()
        runtime_info = get_active_llm_runtime()
        active_provider = runtime_info.provider
        request = _canonical_switch_request(request, models, active_provider)
        _ensure_model_exists(models, request.name)
        model_provider = _ensure_runtime_provider_match(
            model_name=request.name,
            models=models,
            active_provider=active_provider,
        )
        selected_model = next(
            (m for m in models if m.get("name") == request.name), None
        )
        if selected_model is None:
            raise HTTPException(
                status_code=404, detail=f"Model {request.name} nie znaleziony"
            )
        _annotate_chat_compatibility(models)
        _ensure_model_chat_compatible(selected_model)
        selected_model_path = (
            str(selected_model.get("path"))
            if selected_model and selected_model.get("path")
            else None
        )
        if active_provider == "onnx":
            selected_model_path = _resolve_onnx_runtime_path(selected_model_path)
        _ensure_registered_version(model_manager, request.name)

        success = model_manager.activate_version(request.name)

        if success:
            _update_runtime_settings(
                active_provider=active_provider,
                model_name=request.name,
                model_path=selected_model_path,
            )
            _update_config_for_active_model(
                active_provider=active_provider,
                model_name=request.name,
                model_path=selected_model_path,
            )
            if model_provider:
                update_last_model(model_provider, request.name)
            emit_runtime_model_event(
                "runtime_model_selected",
                source=switch_source,
                runtime=active_provider,
                model=request.name,
            )
            if active_provider == "ollama":
                try:
                    await enforce_single_loaded_ollama_model(
                        endpoint=getattr(runtime_info, "endpoint", None),
                        selected_model=request.name,
                    )
                except Exception as exc:
                    raise HTTPException(
                        status_code=503,
                        detail="Nie udało się zastosować polityki pojedynczego modelu "
                        f"Ollama: {exc}",
                    ) from exc
            return {
                "success": True,
                "message": f"Model {request.name} został aktywowany",
                "active_model": request.name,
            }

        raise HTTPException(status_code=500, detail="Nie udało się aktywować modelu")

    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Błąd podczas zmiany modelu: {exc}")
        raise HTTPException(status_code=500, detail=f"Błąd serwera: {str(exc)}")


@router.delete(
    "/models/{model_name}",
    responses={
        503: {"description": MODEL_MANAGER_UNAVAILABLE_DETAIL},
        400: {"description": "Nieprawidłowa nazwa modelu lub aktywny model"},
        404: {"description": "Model nie został znaleziony"},
        500: {"description": "Błąd serwera podczas usuwania modelu"},
    },
)
async def delete_model(model_name: str):
    """
    Usuwa model z dysku.
    """
    model_manager = get_model_manager()
    if model_manager is None:
        raise HTTPException(status_code=503, detail=MODEL_MANAGER_UNAVAILABLE_DETAIL)

    try:
        validate_model_name_basic(model_name, max_length=100)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        success = await model_manager.delete_model(model_name)
        if success:
            return {"success": True, "message": f"Model {model_name} został usunięty"}

        if model_manager.active_version and model_name == model_manager.active_version:
            raise HTTPException(
                status_code=400,
                detail="Nie można usunąć aktywnego modelu. Najpierw zmień model.",
            )
        raise HTTPException(
            status_code=404,
            detail=f"Model {model_name} nie znaleziony lub nie można usunąć",
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Błąd podczas usuwania modelu: {exc}")
        raise HTTPException(status_code=500, detail=f"Błąd serwera: {str(exc)}")
