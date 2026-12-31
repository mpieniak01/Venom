import { isNativeTextRuntime, readNativeTextIdentity, type NativeTextIdentity } from "@/lib/native-text-chat";
import { chatMaterialError } from "@/lib/chat-error";
import { studioCalculatorDone } from "@/lib/studio-evidence";
import { pendingOpenRouterCost, readOpenRouterCost, readOpenRouterMetadata, readOpenRouterUsage } from "@/lib/openrouter-chat";
import { isGuardedChatRuntime, isOpenRouterRuntime } from "@/lib/remote-chat";
import { createParser } from "eventsource-parser";
import { type GenerationParams, type HistoryRequestDetail } from "@/lib/types";
import { type ParsedSlashCommand } from "@/lib/slash-commands";
import { type SendTaskInput } from "@/hooks/use-api";

export type ActiveServerInfo = {
    active_server?: string | null;
    active_model?: string | null;
    active_endpoint?: string | null;
    config_hash?: string | null;
    runtime_id?: string | null;
} | null;

export type RuntimeOverride = {
    configHash?: string | null;
    runtimeId?: string | null
} | null;

export type LocalHistoryEntry = {
    model_identity?: NativeTextIdentity;
    role?: string;
    mode?: string | null;
    content?: string;
    session_id?: string;
    request_id?: string;
    timestamp?: string;
    material_ids?: string[];
    pending?: boolean;
    status?: string | null;
};

export type ChatSendParams = {
    materialIds?: string[];
    lightNormal?: boolean;
    manualChatNotes?: boolean;
    conversationHistory?: Array<{ role: "user" | "assistant"; content: string; material_ids?: string[] }>;
    labMode: boolean;
    chatMode: "normal" | "direct" | "complex";
    generationParams: GenerationParams | null;
    selectedLlmModel: string;
    selectedLlmServer: string;
    activeServerInfo: ActiveServerInfo;
    sessionId: string | null;
    language: string;
    resetSession: () => string | null;
    refreshActiveServer: () => void;
    setActiveLlmRuntime: (runtime: "openai" | "google" | "openrouter", model: string) => Promise<{
        config_hash?: string | null;
        runtime_id?: string | null;
    }>;
    setActiveLlmServer: (server: string, model?: string) => Promise<NonNullable<ActiveServerInfo> & { status?: string }>;
    ensureModelActive?: (model: string) => Promise<boolean>;
    sendSimpleChatStream: (payload: {
        materialIds?: string[];
        studioNormal?: boolean;
        useNotes?: boolean;
        content: string;
        model: string | null;
        maxTokens: number | null;
        temperature: number | null;
        sessionId: string | null;
        expectedRuntimeId?: string | null;
        expectedConfigHash?: string | null;
        expectedQuoteHash?: string | null;
        history?: Array<{ role: "user" | "assistant"; content: string; material_ids?: string[] }>;
    }) => Promise<Response>;
    sendTask: (payload: SendTaskInput) => Promise<{ task_id?: string | null }>;
    ingestMemoryEntry?: (payload: {
        text: string;
        category: string;
        sessionId: string | null;
        userId: string;
        pinned: boolean;
        memoryType: string;
        scope: string;
        timestamp: string;
        directRequestId: string;
    }) => Promise<unknown>;
    refreshTasks: () => Promise<unknown>;
    refreshQueue: () => Promise<unknown>;
    refreshHistory: () => Promise<unknown>;
    refreshSessionHistory: () => Promise<unknown>;
    enqueueOptimisticRequest: (
        prompt: string,
        forced?: {
            tool?: string;
            provider?: string;
            intent?: string;
            simpleMode?: boolean;
        },
    ) => string;
    linkOptimisticRequest: (clientId: string, requestId: string | null) => void;
    dropOptimisticRequest: (clientId: string) => void;
    updateSimpleStream: (
        clientId: string,
        patch: { text?: string; status?: string; done?: boolean },
    ) => void;
    recordUiTiming: (key: string, patch: { historyMs?: number; ttftMs?: number }) => void;
    uiTimingsRef: React.MutableRefObject<Map<string, { t0: number; historyMs?: number; ttftMs?: number }>>;
    clearSimpleStream: (clientId: string) => void;
    setLocalSessionHistory: React.Dispatch<React.SetStateAction<Array<LocalHistoryEntry>>>;
    setSimpleRequestDetails: React.Dispatch<React.SetStateAction<Record<string, HistoryRequestDetail>>>;
    setMessage: (message: string | null) => void;
    setSending: (value: boolean) => void;
    setLastResponseDurationMs: React.Dispatch<React.SetStateAction<number | null>>;
    setResponseDurations: React.Dispatch<React.SetStateAction<number[]>>;
    scrollChatToBottom: () => void;
    autoScrollEnabled: React.MutableRefObject<boolean>;
};

