"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import { VisionMode } from "./vision-mode";
import {
  drawVisionResult,
  startVisionStream,
  type VisionInput,
  type VisionResult,
} from "./vision-stream";

export * from "./vision-stream";

type Config = Omit<VisionInput, "onResult"> & {
  active: boolean;
  generation?: number;
  onResult?: VisionInput["onResult"];
};

export function useVisionStream({
  source,
  active,
  generation = 0,
  getFrame,
  onResult,
  onError,
}: Config) {
  const callbacks = useRef({ getFrame, onResult, onError });
  const [result, setResult] = useState<VisionResult | null>(null);
  useEffect(() => {
    callbacks.current = { getFrame, onResult, onError };
  });
  useEffect(() => {
    if (!active) return;
    return startVisionStream({
      source,
      getFrame: () => callbacks.current.getFrame(),
      onResult: (value) => {
        setResult(value);
        callbacks.current.onResult?.(value);
      },
      onError: (code) => callbacks.current.onError?.(code),
    });
  }, [active, source, generation]);
  return active && result?.source_id === source ? result : null;
}

type OverlayProps = Config & {
  fit?: "cover" | "contain" | "fill";
  style?: CSSProperties;
  initialEnabled?: boolean;
  onEnabledChange?: (enabled: boolean) => void;
};
function visionBadge(error: string | null, result: VisionResult | null) {
  if (error === "unavailable") return "!";
  if (error === "late") return "⌛";
  if (result?.profile === "raw") return result.analysis_location === "local" ? "Pi" : "RGB";
  return result?.objects.length ?? "…";
}

function Overlay({
  fit = "contain",
  style,
  initialEnabled = false,
  onEnabledChange,
  ...config
}: Readonly<OverlayProps>) {
  const [enabled, setEnabled] = useState(initialEnabled);
  const [generation, setGeneration] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const result = useVisionStream({
    ...config,
    active: enabled,
    generation: (config.generation ?? 0) + generation,
    onError: (code) => {
      setError(code);
      config.onError?.(code);
    },
  });
  useEffect(() => {
    const node = canvas.current;
    const ctx = node?.getContext("2d");
    if (!node || !ctx) return;
    const render = () => {
      const width = node.clientWidth,
        height = node.clientHeight;
      node.width = width;
      node.height = height;
      if (!result || !width || !height) return;
      const scale = (fit === "cover" ? Math.max : Math.min)(
        width / result.width,
        height / result.height,
      );
      const w = fit === "fill" ? width : result.width * scale;
      const h = fit === "fill" ? height : result.height * scale;
      drawVisionResult(ctx, result, (width - w) / 2, (height - h) / 2, w, h);
    };
    render();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(render);
    observer.observe(node);
    return () => observer.disconnect();
  }, [fit, result]);
  const badge = visionBadge(error, result);
  return (
    <div
      data-vision={config.source}
      style={{
        position: "absolute",
        inset: 0,
        pointerEvents: "none",
        overflow: "hidden",
        zIndex: 3,
      }}
    >
      <canvas
        role="presentation"
        ref={canvas}
        style={{
          position: "absolute",
          inset: 0,
          width: "100%",
          height: "100%",
          ...style,
        }}
      />
      <button
        type="button"
        aria-label="Venom Vision"
        aria-pressed={enabled}
        title={enabled && error ? "Vision · " + error : "Venom Vision"}
        style={{
          position: "absolute",
          right: 8,
          top: 8,
          pointerEvents: "auto",
          padding: "6px 10px",
          borderRadius: 9,
          border: "1px solid currentColor",
          background: "#041522e8",
          color: enabled ? "#62f6da" : "white",
          fontSize: 13,
          cursor: "pointer",
        }}
        onPointerDown={(event) => event.stopPropagation()}
        onClick={(event) => {
          event.stopPropagation();
          setError(null);
          setEnabled(!enabled);
          onEnabledChange?.(!enabled);
        }}
      >
        Vision{enabled ? " · " + badge : ""}
      </button>
      {config.source !== "rider" && (
        <div style={{position:"absolute",left:8,top:8,maxWidth:"65%",pointerEvents:"auto"}}
          onPointerDown={event=>event.stopPropagation()}>
          <VisionMode source={config.source} onChange={()=>{
            setGeneration((value) => value + 1);
            setEnabled(true);
            onEnabledChange?.(true);
          }}/>
        </div>
      )}
    </div>
  );
}
export function VisionOverlay(props: Readonly<OverlayProps>) {
  return props.active ? <Overlay key={props.source + (props.initialEnabled ? "-managed" : "")} {...props} /> : null;
}
