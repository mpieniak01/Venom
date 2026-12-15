"use client";

import { useEffect, useState } from "react";
import { Check, ImagePlus, X } from "lucide-react";
import { irisAtlas } from "@/lib/avatar/iris-presets";
import { skinPresets, skinPresetUrl, type AvatarAppearance } from "@/lib/avatar/model-library";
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

export async function loadAvatarTexture(file: File | string) {
  if (typeof file === "string") {
    const image = new Image();
    image.src = file;
    await image.decode();
    return image;
  }
  const cached = decoded.get(file)?.deref();
  if (cached) return cached;
  const image = await decodeTexture(file);
  decoded.set(file, new WeakRef(image));
  return image;
}

export function useSkinTexture(file?: File | string) {
  const [loaded, setLoaded] = useState<{ file: File | string; image?: HTMLImageElement }>();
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

export function TextureGallery<Preset extends string>({ presets, selected, onSelect, imageUrl, region }: Readonly<{
  presets: readonly Preset[];
  selected?: Preset;
  onSelect: (id: Preset) => void;
  imageUrl: (id: Preset) => string;
  region: "iris" | "lips" | "skin";
}>) {
  const t = useTranslation();
  const iris = region === "iris";
  const names = { iris: "irisNames", lips: "lipNames", skin: "skinNames" } as const;
  return (
    <fieldset className="space-y-2">
      <legend className="text-xs text-[color:var(--text-secondary)]">{t("avatar.irisLibrary")}</legend>
      <div className={region === "skin" ? "grid grid-cols-2 gap-1.5" : "grid grid-cols-3 gap-1.5"}>
        {presets.map(id => (
          <button type="button" key={id} aria-pressed={id === selected} onClick={() => onSelect(id)}
            className="relative flex cursor-pointer flex-col items-center gap-1 rounded-xl border border-[color:var(--ui-border)] bg-black/10 px-1 py-2 text-xs hover:bg-white/10 focus-visible:ring-2 aria-pressed:border-[color:var(--accent)] aria-pressed:bg-cyan-400/10">
            <span aria-hidden="true" className={iris ? "size-10 rounded-full ring-1 ring-white/25" : "h-10 w-14 rounded-lg ring-1 ring-white/25"} style={{
              backgroundImage: `url(${imageUrl(id)})`,
              backgroundSize: iris ? irisAtlas.backgroundSize : "cover",
              backgroundPosition: iris ? irisAtlas.backgroundPosition : "center",
            }} />
            <span className="max-w-full break-words">{t(`avatar.${names[region]}.${id}`)}</span>
            {id === selected && <Check className="absolute right-1 top-1 size-4 text-[color:var(--accent)]" aria-hidden="true" />}
          </button>
        ))}
      </div>
    </fieldset>
  );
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
  const { mode, color, texture, skinPreset } = appearance;
  const customSelected = mode === "texture" && !skinPreset;
  function choose(value: string) {
    setUploadError(false);
    onChange({ ...appearance, mode: mode === "natural" ? "natural" : "color", color: value });
  }
  function uploadTexture(file: File) {
    return operation.run(async () => {
      setUploadError(false);
      try {
        await loadAvatarTexture(file);
        onChange({ ...appearance, mode: "texture", skinPreset: undefined, texture: file });
      } catch { setUploadError(true); }
    });
  }

  return (
    <fieldset className="space-y-2 disabled:opacity-50" disabled={disabled}>
      <legend className="mb-2 text-sm font-medium">{t("avatar.skin")}</legend>
      <div className="flex items-center justify-between gap-1">
        {shades.map((shade) => {
          const selected = (mode === "color" || mode === "natural") && color === shade;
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
          aria-pressed={mode === "color"} onClick={() => {
            setUploadError(false);
            onChange({ ...appearance, mode: "color" });
          }}>{color.toUpperCase()}</Button>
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
      <TextureGallery region="skin" presets={skinPresets} imageUrl={skinPresetUrl}
        selected={mode === "texture" ? skinPreset : undefined}
        onSelect={(preset) => {
          setUploadError(false);
          onChange({ ...appearance, mode: "texture", skinPreset: preset });
        }} />
      {texture && (
        <div className="flex items-center gap-1">
          <Button className="min-w-0 flex-1" size="sm" variant={customSelected ? "primary" : "secondary"}
            title={texture.name} aria-pressed={customSelected} onClick={() => {
              setUploadError(false);
              onChange({ ...appearance, mode: "texture", skinPreset: undefined });
            }}>
            <span className="truncate">{texture.name}</span>
          </Button>
          <Button size="sm" variant="ghost" icon aria-label={t("avatar.removeTexture")} title={t("avatar.removeTexture")}
            onClick={() => onChange({ ...appearance, texture: undefined, mode: customSelected ? "original" : mode })}>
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
