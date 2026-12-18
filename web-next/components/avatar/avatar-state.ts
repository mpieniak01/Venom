import { statusTone } from "@/lib/status";
import type { AvatarEffectSettings } from "@/lib/avatar/effect-presets";
import type { AvatarAppearance, AvatarFaceRegion, AvatarFaceRegions, AvatarView } from "@/lib/avatar/model-library";

export const avatarStates = {
  IDLE: { color: 0x47a7a5, activity: 0.24, tempo: 0.25 },
  LISTENING: { color: 0x34e6d6, activity: 0.75, tempo: 0.7 },
  THINKING: { color: 0x49cfff, activity: 1, tempo: 1.2 },
  SPEAKING: { color: 0x5ef9e8, activity: 0.95, tempo: 1.5 },
  SWARM: { color: 0xa67aff, activity: 1, tempo: 1.8 },
  ERROR: { color: 0xff9b43, activity: 1, tempo: 2.1 },
  OFFLINE: { color: 0x536576, activity: 0, tempo: 0.1 },
} as const;

export type AvatarState = keyof typeof avatarStates;

// Keep the full-size Studio palette unchanged. At chat scale, distinguish
// a calm teal sweep, a cyan listening cue and a warmer mint speaking cue.
const conversationLights = {
  ...avatarStates,
  IDLE: { color: 0x54c5c6, activity: 0.46, tempo: 0.42 },
  LISTENING: { color: 0x29ddff, activity: 0.76, tempo: 0.72 },
  THINKING: { color: 0x609aff, activity: 1, tempo: 1.2 },
  SPEAKING: { color: 0x67ffce, activity: 0.95, tempo: 1.5 },
};

export function avatarLighting(state: AvatarState, compact: boolean) {
  return compact ? conversationLights[state] : avatarStates[state];
}

export function chatAvatarState(
  messages: readonly { role: "user" | "assistant"; status?: string | null; policyBlocked?: boolean }[],
  busy: boolean,
): AvatarState {
  if (busy) return "THINKING";
  const latest = messages.at(-1);
  if (latest?.role === "assistant" &&
    (latest.policyBlocked || latest.status === "LOST" || statusTone(latest.status) === "danger")) {
    return "ERROR";
  }
  return "IDLE";
}

export type AvatarPose = { state: AvatarState; jaw: number | null; blink: number | null };
export type AvatarFront = "+Z" | "+X" | "−Z" | "−X";
export type AvatarFaceSupport = Record<AvatarFaceRegion, boolean> & { sclera?: boolean };
export type AvatarDisplay = AvatarPose & AvatarEffectSettings & {
  front: AvatarFront;
  view?: AvatarView;
  material: AvatarAppearance["mode"];
  effectMode?: NonNullable<AvatarAppearance["effectMode"]> | "off";
  dimLighting?: boolean;
  keepNeuralFraming?: boolean;
  skinColor?: string;
  skinTexture?: HTMLImageElement;
  face?: AvatarFaceRegions<HTMLImageElement>;
  overlayStrength?: number;
  compareEffects?: boolean;
  playComparedEffects?: boolean;
  sourcePicking?: boolean;
  getSpeechJaw?: () => number | undefined;
};
export type AvatarBrowserApi = { update: (patch: Partial<AvatarPose>) => void };

export const initialAvatarPose: AvatarPose = { state: "IDLE", jaw: null, blink: null };

// Profiles created before independent layers keep the original shading and lighting.
export function avatarEffectMode(appearance: AvatarAppearance) {
  return appearance.effectMode ?? "legacy";
}

export function avatarLayers(appearance: AvatarAppearance, hasEffect: boolean, comparing: boolean) {
  const mode = avatarEffectMode(appearance);
  const legacyNeural = mode === "legacy" && appearance.mode === "neural";
  const available = hasEffect || comparing;
  const showEffect = available && (comparing || legacyNeural || !!appearance.overlay);
  const full = showEffect && (legacyNeural || mode === "full");
  const overlay = showEffect && !full;
  const base = legacyNeural && !available ? "clay" : appearance.mode;
  return {
    material: full ? "neural" : base,
    effectMode: showEffect || mode === "legacy" ? mode : "off",
    overlay,
    overlayStrength: overlay ? appearance.overlayStrength ?? 0.75 : 0,
    showEffect,
  } as const;
}

