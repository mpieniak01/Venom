# Host runtime admission (API v1)

`venom_core.services.runtime_admission` is the public ownership contract for
optional modules. It contains no laboratory runner, model, scenario, or UI.

## Qualification and startup

Set `RUNTIME_ADMISSION_ENABLED=true` **before starting the API** when enabling an
experiment requiring host-wide exclusivity. Default `false` retains regular
Venom behavior: hooks create no ledger/lock files, and experimental `acquire`
returns `runtime_admission_disabled`. The laboratory has its own independent
`FEATURE_COOPERATION_LAB=false` default.

Supported topology: **one Linux API process, one host runtime namespace**. A
lifetime OS `flock` on `runtime-admission.host.lock` refuses a second API process,
including programmatically configured workers. `WEB_CONCURRENCY` and
`UVICORN_WORKERS` values other than `1` are explicitly unsupported. Other OSes
with admission enabled return `runtime_topology_unsupported`. This concerns the
Venom backend, not the Windows Codex application or its tools.

The ledger is `runtime-admission.sqlite3` under `MEMORY_ROOT`; relative roots
are anchored at the source repository, not the caller's working directory.
Mutations respect `ensure_data_mutation_allowed`. The ledger and host lock are
private files (`0600`); a newly created ledger directory is `0700`. Existing
parent-directory permissions remain unchanged. Symbolic links in the ledger path,
non-regular files and hard-linked ledgers are rejected as `runtime_storage_unsafe`;
read-only observations fail closed without modifying those paths. It stores one lease and
up to 128 operation rows plus a reserved cleanup slot: no prompts, generated text, credentials or
weights. Read-only snapshots create no file, execute no DDL, and work when
mutations are forbidden. Independent direct daemon clients, another installation
with another ledger, and independent GPU workloads are not a qualified exclusive
topology. Admission must be enabled before any consumer starts.

## Single-user scheduling

When admission is enabled, one in-process FIFO serves chat, voice inference,
agent generation, local inference transports, benchmarks and model changes.
An outstanding stream owns its turn until completion or close. Nested transports
share the turn. The queue holds only a kind and timing information, and disappears
with the process. A waiting request is never written to SQLite or replayed on
restart. An operator release invalidates the backlog before draining work.

Up to 32 callers wait for 60 seconds. A synchronous caller on the event loop
fails busy rather than blocking its own owner. Outermost asynchronous generations
have a 300-second deadline. Transport, command and benchmark limits still apply.
A timeout cannot prove daemon termination. A selection change during a wait
rejects stale generation requests. The standalone Academy worker may wait up to
30 seconds for the host to drain, then competes atomically for its existing
exclusive lease. A lease is never preempted by a chat or expired by a timer.

The API supervisor checks the ledger before starting the local model and
periodically thereafter. It defers startup during exclusive ownership. A
reconciliation barrier requires an entirely attributable batch of interrupted
host generations or startup operations of a single kind, no lease, no live request and no active switch. Linux process
lifetime fingerprints distinguish PID reuse. Only registered loopback endpoints
are eligible. The legacy voice operator records the actual inference transport.
Missing or conflicting targets require manual verification. Generation recovery unloads Ollama and checks for resident models and runner
processes. For `runtime_startup`, the owner must have exited and the supervisor
checks for runners without unloading Ollama. Any local Ollama runner can defer
recovery until the next check in 15 seconds. Mixed startup and generation
batches require manual verification. Other local daemon workers must already be stopped. Unknown endpoints,
unverified exits, ambiguous operations and native subprocesses require explicit
recovery. Automatic reconciliation never cancels a user job or resumes training.

Inspect `GET /api/v1/system/models/resources` for `runtime`, `runtime_queue`
and `runtime_recovery`. Queued calls may receive `runtime_queue_full`,
`runtime_queue_timeout`, `runtime_changed_while_waiting` or
`runtime_queue_cancelled` before dispatch. Retry with a fresh selection.

## Public interface

```python
from venom_core.services.runtime_admission import get_runtime_admission

admission = get_runtime_admission()
lease = admission.acquire(
    owner="cooperation_lab", run_id=host_run_id,
    engine=validated_engine, model=immutable_model_reference,
)

async def lifecycle():
    await asyncio.to_thread(adapter.load)
    try:
        return await asyncio.to_thread(adapter.generate)
    finally:
        await asyncio.to_thread(adapter.close)

await lease.run(lifecycle, confirm_quiescent=adapter.is_quiescent)
assert lease.release()
```

Owner, validated model/runtime selection, run ID and lease are host capabilities,
never values delegated to model output or arbitrary browser owner/token fields.
Store public identity only, never the private token. Adapter load/generate use
`with lease.operation(kind="load")` / `with lease.operation():`. Close uses:

```python
with lease.cleanup(confirm_quiescent=self.is_quiescent):
    self.close_owned_worker()  # Owned child only: signal, synchronize and join.
```

