import { readOpenRouterQuote } from "@/lib/openrouter-chat";
import { isGuardedChatRuntime, isOpenRouterRuntime } from "@/lib/remote-chat";
import { useCallback, useEffect, useMemo, useRef, useSyncExternalStore } from "react";
import { ApiError, apiFetch } from "@/lib/api-client";
import {
  projectUnifiedModelCatalog,
} from "@/lib/models-api";
import { getApiBaseUrl, getLocalAdminApiBaseUrl } from "@/lib/env";
import { VenomWebSocket } from "@/lib/ws-client";
import { normalizeMetricsRequired } from "@/lib/metrics-adapter";
import {
  AutonomyLevel,
  CampaignResponse,
  CostMode,
  FlowTrace,
  GenerationParams,
  GenerationSchema,
  GitStatus,
  GraphFileInfoResponse,
  GraphImpactResponse,
  GraphScanResponse,
  GraphSummary,
  HistoryRequest,
  HistoryRequestDetail,
  LlmActionResponse,
  LlmRuntimeOptionsResponse,
  LlmServerInfo,
  KnowledgeGraph,
  KnowledgeEntriesResponse,
  LearningLogsResponse,
  LessonsResponse,
  LessonsStats,
  Metrics,
  ModelCatalogResponse,
  ModelOperationsResponse,
  ModelsResponse,
  ModelsUsage,
  ModelsUsageResponse,
  ProviderInfo,
  ProvidersResponse,
  ProviderStatusResponse,
  QueueStatus,
  RoadmapResponse,
  RoadmapStatusResponse,
  ServiceStatus,
  Task,
  TokenMetrics,
  FeedbackResponse,
  FeedbackLogsResponse,
  ActiveHiddenPromptsResponse,
  HiddenPromptsResponse,
  ActiveLlmServerResponse,
} from "@/lib/types";
import { mapKnowledgeEntriesToLessons } from "@/lib/knowledge-entries";

export const KNOWLEDGE_GRAPH_LIMIT = Number(process.env.NEXT_PUBLIC_KNOWLEDGE_GRAPH_LIMIT ?? "500");
export const MEMORY_GRAPH_LIMIT = Number(process.env.NEXT_PUBLIC_MEMORY_GRAPH_LIMIT ?? "100");

type PollingState<T> = {
  data: T | null;
  loading: boolean;
  refreshing: boolean;
  error: string | null;
  refresh: () => Promise<void>;
};

const defaultHandleError = (error: unknown): string => {
  if (error instanceof Error) return error.message;
  return "Nie udało się pobrać danych";
};

type PollingSnapshot<T> = {
  data: T | null;
  loading: boolean;
  refreshing: boolean;
  error: string | null;
};

type PollingEntry<T> = {
  state: PollingSnapshot<T>;
  fetcher: () => Promise<T>;
  interval: number;
  listeners: Set<() => void>;
  subscriptions: Map<() => void, { interval: number; fetcher: () => Promise<T> }>;
  onVisibilityChange?: () => void;
  timer?: ReturnType<typeof setInterval>;
  fetching: boolean;
  lastFetchStartedAt?: number;
  inFlight?: Promise<void>;
  refreshRequest?: { after: Promise<void>; promise: Promise<void> };
  suspendedUntil?: number;
};

const pollingRegistry = new Map<string, PollingEntry<unknown>>();
const SERVICE_UNAVAILABLE_CODES = new Set([502, 503, 504]);
type GenerationParamValue = number | string | boolean | null | undefined;
const OFFLINE_BACKOFF_MS = 15000;


function ensureEntry<T>(key: string): PollingEntry<T> {
  const existing = pollingRegistry.get(key);
  if (existing) return existing as PollingEntry<T>;
  const entry: PollingEntry<T> = {
    state: { data: null, loading: true, refreshing: false, error: null },
    fetcher: () => Promise.reject(new Error("Polling entry has no subscriber.")),
    interval: 0,
    listeners: new Set(),
    subscriptions: new Map(),
    fetching: false,
  };
  pollingRegistry.set(key, entry);
  return entry;
}

async function triggerFetch<T>(entry: PollingEntry<T>) {
  if (entry.fetching) return entry.inFlight;
  const now = Date.now();
  if (entry.suspendedUntil && entry.suspendedUntil > now) {
    entry.state = {
      ...entry.state,
      loading: false,
      refreshing: false,
    };
    notifyEntry(entry);
    return;
  }
  let finishFetch!: () => void;
  const inFlight = new Promise<void>((resolve) => { finishFetch = resolve; });
  entry.inFlight = inFlight;
  entry.fetching = true;
  entry.lastFetchStartedAt = Date.now();
  if (entry.state.data === null) {
    entry.state = { ...entry.state, loading: true, refreshing: false };
  } else {
    entry.state = { ...entry.state, refreshing: true };
  }
  notifyEntry(entry);
  try {
    const result = await entry.fetcher();
    entry.state = {
      data: result,
      loading: false,
      refreshing: entry.refreshRequest?.after === inFlight,
      error: null,
    };
    entry.suspendedUntil = undefined;
  } catch (err) {
    let message = defaultHandleError(err);
    if (err instanceof ApiError && SERVICE_UNAVAILABLE_CODES.has(err.status)) {
      entry.suspendedUntil = Date.now() + OFFLINE_BACKOFF_MS;
      message = "API tymczasowo niedostępne (503) – ponowię próbę za 15s.";
    } else {
      entry.suspendedUntil = undefined;
    }
    entry.state = {
      ...entry.state,
      loading: false,
      refreshing: entry.refreshRequest?.after === inFlight,
      error: message,
    };
  } finally {
    entry.fetching = false;
    entry.inFlight = undefined;
    notifyEntry(entry);
    finishFetch();
  }
}