export const resolveForcedRuntimeProvider = (
    provider: string | null | undefined,
): string | null => {
    if (provider === "gpt") return "openai";
    if (provider === "gem") return "google";
    return provider ?? null;
};

export const buildRuntimeMeta = (
    runtimeOverride: RuntimeOverride,
    activeServerInfo: ActiveServerInfo,
) => ({
    configHash: runtimeOverride?.configHash ?? activeServerInfo?.config_hash ?? null,
    runtimeId: runtimeOverride?.runtimeId ?? activeServerInfo?.runtime_id ?? null,
});

export const reconcileUserRequestId = (
    setLocalSessionHistory: ChatSendParams["setLocalSessionHistory"],
    fromId: string,
    toId: string,
) => {
    setLocalSessionHistory((prev) =>
        prev.map((entry) => {
            if (entry.request_id === fromId && entry.role === "user") {
                return { ...entry, request_id: toId };
            }
            return entry;
        }),
    );
};

export const reconcileRequestId = (
    setLocalSessionHistory: ChatSendParams["setLocalSessionHistory"],
    fromId: string,
    toId: string,
    mode?: "direct",
) => {
    setLocalSessionHistory((prev) =>
        prev.map((entry) => {
            if (entry.request_id !== fromId) return entry;
            return { ...entry, request_id: toId, ...(mode ? { mode } : {}) };
        }),
    );
};

export const upsertHistoryEntry = (
    entries: LocalHistoryEntry[],
    requestId: string,
    role: "user" | "assistant",
    content: string,
    timestamp: string,
    sessionId: string | null,
) => {
    const idx = entries.findIndex((entry) => entry.request_id === requestId && entry.role === role);
    if (idx >= 0) {
        entries[idx] = {
            ...entries[idx],
            content,
            mode: "direct",
            timestamp: entries[idx].timestamp || timestamp,
        };
        return;
    }
    entries.push({
        role,
        mode: "direct",
        content,
        request_id: requestId,
        timestamp,
        session_id: sessionId ?? undefined,
    });
};

export const buildSimpleRequestSteps = (
  timing: { historyMs?: number; ttftMs?: number } | undefined,
  timestamp: string,
): HistoryRequestDetail["steps"] | undefined => {
    const steps: NonNullable<HistoryRequestDetail["steps"]> = [];
    if (timing?.historyMs !== undefined) {
        steps.push({
            component: "UI",
            action: "submit_to_history",
            status: "OK",
            timestamp,
            details: `history_ms=${Math.round(timing.historyMs)}`,
        });
    }
    if (timing?.ttftMs !== undefined) {
        steps.push({
            component: "UI",
            action: "ttft",
            status: "OK",
            timestamp,
            details: `ttft_ms=${Math.round(timing.ttftMs)}`,
        });
    }
    return steps.length > 0 ? steps : undefined;
};

export const updateDurationMetrics = (params: {
    duration: number;
    setLastResponseDurationMs: ChatSendParams["setLastResponseDurationMs"];
    setResponseDurations: ChatSendParams["setResponseDurations"];
}) => {
    const { duration, setLastResponseDurationMs, setResponseDurations } = params;
    if (!Number.isFinite(duration)) return;
    setLastResponseDurationMs(duration);
    setResponseDurations((prev) => [...prev, duration].slice(-10));
};

export const addInitialSimpleUserHistoryEntry = (
    setLocalSessionHistory: ChatSendParams["setLocalSessionHistory"],
    clientId: string,
    trimmed: string,
    createdTimestamp: string,
    resolvedSession: string | null,
) => {
    setLocalSessionHistory((prev) => {
        const next = [...prev];
        const exists = next.some((entry) => entry.request_id === clientId && entry.role === "user");
        if (!exists) {
            next.push({
                role: "user",
                content: trimmed,
                request_id: clientId,
                timestamp: createdTimestamp,
                session_id: resolvedSession ?? undefined,
            });
        }
        return next;
    });
};

