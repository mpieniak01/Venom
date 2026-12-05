"use client";

import { isSelectableChatModel } from "@/lib/chat-model-options";
import { normalizeRuntimeId } from "@/lib/cockpit-runtime-selection";
import { runtimeControlErrorHint } from "@/lib/runtime-control-error";

export function useCockpitModelActivation(input: {
  selectedLlmServer: string;
  selectedLlmModel: string;
  activeServer: string;
  setSelectedLlmModel: (model: string) => void;
  setActiveLlmRuntimeFn: (provider: string, model: string) => Promise<unknown>;
  setActiveLlmServerFn: (provider: string, model?: string) => Promise<unknown>;
  refreshActiveServer: () => void | Promise<void>;
  pushToast: (message: string, type?: "success" | "error" | "warning") => void;
  t: (key: string, replacements?: Record<string, string | number>) => string;
}) {
  const {
    selectedLlmServer,
    selectedLlmModel,
    activeServer,
    setSelectedLlmModel,
    setActiveLlmRuntimeFn,
    setActiveLlmServerFn,
    refreshActiveServer,
    pushToast,
    t,
  } = input;

  const handleActivateModel = async (model: string): Promise<boolean> => {
    const previousModel = selectedLlmModel || "";
    const provider = selectedLlmServer || activeServer;
    if (!isSelectableChatModel({name:model,runtime_id:normalizeRuntimeId(provider)})) {
      pushToast(t("models.status.chooseGemmaVariant"), "warning");
      return false;
    }
    setSelectedLlmModel(model);

    if (!provider) {
      pushToast(t("cockpit.modelActivation.providerMissing"), "warning");
      setSelectedLlmModel(previousModel);
      return false;
    }

    try {
      if (provider === "openai" || provider === "google" || provider === "openrouter") {
        await setActiveLlmRuntimeFn(provider, model);
      } else {
        // Local runtimes must switch runtime+model atomically to avoid stale model 404.
        await setActiveLlmServerFn(provider, model);
      }

    } catch (err) {
      const message =
        runtimeControlErrorHint(err, t) ?? (err instanceof Error ? err.message : t("cockpit.modelActivation.unknownError"));
      pushToast(t("cockpit.modelActivation.failed", { message }), "error");
      setSelectedLlmModel(previousModel);
      return false;
    }

    pushToast(t("cockpit.modelActivation.activated", { model }), "success");
    await Promise.resolve().then(refreshActiveServer).catch((error) => {
      console.error("Failed to refresh active runtime:", error);
    });
    return true;
  };

  return { handleActivateModel };
}
