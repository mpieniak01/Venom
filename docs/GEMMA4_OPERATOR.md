# Gemma 4 operator: explicit variants and GPU training

This release supports `google/gemma-4-E4B-it` and `google/gemma-4-12B-it`
as explicitly selectable decision models and
adds an opt-in execution path through Venom's existing guarded runtime. Model
selection remains available for chat and other tasks. One selected model can
conduct a task without requiring separate classifier, planner or critic models;
Gemma is not a global model lock.

Actual remote training and attachment/activation of a produced adapter are
**separate operator tasks**. This release does not load Gemma weights, certify a
Gemma tool loop or activate any adapter. Tokenizer/mask qualification, GPU
baselines, checkpoint reload and candidate evaluation remain remote work.

## What is available

- A revision-pinned model/loader profile with hashes of the configuration,
  tokenizer, processor and chat template.
- Native tool-call parsing with schema validation and rendering delegated to the
  supplied model chat-template implementation.
- CPU export of canonical dataset splits, preserving selected assistant turns
  and excluding context-only failed demonstrations from supervision.
- Dataset group/content leakage checks and eligibility checks for independently
  verified experience records.
- Runtime evidence comparison across task stages, without claiming GPU readiness.
- Paired diagnostic trial comparison with explicit arm identities and timing on
  shared correctly completed cases.
- An immutable material release that excludes raw holdout records from the
  training payload and binds the payload to the pinned profile.
- An offline sample benchmark with independent filesystem verification and a
  bounded in-process reference executor.
- Explicit export of redacted, reviewed experiences backed by separate evidence
  bytes, with reviewed assistant-turn selection.
- Opt-in `single_model` task dispatch using the selected registered service,
  existing tool guards and authoritative native tool history.
- An explicit trainability guard for this model: an HF repository name alone
  does not mean Venom has a qualified trainer for it.

The existing orchestration, policy and remote-training services remain the
integration points. The CPU preparation path does not implement a second agent executor.
A matching runtime identity is not evidence of a completed tool loop or a trained
model.

## Commands

Run from the repository root with the project environment active and the
Venom Academy package installed. Set `academy_checkout` to the reviewed Academy
checkout to install its optional control dependencies.
The feature imports no Torch/Transformers model runtime during CPU preparation.

```bash
source .venv/bin/activate
academy_checkout=/workspace/academy
python -m pip install -r "$academy_checkout/venom_module_academy/training/locks/requirements-gemma4-operator-control.txt"
venom-academy-gemma4-operator plan
```

The profile defaults to `venom_module_academy/training/profiles/gemma4_operator_profile.json`. Its revision and
metadata hashes are public checkpoint metadata; they do not certify weight
bytes or a locally installed snapshot. To verify an explicitly materialized
snapshot's declared metadata files:

```bash
venom-academy-gemma4-operator verify-snapshot \
  --snapshot data/training/gemma-snapshot \
  --output .venom_runtime/gemma4/snapshot-evidence.json
```

Inputs and evidence outputs are constrained to repository data/training and
.venom_runtime/gemma4. The bundled operator profiles come from Academy.
An operator can explicitly approve an additional absolute root with
GEMMA_OPERATOR_DATA_ROOT (for example an isolated mounted remote workspace).
Symlinked files and parent directories, traversal outside the approved roots and
non-JSON input/output files are rejected. Store a materialized model snapshot
inside an approved data root before verifying it.

Existing evidence outputs are never overwritten. Use a new output path for
each run. This check rejects symlinked files; a Hugging Face cache snapshot must
first be deliberately materialized.

### Material preparation

The input is one JSON object mapping split names to lists of canonical
`messages`/`tools` records. Source versions and their manifests are immutable.
Do not concatenate retained versions as independent corpora.

```bash
venom-academy-gemma4-operator prepare-material \
  --input data/training/gemma-source-splits.json \
  --output data/training/gemma-candidate/material.json
```

The result retains the record targets and a provenance/validation manifest.
It is explicitly not tokenized and not training-ready. A remote qualification
must prove token boundaries, selected-turn masks, EOS and packing with the exact
pinned Gemma tokenizer. A generic assistant-only loss setting is insufficient
for the context-only failed assistant turns in our material.