export const addInitialSimpleAssistantPlaceholder = (
    setLocalSessionHistory: ChatSendParams["setLocalSessionHistory"],
    clientId: string,
    createdTimestamp: string,
    resolvedSession: string | null,
) => {
    setLocalSessionHistory((prev) => {
        const next = [...prev];
        const exists = next.some(
            (entry) => entry.request_id === clientId && entry.role === "assistant",
        );
        if (!exists) {
            next.push({
                role: "assistant",
                content: "",
                request_id: clientId,
                timestamp: createdTimestamp,
                session_id: resolvedSession ?? undefined,
                pending: true,
                status: "W toku",
            });
        }
        return next;
    });
};

export const buildSimpleStreamRequestPayload = (
    trimmed: string,
    selectedLlmModel: string,
    generationParams: GenerationParams | null,
    resolvedSession: string | null,
    activeServerInfo?: ActiveServerInfo,
    history?: Array<{ role: "user" | "assistant"; content: string; material_ids?: string[] }>,
    materialIds?: string[],
) => ({
    ...((isGuardedChatRuntime(activeServerInfo?.runtime_id) || materialIds?.length) ? {
        expectedRuntimeId: activeServerInfo?.runtime_id,
        expectedConfigHash: activeServerInfo?.config_hash,
    } : {}),
    ...(history ? { history } : {}),
    ...(materialIds?.length ? { materialIds } : {}),
    content: trimmed,
    model: selectedLlmModel || null,
    maxTokens: typeof generationParams?.max_tokens === "number" ? generationParams.max_tokens : null,
    temperature: typeof generationParams?.temperature === "number" ? generationParams.temperature : null,
    sessionId: resolvedSession,
});

function assertCompletedRemoteStream(
    activeServerInfo: ActiveServerInfo,
    streamCompleted: boolean,
): void {
    if (isGuardedChatRuntime(activeServerInfo?.runtime_id) && !streamCompleted) {
        throw new Error("Remote response ended before generation completed.");
    }
}

type SimpleTaskSendParams = {
    refreshSessionHistory?: ChatSendParams["refreshSessionHistory"];
    studioNormal?: boolean;
    polishVoice?: boolean;
    useNotes?: boolean;
    onAccepted?: () => void;
    isCancelled?: () => boolean;
    materialIds?: string[];
    clientId: string;
    trimmed: string;
    resolvedSession: string | null;
    generationParams: GenerationParams | null;
    selectedLlmModel: string;
    activeServerInfo: ActiveServerInfo;
    history?: Array<{ role: "user" | "assistant"; content: string; material_ids?: string[] }>;
    onCompleted?: (answer: string) => void;
    t?: (key: string) => string;
    expectedQuoteHash?: string;
    initialCost?: ReturnType<typeof pendingOpenRouterCost>;
    sendSimpleChatStream: ChatSendParams["sendSimpleChatStream"];
    linkOptimisticRequest: ChatSendParams["linkOptimisticRequest"];
    setLocalSessionHistory: ChatSendParams["setLocalSessionHistory"];
    updateSimpleStream: ChatSendParams["updateSimpleStream"];
    recordUiTiming: ChatSendParams["recordUiTiming"];
    uiTimingsRef: ChatSendParams["uiTimingsRef"];
    setSimpleRequestDetails: ChatSendParams["setSimpleRequestDetails"];
    ingestMemoryEntry: ChatSendParams["ingestMemoryEntry"];
    setLastResponseDurationMs: ChatSendParams["setLastResponseDurationMs"];
    setResponseDurations: ChatSendParams["setResponseDurations"];
    dropOptimisticRequest: ChatSendParams["dropOptimisticRequest"];
    clearSimpleStream: ChatSendParams["clearSimpleStream"];
    setMessage: ChatSendParams["setMessage"];
    setSending: ChatSendParams["setSending"];
};

function simpleTaskErrorText(params: SimpleTaskSendParams, error: unknown, openRouter: boolean): string {
    const t = params.t ?? (key => key);
    const known = chatMaterialError(error, t);
    if (known) return known;
    if (isNativeTextRuntime(params.activeServerInfo?.runtime_id)) return t("chat2.nativeText.failed");
    if (openRouter) return t("cockpit.openrouter.failure");
    return error instanceof Error ? error.message : t("chat2.error");
}

