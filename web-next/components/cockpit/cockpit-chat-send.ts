"use client";

import { isNativeTextRuntime } from "@/lib/native-text-chat";
import { isSelectableChatModel } from "@/lib/chat-model-options";
import { normalizeRuntimeId } from "@/lib/cockpit-runtime-selection";
import { apiFetch } from "@/lib/api-client";
import { runtimeControlErrorHint } from "@/lib/runtime-control-error";
import { useCallback, useEffect, useRef } from "react";
import { quoteOpenRouterChat, cancelSimpleChatStream, getSimpleChatCancellationRevision } from "@/hooks/use-api";
import { pendingOpenRouterCost, type OpenRouterQuote } from "@/lib/openrouter-chat";
import { publishOpenRouterQuote } from "@/lib/openrouter-quote-state";
import { allowsOpenRouterChat, isGuardedChatRuntime, isOpenRouterRuntime } from "@/lib/remote-chat";
import { appendVastChatTurn, vastChatHistoryKey, type VastChatTurn } from "@/lib/vast-chat-history";
import { useTranslation } from "@/lib/i18n";
import { boundChatHistory } from "@/components/chat/history-budget";
import { parseInputCommand } from "@/lib/slash-commands";

import {
  ChatSendParams,
  handleRuntimeSwitch,
  handleSimpleTaskSend,
  handleStandardTaskSend,
  buildSimpleStreamRequestPayload,
  addInitialSimpleUserHistoryEntry,
} from "./chat-send-helpers";

export function prepareChatHistory(
  runtimeId: string | null | undefined,
  history: ChatSendParams["conversationHistory"],
  currentLength: number,
) {
  if (!history || isNativeTextRuntime(runtimeId)) return history;
  return boundChatHistory(history, currentLength);
}

function resolveSession(
  parsed: ReturnType<typeof parseInputCommand>,
  sessionId: string | null,
  resetSession: () => string | null,
): string | null {
  if (!parsed.sessionReset) {
    return sessionId;
  }
  return resetSession() ?? sessionId;
}

function getServerSwitchErrorMessage(err: unknown, fallback: string, t: (key: string) => string): string {
  return runtimeControlErrorHint(err, t) ?? (err instanceof Error ? err.message : fallback);
}

function isCloudRuntimeServer(server: string): server is "openai" | "google" | "openrouter" {
  return server === "openai" || server === "google" || server === "openrouter";
}

function shouldUseSimpleMode(
  chatMode: ChatSendParams["chatMode"],
  parsed: ReturnType<typeof parseInputCommand>,
): boolean {
  return (
    chatMode === "direct" &&
    !parsed.forcedTool &&
    !parsed.forcedProvider &&
    !parsed.sessionReset
  );
}

function shouldUseStudioNormal(
  lightNormal: ChatSendParams["lightNormal"],
  chatMode: ChatSendParams["chatMode"],
  parsed: ReturnType<typeof parseInputCommand>,
  materialIds: ChatSendParams["materialIds"],
  activeServerInfo: ChatSendParams["activeServerInfo"],
): boolean {
  return Boolean(
    lightNormal && chatMode === "normal" && !parsed.forcedTool && !parsed.forcedProvider
    && !materialIds?.length && activeServerInfo?.active_server === "ollama"
    && !isGuardedChatRuntime(activeServerInfo.runtime_id),
  );
}

export function resolveEffectiveChatModelSelection(
  selectedLlmModel: string,
  activeModel: string | null | undefined,
  selectedRuntime = "",
  activeRuntime = "",
): string {
  const selected = (selectedLlmModel || "").trim();
  if (selected) return isSelectableChatModel({name:selected,runtime_id:normalizeRuntimeId(selectedRuntime || activeRuntime)}) ? selected : "";
  if (selectedRuntime !== activeRuntime && [selectedRuntime, activeRuntime].some(runtime => runtime === "vast_ollama" || runtime === "openrouter")) return "";
  const fallback = String(activeModel || "").trim();
  return isSelectableChatModel({name:fallback,runtime_id:normalizeRuntimeId(selectedRuntime || activeRuntime)}) ? fallback : "";
}

