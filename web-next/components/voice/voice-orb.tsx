"use client";

import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";

import { OrbFrequencyRing } from "@/components/voice/orb-frequency-ring";
import { subscribeOrbFrames } from "@/components/voice/orb-frames";
import { restingRibbon, ribbonKeyframes } from "@/components/voice/orb-ribbon";
import { shouldRenderOrbMetricsBars } from "@/components/voice/orb-visibility";
import { useAudioLevel } from "@/components/voice/use-audio-level";
import type { OrbEffectsConfig } from "@/components/voice/use-orb-effects-config";
import type { OrbMetrics } from "@/components/voice/use-orb-metrics";

export type VoiceOrbState =
  | "offline"
  | "ready"
  | "recording"
  | "stt"
  | "thinking"
  | "tts"
  | "complete"
  | "error";

type OrbVisual = {
  coreColor: string;
  glowColor: string;
  ringAnimation: string;
  coreAnimation: string;
};

const ORB_VISUALS: Record<VoiceOrbState, OrbVisual> = {
  offline: { coreColor: "bg-zinc-700", glowColor: "bg-zinc-600/20", ringAnimation: "", coreAnimation: "" },
  ready: { coreColor: "bg-indigo-600", glowColor: "bg-indigo-500/12", ringAnimation: "animate-orb-breath", coreAnimation: "animate-orb-fluid-idle" },
  recording: { coreColor: "bg-emerald-500", glowColor: "bg-emerald-400/30", ringAnimation: "", coreAnimation: "" },
  stt: { coreColor: "bg-amber-500", glowColor: "bg-amber-400/25", ringAnimation: "animate-spin", coreAnimation: "animate-pulse" },
  thinking: { coreColor: "bg-violet-600", glowColor: "bg-violet-500/25", ringAnimation: "animate-orb-thinking", coreAnimation: "" },
  tts: { coreColor: "bg-cyan-500", glowColor: "bg-cyan-400/30", ringAnimation: "", coreAnimation: "" },
  complete: { coreColor: "bg-teal-500", glowColor: "bg-teal-400/12", ringAnimation: "animate-pulse", coreAnimation: "" },
  error: { coreColor: "bg-rose-600", glowColor: "bg-rose-500/20", ringAnimation: "", coreAnimation: "" },
};

const FFT_RING_COLOR: Partial<Record<VoiceOrbState, string>> = {
  recording: "rgba(52,211,153,0.8)",
  tts: "rgba(34,211,238,0.8)",
};

const RIPPLE_COLORS: Partial<Record<VoiceOrbState, [string, string, string]>> = {
  recording: ["bg-emerald-400/25", "bg-emerald-400/18", "bg-emerald-400/10"],
  tts: ["bg-cyan-400/25", "bg-cyan-400/18", "bg-cyan-400/10"],
};

const PARTICLE_COLORS: Partial<Record<VoiceOrbState, string>> = {
  recording: "rgba(52,211,153,0.72)",
  tts: "rgba(34,211,238,0.72)",
};

const ORB_PARTICLE_COUNT = 6;
const INTERACTIVE_STATES: ReadonlySet<VoiceOrbState> = new Set(["ready", "recording", "thinking", "tts", "complete"]);

const ORB_SIZE = 160;
const CORE_SIZE = 96;

function getFlashClass(state: VoiceOrbState): string {
  return state === "recording" || state === "complete" ? "animate-orb-flash" : "";
}

function isOrbActive(state: VoiceOrbState): boolean {
  return state === "recording" || state === "tts";
}

function isOrbThinking(state: VoiceOrbState): boolean {
  return state === "thinking";
}

function getOrbAudioLevel(state: VoiceOrbState, inputLevel: number, outputLevel: number): number {
  if (state === "recording") return inputLevel;
  if (state === "tts") return outputLevel;
  return 0;
}

function getOrbAnalyser(
  state: VoiceOrbState,
  micAnalyserRef: RefObject<AnalyserNode | null> | undefined,
  ttsAnalyserRef: RefObject<AnalyserNode | null> | undefined,
): RefObject<AnalyserNode | null> | undefined {
  if (state === "recording") return micAnalyserRef;
  if (state === "tts") return ttsAnalyserRef;
  return undefined;
}

function shouldShowOrbEffect(enabled: boolean, noAnim: boolean, active: boolean): boolean {
  return enabled && !noAnim && active;
}

function getMotionClass(noAnim: boolean, className: string): string {
  return noAnim ? "" : className;
}

function formatCoreScale(scale: number): string {
  return scale === 1 ? "1" : scale.toFixed(4);
}

function useOrbTransitionEffects(state: VoiceOrbState, enabled: boolean, noAnim: boolean) {
  const [flashClass, setFlashClass] = useState("");
  const [showBurst, setShowBurst] = useState(false);
  const [burstKey, setBurstKey] = useState(0);
  const prevStateRef = useRef<VoiceOrbState>(state);

  useEffect(() => {
    if (!enabled || noAnim || prevStateRef.current === state) return;

    prevStateRef.current = state;
    const cls = getFlashClass(state);
    if (!cls) return;

    let clearId: ReturnType<typeof setTimeout> | undefined;
    const startId = setTimeout(() => {
      setFlashClass(cls);
      clearId = setTimeout(() => setFlashClass(""), 350);
    }, 0);

    return () => {
      clearTimeout(startId);
      if (clearId !== undefined) {
        clearTimeout(clearId);
      }
    };
  }, [enabled, noAnim, state]);

  useEffect(() => {
    if (!enabled || noAnim || state !== "complete") return;

    let hideId: ReturnType<typeof setTimeout> | undefined;
    const startId = setTimeout(() => {
      setBurstKey((current) => current + 1);
      setShowBurst(true);
      hideId = setTimeout(() => setShowBurst(false), 650);
    }, 0);

    return () => {
      clearTimeout(startId);
      if (hideId !== undefined) {
        clearTimeout(hideId);
      }
    };
  }, [enabled, noAnim, state]);

  return { flashClass, showBurst, burstKey };
}

