"use client";

import { useId, useState } from "react";
import { Check, ImagePlus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useTranslation } from "@/lib/i18n";
import { irisPresets, irisPresetUrl } from "@/lib/avatar/iris-presets";
import { lipPresets, lipPresetUrl } from "@/lib/avatar/lip-presets";
import {
  avatarFaceAppearance,
  type AvatarFaceAppearance,
  type AvatarFaceRegion,
  type AvatarFaceRegions,
} from "@/lib/avatar/model-library";
import { avatarTextureAccept, loadAvatarTexture, TextureGallery } from "./avatar-skin";
import type { useAvatarOperation } from "./use-avatar-operation";
import type { AvatarFaceSupport } from "./avatar-state";

const palettes = {
  iris: ["#6d825f", "#547984", "#827043", "#5a392d", "#938786"],
  lips: ["#a85f62", "#a74d54", "#be7c72", "#803d49", "#734b44"],
};

const modes = [
  { value: "original", label: "avatar.faceOriginal" },
  { value: "color", label: "avatar.faceColor" },
  { value: "texture", label: "avatar.faceTexture" },
] as const;

type FaceControlsProps = Readonly<{
  face?: AvatarFaceRegions;
  available?: Partial<AvatarFaceSupport>;
  disabled: boolean;
  failed?: Partial<Record<AvatarFaceRegion, boolean>>;
  onChange: (region: AvatarFaceRegion, value: AvatarFaceAppearance) => void;
  operation: ReturnType<typeof useAvatarOperation>;
}>;

