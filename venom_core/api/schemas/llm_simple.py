"""Schemas for LLM simple API endpoints."""

from typing import Any, Optional, Self

from pydantic import BaseModel, Field, PrivateAttr, model_validator

from venom_core.contracts.chat import MAX_CHAT_HISTORY_CHARS as MAX_CHAT_HISTORY_CHARS
from venom_core.contracts.chat import MAX_CHAT_MESSAGE_CHARS as MAX_CHAT_MESSAGE_CHARS
from venom_core.contracts.chat import HistoryMessage as HistoryMessage
from venom_core.contracts.chat import NewsHeadline as NewsHeadline
from venom_core.services.chat_policy.studio_calculation_plan import StudioCalculation


class SimpleChatRequest(BaseModel):
    """Request for simple chat streaming."""

    content: str = Field(..., min_length=1, max_length=MAX_CHAT_MESSAGE_CHARS)
    studio_normal: bool = False
    polish_voice: bool = False
    use_notes: bool = False
    material_ids: list[str] = Field(default_factory=list, max_length=4)
    model: Optional[str] = None
    expected_quote_hash: Optional[str] = Field(default=None, max_length=64)
    expected_runtime_id: Optional[str] = Field(default=None, max_length=1024)
    expected_config_hash: Optional[str] = Field(default=None, max_length=128)
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None
    seed: Optional[int] = Field(default=None, strict=True, ge=-(2**63), le=2**63 - 1)
    top_p: Optional[float] = Field(default=None, gt=0.0, le=1.0)
    logprobs: Optional[bool] = None
    top_logprobs: Optional[int] = Field(default=None, ge=0, le=20)
    stream: Optional[bool] = None
    response_format: Optional[dict[str, Any] | str] = None
    format: Optional[dict[str, Any] | str] = None
    tools: Optional[list[dict[str, Any]]] = None
    tool_choice: Optional[dict[str, Any] | str] = None
    think: Optional[bool] = None
    session_id: Optional[str] = None
    history: list[HistoryMessage] = Field(default_factory=list, max_length=200)

    _introspection_exact_model: bool = PrivateAttr(default=False)
    _operator_preference_hint: str = PrivateAttr(default="")
    _studio_default_max_tokens_applied: bool = PrivateAttr(default=False)
    _studio_public_source_evidence: dict[str, str] | None = PrivateAttr(default=None)
    _studio_bill_reply: str | StudioCalculation | None = PrivateAttr(default=None)
    _studio_public_scope_reply: str | None = PrivateAttr(default=None)
    _studio_user_fact_reply: str | None = PrivateAttr(default=None)
    _studio_rss_headlines: tuple[NewsHeadline, ...] = PrivateAttr(default=())

    @model_validator(mode="after")
    def check_history_length(self) -> Self:
        if len(self.history) > 20 and not (self.expected_runtime_id or "").startswith(
            "omni-native-peft-text:"
        ):
            raise ValueError("simple_chat_history_limit")
        return self