function mixSeed(value: string): number {
  let seed = 0x9e3779b9;
  for (let i = 0; i < value.length; i++) {
    const codePoint = value.codePointAt(i) ?? 0;
    seed = Math.imul(seed ^ codePoint, 0x85ebca6b);
    seed ^= seed >>> 13;
  }
  return seed >>> 0;
}

function seededUnit(seed: number, index: number): number {
  let x = Math.imul(seed ^ (index + 1), 0x27d4eb2d) >>> 0;
  x ^= x >>> 15;
  x = Math.imul(x, 0x85ebca6b) >>> 0;
  x ^= x >>> 13;
  return (x >>> 0) / 0x100000000;
}

function useOrbParticles(state: VoiceOrbState) {
  return useMemo(() => {
    const seed = mixSeed(state);
    return Array.from({ length: ORB_PARTICLE_COUNT }, (_, index) => {
      const angleBase = (360 / ORB_PARTICLE_COUNT) * index;
      const angleJitter = seededUnit(seed, index * 4);
      const durationJitter = seededUnit(seed, index * 4 + 1);
      const delayJitter = seededUnit(seed, index * 4 + 2);
      const sizeJitter = seededUnit(seed, index * 4 + 3);

      return {
        id: index,
        angle: angleBase + angleJitter * 16 - 8,
        duration: 3.2 + durationJitter * 1.1,
        delay: delayJitter * 1.2,
        offset: 28 + (index % 3) * 4 + Math.floor(angleJitter * 3),
        size: 2 + sizeJitter * 1.4,
      };
    });
  }, [state]);
}

// ─── Metrics arcs — 4 quarter-circle arcs floating outward from the orb ──────

const ARC_DEFS = [
  { key: "cpu" as keyof OrbMetrics, color: "#f97316", startDeg:  45, endDeg: 135 }, // top
  { key: "gpu" as keyof OrbMetrics, color: "#a855f7", startDeg: -45, endDeg:  45 }, // right
  { key: "vram" as keyof OrbMetrics, color: "#22d3ee", startDeg: 135, endDeg: 225 }, // left
  { key: "ram" as keyof OrbMetrics, color: "#4ade80", startDeg: 225, endDeg: 315 }, // bottom
] as const;

const MONO_METRIC_COLOR = "#6b7280";

function arcPath(cx: number, cy: number, r: number, startDeg: number, endDeg: number): string {
  const s  = (startDeg * Math.PI) / 180;
  const e  = (endDeg   * Math.PI) / 180;
  const x1 = cx + r * Math.cos(s);
  const y1 = cy - r * Math.sin(s);
  const x2 = cx + r * Math.cos(e);
  const y2 = cy - r * Math.sin(e);
  // sweep-flag=0: counter-clockwise in SVG, draws the short arc through the quadrant centre
  return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${r.toFixed(2)} ${r.toFixed(2)} 0 0 0 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
}

function sectorPath(
  cx: number,
  cy: number,
  innerR: number,
  outerR: number,
  startDeg: number,
  endDeg: number,
): string {
  const s = (startDeg * Math.PI) / 180;
  const e = (endDeg * Math.PI) / 180;
  const x1 = cx + outerR * Math.cos(s);
  const y1 = cy - outerR * Math.sin(s);
  const x2 = cx + outerR * Math.cos(e);
  const y2 = cy - outerR * Math.sin(e);
  const ix2 = cx + innerR * Math.cos(e);
  const iy2 = cy - innerR * Math.sin(e);
  const ix1 = cx + innerR * Math.cos(s);
  const iy1 = cy - innerR * Math.sin(s);
  return [
    `M ${cx.toFixed(2)} ${cy.toFixed(2)}`,
    `L ${x1.toFixed(2)} ${y1.toFixed(2)}`,
    `A ${outerR.toFixed(2)} ${outerR.toFixed(2)} 0 0 0 ${x2.toFixed(2)} ${y2.toFixed(2)}`,
    `L ${ix2.toFixed(2)} ${iy2.toFixed(2)}`,
    `A ${innerR.toFixed(2)} ${innerR.toFixed(2)} 0 0 1 ${ix1.toFixed(2)} ${iy1.toFixed(2)}`,
    "Z",
  ].join(" ");
}

type OrbMetricsBars2DProps = Readonly<{
  frozen: boolean;
  metricsRef: RefObject<OrbMetrics> | null | undefined;
  orbSize: number;
  colorMode: boolean;
}>;

function setPathAttribute(path: SVGPathElement, name: string, value: string) {
  if (path.getAttribute(name) !== value) path.setAttribute(name, value);
}

