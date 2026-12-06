"""Endpointy konfiguracji modeli i capabilities."""

from typing import Any, Optional

from fastapi import APIRouter, HTTPException

from venom_core.api.model_schemas.model_requests import ModelConfigUpdateRequest
from venom_core.api.routes.models_dependencies import get_model_registry
from venom_core.api.routes.models_utils import (
    load_generation_overrides,
    read_ollama_manifest_params,
    read_vllm_generation_config,
    save_generation_overrides,
    validate_generation_params,
)
from venom_core.core import metrics as metrics_module
from venom_core.core.generation_params_adapter import GenerationParamsAdapter
from venom_core.core.model_registry_types import ModelProvider
from venom_core.core.ollama_runtime_probe import probe_ollama_runtime_capabilities
from venom_core.services import vast_chat_model_config
from venom_core.services.llm_runtime_selection import get_active_llm_runtime
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1", tags=["models"])
MODEL_REGISTRY_UNAVAILABLE_DETAIL = "ModelRegistry nie jest dostępny"
SERVER_ERROR_DETAIL = "Błąd serwera"
SERVER_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    500: {"description": SERVER_ERROR_DETAIL}
}
NOT_FOUND_RESPONSES: dict[int | str, dict[str, Any]] = {
    **SERVER_ERROR_RESPONSES,
    404: {"description": "Model nie znaleziony"},
}


def _load_generation_schema(model_registry, model_name: str, *, update_mode: bool):
    capabilities = model_registry.get_model_capabilities(model_name)
    if capabilities is not None and capabilities.generation_schema is not None:
        return capabilities.generation_schema

    from venom_core.core.model_registry import create_default_generation_schema

    if update_mode:
        logger.warning("Brak schematu w manifeście podczas zapisu, używam domyślnego")
    else:
        logger.warning("Brak schematu w manifeście, używam domyślnego")
    return create_default_generation_schema()


def _resolve_runtime_key(runtime: Optional[str]) -> str:
    remote_scope = vast_chat_model_config.scope(runtime)
    if remote_scope is not None:
        return remote_scope
    runtime_info = get_active_llm_runtime()
    provider = runtime if runtime else runtime_info.provider
    return GenerationParamsAdapter.normalize_provider(provider)


def _set_default_if_present(
    schema: dict[str, dict[str, Any]], key: str, value: Any
) -> None:
    if key in schema and value is not None:
        schema[key]["default"] = value


def _apply_ollama_defaults(schema: dict[str, dict[str, Any]], model_name: str) -> None:
    manifest_params = read_ollama_manifest_params(model_name)
    mapped = {
        "temperature": manifest_params.get("temperature"),
        "top_p": manifest_params.get("top_p"),
        "top_k": manifest_params.get("top_k"),
        "repeat_penalty": manifest_params.get("repeat_penalty"),
    }
    num_predict = manifest_params.get("num_predict")
    num_ctx = manifest_params.get("num_ctx")
    mapped["max_tokens"] = num_predict if num_predict is not None else num_ctx
    for key, value in mapped.items():
        _set_default_if_present(schema, key, value)


def _apply_vllm_defaults(schema: dict[str, dict[str, Any]], model_name: str) -> None:
    gen_config = read_vllm_generation_config(model_name)
    mapped = {
        "temperature": gen_config.get("temperature"),
        "top_p": gen_config.get("top_p"),
        "top_k": gen_config.get("top_k"),
        "repeat_penalty": gen_config.get("repetition_penalty"),
        "max_tokens": gen_config.get("max_new_tokens"),
    }
    for key, value in mapped.items():
        _set_default_if_present(schema, key, value)


def _apply_runtime_defaults(
    schema: dict[str, dict[str, Any]], runtime_key: str, model_name: str
) -> None:
    if runtime_key == "ollama":
        _apply_ollama_defaults(schema, model_name)
        return
    if runtime_key == "vllm":
        _apply_vllm_defaults(schema, model_name)


@router.get("/models/{model_name}/capabilities", responses=SERVER_ERROR_RESPONSES)
def get_model_capabilities_endpoint(model_name: str):
    """Pobiera capabilities modelu (wsparcie rol, templaty, etc.)."""
    model_registry = get_model_registry()
    if model_registry is None:
        raise HTTPException(status_code=503, detail=MODEL_REGISTRY_UNAVAILABLE_DETAIL)

    try:
        capabilities = model_registry.get_model_capabilities(model_name)
        if capabilities is None:
            raise HTTPException(
                status_code=404,
                detail=f"Model {model_name} nie znaleziony w manifeście",
            )

        capabilities_dict = {
            "supports_system_role": capabilities.supports_system_role,
            "supports_function_calling": capabilities.supports_function_calling,
            "allowed_roles": capabilities.allowed_roles,
            "prompt_template": capabilities.prompt_template,
            "max_context_length": capabilities.max_context_length,
            "quantization": capabilities.quantization,
        }

        if capabilities.generation_schema:
            capabilities_dict["generation_schema"] = {
                key: param.to_dict()
                for key, param in capabilities.generation_schema.items()
            }

        return {
            "success": True,
            "model_name": model_name,
            "capabilities": capabilities_dict,
        }
    except HTTPException:
        raise
    except Exception:
        logger.exception("Błąd podczas pobierania capabilities")
        raise HTTPException(status_code=500, detail=SERVER_ERROR_DETAIL)


