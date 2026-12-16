import { statusTone } from "@/lib/status";
import type { AvatarEffectSettings } from "@/lib/avatar/effect-presets";
import type { AvatarAppearance, AvatarFaceRegion, AvatarFaceRegions } from "@/lib/avatar/model-library";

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
  material: AvatarAppearance["mode"];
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

// A/B previews share the same base and strength, without changing the saved appearance.
export function avatarLayers(appearance: AvatarAppearance, hasEffect: boolean, comparing: boolean) {
  const available = hasEffect || comparing;
  const material = appearance.mode === "neural" && !available ? "clay" : appearance.mode;
  const overlay = material !== "neural" && available && (comparing || !!appearance.overlay);
  const strength = comparing ? appearance.overlayStrength || 0.75 : appearance.overlayStrength ?? 0.75;
  const overlayStrength = overlay ? strength : 0;
  return { material, overlay, overlayStrength, showEffect: material === "neural" || overlay };
}

export function avatarStageEffects({ material, overlayStrength, visible, comparison, picking, state }: Readonly<{
  material: AvatarDisplay["material"];
  overlayStrength: number;
  visible: boolean;
  comparison?: { playing: boolean };
  picking: boolean;
  state: AvatarState;
}>) {
  return {
    material: !visible && material === "neural" ? "original" as const : material,
    dimLighting: !visible,
    keepNeuralFraming: !visible && material === "neural",
    overlayStrength: visible ? overlayStrength : 0,
    compareEffects: !!comparison,
    playComparedEffects: comparison?.playing,
    sourcePicking: picking && state !== "OFFLINE",
  };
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

export function animateAvatarFace(display: AvatarPose & Pick<AvatarDisplay, "getSpeechJaw">, elapsed: number, reducedMotion: boolean) {
  const resting = display.state === "IDLE" || display.state === "OFFLINE";
  return {
    jaw: display.jaw ?? (display.state === "SPEAKING" && !reducedMotion
      ? display.getSpeechJaw?.() ?? (0.5 + 0.5 * Math.sin(elapsed * 21)) * 0.8
      : 0),
    blink: display.blink ?? (resting || reducedMotion ? 0 : Math.max(0, 1 - Math.abs(elapsed % 5.1 - 4.8) / 0.12)),
  };
}