function failSimpleTaskSend(
    params: SimpleTaskSendParams,
    requestId: string,
    error_: unknown,
    openRouter: boolean,
    partial = "",
): void {
    if ((error_ instanceof Error && error_.name === "AbortError") || params.isCancelled?.()) {
        params.updateSimpleStream(params.clientId, { ...(partial ? { text: partial } : {}), status: "CANCELLED", done: true });
        params.dropOptimisticRequest(params.clientId);
        params.setMessage(null);
        params.setLocalSessionHistory(previous => previous.map(entry => entry.request_id === requestId
            ? { ...entry, ...(entry.role === "assistant" && partial ? { content: partial } : {}), pending: false, status: "CANCELLED" } : entry));
        return;
    }
    const errorText = simpleTaskErrorText(params, error_, openRouter);
    params.updateSimpleStream(params.clientId, {
        ...(partial ? { text: partial } : {}),
        status: "FAILED",
        done: true,
    });
    params.dropOptimisticRequest(params.clientId);
    params.setMessage(errorText);
    params.setLocalSessionHistory(previous => {
        const next = [...previous];
        upsertHistoryEntry(next, requestId, "assistant", partial || next.find(entry => entry.request_id === requestId && entry.role === "assistant")?.content || errorText, new Date().toISOString(), params.resolvedSession);
        const index = next.findIndex(entry => entry.request_id === requestId && entry.role === "assistant");
        if (index >= 0) {
            next[index] = { ...next[index], pending: false, status: "FAILED" };
        }
        return next;
    });
}

function buildSimpleTaskPayload(params: SimpleTaskSendParams) {
    const { trimmed, selectedLlmModel, generationParams, resolvedSession, activeServerInfo } = params;
    return {
        ...buildSimpleStreamRequestPayload(
            trimmed, selectedLlmModel, generationParams, resolvedSession, activeServerInfo,
            params.studioNormal ? undefined : params.history, params.materialIds,
        ),
        ...(params.studioNormal ? {
            studioNormal: true,
            useNotes: params.useNotes,
            expectedRuntimeId: activeServerInfo?.runtime_id,
            expectedConfigHash: activeServerInfo?.config_hash,
        } : {}),
        ...(params.polishVoice ? { polishVoice: true } : {}),
        ...(params.expectedQuoteHash ? { expectedQuoteHash: params.expectedQuoteHash } : {}),
    };
}

async function readSimpleTaskStream(
    reader: ReadableStreamDefaultReader<Uint8Array>,
    onChunk: (chunk: string) => void,
) {
    const decoder = new TextDecoder();
    try {
        while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            const chunk = decoder.decode(value, { stream: true });
            if (chunk) onChunk(chunk);
        }
    } finally {
        reader.releaseLock();
    }
}

