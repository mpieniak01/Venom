# Flows and the workflow control API

[Flows operator guide](THE_WORKFLOW_CONTROL.md) · [Polski](PL/WORKFLOW_CONTROL_PLANE_API.md)

## API used by Flows

Use the console API on the same origin. Execution reads apply history visibility rules before filtering and counting. Configuration and both audit views require operator transport, either loopback or the verified operator proxy. Successful reads use `Cache-Control: private, no-store`.

| Request | Contract |
| --- | --- |
| `GET /api/v1/workflow/executions` | `ExecutionListResponse` contains `items`, `counts`, `total`, `next_cursor`, `as_of` and `active_outside_range`. |
| `GET /api/v1/workflow/executions/{request_id}` | `ExecutionDetail` reads exactly one UUID. It includes the raw task and trace statuses, `display_status`, `termination_reason`, `trace_stale`, ordered steps, available model and error metadata, `task_id`, `can_abort` and `abort_block_reason`. |
| `POST /api/v1/queue/task/{task_id}/abort` | The only write in Flows. Use the linked task UUID after confirmation. The server checks same-origin operator access, mutation policy and queue eligibility again. Re-read the execution and list after each attempt. |
| `GET /api/v1/workflow/configuration` | `FlowConfigurationResponse` returns `as_of`, `active_runtime`, `settings`, `services`, `warnings` and `section_errors`. |
| `GET /api/v1/workflow/control/audit?resource_type=config&view=summary` | `ControlAuditSummaryResponse` returns `entries`, `total_count`, `page` and `page_size`. The control plane keeps up to 1,000 entries in process memory by default. |

### Execution filters and status

- Pass timezone-aware `from` (inclusive) and `to` (exclusive) timestamps. For Today, use both local midnights converted to UTC.
- Send search text as URL-encoded UTF-8 in the `X-Flow-Search` header, up to 128 characters after decoding. Keep it out of query strings and logs.
- Counts follow visibility, search and time filters. The optional `status` then narrows `total` and the page. Supported values are `PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`, `ABORTED`, `LOST`, `UNKNOWN` and `CONFLICT`.
- `limit` defaults to 30 and accepts 1–100. Pass the previous `next_cursor` as `cursor` with unchanged filters. Results sort by creation time and UUID descending.
- A hidden or missing execution returns 404. Invalid filters or UUIDs return 422. Unavailable trace data returns 503.
- Aborted tasks retain the raw status `FAILED` and carry a structured termination reason. A pending task can be stopped before it starts. A processing task requires an active cancellation handle. A failed or timed-out POST must be reconciled before another attempt.

### Configuration and change history

A failed configuration section appears in `section_errors` as `runtime`, `settings` or `services`. Other sections remain available. Provider selection uses an explicit `ACTIVE_PROVIDER`, a provider-specific `LLM_SERVICE_TYPE` or the cloud setting `HYBRID_CLOUD_PROVIDER` in hybrid/cloud modes. The cloud setting alone never triggers `provider_mismatch`. The runtime check reports `runtime_drift` independently. Addresses embedded in runtime IDs are replaced with a stable opaque ID.

The summary includes operation ID, timestamp, actor label, operation type, resource type and ID, result, reason code and duration. Only typed `changes_count`, `dry_run` and `confirm_restart` values may appear in `params`. Tickets and exception messages are omitted. Use `result` to filter by a recorded outcome, including `success`, `failure`, `rejected`, `partial` or `cancelled`. Clients should tolerate new values. A successful `plan` does not imply a successful `apply`.

## Control plane API for existing clients

The remaining paths use the prefix `/api/v1/workflow/control`. These APIs remain available independently of Flows. Use the strict execution endpoint above for request-specific lookups.

## Core Concepts

### Apply Modes

| Mode | Value | Description |
|------|-------|-------------|
| HOT_SWAP | `hot_swap` | Change applied immediately without restart |
| RESTART_REQUIRED | `restart_required` | Change requires service restart to take effect |
| REJECTED | `rejected` | Change was rejected due to validation failure |

### Reason Codes

