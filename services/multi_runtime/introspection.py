"""Measure the text decoder at a particular generation position."""

from __future__ import annotations

import threading
from contextlib import ExitStack, contextmanager
from typing import Any, Iterator, Literal

ProbeMode = Literal["hidden", "attention", "logits", "saliency"]


def _check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("probe_cancelled")


def _text_decoder(model: Any) -> Any:
    base = getattr(model, "model", None)
    decoder = getattr(base, "language_model", base)
    if decoder is None or not hasattr(decoder, "layers"):
        raise RuntimeError("text_decoder_unavailable")
    return decoder


def _token_ids(
    processor: Any,
    prompt: str,
    input_token_ids: list[int] | None,
    output_token_ids: list[int] | None,
    target_index: int,
    max_tokens: int,
    enable_thinking: bool,
) -> tuple[list[int], int | None, bool, str]:
    if input_token_ids is None:
        template = processor.apply_chat_template(
            [{"role": "user", "content": [{"type": "text", "text": prompt}]}],
            add_generation_prompt=True,
            tokenize=True,
            return_dict=True,
            return_tensors="pt",
            **({"enable_thinking": True} if enable_thinking else {}),
        )
        ids = template["input_ids"][0].tolist()
        source = "chat_template"
    else:
        ids = list(input_token_ids)
        source = "generation"
    target_id = None
    if output_token_ids is not None:
        if input_token_ids is None:
            raise RuntimeError("generation_input_ids_required")
        if target_index >= len(output_token_ids):
            raise RuntimeError("generated_token_index_out_of_range")
        ids.extend(output_token_ids[:target_index])
        target_id = output_token_ids[target_index]

    if not ids:
        raise RuntimeError("probe_tokenization_failed")
    truncated = len(ids) > max_tokens
    # Keep the query position and the generated prefix when the context exceeds
    # the probe resource budget. The response explicitly identifies truncation.
    return ids[-max_tokens:], target_id, truncated, source


def _selected_layers(
    requested: list[int], layer_count: int, mode: ProbeMode, max_layers: int
) -> tuple[list[int], list[str]]:
    first = 1 if mode == "attention" else 0
    selected = sorted({layer for layer in requested if first <= layer <= layer_count})
    limits = []
    if len(selected) != len(set(requested)):
        limits.append("unsupported_layers")
    if len(selected) > max_layers:
        limits.append("max_layers")
    if not selected:
        selected = [layer_count]
    return selected[:max_layers], limits


def _slice(tensor: Any, width: int) -> list[float]:
    return tensor[0, -1, :width].detach().float().cpu().tolist()


def _token_name(tokenizer: Any, token_id: int) -> str:
    decoded = tokenizer.convert_ids_to_tokens([token_id])
    return str(decoded[0]) if decoded and decoded[0] is not None else str(token_id)


def extract_logits_top(
    *, logits_vector: Any, top_k: int, tokenizer: Any
) -> list[dict[str, Any]]:
    import torch

    scores = logits_vector.float()
    values, indices = torch.topk(scores, k=min(top_k, scores.numel()))
    log_partition = torch.logsumexp(scores, dim=-1)
    probabilities = (values - log_partition).exp()
    return [
        {
            "token_index": int(token_id),
            "token": _token_name(tokenizer, int(token_id)),
            "score": float(value),
            "probability": float(probability),
        }
        for value, token_id, probability in zip(
            values.tolist(), indices.tolist(), probabilities.tolist(), strict=True
        )
    ]


def _capture_attention(
    weights: Any,
    top_k: int,
    query_index: int,
    max_heads: int,
    requested_heads: list[int],
) -> list[dict[str, Any]]:
    import torch

    if weights is None:
        raise RuntimeError("attentions_unavailable")
    available_heads = int(weights.shape[1])
    selected = requested_heads or list(range(min(max_heads, available_heads)))
    if any(head < 0 or head >= available_heads for head in selected):
        raise RuntimeError("attention_head_out_of_range")
    # Actual weights at the analyzed query position, retaining native head IDs.
    scores = weights[0, selected, -1, :].float()
    values, indices = torch.topk(scores, min(top_k, scores.shape[-1]), dim=-1)
    return [
        {
            "head": head_index,
            "links": [
                {"from_index": query_index, "to_index": token_index, "weight": weight}
                for weight, token_index in zip(row_values, row_indices, strict=True)
            ],
        }
        for head_index, row_values, row_indices in zip(
            selected, values.tolist(), indices.tolist(), strict=True
        )
    ]


def _project_logits(model: Any, decoder: Any, hidden: Any) -> Any:
    # Hidden outputs are captured before final normalization. Apply the same
    # normalization, tied vocabulary head and soft-capping as native generation.
    head = model.get_output_embeddings()
    if not callable(head):
        raise RuntimeError("lm_head_unavailable")
    logits = head(decoder.norm(hidden[:, -1:, :]))[0, -1, :]
    soft_cap = getattr(decoder.config, "final_logit_softcapping", None)
    if soft_cap:
        logits = (logits / soft_cap).tanh() * soft_cap
    return logits.float()


