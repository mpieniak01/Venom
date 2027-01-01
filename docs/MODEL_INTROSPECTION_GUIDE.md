# Model Introspection - operational guide

This document describes the `Inspector / Model Introspection` screen in `web-next` and how to read the signals introduced by the 223D/223E implementation work.

Flow Inspector still lives at `/inspector`. Model introspection is a separate screen at `/inspector/model-introspection`.

---

## 1. Purpose

- show the model answer, analysis flow, and mechanistic signals in one place,
- separate answer quality from internals quality,
- make it obvious when introspection is complete vs. when it is falling back,
- keep the UI stable even when probes are unavailable or partial.

## 2. Current state vs target state

| State | What you see | How to interpret it |
|---|---|---|
| transitional / degraded | `internals fallback`, `attention_unavailable`, `saliency_unavailable`, `probe_failed` | The UI is healthy, but probes did not deliver full internals data for this run |
| target / ready | separate `answer verdict` and `internals verdict`, data for `attention`, `saliency`, `logit lens` | Analysis is complete and does not depend on fallback paths |

### Local Gemma 4 E2B profile

The runtime reads local Safetensors from `GEMMA4_AUDIO_CACHE_DIR`. Make sure the isolated Multi Runtime component uses its qualified CUDA interpreter.

On a 12 GiB GPU, enable probes and use the explicit INT4 configuration below after installing the optional pinned `bitsandbytes` dependency from `requirements-maintenance-comparison.txt` in that component (without changing the qualified CUDA dependencies).

```dotenv
GEMMA4_AUDIO_PROBE_ENABLED=true
GEMMA4_AUDIO_PRECISION=int4
GEMMA4_AUDIO_QUANTIZATION_BACKEND=bitsandbytes
GEMMA4_AUDIO_DEVICE_TARGET=cuda
```

Save these settings in `.env.dev`. Change the existing `GEMMA4_AUDIO_PROBE_ENABLED` entry to `true` instead of adding a duplicate; update other existing entries in the same way. Then restart the backend and Multi Runtime so both processes read the new configuration. Check the local stack status and stop plan first; use the supported backend controls (`make api-stop`, then `make api`) and `make multi-runtime-restart` for the daemon. On managed installations use the corresponding stack wrapper and its safety checks.

After both processes have restarted, select `multi_runtime` and the installed `google/gemma-4-E2B-it` through the operator's runtime/model selector, then click **Activate model**.

Check `/v1/daemon/status` on the Multi Runtime endpoint for the loaded target, effective quantization and allocated VRAM before collecting data. The Inspector follows the currently selected model. Other runtime/model combinations expose only the capabilities supported by that active model. Keep the probe token and layer limits appropriate for the available GPU memory.

## 3. Data contract

The view is driven by `analysis_capabilities`.

### 3.1 Runtime / probe readiness

- `probe_profile`
- `probe_enabled`
- `probe_healthy`
- `runtime_supported`
- `endpoint_configured`
- `model_whitelisted`
- `limits.*`:
  - `timeout_seconds`
  - `max_attempts`
  - `max_top_k`
  - `max_layer_count`
  - `max_head_count`
  - `max_prompt_tokens`

### 3.2 Mechanism state

Each mechanism returns an explicit status and reason:

- `attention`
- `saliency`
- `logit_lens`

In practice the UI distinguishes:

- `available`
- `unavailable`
- `probe_failed`
- `probe_unavailable`

Current runtime contract note:

- `multi_runtime` probe supports `hidden`, `attention`, `logits`, and `saliency`.
- `saliency` can still return `saliency_unavailable` for specific runtimes/profiles when native saliency payload is not exposed and fallback/proxy path is used.

## 4. How to read the screen

### 4.1 Answer verdict

This is the answer-quality and grounding signal:

- whether the response is coherent,
- whether it is grounded,
- whether evidence coverage is sufficient.

### 4.2 Internals verdict

This is the separate signal for introspection mechanisms:

- whether runtime and endpoint are ready,
- whether the model is whitelisted,
- whether probes returned data,
- whether the issue is just fallback or a real absence of internals.

### 4.3 Timeline reading

The timeline now separates two paths:

- `answer_path`
- `internals_path`

This helps identify whether a delay is caused by the answer itself or by additional probes.

### 4.4 Interactive presentation layer (249G)

The technical layer in `/inspector/model-introspection` is now presentation-first:

- interactive runtime graph is the default anchor,
- transition and node details are shown in drilldown panels after selection,
- fallback selectors are collapsed by default (`Show selectors`) and only expanded on demand,
- verbose technical payloads (`Technical IDs`, transition narrative text) are optional and hidden behind explicit expand actions.

This reduces duplicated representations of the same data and keeps first-screen focus on graphical interaction.

## 5. When the state is transitional

The state is transitional if:

- runtime reports `supported`, `configured`, `whitelisted`, `enabled`,
- but internals still show `fallback` or `unavailable`,
- or `logit lens` ends with `probe_failed`.

This does not mean the UI failed. It means the control plane is working, but probes for this run did not produce full data.

## 6. Readiness criteria

The phase is only ready when all of the following are true:

- `probe success rate >= 90%` over a 20-run window,
- `first chunk p95 <= 2500 ms`,
- 3 consecutive validation windows pass,
- `answer verdict` and `internals verdict` are clearly separated,
- `analysis_capabilities` shows full runtime/probe readiness or an explicit reason for unavailability,
- pre-commit, lint, typecheck, and component tests are green.

## 7. Common scenarios

### 7.1 `probe budget unknown`

The UI does not yet have a full probe budget snapshot. This is informational, not necessarily a failure.

### 7.2 `attention_unavailable` / `saliency_unavailable`

The mechanism is in fallback state or did not receive data for this run. Check probe readiness and runtime logs.
For `saliency`, also verify whether the active runtime contract supports saliency payloads at all.

### 7.3 `probe_failed`

Logit lens or another probe did not complete successfully. If this repeats, it is no longer a one-off transient.

### 7.4 `internals fallback` with a good answer verdict

This is an expected transitional state. The answer may be correct even while internals are still incomplete.

## 8. Related documents

- [README](../README.md)
- [Frontend Next.js](./FRONTEND_NEXT_GUIDE.md)
- [Dashboard Guide](./DASHBOARD_GUIDE.md)
- [Runtime drift runbook (EN)](./runbooks/model-introspection-runtime-drift.md)