An experience record needs explicit training consent, redaction, approved review
and a transcript-bound verifier receipt. The model's own success statement is
not such a receipt. No private records or transcripts belong in Git.

### Immutable release and benchmark reference

`freeze-material` validates the same source splits and publishes an immutable
release containing **train and validation only**. A supplied holdout contributes
only its count and hash. Keep the raw reserve separate from remote training
uploads. This does not turn a historical or synthetic reserve into an independent
final benchmark.

```bash
venom-academy-gemma4-operator freeze-material \
  --input data/training/gemma-source-splits.json \
  --output data/training/gemma-candidate/release.json
venom-academy-gemma4-operator qualify-cases \
  --manifest "$academy_checkout/venom_module_academy/training/profiles/gemma4_operator_benchmark/manifest.json" \
  --output .venom_runtime/gemma4/reference-qualification.json
```

The bundled cases are a small synthetic example, not the final evaluation set.
`qualify-cases` checks inventory hashes, executes reference actions in a fresh
temporary workspace and independently compares resulting files with expected
state. The built-in executor supports only the declared in-process fixture
operations; it runs no shell, model or network calls. A supplied Python executor
is trusted code, not an OS sandbox, and does not receive reference actions or
expected results. `REFERENCE_PASS` verifies the fixtures/reference path, never
model accuracy or promotion. Reference failures exit with code 3.

### Selected-model execution

The task API accepts the following optional fields:

```json
{
  "content": "Inspect the current service status and explain the evidence.",
  "agent_mode": "single_model",
  "model_service_id": "local"
}
```

`agent_mode` defaults to `auto`, preserving the existing routes and model chooser.
`model_service_id` is an existing kernel service identifier, not a model name,
URL or new provider configuration; omit it to use the currently selected default
service. Supplying it in `auto` mode is rejected. Switch models through the
existing model configuration/chooser; this path records the actual service/model
used for the task. Forced provider/tool shortcuts are rejected in `single_model`
mode rather than silently ignored.

This mode currently accepts text only. Requests with images or a preferred
language outside `pl/en/de` are rejected. It retains stored session history and
summary but skips generating a new summary, retrieval-model memory enrichment
and lesson enrichment. The selected model receives a fixed language instruction;
a separate translator is not invoked. Completion preserves raw session history
and status without embedding-backed memory upserts, automatic lessons or legacy
LLM-only learning-log entries. Usage is recorded as `SelectedModel`. Reviewed
experience export remains the explicit route into training material. The `auto`
path keeps its existing preprocessing and postprocessing.

Function calling starts disabled for this path. After separately qualifying the
exact service/model tool loop, an operator may list its exact `service_id|model_id`
in `SINGLE_MODEL_TOOL_CALLING_ALLOWLIST`. This setting is a qualification
attestation, not an automatic probe. An unlisted service can answer in text but
is not given tools. Existing runtime permission checks still apply to each
invocation; model proposals are not permission grants.

For the local `gemma4:e4b` tag, select the functions needed by the current
`single_model` task using `model_tools`, for example
`"model_tools": ["FileSkill-read_file"]` in the task JSON. The other available
selections are `FileSkill-list_files` and `FileSkill-file_exists`. The exact
local `service_id|gemma4:e4b` pair must be in
`SINGLE_MODEL_TOOL_CALLING_ALLOWLIST`. An explicit `model_tools` request for an
unqualified service fails with `model_tools_require_qualified_gemma4_e4b`.
Omit the field for text-only tasks. This selection keeps the catalog small and retains the
existing runtime permissions and workspace path validation.

The path uses the existing MAF service and a 30-second execution budget. It
records canonical native calls/results in `context_history.gemma4_operator`.
Failures, cancellation and incomplete capture cannot qualify an experience.
There is no automatic retry of a possibly completed operation. Durable resume
and exactly-once recovery are not claimed by this release.

### Reviewed experience export

Export is an explicit CPU step; a successful task is not automatically a training
sample:

```bash
venom-academy-gemma4-operator export-experience \
  --task data/training/experience/task.json \
  --receipt data/training/experience/review.json \
  --evidence data/training/experience/replay-evidence.json \
  --output data/training/experience/eligible-record.json
```

