export const lipPresets = ["rose", "peach", "cocoa"] as const;
export type LipPreset = typeof lipPresets[number];

export function isLipPreset(value: unknown): value is LipPreset {
  return typeof value === "string" && (lipPresets as readonly string[]).includes(value);
}

export function lipPresetUrl(id: LipPreset) {
  return `/avatar/lips/${id}.webp`;
}