export async function syncTargetServerIfNeeded(params: {
  selectedLlmServer: string;
  selectedLlmModel: string;
  activeServerInfo: ChatSendParams["activeServerInfo"];
  setActiveLlmRuntime: ChatSendParams["setActiveLlmRuntime"];
  setActiveLlmServer: ChatSendParams["setActiveLlmServer"];
  refreshActiveServer: ChatSendParams["refreshActiveServer"];
  setMessage: ChatSendParams["setMessage"];
  t: (key: string) => string;
}): Promise<ChatSendParams["activeServerInfo"] | false> {
  const targetServer = (params.selectedLlmServer || "").toLowerCase().trim();
  const activeServer = (params.activeServerInfo?.active_server || "").toLowerCase().trim();
  const candidate = params.selectedLlmModel || (targetServer === activeServer ? params.activeServerInfo?.active_model : "") || "";
  if (!isSelectableChatModel({name:candidate,runtime_id:normalizeRuntimeId(targetServer || activeServer)})) {
    params.setMessage(params.t("models.status.chooseGemmaVariant"));
    return false;
  }
  const sameModel = !params.selectedLlmModel || params.selectedLlmModel === params.activeServerInfo?.active_model;
  const identityReady = targetServer !== "openrouter" || Boolean(
    params.activeServerInfo?.active_model
    && params.activeServerInfo.runtime_id === "openrouter@" + params.activeServerInfo.active_model
    && params.activeServerInfo.config_hash?.trim(),
  );
  if (!targetServer || (targetServer === activeServer && sameModel && identityReady)) return params.activeServerInfo;
  try {
    const switched = isCloudRuntimeServer(targetServer)
      ? await params.setActiveLlmRuntime(targetServer, params.selectedLlmModel)
      : await params.setActiveLlmServer(targetServer, params.selectedLlmModel);
    params.refreshActiveServer();
    return { ...params.activeServerInfo, ...switched, active_server: targetServer };
  } catch (err) {
    params.setMessage(getServerSwitchErrorMessage(err, params.t("cockpit.chatMessages.serverSwitchError"), params.t));
    return false;
  }
}

async function ensureSelectedModelIsActive(params: {
  activeServerInfo: ChatSendParams["activeServerInfo"];
  selectedLlmModel: string;
  ensureModelActive: ChatSendParams["ensureModelActive"];
  setMessage: ChatSendParams["setMessage"];
  t: (key: string) => string;
}): Promise<boolean> {
  const activeModel = (params.activeServerInfo?.active_model || "").trim().toLowerCase();
  const selectedModel = (params.selectedLlmModel || "").trim().toLowerCase();
  if (!selectedModel || selectedModel === activeModel || !params.ensureModelActive) {
    return true;
  }
  const activated = await params.ensureModelActive(params.selectedLlmModel);
  if (activated) return true;
  params.setMessage(params.t("cockpit.chatMessages.serverSwitchError"));
  return false;
}

async function executeSendFlow(params: {
  shouldUseSimple: boolean;
  taskParams: Parameters<typeof handleSimpleTaskSend>[0];
  standardParams: Parameters<typeof handleStandardTaskSend>[0];
}) {
  if (params.shouldUseSimple) {
    await handleSimpleTaskSend(params.taskParams);
    return;
  }
  await handleStandardTaskSend(params.standardParams);
}

async function prepareOpenRouterQuote(params: {
  activeServerInfo: ChatSendParams["activeServerInfo"];
  trimmed: string;
  selectedModel: string;
  generationParams: ChatSendParams["generationParams"];
  resolvedSession: string;
  history: VastChatTurn[] | undefined;
  materialIds?: string[];
  setMessage: ChatSendParams["setMessage"];
  t: (key: string) => string;
}): Promise<OpenRouterQuote | undefined | false> {
  if (!isOpenRouterRuntime(params.activeServerInfo?.runtime_id) && params.activeServerInfo?.active_server !== "openrouter") {
    return undefined;
  }
  try {
    const quote = await quoteOpenRouterChat(buildSimpleStreamRequestPayload(
      params.trimmed, params.selectedModel, params.generationParams,
      params.resolvedSession, params.activeServerInfo, params.history, params.materialIds,
    ));
    publishOpenRouterQuote(params.selectedModel, params.resolvedSession, quote);
    return quote;
  } catch {
    params.setMessage(params.t("cockpit.openrouter.quoteFailed"));
    return false;
  }
}