A lifecycle delegates one actual operation to its own thread. Two concurrent
generations are refused. Context-manager enter/exit must occur in the same
execution context; do not enter in a load thread and exit in a different thread.
Cleanup is permitted after cancel/quarantine and cannot admit generation. Its
quiescence check also runs when the cleanup body raises: a verified joined worker
clears owned quarantine while preserving that error; an unconfirmed worker remains
quarantined.

`cancel()` prevents subsequent work; it does not terminate a worker or release
ownership. `run(factory)` retains a strong reference to its shielded worker, so
cancelling its HTTP waiter does not release the resource. The factory must await
real child/thread completion. Cancelling an unshielded `to_thread` coroutine
cannot establish thread completion. Adapter token/step/cleanup budgets and actual
CUDA/process completion remain mandatory; socket closure is insufficient.

`release()` is idempotent, returns `False` during active work/quarantine and
rejects foreign capabilities. No TTL frees a lease. A terminal model failure
with a trusted joined/synchronized verifier releases normally. Unknown worker
or transport completion quarantines the resource. Caught nested errors remain
visible to admission rather than silently permitting another experiment.

A terminal HTTP rejection observed by the guarded transport **before yielding
any generation response** carries typed proof bound to that exact operation.
Only HTTP 400/401/403/404/405/413/415/422 qualify; the original HTTP error still
reaches the caller, but rejected work does not leave an orphan admission row.
A status/message raised by a caller or replayed from another operation is not
proof. Every subsequent admitted activity invalidates earlier rejection proof,
including retries nested in the same outer chat operation. HTTP 408/409/429/5xx,
timeouts and errors after an accepted 2xx response
retain quarantine. Error diagnostics sample at most 2048 bytes for 250 ms and
retain fixed reason codes, a prefix hash and size/completeness metadata; raw
upstream body is not copied into the normal-chat trace/browser error.

`lease.recover(confirm_quiescent=host_probe)` or host-admin
`admission.recover(confirm_quiescent=host_probe)` requires a trusted callback.
A UI flag, deadline, closed socket, loaded-model list or `empty_cache()` is not a
verifier. Live local operation rows cannot be erased. Process crash releases
the OS lock but leaves ownership/work rows durable. Restart reports quarantine,
requires actual daemon/worker quiescence and never auto-resumes experiments.

Runtime cleanup matches chat operations to a verified provider and endpoint.
Global cleanup can also recover older rows for metadata-only guards, including
voice decoder selection. In dev and preprod, **Recover LLM** and model release
keep old generation records quarantined when the endpoint is missing. Verifying
the current daemon catalog cannot locate an operation that used an override.
A live owner, a training lease, failed verification or an unrelated operation
keeps its existing protection.

MAF generation, MAF streaming and direct local generation HTTP calls record the provider and effective endpoint
when the target is identifiable. Recovery uses the verified endpoint to
reconcile these records. A successful cleanup leaves no additional uncertain
operation when older records still require attribution. Query strings and
request payloads are excluded from the runtime identity.

Conflicts expose stable `RuntimeAdmissionError.code` / HTTP detail `code`; the
caller translates its UI. `snapshot()` reports availability, owner/run/engine/
model and active-operation count, without the private token.

## Host consumer map

| Consumer | Admission boundary |
| --- | --- |
| Agent chat, Council, skills | MAF completion and stream |
| Simple chat and voice | Existing `runtime_request_guard`, enclosing actual stream |
| Native Ollama | Agent-loop call and operator fallback |
| Summary, translation, local vision and probes | Traffic-controlled local generation/completion/embedding HTTP routes; health/catalog and unrelated HTTP remain available |
| In-process ONNX LLM | Actual generation iterator and close |
| LLM benchmark | Start and full background worker, including direct HTTP streaming |
| Coding benchmark | Reservation before thread creation; real scheduler worker lifetime |
| Model/adapter activation | ModelManager, ModelRegistry and model-switch route |
| Runtime switch/start/stop/restart | Activation routes, LlmServerController and LLM RuntimeController services |
| Eviction / daemon profile | Resource-release, Ollama single-model policy, benchmark preflight and profile mutation |

Training outside the Academy lease, independent non-LLM GPU vision, remote Vast workloads and external
shell/CLI activity are not serialized here. Experiments must budget resident
RAM/VRAM and fail clearly rather than changing the chat model, downloading
weights, killing unrelated work or assuming an empty GPU. Model selection, inference defaults and weights are unchanged.

## Verification and rollback

Tests exercise real `asyncio.to_thread` lifetime, cancellation/late completion,
cleanup, foreign capabilities, real second-process refusal/crash, durable
recovery, read-only observation and existing host entrypoints. No hardware or
robot actuation is part of unit tests.

Rollback: reconcile/stop the owned experiment, disable its module and admission,
then restart the API. Retain the ledger until owned GPU/worker completion is
verified; deleting it must never make active/uncertain work appear free.