function notifyEntry(entry: PollingEntry<unknown>) {
  const listeners = Array.from(entry.listeners);
  for (const listener of listeners) {
    if (typeof listener !== "function") continue;
    try {
      listener();
    } catch {
      // Ignore listener-level errors to keep polling state updates resilient.
    }
  }
}

function isPollingVisible() {
  return typeof document === "undefined" || document.visibilityState !== "hidden";
}

function startEntryTimer<T>(entry: PollingEntry<T>) {
  if (entry.interval <= 0 || entry.timer || !isPollingVisible()) return;
  entry.timer = setInterval(() => {
    if (isPollingVisible()) return triggerFetch(entry);
  }, entry.interval);
}

function stopEntryTimer<T>(entry: PollingEntry<T>) {
  if (!entry.timer) return;
  clearInterval(entry.timer);
  entry.timer = undefined;
}

function reconcileEntry<T>(entry: PollingEntry<T>) {
  const subscriptions = Array.from(entry.subscriptions.values());
  const intervals = subscriptions.map((subscriber) => subscriber.interval).filter((interval) => interval > 0);
  const interval = intervals.length ? Math.min(...intervals) : 0;
  if (entry.interval !== interval) stopEntryTimer(entry);
  entry.interval = interval;
  if (subscriptions[0]) entry.fetcher = subscriptions[0].fetcher;
  if (!subscriptions.length) {
    stopEntryTimer(entry);
    if (entry.onVisibilityChange) document.removeEventListener("visibilitychange", entry.onVisibilityChange);
    entry.onVisibilityChange = undefined;
    return;
  }
  if (!entry.onVisibilityChange) {
    entry.onVisibilityChange = () => {
      if (!isPollingVisible()) {
        stopEntryTimer(entry);
        return;
      }
      startEntryTimer(entry);
      void triggerFetch(entry);
    };
    document.addEventListener("visibilitychange", entry.onVisibilityChange);
  }
  startEntryTimer(entry);
}

function clearEntrySuspension<T>(entry: PollingEntry<T>) {
  entry.suspendedUntil = undefined;
}

function refreshEntry<T>(entry: PollingEntry<T>): Promise<void> {
  clearEntrySuspension(entry);
  const inFlight = entry.inFlight;
  if (!inFlight) return triggerFetch(entry);
  if (entry.refreshRequest?.after === inFlight) return entry.refreshRequest.promise;

  // A request already in flight may contain a pre-mutation snapshot. Share one
  // follow-up among refreshes waiting for that request, not the stale response.
  const promise = inFlight.then(() => {
    clearEntrySuspension(entry);
    return triggerFetch(entry);
  }).finally(() => {
    if (entry.refreshRequest?.promise === promise) entry.refreshRequest = undefined;
  });
  entry.refreshRequest = { after: inFlight, promise };
  return promise;
}

function usePolling<T>(
  key: string,
  fetcher: () => Promise<T>,
  intervalMs = 5000,
  enabled = true,
): PollingState<T> {
  const pollingDisabled = process.env.NEXT_PUBLIC_DISABLE_API_POLLING === "true" || !enabled;
  const initialState = useMemo<PollingSnapshot<T>>(
    () => ({ data: null, loading: true, refreshing: false, error: null }),
    [],
  );
  const disabledState = useMemo<PollingSnapshot<T>>(
    () => ({ data: null, loading: false, refreshing: false, error: null }),
    [],
  );
  const fetcherRef = useRef(fetcher);
  useEffect(() => { fetcherRef.current = fetcher; }, [fetcher]);

  const subscribe = useCallback(
    (listener: () => void) => {
      if (pollingDisabled || typeof window === "undefined") return () => {};
      const entry = ensureEntry<T>(key);
      const firstSubscriber = entry.subscriptions.size === 0;
      entry.listeners.add(listener);
      entry.subscriptions.set(listener, { interval: intervalMs, fetcher: () => fetcherRef.current() });
      reconcileEntry(entry);
      // No request is issued during render or for a disabled subscriber. All
      // live subscribers share the first fetch and every refresh boundary.
      if (firstSubscriber && isPollingVisible()) void triggerFetch(entry);
      return () => {
        entry.listeners.delete(listener);
        entry.subscriptions.delete(listener);
        reconcileEntry(entry);
      };
    },
    [key, intervalMs, pollingDisabled],
  );
  const getSnapshot = useCallback(
    () => pollingDisabled ? disabledState : (pollingRegistry.get(key)?.state as PollingSnapshot<T> | undefined) ?? initialState,
    [key, pollingDisabled, disabledState, initialState],
  );
  const getServerSnapshot = useCallback(
    () => pollingDisabled ? disabledState : initialState,
    [pollingDisabled, disabledState, initialState],
  );
  const snapshot = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
  const refresh = useCallback(async () => {
    if (pollingDisabled) return;
    const entry = pollingRegistry.get(key) as PollingEntry<T> | undefined;
    if (entry?.subscriptions.size) await refreshEntry(entry);
  }, [key, pollingDisabled]);
  return useMemo(() => ({ ...snapshot, refresh }), [snapshot, refresh]);
}

export function useMetrics(intervalMs = 5000, enabled = true) {
  return usePolling<Metrics>(
    "metrics",
    async () => normalizeMetricsRequired(await apiFetch<Metrics>("/api/v1/metrics")),
    intervalMs,
    enabled,
  );
}

export function useTasks(intervalMs = 5000, enabled = true) {
  return usePolling<Task[]>(
    "tasks",
    () => apiFetch("/api/v1/tasks"),
    intervalMs,
    enabled,
  );
}


export function useHistory(limit = 50, intervalMs = 10000) {
  const snapshot = usePolling<HistoryRequest[]>(
    `history-${limit}`,
    () => apiFetch(`/api/v1/history/requests?limit=${limit}`),
    intervalMs,
  );
  return snapshot;
}

export async function fetchHistoryDetail(requestId: string, signal?: AbortSignal) {
  return apiFetch<HistoryRequestDetail>(`/api/v1/history/requests/${requestId}`, { signal });
}