function recordStandardRequestHistory(params: {
  shouldUseSimple: boolean;
  clientId: string;
  trimmed: string;
  resolvedSession: string | null;
  setLocalSessionHistory: ChatSendParams["setLocalSessionHistory"];
  uiTimingsRef: ChatSendParams["uiTimingsRef"];
  recordUiTiming: ChatSendParams["recordUiTiming"];
}): void {
  if (params.shouldUseSimple) return;
  addInitialSimpleUserHistoryEntry(
    params.setLocalSessionHistory,
    params.clientId,
    params.trimmed,
    new Date().toISOString(),
    params.resolvedSession,
  );
  const timing = params.uiTimingsRef.current.get(params.clientId);
  if (timing && timing.historyMs === undefined) {
    params.recordUiTiming(params.clientId, { historyMs: Date.now() - timing.t0 });
  }
}

type SendContextParams = Pick<ChatSendParams,
  "selectedLlmModel" | "activeServerInfo" | "selectedLlmServer" | "chatMode" |
  "sessionId" | "resetSession" | "setMessage"
>;

function resolveChatSendContext(payload: string, params: SendContextParams, t: (key: string) => string) {
  const { selectedLlmModel, activeServerInfo, selectedLlmServer, chatMode, sessionId, resetSession, setMessage } = params;
    const parsed = parseInputCommand(payload);
    const trimmed = parsed.cleaned.trim();
    if (!trimmed) {
      setMessage(t("cockpit.chatMessages.emptyPrompt"));
      return null;
    }
    if (isNativeTextRuntime(activeServerInfo?.runtime_id) && (chatMode !== "direct" || parsed.forcedTool || parsed.forcedProvider || parsed.sessionReset)) {
      setMessage(t("chat2.nativeText.unsupported")); return null;
    }
    const academy = parsed.forcedTool === "academy";
    const effectiveSelectedModel = academy ? "" : resolveEffectiveChatModelSelection(
      selectedLlmModel,
      activeServerInfo?.active_model,
      selectedLlmServer,
      activeServerInfo?.active_server ?? "",
    );
    if (!academy && selectedLlmServer && !effectiveSelectedModel) {
      setMessage(t("cockpit.chatMessages.modelSelectionRequired"));
      return null;
    }

    if (!academy && !allowsOpenRouterChat(selectedLlmServer || activeServerInfo?.active_server || "", shouldUseSimpleMode(chatMode, parsed))) {
      setMessage(t("cockpit.openrouter.directOnly"));
      return null;
    }

    const resolvedSession = resolveSession(parsed, sessionId, resetSession);
    if (!resolvedSession) {
      setMessage(t("cockpit.chatMessages.sessionInitializing"));
      return null;
    }

    return { academy, parsed, trimmed, effectiveSelectedModel, resolvedSession };
}

type SendRuntimeParams = Pick<ChatSendParams,
  "activeServerInfo" | "selectedLlmServer" | "setActiveLlmRuntime" | "setActiveLlmServer" |
  "refreshActiveServer" | "ensureModelActive" | "setMessage"
>;

async function prepareSendRuntime(
  context: NonNullable<ReturnType<typeof resolveChatSendContext>>,
  params: SendRuntimeParams,
  cancelled: () => boolean,
  t: (key: string) => string,
) {
  if (context.academy) {
    return { runtimeOverride: null, activeServerInfo: null };
  }

  if (isNativeTextRuntime(params.activeServerInfo?.runtime_id)) {
    return {runtimeOverride: null, activeServerInfo: params.activeServerInfo};
  }
  const selectedLlmModel = context.effectiveSelectedModel;
  const switched = await handleRuntimeSwitch({
    parsed: context.parsed,
    activeServerInfo: params.activeServerInfo,
    selectedLlmModel,
    setActiveLlmRuntime: params.setActiveLlmRuntime,
    refreshActiveServer: params.refreshActiveServer,
    setMessage: params.setMessage,
    confirm: (message) => globalThis.window.confirm(message),
    t,
  });
  if (cancelled() || !switched.success) return null;

  const activeServerInfo = await syncTargetServerIfNeeded({ ...params, selectedLlmModel, t });
  if (cancelled() || activeServerInfo === false) return null;

  const modelOk = await ensureSelectedModelIsActive({
    activeServerInfo,
    selectedLlmModel,
    ensureModelActive: params.ensureModelActive,
    setMessage: params.setMessage,
    t,
  });
  if (cancelled() || !modelOk) return null;

  return { runtimeOverride: switched.runtimeOverride, activeServerInfo };
}