export async function handleSimpleTaskSend(params: SimpleTaskSendParams) {
    const {
        clientId,
        trimmed,
        resolvedSession,
        selectedLlmModel,
        activeServerInfo,
        sendSimpleChatStream,
        linkOptimisticRequest,
        setLocalSessionHistory,
        updateSimpleStream,
        recordUiTiming,
        uiTimingsRef,
        setSimpleRequestDetails,
        ingestMemoryEntry,
        setLastResponseDurationMs,
        setResponseDurations,
        dropOptimisticRequest,
        clearSimpleStream,
        setSending,
    } = params;
    let resolvedRequestId = clientId;
    let partialAnswer = "";
    const openRouter = isOpenRouterRuntime(activeServerInfo?.runtime_id) || activeServerInfo?.active_server === "openrouter";
    let privateConversation = false;
    let accounting = openRouter ? params.initialCost ?? pendingOpenRouterCost() : undefined;
    let provenance = readOpenRouterMetadata({requested_model: selectedLlmModel});
    let actualUsage: ReturnType<typeof readOpenRouterUsage> = null;
    const native = isNativeTextRuntime(activeServerInfo?.runtime_id);
    let nativeIdentity: NativeTextIdentity | undefined;
    const acceptNativeIdentity = (raw: unknown) => {
      const identity = readNativeTextIdentity(raw);
      if (identity.runtime_id !== activeServerInfo?.runtime_id || identity.config_sha256 !== activeServerInfo?.config_hash
        || !/^[a-f0-9]{64}$/.test(identity.input_messages_sha256 ?? "")
        || (nativeIdentity && JSON.stringify(identity) !== JSON.stringify(nativeIdentity))) {
        throw new Error("omni_native_text_selection_changed");
      }
      nativeIdentity = identity;
    };
    const recordAccounting = (status: string) => {
        if (privateConversation) {
            setSimpleRequestDetails(previous => ({...previous, [resolvedRequestId]: {
                request_id: resolvedRequestId, prompt: trimmed, status,
                created_at: previous[resolvedRequestId]?.created_at ?? new Date().toISOString(),
                session_id: resolvedSession ?? null, llm_provider: "conversation_provider",
                llm_model: null,
            }}));
            return;
        }
        if (!accounting) return;
        setSimpleRequestDetails(previous => ({...previous, [resolvedRequestId]: {
            ...previous[resolvedRequestId], request_id: resolvedRequestId, prompt: trimmed,
            status, created_at: previous[resolvedRequestId]?.created_at ?? new Date().toISOString(), openrouter_cost: accounting,
            session_id: resolvedSession ?? null, llm_config_hash: activeServerInfo?.config_hash ?? null,
            openrouter_metadata: provenance, ...(actualUsage ? {openrouter_usage: actualUsage} : {}),
            llm_provider: "openrouter", llm_model: selectedLlmModel,
            llm_runtime_id: activeServerInfo?.runtime_id ?? null,
        }}));
    };

    try {
        const createdTimestamp = new Date().toISOString();
        addInitialSimpleUserHistoryEntry(
            setLocalSessionHistory,
            clientId,
            trimmed,
            createdTimestamp,
            resolvedSession,
        );
        addInitialSimpleAssistantPlaceholder(
            setLocalSessionHistory,
            clientId,
            createdTimestamp,
            resolvedSession,
        );
        updateSimpleStream(clientId, { text: "", status: "W toku", done: false });
        const response = await sendSimpleChatStream(buildSimpleTaskPayload(params));
        if (params.isCancelled?.()) { await response.body?.cancel(); throw new DOMException("Stopped", "AbortError"); }
        params.onAccepted?.();
        const headerRequestId = response.headers.get("x-request-id");
        const simpleRequestId = headerRequestId || `simple-${clientId}`;
        resolvedRequestId = simpleRequestId;
        recordAccounting("PROCESSING");
        linkOptimisticRequest(clientId, simpleRequestId);
        reconcileRequestId(setLocalSessionHistory, clientId, simpleRequestId, "direct");
        let lastHistoryUpdate = 0;
        const upsertLocalHistory = (role: "user" | "assistant", content: string) => {
            const now = Date.now();
            if (role === "assistant") {
                if (now - lastHistoryUpdate < 60) return;
                lastHistoryUpdate = now;
            }
            setLocalSessionHistory((prev) => {
                const next = [...prev];
                upsertHistoryEntry(next, simpleRequestId, role, content, createdTimestamp, resolvedSession);
                if (role === "assistant") {
                    const idx = next.findIndex(
                        (entry) =>
                            entry.request_id === simpleRequestId &&
                            entry.role === "assistant",
                    );
                    if (idx >= 0) {
                        next[idx] = {
                            ...next[idx],
                            pending: true,
                            status: "W toku",
                        };
                    }
                }
                return next;
            });
        };
        upsertLocalHistory("user", trimmed);
        if (params.materialIds?.length) setLocalSessionHistory(previous => previous.map(entry =>
          entry.role === "user" && entry.request_id === simpleRequestId
            ? { ...entry, material_ids: [...params.materialIds!] } : entry));
        const historyTiming = uiTimingsRef.current.get(clientId);
        if (historyTiming && historyTiming.historyMs === undefined) {
            recordUiTiming(clientId, { historyMs: Date.now() - historyTiming.t0 });
        }

        const reader = response.body?.getReader();
        if (!reader) {
            throw new Error("Brak strumienia odpowiedzi z API.");
        }

        let buffer = "";
        const startedAt = Date.now();
        let firstChunkLogged = false;
        let streamCompleted = false;
        let studioCalculator: ReturnType<typeof studioCalculatorDone>;

        const handleContent = (raw: string) => {
            if (params.isCancelled?.()) throw new DOMException("Stopped", "AbortError");
            const data = JSON.parse(raw);
            if (native && !privateConversation && !nativeIdentity) throw new Error("omni_native_text_selection_changed");
            if (!data.text) return;
            buffer += data.text;
            partialAnswer = buffer;
            if (!firstChunkLogged) {
                const timing = uiTimingsRef.current.get(simpleRequestId);
                if (timing && timing.ttftMs === undefined) {
                    recordUiTiming(simpleRequestId, { ttftMs: Date.now() - timing.t0 });
                }
                firstChunkLogged = true;
            }
            updateSimpleStream(clientId, { text: buffer, status: "W toku" });
            upsertLocalHistory("assistant", buffer);
        };
        const handleStart = (raw: string) => {
            const metadata = raw.trim() ? JSON.parse(raw) : {};
            privateConversation = metadata.response_source === "conversation_provider";
            if (privateConversation) {
                accounting = undefined;
                recordAccounting("PROCESSING");
                return;
            }
            if (native) acceptNativeIdentity(metadata.model_identity);
            if (!openRouter) return;
            provenance = readOpenRouterMetadata(metadata);
            recordAccounting("PROCESSING");
        };
        const handleCost = (raw: string) => {
            const cost = readOpenRouterCost(JSON.parse(raw));
            if (cost && openRouter && !privateConversation) {
                accounting = cost;
                recordAccounting("PROCESSING");
            }
        };
        const handleDone = (raw: string) => {
            if (privateConversation) {
                streamCompleted = true;
                return;
            }
            const completion = openRouter || native || (params.studioNormal && raw.trim()) ? JSON.parse(raw) : {};
            if (params.studioNormal) studioCalculator = studioCalculatorDone(completion, native);
            if (native) {
              if (!nativeIdentity) throw new Error("omni_native_text_selection_changed");
              acceptNativeIdentity(completion.model_identity);
            }
            if (openRouter) {
                provenance = readOpenRouterMetadata(completion);
                actualUsage = readOpenRouterUsage(completion.usage, completion.usage_source);
            }
            const cost = readOpenRouterCost(completion.cost);
            if (cost && openRouter) accounting = cost;
            streamCompleted = true;
        };
        const handleError = (raw: string) => {
            const data = JSON.parse(raw);
            throw new Error(data.error || "Wystąpił błąd strumieniowania.");
        };
        const eventHandlers = new Map<string, (raw: string) => void>([
            ["content", handleContent],
            ["start", handleStart],
            ["cost", handleCost],
            ["done", handleDone],
            ["error", handleError],
        ]);
        const parser = createParser({
            onEvent: message => eventHandlers.get(message.event ?? "")?.(message.data),
        });

        await readSimpleTaskStream(reader, chunk => parser.feed(chunk));

        if (privateConversation && !streamCompleted) throw new Error("conversation_provider_stream_incomplete");
        assertCompletedRemoteStream(activeServerInfo, streamCompleted);
        if (!privateConversation) params.onCompleted?.(buffer);
        updateSimpleStream(clientId, { text: buffer, status: "COMPLETED", done: true });
        const duration = Date.now() - startedAt;
        const timestamp = new Date().toISOString();
        const simpleModelName = privateConversation ? undefined : selectedLlmModel || undefined;
        const simpleEndpoint = privateConversation ? undefined : activeServerInfo?.active_endpoint ?? undefined;
        setLocalSessionHistory((prev) => {
            const next = [...prev];
            upsertHistoryEntry(next, simpleRequestId, "user", trimmed, timestamp, resolvedSession);
            upsertHistoryEntry(next, simpleRequestId, "assistant", buffer, timestamp, resolvedSession);
            const idx = next.findIndex(
                (entry) =>
                    entry.request_id === simpleRequestId &&
                    entry.role === "assistant",
            );
            if (idx >= 0) {
                next[idx] = {
                    ...next[idx],
                    pending: false,
                    ...(nativeIdentity ? {model_identity: nativeIdentity} : {}),
                    status: "COMPLETED",
                };
            }
            return next;
        });
        const timing = uiTimingsRef.current.get(simpleRequestId);
        const steps = buildSimpleRequestSteps(timing, timestamp);
        const simpleProvider = privateConversation ? "conversation_provider" : activeServerInfo?.active_server ?? activeServerInfo?.runtime_id?.split("@")[0] ?? "local";
        setSimpleRequestDetails((prev) => ({
            ...prev,
            [simpleRequestId]: {
                request_id: simpleRequestId,
                prompt: trimmed,
                status: "COMPLETED",
                model: simpleModelName,
                llm_provider: simpleProvider,
                llm_model: simpleModelName ?? null,
                llm_model_name: simpleModelName ?? null,
                llm_endpoint: simpleEndpoint ?? null,
                llm_config_hash: privateConversation ? null : activeServerInfo?.config_hash ?? null,
                llm_runtime_id: privateConversation ? null : activeServerInfo?.runtime_id ?? null,
                ...(nativeIdentity ? {model_identity: nativeIdentity} : {}),
                ...(studioCalculator ? { studioCalculator } : {}),
                ...(accounting ? {openrouter_cost: accounting, openrouter_metadata: provenance, ...(actualUsage ? {openrouter_usage: actualUsage} : {})} : {}),
                forced_tool: null,
                forced_provider: null,
                session_id: resolvedSession ?? null,
                created_at: timestamp,
                finished_at: timestamp,
                duration_ms: Number.isFinite(duration) ? Math.round(duration) : null,
                duration_seconds: Number.isFinite(duration) ? Math.round((duration / 1000) * 100) / 100 : null,
                steps,
            },
        }));
        // Public source receipts are only available in persisted session history.
        if (params.studioNormal && resolvedSession && streamCompleted && !studioCalculator) {
            void params.refreshSessionHistory?.().catch(() => undefined);
        }
        // The stream already persisted the conversation. Index it without blocking the next send.
        if (!privateConversation && !params.studioNormal && resolvedSession && headerRequestId && ingestMemoryEntry) {
            void ingestMemoryEntry({
                text: buffer,
                category: "assistant",
                sessionId: resolvedSession,
                directRequestId: headerRequestId,
                userId: "user_default",
                pinned: true,
                memoryType: "fact",
                scope: "session",
                timestamp,
            }).catch((err) => {
                console.warn("Nie udało się zapisać pamięci dla trybu prostego:", err);
            });
        }
        updateDurationMetrics({ duration, setLastResponseDurationMs, setResponseDurations });
        globalThis.window.setTimeout(() => {
            dropOptimisticRequest(clientId);
            clearSimpleStream(clientId);
        }, 200);
    } catch (error_) {
        recordAccounting("FAILED");
        failSimpleTaskSend(params, resolvedRequestId, error_, openRouter && !privateConversation, partialAnswer);
    } finally {
        setSending(false);
    }
}

