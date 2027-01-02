"use client";

import { useEffect, useMemo, useRef, useState, useCallback } from "react";
import { fetchTaskDetail } from "@/hooks/use-api";
import { ApiError } from "@/lib/api-client";
import { POLLING } from "@/lib/ui-config";
import type { TaskStatus, ContextUsed } from "@/lib/types";

export type TaskStreamEventName = "task_update" | "task_finished" | "task_missing" | "heartbeat";

export type TaskStreamEvent = {
  taskId: string;
  event: TaskStreamEventName;
  status?: TaskStatus | null;
  logs?: string[];
  result?: string | null;
  timestamp?: string | null;
  llmProvider?: string | null;
  llmModel?: string | null;
  llmEndpoint?: string | null;
  llmStatus?: string | null;
  llmRuntimeError?: string | null;
  context?: Record<string, unknown> | null;
  contextUsed?: ContextUsed | null;
};

export type TaskStreamState = {
  status: TaskStatus | null;
  logs: string[];
  result: string | null;
  lastEventAt: string | null;
  heartbeatAt: string | null;
  connected: boolean;
  unreachable?: boolean;
  error: string | null;
  llmProvider: string | null;
  llmModel: string | null;
  llmEndpoint: string | null;
  llmStatus: string | null;
  context: Record<string, unknown> | null;
  contextUsed: ContextUsed | null;
};

export type UseTaskStreamResult = {
  streams: Record<string, TaskStreamState>;
  connectedIds: string[];
  lastEvent?: TaskStreamEvent;
};

type UseTaskStreamOptions = {
  enabled?: boolean;
  autoCloseOnFinish?: boolean;
  onEvent?: (event: TaskStreamEvent) => void;
  throttleMs?: number;
};

type TaskStreamDebugWindow = Window & {
  __lastTaskStreamEvent?: TaskStreamEvent;
  __taskStreamEvents?: TaskStreamEvent[];
};

const defaultState: TaskStreamState = {
  status: null,
  logs: [],
  result: null,
  lastEventAt: null,
  heartbeatAt: null,
  connected: false,
  error: null,
  llmProvider: null,
  llmModel: null,
  llmEndpoint: null,
  llmStatus: null,
  context: null,
  contextUsed: null,
};

const TERMINAL_STATUSES = new Set(["COMPLETED", "FAILED", "LOST"]);