The source must be a completed saved task with a complete canonical runtime
trace. The receipt must contain:

- `schema_version: 1`, matching `task_id`, canonical `source_task_sha256`,
  `training_consent: true`, `environment_revision`, `record_id`,
  `problem_group` and `language`;
- `redaction` with `status: "reviewed"`, `source_trajectory_sha256`, and a
  `trajectory` containing exactly `messages` and `tools`;
- `review` with `status: "approved"`, a human reviewer identity,
  `trajectory_sha256` and nonempty `selected_assistant_indices`;
- `verification` with `status: "passed"`, `verifier`,
  `trajectory_sha256` and SHA-256 of the separate evidence file.

Canonical hashes use sorted-key compact UTF-8 JSON (see `material.digest`).
The evidence JSON identifies the same task, trajectory and verifier, declares
`kind: "independent_replay"`, `status: "passed"` and includes nonempty named
`checks`, each with `passed: true`. The command hashes the actual evidence
bytes. An external trusted runner must perform that replay; this exporter checks
supplied evidence and does not authenticate its author.

Redaction cannot invent calls or change the tool catalog. Review can select a
subset of original eligible assistant turns; other turns remain context only.
An explicit source training prohibition or evaluation-only split is not
overridden by a receipt. Rejected exports exit with code 4, retain safe reason
codes and omit raw text and training records. No private tasks, receipts or
transcripts belong in Git.

### Runtime evidence

Supported runtime precisions are `bf16` and `nf4`. A request JSON contains exactly `precision`, `backend`, `backend_version` and
`artifact_sha256`. Model, revision, loader, context and metadata hashes come from
the pinned profile. Observation input contains `identity` including `enable_thinking` and optional
`stages`, each with a `stage` name and the same identity fields.

```bash
venom-academy-gemma4-operator readiness \
  --request data/training/gemma-runtime-request.json \
  --observed data/training/gemma-runtime-observed.json \
  --output .venom_runtime/gemma4/runtime-evidence.json
```

Omitting `--observed` returns a prepared expectation. Mismatching evidence exits
nonzero and records the mismatch. Consistent supplied evidence still reports
activation, GPU and tool-loop qualification as false. Artifact hashes in an
observation are attestations from the caller; this command does not inspect
remote weight files or authenticate a remote process.

### Diagnostic comparison

`compare` consumes a JSON object with `identities` (base and adapter) and
`trials`. Both arms must declare the same model/revision, effective precision,
runtime, context, decoding limits, seed, tool/evaluator/benchmark/tokenizer/template hashes and concurrency.
The adapter arm additionally identifies the adapter. Each case must have one
trial per arm; failures and timeouts remain in the report.

```bash
venom-academy-gemma4-operator compare \
  --input data/training/gemma-comparison-input.json \
  --output data/training/gemma-candidate/diagnostic-comparison.json
```

An infrastructure failure retains the report but exits with code 3; a runtime
identity mismatch exits with code 2; malformed input exits with code 1.

This CPU aggregation cannot authorize promotion. Actual measurements require a
separately qualified runner, independent tasks and verifier evidence. Compare
serial and parallel behavior on a fixed subset before using parallel trials for
candidate selection.

## Remote training

Use the [remote training lifecycle](REMOTE_TRAINING.md) and
[Vast startup and recovery procedure](PL/VAST_START_I_ODZYSKIWANIE.md).
Gemma and Granite use separate training workers.

## Two model variants and GPU experiments

Keep local pilot decisions and evaluation evidence in the private experiment
reports; this page describes the supported model contract.

| Variant | Explicit Ollama name | Profile | Native loader / layers |
|---|---|---|---|
| E4B IT | `gemma4:e4b` | `venom_module_academy/training/profiles/gemma4_operator_e4b_profile.json` | `Gemma4ForConditionalGeneration` / 42 |
| 12B IT | `gemma4:12b-it-q4_K_M` | `venom_module_academy/training/profiles/gemma4_operator_profile.json` | `Gemma4UnifiedForConditionalGeneration` / 48 |