@contextmanager
def _capture_layers(
    *,
    model: Any,
    decoder: Any,
    mode: ProbeMode,
    selected_layers: list[int],
    token_count: int,
    top_k: int,
    width: int,
    max_heads: int,
    requested_heads: list[int],
    tokenizer: Any,
    cancel_event: threading.Event | None,
) -> Iterator[dict[int, dict[str, Any]]]:
    rows: dict[int, dict[str, Any]] = {
        index: {"layer": index} for index in selected_layers
    }

    def check_cancelled(_module: Any, _args: Any) -> None:
        _check_cancelled(cancel_event)

    def capture_hidden(index: int, hidden: Any) -> None:
        if mode == "logits":
            rows[index]["logits_top"] = extract_logits_top(
                logits_vector=_project_logits(model, decoder, hidden),
                top_k=top_k,
                tokenizer=tokenizer,
            )
        else:
            rows[index]["hidden_slice"] = _slice(hidden, width)

    def hook_block(index: int):
        def capture(_module: Any, _args: Any, output: Any) -> None:
            hidden = output[0] if isinstance(output, tuple) else output
            capture_hidden(index, hidden)

        return capture

    def hook_hidden_part(index: int, key: str):
        def capture(_module: Any, _args: Any, output: Any) -> None:
            rows[index][key] = _slice(output, width)

        return capture

    def hook_residual(index: int):
        def capture(_module: Any, args: Any) -> None:
            # Gemma's pre-feedforward layernorm sees the actual residual
            # stream after the attention addition, before the MLP.
            rows[index]["residual_slice"] = _slice(args[0], width)

        return capture

    def hook_attention(index: int):
        def capture(_module: Any, _args: Any, output: Any) -> None:
            rows[index]["heads"] = _capture_attention(
                output[1], top_k, token_count - 1, max_heads, requested_heads
            )

        return capture

    with ExitStack() as stack:
        for index, block in enumerate(decoder.layers, start=1):
            stack.callback(block.register_forward_pre_hook(check_cancelled).remove)
            if index not in rows:
                continue
            if mode == "attention":
                stack.callback(
                    block.self_attn.register_forward_hook(hook_attention(index)).remove
                )
                continue
            stack.callback(block.register_forward_hook(hook_block(index)).remove)
            if mode == "hidden":
                stack.callback(
                    block.mlp.register_forward_hook(
                        hook_hidden_part(index, "mlp_slice")
                    ).remove
                )
                stack.callback(
                    block.pre_feedforward_layernorm.register_forward_pre_hook(
                        hook_residual(index)
                    ).remove
                )
        if 0 in rows:
            stack.callback(
                decoder.embed_tokens.register_forward_hook(hook_block(0)).remove
            )
        yield rows


@contextmanager
def _frozen_parameters(model: Any) -> Iterator[None]:
    """Keep autograd memory for embedding gradients; restore parameter flags."""
    trainable = [
        parameter for parameter in model.parameters() if parameter.requires_grad
    ]
    try:
        for parameter in trainable:
            parameter.requires_grad_(False)
        yield
    finally:
        for parameter in trainable:
            parameter.requires_grad_(True)


def _saliency(
    model: Any,
    decoder: Any,
    input_ids: Any,
    attention_mask: Any,
    token_strings: list[str],
    tokenizer: Any,
    target_id: int | None,
    rank_index: int,
    top_k: int,
    cancel_event: threading.Event | None,
) -> dict[str, Any]:
    import torch

    embeddings = []

    def capture(_module: Any, _args: Any, output: Any) -> Any:
        # Keep the token-ID forward path (Gemma4 PLE requires it), but make
        # embedding activations independent autograd leaves.
        tracked = output.detach().requires_grad_(True)
        embeddings.append(tracked)
        return tracked

    def check_cancelled(_module: Any, _args: Any) -> None:
        _check_cancelled(cancel_event)

    with torch.enable_grad(), _frozen_parameters(model), ExitStack() as stack:
        stack.callback(decoder.embed_tokens.register_forward_hook(capture).remove)
        per_layer_embeddings = getattr(decoder, "embed_tokens_per_layer", None)
        if per_layer_embeddings is not None:
            stack.callback(per_layer_embeddings.register_forward_hook(capture).remove)
        for block in decoder.layers:
            stack.callback(block.register_forward_pre_hook(check_cancelled).remove)

        outputs = model(
            input_ids=input_ids,
            attention_mask=attention_mask,
            use_cache=False,
            logits_to_keep=1,
            return_dict=True,
        )
        logits = outputs.logits[0, -1, :]
        selected_by_rank = target_id is None
        if target_id is None:
            rank_index = min(rank_index, logits.numel() - 1)
            target_id = int(torch.topk(logits, rank_index + 1).indices[rank_index])
        elif not 0 <= target_id < logits.numel():
            raise RuntimeError("generated_token_id_out_of_range")
        _check_cancelled(cancel_event)
        gradients = torch.autograd.grad(logits[target_id], embeddings)
        # Main word and Gemma's per-layer embedding streams are both token
        # inputs. Combine their gradient norms in a common score.
        squared = sum(
            gradient[0].float().square().sum(dim=-1) for gradient in gradients
        )
        scores = squared.sqrt()
        values, indices = torch.topk(scores, min(top_k, scores.numel()))
        return {
            "target_output_token": _token_name(tokenizer, target_id),
            "target_output_token_id": target_id,
            "method": "gradient_norm",
            "token_weights": [
                {
                    "token_index": index,
                    "token": token_strings[index],
                    "weight": weight,
                }
                for weight, index in zip(values.tolist(), indices.tolist(), strict=True)
            ],
            "target_output_token_rank_index": rank_index if selected_by_rank else None,
            "embedding_stream_count": len(embeddings),
        }


