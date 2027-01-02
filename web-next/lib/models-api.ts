import { apiFetch } from "./api-client";

export interface AdapterInfo {
  adapter_id: string;
  adapter_path: string;
  base_model: string;
  created_at: string;
  training_params: Record<string, unknown>;
  target_runtime?: string | null;
  source_flow?: string | null;
  metadata_status: "canonical" | "metadata_incomplete";
  metadata_reason_code?: string | null;
  is_active: boolean;
}

export interface AdapterAuditItem {
  adapter_id: string;
  adapter_path: string;
  base_model: string;
  canonical_base_model: string;
  trusted_metadata: boolean;
  category: "compatible" | "blocked_unknown_base" | "blocked_mismatch";
  reason_code?: string | null;
  message: string;
  is_active: boolean;
  sources: Array<Record<string, unknown>>;
  manual_repair_hint?: string | null;
}

export interface AdapterAuditResponse {
  count: number;
  adapters: AdapterAuditItem[];
  summary: {
    compatible: number;
    blocked_unknown_base: number;
    blocked_mismatch: number;
  };
  runtime_id?: string | null;
  model_id?: string | null;
}

export interface TrainableModelInfo {
  model_id: string;
  label: string;
  provider: string;
  trainable: boolean;
  reason_if_not_trainable?: string | null;
  recommended: boolean;
  installed_local: boolean;
  source_type: "local" | "cloud";
  cost_tier: "free" | "paid" | "unknown";
  priority_bucket: number;
  runtime_compatibility: Record<string, boolean>;
  recommended_runtime?: string | null;
  canonical_model_id?: string | null;
  aliases?: string[];
  coding_eligible?: boolean;
}

export interface RuntimeCatalogModelInfo {
  activation_supported?: boolean;
  selection_supported?: boolean;
  selection_block_reason?: string;
  selection_block_code?: string;
  display_name?: string;
  digest?: string;
  quantization?: string;
  id: string;
  name: string;
  provider: string;
  runtime_id: string;
  source_type: "local-runtime" | "cloud-api" | "remote";
  active: boolean;
  chat_compatible?: boolean;
  feedback_loop_ready?: boolean;
  feedback_loop_tier?: "primary" | "fallback" | "not_recommended";
  canonical_model_id?: string | null;
  aliases?: string[];
  coding_eligible?: boolean;
  owned_by_runtime?: string | null;
  ownership_status?: "native" | "foreign" | "unknown";
  compatible_runtimes?: string[];
  model_kind?: "base_model" | "adapter_artifact";
  is_adapter_artifact?: boolean;
}

export interface UnifiedModelCatalogResponse {
  active?: {
    model_id?: string | null;
    resolved_model_id?: string | null;
    runtime_id?: string | null;
    active_server?: string | null;
    active_model?: string | null;
  };
  runtimes: Array<{
    runtime_id: string;
    label?: string;
    display_name?: string;
    source_type: "local-runtime" | "cloud-api" | "remote";
    configured: boolean;
    available: boolean;
    status: string;
    reason?: string | null;
    active: boolean;
    models?: RuntimeCatalogModelInfo[];
    adapter_deploy_supported?: boolean;
    adapter_deploy_mode?: string;
    adapter_deploy_reason?: string | null;
    supports_native_training?: boolean;
    supports_adapter_import_safetensors?: boolean;
    supports_adapter_import_gguf?: boolean;
    supports_adapter_runtime_apply?: boolean;
  }>;
  all_models: RuntimeCatalogModelInfo[];
  chat_models: RuntimeCatalogModelInfo[];
  coding_models: RuntimeCatalogModelInfo[];
  runtime_servable_models: RuntimeCatalogModelInfo[];
  trainable_base_models: TrainableModelInfo[];
  inference_only_artifacts: RuntimeCatalogModelInfo[];
  trainable_models: TrainableModelInfo[];
  adapter_catalog: {
    all_adapters: Array<{
      adapter_id: string;
      adapter_path: string;
      base_model: string;
      canonical_base_model_id?: string;
      is_active: boolean;
      created_at?: string | null;
      compatible_runtimes?: string[];
    }>;
    by_runtime: Record<
      string,
      Array<{
        adapter_id: string;
        adapter_path: string;
        base_model: string;
        canonical_base_model_id?: string;
        is_active: boolean;
        created_at?: string | null;
        compatible_runtimes?: string[];
      }>
    >;
    by_runtime_model: Record<
      string,
      Record<
        string,
        Array<{
          adapter_id: string;
          adapter_path: string;
          base_model: string;
          canonical_base_model_id?: string;
          is_active: boolean;
          created_at?: string | null;
          compatible_runtimes?: string[];
        }>
      >
    >;
  };
  selector_flow: string[];
  model_audit?: {
    issues_count?: number;
    issues?: Array<{
      name?: string;
      path?: string;
      source?: string | null;
      reason?: string;
    }>;
  };
}