export async function fetchFlowTrace(requestId: string, signal?: AbortSignal) {
  return apiFetch<FlowTrace>(`/api/v1/flow/${requestId}`, { signal });
}

export async function fetchTaskDetail(taskId: string, signal?: AbortSignal) {
  return apiFetch<Task>(`/api/v1/tasks/${taskId}`, { signal });
}

export function useQueueStatus(intervalMs = 5000, enabled = true) {
  return usePolling<QueueStatus>(
    "queue",
    () =>
      apiFetch("/api/v1/queue/status"),
    intervalMs,
    enabled,
  );
}

export function useServiceStatus(intervalMs = 15000, enabled = true) {
  return usePolling<ServiceStatus[]>(
    "services",
    async () => {
      const data = await apiFetch<ServiceStatus[] | { services?: ServiceStatus[]; status?: string }>(
        "/api/v1/system/services",
      );
      if (!Array.isArray(data) && Array.isArray(data?.services)) {
        return data.services;
      }
      if (Array.isArray(data)) {
        return data;
      }
      return [];
    },
    intervalMs,
    enabled,
  );
}

export function useGraphSummary(intervalMs = 15000) {
  return usePolling<GraphSummary>(
    "graph-summary",
    () => apiFetch("/api/v1/graph/summary"),
    intervalMs,
  );
}

export function useModels(intervalMs = 15000) {
  return usePolling<ModelsResponse>(
    "models",
    () => apiFetch("/api/v1/models"),
    intervalMs,
  );
}

export function useModelTrending(provider: string, intervalMs = 60000) {
  return usePolling<ModelCatalogResponse>(
    `models-trending-${provider}`,
    () => apiFetch(`/api/v1/models/trending?provider=${encodeURIComponent(provider)}`),
    intervalMs,
  );
}

export function useModelCatalog(provider: string, intervalMs = 60000) {
  return usePolling<ModelCatalogResponse>(
    `models-catalog-${provider}`,
    () => apiFetch(`/api/v1/models/providers?provider=${encodeURIComponent(provider)}`),
    intervalMs,
  );
}

export function useModelOperations(limit = 10, intervalMs = 5000) {
  return usePolling<ModelOperationsResponse>(
    `models-operations-${limit}`,
    () => apiFetch(`/api/v1/models/operations?limit=${limit}`),
    intervalMs,
  );
}

export function useGitStatus(intervalMs = 0) {
  return usePolling<GitStatus>(
    "git-status",
    () => apiFetch("/api/v1/git/status"),
    intervalMs,
  );
}

export function useTokenMetrics(intervalMs = 5000) {
  return usePolling<TokenMetrics>(
    "token-metrics",
    () => apiFetch("/api/v1/metrics/tokens"),
    intervalMs,
  );
}

type ModelsUsagePayload = ModelsUsageResponse | ModelsUsage;

export function useModelsUsage(intervalMs = 10000, enabled = true) {
  return usePolling<ModelsUsageResponse>(
    "models-usage",
    async () => {
      const result = await apiFetch<ModelsUsagePayload>("/api/v1/models/usage");
      if ("usage" in result) {
        return result;
      }
      return { usage: result as ModelsUsage };
    },
    intervalMs,
    enabled,
  );
}

export function useLlmServers(intervalMs = 0) {
  return usePolling<LlmServerInfo[]>(
    "llm-servers",
    async () => {
      const dedupeServers = (servers: LlmServerInfo[]) => {
        const seen = new Set<string>();
        const result: LlmServerInfo[] = [];
        for (const server of servers) {
          const name = (server?.name ?? "").toLowerCase().trim();
          if (!name || seen.has(name)) continue;
          seen.add(name);
          result.push(server);
        }
        return result;
      };
      const data = await apiFetch<{ servers?: LlmServerInfo[] } | LlmServerInfo[]>(
        "/api/v1/system/llm-servers",
      );
      if (Array.isArray(data)) {
        return dedupeServers(data);
      }
      if (Array.isArray(data?.servers)) {
        return dedupeServers(data.servers);
      }
      return [];
    },
    intervalMs,
  );
}

// A single subscription per tab invalidates the shared runtime queries. Timers
// remain a low-frequency fallback for missed events and external stack changes.
let runtimeEventUsers = 0;
let runtimeEventSocket: VenomWebSocket | undefined;
let runtimeEventTimer: ReturnType<typeof setTimeout> | undefined;
let runtimeRefreshPending = false;
let runtimeCatalogDirty = false;
let runtimeEventReceivedAt = 0;

function flushRuntimeRefresh() {
  if (!runtimeRefreshPending || !isPollingVisible()) return;
  if (runtimeEventTimer) clearTimeout(runtimeEventTimer);
  runtimeEventTimer = undefined;
  runtimeRefreshPending = false;
  const keys = runtimeCatalogDirty
    ? ["llm-servers-active", "llm-runtime-options"]
    : ["llm-servers-active"];
  runtimeCatalogDirty = false;
  for (const key of keys) {
    const entry = pollingRegistry.get(key);
    if (entry?.subscriptions.size && (entry.lastFetchStartedAt ?? 0) <= runtimeEventReceivedAt) {
      void refreshEntry(entry);
    }
  }
}

function scheduleRuntimeRefresh(includeCatalog: boolean) {
  runtimeRefreshPending = true;
  runtimeCatalogDirty ||= includeCatalog;
  runtimeEventReceivedAt = Date.now();
  if (runtimeEventTimer) return;
  runtimeEventTimer = setTimeout(() => {
    runtimeEventTimer = undefined;
    flushRuntimeRefresh();
  }, 200);
}