export async function handleStandardTaskSend(params: {
    onAccepted?: () => void;
    isCancelled?: () => boolean;
    cancelTask?: (id: string, session: string) => Promise<void>;
    trimmed: string;
    useNotes?: boolean;
    labMode: boolean;
    generationParams: GenerationParams | null;
    runtimeOverride: RuntimeOverride;
    activeServerInfo: ActiveServerInfo;
    parsed: ParsedSlashCommand;
    forcedIntent: string | null;
    language: string;
    resolvedSession: string | null;
    clientId: string;
    sendTask: ChatSendParams["sendTask"];
    linkOptimisticRequest: ChatSendParams["linkOptimisticRequest"];
    setLocalSessionHistory: ChatSendParams["setLocalSessionHistory"];
    refreshTasks: ChatSendParams["refreshTasks"];
    refreshQueue: ChatSendParams["refreshQueue"];
    refreshHistory: ChatSendParams["refreshHistory"];
    refreshSessionHistory: ChatSendParams["refreshSessionHistory"];
    dropOptimisticRequest: ChatSendParams["dropOptimisticRequest"];
    setMessage: ChatSendParams["setMessage"];
    setSending: ChatSendParams["setSending"];
    t: (key: string, vars?: Record<string, string | number>) => string;
}) {
    const {
        trimmed,
        labMode,
        generationParams,
        runtimeOverride,
        activeServerInfo,
        parsed,
        forcedIntent,
        language,
        resolvedSession,
        clientId,
        sendTask,
        linkOptimisticRequest,
        setLocalSessionHistory,
        refreshTasks,
        refreshQueue,
        refreshHistory,
        refreshSessionHistory,
        dropOptimisticRequest,
        setMessage,
        setSending,
        t,
    } = params;
    try {
        const createdTimestamp = new Date().toISOString();
        setLocalSessionHistory((prev) => {
            const hasAssistantPlaceholder = prev.some(
                (entry) => entry.request_id === clientId && entry.role === "assistant",
            );
            if (hasAssistantPlaceholder) return prev;
            return [
                ...prev,
                {
                    role: "assistant",
                    content: "",
                    pending: true,
                    status: "PENDING",
                    request_id: clientId,
                    timestamp: createdTimestamp,
                    session_id: resolvedSession ?? undefined,
                },
            ];
        });

        const res = await sendTask({
            content: trimmed,
            storeKnowledge: params.useNotes === undefined && !labMode,
            useNotes: params.useNotes,
            generationParams,
            runtimeMeta: buildRuntimeMeta(runtimeOverride, activeServerInfo),
            extraContext: null,
            forcedRoute: {
                tool: parsed.forcedTool,
                provider: parsed.forcedProvider,
            },
            forcedIntent,
            preferredLanguage: language as ("pl" | "en" | "de" | null),
            sessionId: resolvedSession,
            preferenceScope: "session",
        });
        const resolvedId = res.task_id ?? null;
        if (params.isCancelled?.()) {
            if (resolvedId && resolvedSession) await params.cancelTask?.(resolvedId, resolvedSession);
            setLocalSessionHistory(previous => previous.map(entry => entry.request_id === clientId
                ? { ...entry, pending: false, status: "CANCELLED" } : entry));
            dropOptimisticRequest(clientId);
            return;
        }
        params.onAccepted?.();
        linkOptimisticRequest(clientId, resolvedId);
        if (resolvedId) {
            reconcileRequestId(setLocalSessionHistory, clientId, resolvedId);
        }
        const displayId = resolvedId ?? t("cockpit.chatMessages.taskPendingId");
        setMessage(t("cockpit.chatMessages.taskSent", { id: displayId }));
        await Promise.all([refreshTasks(), refreshQueue(), refreshHistory(), refreshSessionHistory()]);
    } catch (err) {
        setLocalSessionHistory((prev) =>
            prev.filter(
                (entry) =>
                    !(
                        entry.request_id === clientId &&
                        entry.role === "assistant" &&
                        !(entry.content ?? "").trim()
                    ),
            ),
        );
        dropOptimisticRequest(clientId);
        setMessage(err instanceof Error ? err.message : t("cockpit.chatMessages.taskSendError"));
    } finally {
        setSending(false);
    }
}