/**
 * Lista adapterów
 */
export async function listAdapters(): Promise<AdapterInfo[]> {
  return apiFetch<AdapterInfo[]>("/api/v1/models/adapters");
}

export async function auditAdapters(params?: {
  runtime_id?: string;
  model_id?: string;
}): Promise<AdapterAuditResponse> {
  const query = new URLSearchParams();
  if (params?.runtime_id) query.set("runtime_id", params.runtime_id);
  if (params?.model_id) query.set("model_id", params.model_id);
  const queryString = query.toString();
  const url = queryString
    ? `/api/v1/models/adapters/audit?${queryString}`
    : "/api/v1/models/adapters/audit";
  return apiFetch<AdapterAuditResponse>(url);
}

/**
 * Aktywacja adaptera
 */
export async function activateAdapter(params: {
  adapter_id: string;
  adapter_path: string;
  runtime_id?: string;
  model_id?: string;
  deploy_to_chat_runtime?: boolean;
  require_chat_signature?: boolean;
}): Promise<{
  success: boolean;
  message: string;
  deployed?: boolean;
  runtime_id?: string;
  chat_model?: string;
}> {
  return apiFetch<{
    success: boolean;
    message: string;
    deployed?: boolean;
    runtime_id?: string;
    chat_model?: string;
  }>("/api/v1/models/adapters/activate", {
    localAdmin: true,
    method: "POST",
    body: JSON.stringify(params),
  });
}

/**
 * Dezaktywacja adaptera (rollback do modelu bazowego)
 */
export async function deactivateAdapter(params?: {
  deploy_to_chat_runtime?: boolean;
}): Promise<{
  success: boolean;
  message: string;
  rolled_back?: boolean;
  runtime_id?: string;
  chat_model?: string;
}> {
  const query = new URLSearchParams();
  if (typeof params?.deploy_to_chat_runtime === "boolean") {
    query.set("deploy_to_chat_runtime", String(params.deploy_to_chat_runtime));
  }
  const queryString = query.toString();
  const url = queryString
    ? `/api/v1/models/adapters/deactivate?${queryString}`
    : "/api/v1/models/adapters/deactivate";
  return apiFetch<{
    success: boolean;
    message: string;
    rolled_back?: boolean;
    runtime_id?: string;
    chat_model?: string;
  }>(url, {
    localAdmin: true,
    method: "POST",
  });
}

function asArray<T>(value: T[] | undefined | null): T[] {
  return Array.isArray(value) ? value : [];
}

function resolveRuntimeServableModels(catalog: RuntimeOptionsPayload["model_catalog"]) {
  const runtimeServableModels = asArray(catalog?.runtime_servable_models);
  if (runtimeServableModels.length > 0) {
    return runtimeServableModels;
  }
  return asArray(catalog?.chat_models);
}

function resolveTrainableBaseModels(catalog: RuntimeOptionsPayload["model_catalog"]) {
  const trainableBaseModels = asArray(catalog?.trainable_base_models);
  if (trainableBaseModels.length > 0) {
    return trainableBaseModels;
  }
  return asArray(catalog?.trainable_models);
}

