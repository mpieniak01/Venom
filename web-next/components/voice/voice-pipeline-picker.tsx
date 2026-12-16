"use client";

import { Button } from "@/components/ui/button";
import { CheckCircle2, ChevronDown, Circle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { setActiveLlmServer } from "@/hooks/use-api";
import { apiFetch } from "@/lib/api-client";
import { isNativeVoiceGenerationMode, type NativeVoiceGenerationMode } from "@/lib/chat-audio";
import { useLanguage } from "@/lib/i18n";

type VoicePipelines = {
  active_model: string | null;
  gemma_models: string[];
  omni_model: string | null;
  native_dialogue_modes?: NativeVoiceGenerationMode[];
};

const lastGemmaKey = "venom:voice:last-gemma";
const gemmaFallback = "gemma4:e4b";

/** Prefer the active Gemma, then the last installed choice remembered by this browser. */
function chooseGemma(options: VoicePipelines): string | undefined {
  if (options.active_model && options.gemma_models.includes(options.active_model)) {
    return options.active_model;
  }
  let previous: string | null = null;
  try { previous = window.localStorage.getItem(lastGemmaKey); } catch { /* Optional preference. */ }
  if (previous && options.gemma_models.includes(previous)) return previous;
  return options.gemma_models.find(model => model === gemmaFallback) ?? options.gemma_models[0];
}

function getNativeModes(options: VoicePipelines | null, enabled: boolean): NativeVoiceGenerationMode[] {
  if (!enabled || !options?.active_model || options.active_model !== options.omni_model) return [];
  const modes = options.native_dialogue_modes;
  return Array.isArray(modes) ? modes.filter(isNativeVoiceGenerationMode) : [];
}

/** Offer only installed voice pipelines from the capability catalog for the current surface. */
export function VoicePipelinePicker({
  surface, disabled, onApplied, onSwitching, refreshKey,
  generationMode = null, onGenerationModeChange, nativeDialogueEnabled = true,
}: Readonly<{
  surface: "chat2" | "voice";
  disabled?: boolean;
  onApplied?: (model: string) => void;
  onSwitching?: (pending: boolean) => void;
  refreshKey?: string | number | null;
  generationMode?: NativeVoiceGenerationMode | null;
  onGenerationModeChange?: (mode: NativeVoiceGenerationMode | null) => void;
  nativeDialogueEnabled?: boolean;
}>) {
  const { t, language } = useLanguage();
  const [options, setOptions] = useState<VoicePipelines | null>(null);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const busy = useRef(false);
  useEffect(() => {
    const controller = new AbortController();
    void apiFetch<VoicePipelines>("/api/v1/chat/audio/pipelines?" + new URLSearchParams({ surface, language }), {
      signal: controller.signal,
    }).then(result => {
      if (!controller.signal.aborted) setOptions(result);
    }).catch(() => {
      if (!controller.signal.aborted) setOptions(null);
    });
    return () => controller.abort();
  }, [surface, language, refreshKey, reload]);

  const gemma = options ? chooseGemma(options) : undefined;
  const omni = options?.omni_model;
  const active = options?.active_model;
  const nativeModes = getNativeModes(options, nativeDialogueEnabled);
  const unavailable = generationMode !== null && !nativeModes.includes(generationMode);

  /** Serialize switches and keep the previous Gemma available when returning from Omni. */
  const apply = async (model: string | undefined | null) => {
    if (!model || model === active || disabled || busy.current) return;
    busy.current = true;
    setPending(true);
    onSwitching?.(true);
    setFailed(false);
    try {
      const result = await setActiveLlmServer("ollama", model);
      if (result.active_server !== "ollama" || result.active_model !== model) {
        setFailed(true);
        return;
      }
      const lastGemma = model === omni ? gemma : model;
      if (lastGemma) {
        try { window.localStorage.setItem(lastGemmaKey, lastGemma); } catch { /* Optional preference. */ }
      }
      setOptions(current => current && { ...current, active_model: model, native_dialogue_modes: [] });
      onGenerationModeChange?.(null);
      onApplied?.(model);
    } catch {
      setFailed(true);
    } finally {
      busy.current = false;
      setPending(false);
      onSwitching?.(false);
      setReload(current => current + 1);
    }
  };
  const voice = surface === "voice";
  const hasAlternativePipeline = [gemma, omni].some(model => Boolean(model) && model !== active);
  // Keep the Studio recording panel short when the current model is the only choice.
  if (!voice && !failed && !pending && !generationMode && !nativeModes.length
    && !hasAlternativePipeline) {
    return active ? <p className="break-all">{t("chat2.voiceActiveModel", { model: active })}</p> : null;
  }
  return <fieldset disabled={disabled || pending} className={voice ? "min-w-0 space-y-3 rounded-3xl box-muted p-4" : "space-y-2"} aria-busy={pending}>
    <legend className={voice ? "sr-only" : "font-medium"}>{t("chat2.voicePipeline")}</legend>
    {voice && <p className="eyebrow" aria-hidden>{t("chat2.voicePipeline")}</p>}
    <div className={voice ? "grid gap-2 sm:grid-cols-2" : "flex flex-wrap gap-2"}>
      {([["chat2.voiceGemma", gemma], ["chat2.voiceOmni", omni]] as const).map(([key, model]) => {
        const selected = model != null && model === active;
        const Icon = selected ? CheckCircle2 : Circle;
        const props = {
          disabled: !model || selected,
          "aria-pressed": selected,
          title: model ?? undefined,
          onClick: () => void apply(model),
        };
        return voice ? (
          <Button key={key} type="button" variant={selected ? "primary" : "outline"} {...props}
            className="justify-start rounded-2xl px-3 py-3 text-left text-sm font-semibold leading-snug aria-pressed:disabled:cursor-default aria-pressed:disabled:opacity-100">
            <Icon className="size-4 shrink-0" aria-hidden />
            <span className="min-w-0 [overflow-wrap:anywhere]">{t(key)}</span>
          </Button>
        ) : (
          <button key={key} type="button" className="console-action rounded-lg border px-3 py-1 text-sm disabled:opacity-50" {...props}>{t(key)}</button>
        );
      })}
    </div>
    <p className={voice ? "text-sm leading-snug text-muted" : "text-xs opacity-75"}>{t(omni ? "chat2.voicePipelineHint" : "chat2.voiceOmniUnavailable")}</p>
    {active && <p className={voice ? "break-all text-xs text-theme-secondary" : "text-xs opacity-75"}>{t("chat2.voiceActiveModel", { model: active })}</p>}
    {onGenerationModeChange && (nativeModes.length > 0 || generationMode) && (
      <label className="flex flex-col gap-1 text-sm">
        {t("voice.nativeDialogue.mode")}
        <span className="relative min-w-0">
          <select className={voice
            ? "h-10 w-full cursor-pointer appearance-none rounded-xl border border-theme bg-theme-overlay-strong pl-3 pr-9 text-sm text-theme-primary focus-visible:ring-2 disabled:cursor-not-allowed disabled:opacity-60"
            : "studio-select rounded-lg border px-2 py-1 w-full"} value={generationMode ?? ""}
            onChange={event => {
              const mode = event.currentTarget.value;
              if (!mode) onGenerationModeChange(null);
              else if (isNativeVoiceGenerationMode(mode) && nativeModes.includes(mode)) onGenerationModeChange(mode);
            }}>
            <option value="">{t("voice.nativeDialogue.cascade")}</option>
            {nativeModes.map(mode => <option key={mode} value={mode}>{t("voice.nativeDialogue." + mode)}</option>)}
            {unavailable && <option value={generationMode} disabled>{t("voice.nativeDialogue." + generationMode)}</option>}
          </select>
          {voice && <ChevronDown className="pointer-events-none absolute right-3 top-1/2 size-4 -translate-y-1/2" aria-hidden />}
        </span>
      </label>
    )}
    {unavailable && <p role="alert" className="text-xs">{t("voice.nativeDialogue.unavailable")}</p>}
    {failed && <p role="alert" className="text-xs">{t("chat2.voicePipelineError")}</p>}
  </fieldset>;
}
