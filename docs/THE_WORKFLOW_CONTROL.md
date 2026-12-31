# Flows

Open **Flows** at `/workflow-control`. Use the tabs to follow a recorded request, inspect the current configuration or review recent configuration operations.

## Find a request

1. **Executions** opens on the current day in your local time zone. Switch to all available records to include older requests, especially jobs still active after midnight.
2. Search by request text or ID. The counters cover all visible matches in the time range. Select a status to narrow the list and select it again to clear that filter.
3. Pick an execution. The timeline shows steps in recorded order. A successful step can belong to a task that is still running or eventually fails. A pending task can already have routing steps.
4. Select a step to see its time, component, action and available details. The task model belongs to that execution. Open **Inspector** for the same request ID to investigate further.

A conversation, module action or queued task may have no trace. A missing or inaccessible trace cannot be recovered by choosing a different request. When task and trace disagree, refresh before acting.

## Stop a task

**Abort task** applies to one linked task. Check the title and ID before confirming. Cancelling the dialog leaves the task running. The server checks authorization and current queue state again. A running task requires a live cancellation handle.

If a task finishes while the dialog is open, its final result wins. After a timeout, refresh and check the outcome before another attempt. The **Aborted** label requires a structured termination reason. A historical failure with no reason stays a failure.

## Inspect configuration

The configuration tab reads the current runtime, selected effective settings and service statuses independently. A failed section can be retried by refreshing. Runtime IDs that include addresses appear as opaque identifiers.

Check the provider source. An explicit `ACTIVE_PROVIDER` or provider-specific `LLM_SERVICE_TYPE` describes the configured provider. In hybrid mode a local Ollama runtime and Google in `HYBRID_CLOUD_PROVIDER` can coexist. A drift warning refers to the current runtime check. A historical task may legitimately have used another model.

Use `/models` or `/config` to make changes.

## Review change history

Filter configuration operations by outcome. A successful plan means validation succeeded. Check the corresponding apply result to see whether changes took effect. Partial application and rollback have separate meanings.

The history is limited to the control plane audit trail held in the current process, with up to 1,000 entries by default across all resource types. A restart can clear the log. It does not cover every settings edit or task cancellation. The view offers no undo action.

See the [Flows API](WORKFLOW_CONTROL_PLANE_API.md) for request and response contracts.