Ollama remains the application inference runtime; the operator keeps model choice.
Chat, model cards, voice, benchmarks and Academy show explicit variant names.
A moving legacy Gemma alias resolves only from a unique matching complete
manifest digest and architecture/precision metadata. Without this proof it is
read-only diagnostic state and cannot activate a model. Other providers remain
selectable. The local explicit E4B tag preserves the previously observed E4B
manifest; creating a tag does not retrain or convert its weights.
Each experiment binds its explicit tag/digest to a separately pinned training
checkpoint. Vendor GGUF metadata alone does not prove an HF revision. Merge an
adapter into its exact training base before conversion/import; arbitrary vendor
blob adapter injection remains unqualified.

Training, generation and adapter evaluation require GPU. CPU/disk offload and
silent precision/model changes are rejected. Metadata and dataset validation do
not load the inference model. The initial host search uses at least 24 GB VRAM, 32 GB instance RAM and 100 GB disk;
capacity and throughput require remote measurement. In particular, 12B BF16 LoRA
may require a larger GPU; never silently switch precision.

Private dataset identities, counts and qualification evidence belong in the
local training catalog. For each model variant, validate native tokenization,
excluded-turn masks and EOS behavior against the selected dataset. Packing is
disabled and oversized records fail. Model, loader, template and processor
identities remain separate even when encoded text happens to match.

### Preparation

Existing outputs are immutable. Keep material, proofs and bundles outside Git.

```bash
source .venv/bin/activate
venom-academy-gemma4-operator prepare-corpus \
  --source-root /absolute/private/source-version \
  --destination /absolute/private/new-material

venom-academy-gemma4-operator prepare-session \
  --profile "$academy_checkout/venom_module_academy/training/profiles/gemma4_operator_e4b_profile.json" --precision nf4 \
  --source-root /absolute/private/frozen-material \
  --input /absolute/private/encoded.json \
  --binding /absolute/private/ollama-binding.json \
  --snapshot /absolute/private/model-snapshot \
  --destination /absolute/private/new-session \
  --evaluation-cases /absolute/private/evaluation-manifest.json \
  --run-id reviewed-run --max-updates 100 --max-seconds 3600
```

Use `bf16` for LoRA and the 12B profile/snapshot for 12B. These are four
independent choices, not automatically scheduled jobs. Budgets are explicit
pilot settings. `encode-material --profile ... --input release.json --snapshot
... --output encoded.json` performs native encoding after `freeze-material`.
`bind-ollama` validates explicitly supplied selection and observed metadata.

Session preparation verifies canonical data, encoding, binding, recipe, actual
source hashes and dependencies. Its training ZIP contains only recipe,
encoded train/validation and binding by default. It excludes holdout and
retention answers.
Freeze code before final packaging. Optional report `--output` must be outside
the self-publishing destination and is checked before any artifact creation.

### Authorized remote session

1. Select variant/method and approve the provider run and monetary budget.
2. Use the existing host bootstrap with `--model-profile` and separate roots/
   snapshots per variant; share the qualified interpreter and admission ledger.
   Setup only occurs with explicitly requested `--apply`.
3. Upload `input.zip` and `evaluation.zip` separately with the installed
   `venom-academy-remote-training --host <alias> --remote-root <variant-root>
   --remote-python <qualified-wrapper> upload --bundle <archive>` command.
   Use the same variant root and wrapper for both. Evaluation extracts to
   `<variant-root>/runs/<evaluation.remote_run_id>/input/<manifest_relative>`,
   using the two fields in `preflight.json`; pass that manifest to comparison
   `--cases`. The evaluation run is staged only and must not be started as training.
   Materialize the exact pinned model weights.
4. Run native GPU environment preflight. Check full CUDA placement and measured
   memory before tuning batch/concurrency.
5. Qualify first/resume smoke with sealed evidence from both stages. Use its
   adapter result for paired tool-loop and retention checks; the base arm disables
   the adapter. The comparison runner requires an existing adapter result.
6. Train/resume within budget, seal and collect using the existing supervisor.
7. Compare each final adapter with its own base and matched precision/case identities.
8. Separately collect comparison trials, progress and summaries with hashes;
   adapter collection does not include those output directories.
