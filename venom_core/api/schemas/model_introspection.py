"""Schemas for model introspection analysis endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ModelIntrospectionAnalyzeRequest(BaseModel):
    """Request for optional live model analysis from Inspector."""

    prompt: str = Field(..., min_length=1, max_length=50000)
    live_analysis_enabled: bool = Field(
        default=False,
        description="Enable live model execution; disabled by default to avoid stack load",
    )
    max_tokens: int | None = Field(default=128, ge=1, le=8192)
    temperature: float | None = Field(default=0.2, ge=0.0, le=2.0)
    top_p: float | None = Field(default=0.9, gt=0.0, le=1.0)
    probe_layer: int | None = Field(default=None, ge=1)
    probe_head: int | None = Field(default=None, ge=0)
    target_output_token_index: int | None = Field(default=None, ge=0, le=8191)


class ModelIntrospectionProbeRequest(BaseModel):
    """Request for probe-level model internals through active multi_runtime."""

    prompt: str = Field(..., min_length=1, max_length=50000)
    mode: Literal["hidden", "attention", "logits", "saliency"] = Field(default="hidden")
    layer_selection: list[int] = Field(default_factory=list, max_length=64)
    head_selection: list[int] = Field(default_factory=list, max_length=32)
    model: str | None = Field(default=None, max_length=512)
    input_token_ids: list[int] | None = Field(
        default=None, min_length=1, max_length=131072
    )
    output_token_ids: list[int] | None = Field(
        default=None, min_length=1, max_length=4096
    )
    top_k: int = Field(default=8, ge=1, le=256)
    target_output_token_index: int | None = Field(
        default=0,
        ge=0,
        le=4095,
        description=(
            "Pozycja tokenu w output_token_ids; bez identyfikatorów kolejność w next-token logits."
        ),
    )