@contextmanager
def _attention_backend(decoder: Any, enabled: bool) -> Iterator[None]:
    if not enabled:
        yield
        return
    config = decoder.config
    original = config._attn_implementation
    config._attn_implementation = "eager"
    try:
        yield
    finally:
        config._attn_implementation = original


def run_native_probe(
    *,
    model: Any,
    processor: Any,
    prompt: str,
    mode: ProbeMode,
    requested_layers: list[int],
    top_k: int,
    max_layers: int,
    max_heads: int,
    max_tokens: int,
    width: int,
    target_output_token_index: int = 0,
    input_token_ids: list[int] | None = None,
    output_token_ids: list[int] | None = None,
    requested_heads: list[int] | None = None,
    enable_thinking: bool = False,
    cancel_event: threading.Event | None = None,
) -> tuple[dict[str, Any], list[str], bool]:
    import torch

    _check_cancelled(cancel_event)
    decoder = _text_decoder(model)
    tokenizer = processor.tokenizer
    ids, target_id, truncated, source = _token_ids(
        processor,
        prompt,
        input_token_ids,
        output_token_ids,
        target_output_token_index,
        max_tokens,
        enable_thinking,
    )
    vocab_size = decoder.config.vocab_size
    if target_id is not None and not 0 <= target_id < vocab_size:
        raise RuntimeError("generated_token_id_out_of_range")
    if any(token_id < 0 or token_id >= vocab_size for token_id in ids):
        raise RuntimeError("probe_token_id_out_of_range")
    input_ids = torch.tensor([ids], dtype=torch.long, device=model.device)
    attention_mask = torch.ones_like(input_ids)
    token_strings = tokenizer.convert_ids_to_tokens(ids)
    selected, limits = _selected_layers(
        requested_layers, len(decoder.layers), mode, max_layers
    )
    payload: dict[str, Any] = {
        "query": prompt,
        "mode": mode,
        "layers": [],
        "target_output_token_index": target_output_token_index,
        "target_selection_mode": (
            "generated_token_position" if target_id is not None else "next_token_rank"
        ),
        "tokenization": {
            "token_count": len(ids),
            "tokens_preview": token_strings,
            "truncated": truncated,
            "source": source,
        },
        "layer_index_base": 1,
    }
    if target_id is not None:
        payload["target_output_token_id"] = target_id
        payload["target_output_token"] = _token_name(tokenizer, target_id)

    if mode == "saliency":
        payload.update(
            _saliency(
                model,
                decoder,
                input_ids,
                attention_mask,
                token_strings,
                tokenizer,
                target_id,
                target_output_token_index,
                top_k,
                cancel_event,
            )
        )
        return payload, limits, truncated

    with torch.no_grad(), _attention_backend(decoder, mode == "attention"):
        with _capture_layers(
            model=model,
            decoder=decoder,
            mode=mode,
            selected_layers=selected,
            token_count=len(ids),
            top_k=top_k,
            width=width,
            max_heads=max_heads,
            requested_heads=sorted(set(requested_heads or [])),
            tokenizer=tokenizer,
            cancel_event=cancel_event,
        ) as rows:
            # Invoke the actual model, including Gemma's extra per-layer
            # embeddings and multimodal wrapper for the normal text path.
            model(
                input_ids=input_ids,
                attention_mask=attention_mask,
                use_cache=False,
                logits_to_keep=1,
                return_dict=True,
            )
    _check_cancelled(cancel_event)
    payload["layers"] = list(rows.values())
    if mode == "hidden":
        payload["activation_sources"] = {
            "hidden_slice": "decoder_layer_output",
            "mlp_slice": "decoder_mlp_output",
            "residual_slice": "decoder_pre_feedforward_input",
        }
    return payload, limits, truncated
