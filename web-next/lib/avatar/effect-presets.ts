export type AvatarEffectSource = {
  /** Position in the resting, normalized model before applying its front rotation. */
  point: [number, number, number];
  meshIndex?: number;
  triangle?: [number, number, number];
  barycentric?: [number, number, number];
};

export type AvatarEffectSettings = {
  tint?: string;
  surface?: "crystal" | "eclipse" | "cyber" | "lattice" | "nova" | "hologram";
  origin?: AvatarEffectSource;
  direction: "horizontal" | "vertical";
  gradation: number;
  density: number;
  glow: number;
  speed: number;
};

export type AvatarEffect = AvatarEffectSettings & { id: string; name: string };
export type AvatarEffectAssignment = { modelId: string; effectId: string };
export type AvatarEffectOrigin = AvatarEffectAssignment & { origin: AvatarEffectSource };

const initialSettings = { density: 0.58, glow: 0.7, speed: 0.4 };

export const horizontalAvatarEffect: AvatarEffect = {
  id: "neural-horizontal", name: "Neural horizontal", direction: "horizontal", gradation: 0, ...initialSettings,
};

export const verticalAvatarEffect: AvatarEffect = {
  id: "neural-vertical", name: "Neural vertical", direction: "vertical", gradation: 1, ...initialSettings,
};

export const portraitAvatarEffects: AvatarEffect[] = [
  {
    id: "surface-cyber", name: "Cybernetic mask", surface: "cyber", direction: "horizontal",
    density: 0.78, glow: 0.78, speed: 0.32, gradation: 0.65,
  },
  {
    id: "surface-lattice", name: "Sapphire mesh", surface: "lattice", direction: "vertical",
    density: 0.72, glow: 0.82, speed: 0.24, gradation: 0.7,
  },
  {
    id: "surface-nova", name: "Supernova", surface: "nova", direction: "horizontal",
    density: 0.82, glow: 0.84, speed: 0.34, gradation: 0.68,
  },
];

export const hologramAvatarEffect: AvatarEffect = {
  id: "surface-hologram", name: "Blue hologram", surface: "hologram", direction: "vertical",
  density: 0.76, glow: 0.81, speed: 0.25, gradation: 0.66,
};

export const cinematicAvatarEffects: AvatarEffect[] = [
  {
    id: "surface-crystal", name: "Silver dust", surface: "crystal", direction: "vertical",
    density: 0.87, glow: 0.82, speed: 0.28, gradation: 0.6,
  },
  {
    id: "surface-eclipse", name: "Eclipse", surface: "eclipse", direction: "vertical",
    density: 0.78, glow: 0.86, speed: 0.27, gradation: 0.68,
  },
  ...portraitAvatarEffects,
  hologramAvatarEffect,
];

export const builtInAvatarEffects = [horizontalAvatarEffect, verticalAvatarEffect, ...cinematicAvatarEffects];

// Older snapshots only stored shader settings. Keep the saved values even when the preset has changed.
export function restoredAvatarEffect(settings: AvatarEffectSettings & Partial<Pick<AvatarEffect, "id" | "name">>): AvatarEffect {
  const id = settings.id ?? (settings.surface ? `surface-${settings.surface}` : `neural-${settings.direction}`);
  const name = settings.name ?? builtInAvatarEffects.find(entry => entry.id === id)?.name ?? id;
  return { ...settings, id, name };
}

export function resolveAvatarEffectOrigin(
  origins: readonly AvatarEffectOrigin[], modelId: string | undefined, effectId: string | undefined,
) {
  return origins.find((entry) => entry.modelId === modelId && entry.effectId === effectId)?.origin;
}

export function resolveAvatarEffect(
  effects: readonly AvatarEffect[], assignments: readonly AvatarEffectAssignment[], modelId: string | undefined,
  origins: readonly AvatarEffectOrigin[] = [],
) {
  if (!modelId) return undefined;
  const assignedId = assignments.find((assignment) => assignment.modelId === modelId)?.effectId;
  const defaultId = horizontalAvatarEffect.id;
  const effect = effects.find(({ id }) => id === assignedId) ?? effects.find(({ id }) => id === defaultId) ?? effects[0];
  const origin = resolveAvatarEffectOrigin(origins, modelId, effect?.id);
  return effect && origin ? { ...effect, origin } : effect;
}