const OrbMetricsBars2D = memo(function OrbMetricsBars2D({
  metricsRef, orbSize, colorMode, frozen,
}: OrbMetricsBars2DProps) {
  const sectorRefs = useRef<Array<SVGPathElement | null>>([null, null, null, null]);
  const coreRefs   = useRef<Array<SVGPathElement | null>>([null, null, null, null]);
  const glowRefs   = useRef<Array<SVGPathElement | null>>([null, null, null, null]);
  const rippleRefs = useRef<Array<SVGPathElement | null>>([null, null, null, null]);

  useEffect(() => {
    if (frozen) return;
    const cx     = orbSize / 2;
    const cy     = orbSize / 2;
    const ORB_R  = orbSize / 2;
    const SECTOR_INNER_R = ORB_R * 0.84;
    const MIN_R  = ORB_R * 1.08; // just outside the orb edge
    const MAX_R  = ORB_R * 1.95; // fully loaded: arcs nearly double the orb radius
    const PHASES = [0, Math.PI * 0.5, Math.PI, Math.PI * 1.5]; // 90° stagger per arc
    const TICK_MS = 1000 / 36;
    // Match the former 12 Hz response (12% approach, 20 steps per ripple).
    const RESPONSE_MS = 1000 / 12;
    const RIPPLE_MS = 20 * RESPONSE_MS;
    const radii = ARC_DEFS.map(() => MIN_R);
    const rippleStarts = ARC_DEFS.map(() => -Infinity);
    let lastTick: number | undefined;

    return subscribeOrbFrames(TICK_MS, (now) => {
      const elapsed = lastTick === undefined ? TICK_MS : now - lastTick;
      lastTick = now;
      const smoothing = 1 - 0.88 ** (elapsed / RESPONSE_MS);

      const t    = now / 1000;
      const m    = metricsRef?.current ?? { cpu: 0, gpu: 0, vram: 0, ram: 0 };
      const vals = [m.cpu, m.gpu, m.vram, m.ram];

      ARC_DEFS.forEach((def, i) => {
        const pctValue = Number.isFinite(vals[i] ?? Number.NaN) ? (vals[i] as number) : 0;
        const loadPct = Math.max(0, Math.min(1, pctValue / 100));
        const previous = radii[i] ?? MIN_R;
        const delta = MIN_R + loadPct * (MAX_R - MIN_R) - previous;
        const r = previous + delta * smoothing;
        radii[i] = r;
        const pct = Math.max(0, Math.min(1, (r - MIN_R) / (MAX_R - MIN_R)));
        const breathPhase = t * 2.1 + (PHASES[i] ?? 0);
        const breathe = Math.sin(breathPhase);
        const effR = r + breathe * orbSize * 0.012;
        const sw = 1.8 + 3.8 * pct + breathe * (0.8 + 1.2 * pct);
        const opa = 0.35 + 0.65 * Math.max(pct, loadPct);
        const d = arcPath(cx, cy, Math.max(MIN_R * 0.95, effR), def.startDeg, def.endDeg);
        const sectorOuter = Math.max(MIN_R * 0.98, effR + orbSize * 0.02);
        const sectorOpacity = 0.14 + 0.18 * Math.max(pct, loadPct);
        const sector = sectorRefs.current[i];
        if (sector) {
          setPathAttribute(sector, "d", sectorPath(cx, cy, SECTOR_INNER_R, sectorOuter, def.startDeg, def.endDeg));
          setPathAttribute(sector, "fill-opacity", sectorOpacity.toFixed(3));
        }

        const core = coreRefs.current[i];
        if (core) {
          setPathAttribute(core, "d", d);
          setPathAttribute(core, "stroke-width", Math.max(1.2, sw).toFixed(2));
          setPathAttribute(core, "opacity", opa.toFixed(3));
        }

        const glow = glowRefs.current[i];
        if (glow) {
          setPathAttribute(glow, "d", d);
          setPathAttribute(glow, "stroke-width", Math.max(4, sw * 3.5).toFixed(2));
          setPathAttribute(glow, "opacity", (0.1 + 0.22 * Math.max(pct, loadPct)).toFixed(3));
        }

        // Detect a surge by the target gap, independent of display refresh rate.
        let age = now - (rippleStarts[i] ?? -Infinity);
        if (age >= RIPPLE_MS && delta > (MAX_R - MIN_R) * 0.5) {
          rippleStarts[i] = now;
          age = 0;
        }

        const ripple = rippleRefs.current[i];
        if (ripple) {
          if (age < RIPPLE_MS) {
            const rp = 1 - age / RIPPLE_MS;
            const rOuter = effR + (1 - rp) * orbSize * 0.28;
            setPathAttribute(ripple, "d", arcPath(cx, cy, Math.max(MIN_R, rOuter), def.startDeg, def.endDeg));
            setPathAttribute(ripple, "opacity", (rp * 0.65).toFixed(3));
          } else {
            setPathAttribute(ripple, "opacity", "0");
          }
        }
      });
    });
  }, [metricsRef, orbSize, frozen]);

  return (
    <svg
      className="voice-metrics"
      style={{
        position: "absolute",
        left: "50%",
        top: "50%",
        transform: "translate(-50%, -50%)",
        pointerEvents: "none",
        overflow: "visible",
      }}
      width={orbSize}
      height={orbSize}
      aria-hidden="true"
    >

      {/* Filled quarter sectors — translucent outer layer */}
      {ARC_DEFS.map(({ key, color }, i) => (
        <path
          key={`s-${key}`}
          ref={(el) => { sectorRefs.current[i] = el; }}
          fill={colorMode ? color : MONO_METRIC_COLOR}
          fillOpacity={0.14}
          stroke="none"
        />
      ))}

      {/* Soft edge without a per-frame SVG blur */}
      {ARC_DEFS.map(({ key, color }, i) => (
        <path
          key={`g-${key}`}
          ref={(el) => { glowRefs.current[i] = el; }}
          fill="none"
          stroke={colorMode ? color : MONO_METRIC_COLOR}
          strokeLinecap="round"
          strokeOpacity={0.45}
        />
      ))}

      {/* Core arcs */}
      {ARC_DEFS.map(({ key, color }, i) => (
        <path
          key={`c-${key}`}
          ref={(el) => { coreRefs.current[i] = el; }}
          fill="none"
          stroke={colorMode ? color : MONO_METRIC_COLOR}
          strokeLinecap="round"
        />
      ))}

      {/* Ripple arcs that expand outward on load surge */}
      {ARC_DEFS.map(({ key, color }, i) => (
        <path
          key={`r-${key}`}
          ref={(el) => { rippleRefs.current[i] = el; }}
          fill="none"
          stroke={colorMode ? color : MONO_METRIC_COLOR}
          strokeWidth={2}
          strokeLinecap="round"
          opacity={0}
        />
      ))}
    </svg>
  );
});

