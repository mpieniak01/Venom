"""Shared API schema for local model adapters."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class AdapterInfo(BaseModel):
    """Informacje o adapterze."""

    adapter_id: str
    adapter_path: str
    base_model: str
    created_at: str
    training_params: dict[str, Any] = Field(default_factory=dict)
    target_runtime: str | None = None
    source_flow: str | None = None
    metadata_status: Literal["canonical", "metadata_incomplete"] = "canonical"
    metadata_reason_code: str | None = None
    is_active: bool = False