export async function handleRuntimeSwitch(params: {
    parsed: ParsedSlashCommand;
    activeServerInfo: ActiveServerInfo;
    selectedLlmModel: string;
    setActiveLlmRuntime: ChatSendParams["setActiveLlmRuntime"];
    refreshActiveServer: () => void;
    setMessage: (message: string | null) => void;
    confirm: (message: string) => boolean;
    t: (key: string, vars?: Record<string, string | number>) => string;
}) {
    const { parsed, activeServerInfo, selectedLlmModel, setActiveLlmRuntime, refreshActiveServer, setMessage, confirm, t } = params;

    const forcedRuntimeProvider = resolveForcedRuntimeProvider(parsed.forcedProvider);
    const activeRuntime = activeServerInfo?.active_server ?? null;

    if (forcedRuntimeProvider && activeRuntime !== forcedRuntimeProvider) {
        const label = forcedRuntimeProvider === "openai" ? "OpenAI" : "Gemini";
        const confirmed = confirm(
            t("cockpit.runtime.switchConfirm", { label })
        );
        if (!confirmed) {
            setMessage(t("cockpit.runtime.switchCancelled"));
            return { success: false, runtimeOverride: null };
        }
        try {
            const runtime = await setActiveLlmRuntime(forcedRuntimeProvider as "openai" | "google" | "openrouter", selectedLlmModel);
            refreshActiveServer();
            return {
                success: true,
                runtimeOverride: {
                    configHash: runtime.config_hash ?? null,
                    runtimeId: runtime.runtime_id ?? null,
                }
            };
        } catch (err) {
            setMessage(err instanceof Error ? err.message : t("cockpit.runtime.switchError"));
            return { success: false, runtimeOverride: null };
        }
    }
    return { success: true, runtimeOverride: null };
}