function resolveTrainableModels(catalog: RuntimeOptionsPayload["model_catalog"]) {
  const trainableModels = asArray(catalog?.trainable_models);
  if (trainableModels.length > 0) {
    return trainableModels;
  }
  return asArray(catalog?.trainable_base_models);
}

function resolveAdapterCatalog(
  payload: RuntimeOptionsPayload,
): UnifiedModelCatalogResponse["adapter_catalog"] {
  return {
    all_adapters: asArray(payload?.adapter_catalog?.all_adapters),
    by_runtime:
      payload?.adapter_catalog?.by_runtime &&
      typeof payload.adapter_catalog.by_runtime === "object"
        ? payload.adapter_catalog.by_runtime
        : {},
    by_runtime_model:
      payload?.adapter_catalog?.by_runtime_model &&
      typeof payload.adapter_catalog.by_runtime_model === "object"
        ? payload.adapter_catalog.by_runtime_model
        : {},
  };
}

function resolveSelectorFlow(payload: RuntimeOptionsPayload): string[] {
  return asArray(payload?.selector_flow).length > 0
    ? asArray(payload?.selector_flow)
    : ["server", "model", "adapter"];
}

type RuntimeOptionsPayload = {
  active?: {
    model_id?: string | null;
    resolved_model_id?: string | null;
    runtime_id?: string | null;
    active_server?: string | null;
    active_model?: string | null;
  };
  runtimes?: Array<{
    runtime_id: string;
    label?: string;
    display_name?: string;
    source_type: "local-runtime" | "cloud-api" | "remote";
    configured: boolean;
    available: boolean;
    status: string;
    reason?: string | null;
    active: boolean;
    models?: RuntimeCatalogModelInfo[];
    adapter_deploy_supported?: boolean;
    adapter_deploy_mode?: string;
    adapter_deploy_reason?: string | null;
    supports_native_training?: boolean;
    supports_adapter_import_safetensors?: boolean;
    supports_adapter_import_gguf?: boolean;
    supports_adapter_runtime_apply?: boolean;
  }>;
  model_catalog?: {
    all_models?: RuntimeCatalogModelInfo[];
    chat_models?: RuntimeCatalogModelInfo[];
    coding_models?: RuntimeCatalogModelInfo[];
    runtime_servable_models?: RuntimeCatalogModelInfo[];
    trainable_base_models?: TrainableModelInfo[];
    inference_only_artifacts?: RuntimeCatalogModelInfo[];
    trainable_models?: TrainableModelInfo[];
  };
  adapter_catalog?: Partial<UnifiedModelCatalogResponse["adapter_catalog"]>;
  selector_flow?: string[];
  model_audit?: Exclude<UnifiedModelCatalogResponse["model_audit"], undefined>;
};

export async function getUnifiedModelCatalog(): Promise<UnifiedModelCatalogResponse> {
  const payload = await apiFetch<RuntimeOptionsPayload>(
    "/api/v1/system/llm-runtime/options",
  );
  return projectUnifiedModelCatalog(payload);
}

export function projectUnifiedModelCatalog(payload: RuntimeOptionsPayload): UnifiedModelCatalogResponse {
  const catalog = payload?.model_catalog;
  return {
    active:
      payload?.active && typeof payload.active === "object"
        ? payload.active
        : undefined,
    runtimes: Array.isArray(payload?.runtimes) ? payload.runtimes : [],
    all_models: asArray(catalog?.all_models),
    chat_models: asArray(catalog?.chat_models),
    coding_models: asArray(catalog?.coding_models),
    runtime_servable_models: resolveRuntimeServableModels(catalog),
    trainable_base_models: resolveTrainableBaseModels(catalog),
    inference_only_artifacts: asArray(catalog?.inference_only_artifacts),
    trainable_models: resolveTrainableModels(catalog),
    adapter_catalog: resolveAdapterCatalog(payload),
    selector_flow: resolveSelectorFlow(payload),
    model_audit:
      payload?.model_audit && typeof payload.model_audit === "object"
        ? payload.model_audit
        : undefined,
  };
}
