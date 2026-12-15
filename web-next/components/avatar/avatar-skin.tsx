"use client";

import { useEffect, useState } from "react";
import { Check, ImagePlus, X } from "lucide-react";
import type { AvatarAppearance } from "@/lib/avatar/model-library";
import { useTranslation } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import type { useAvatarOperation } from "./use-avatar-operation";

const shades = ["#f7d8c2", "#e7b796", "#c78c68", "#a96c48", "#754530", "#48291f"];
const imageTypes = ["image/jpeg", "image/png", "image/webp"];
export const avatarTextureAccept = imageTypes.join(",");
// Reuse a freshly validated image without keeping decoded bitmaps for the whole library.
const decoded = new WeakMap<File, WeakRef<HTMLImageElement>>();

async function decodeTexture(file: File) {
  if (!imageTypes.includes(file.type) || file.size > 12 * 1024 * 1024) throw new Error("Invalid texture");
  const image = new Image();
  const url = URL.createObjectURL(file);
  try {
    image.src = url;
    await image.decode();
    if (Math.max(image.naturalWidth, image.naturalHeight) > 4096) throw new Error("Texture too large");
    return image;
  } finally {
    URL.revokeObjectURL(url);
  }
}

export async function loadAvatarTexture(file: File) {
  const cached = decoded.get(file)?.deref();
  if (cached) return cached;
  const image = await decodeTexture(file);
  decoded.set(file, new WeakRef(image));
  return image;
}

export function useSkinTexture(file?: File) {
  const [loaded, setLoaded] = useState<{ file: File; image?: HTMLImageElement }>();
  useEffect(() => {
    if (!file) return;
    let active = true;
    void loadAvatarTexture(file).then(
      (image) => { if (active) setLoaded({ file, image }); },
      () => { if (active) setLoaded({ file }); },
    );
    return () => { active = false; };
  }, [file]);
  return loaded && loaded.file === file ? loaded : undefined;
}

export function AvatarSkin({ appearance, disabled, failed, saveFailed, onChange, operation }: Readonly<{
  appearance: AvatarAppearance;
  disabled: boolean;
  failed: boolean;
  saveFailed: boolean;
  onChange: (appearance: AvatarAppearance) => void;
  operation: ReturnType<typeof useAvatarOperation>;
}>) {
  const t = useTranslation();
  const [uploadError, setUploadError] = useState(false);
  const { mode, color, texture } = appearance;
  function choose(value: string) {
    setUploadError(false);
    onChange({ ...appearance, mode: "color", color: value });
  }
  function uploadTexture(file: File) {
    return operation.run(async () => {
      setUploadError(false);
      try {
        await loadAvatarTexture(file);
        onChange({ ...appearance, mode: "texture", texture: file });
      } catch { setUploadError(true); }
    });
  }

  return (
    <fieldset className="space-y-2 disabled:opacity-50" disabled={disabled}>
      <legend className="mb-2 text-sm font-medium">{t("avatar.skin")}</legend>
      <div className="flex items-center justify-between gap-1">
        {shades.map((shade) => {
          const selected = mode === "color" && color === shade;
          return (
            <button type="button" key={shade} aria-label={t("avatar.shade", { color: shade })}
              aria-pressed={selected} title={shade} style={{ backgroundColor: shade }} onClick={() => choose(shade)}
              className="grid size-7 cursor-pointer place-items-center rounded-full border border-white/25 aria-pressed:ring-2 aria-pressed:ring-white">
              {selected && <Check className="size-4 text-white drop-shadow-md" aria-hidden="true" />}
            </button>
          );
        })}
        <input type="color" value={color} aria-label={t("avatar.customColor")} title={t("avatar.customColor")}
          className="size-8 cursor-pointer rounded-lg border border-white/25 bg-transparent p-0.5"
          onChange={(event) => choose(event.currentTarget.value)} />
      </div>
      <div className="flex gap-2">
        <Button size="sm" variant={mode === "color" ? "primary" : "secondary"}
          aria-pressed={mode === "color"} onClick={() => choose(color)}>{color.toUpperCase()}</Button>
        <label className="flex flex-1 cursor-pointer items-center justify-center gap-1 rounded-full border border-[color:var(--ui-border)] px-2 text-xs focus-within:ring-2">
          <ImagePlus className="size-4" aria-hidden="true" />
          {t(texture ? "avatar.replaceTexture" : "avatar.addTexture")}
          <input type="file" className="sr-only" accept={avatarTextureAccept} onChange={(event) => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) void uploadTexture(file);
          }} />
        </label>
      </div>
      {texture && (
        <div className="flex items-center gap-1">
          <Button className="min-w-0 flex-1" size="sm" variant={mode === "texture" ? "primary" : "secondary"}
            title={texture.name} aria-pressed={mode === "texture"} onClick={() => onChange({ ...appearance, mode: "texture" })}>
            <span className="truncate">{texture.name}</span>
          </Button>
          <Button size="sm" variant="ghost" icon aria-label={t("avatar.removeTexture")} title={t("avatar.removeTexture")}
            onClick={() => onChange({ ...appearance, texture: undefined, mode: mode === "texture" ? "original" : mode })}>
            <X className="size-4" aria-hidden="true" />
          </Button>
        </div>
      )}
      <p className="text-xs text-[color:var(--text-secondary)]">{t("avatar.skinHint")}</p>
      {(saveFailed || failed || uploadError) && (
        <p role="alert" className="text-xs text-amber-300">{t(saveFailed ? "avatar.skinSaveError" : "avatar.textureError")}</p>
      )}
    </fieldset>
  );
}
