"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { RotateCcw, ScanFace } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useTranslation } from "@/lib/i18n";
import type { AvatarEffectSource } from "@/lib/avatar/effect-presets";
import type { AvatarModelSource } from "./avatar-model";
import type { AvatarDisplay, AvatarFaceSupport } from "./avatar-state";
import type { mountAvatarScene } from "./avatar-scene";

type Scene = ReturnType<typeof mountAvatarScene>;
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

export function AvatarStage({ source, display, modelName, onSourcePicked, onFaceSupport }: Readonly<{
  source: AvatarModelSource | null;
  display: AvatarDisplay;
  modelName?: string;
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
      mounted = mount(element, () => liveDisplay.current, setWebglFailed, (point) => liveSourcePicked.current?.(point));
      setScene(mounted);
    }).catch(() => {
      if (active) setWebglFailed(true);
    });
    return () => {
      active = false;
      mounted?.dispose();
    };
  }, []);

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
  let statusMessage = "";
  if (webglFailed) statusMessage = t("avatar.webglError");
  else if (loading) statusMessage = t("avatar.loadingModel");
  else if (modelError) statusMessage = t("avatar.modelError");
  const label = modelName ?? (source && typeof source !== "string" ? source.name : t("avatar.defaultModel"));

  return (
    <figure data-testid="avatar-stage" aria-label={t("avatar.preview")} aria-busy={loading && !webglFailed}
      className="relative min-w-0 overflow-hidden rounded-3xl border border-[#2a424a] bg-[#09161d] text-slate-100">
      <div
        ref={container}
        style={display.material === "neural" && display.surface ? { background: backgrounds[display.surface] } : undefined}
        className="relative h-[clamp(23rem,64vh,42rem)] bg-[radial-gradient(ellipse_at_50%_46%,#24434a_0%,#132930_32%,#0a161e_67%,#09131a_100%)]"
      />
      <div className="pointer-events-none absolute inset-x-0 top-0 flex items-start justify-between gap-3 p-4 sm:p-5">
        {source !== null && (
          <div className="flex min-w-0 items-center gap-2 rounded-xl border border-white/10 bg-[#081219]/85 px-3 py-2 text-sm text-slate-200">
            <ScanFace className="size-4 shrink-0 text-teal-300" aria-hidden="true" />
            <span className="truncate">{label}</span>
          </div>
        )}
        <Button
          variant="secondary"
          size="sm"
          className="pointer-events-auto ml-auto shrink-0 border-white/15 bg-[#081219] text-slate-100 hover:bg-[#26434b]"
          onClick={() => scene?.resetCamera()}
          disabled={!scene || webglFailed || source === null}
        >
          <RotateCcw className="size-4" aria-hidden="true" />
          {t("avatar.resetView")}
        </Button>
      </div>
      {statusMessage && (
        <output className="pointer-events-none absolute inset-x-6 top-1/2 mx-auto w-fit max-w-[85%] -translate-y-1/2 rounded-xl border border-white/10 bg-[#081219]/95 p-3 text-center text-sm">
          {statusMessage}
        </output>
      )}
      <figcaption className="pointer-events-none absolute inset-x-0 bottom-0 flex flex-wrap items-center justify-between gap-2 bg-gradient-to-t from-[#081219] to-transparent p-4 pt-12 text-sm text-slate-300 sm:p-5">
        <span className="flex items-center gap-2 font-medium" aria-live="polite">
          <span className="size-2 rounded-full bg-current" style={{ color: display.state === "OFFLINE" ? "#94a3b8" : "#71e5d7" }} />
          {t(`avatar.states.${display.state}`)}
        </span>
        {t(display.sourcePicking ? "avatar.effectSourceHint" : "avatar.dragHint")}
      </figcaption>
    </figure>
  );
}
