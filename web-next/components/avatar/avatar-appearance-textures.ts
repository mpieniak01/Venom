"use client";

import { irisPresetUrl } from "@/lib/avatar/iris-presets";
import { lipPresetUrl } from "@/lib/avatar/lip-presets";
import { activeAvatarFace, avatarFaceAppearance, skinPresetUrl, type AvatarAppearance } from "@/lib/avatar/model-library";
import { useSkinTexture } from "./avatar-skin";
import type { AvatarDisplay } from "./avatar-state";

export function useAvatarAppearanceTextures(appearance: AvatarAppearance, material: AvatarDisplay["material"]) {
  const skinSource = appearance.skinPreset ? skinPresetUrl(appearance.skinPreset) : appearance.texture;
  const texture = useSkinTexture(material === "texture" ? skinSource : undefined);
  const face = activeAvatarFace(appearance);
  const iris = avatarFaceAppearance(face, "iris");
  const lips = avatarFaceAppearance(face, "lips");
  const irisSource = iris.irisPreset ? irisPresetUrl(iris.irisPreset) : iris.texture;
  const lipSource = lips.lipPreset ? lipPresetUrl(lips.lipPreset) : lips.texture;
  const irisTexture = useSkinTexture(iris.mode === "texture" ? irisSource : undefined);
  const lipTexture = useSkinTexture(lips.mode === "texture" ? lipSource : undefined);
  return {
    texture, face, iris, lips, irisTexture, lipTexture,
    skinTextureFailed: !!texture && !texture.image,
    faceTextureFailed: { iris: !!irisTexture && !irisTexture.image, lips: !!lipTexture && !lipTexture.image },
  };
}