#### Success Codes
- `success_hot_swap` - Change applied successfully without restart
- `success_restart_pending` - Change applied, restart required to take effect

#### Rejection Codes
- `invalid_configuration` - Configuration is invalid
- `incompatible_combination` - Incompatible component combination
- `dependency_missing` - Required dependency is missing
- `service_unavailable` - Required service is unavailable
- `forbidden_transition` - State transition is not allowed
- `invalid_state` - Current state doesn't allow this operation

#### Validation Codes
- `kernel_runtime_mismatch` - Kernel not compatible with runtime
- `provider_model_mismatch` - Provider doesn't support model
- `embedding_incompatible` - Embedding model incompatible with provider
- `intent_mode_conflict` - Intent mode conflicts with configuration

#### Operation Codes
- `operation_in_progress` - Operation is still running
- `operation_completed` - Operation completed successfully
- `operation_failed` - Operation failed
- `operation_cancelled` - Operation was cancelled

### Resource Types

- `decision_strategy` - Decision routing strategy
- `intent_mode` - Intent classification mode
- `kernel` - Execution kernel type
- `runtime` - Runtime environment
- `provider` - LLM provider
- `embedding_model` - Embedding model type
- `workflow` - Workflow instance
- `config` - General configuration

## Endpoints

### 1. Plan Changes

**Endpoint:** `POST /plan`

Plans configuration changes and validates compatibility before applying.

**Request:**
```json
{
  "changes": [
    {
      "resource_type": "kernel",
      "resource_id": "standard",
      "action": "update",
      "current_value": "standard",
      "new_value": "optimized",
      "metadata": {}
    }
  ],
  "dry_run": false,
  "force": false,
  "metadata": {}
}
```

**Response:**
```json
{
  "execution_ticket": "uuid-here",
  "valid": true,
  "reason_code": "success_restart_pending",
  "compatibility_report": {
    "compatible": true,
    "issues": [],
    "warnings": [],
    "affected_services": ["backend"]
  },
  "planned_changes": [
    {
      "resource_type": "kernel",
      "resource_id": "standard",
      "action": "update",
      "apply_mode": "restart_required",
      "reason_code": "success_restart_pending",
      "message": "Kernel updated, restart required",
      "timestamp": "2024-01-01T00:00:00Z"
    }
  ],
  "hot_swap_changes": [],
  "restart_required_services": ["backend"],
  "rejected_changes": [],
  "estimated_duration_seconds": 1.0
}
```

### 2. Apply Changes

**Endpoint:** `POST /apply`

Applies previously planned changes using execution ticket.

**Request:**
```json
{
  "execution_ticket": "uuid-from-plan",
  "confirm_restart": true,
  "metadata": {}
}
```

**Response:**
```json
{
  "execution_ticket": "uuid-from-plan",
  "apply_mode": "restart_required",
  "reason_code": "success_restart_pending",
  "message": "Changes applied, restart required",
  "applied_changes": [
    {
      "resource_type": "kernel",
      "resource_id": "standard",
      "action": "update",
      "apply_mode": "restart_required",
      "reason_code": "success_restart_pending",
      "message": "Kernel updated",
      "timestamp": "2024-01-01T00:00:00Z"
    }
  ],
  "pending_restart": ["backend"],
  "failed_changes": [],
  "rollback_available": true
}
```

### 3. Get System State

**Endpoint:** `GET /state`

Returns control plane state. A missing target can fall back to another request.

**Query Parameters:**
- `request_id` (optional) - explicit workflow target selector.

Without `request_id`, backend uses selector fallback:
1. latest active request,
2. latest request,
3. no request target.

