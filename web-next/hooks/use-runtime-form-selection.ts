import { useCallback, useState } from "react";
import { canonicalRuntimeId } from "@/lib/runtime-id";
import type { ActiveRuntimeInfo } from "@/lib/cockpit-runtime-selection";

type Selection = { server: string; model: string };
type Draft = Selection & { activeKey: string };

export function useRuntimeFormSelection(active: ActiveRuntimeInfo | null | undefined) {
  const server = canonicalRuntimeId(active?.active_server || active?.runtime_id);
  const model = active?.active_model?.trim() || "";
  const activeKey = JSON.stringify([server, model]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const selection = draft?.activeKey === activeKey ? draft : { server, model };

  if (draft && draft.activeKey !== activeKey) {
    setDraft(null);
  }

  const setSelectedServer = useCallback((value: string | null) => {
    const target = canonicalRuntimeId(value) || server;
    setDraft(current => {
      const previous = current?.activeKey === activeKey ? current : { server, model };
      if (target === previous.server) return current;
      if (target === server) return null;
      return { activeKey, server: target, model: "" };
    });
  }, [activeKey, server, model]);

  const setSelectedModel = useCallback((value: string | null) => {
    setDraft(current => {
      const previous = current?.activeKey === activeKey ? current : { server, model };
      const targetModel = value?.trim() || (previous.server === server ? model : "");
      if (previous.server === server && targetModel === model) return null;
      return { activeKey, server: previous.server, model: targetModel };
    });
  }, [activeKey, server, model]);

  return { selectedServer: selection.server, selectedModel: selection.model,
    setSelectedServer, setSelectedModel };
}