type VoiceOrbProps = Readonly<{
  state: VoiceOrbState;
  /** Override audio level - used in tests; omit in production (computed internally). */
  inputLevel?: number;
  outputLevel?: number;
  disabled?: boolean;
  reducedMotion?: boolean;
  calmIdle?: boolean;
  label?: string;
  effectsConfig?: OrbEffectsConfig;
  micAnalyserRef?: RefObject<AnalyserNode | null>;
  ttsAnalyserRef?: RefObject<AnalyserNode | null>;
  metricsRef?: RefObject<OrbMetrics>;
}>;

type OrbShockwave = Readonly<{ id: number; x: number; y: number }>;

type OrbInteractions = Readonly<{
  shouldInteract: boolean;
  shouldApplyTilt: boolean;
  shouldApplyInteractiveGlow: boolean;
  shockwaves: readonly OrbShockwave[];
  handleMouseMove: (e: React.MouseEvent<HTMLButtonElement>) => void;
  handleMouseLeave: () => void;
  handleClick: (e: React.MouseEvent<HTMLButtonElement>) => void;
  handleKeyDown: (e: React.KeyboardEvent<HTMLButtonElement>) => void;
  handleTouchStart: (e: React.TouchEvent<HTMLButtonElement>) => void;
  handleShockwaveAnimationEnd: (e: React.AnimationEvent<HTMLDivElement>) => void;
}>;

function isInteractiveOrbState(state: VoiceOrbState): boolean {
  return INTERACTIVE_STATES.has(state);
}

function useOrbInteractions(
  state: VoiceOrbState,
  cfg: OrbEffectsConfig,
  noAnim: boolean,
  containerRef: RefObject<HTMLButtonElement | null>,
): OrbInteractions {
  const [shockwaves, setShockwaves] = useState<readonly OrbShockwave[]>([]);
  const shockwaveIdRef = useRef(0);

  const shouldInteract = !noAnim && isInteractiveOrbState(state);
  const shouldApplyTilt = shouldInteract && cfg.parallaxTilt;
  const shouldApplyInteractiveGlow = shouldInteract && cfg.interactiveGlow;

  const spawnShockwave = (
    container: HTMLButtonElement,
    clientX: number | undefined,
    clientY: number | undefined,
  ) => {
    if (!shouldInteract || !cfg.clickShockwave) return;

    const rect = container.getBoundingClientRect();
    // Pointer coordinates include the visual scale, but shockwaves use scene pixels.
    const x = clientX !== undefined && rect.width ? (clientX - rect.left) * ORB_SIZE / rect.width : ORB_SIZE / 2;
    const y = clientY !== undefined && rect.height ? (clientY - rect.top) * ORB_SIZE / rect.height : ORB_SIZE / 2;

    const id = shockwaveIdRef.current++;
    setShockwaves((current) => [...current, { id, x, y }]);
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLButtonElement>) => {
    if (!shouldInteract || !containerRef.current) return;
    if (!cfg.parallaxTilt && !cfg.interactiveGlow) return;

    const rect = containerRef.current.getBoundingClientRect();
    const width = rect.width || ORB_SIZE;
    const height = rect.height || ORB_SIZE;
    const centerX = rect.left + width / 2;
    const centerY = rect.top + height / 2;

    const x = (e.clientX - centerX) / (width / 2);
    const y = (e.clientY - centerY) / (height / 2);

    const clampedX = Math.max(-1, Math.min(1, x));
    const clampedY = Math.max(-1, Math.min(1, y));

    containerRef.current.style.setProperty("--mouse-x", clampedX.toFixed(3));
    containerRef.current.style.setProperty("--mouse-y", clampedY.toFixed(3));
  };

  const handleMouseLeave = () => {
    if (!containerRef.current) return;
    containerRef.current.style.setProperty("--mouse-x", "0");
    containerRef.current.style.setProperty("--mouse-y", "0");
  };

  const handleClick = (e: React.MouseEvent<HTMLButtonElement>) => {
    spawnShockwave(e.currentTarget, e.clientX, e.clientY);
  };

  const handleTouchStart = (e: React.TouchEvent<HTMLButtonElement>) => {
    const touch = e.touches[0];
    if (!touch) return;
    spawnShockwave(e.currentTarget, touch.clientX, touch.clientY);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    spawnShockwave(e.currentTarget, undefined, undefined);
  };

  const handleShockwaveAnimationEnd = (e: React.AnimationEvent<HTMLDivElement>) => {
    const rawId = e.currentTarget.dataset.shockwaveId;
    if (!rawId) return;

    const id = Number(rawId);
    if (!Number.isFinite(id)) return;

    setShockwaves((current) => current.filter((sw) => sw.id !== id));
  };

  return {
    shouldInteract,
    shouldApplyTilt,
    shouldApplyInteractiveGlow,
    shockwaves,
    handleMouseMove,
    handleMouseLeave,
    handleClick,
    handleKeyDown,
    handleTouchStart,
    handleShockwaveAnimationEnd,
  };
}