function FaceRegionControls({ region, value, available, disabled, failed, onChange, operation }: Readonly<{
  region: AvatarFaceRegion;
  value: AvatarFaceAppearance;
  available?: boolean;
  disabled: boolean;
  failed?: boolean;
  onChange: FaceControlsProps["onChange"];
  operation: FaceControlsProps["operation"];
}>) {
  const t = useTranslation();
  const strengthId = useId();
  const [uploadError, setUploadError] = useState(false);
  const { mode, color, strength, texture } = value;
  const activePreset = region === "iris" ? value.irisPreset : value.lipPreset;
  const percent = Math.round(strength * 100);

  function change(patch: Partial<AvatarFaceAppearance>) {
    setUploadError(false);
    onChange(region, { ...value, ...patch });
  }

  function changeMode(mode: AvatarFaceAppearance["mode"]) {
    if (mode === "texture" && !texture && !activePreset) {
      change(region === "iris" ? { mode, irisPreset: "blue" } : { mode, lipPreset: "rose" });
      return;
    }
    change({ mode });
  }

  function uploadTexture(file: File) {
    return operation.run(async () => {
      setUploadError(false);
      try {
        await loadAvatarTexture(file);
        onChange(region, { ...value, mode: "texture", texture: file, irisPreset: undefined, lipPreset: undefined });
      } catch {
        setUploadError(true);
      }
    });
  }

  return (
    <fieldset className="space-y-2 disabled:opacity-50" disabled={disabled || available !== true}>
      <legend className="mb-1.5 text-sm font-medium">{t(region === "iris" ? "avatar.iris" : "avatar.lips")}</legend>
      <div className="flex flex-wrap gap-1">
        {modes.map(({ value: option, label }) => (
          <Button
            key={option}
            size="sm"
            variant={mode === option ? "primary" : "secondary"}
            aria-pressed={mode === option}
            onClick={() => changeMode(option)}
          >
            {t(label)}
          </Button>
        ))}
      </div>
      {available === false && (
        <p className="text-xs text-[color:var(--text-secondary)]">{t("avatar.faceUnavailable")}</p>
      )}
      {available === true && mode === "color" && (
        <div className="flex flex-wrap items-center gap-2">
          {palettes[region].map((shade) => (
            <button type="button" key={shade} aria-label={t("avatar.shade", { color: shade })}
              aria-pressed={color === shade} title={shade} style={{ backgroundColor: shade }}
              onClick={() => change({ color: shade })}
              className="grid size-7 cursor-pointer place-items-center rounded-full border border-white/25 aria-pressed:ring-2 aria-pressed:ring-white">
              {color === shade && <Check className="size-4 text-white drop-shadow-md" aria-hidden="true" />}
            </button>
          ))}
          <input type="color" value={color} aria-label={t("avatar.customColor")} title={t("avatar.customColor")}
            className="size-8 cursor-pointer rounded-lg border border-white/25 bg-transparent p-0.5"
            onChange={(event) => change({ color: event.currentTarget.value })} />
        </div>
      )}
      {available === true && mode === "texture" && (
        <>
          {region === "iris" ? (
            <TextureGallery region="iris" presets={irisPresets} imageUrl={irisPresetUrl}
              selected={value.irisPreset} onSelect={irisPreset => change({ irisPreset })} />
          ) : (
            <TextureGallery region="lips" presets={lipPresets} imageUrl={lipPresetUrl}
              selected={value.lipPreset} onSelect={lipPreset => change({ lipPreset })} />
          )}
          <label className="flex min-h-8 cursor-pointer items-center justify-center gap-1 rounded-full border border-[color:var(--ui-border)] px-2 text-xs focus-within:ring-2">
            <ImagePlus className="size-4" aria-hidden="true" />
            {t(texture ? "avatar.replaceTexture" : "avatar.addTexture")}
            <input type="file" className="sr-only" accept={avatarTextureAccept} onChange={(event) => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = "";
              if (file) void uploadTexture(file);
            }} />
          </label>
          {texture ? (
            <div className="flex min-w-0 items-center justify-between gap-1">
              <button type="button" title={texture.name} aria-pressed={!activePreset}
                className="cursor-pointer truncate rounded-lg border border-[color:var(--ui-border)] px-2 py-1 text-xs aria-pressed:border-[color:var(--accent)]"
                onClick={() => change({ irisPreset: undefined, lipPreset: undefined })}>
                {texture.name}
              </button>
              <Button size="sm" variant="ghost" icon aria-label={t("avatar.removeTexture")} title={t("avatar.removeTexture")}
                onClick={() => change({ texture: undefined })}>
                <X className="size-4" aria-hidden="true" />
              </Button>
            </div>
          ) : (
            <p className="text-xs text-[color:var(--text-secondary)]">{t("avatar.faceTextureHint")}</p>
          )}
          {(failed || uploadError) && (
            <p role="alert" className="text-xs text-amber-300">{t("avatar.textureError")}</p>
          )}
        </>
      )}
      {available === true && mode !== "original" && (
        <div>
          <label htmlFor={strengthId} className="flex justify-between gap-2 text-xs">
            {t("avatar.faceStrength")}
            <span aria-hidden="true">{percent}%</span>
          </label>
          <input id={strengthId} type="range" min={0} max={100} value={percent}
            onChange={(event) => change({ strength: event.currentTarget.valueAsNumber / 100 })}
            className="w-full accent-[color:var(--accent)]" />
        </div>
      )}
    </fieldset>
  );
}

export function AvatarFaceControls({ face, available, disabled, failed, onChange, operation }: FaceControlsProps) {
  const t = useTranslation();
  const iris = avatarFaceAppearance(face, "iris");
  const regions = ["iris", "lips"] as const;

  return (
    <>
      {available?.sclera && (
        <fieldset className="space-y-2 disabled:opacity-50" disabled={disabled}>
          <legend className="text-sm font-medium">{t("avatar.sclera")}</legend>
          <div className="flex flex-wrap gap-1">
            {(["auto", "white", "off"] as const).map(sclera => {
              const selected = (iris.sclera ?? "auto") === sclera;
              return (
                <Button key={sclera} size="sm" variant={selected ? "primary" : "secondary"}
                  aria-pressed={selected} onClick={() => onChange("iris", { ...iris, sclera })}>
                  {t(`avatar.scleraModes.${sclera}`)}
                </Button>
              );
            })}
          </div>
        </fieldset>
      )}
      {regions.map((region) => (
        <FaceRegionControls key={region} region={region} value={avatarFaceAppearance(face, region)}
          available={available?.[region]} failed={failed?.[region]} disabled={disabled}
          onChange={onChange} operation={operation} />
      ))}
    </>
  );
}
