import { runtimeControlErrorHint } from "@/lib/runtime-control-error";
import { useState, useMemo, useCallback } from "react";
import { chatModelLabel, preferChatModelAliases, isSelectableChatModel } from "@/lib/chat-model-options";
import { useToast } from "@/components/ui/toast";
import { useLanguage } from "@/lib/i18n";
import { ApiError } from "@/lib/api-client";
import { canonicalRuntimeId } from "@/lib/runtime-id";
import { useRuntimeFormSelection } from "@/hooks/use-runtime-form-selection";
import { buildRuntimeStateViewFromActiveServer } from "@/lib/voice-runtime-state";
import type {
    ActiveLlmServerResponse,
    LlmRuntimeModelOption,
    ModelInfo,
    ModelsResponse,
} from "@/lib/types";
import {
    removeRegistryModel,
    releaseAllModelResources,
    useModelResources,
    type ModelResourcesResult,
    setActiveLlmRuntime,
    setActiveLlmServer,
    useActiveLlmServer,
    useLlmRuntimeOptions,
    useModelOperations,
    useModels,
} from "@/hooks/use-api";
import { getRuntimeForProvider, normalizeProvider } from "../models-helpers";

const isCloudRuntime = (runtime: string): runtime is "openai" | "google" | "openrouter" =>
    runtime === "openai" || runtime === "google" || runtime === "openrouter";

const ERROR_DETAIL_KEYS = ["detail", "message", "error", "reason"] as const;

function readTrimmedString(value: unknown): string | null {
    if (typeof value !== "string") return null;
    const trimmed = value.trim();
    return trimmed || null;
}

function resolveNestedErrorDetail(value: unknown): string | null {
    if (!value || typeof value !== "object") return null;
    const nested = value as Record<string, unknown>;
    for (const key of ERROR_DETAIL_KEYS) {
        const detail = readTrimmedString(nested[key]);
        if (detail) return detail;
    }
    return null;
}

function resolveApiErrorDetail(data: unknown): string | null {
    const directDetail = readTrimmedString(data);
    if (directDetail) return directDetail;
    if (!data || typeof data !== "object") {
        return null;
    }
    const payload = data as Record<string, unknown>;
    const candidates = ERROR_DETAIL_KEYS.map((key) => payload[key]);
    for (const candidate of candidates) {
        const candidateDetail = readTrimmedString(candidate);
        if (candidateDetail) return candidateDetail;
        const nestedDetail = resolveNestedErrorDetail(candidate);
        if (nestedDetail) return nestedDetail;
    }
    return null;
}

export function resolveRuntimeActivationErrorMessage(
    error: unknown,
    fallbackMessage = "Nie udało się aktywować runtime.",
): string {
    if (error instanceof ApiError) {
        const detail = resolveApiErrorDetail(error.data);
        if (detail) {
            return detail;
        }
        return `${fallbackMessage} (HTTP ${error.status}).`;
    }
    if (error instanceof Error) {
        const message = error.message.trim();
        if (message) return message;
    }
    return fallbackMessage;
}

export function buildInstalledBuckets(
    data: ModelsResponse | null,
): Record<string, ModelInfo[]> {
    if (!data) return {};
    const buckets: Record<string, ModelInfo[]> = { vllm: [], onnx: [], ollama: [], other: [] };
    const add = (model: ModelInfo, providerHint?: string) => {
        const provider = normalizeProvider(model.provider ?? providerHint ?? model.source);
        const key = ["vllm", "onnx", "ollama"].includes(provider) ? provider : "other";
        if (model.installed === false) return;
        const identity = (entry: ModelInfo) => `${normalizeProvider(entry.provider ?? provider)}:${entry.name}:${entry.path ?? ""}:${entry.revision ?? ""}`;
        if (!buckets[key].some((entry) => identity(entry) === identity(model))) buckets[key].push(model);
    };
    Object.entries(data.providers ?? {}).forEach(([provider, list]) => {
        if (Array.isArray(list)) list.forEach((model) => add(model, provider));
    });
    (Array.isArray(data.models) ? data.models : []).forEach((model) => add(model));

    Object.values(buckets).forEach((list) => {
        list.sort((a, b) => Number(b.loaded === true) - Number(a.loaded === true) || Number(b.selected === true) - Number(a.selected === true) || a.name.localeCompare(b.name));
    });
    return buckets;
}

