"use client";

import { useState } from "react";
import { useRuntimeFormSelection } from "@/hooks/use-runtime-form-selection";
import type { ActiveRuntimeInfo } from "@/lib/cockpit-runtime-selection";
import type {
    GenerationParams,
    GenerationSchema,
    HistoryRequestDetail,
    Task,
} from "@/lib/types";
import { LogEntryType } from "@/lib/logs";

import type { ChatMode } from "@/components/cockpit/cockpit-chat-thread";
import { useOptimisticRequests } from "@/components/cockpit/cockpit-chat-hooks";

export function useCockpitInteractiveState(initialChatMode: ChatMode = "normal", active?: ActiveRuntimeInfo | null) {
    const [chatMode, setChatMode] = useState<ChatMode>(initialChatMode);
    const [sending, setSending] = useState(false);
    const [message, setMessage] = useState<string | null>(null);
    const {
        selectedServer: selectedLlmServer,
        selectedModel: selectedLlmModel,
        setSelectedServer: setSelectedLlmServer,
        setSelectedModel: setSelectedLlmModel,
    } = useRuntimeFormSelection(active);

    // History detail
    const [historyDetail, setHistoryDetail] =
        useState<HistoryRequestDetail | null>(null);
    const [loadingHistory, setLoadingHistory] = useState(false);
    const [historyError, setHistoryError] = useState<string | null>(null);

    // Logs
    const [pinnedLogs, setPinnedLogs] = useState<LogEntryType[]>([]);
    const [logFilter, setLogFilter] = useState("");

    // Selection
    const [selectedRequestId, setSelectedRequestId] = useState<string | null>(
        null,
    );
    const [selectedTask, setSelectedTask] = useState<Task | null>(null);
    const [copyStepsMessage, setCopyStepsMessage] = useState<string | null>(null);

    // Feedback
    const [feedbackByRequest, setFeedbackByRequest] = useState<
        Record<
            string,
            {
                rating?: "up" | "down" | null;
                comment?: string;
                message?: string | null;
            }
        >
    >({});
    const [feedbackSubmittingId, setFeedbackSubmittingId] = useState<
        string | null
    >(null);

    // Actions
    const [gitAction, setGitAction] = useState<"sync" | "undo" | null>(null);
    const [memoryAction, setMemoryAction] = useState<
        null | "session" | "global"
    >(null);

    // Tuning
    const [generationParams, setGenerationParams] =
        useState<GenerationParams | null>(null);
    const [modelSchema, setModelSchema] = useState<GenerationSchema | null>(
        null,
    );
    const [loadingSchema, setLoadingSchema] = useState(false);
    const [tuningSaving, setTuningSaving] = useState(false);

    // Timings
    const [lastResponseDurationMs, setLastResponseDurationMs] = useState<
        number | null
    >(null);
    const [responseDurations, setResponseDurations] = useState<number[]>([]);

    // Optimistic
    const optimistic = useOptimisticRequests<HistoryRequestDetail>(chatMode);

    return {
        state: {
            chatMode,
            sending,
            message,
            selectedLlmServer,
            selectedLlmModel,
            historyDetail,
            loadingHistory,
            historyError,
            pinnedLogs,
            logFilter,
            selectedRequestId,
            selectedTask,
            copyStepsMessage,
            feedbackByRequest,
            feedbackSubmittingId,
            gitAction,
            memoryAction,
            generationParams,
            modelSchema,
            loadingSchema,
            tuningSaving,
            lastResponseDurationMs,
            responseDurations,
        },
        setters: {
            setChatMode,
            setSending,
            setMessage,
            setSelectedLlmServer,
            setSelectedLlmModel,
            setHistoryDetail,
            setLoadingHistory,
            setHistoryError,
            setPinnedLogs,
            setLogFilter,
            setSelectedRequestId,
            setSelectedTask,
            setCopyStepsMessage,
            setFeedbackByRequest,
            setFeedbackSubmittingId,
            setGitAction,
            setMemoryAction,
            setGenerationParams,
            setModelSchema,
            setLoadingSchema,
            setTuningSaving,
            setLastResponseDurationMs,
            setResponseDurations,
        },
        optimistic,
    };
}
