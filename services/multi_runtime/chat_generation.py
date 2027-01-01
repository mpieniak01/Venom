"""Request-scoped token telemetry and cooperative cancellation for chat generation."""

from __future__ import annotations

import math
import re
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

TokenRecord = dict[str, Any]
ChunkCallback = Callable[[str, list[TokenRecord]], None]


@dataclass
class ChatGeneration:
    """Capture the token sequence used by generate, with optional live logprobs."""

    include_logprobs: bool = False
    top_logprobs: int = 0
    on_chunk: ChunkCallback | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    input_token_ids: list[int] = field(default_factory=list)
    output_token_ids: list[int] = field(default_factory=list)
    logprobs: list[TokenRecord] = field(default_factory=list)
    finish_reason: str = "stop"
    _text_parts: list[str] = field(default_factory=list, repr=False)
    _pending_scores: deque[Any] = field(default_factory=deque, repr=False)
    _pending_records: list[TokenRecord] = field(default_factory=list, repr=False)

    @property
    def text(self) -> str:
        return "".join(self._text_parts)

    @property
    def usage(self) -> dict[str, int]:
        prompt_tokens = len(self.input_token_ids)
        completion_tokens = len(self.output_token_ids)
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        }

    def metadata(self, model: str) -> dict[str, Any]:
        return {
            "model": model,
            "input_token_ids": self.input_token_ids,
            "output_token_ids": self.output_token_ids,
            "logprobs_source": "generation_logits_before_sampling"
            if self.include_logprobs
            else None,
        }

    def _capture_scores(self, input_ids: Any, scores: Any) -> Any:
        # Transformers applies custom processors before temperature/top-k/top-p
        # warpers. Normalize against the whole vocabulary, never just the top-k.
        self._pending_scores.append(scores[0].detach().float().log_softmax(dim=-1))
        return scores

    def _should_stop(self, input_ids: Any, scores: Any) -> bool:
        return self.cancel_event.is_set()

    @staticmethod
    def _token_payload(tokenizer: Any, token_id: int, logprob: float) -> TokenRecord:
        token = tokenizer.decode(
            [token_id], skip_special_tokens=False, clean_up_tokenization_spaces=False
        )
        convert = getattr(tokenizer, "convert_ids_to_tokens", None)
        raw_token = convert(token_id) if callable(convert) else None
        byte_match = re.fullmatch(r"<0x([0-9A-Fa-f]{2})>", raw_token or "")
        token_bytes = (
            [int(byte_match.group(1), 16)]
            if byte_match
            else list(token.encode("utf-8"))
            if "\ufffd" not in token
            else None
        )
        return {
            "token": token,
            "token_id": token_id,
            "bytes": token_bytes,
            "logprob": logprob if math.isfinite(logprob) else -9999.0,
            "special_token": token_id in tokenizer.all_special_ids,
        }

    def _record_token(self, tokenizer: Any, token_id: int) -> None:
        self.output_token_ids.append(token_id)
        if not self.include_logprobs:
            return

        if not self._pending_scores:
            raise RuntimeError("Generation did not supply scores for the emitted token")
        scores = self._pending_scores.popleft()
        entry = self._token_payload(tokenizer, token_id, float(scores[token_id].item()))
        count = min(self.top_logprobs, scores.numel())
        entry["top_logprobs"] = []
        if count:
            values, indices = scores.topk(count)
            entry["top_logprobs"] = [
                self._token_payload(tokenizer, index, value)
                for value, index in zip(values.tolist(), indices.tolist(), strict=True)
                if math.isfinite(value)
            ]
        self.logprobs.append(entry)
        self._pending_records.append(entry)

    def _emit(self, text: str) -> None:
        self._text_parts.append(text)
        if self.on_chunk is not None and (text or self._pending_records):
            self.on_chunk(text, self._pending_records)
        self._pending_records = []

    def generate_options(self, tokenizer: Any) -> dict[str, Any]:
        from transformers import TextStreamer

        capture = self

        class TokenTelemetryStreamer(TextStreamer):
            def put(self, value: Any) -> None:
                ids = value[0].tolist() if len(value.shape) > 1 else value.tolist()
                if self.next_tokens_are_prompt:
                    capture.input_token_ids.extend(ids)
                else:
                    for token_id in ids:
                        capture._record_token(tokenizer, int(token_id))
                super().put(value)

            def on_finalized_text(self, text: str, stream_end: bool = False) -> None:
                capture._emit(text)

        streamer = TokenTelemetryStreamer(
            tokenizer,
            skip_prompt=True,
            skip_special_tokens=True,
            clean_up_tokenization_spaces=False,
        )
        options: dict[str, Any] = {
            "streamer": streamer,
            "stopping_criteria": [self._should_stop],
        }
        if self.include_logprobs:
            options["logits_processor"] = [self._capture_scores]
        return options

    def finalize(self, model: Any, max_new_tokens: int) -> None:
        eos = getattr(model.generation_config, "eos_token_id", None)
        eos_ids = eos if isinstance(eos, (tuple, list)) else [eos]
        if self.output_token_ids and self.output_token_ids[-1] in eos_ids:
            self.finish_reason = "stop"
        elif len(self.output_token_ids) >= max_new_tokens:
            self.finish_reason = "length"
        self._pending_scores.clear()