function isTerminalStatus(status: string): status is TaskStatus {
  return TERMINAL_STATUSES.has(status);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function toStringOrNull(value: unknown): string | null {
  if (typeof value === "string") {
    return value;
  }
  if (
    typeof value === "number" ||
    typeof value === "boolean" ||
    typeof value === "bigint"
  ) {
    return String(value);
  }
  return null;
}

function extractRuntime(payload: Record<string, unknown>) {
  const runtimeRaw = payload.active_runtime || payload.runtime;
  const runtime = isRecord(runtimeRaw) ? runtimeRaw : {};
  let context: Record<string, unknown> | null = null;
  if (isRecord(payload.context)) {
    context = payload.context;
  } else if (isRecord(runtime.context)) {
    context = runtime.context;
  }
  return {
    provider: toStringOrNull(payload.llm_provider ?? runtime.provider),
    model: toStringOrNull(payload.llm_model ?? runtime.model),
    endpoint: toStringOrNull(payload.llm_endpoint ?? runtime.endpoint),
    status: toStringOrNull(payload.llm_status ?? runtime.status),
    error: toStringOrNull(payload.llm_error ?? runtime.error),
    context,
  };
}

function normalizeStatus(status: unknown): TaskStatus | null {
  if (!status) return null;
  if (
    typeof status !== "string" &&
    typeof status !== "number" &&
    typeof status !== "boolean" &&
    typeof status !== "bigint"
  ) {
    return null;
  }
  const s = String(status).toUpperCase();
  if (isTerminalStatus(s)) return s;
  if (s === "PENDING" || s === "PROCESSING") return s;
  return null;
}

function mergeLogs(existing: string[], incoming: string[]): string[] {
  const seen = new Set(existing);
  const result = [...existing];
  incoming.forEach((log) => {
    if (!seen.has(log)) {
      seen.add(log);
      result.push(log);
    }
  });
  return result;
}

function safeParse(data: unknown): Record<string, unknown> {
  if (data && typeof data === "object" && !Array.isArray(data)) {
    return data as Record<string, unknown>;
  }
  if (typeof data !== "string") return {};
  try {
    const parsed = JSON.parse(data);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
    return {};
  } catch {
    return {};
  }
}

export function useTaskStream(taskIds: string[], options?: UseTaskStreamOptions): UseTaskStreamResult {
  const {
    enabled = true,
    autoCloseOnFinish = true,
    onEvent,
    throttleMs = 250,
  } = options ?? {};

  const [streams, setStreams] = useState<Record<string, TaskStreamState>>({});
  const [lastEvent, setLastEvent] = useState<TaskStreamEvent | undefined>(undefined);

  const onEventRef = useRef<UseTaskStreamOptions["onEvent"]>(onEvent);
  const sourcesRef = useRef<Map<string, EventSource>>(new Map());
  const pendingUpdatesRef = useRef<Map<string, Partial<TaskStreamState>>>(new Map());
  const throttleTimersRef = useRef<Map<string, number>>(new Map());
  const pollTimersRef = useRef<Map<string, number>>(new Map());
  const firstResultSeenRef = useRef<Map<string, boolean>>(new Map());

  const dedupedTaskIds = useMemo(() => {
    const seen = new Set<string>();
    const filtered: string[] = [];
    for (const id of taskIds) {
      if (!id) continue;
      if (seen.has(id)) continue;
      seen.add(id);
      filtered.push(id);
    }
    return filtered;
  }, [taskIds]);
  const connectedIds = useMemo(
    () =>
      Object.entries(streams)
        .filter(([, state]) => state.connected)
        .map(([taskId]) => taskId),
    [streams],
  );

  useEffect(() => {
    onEventRef.current = onEvent;
  }, [onEvent]);

  const updateStateById = useCallback((taskId: string, patch: Partial<TaskStreamState>) => {
    setStreams((prev) => {
      const existing = prev[taskId] ?? defaultState;
      const mergedLogs = patch.logs === undefined ? existing.logs : mergeLogs(existing.logs, patch.logs);
      return {
        ...prev,
        [taskId]: {
          ...existing,
          ...patch,
          logs: mergedLogs,
        },
      };
    });
  }, []);

  useEffect(() => {
    if (globalThis.window === undefined) return undefined;
    if (!enabled) {
      sourcesRef.current.forEach((s) => s.close());
      sourcesRef.current.clear();
      pollTimersRef.current.forEach((t) => globalThis.window.clearTimeout(t));
      pollTimersRef.current.clear();
      return undefined;
    }

    const targetIds = new Set(dedupedTaskIds);
    const sources = sourcesRef.current;
    const pollTimers = pollTimersRef.current;
    const pendingPolls = new Map<string, symbol>();
    const throttleTimers = throttleTimersRef.current;
    const pendingUpdates = pendingUpdatesRef.current;
    const pollIntervalMs = POLLING.TASK_INTERVAL_MS || 2000;

    const emitEvent = (event: TaskStreamEvent) => {
      setLastEvent(event);
      onEventRef.current?.(event);
      const win = globalThis.window as TaskStreamDebugWindow;
      win.__lastTaskStreamEvent = event;
      win.__taskStreamEvents = [...(win.__taskStreamEvents ?? []), event].slice(-25);
    };

    const stopPolling = (taskId: string) => {
      pendingPolls.delete(taskId);
      const timer = pollTimers.get(taskId);
      if (timer) {
        globalThis.window.clearTimeout(timer);
        pollTimers.delete(taskId);
      }
    };

    const flushPending = (taskId: string) => {
      const timer = throttleTimers.get(taskId);
      if (timer) {
        globalThis.window.clearTimeout(timer);
        throttleTimers.delete(taskId);
      }
      const queued = pendingUpdates.get(taskId);
      pendingUpdates.delete(taskId);
      if (queued) updateStateById(taskId, queued);
    };

    const pollTask = async (taskId: string) => {
      if (pendingPolls.has(taskId)) return;
      pollTimers.delete(taskId);
      const pollToken = Symbol(taskId);
      pendingPolls.set(taskId, pollToken);
      try {
        const task = await fetchTaskDetail(taskId);
        if (pendingPolls.get(taskId) !== pollToken) return;
        flushPending(taskId);
        const taskRecord = task as unknown as Record<string, unknown>;
        const status = normalizeStatus(task.status);
        const logs = Array.isArray(task.logs) ? task.logs.map(String) : undefined;
        const result = typeof task.result === "string" || task.result === null ? task.result : undefined;
        const updatedAt = typeof taskRecord.updated_at === "string"
          ? taskRecord.updated_at
          : new Date().toISOString();

        updateStateById(taskId, {
          status: status ?? null,
          logs,
          result,
          lastEventAt: updatedAt,
          connected: false,
          unreachable: false,
          error: "SSE connection lost, using polling.",
        });

        const runtime = extractRuntime(taskRecord);
        emitEvent({
          taskId,
          event: status === "COMPLETED" ? "task_finished" : "task_update",
          status,
          logs,
          result,
          timestamp: updatedAt,
          llmProvider: runtime.provider,
          llmModel: runtime.model,
          llmEndpoint: runtime.endpoint,
          llmStatus: runtime.status,
          llmRuntimeError: runtime.error,
          context: runtime.context,
        });

        if (status && TERMINAL_STATUSES.has(status)) {
          stopPolling(taskId);
          return;
        }
        const timer = globalThis.window.setTimeout(() => pollTask(taskId), pollIntervalMs);
        pollTimers.set(taskId, timer);
      } catch (error) {
        if (pendingPolls.get(taskId) !== pollToken) return;
        flushPending(taskId);
        if (error instanceof ApiError && error.status === 404) {
          stopPolling(taskId);
          sources.get(taskId)?.close();
          sources.delete(taskId);
          updateStateById(taskId, { status: "LOST", connected: false, unreachable: false, error: null });
          emitEvent({ taskId, event: "task_missing", status: "LOST" });
          return;
        }
        updateStateById(taskId, { connected: false, unreachable: true, error: "Task status unavailable." });
        const timer = globalThis.window.setTimeout(() => pollTask(taskId), pollIntervalMs * 2);
        pollTimers.set(taskId, timer);
      } finally {
        if (pendingPolls.get(taskId) === pollToken) pendingPolls.delete(taskId);
      }
    };

    const scheduleUpdate = (taskId: string, patch: Partial<TaskStreamState>) => {
      if (throttleMs <= 0) {
        updateStateById(taskId, patch);
        return;
      }
      const pending = pendingUpdates.get(taskId) ?? {};
      const mergedLogs = mergeLogs(pending.logs ?? [], patch.logs ?? []);
      pendingUpdates.set(taskId, { ...pending, ...patch, logs: mergedLogs });

      if (throttleTimers.has(taskId)) return;

      const timer = globalThis.window.setTimeout(() => {
        throttleTimers.delete(taskId);
        const queued = pendingUpdates.get(taskId);
        pendingUpdates.delete(taskId);
        if (queued) updateStateById(taskId, queued);
      }, throttleMs);
      throttleTimers.set(taskId, timer);
    };

    const handlePayload = (taskId: string, eventName: TaskStreamEventName, payload: Record<string, unknown>) => {
      const status = normalizeStatus(payload.status);
      const logs = Array.isArray(payload.logs) ? payload.logs.map(String) : undefined;
      const result = typeof payload.result === "string" || payload.result === null ? payload.result : undefined;
      const timestamp = typeof payload.timestamp === "string" ? payload.timestamp : null;
      const derivedTaskId = (payload.task_id as string) || taskId;
      const runtime = extractRuntime(payload);
      const contextUsed = (payload.context_used as Record<string, unknown>) || null;

      const resolvedTimestamp = timestamp ?? new Date().toISOString();
      const entry: TaskStreamEvent = {
        taskId: derivedTaskId,
        event: eventName,
        status,
        logs,
        result,
        timestamp: resolvedTimestamp,
        llmProvider: runtime.provider,
        llmModel: runtime.model,
        llmEndpoint: runtime.endpoint,
        llmStatus: runtime.status,
        llmRuntimeError: runtime.error,
        context: runtime.context,
        contextUsed,
      };

      if (eventName === "heartbeat") {
        scheduleUpdate(taskId, {
          heartbeatAt: resolvedTimestamp,
          connected: true,
          unreachable: false,
          error: null,
          llmProvider: runtime.provider,
          llmModel: runtime.model,
          llmEndpoint: runtime.endpoint,
          llmStatus: runtime.status,
          context: runtime.context,
        });
        emitEvent(entry);
        return;
      }

      const patch = {
        status: status ?? null,
        logs,
        result: result ?? null,
        lastEventAt: resolvedTimestamp,
        connected: true,
        unreachable: false,
        error: null,
        llmProvider: runtime.provider,
        llmModel: runtime.model,
        llmEndpoint: runtime.endpoint,
        llmStatus: runtime.status,
        context: runtime.context,
        ...(contextUsed ? { contextUsed } : {}),
      };

      const isTerminal = eventName === "task_finished" || eventName === "task_missing" || (status && TERMINAL_STATUSES.has(status));
      const hasResult = typeof result === "string" && result.trim().length > 0;
      const firstResultSeen = firstResultSeenRef.current.get(taskId) ?? false;
      const firstResultNow = hasResult && !firstResultSeen;

      if (firstResultNow) firstResultSeenRef.current.set(taskId, true);

      if (isTerminal) {
        flushPending(taskId);
        updateStateById(taskId, patch);
        stopPolling(taskId);
      } else if (firstResultNow) {
        flushPending(taskId);
        updateStateById(taskId, patch);
      } else {
        scheduleUpdate(taskId, patch);
      }
      emitEvent(entry);

      if (autoCloseOnFinish && isTerminal) {
        const currentSource = sources.get(taskId);
        currentSource?.close();
        sources.delete(taskId);
        updateStateById(taskId, { connected: false });
      }
    };

    // Incremental update
    sources.forEach((source, id) => {
      if (!targetIds.has(id)) {
        source.close();
        sources.delete(id);
        stopPolling(id);
        const timer = throttleTimers.get(id);
        if (timer) globalThis.window.clearTimeout(timer);
        throttleTimers.delete(id);
        pendingUpdates.delete(id);
        setStreams((prev) => {
          const next = { ...prev };
          delete next[id];
          return next;
        });
      }
    });

    for (const taskId of targetIds) {
      if (sources.has(taskId)) continue;

      const source = new EventSource(`/api/v1/tasks/${taskId}/stream`);

      source.addEventListener("task_update", (e) => handlePayload(taskId, "task_update", safeParse(e.data)));
      source.addEventListener("task_finished", (e) => handlePayload(taskId, "task_finished", safeParse(e.data)));
      source.addEventListener("task_missing", (e) => handlePayload(taskId, "task_missing", safeParse(e.data)));
      source.addEventListener("heartbeat", (e) => handlePayload(taskId, "heartbeat", safeParse(e.data)));

      source.onopen = () => {
        stopPolling(taskId);
        updateStateById(taskId, { connected: true, unreachable: false, error: null });
      };
      source.onerror = () => {
        updateStateById(taskId, { connected: false, error: "SSE failure, polling..." });
        if (!pollTimers.has(taskId)) {
          void pollTask(taskId);
        }
      };

      sources.set(taskId, source);
      void pollTask(taskId);
    }

    return () => {
      sources.forEach((source, id) => {
        source.close();
        stopPolling(id);
      });
      sources.clear();
      pollTimers.clear();
      pendingPolls.clear();
      throttleTimers.forEach((timer) => {
        globalThis.window.clearTimeout(timer);
      });
      throttleTimers.clear();
      pendingUpdates.clear();
    };
  }, [dedupedTaskIds, enabled, autoCloseOnFinish, throttleMs, updateStateById]);

  return {
    streams: enabled ? streams : {},
    connectedIds,
    lastEvent,
  };
}