@router.get("/models/{model_name}/runtime-capabilities", responses=NOT_FOUND_RESPONSES)
async def get_model_runtime_capabilities_endpoint(
    model_name: str, runtime: Optional[str] = None
):
    """Pobiera runtime capabilities modelu Ollama na podstawie `/api/show`."""
    if vast_chat_model_config.scope(runtime) is not None:
        import asyncio

        return await asyncio.to_thread(vast_chat_model_config.capabilities, model_name)
    model_registry = get_model_registry()
    if model_registry is None:
        raise HTTPException(status_code=503, detail=MODEL_REGISTRY_UNAVAILABLE_DETAIL)

    try:
        provider = model_registry.providers.get(ModelProvider.OLLAMA)
        if provider is None:
            raise HTTPException(
                status_code=404,
                detail=f"Model {model_name} nie znaleziony w runtime Ollama",
            )

        runtime_capabilities = await probe_ollama_runtime_capabilities(
            client=provider.client,
            model_name=model_name,
            endpoint=provider.endpoint,
        )
        show_probe = runtime_capabilities.probes.get("show") or {}
        if show_probe.get("status") == "failed":
            raise HTTPException(
                status_code=404,
                detail=f"Model {model_name} nie znaleziony w runtime Ollama",
            )
        return {
            "success": True,
            "model_name": model_name,
            "runtime_capabilities": runtime_capabilities.to_dict(),
        }
    except HTTPException:
        raise
    except Exception:
        logger.exception("Błąd podczas pobierania runtime capabilities")
        raise HTTPException(status_code=500, detail=SERVER_ERROR_DETAIL)


@router.get("/models/{model_name}/config", responses=SERVER_ERROR_RESPONSES)
def get_model_config_endpoint(model_name: str, runtime: Optional[str] = None):
    """Pobiera schemat parametrow generacji dla modelu (generation_schema)."""
    model_registry = get_model_registry()
    if model_registry is None:
        raise HTTPException(status_code=503, detail=MODEL_REGISTRY_UNAVAILABLE_DETAIL)

    try:
        generation_schema = (
            vast_chat_model_config.generation_schema(model_name)
            if vast_chat_model_config.scope(runtime) is not None
            else _load_generation_schema(model_registry, model_name, update_mode=False)
        )

        schema = {key: param.to_dict() for key, param in generation_schema.items()}
        runtime_key = _resolve_runtime_key(runtime)
        _apply_runtime_defaults(schema, runtime_key, model_name)
        defaults = {key: spec.get("default") for key, spec in schema.items()}
        overrides = load_generation_overrides().get(runtime_key, {}).get(model_name, {})
        current_values = {**defaults, **overrides}

        return {
            "success": True,
            "model_name": model_name,
            "generation_schema": schema,
            "current_values": current_values,
            "runtime": runtime_key,
        }
    except HTTPException:
        raise
    except Exception:
        logger.exception("Błąd podczas pobierania config")
        raise HTTPException(status_code=500, detail=SERVER_ERROR_DETAIL)


@router.post("/models/{model_name}/config", responses=SERVER_ERROR_RESPONSES)
def update_model_config_endpoint(model_name: str, request: ModelConfigUpdateRequest):
    """Aktualizuje parametry generacji dla modelu (per runtime)."""
    model_registry = get_model_registry()
    if model_registry is None:
        raise HTTPException(status_code=503, detail=MODEL_REGISTRY_UNAVAILABLE_DETAIL)

    try:
        generation_schema = (
            vast_chat_model_config.generation_schema(model_name)
            if vast_chat_model_config.scope(request.runtime) is not None
            else _load_generation_schema(model_registry, model_name, update_mode=True)
        )
        runtime_key = _resolve_runtime_key(request.runtime)

        schema = {key: param.to_dict() for key, param in generation_schema.items()}

        if request.params:
            validated = validate_generation_params(request.params, schema)
        else:
            validated = {}

        overrides = load_generation_overrides()
        overrides.setdefault(runtime_key, {})

        if not validated:
            overrides.get(runtime_key, {}).pop(model_name, None)
        else:
            overrides[runtime_key][model_name] = validated

        update_result = save_generation_overrides(overrides)
        if not update_result.get("success"):
            raise HTTPException(status_code=500, detail=update_result.get("message"))

        logger.info(
            "Zapisano parametry generacji: model=%s runtime=%s keys=%s",
            model_name,
            runtime_key,
            list(validated.keys()),
        )
        collector = metrics_module.metrics_collector
        if collector:
            collector.increment_model_params_update()

        return {
            "success": True,
            "model_name": model_name,
            "runtime": runtime_key,
            "params": validated,
        }
    except HTTPException:
        raise
    except Exception:
        logger.exception("Błąd podczas zapisu config")
        raise HTTPException(status_code=500, detail=SERVER_ERROR_DETAIL)