**Response (shape):**
```json
{
  "system_state": {
    "timestamp": "2026-03-18T12:00:00Z",
    "decision_strategy": "standard",
    "intent_mode": "simple",
    "kernel": "standard",
    "runtime": {},
    "provider": { "active": "ollama" },
    "embedding_model": "sentence-transformers",
    "workflow_status": "running"
  },
  "meta": {
    "timestamp": "2026-03-18T12:00:00Z",
    "request_selector": "latest_active"
  },
  "workflow_target": {
    "request_id": "uuid",
    "task_status": "PROCESSING",
    "workflow_status": "running",
    "runtime_id": "ollama@http://localhost:11434/v1",
    "provider": "ollama",
    "model": "llama3",
    "allowed_operations": ["pause", "cancel", "dry_run"]
  },
  "config_fields": [
    {
      "entity_id": "config:AI_MODE",
      "field": "AI_MODE",
      "key": "AI_MODE",
      "value": "standard",
      "effective_value": "standard",
      "source": "env",
      "editable": true,
      "restart_required": false,
      "affected_services": ["backend"],
      "options": ["standard", "advanced", "heuristic"]
    }
  ],
  "runtime_services": [
    {
      "id": "backend",
      "name": "backend",
      "kind": "backend",
      "status": "running",
      "allowed_actions": ["stop", "restart"],
      "dependencies": []
    }
  ],
  "execution_steps": [
    {
      "id": "uuid:0",
      "component": "intent",
      "action": "classify",
      "status": "ok",
      "timestamp": "2026-03-18T12:00:01Z",
      "details": "..."
    }
  ],
  "graph": {
    "nodes": [],
    "edges": []
  },
  "allowed_actions": ["pause", "cancel", "dry_run", "runtime:backend:restart"],
  "last_operation": null,
  "pending_changes": []
}
```

### 4. Runtime Service Action Gateway

**Endpoint:** `POST /runtime/{service_id}/{action}`

Unified runtime control gateway for actionable services.

Supported actions:
1. `start`
2. `stop`
3. `restart`

### 5. Workflow Operation Gateway

**Endpoint:** `POST /workflow/{request_id}/{operation}`

Unified workflow operation gateway for target request.

Supported operations:
1. `pause`
2. `resume`
3. `cancel`
4. `retry`
5. `dry_run`

### 6. Get Audit Trail

**Endpoint:** `GET /audit`

Requires operator access. The default `view=full` retains operation parameters and can contain execution tickets. Use `view=summary` for the console. An unavailable audit store returns HTTP 500 with `detail.reason_code=AUDIT_UNAVAILABLE`.

**Query Parameters:**
- `operation_type` (optional) - Filter by operation type
- `resource_type` (optional) - Filter by resource type
- `triggered_by` (optional) - Filter by user
- `result` (optional) - Filter by the recorded result
- `page` (optional, default: 1) - Page number
- `page_size` (optional, default: 50) - Results per page, from 1 to 100

**Response:**
```json
{
  "entries": [
    {
      "operation_id": "uuid",
      "timestamp": "2024-01-01T00:00:00Z",
      "triggered_by": "admin",
      "operation_type": "plan",
      "resource_type": "config",
      "resource_id": "system",
      "params": {},
      "result": "success",
      "reason_code": "success_hot_swap",
      "duration_ms": 50.0,
      "error_message": null
    }
  ],
  "total_count": 1,
  "page": 1,
  "page_size": 50
}
```

## Compatibility Matrix

The Control Plane validates compatibility between:

1. **Kernel × Runtime**
   - Standard kernel: python, docker, hybrid
   - Optimized kernel: python, docker
   - Minimal kernel: python only

2. **Runtime × Provider**
   - Python runtime: huggingface, ollama, openai, google
   - Docker runtime: vllm, ollama, huggingface
   - Hybrid runtime: ollama, openai, google

3. **Provider × Model**
   - Each provider supports specific model families
   - Validated during plan phase

4. **Embedding × Provider**
   - sentence-transformers: huggingface, ollama
   - openai-embeddings: openai
   - google-embeddings: google

5. **Intent Mode Requirements**
   - Simple: No embedding required
   - Advanced: Embedding required
   - Expert: Embedding required, larger model

## Workflow

1. **Plan** - Validate changes and get execution ticket
2. **Review** - Check compatibility report and required restarts
3. **Apply** - Execute changes with ticket
4. **Verify** - Check system state and audit trail

## Error Handling

Common control plane responses include
- `200` - Success
- `400` - Invalid request or execution ticket
- `403` - Operator access denied
- `422` - Invalid input
- `500` - Internal server error

Example error response
```json
{
  "detail": "Error message here"
}
```
