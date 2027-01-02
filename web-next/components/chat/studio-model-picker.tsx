"use client";
import { chatModelLabel, isSelectableChatModel } from "@/lib/chat-model-options";
import { canonicalRuntimeId } from "@/lib/runtime-id";
import { useLanguage } from "@/lib/i18n";
import { useOpenRouterCatalog, OpenRouterModelStatus } from "@/components/cockpit/openrouter-model-status";
import type { UnifiedModelCatalogResponse, RuntimeCatalogModelInfo } from "@/lib/models-api";
import type { ConversationInteraction } from "./use-conversation-controller";
function selectedCatalogEntry(models: RuntimeCatalogModelInfo[], selected: string) {
  const exact = models.find(item => item.name === selected);
  if (exact) return exact;
  const aliases = models.filter(item => item.aliases?.includes(selected));
  return aliases.length === 1 ? aliases[0] : undefined;
}

export function resolveStudioModelSelection(
  catalog: UnifiedModelCatalogResponse | null,
  server: string,
  model: string,
  activeServer: string | null | undefined,
  activeModel: string | null | undefined,
): string {
  const runtime = catalog?.runtimes.find(item => item.runtime_id === server);
  const observedServer = canonicalRuntimeId(activeServer || catalog?.active?.active_server);
  if (model === activeModel && server === observedServer) return model;
  if (runtime?.source_type === "local-runtime" && !selectedCatalogEntry(runtime.models ?? [], model)) return "";
  return model;
}

export function StudioModelPicker({ catalog, interaction, session, activeModel, activeServer, selectedModel, onApply, busy, compact = false }: Readonly<{
  catalog: UnifiedModelCatalogResponse | null; interaction: ConversationInteraction; session: string;
  selectedModel?: string;
  activeServer?: string | null;
  activeModel: string | null | undefined; onApply: (model: string) => Promise<boolean>; busy: boolean; compact?: boolean;
}>) {
  const { t } = useLanguage();
  const { state, setters } = interaction;
  const model = selectedModel ?? state.selectedLlmModel;
  const runtime = catalog?.runtimes.find(item => item.runtime_id === state.selectedLlmServer);
  const runtimeModels = runtime?.models ?? [];
  const models = runtimeModels.filter(item => item.chat_compatible !== false && item.model_kind !== "adapter_artifact" && !item.is_adapter_artifact && isSelectableChatModel(item));
  const selectedEntry = selectedCatalogEntry(runtimeModels, model);
  const selectedSelectable = selectedEntry !== undefined && models.includes(selectedEntry);
  const missingLocalSelection = runtime?.source_type === "local-runtime" && !selectedEntry;
  const observedServer = canonicalRuntimeId(activeServer || catalog?.active?.active_server);
  const selectionValue = resolveStudioModelSelection(catalog, state.selectedLlmServer, model, activeServer, activeModel);
  const activeRuntime = catalog?.runtimes.find(item => canonicalRuntimeId(item.runtime_id) === observedServer) ?? runtime;
  const activeOption = selectedCatalogEntry(activeRuntime?.models ?? [], activeModel ?? "");
  const remote = ["openrouter", "vast_ollama"].includes(state.selectedLlmServer);
  const openrouter = useOpenRouterCatalog(state.selectedLlmServer === "openrouter");
  let sourceLabel = "chat2.unknown";
  if (runtime) {
    sourceLabel = runtime.source_type === "local-runtime" ? "chat2.local" : "chat2.remote";
  }
  const enginePicker = <label>{t("chat2.engine")}<select aria-label={t("chat2.engine")} value={state.selectedLlmServer} disabled={busy}
        onChange={event => setters.setSelectedLlmServer(event.target.value)}>
        {!runtime && <option value={state.selectedLlmServer}>{state.selectedLlmServer || t("chat2.unknown")}</option>}
        {catalog?.runtimes.map(item => <option key={item.runtime_id} value={item.runtime_id} disabled={!item.configured}>{item.label || item.display_name || item.runtime_id}</option>)}
      </select></label>;
  const modelPicker = <label className="studio-model-select">{t("chat2.model")}<select aria-label={t("chat2.model")} value={selectionValue} disabled={busy}
        onChange={event => setters.setSelectedLlmModel(event.target.value)}>
        {!models.some(item => item.name === selectionValue) && <option value={selectionValue} disabled={!selectedSelectable}>{missingLocalSelection && !selectionValue
          ? t("cockpit.models.chooseModel")
          : chatModelLabel(selectedEntry?.name || selectionValue, selectedEntry?.display_name, selectedEntry?.provider || state.selectedLlmServer, t("models.status.unresolvedVariant")) || t("chat2.unknown")}</option>}
        {models.map(item => <option key={item.id} value={item.name || item.id}>{chatModelLabel(item.name || item.id, item.display_name, item.provider, t("models.status.unresolvedVariant"))}</option>)}
      </select></label>;
  const applyModel = <button type="button" className="studio-button" disabled={busy || !selectedSelectable}
        onClick={() => { if (selectedSelectable && selectedEntry) void onApply(selectedEntry.name); }}>{t("chat2.apply")}</button>;
  const modePicker = <label>{t("chat2.mode")}<select aria-label={t("chat2.mode")} value={state.chatMode} disabled={busy}
        onChange={event => setters.setChatMode(event.target.value as "direct" | "normal" | "complex")}>
        <option value="direct">{t("chat2.direct")}</option>
        <option value="normal" disabled={remote}>{t("chat2.normal")}</option>
        <option value="complex" disabled={remote}>{t("chat2.complex")}</option>
      </select></label>;

  return <section className="studio-models" aria-label={t("chat2.engine")}>
    <div className="studio-model-line">
      {compact
        ? <>{modePicker}{modelPicker}{applyModel}<details className="studio-mobile-engine">
          <summary>{t("chat2.engine")}</summary>
          {enginePicker}
        </details></>
        : <>{enginePicker}{modelPicker}{applyModel}{modePicker}</>}
    </div>
    <div className="studio-model-info">
      <span className="studio-dot" /> <span>{t(sourceLabel)}</span>
      <span>{t("chat2.activeModel")}: {chatModelLabel(activeModel || "", activeOption?.display_name, activeOption?.provider || activeRuntime?.runtime_id, t("models.status.unresolvedVariant")) || t("chat2.unknown")}</span>
      <details><summary>{t("chat2.costs")}</summary><div className="studio-detail-card">
        {state.selectedLlmServer === "openrouter" ? <OpenRouterModelStatus selection={openrouter} model={model} session={session} /> : <p>{t("chat2.noPrice")}</p>}
      </div></details>
    </div>
  </section>;
}