9. Verify downloaded artifacts before any operator-requested host removal.

Failures retain the host and checkpoints. Attachment/activation is a separate
operator task. Source preparation and mock tests do not certify GPU performance
or model quality. The existing shared hash lock includes the exact vision
dependency closure as well as Torch, Transformers and PEFT.

### Continue on a changed dataset

Prepare a new run with `prepare-session --continue-from <source-result>`.
Use the successful source run's `result` directory or the `payload` directory
from its verified result archive collected with `--include-checkpoint`.
The package includes the sealed source checkpoint, its environment identity,
and its encoded train/validation data so the worker can verify the original
validation probe. Use the same base snapshot and training recipe.

Qualify the new package with the usual smoke stage, then start its train stage.
`--max-updates` is the final global step. To add 33 updates after step 29,
set it to 62. The worker restores the optimizer, global step and RNG, then
starts the new dataset's sampling order at position zero. It records the
source receipt hash in the new run's identity. Ordinary resume uses the
new run's checkpoint, requires its exact fingerprint, and resumes the saved
position in the new sampling order.

## Training stack upgrades and retained checkpoints

New attempts use the dedicated Python 3.14.8 training profile with Torch 2.15.0,
Transformers 5.22.2, PEFT 0.21.2 and bitsandbytes 0.50.2. E4B uses SDPA for
text and eager attention for `audio_config`; its audio tower rejects global
SDPA even during text-only training. Unified 12B retains its SDPA setting.
The exact lock, source hashes and installed versions remain part of execution
identity. An upgraded environment requires a fresh first/resume qualification.

Resume a historical checkpoint with its retained checkout, dependency lock,
interpreter and matching receipts. Do not rewrite its hashes or reuse its
qualification for the upgraded stack. Keep new attempts in separate output
roots. Model loading, updates, save/reload/resume and full-context memory checks
are explicit model qualification, outside code quality gates, pre-push and PR
CI. A passed unit test does not certify E4B/12B training on a 12 GB GPU.

## Public protocol sources

- [Google Gemma 4 prompt format](https://ai.google.dev/gemma/docs/core/prompt-formatting-gemma4)
- [Google Gemma 4 tool calling](https://ai.google.dev/gemma/docs/capabilities/text/function-calling-gemma4)
- [Google Gemma 4 12B IT checkpoint](https://huggingface.co/google/gemma-4-12B-it)

Profile updates must requalify serialization, metadata hashes, masks and runtime
evidence; source-document support is not a hardware qualification.

### First pilot host selection

```bash
source .venv/bin/activate
python scripts/cloud/vast/offers_table.py --training-suite config/gemma4_pilot_host.json
```

This uses the native VM workflow rather than the standalone Axolotl container kit.
Start with separate QLoRA pilots for E4B IT and 12B IT (125 updates, at most
3600 seconds each). Qualify GPU first/resume smoke before either training.
Compare each adapter to its own base on the frozen domain diagnostic cases as
well as the separate retention reserve; record task correctness, tool-call
validity, completion time and failures. The packaged retention reserve alone
does not establish improvement in Venom maintenance tasks.

Collect and hash-check adapters, exact base/revision and tokenizer/processor
identities, receipts and comparison outputs. Local acceptance on the 12 GB RTX
3060 is a separate GPU-only load/generation check in Ollama after merging each
adapter with its exact training base and conversion to the intended GGUF
quantization. Neither this pilot nor vendor GGUF metadata proves arbitrary
adapter injection compatibility. Preserve existing models until acceptance.

### Bootstrap interpreter and image inference

Run the [Academy host bootstrap](https://github.com/mpieniak01/venom-module-academy/blob/main/docs/remote-training-host.md) through Python 3.14.8
with the reviewed Academy and Venom SHAs. Pass `--model-profile` for the
selected Gemma variant and `--snapshot` for the existing verified model
directory named with its pinned revision. Review the plan before adding `--apply`.

Image generation uses CUDA BF16 autocast: NF4 leaves vision LayerNorm weights
in FP32, including the 12B Unified patch embedder. Casting processor pixels
alone does not qualify this mixed-precision path. A failed image evaluation can
be rerun under a new output identity without repeating a sealed text training.