function useRuntimeEvents() {
  useEffect(() => {
    if (typeof WebSocket === "undefined" ||
        process.env.NEXT_PUBLIC_DISABLE_API_POLLING === "true" ||
        process.env.NEXT_PUBLIC_DISABLE_WS_EVENTS === "true") return;
    runtimeEventUsers += 1;
    if (!runtimeEventSocket) {
      let needsRefresh = false;
      runtimeEventSocket = new VenomWebSocket("/ws/events", payload => {
        const event = payload as { type?: string; data?: { phase?: string } } | null;
        if (event?.type === "RUNTIME_STATE_CHANGED") {
          scheduleRuntimeRefresh(event.data?.phase !== "switching");
        }
      }, connected => {
        if (!connected) {
          needsRefresh = true;
          return;
        }
        if (needsRefresh) scheduleRuntimeRefresh(true);
      });
      document.addEventListener("visibilitychange", flushRuntimeRefresh);
      runtimeEventSocket.connect();
    }
    return () => {
      runtimeEventUsers -= 1;
      if (runtimeEventUsers !== 0) return;
      document.removeEventListener("visibilitychange", flushRuntimeRefresh);
      runtimeEventSocket?.disconnect();
      runtimeEventSocket = undefined;
      if (runtimeEventTimer) clearTimeout(runtimeEventTimer);
      runtimeEventTimer = undefined;
      runtimeRefreshPending = false;
      runtimeCatalogDirty = false;
    };
  }, []);
}

export function useLlmRuntimeOptions(intervalMs = 120000) {
  useRuntimeEvents();
  return usePolling<LlmRuntimeOptionsResponse>(
    "llm-runtime-options",
    async () => {
      const data = await apiFetch<LlmRuntimeOptionsResponse>("/api/v1/system/llm-runtime/options");
      const catalog = data?.model_catalog;
      return {
        ...data,
        runtimes: Array.isArray(data?.runtimes) ? data.runtimes : [],
        model_catalog: {
          ...catalog,
          all_models: Array.isArray(catalog?.all_models) ? catalog.all_models : [],
          chat_models: Array.isArray(catalog?.chat_models) ? catalog.chat_models : [],
          coding_models: Array.isArray(catalog?.coding_models) ? catalog.coding_models : [],
          trainable_models: Array.isArray(catalog?.trainable_models)
            ? catalog.trainable_models
            : [],
        },
        adapter_catalog: {
          all_adapters: Array.isArray(data?.adapter_catalog?.all_adapters)
            ? data.adapter_catalog.all_adapters
            : [],
          by_runtime:
            data?.adapter_catalog?.by_runtime &&
            typeof data.adapter_catalog.by_runtime === "object"
              ? data.adapter_catalog.by_runtime
              : {},
          by_runtime_model:
            data?.adapter_catalog?.by_runtime_model &&
            typeof data.adapter_catalog.by_runtime_model === "object"
              ? data.adapter_catalog.by_runtime_model
              : {},
        },
        selector_flow: Array.isArray(data?.selector_flow)
          ? data.selector_flow
          : ["server", "model", "adapter"],
        model_audit:
          data?.model_audit && typeof data.model_audit === "object"
            ? data.model_audit
            : undefined,
      };
    },
    intervalMs,
  );
}

export function useUnifiedModelCatalog(intervalMs = 120000) {
  const options = useLlmRuntimeOptions(intervalMs);
  const data = useMemo(() => options.data ? projectUnifiedModelCatalog(options.data) : null, [options.data]);
  return useMemo(() => ({ ...options, data }), [options, data]);
}

export function useActiveLlmServer(intervalMs = 60000) {
  useRuntimeEvents();
  return usePolling<ActiveLlmServerResponse>(
    "llm-servers-active",
    () => apiFetch("/api/v1/system/llm-servers/active"),
    intervalMs,
  );
}

export type ModelResourcesMemory = {
  rss_mib: number;
  gpu: { index: number; used_mib: number; total_mib: number }[];
};
export type ModelResourcesResult = {
  status: string;
  released: boolean;
  memory_before: ModelResourcesMemory;
  memory_after: ModelResourcesMemory;
  runtimes: { runtime: string; verified: boolean; state: string }[];
};

export function useModelResources() {
  return usePolling<{ memory: ModelResourcesMemory }>(
    "model-resources", () => apiFetch("/api/v1/system/models/resources"), 5000,
  );
}
export function releaseAllModelResources(scope: "all" | "llm" = "all") {
  return apiFetch<ModelResourcesResult>(scope === "llm" ? "/api/v1/system/models/recover-llm" : "/api/v1/system/models/release", { method: "POST", localAdmin: true });
}

export async function setActiveLlmServer(serverName: string, model?: string) {
  return apiFetch<ActiveLlmServerResponse>("/api/v1/system/llm-servers/active", {
    method: "POST",
    body: JSON.stringify({ server_name: serverName, model }),
  });
}

export async function setActiveLlmRuntime(provider: string, model?: string) {
  return apiFetch<ActiveLlmServerResponse>("/api/v1/system/llm-runtime/active", {
    method: "POST",
    body: JSON.stringify({ provider, model }),
  });
}

export async function controlLlmServer(
  serverName: string,
  action: "start" | "stop" | "restart",
) {
  return apiFetch<LlmActionResponse>(
    `/api/v1/system/llm-servers/${serverName}/${action}`,
    { method: "POST" },
  );
}

export async function unloadAllModels() {
  return apiFetch<{ success: boolean; message: string }>(
    "/api/v1/models/unload-all",
    { method: "POST" },
  );
}

export function useCostMode(intervalMs = 15000, enabled = true) {
  return usePolling<CostMode>(
    "cost-mode",
    () => apiFetch("/api/v1/system/cost-mode"),
    intervalMs,
    enabled,
  );
}

export function useAutonomyLevel(intervalMs = 15000, enabled = true) {
  return usePolling<AutonomyLevel>(
    "autonomy-level",
    () => apiFetch("/api/v1/system/autonomy"),
    intervalMs,
    enabled,
  );
}

