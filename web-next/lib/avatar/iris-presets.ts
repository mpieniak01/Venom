export const irisPresets = [
  "brown", "brownlight", "green", "bluegreen", "grey", "ice", "lightblue", "blue", "deepblue",
] as const;
export type IrisPreset = typeof irisPresets[number];

export function isIrisPreset(value: unknown): value is IrisPreset {
  return typeof value === "string" && (irisPresets as readonly string[]).includes(value);
}

export function irisPresetUrl(id: IrisPreset) {
  return `/avatar/irises/${id}_eye.webp`;
}

// MakeHuman puts both eyes in one atlas. Sample the upper-right iris in
// both the thumbnail (top-left origin) and the shader (bottom-left origin).
const size = 1024, diameter = 230, left = 608, top = 189;
export const irisAtlas = {
  backgroundSize: `${100 * size / diameter}%`,
  backgroundPosition: `${100 * left / (size - diameter)}% ${100 * top / (size - diameter)}%`,
  u: left / size, v: 1 - (top + diameter) / size, scale: diameter / size,
};