type VoiceOrbSceneProps = Readonly<{
  listeningTail: boolean;
  fading: boolean;
  afterSpeech: boolean;
  visual: OrbVisual;
  cfg: OrbEffectsConfig;
  noAnim: boolean;
  effectiveState: VoiceOrbState;
  containerRef: RefObject<HTMLButtonElement | null>;
  interactions: OrbInteractions;
  ringAnimation: string;
  showRipple: boolean;
  rippleColors: [string, string, string] | undefined;
  showFreqRing: boolean;
  activeAnalyser: RefObject<AnalyserNode | null> | undefined;
  fftColor: string;
  showBurst: boolean;
  burstKey: number;
  audioLevel: number;
  coreScale: number;
  hasMotion: boolean;
  coreAnimation: string;
  blobClass: string;
  flashClass: string;
  glassMotion: GlassMotion;
  showParticles: boolean;
  particles: ReturnType<typeof useOrbParticles>;
  particleColor: string;
  showMetricsBars: boolean;
  metricsRef: RefObject<OrbMetrics> | undefined;
}>;

const SPEECH_FADE_MS = 3000;

// Keep the outgoing layer mounted for its CSS transition. Changing between
// eligible states (e.g. short STT -> thinking) must not restart the clock.
function useLayerExit(active: boolean, canExit: boolean, duration: number) {
  const [present, setPresent] = useState(active);
  if ((active || !canExit) && present !== active) setPresent(active);
  const exiting = present && !active && canExit;
  useEffect(() => {
    if (!exiting) return;
    const timer = setTimeout(() => setPresent(false), duration);
    return () => clearTimeout(timer);
  }, [exiting, duration]);
  return exiting;
}

// Keep the last speech layers through complete -> ready, independently of
// microphone availability. A new turn cancels the tail before the next paint.
function useSpeechFade(state: VoiceOrbState, enabled: boolean) {
  const [phase, setPhase] = useState<"off" | "armed" | "settled">("off");
  const resting = enabled && (state === "complete" || state === "ready");
  const next = enabled && state === "tts" ? "armed" : "off";
  if (!resting && phase !== next) setPhase(next);
  const fading = resting && phase === "armed";
  useEffect(() => {
    if (!fading) return;
    const timer = setTimeout(() => setPhase("settled"), SPEECH_FADE_MS);
    return () => clearTimeout(timer);
  }, [fading]);
  return { fading, afterSpeech: resting && phase !== "off" };
}

// Multipliers of the fixed CSS periods. Changing a period would reinterpret
// all elapsed time and move the wave to a different point in its cycle.
const GLASS_SPEEDS = {
  idle:     { primary: 0.4, secondary: 0, glow: 0, ms: 1200 },
  live:     { primary: 1, secondary: 1, glow: 1, ms: 350 },
  listening: { primary: 1, secondary: 1, glow: 1, ms: 700 },
  thinking: { primary: 1, secondary: 1, glow: 2.8, ms: 500 },
  settling: { primary: 0.55, secondary: 0.3, glow: 0.3, ms: 800 },
  fading:   { primary: 0.4, secondary: 0, glow: 0, ms: SPEECH_FADE_MS },
};
type GlassMotion = "still" | keyof typeof GLASS_SPEEDS;