export function avatarStageEffects({
  material, baseMaterial, effectMode = "legacy", overlayStrength, visible, comparison, picking, state,
}: Readonly<{
  material: AvatarDisplay["material"];
  baseMaterial?: AvatarDisplay["material"];
  effectMode?: NonNullable<AvatarDisplay["effectMode"]>;
  overlayStrength: number;
  visible: boolean;
  comparison?: { playing: boolean };
  picking: boolean;
  state: AvatarState;
}>) {
  const legacy = effectMode === "legacy";
  const hidePortrait = !visible && (legacy || effectMode === "full") && material === "neural";
  const hiddenMaterial = legacy ? "original" : baseMaterial ?? material;
  const activeMode = visible && (effectMode !== "overlay" || overlayStrength > 0) ? effectMode : "off";
  return {
    material: hidePortrait ? hiddenMaterial : material,
    effectMode: activeMode,
    dimLighting: !visible || (!legacy && effectMode !== "full"),
    keepNeuralFraming: hidePortrait,
    overlayStrength: visible ? overlayStrength : 0,
    compareEffects: !!comparison,
    playComparedEffects: comparison?.playing,
    sourcePicking: picking && activeMode !== "off" && state !== "OFFLINE",
  } as const;
}

function updateWeight(input: unknown, current: number | null) {
  if (input === null) return null;
  return typeof input === "number" && Number.isFinite(input)
    ? Math.max(0, Math.min(1, input))
    : current;
}

export function updateAvatarPose(current: AvatarPose, patch: unknown): AvatarPose {
  if (typeof patch !== "object" || patch === null) return current;
  const { state, jaw, blink } = patch as Record<string, unknown>;
  return {
    state: typeof state === "string" && Object.hasOwn(avatarStates, state)
      ? state as AvatarState
      : current.state,
    jaw: updateWeight(jaw, current.jaw),
    blink: updateWeight(blink, current.blink),
  };
}

function speechJaw(display: Pick<AvatarDisplay, "getSpeechJaw">, elapsed: number) {
  return display.getSpeechJaw?.() ?? (0.5 + 0.5 * Math.sin(elapsed * 21)) * 0.8;
}

const blinkPeriod = 5.1;
const blinkPeak = 4.8;
const blinkHalfWidth = 0.12;

// Wake just before the next blink when nothing else moves.
export function studioBlinkDelay(elapsed: number) {
  const phase = elapsed % blinkPeriod;
  const start = blinkPeak - blinkHalfWidth;
  if (phase < start) return (start - phase) * 1000;
  if (phase < blinkPeak + blinkHalfWidth) return 0;
  return (blinkPeriod + start - phase) * 1000;
}

export function animateAvatarFace(
  display: AvatarPose & Pick<AvatarDisplay, "getSpeechJaw">, elapsed: number, reducedMotion: boolean,
  conversationBlink?: number,
) {
  // Studio sliders are absolute. In chat they define the pose between speech and blinks.
  if (conversationBlink !== undefined) {
    const lids = display.blink ?? 0;
    return {
      jaw: display.state === "SPEAKING" && !reducedMotion ? speechJaw(display, elapsed) : display.jaw ?? 0,
      blink: lids + (1 - lids) * conversationBlink,
    };
  }
  const resting = display.state === "IDLE" || display.state === "OFFLINE";
  return {
    jaw: display.jaw ?? (display.state === "SPEAKING" && !reducedMotion
      ? speechJaw(display, elapsed)
      : 0),
    blink: display.blink ?? (resting || reducedMotion ? 0
      : Math.max(0, 1 - Math.abs(elapsed % blinkPeriod - blinkPeak) / blinkHalfWidth)),
  };
}