export function useKnowledgeGraph(limit = KNOWLEDGE_GRAPH_LIMIT, intervalMs = 20000) {
  return usePolling<KnowledgeGraph>(
    `knowledge-graph-${limit}`,
    () => apiFetch(`/api/v1/knowledge/graph?limit=${limit}`),
    intervalMs,
  );
}

export function useKnowledgeGraphView(
  {
    limit = KNOWLEDGE_GRAPH_LIMIT,
    view = "full",
    seedId,
    maxHops,
    includeIsolates = true,
    limitNodes,
  }: {
    limit?: number;
    view?: "overview" | "focus" | "full";
    seedId?: string;
    maxHops?: number;
    includeIsolates?: boolean;
    limitNodes?: number;
  },
  intervalMs = 20000,
) {
  const params = new URLSearchParams();
  params.set("limit", String(limit));
  if (view !== "full") params.set("view", view);
  if (seedId) params.set("seed_id", seedId);
  if (typeof maxHops === "number") params.set("max_hops", String(maxHops));
  if (!includeIsolates) params.set("include_isolates", "false");
  if (typeof limitNodes === "number") params.set("limit_nodes", String(limitNodes));
  const key = `knowledge-graph-v2-${params.toString()}`;
  return usePolling<KnowledgeGraph>(
    key,
    () => apiFetch(`/api/v1/knowledge/graph?${params.toString()}`),
    intervalMs,
  );
}

export function useLessons(limit = 5, intervalMs = 20000) {
  return usePolling<LessonsResponse>(
    "lessons",
    async () => {
      const payload = await apiFetch<KnowledgeEntriesResponse>(
        `/api/v1/knowledge/entries?source=lesson&limit=${limit}`,
        { localAdmin: true },
      );
      return mapKnowledgeEntriesToLessons(payload);
    },
    intervalMs,
  );
}

export function useLearningLogs(limit = 20, intervalMs = 20000) {
  return usePolling<LearningLogsResponse>(
    `learning-logs-${limit}`,
    () => apiFetch(`/api/v1/learning/logs?limit=${limit}`),
    intervalMs,
  );
}

export function useRoadmap(intervalMs = 30000) {
  return usePolling<RoadmapResponse>("roadmap", () => apiFetch("/api/roadmap"), intervalMs);
}

export function useLessonsStats(intervalMs = 30000) {
  return usePolling<LessonsStats>(
    "lessons-stats",
    () => apiFetch("/api/v1/lessons/stats"),
    intervalMs,
  );
}

export function useMemoryGraph(
  options: {
    limit?: number;
    sessionId?: string;
    onlyPinned?: boolean;
    includeLessons?: boolean;
    intervalMs?: number;
    mode?: "default" | "flow";
    graphView?: "overview" | "focus" | "full";
    seedId?: string;
    maxHops?: number;
    includeIsolates?: boolean;
    limitNodes?: number;
  } = {},
) {
  const {
    limit = MEMORY_GRAPH_LIMIT,
    sessionId,
    onlyPinned = false,
    includeLessons = false,
    intervalMs = 20000,
    mode = "default",
    graphView = "full",
    seedId,
    maxHops,
    includeIsolates = true,
    limitNodes,
  } = options;
  const params = new URLSearchParams();
  params.set("limit", String(limit));
  if (sessionId) params.set("session_id", sessionId);
  if (onlyPinned) params.set("only_pinned", "true");
  if (includeLessons) params.set("include_lessons", "true");
  if (mode && mode !== "default") params.set("mode", mode);
  if (graphView !== "full") params.set("view", graphView);
  if (seedId) params.set("seed_id", seedId);
  if (typeof maxHops === "number") params.set("max_hops", String(maxHops));
  if (!includeIsolates) params.set("include_isolates", "false");
  if (typeof limitNodes === "number") params.set("limit_nodes", String(limitNodes));
  return usePolling<KnowledgeGraph>(
    `memory-graph-${limit}-${sessionId || "all"}-${onlyPinned}-${includeLessons}-${mode}-${graphView}-${seedId || "none"}-${maxHops || "d"}-${includeIsolates}-${limitNodes || "d"}`,
    () => apiFetch(`/api/v1/memory/graph?${params.toString()}`),
    intervalMs,
  );
}

type SessionHistoryEntry = {
  model_identity?: import("@/lib/native-text-chat").NativeTextIdentity;
  role?: string;
  content?: string;
  session_id?: string;
  request_id?: string;
  timestamp?: string;
};

type SessionHistoryResponse = {
  status?: string;
  session_id?: string;
  history?: SessionHistoryEntry[];
  summary?: string | null;
  count?: number;
};

export function useSessionHistory(sessionId?: string | null, intervalMs = 10000) {
  return usePolling<SessionHistoryResponse>(
    `session-history-${sessionId || "none"}`,
    () => {
      if (!sessionId) {
        return Promise.resolve({ status: "success", history: [] });
      }
      return apiFetch(`/api/v1/memory/session/${encodeURIComponent(sessionId)}`);
    },
    intervalMs,
  );
}

export async function pinMemoryEntry(entryId: string, pinned = true) {
  return apiFetch<{ status: string; entry_id: string; pinned: boolean }>(
    `/api/v1/memory/entry/${encodeURIComponent(entryId)}/pin?pinned=${pinned ? "true" : "false"}`,
    { method: "POST" },
  );
}

export async function deleteMemoryEntry(entryId: string) {
  return apiFetch<{ status: string; entry_id: string; deleted: number }>(
    `/api/v1/memory/entry/${encodeURIComponent(entryId)}`,
    { method: "DELETE" },
  );
}