function useGlassMotion(motion: GlassMotion) {
  const glass = useRef<HTMLDivElement>(null);
  const initialized = useRef(false);
  const still = motion === "still";
  useLayoutEffect(() => {
    const svg = glass.current?.querySelector(".voice-silk svg:first-child");
    if (still || !svg?.animate) return;
    const frames = ribbonKeyframes();
    const animations = Array.from(svg.querySelectorAll("path"), (path, i) =>
      path.animate(frames[i], {
        id: "voice-ribbon", duration: 4800, iterations: Infinity, easing: "steps(180)",
      }),
    );
    return () => animations.forEach(animation => animation.cancel());
  }, [still]);

  useLayoutEffect(() => {
    if (motion === "still") {
      initialized.current = false;
      return;
    }
    const target = GLASS_SPEEDS[motion];
    const tracks = [
      [".voice-silk svg:first-child", target.primary],
      [".voice-silk svg + svg", target.secondary],
      [".voice-current", target.glow],
    ] as const;
    const changes = tracks.flatMap(([selector, to]) => {
      const element = glass.current?.querySelector(selector);
      const animations = element?.getAnimations?.({ subtree: true }) ?? [];
      return animations.flatMap(animation => {
        if (animation.id !== "voice-ribbon" && !("animationName" in animation)) {
          return [];
        }
        const from = animation.playbackRate;
        return from === to ? [] : [{ animation, from, to, fast: from >= 0.8 }];
      });
    });
    const ramp = initialized.current;
    initialized.current = true;
    if (!changes.length) return;

    // Only run JS during a speed change. A new state starts at the current
    // rate, even when it interrupts a previous ramp.
    const start = performance.now();
    let frame = 0;
    const tick = (now: number) => {
      const t = ramp ? Math.min(1, Math.max(0, (now - start) / target.ms)) : 1;
      const ease = t * t * (3 - 2 * t);
      for (const change of changes) {
        const { animation, from, to } = change;
        const speed = t === 1 ? to : from + (to - from) * ease;
        // Keep at least 30 steps/s during acceleration. Switching at the
        // start of recording would cut the slow wave to 15 steps/s.
        if (animation.id === "voice-ribbon" && (speed >= 0.8) !== change.fast) {
          change.fast = speed >= 0.8;
          animation.effect?.updateTiming({ easing: change.fast ? "steps(180)" : "steps(360)" });
        }
        animation.updatePlaybackRate(speed);
      }
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    tick(start);
    return () => cancelAnimationFrame(frame);
  }, [motion]);
  return glass;
}


// Two identical periods with matching tangents let CSS scroll by one period
// without rebuilding SVG paths or reversing direction at the loop boundary.
const filaments = Array.from({ length: 14 }, (_, i) => {
  const y = 47 + i * 0.55;
  const amplitude = 20 - i * 1.15;
  const period = `c16 ${-amplitude} 34 ${-amplitude} 50 0 s34 ${amplitude} 50 0`;
  return (
    <path
      key={i}
      d={`M0 ${y} ${period} ${period}`}
      strokeOpacity={i === 0 ? 0.9 : 0.28}
      strokeWidth={i === 0 ? 1 : 0.5}
    />
  );
});


function OrbGlass({ motion, level }: Readonly<{ motion: GlassMotion; level: number }>) {
  const glass = useGlassMotion(motion);
  const mode = motion === "thinking" || motion === "listening" ? "live" : motion;
  return (
    <div ref={glass} aria-hidden="true" className={`voice-glass voice-glass-${mode}`}>
      <div className="voice-current" />
      <div className="voice-silk" style={{ transform: `scaleY(${1 + level * 0.5})` }}>
        <svg viewBox="0 0 100 100" fill="none" stroke="white">
          <path d={restingRibbon[0]} strokeOpacity={0.9} />
          <path d={restingRibbon[1]} strokeOpacity={0.28} strokeWidth={0.5} />
        </svg>
        <svg viewBox="0 0 200 100" fill="none" stroke="white">{filaments}</svg>
      </div>
    </div>
  );
}

function getGlassMotion(state: VoiceOrbState, reducedMotion: boolean): GlassMotion {
  if (reducedMotion) return "still";
  if (state === "ready") return "idle";
  if (state === "complete") return "settling";
  if (state === "thinking") return "thinking";
  if (state === "recording" || state === "stt") return "listening";
  return state === "tts" ? "live" : "still";
}

function coreTransition(fading: boolean, noAnim: boolean) {
  if (fading) return "transform 700ms ease-out, background-color 1600ms ease-in-out, border-radius 400ms";
  if (noAnim) return "background-color 300ms, border-radius 400ms";
  return "transform 80ms linear, background-color var(--orb-color-time, 300ms), border-radius 400ms ease-in-out";
}

function VoiceOrbCore({
  visual, coreAnimation, blobClass, flashClass, cfg, coreScale, hasMotion, fading, noAnim,
  glassMotion, audioLevel, interactions, effectiveState,
}: VoiceOrbSceneProps) {
  const size = cfg.glassCore ? 110 : CORE_SIZE;
  return (
    <div
      data-testid="voice-orb-core"
      className={`relative overflow-hidden rounded-full shadow-lg transition-colors duration-300 ${visual.coreColor} ${coreAnimation} ${blobClass} ${flashClass}`}
      style={{
        width: size,
        height: size,
        transform: `scale(${formatCoreScale(coreScale)})`,
        willChange: hasMotion ? "transform" : undefined,
        transition: coreTransition(fading, noAnim),
      }}
    >
      {cfg.glassCore && <OrbGlass motion={glassMotion} level={noAnim ? 0 : audioLevel} />}
      {cfg.coreTexture && (
        <div
          className="pointer-events-none absolute inset-0"
          style={{
            background: "radial-gradient(circle at 33% 28%, rgba(255,255,255,0.22) 0%, transparent 58%)",
          }}
        />
      )}

      {(cfg.coreTexture || cfg.glassCore) && interactions.shouldApplyInteractiveGlow && (
        <div
          className="pointer-events-none absolute inset-0 transition-transform duration-150 ease-out"
          style={{
            background: "radial-gradient(circle at center, rgba(255,255,255,0.18) 0%, transparent 60%)",
            mixBlendMode: "overlay",
            transform: "translate3d(calc(var(--mouse-x, 0) * 16px), calc(var(--mouse-y, 0) * 16px), 0)",
            willChange: "transform",
          }}
        />
      )}

      {cfg.coreTexture && !noAnim && effectiveState === "thinking" && (
        <div className="pointer-events-none absolute inset-0 animate-orb-plasma-gradient" />
      )}

    </div>
  );
}

function orbButtonStyle(noAnim: boolean, tilt: boolean) {
  return {
    width: ORB_SIZE,
    height: ORB_SIZE,
    borderRadius: "50%",
    transition: noAnim ? undefined : "transform 150ms ease-out",
    transform: tilt ? "perspective(600px) rotateX(calc(var(--mouse-y, 0) * -8deg)) rotateY(calc(var(--mouse-x, 0) * 8deg)) translate3d(calc(var(--mouse-x, 0) * 6px), calc(var(--mouse-y, 0) * 6px), 0)" : undefined,
    willChange: tilt ? "transform" : undefined,
  };
}

function VoiceOrbScene(props: VoiceOrbSceneProps) {
  const {
    listeningTail,
    fading,
    afterSpeech,
    visual,
    cfg,
    noAnim,
    effectiveState,
    containerRef,
    interactions,
    ringAnimation,
    showRipple,
    rippleColors,
    showFreqRing,
    activeAnalyser,
    fftColor,
    showBurst,
    burstKey,
    audioLevel,
    showParticles,
    particles,
    particleColor,
    showMetricsBars,
    metricsRef,
  } = props;
  const transcribing = effectiveState === "stt" && !noAnim;
  const spinnerTail = useLayerExit(
    transcribing,
    Boolean(cfg.glassCore && !noAnim && (effectiveState === "thinking" || effectiveState === "tts")),
    500,
  );
  return (
    <button
      ref={containerRef}
      data-flow={noAnim ? "still" : effectiveState}
      data-glass={Boolean(cfg.glassCore)}
      data-fading={fading || undefined}
      data-listening-tail={listeningTail || undefined}
      data-after-speech={afterSpeech || undefined}
      type="button"
      onMouseMove={interactions.handleMouseMove}
      onMouseLeave={interactions.handleMouseLeave}
      onClick={interactions.handleClick}
      onKeyDown={interactions.handleKeyDown}
      onTouchStart={interactions.handleTouchStart}
      tabIndex={cfg.clickShockwave && interactions.shouldInteract ? 0 : -1}
      aria-disabled={!cfg.clickShockwave || !interactions.shouldInteract}
      aria-label="Trigger voice orb effect"
      className="group relative flex appearance-none items-center justify-center border-0 bg-transparent p-0 text-inherit"
      style={orbButtonStyle(noAnim, interactions.shouldApplyTilt)}
    >
      {cfg.clickShockwave && interactions.shouldInteract &&
        interactions.shockwaves.map((sw) => (
          <div
            key={sw.id}
            data-shockwave-id={sw.id}
            onAnimationEnd={interactions.handleShockwaveAnimationEnd}
            className="pointer-events-none absolute rounded-full border border-white/40 animate-orb-shockwave"
            style={{
              left: sw.x - 24,
              top: sw.y - 24,
              width: 48,
              height: 48,
            }}
          />
        ))}

      {showRipple && rippleColors && (
        <div className="voice-ripples absolute inset-0 pointer-events-none">
          <div className={`absolute inset-0 rounded-full ${rippleColors[0]} animate-orb-ripple`} style={{ animationDelay: "0s" }} />
          <div className={`absolute inset-1 rounded-full ${rippleColors[1]} animate-orb-ripple`} style={{ animationDelay: "0.44s" }} />
        </div>
      )}

      {cfg.glow && (
        <div className={`voice-halo-layer pointer-events-none absolute inset-0 ${ringAnimation}`}>
          <div
            className={`voice-halo ${visual.glowColor}`}
            style={{ transform: `scale(${noAnim ? 1 : 1 + audioLevel * 0.26})` }}
          />
        </div>
      )}

      {cfg.glassCore && cfg.particles && !noAnim && (isOrbActive(effectiveState) || fading || listeningTail) && (
        <div className="voice-orbit" aria-hidden="true" />
      )}

      {showFreqRing && activeAnalyser && (
        <OrbFrequencyRing analyserRef={activeAnalyser} active={showFreqRing} frozen={fading || listeningTail} color={fftColor} size={ORB_SIZE} />
      )}

      {(transcribing || spinnerTail) && (
        <div aria-hidden="true" className="voice-transcription absolute inset-4 animate-spin">
          {/* Uniform circles avoid the expensive first raster of a two-tone rounded border.
              Clipping the top 15% leaves approximately a quarter of the circumference. */}
          <div className="absolute inset-0 rounded-full border-2 border-amber-400/40" />
          <div className="absolute inset-x-0 top-0 h-[15%] overflow-hidden">
            <div className="aspect-square w-full rounded-full border-2 border-amber-400" />
          </div>
        </div>
      )}

      {showBurst && (
        <div
          key={burstKey}
          className="pointer-events-none absolute inset-0 rounded-full border-2 border-teal-400/70 animate-orb-burst"
        />
      )}

      {(effectiveState === "recording" || listeningTail) && (
        <div
          className={`voice-mic absolute -inset-2 rounded-full border border-emerald-400/20 ${
            noAnim ? "" : "transition-all duration-300"
          } ${
            audioLevel > 0.05 && !noAnim
              ? "border-emerald-400/60 scale-[1.04] shadow-[0_0_12px_rgba(52,211,153,0.3)]"
              : "scale-100"
          }`}
          style={{ pointerEvents: "none" }}
        />
      )}

      <VoiceOrbCore {...props} />

      {showParticles &&
        particles.map((particle) => {
          const rad = (particle.angle * Math.PI) / 180;
          const x = ORB_SIZE / 2 + particle.offset * Math.cos(rad);
          const y = ORB_SIZE / 2 + particle.offset * Math.sin(rad);
          return (
            <div
              key={particle.id}
              className="pointer-events-none absolute rounded-full animate-orb-particle-rise"
              style={{
                width: particle.size,
                height: particle.size,
                left: x - particle.size / 2,
                top: y - particle.size / 2,
                backgroundColor: particleColor,
                animationDuration: `${particle.duration.toFixed(2)}s`,
                animationDelay: `${particle.delay.toFixed(2)}s`,
              }}
            />
          );
        })}

      {showMetricsBars && (
        <OrbMetricsBars2D metricsRef={metricsRef} orbSize={ORB_SIZE} colorMode frozen={fading} />
      )}
    </button>
  );
}

function sourceForOrb(state: VoiceOrbState, listeningTail: boolean, fading: boolean): VoiceOrbState {
  if (listeningTail) return "recording";
  return fading ? "tts" : state;
}

function useGlassLayers(effectiveState: VoiceOrbState, glassCore: boolean, reducedMotion: boolean, noAnim: boolean) {
  const { fading, afterSpeech } = useSpeechFade(effectiveState, glassCore && !reducedMotion);
  const glassActive = glassCore && !noAnim;
  const listeningTail = useLayerExit(
    glassActive && effectiveState === "recording",
    glassActive && (effectiveState === "stt" || effectiveState === "thinking"),
    450,
  );
  const sourceState = sourceForOrb(effectiveState, listeningTail, fading);
  return { fading, afterSpeech, glassActive, listeningTail, sourceState };
}

export function VoiceOrb({
  state,
  inputLevel: inputLevelProp,
  outputLevel: outputLevelProp,
  disabled = false,
  reducedMotion = false,
  calmIdle = false,
  label,
  effectsConfig,
  micAnalyserRef,
  ttsAnalyserRef,
  metricsRef,
}: VoiceOrbProps) {
  const effectiveState: VoiceOrbState = disabled ? "offline" : state;
  const noAnim = reducedMotion || calmIdle;
  const cfg = effectsConfig ?? {
    glassCore: true,
    ripple: true,
    blob: true,
    glow: true,
    transitions: true,
    frequencyRing: true,
    coreTexture: true,
    particles: true,
    stateLabel: true,
    orbMetricsBars: false,
    parallaxTilt: true,
    interactiveGlow: true,
    clickShockwave: true,
  };
  const containerRef = useRef<HTMLButtonElement>(null);

  const { fading, afterSpeech, glassActive, listeningTail, sourceState } =
    useGlassLayers(effectiveState, !!cfg.glassCore, reducedMotion, noAnim);
  const visual = ORB_VISUALS[afterSpeech ? "ready" : effectiveState];
  const interactions = useOrbInteractions(effectiveState, cfg, noAnim, containerRef);

  // Audio level is computed here so the parent does not re-render at 60fps.
  const fallbackRef = useRef<AnalyserNode | null>(null);
  const inputLevelHook = useAudioLevel(micAnalyserRef ?? fallbackRef, !noAnim && effectiveState === "recording" && inputLevelProp === undefined);
  const outputLevelHook = useAudioLevel(ttsAnalyserRef ?? fallbackRef, !noAnim && effectiveState === "tts" && outputLevelProp === undefined);
  const inputLevel = inputLevelProp ?? inputLevelHook;
  const outputLevel = outputLevelProp ?? outputLevelHook;

  const audioLevel = getOrbAudioLevel(effectiveState, inputLevel, outputLevel);
  const activeAnalyser = getOrbAnalyser(sourceState, micAnalyserRef, ttsAnalyserRef);
  const showParticles = shouldShowOrbEffect(cfg.particles, noAnim, effectiveState === "thinking");
  const showRipple = shouldShowOrbEffect(cfg.ripple, noAnim, isOrbActive(sourceState));
  const showBlob = shouldShowOrbEffect(cfg.blob, noAnim, isOrbThinking(effectiveState));
  const showFreqRing = shouldShowOrbEffect(cfg.frequencyRing, noAnim, activeAnalyser !== undefined);
  const particles = useOrbParticles(effectiveState);
  const skipFlash = afterSpeech || (glassActive && effectiveState === "recording");
  const { flashClass, showBurst, burstKey } = useOrbTransitionEffects(effectiveState, cfg.transitions, noAnim || skipFlash);
  const showMetricsBars = shouldRenderOrbMetricsBars(Boolean(cfg.orbMetricsBars && (metricsRef || fading)), sourceState, noAnim);

  const amplitude = cfg.glassCore ? 0.14 : 0.35;
  const coreScale = noAnim ? 1 : 1 + Math.min(1, audioLevel) * amplitude;
  const hasMotion = coreScale !== 1;
  // Only the amber ring should spin. Pulsing the entire core also dims the
  // waves and causes an opacity jump when transcription finishes mid-pulse.
  const steadyCore = glassActive && effectiveState === "stt";
  const ringAnimation = getMotionClass(noAnim || afterSpeech || steadyCore, visual.ringAnimation);
  const coreAnimation = getMotionClass(noAnim || steadyCore, visual.coreAnimation);
  const blobClass = showBlob ? "animate-orb-blob" : "";
  const rippleColors = RIPPLE_COLORS[sourceState];
  const particleColor = PARTICLE_COLORS[effectiveState] ?? "rgba(255,255,255,0.5)";
  const fftColor = FFT_RING_COLOR[sourceState] ?? "transparent";

  return (
    <div
      role="img"
      aria-label={label ?? effectiveState}
      data-orb-state={effectiveState}
      className={`flex flex-col items-center gap-3 py-2 ${cfg.glassCore ? "voice-orb-layout" : ""}`}
      style={{ minHeight: "calc(220px + var(--orb-extra, 0px))" }}
    >
      <VoiceOrbScene
        listeningTail={listeningTail}
        fading={fading}
        afterSpeech={afterSpeech}
        visual={visual}
        cfg={cfg}
        noAnim={noAnim}
        effectiveState={effectiveState}
        containerRef={containerRef}
        interactions={interactions}
        ringAnimation={ringAnimation}
        showRipple={showRipple}
        rippleColors={rippleColors}
        showFreqRing={showFreqRing}
        activeAnalyser={activeAnalyser}
        fftColor={fftColor}
        showBurst={showBurst}
        burstKey={burstKey}
        audioLevel={audioLevel}
        coreScale={coreScale}
        hasMotion={hasMotion}
        coreAnimation={coreAnimation}
        blobClass={blobClass}
        flashClass={flashClass}
        glassMotion={fading ? "fading" : getGlassMotion(effectiveState, reducedMotion)}
        showParticles={showParticles}
        particles={particles}
        particleColor={particleColor}
        showMetricsBars={showMetricsBars}
        metricsRef={metricsRef}
      />

      {cfg.stateLabel && (
        <p
          key={effectiveState}
          className="animate-fade-in text-xs text-zinc-400 tabular-nums transition-opacity duration-300"
        >
          {label ?? effectiveState}
        </p>
      )}
    </div>
  );
}
