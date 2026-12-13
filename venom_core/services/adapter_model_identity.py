"""Canonical identities shared by adapter selection and training metadata."""

GEMMA_3_4B_HF_REPO = "google/gemma-3-4b-it"
UNSLOTH_GEMMA_2_2B_REPO = "unsloth/gemma-2-2b-it"
PHI_35_MINI_CANONICAL = "phi-3.5-mini-instruct"
LLAMA_32_1B_CANONICAL = "llama-3.2-1b-instruct"
LLAMA_32_3B_CANONICAL = "llama-3.2-3b-instruct"
RUNTIME_MODEL_ALIAS_TO_CANONICAL: dict[str, str] = {
    "gemma2:2b": "gemma-2-2b-it",
    "gemma2:latest": "gemma-2-2b-it",
    "google/gemma-2-2b-it": "gemma-2-2b-it",
    UNSLOTH_GEMMA_2_2B_REPO: "gemma-2-2b-it",
    "gemma-2-2b-it": "gemma-2-2b-it",
    "gemma3:latest": "gemma-3-4b-it",
    "gemma3:4b": "gemma-3-4b-it",
    "gemma3:1b": "gemma-3-1b-it",
    GEMMA_3_4B_HF_REPO: "gemma-3-4b-it",
    "google/gemma-3-1b-it": "gemma-3-1b-it",
    "phi3:mini": "phi-3-mini-4k-instruct",
    "phi3:latest": "phi-3-mini-4k-instruct",
    "unsloth/phi-3-mini-4k-instruct": "phi-3-mini-4k-instruct",
    "microsoft/phi-3-mini-4k-instruct": "phi-3-mini-4k-instruct",
    "unsloth/phi-3.5-mini-instruct": PHI_35_MINI_CANONICAL,
    "microsoft/phi-3.5-mini-instruct": PHI_35_MINI_CANONICAL,
    "llama3.2:1b": LLAMA_32_1B_CANONICAL,
    "llama3.2:3b": LLAMA_32_3B_CANONICAL,
    "unsloth/llama-3.2-1b-instruct": LLAMA_32_1B_CANONICAL,
    "unsloth/llama-3.2-3b-instruct": LLAMA_32_3B_CANONICAL,
    "qwen2.5-coder:3b": "qwen/qwen2.5-coder-3b-instruct",
    "qwen2.5-coder:7b": "qwen/qwen2.5-coder-7b-instruct",
}


def canonical_runtime_model_id(model_id: str) -> str:
    normalized = model_id.strip().lower()
    if not normalized:
        return ""
    mapped = RUNTIME_MODEL_ALIAS_TO_CANONICAL.get(normalized)
    if mapped:
        return mapped
    # Runtime ONNX artifacts often carry suffixes like:
    #   gemma-3-4b-it-onnx-build-test / gemma-3-4b-it-onnx-int4
    # Canonicalize them back to their base model family to keep adapter
    # compatibility checks stable across ONNX artifact naming variants.
    onnx_marker_index = normalized.find("-onnx")
    if onnx_marker_index > 0:
        base_candidate = normalized[:onnx_marker_index]
        return RUNTIME_MODEL_ALIAS_TO_CANONICAL.get(base_candidate, base_candidate)
    return normalized


def canonical_adapter_runtime_id(value: str) -> str | None:
    normalized = value.strip().lower()
    if normalized in {"vllm", "ollama", "onnx"}:
        return normalized
    return None