export async function clearSessionMemory(sessionId: string) {
  return apiFetch<{ status: string; session_id: string; deleted_vectors: number; cleared_tasks: number }>(
    `/api/v1/memory/session/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
  );
}

export async function clearGlobalMemory() {
  return apiFetch<{ status: string; deleted_vectors: number; message: string }>(
    "/api/v1/memory/global",
    { method: "DELETE" },
  );
}

export async function ingestMemoryEntry(payload: {
  text: string;
  category?: string;
  collection?: string;
  sessionId?: string | null;
  userId?: string | null;
  pinned?: boolean;
  memoryType?: string | null;
  scope?: string | null;
  topic?: string | null;
  timestamp?: string | null;
  directRequestId?: string;
}) {
  const body = {
    text: payload.text,
    category: payload.category ?? "general",
    collection: payload.collection ?? "default",
    session_id: payload.sessionId ?? undefined,
    user_id: payload.userId ?? undefined,
    pinned: payload.pinned ?? undefined,
    memory_type: payload.memoryType ?? undefined,
    scope: payload.scope ?? undefined,
    topic: payload.topic ?? undefined,
    timestamp: payload.timestamp ?? undefined,
    direct_request_id: payload.directRequestId,
  };
  return apiFetch<{ status: string; message: string; chunks_count: number }>(
    "/api/v1/memory/ingest",
    { method: "POST", body: JSON.stringify(body) },
  );
}

export type TaskExtraContext = {
  files?: string[];
  links?: string[];
  paths?: string[];
  notes?: string[];
};

export type ForcedRoute = {
  tool?: string;
  provider?: string;
};

export type SendTaskInput = {
  content: string;
  useNotes?: boolean;
  storeKnowledge?: boolean;
  generationParams?: GenerationParams | null;
  runtimeMeta?: { configHash?: string | null; runtimeId?: string | null } | null;
  extraContext?: TaskExtraContext | null;
  forcedRoute?: ForcedRoute | null;
  forcedIntent?: string | null;
  preferredLanguage?: "pl" | "en" | "de" | null;
  sessionId?: string | null;
  preferenceScope?: "session" | "global" | null;
};

export type SimpleChatStreamRequest = {
  studioNormal?: boolean;
  polishVoice?: boolean;
  useNotes?: boolean;
  content: string;
  materialIds?: string[];
  model?: string | null;
  maxTokens?: number | null;
  temperature?: number | null;
  sessionId?: string | null;
  expectedRuntimeId?: string | null;
  expectedConfigHash?: string | null;
  expectedQuoteHash?: string | null;
  history?: Array<{ role: "user" | "assistant"; content: string; material_ids?: string[] }>;
};

let simpleChatController: AbortController | null = null;
let simpleChatCancellationRevision = 0;
export const getSimpleChatCancellationRevision = () => simpleChatCancellationRevision;

export function cancelSimpleChatStream() {
  simpleChatCancellationRevision++;
  simpleChatController?.abort();
  simpleChatController = null;
}

/** Serialize quote and execution from the same request contract. */
export function buildSimpleChatApiBody(payload: SimpleChatStreamRequest) {
  const body: {
    content: string;
    studio_normal?: boolean;
    polish_voice?: boolean;
    use_notes?: boolean;
    material_ids?: string[];
    model?: string;
    max_tokens?: number;
    temperature?: number;
    session_id?: string;
    expected_runtime_id?: string;
    expected_config_hash?: string;
    expected_quote_hash?: string;
    history?: Array<{ role: "user" | "assistant"; content: string; material_ids?: string[] }>;
  } = {
    content: payload.content,
  };
  if (payload.studioNormal) body.studio_normal = true;
  if (payload.polishVoice) body.polish_voice = true;
  if (payload.useNotes) body.use_notes = true;
  if (payload.materialIds?.length) body.material_ids = payload.materialIds;
  if (payload.model) body.model = payload.model;
  if (typeof payload.maxTokens === "number") body.max_tokens = payload.maxTokens;
  if (typeof payload.temperature === "number") body.temperature = payload.temperature;
  if (payload.sessionId) body.session_id = payload.sessionId;
  if (payload.expectedRuntimeId) body.expected_runtime_id = payload.expectedRuntimeId;
  if (payload.expectedConfigHash) body.expected_config_hash = payload.expectedConfigHash;
  if (payload.history) body.history = payload.history;
  if (payload.expectedQuoteHash) body.expected_quote_hash = payload.expectedQuoteHash;
  return body;
}

/** Local preflight only: STOP aborts this request before any paid POST can start. */
export async function quoteOpenRouterChat(payload: SimpleChatStreamRequest) {
  const controller = new AbortController();
  simpleChatController = controller;
  const quote = await apiFetch<unknown>("/api/v1/openrouter/quote", {
    method: "POST",
    body: JSON.stringify(buildSimpleChatApiBody({...payload, expectedQuoteHash: undefined})),
    signal: controller.signal,
    localAdmin: true,
  });
  if (controller.signal.aborted) throw new DOMException("Aborted", "AbortError");
  return readOpenRouterQuote(quote, payload.expectedConfigHash);
}

export async function sendSimpleChatStream(payload: SimpleChatStreamRequest) {
  // OpenRouter execution uses the same operator context as its quote.
  const openRouterRequest = isOpenRouterRuntime(payload.expectedRuntimeId) || Boolean(payload.expectedQuoteHash);
  const baseUrl = (openRouterRequest && getLocalAdminApiBaseUrl()) || getApiBaseUrl();
  const target = baseUrl ? `${baseUrl}/api/v1/llm/simple/stream` : "/api/v1/llm/simple/stream";
  const body = buildSimpleChatApiBody(payload);
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const locale = globalThis.document?.documentElement.lang;
  if (locale === "pl" || locale === "en" || locale === "de") headers["Accept-Language"] = locale;
  const controller = new AbortController();
  simpleChatController = controller;
  let response: Response;
  try {
    response = await fetch(target, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      signal: controller.signal,
    });
  } catch (error) {
    if (controller.signal.aborted || openRouterRequest || isGuardedChatRuntime(payload.expectedRuntimeId)) throw error;
    if (baseUrl) {
      response = await fetch("/api/v1/llm/simple/stream", {
        method: "POST",
        headers,
        body: JSON.stringify(body),
        signal: controller.signal,
      });
    } else {
      throw error;
    }
  }
  if (!response.ok) {
    const text = await response.text();
    throw new ApiError(
      `Request failed: ${response.status}`,
      response.status,
      text,
    );
  }
  return response;
}

export async function sendTask({
  content,
  storeKnowledge = true,
  useNotes,
  generationParams,
  runtimeMeta,
  extraContext,
  forcedRoute,
  forcedIntent,
  preferredLanguage,
  sessionId,
  preferenceScope,
}: SendTaskInput) {
  const body: {
    content: string;
    store_knowledge: boolean;
    use_notes?: boolean;
    generation_params?: GenerationParams;
    expected_config_hash?: string;
    expected_runtime_id?: string;
    extra_context?: TaskExtraContext;
    forced_tool?: string;
    forced_provider?: string;
    forced_intent?: string;
    preferred_language?: string;
    session_id?: string;
    preference_scope?: string;
  } = {
    content,
    store_knowledge: storeKnowledge,
  };

  if (useNotes !== undefined) body.use_notes = useNotes;
  if (generationParams) {
    body.generation_params = generationParams;
  }
  if (runtimeMeta?.configHash) {
    body.expected_config_hash = runtimeMeta.configHash;
  }
  if (runtimeMeta?.runtimeId) {
    body.expected_runtime_id = runtimeMeta.runtimeId;
  }
  if (extraContext) {
    body.extra_context = extraContext;
  }
  if (forcedRoute?.tool) {
    body.forced_tool = forcedRoute.tool;
  }
  if (forcedRoute?.provider) {
    body.forced_provider = forcedRoute.provider;
  }
  if (forcedIntent) {
    body.forced_intent = forcedIntent;
  }
  if (preferredLanguage) {
    body.preferred_language = preferredLanguage;
  }
  if (sessionId) {
    body.session_id = sessionId;
  }
  if (preferenceScope) {
    body.preference_scope = preferenceScope;
  }

  return apiFetch<{ task_id: string }>("/api/v1/tasks", {
    method: "POST",
    body: JSON.stringify(body),
    localAdmin: /^[ \t]*\/academy(?:\s|$)/.test(content),
  });
}

export async function sendFeedback(
  taskId: string,
  rating: "up" | "down",
  comment?: string,
) {
  return apiFetch<FeedbackResponse>("/api/v1/feedback", {
    method: "POST",
    body: JSON.stringify({
      task_id: taskId,
      rating,
      comment,
    }),
  });
}

export function useFeedbackLogs(limit = 10, intervalMs = 20000, rating?: "up" | "down") {
  const suffix = rating ? `&rating=${rating}` : "";
  return usePolling<FeedbackLogsResponse>(
    `feedback-logs-${limit}-${rating ?? "all"}`,
    () => apiFetch(`/api/v1/feedback/logs?limit=${limit}${suffix}`),
    intervalMs,
  );
}

export function useHiddenPrompts(
  limit = 10,
  intervalMs = 20000,
  intent?: string,
  minScore = 1,
) {
  const intentParam = intent ? `&intent=${encodeURIComponent(intent)}` : "";
  return usePolling<HiddenPromptsResponse>(
    `hidden-prompts-${limit}-${intent ?? "all"}-${minScore}`,
    () =>
      apiFetch(
        `/api/v1/learning/hidden-prompts?limit=${limit}${intentParam}&min_score=${minScore}`,
      ),
    intervalMs,
  );
}

export function useActiveHiddenPrompts(intent?: string, intervalMs = 20000) {
  const intentParam = intent ? `?intent=${encodeURIComponent(intent)}` : "";
  return usePolling<ActiveHiddenPromptsResponse>(
    `hidden-prompts-active-${intent ?? "all"}`,
    () => apiFetch(`/api/v1/learning/hidden-prompts/active${intentParam}`),
    intervalMs,
  );
}

export async function setActiveHiddenPrompt(payload: {
  intent?: string;
  prompt?: string;
  approved_response?: string;
  prompt_hash?: string;
  active?: boolean;
  actor?: string;
}) {
  return apiFetch<ActiveHiddenPromptsResponse>(
    "/api/v1/learning/hidden-prompts/active",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export async function toggleQueue(paused: boolean) {
  const endpoint = paused ? "/api/v1/queue/resume" : "/api/v1/queue/pause";
  return apiFetch<{ message: string }>(endpoint, { method: "POST" });
}

export async function purgeQueue() {
  return apiFetch<{ removed: number }>("/api/v1/queue/purge", {
    method: "POST",
  });
}

export async function emergencyStop() {
  cancelSimpleChatStream();
  return apiFetch<{ cancelled: number; purged: number }>(
    "/api/v1/queue/emergency-stop",
    { method: "POST" },
  );
}

export async function installModel(name: string) {
  return apiFetch<{ success: boolean; message: string }>(
    "/api/v1/models/install",
    {
      method: "POST",
      body: JSON.stringify({ name }),
    },
  );
}

export async function installRegistryModel(payload: {
  name: string;
  provider: string;
  runtime: string;
}) {
  return apiFetch<{ success: boolean; message: string; operation_id: string }>(
    "/api/v1/models/registry/install",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export async function removeRegistryModel(modelName: string) {
  return apiFetch<{ success: boolean; message: string; operation_id: string }>(
    `/api/v1/models/registry/${encodeURIComponent(modelName)}`,
    { method: "DELETE" },
  );
}

export async function activateRegistryModel(payload: { name: string; runtime: string }) {
  return apiFetch<{ success: boolean; message: string }>(
    "/api/v1/models/activate",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export async function switchModel(name: string) {
  return apiFetch<{ success: boolean; message: string; active_model: string }>(
    "/api/v1/models/switch",
    {
      method: "POST",
      body: JSON.stringify({ name }),
    },
  );
}

export async function gitSync() {
  return apiFetch("/api/v1/git/sync", { method: "POST" });
}

export async function gitUndo() {
  return apiFetch("/api/v1/git/undo", { method: "POST" });
}

export async function setCostMode(enable: boolean) {
  return apiFetch("/api/v1/system/cost-mode", {
    method: "POST",
    body: JSON.stringify({ enable }),
  });
}

export async function setAutonomy(level: number) {
  return apiFetch("/api/v1/system/autonomy", {
    method: "POST",
    body: JSON.stringify({ level }),
  });
}

export async function triggerGraphScan() {
  return apiFetch<GraphScanResponse>("/api/v1/graph/scan", { method: "POST" });
}

export async function createRoadmap(vision: string) {
  return apiFetch("/api/roadmap/create", {
    method: "POST",
    body: JSON.stringify({ vision }),
  });
}

export async function requestRoadmapStatus() {
  return apiFetch<RoadmapStatusResponse>("/api/roadmap/status");
}

export async function startCampaign() {
  return apiFetch<CampaignResponse>("/api/campaign/start", { method: "POST" });
}

export async function fetchGraphFileInfo(filePath: string) {
  return apiFetch<GraphFileInfoResponse>(
    `/api/v1/graph/file/${encodeURIComponent(filePath)}`,
  );
}

export async function fetchGraphImpact(filePath: string) {
  return apiFetch<GraphImpactResponse>(
    `/api/v1/graph/impact/${encodeURIComponent(filePath)}`,
  );
}

/**
 * Pobiera schemat parametrów generacji dla modelu
 */
export async function fetchModelConfig(modelName: string) {
  return apiFetch<{
    success: boolean;
    model_name: string;
    generation_schema: GenerationSchema;
    current_values?: Record<string, GenerationParamValue>;
    runtime?: string;
  }>(`/api/v1/models/${encodeURIComponent(modelName)}/config`);
}

export async function updateModelConfig(
  modelName: string,
  payload: {
    runtime?: string;
    params: Record<string, GenerationParamValue>;
  },
) {
  return apiFetch<{
    success: boolean;
    model_name: string;
    runtime?: string;
    params?: Record<string, GenerationParamValue>;
  }>(`/api/v1/models/${encodeURIComponent(modelName)}/config`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
export function useLessonPruning() {
  const pruneByTTL = useCallback(async (days: number) => {
    try {
      return await apiFetch<{ deleted: number; remaining: number }>(
        `/api/v1/lessons/prune/ttl?days=${days}`,
        { method: "DELETE" }
      );
    } catch (error) {
      throw new Error(`Failed to prune lessons by TTL: ${error instanceof Error ? error.message : String(error)}`);
    }
  }, []);

  const pruneByTag = useCallback(async (tag: string) => {
    try {
      return await apiFetch<{ deleted: number; remaining: number }>(
        `/api/v1/lessons/prune/tag?tag=${encodeURIComponent(tag)}`,
        { method: "DELETE" }
      );
    } catch (error) {
      throw new Error(`Failed to prune lessons by tag: ${error instanceof Error ? error.message : String(error)}`);
    }
  }, []);

  const pruneByDate = useCallback(async (fromDate: string, toDate: string) => {
    try {
      return await apiFetch<{ deleted: number; remaining: number }>(
        `/api/v1/lessons/prune/range?from_date=${fromDate}&to_date=${toDate}`,
        { method: "DELETE" }
      );
    } catch (error) {
      throw new Error(`Failed to prune lessons by date range: ${error instanceof Error ? error.message : String(error)}`);
    }
  }, []);

  const pruneLatest = useCallback(async (count: number) => {
    try {
      return await apiFetch<{ deleted: number; remaining: number }>(
        `/api/v1/lessons/prune/latest?count=${count}`,
        { method: "DELETE" }
      );
    } catch (error) {
      throw new Error(`Failed to prune latest lessons: ${error instanceof Error ? error.message : String(error)}`);
    }
  }, []);

  const dedupeLessons = useCallback(async () => {
    try {
      return await apiFetch<{ deleted: number; remaining: number }>(
        "/api/v1/lessons/dedupe",
        { method: "POST" }
      );
    } catch (error) {
      throw new Error(`Failed to deduplicate lessons: ${error instanceof Error ? error.message : String(error)}`);
    }
  }, []);

  const purgeLessons = useCallback(async () => {
    try {
      return await apiFetch<{ deleted: number; remaining: number }>(
        "/api/v1/lessons/purge",
        { method: "DELETE" }
      );
    } catch (error) {
      throw new Error(`Failed to purge all lessons: ${error instanceof Error ? error.message : String(error)}`);
    }
  }, []);

  return {
    pruneByTTL,
    pruneByTag,
    pruneByDate,
    pruneLatest,
    dedupeLessons,
    purgeLessons,
  };
}

export async function flushSemanticCache() {
  return apiFetch<{ status: string; message: string; deleted: number }>(
    "/api/v1/memory/cache/semantic",
    { method: "DELETE" },
  );
}

// ====================================
// Provider Management API
// ====================================

export function useProviders(intervalMs = 30000) {
  return usePolling<ProvidersResponse>(
    "providers-list",
    () => apiFetch("/api/v1/providers"),
    intervalMs,
  );
}

export async function getProviderInfo(providerName: string) {
  return apiFetch<{ status: string; provider: ProviderInfo }>(
    `/api/v1/providers/${encodeURIComponent(providerName)}`,
  );
}

export async function getProviderStatus(providerName: string) {
  return apiFetch<ProviderStatusResponse>(
    `/api/v1/providers/${encodeURIComponent(providerName)}/status`,
  );
}

export async function activateProvider(
  providerName: string,
  options?: { model?: string; runtime?: string }
) {
  const body = options ? JSON.stringify({ provider: providerName, ...options }) : undefined;
  return apiFetch<{ status: string; message: string; provider: string; model?: string }>(
    `/api/v1/providers/${encodeURIComponent(providerName)}/activate`,
    { method: "POST", body },
  );
}
