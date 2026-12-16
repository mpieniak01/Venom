"use client";

import { useEffect, useImperativeHandle, useMemo, useRef, useState, type ReactNode, type Ref } from "react";
import { RotateCcw, ScanFace, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useTranslation } from "@/lib/i18n";
import type { AvatarEffectSource } from "@/lib/avatar/effect-presets";
import type { AvatarModelSource } from "./avatar-model";
import type { AvatarDisplay, AvatarFaceSupport } from "./avatar-state";
import type { mountAvatarScene } from "./avatar-scene";

type Scene = ReturnType<typeof mountAvatarScene>;
export type AvatarStageHandle = Pick<Scene, "getView" | "resetCamera">;
type ModelRequest = { source: AvatarModelSource | null };
type ModelStatus = { request: ModelRequest; error: boolean };

const backgrounds = {
  crystal: "radial-gradient(ellipse at 77% 3%, #406072, #102634 39%, #040c15 79%)",
  eclipse: "radial-gradient(ellipse at 15% 0%, #496477, #1d2735 23%, transparent 58%), linear-gradient(115deg, #0b1019, #100508 78%)",
  cyber: "radial-gradient(ellipse 20% 4% at 8% 23%, #8cf7ff, #328dba55 46%, transparent), radial-gradient(ellipse at 68% 46%, #15435c, transparent 58%), radial-gradient(ellipse at 32% 67%, #321e22, #060c14 58%)",
  lattice: "radial-gradient(ellipse at 58% 56%, #0b1331, #020310 48%, #010208 78%)",
  nova: "radial-gradient(ellipse at 50% 75%, #061124 41%, transparent 77%), linear-gradient(#060a13, #255772 56%, #061228)",
  hologram: "radial-gradient(ellipse at 50% 62%, #101b31, #050710 62%, #020308)",
};

function avatarStageStatus(t: ReturnType<typeof useTranslation>, webglFailed: boolean, loading: boolean, modelError: boolean) {
  if (webglFailed) return t("avatar.webglError");
  if (loading) return t("avatar.loadingModel");
  if (modelError) return t("avatar.modelError");
  return "";
}