export function resolveModelsForServer(input: {
    selectedServer: string | null;
    runtimeModels: LlmRuntimeModelOption[];
    installedBuckets: Record<string, ModelInfo[]>;
    installedModels: ModelInfo[];
    selectedModel?: string | null;
}) {
    const { selectedServer, runtimeModels, installedBuckets } = input;
    const installedModels = input.installedModels.filter((model) => model.chat_compatible !== false && model.activation_supported !== false);
    if (!selectedServer) return preferChatModelAliases(installedModels, input.selectedModel);
    if (runtimeModels.length > 0) {
        return preferChatModelAliases(runtimeModels, input.selectedModel).map((model) => ({
            name: model.name,
            display_name: model.display_name,
            provider: model.provider,
            source: model.source_type,
        }));
    }
    const targetProvider = normalizeProvider(selectedServer);
    if (!targetProvider) return preferChatModelAliases(installedModels, input.selectedModel);
    return preferChatModelAliases((installedBuckets[targetProvider] ?? []).filter((model) => model.chat_compatible !== false && model.activation_supported !== false), input.selectedModel);
}

export function useRuntime() {
    const { pushToast } = useToast();
    const { t } = useLanguage();
    const [installedCollapsed, setInstalledCollapsed] = useState(false);
    const [operationsCollapsed, setOperationsCollapsed] = useState(false);
    const [pendingActions, setPendingActions] = useState<Record<string, boolean>>({});

    const modelResources = useModelResources();
    const [resourceRelease, setResourceRelease] = useState<ModelResourcesResult | null>(null);
    const [resourceReleaseError, setResourceReleaseError] = useState<string | null>(null);
    const [resourceReleaseRows, setResourceReleaseRows] = useState<ModelResourcesResult["runtimes"]>([]);
    const [releasingResources, setReleasingResources] = useState(false);
    const installed = useModels(15000);
    const operations = useModelOperations(10, 0);
    const runtimeOptions = useLlmRuntimeOptions();
    const activeServer = useActiveLlmServer();
    const runtimeSwitchGate = activeServer.data?.runtime_switch_gate;
    const lastRuntimeSwitch = activeServer.data?.last_runtime_switch;
    const runtimeSwitchInProgress = runtimeSwitchGate?.in_progress === true;

    const activeRuntime = installed.data?.active;
    const { selectedServer, selectedModel, setSelectedServer, setSelectedModel } =
        useRuntimeFormSelection(activeServer.data ?? runtimeOptions.data?.active);
    const runtimeState = useMemo(
        () =>
            buildRuntimeStateViewFromActiveServer(activeServer.data ?? null, {
                runtimeId: selectedServer ?? "",
                modelName: selectedModel ?? "",
            }),
        [activeServer.data, selectedModel, selectedServer],
    );

    const setPending = useCallback((key: string, value: boolean) => {
        setPendingActions((prev) => ({ ...prev, [key]: value }));
    }, []);

    const llmServers = useMemo(
        () =>
            (runtimeOptions.data?.runtimes ?? []).map((runtime) => ({
                name: canonicalRuntimeId(runtime.runtime_id),
                provider: canonicalRuntimeId(runtime.runtime_id),
                status: runtime.status,
            })),
        [runtimeOptions.data?.runtimes],
    );

    const installedBuckets = useMemo(() => buildInstalledBuckets(installed.data), [installed.data]);
    const installedModels = useMemo(() => Object.values(installedBuckets).flat(), [installedBuckets]);

    const runtimeModelsForServer = useMemo(() => {
        if (!selectedServer) return [];
        const runtime = (runtimeOptions.data?.runtimes ?? []).find(
            (item) => canonicalRuntimeId(item.runtime_id) === selectedServer,
        );
        return (runtime?.models ?? []).filter((model) => model.chat_compatible !== false);
    }, [runtimeOptions.data?.runtimes, selectedServer]);

    const availableModelsForServer = useMemo(
        () =>
            resolveModelsForServer({
                selectedServer,
                runtimeModels: runtimeModelsForServer,
                installedBuckets,
                installedModels,
                selectedModel,
            }),
        [installedBuckets, installedModels, runtimeModelsForServer, selectedServer, selectedModel],
    );

    const serverOptions = useMemo(() => {
        const options = llmServers.map(server => ({ value: server.name, label: server.name }));
        if (selectedServer && !options.some(option => option.value === selectedServer)) {
            options.push({ value: selectedServer, label: selectedServer });
        }
        return options;
    }, [llmServers, selectedServer]);

    const modelOptions = useMemo(() => {
        const options = availableModelsForServer.map(model => ({
            value: model.name, label: chatModelLabel(model.name, model.display_name, model.provider),
        }));
        if (selectedModel && !options.some(option => option.value === selectedModel)) {
            options.push({ value: selectedModel, label: chatModelLabel(selectedModel) });
        }
        return options;
    }, [availableModelsForServer, selectedModel]);

    const activateRuntimeSelection = useCallback(
        async (server: string, model: string | null): Promise<ActiveLlmServerResponse | void> => {
            if (!server) return;
            const canonicalServer = canonicalRuntimeId(server);
            const targetServer = canonicalServer || server;
            const resolvedModel = model?.trim();
            if (!resolvedModel || !isSelectableChatModel({name:resolvedModel,runtime_id:targetServer})) {
                throw new Error(t("models.status.chooseGemmaVariant"));
            }
            try {
                return isCloudRuntime(targetServer)
                    ? await setActiveLlmRuntime(targetServer, resolvedModel)
                    : await setActiveLlmServer(targetServer, resolvedModel);
            } finally {
                await Promise.allSettled([
                    activeServer.refresh(),
                    installed.refresh(),
                    runtimeOptions.refresh(),
                ]);
            }
        },
        [activeServer, t, installed, runtimeOptions],
    );

    const handleReleaseAllModels = useCallback(async (scope: "all" | "llm" = "all") => {
        if (releasingResources) return;
        setReleasingResources(true);
        setResourceRelease(null);
        setResourceReleaseRows([]);
        setResourceReleaseError(null);
        try {
            const result = await releaseAllModelResources(scope);
            if (!result.released) throw new Error("model_resources_release_unconfirmed");
            setResourceRelease(result);
            setResourceReleaseRows(result.runtimes);
        } catch (error) {
            const payload = error instanceof ApiError ? error.data as { detail?: { code?: string; runtimes?: ModelResourcesResult["runtimes"] } } : null;
            const code = payload?.detail?.code;
            if (Array.isArray(payload?.detail?.runtimes)) setResourceReleaseRows(payload.detail.runtimes);
            const busy = code === "runtime_busy" || code === "model_resources_releasing" || code === "runtime_switch_in_progress" || code === "runtime_release_work_not_drained" || code === "model_resources_work_not_drained";
            setResourceReleaseError(t(busy ? "models.resources.busy" : "models.resources.failed"));
        } finally {
            await Promise.allSettled([activeServer.refresh(), installed.refresh(), runtimeOptions.refresh(), modelResources.refresh()]);
            setReleasingResources(false);
        }
    }, [releasingResources, activeServer, installed, runtimeOptions, modelResources, t]);

    const handleActivateRuntimeModel = useCallback(async (server: string, model: string) => {
        const key = `activate:${server}:${model}`;
        try {
            setPending(key, true);
            const response = await activateRuntimeSelection(server, model);
            pushToast(
                t("models.toasts.activateSuccess", {
                name: response?.active_model ?? model,
            }),
            "success",
        );
    } catch (error) {
            pushToast(runtimeControlErrorHint(error, t) ?? resolveRuntimeActivationErrorMessage(error, t("models.toasts.activateError")), "error");
        } finally {
            setPending(key, false);
        }
    }, [activateRuntimeSelection, pushToast, setPending, t]);

    const handleActivateRuntimeSelection = useCallback(() => {
        if (!selectedServer || !selectedModel) return;
        handleActivateRuntimeModel(selectedServer, selectedModel).catch(() => {
            // Error toast is emitted inside handleActivateRuntimeModel.
        });
    }, [handleActivateRuntimeModel, selectedModel, selectedServer]);

    const handleActivate = async (model: ModelInfo) => {
        const runtime = getRuntimeForProvider(model.provider ?? model.source ?? undefined);
        await handleActivateRuntimeModel(runtime, model.name);
    };

    const handleRemove = async (model: ModelInfo) => {
        const key = `remove:${model.name}`;
        try {
            setPending(key, true);
            await removeRegistryModel(model.name);
            pushToast(t("models.toasts.removeStart", { name: model.name }), "warning");
            await Promise.all([installed.refresh(), operations.refresh()]);
        } catch {
            pushToast(t("models.toasts.removeError"), "error");
        } finally {
            setPending(key, false);
        }
    };

    return {
        modelResources, resourceRelease, resourceReleaseRows, resourceReleaseError, releasingResources, handleReleaseAllModels,
        handleRecoverLlm: () => handleReleaseAllModels("llm"),
        installedCollapsed,
        setInstalledCollapsed,
        operationsCollapsed,
        setOperationsCollapsed,
        installed,
        operations,
        llmServers: { ...runtimeOptions, data: llmServers },
        activeServer,
        runtimeSwitchGate,
        lastRuntimeSwitch,
        runtimeSwitchInProgress,
        runtimeState,
        activeRuntime,
        selectedServer,
        setSelectedServer,
        selectedModel,
        setSelectedModel,
        serverOptions,
        modelOptions,
        installedBuckets,
        installedModels,
        availableModelsForServer,
        handleActivate,
        handleActivateRuntimeSelection,
        handleActivateRuntimeModel,
        activateRuntimeSelection,
        handleRemove,
        pendingActions,
    };
}