function releaseSendPreparation(
  dispatched: boolean,
  preparing: boolean,
  inFlight: { current: boolean },
  setSending: ChatSendParams["setSending"],
): void {
  if (dispatched) return;
  inFlight.current = false;
  if (preparing) setSending(false);
}

export function useChatSend(params: ChatSendParams) {
  const {
    materialIds,
    conversationHistory,
    lightNormal,
    manualChatNotes,
    labMode,
    chatMode,
    generationParams,
    selectedLlmModel,
    selectedLlmServer,
    activeServerInfo,
    sessionId,
    language,
    resetSession,
    refreshActiveServer,
    setActiveLlmRuntime,
    setActiveLlmServer,
    ensureModelActive,
    sendSimpleChatStream,
    sendTask,
    ingestMemoryEntry,
    refreshTasks,
    refreshQueue,
    refreshHistory,
    refreshSessionHistory,
    enqueueOptimisticRequest,
    linkOptimisticRequest,
    dropOptimisticRequest,
    updateSimpleStream,
    recordUiTiming,
    uiTimingsRef,
    clearSimpleStream,
    setLocalSessionHistory,
    setSimpleRequestDetails,
    setMessage,
    setSending,
    setLastResponseDurationMs,
    setResponseDurations,
    scrollChatToBottom,
    autoScrollEnabled: autoScrollEnabledRef,
  } = params;

  const t = useTranslation();
  const vastHistory = useRef(new Map<string, VastChatTurn[]>());
  const inFlight = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; cancelSimpleChatStream(); };
  }, [sessionId]);

  return useCallback(async (payload: string, useNotes = false, polishVoice = false) => {
    if (inFlight.current) return false;
    inFlight.current = true;
    const revision = getSimpleChatCancellationRevision();
    const cancelled = () => !mounted.current || revision !== getSimpleChatCancellationRevision();
    let dispatched = false;
    let preparing = false;
    try {
    const context = resolveChatSendContext(payload, {
      selectedLlmModel, activeServerInfo, selectedLlmServer, chatMode, sessionId, resetSession, setMessage,
    }, t);
    if (!context) return false;
    const { academy, parsed, trimmed, effectiveSelectedModel, resolvedSession } = context;

    setSending(true); preparing = true; setMessage(null);
    const runtime = await prepareSendRuntime(context, {
      activeServerInfo, selectedLlmServer, setActiveLlmRuntime, setActiveLlmServer,
      refreshActiveServer, ensureModelActive, setMessage,
    }, cancelled, t);
    if (!runtime || cancelled()) return false;
    const { runtimeOverride, activeServerInfo: effectiveActiveServerInfo } = runtime;

    autoScrollEnabledRef.current = true;
    scrollChatToBottom();

    const studioNormal = shouldUseStudioNormal(
      lightNormal, chatMode, parsed, materialIds, effectiveActiveServerInfo,
    );
    const shouldUseSimple = studioNormal || shouldUseSimpleMode(chatMode, parsed);
    const historyKey = vastChatHistoryKey(effectiveActiveServerInfo?.runtime_id, effectiveSelectedModel, resolvedSession, effectiveActiveServerInfo?.config_hash);
    const historySource = conversationHistory ?? (historyKey ? vastHistory.current.get(historyKey) ?? [] : undefined);
    const history = prepareChatHistory(effectiveActiveServerInfo?.runtime_id, historySource, trimmed.length);
    const quote = await prepareOpenRouterQuote({
      activeServerInfo: effectiveActiveServerInfo,
      trimmed,
      selectedModel: effectiveSelectedModel,
      generationParams,
      resolvedSession,
      history,
      materialIds,
      setMessage,
      t,
    });
    if (cancelled() || quote === false) return false;

    const forcedIntent = !academy && chatMode === "complex" ? "COMPLEX_PLANNING" : null;
    const clientId = enqueueOptimisticRequest(trimmed, {
      tool: parsed.forcedTool,
      provider: parsed.forcedProvider,
      intent: forcedIntent ?? undefined,
      simpleMode: shouldUseSimple,
    });

    recordStandardRequestHistory({
      shouldUseSimple,
      clientId,
      trimmed,
      resolvedSession,
      setLocalSessionHistory,
      uiTimingsRef,
      recordUiTiming,
    });


    let acknowledge!: (accepted: boolean) => void;
    const acknowledged = new Promise<boolean>(resolve => { acknowledge = resolve; });
    const taskParams = {
      onAccepted: () => acknowledge(true),
      isCancelled: cancelled,
      cancelTask: async (id: string, session: string) => { await apiFetch("/api/v1/chat/tasks/" + encodeURIComponent(id) + "/cancel", { method: "POST", body: JSON.stringify({ session_id: session }) }); },
      materialIds,
      ...(conversationHistory ? { history } : {}),
      ...(historyKey ? {
        history,
        onCompleted: (answer: string) => {
          const history = appendVastChatTurn(vastHistory.current.get(historyKey) ?? [], trimmed, answer);
          vastHistory.current.clear();
          vastHistory.current.set(historyKey, history);
        },
      } : {}),
      ...(quote ? {expectedQuoteHash: quote.quote_hash, initialCost: {...pendingOpenRouterCost(), estimated_usd: quote.estimated_usd}} : {}),
      clientId,
      trimmed,
      resolvedSession,
      generationParams,
      selectedLlmModel: effectiveSelectedModel,
      activeServerInfo: effectiveActiveServerInfo,
      t,
      sendSimpleChatStream,
      linkOptimisticRequest,
      setLocalSessionHistory,
      updateSimpleStream,
      recordUiTiming,
      uiTimingsRef,
      setSimpleRequestDetails,
      refreshSessionHistory,
      studioNormal,
      polishVoice,
      useNotes: manualChatNotes && chatMode === "normal" ? useNotes : undefined,
      ingestMemoryEntry,
      setLastResponseDurationMs,
      setResponseDurations,
      dropOptimisticRequest,
      clearSimpleStream,
      setMessage,
      setSending,
    };
    if (cancelled()) return false;
    dispatched = true;
    executeSendFlow({
      shouldUseSimple,
      taskParams,
      standardParams: {
        ...taskParams,
        labMode: labMode || academy,
        runtimeOverride,
        parsed,
        forcedIntent,
        language,
        sendTask,
        refreshTasks,
        refreshQueue,
        refreshHistory,
        refreshSessionHistory,
        t,
      },
    }).catch((error) => {
      const message = error instanceof Error ? error.message : t("cockpit.chatMessages.serverSwitchError");
      setMessage(message);
      setSending(false);
    }).finally(() => { inFlight.current = false; acknowledge(false); });

    return await acknowledged;
    } finally {
      releaseSendPreparation(dispatched, preparing, inFlight, setSending);
    }
  }, [
    activeServerInfo,
    materialIds,
    conversationHistory,
    autoScrollEnabledRef,
    chatMode,
    clearSimpleStream,
    dropOptimisticRequest,
    enqueueOptimisticRequest,
    generationParams,
    ingestMemoryEntry,
    language,
    lightNormal,
    manualChatNotes,
    linkOptimisticRequest,
    recordUiTiming,
    refreshActiveServer,
    refreshHistory,
    refreshQueue,
    refreshSessionHistory,
    refreshTasks,
    resetSession,
    scrollChatToBottom,
    selectedLlmModel,
    selectedLlmServer,
    sendSimpleChatStream,
    sendTask,
    sessionId,
    t,
    labMode,
    setLastResponseDurationMs,
    setLocalSessionHistory,
    setMessage,
    setResponseDurations,
    setSending,
    setSimpleRequestDetails,
    setActiveLlmRuntime,
    setActiveLlmServer,
    ensureModelActive,
    uiTimingsRef,
    updateSimpleStream,
  ]);
}