export function AvatarStage({ ref, source, display, modelName, effectsVisible, onToggleEffects, onResetView, headerActions, onSourcePicked, onFaceSupport, compact = false }: Readonly<{
  ref?: Ref<AvatarStageHandle | null>;
  source: AvatarModelSource | null;
  display: AvatarDisplay;
  modelName?: string;
  effectsVisible: boolean;
  headerActions?: ReactNode;
  onResetView?: () => void;
  onToggleEffects?: () => void;
  compact?: boolean;
  onSourcePicked?: (source: AvatarEffectSource) => void;
  onFaceSupport?: (source: AvatarModelSource, support: AvatarFaceSupport) => void;
}>) {
  const t = useTranslation();
  const container = useRef<HTMLDivElement>(null);
  const liveDisplay = useRef(display);
  const liveSourcePicked = useRef(onSourcePicked);
  const request = useMemo(() => ({ source }), [source]);
  const [scene, setScene] = useState<Scene | null>(null);
  const [status, setStatus] = useState<ModelStatus | null>(null);
  const [webglFailed, setWebglFailed] = useState(false);

  useEffect(() => {
    liveDisplay.current = display;
    liveSourcePicked.current = onSourcePicked;
  }, [display, onSourcePicked]);

  useEffect(() => {
    const element = container.current;
    if (!element) return;
    let active = true;
    let mounted: Scene | undefined;
    void import("./avatar-scene").then(({ mountAvatarScene: mount }) => {
      if (!active) return;
      mounted = mount(element, () => liveDisplay.current, setWebglFailed,
        (point) => liveSourcePicked.current?.(point), compact);
      setScene(mounted);
    }).catch(() => {
      if (active) setWebglFailed(true);
    });
    return () => {
      active = false;
      mounted?.dispose();
    };
  }, [compact]);

  useEffect(() => {
    if (!scene) return;
    const controller = new AbortController();
    const { signal } = controller;
    void scene.replaceModel(request.source, signal).then((support) => {
      if (signal.aborted) return;
      setStatus({ request, error: false });
      if (request.source && support) onFaceSupport?.(request.source, support);
    }).catch(() => {
      if (signal.aborted) return;
      setStatus({ request, error: true });
      if (request.source) onFaceSupport?.(request.source, { iris: false, lips: false });
    });
    return () => controller.abort();
  }, [scene, request, onFaceSupport]);

  const loading = source !== null && (!scene || status?.request !== request);
  const modelError = status?.request === request && status.error;
  useImperativeHandle<AvatarStageHandle | null, AvatarStageHandle | null>(ref, () => loading || modelError || webglFailed ? null : scene,
    [scene, loading, modelError, webglFailed]);
  const statusMessage = avatarStageStatus(t, webglFailed, loading, modelError);
  const label = modelName ?? (source && typeof source !== "string" ? source.name : t("avatar.defaultModel"));

  return (
    <figure data-testid="avatar-stage" aria-label={t("avatar.preview")} aria-busy={loading && !webglFailed}
      className={compact ? "relative min-w-0 font-sans" : "glass-panel min-w-0 font-sans"}>
      {!compact && <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[color:var(--ui-border)] px-4 py-3">
        <div className="min-w-0">
          <h2 className="heading-h3 leading-tight">{t("avatar.preview")}</h2>
          {source !== null && (
            <p className="mt-1 flex min-w-0 items-center gap-2 text-sm text-theme-muted">
              <ScanFace className="size-4 shrink-0 text-[color:var(--primary)]" aria-hidden="true" />
              <span className="truncate">{label}</span>
            </p>
          )}
        </div>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <Button size="sm" variant="secondary" role="switch" aria-checked={effectsVisible}
            aria-label={t("avatar.visualEffects")} title={t("avatar.visualEffects")}
            className="font-sans max-sm:size-9 max-sm:p-0 max-sm:aria-checked:text-[color:var(--primary)]" onClick={onToggleEffects}>
            <Sparkles className="size-4 shrink-0" aria-hidden="true" />
            <span className="max-sm:hidden">{t("avatar.visualEffects")}</span>
            <span aria-hidden="true" className={effectsVisible ? "max-sm:hidden text-[color:var(--primary)]" : "max-sm:hidden text-[color:var(--text-secondary)]"}>
              {t(effectsVisible ? "avatar.visualEffectsOn" : "avatar.visualEffectsOff")}
            </span>
          </Button>
          <Button size="sm" variant="ghost" icon className="size-9 shrink-0 p-0"
            title={t("avatar.resetView")} aria-label={t("avatar.resetView")}
            onClick={() => { onResetView?.(); scene?.resetCamera(); }} disabled={!scene || webglFailed || source === null}>
            <RotateCcw className="size-4 shrink-0" aria-hidden="true" />
          </Button>
          {headerActions}
        </div>
      </header>}
      <div
        ref={container}
        style={display.material === "neural" && display.effectMode !== "overlay" && display.effectMode !== "off" && display.surface ? { background: backgrounds[display.surface] } : undefined}
        className={`relative ${compact ? "h-[min(42dvh,15rem)] max-sm:h-[min(34dvh,12rem)]" : "h-[clamp(23rem,64vh,42rem)]"} bg-[radial-gradient(ellipse_at_50%_46%,#24434a_0%,#132930_32%,#0a161e_67%,#09131a_100%)]`}
      />
      {statusMessage && (
        <output className="pointer-events-none absolute inset-x-6 top-1/2 mx-auto w-fit max-w-[85%] -translate-y-1/2 rounded-xl border border-white/10 bg-[#081219]/95 p-3 text-center text-sm text-slate-100">
          {statusMessage}
        </output>
      )}
      <figcaption className={`pointer-events-none absolute inset-x-0 bottom-0 flex flex-wrap items-center justify-between gap-2 bg-gradient-to-t from-[#081219] to-transparent text-slate-300 ${compact ? "px-3 py-2 text-xs" : "p-4 pt-12 text-sm sm:p-5"}`}>
        <span className="flex items-center gap-2 font-medium" aria-live="polite">
          <span className="size-2 rounded-full bg-current" style={{ color: display.state === "OFFLINE" ? "#94a3b8" : "#71e5d7" }} />
          {t(`avatar.states.${display.state}`)}
        </span>
        {!compact && t(display.sourcePicking ? "avatar.effectSourceHint" : "avatar.dragHint")}
      </figcaption>
    </figure>
  );
}
