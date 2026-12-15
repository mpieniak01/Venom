"use client";

import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import {
  createHumanForgePreview,
  defaultHumanForgeParameters,
  humanForgeParameters,
  type HumanForgeParameters,
  type HumanForgePreview,
} from "@/lib/humanforge-engine";
import { maxAvatarNameLength, saveHumanForgeAvatar } from "@/lib/avatar/model-library";
import { useTranslation } from "@/lib/i18n";

const rangeClass = "w-full accent-[color:var(--primary)]";

function CreatorSlider({ label, min, max, step, value, onChange }: Readonly<{
  label: string;
  min: number;
  max: number;
  step: number;
  value: number;
  onChange: (value: number) => void;
}>) {
  const id = useId();
  return (
    <div className="space-y-1 text-sm">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={id}>{label}</label>
        <span aria-hidden="true" className="tabular-nums text-[color:var(--text-secondary)]">{value}</span>
      </div>
      <input id={id} className={rangeClass} type="range" min={min} max={max} step={step} value={value}
        onChange={(event) => onChange(event.currentTarget.valueAsNumber)} />
    </div>
  );
}

export function HumanForgeCreator() {
  const t = useTranslation();
  const router = useRouter();
  const canvas = useRef<HTMLCanvasElement>(null);
  const mounted = useRef(false);
  const [preview, setPreview] = useState<HumanForgePreview | null>(null);
  const [parameters, setParameters] = useState<HumanForgeParameters>(defaultHumanForgeParameters);
  const [jaw, setJaw] = useState(0);
  const [blink, setBlink] = useState(0);
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [previewError, setPreviewError] = useState(false);
  const [saveError, setSaveError] = useState(false);

  useEffect(() => {
    const target = canvas.current;
    if (!target) return;
    mounted.current = true;
    let active = true;
    let engine: HumanForgePreview | undefined;
    const initialize = async () => {
      if (!active) return;
      try {
        const instance = await createHumanForgePreview(target);
        if (!active) {
          instance.dispose();
          return;
        }
        engine = instance;
        setPreview(instance);
      } catch {
        if (active) setPreviewError(true);
      }
    };
    queueMicrotask(() => { void initialize(); });
    return () => {
      mounted.current = false;
      active = false;
      engine?.dispose();
    };
  }, []);

  useEffect(() => {
    const engine = preview;
    if (!engine) return;
    let active = true;
    const apply = async () => {
      try {
        await engine.update(parameters);
        if (active) setPreviewError(false);
      } catch {
        if (active) setPreviewError(true);
      }
    };
    void apply();
    return () => { active = false; };
  }, [parameters, preview]);

  useEffect(() => {
    preview?.setExpression(jaw / 100, blink / 100);
  }, [blink, jaw, preview]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!preview || !name.trim() || saving || previewError) return;
    setSaving(true);
    setSaveError(false);
    try {
      await preview.update(parameters);
      const file = await preview.exportGLB(name.trim());
      await saveHumanForgeAvatar(file);
      if (mounted.current) router.push("/avatar");
    } catch {
      if (!mounted.current) return;
      setSaveError(true);
      setSaving(false);
    }
  }

  return (
    <section aria-label={t("avatar.humanForge.title")}>
      <div className="grid items-start gap-6 @min-[54rem]/avatar:grid-cols-[minmax(0,1.5fr)_minmax(20rem,1fr)]">
        <div className="@min-[54rem]/avatar:sticky @min-[54rem]/avatar:top-4">
          <figure aria-label={t("avatar.preview")} aria-busy={!preview && !previewError}
            className="glass-panel aspect-square max-h-[72vh] min-h-64 @min-[54rem]/avatar:aspect-[5/4]">
            <canvas ref={canvas} className="absolute inset-0 h-full w-full" />
            {(!preview || previewError) && (
              <figcaption className="absolute inset-0 grid place-items-center p-4 text-center text-sm" role={previewError ? "alert" : "status"}>
                {t(previewError ? "avatar.humanForge.previewError" : "avatar.humanForge.loading")}
              </figcaption>
            )}
          </figure>
        </div>

        <form className="glass-panel min-w-0 space-y-5 p-4 sm:px-6 sm:py-5" onSubmit={(event) => void save(event)}>
          <fieldset disabled={!preview || saving} className="space-y-3">
            <legend className="heading-h3 mb-2 leading-tight">{t("avatar.humanForge.parametersTitle")}</legend>
            {humanForgeParameters.map(({ key, min, max, step, options }) => {
              const fieldLabel = t(`avatar.humanForge.parameter.${key}`);
              const update = (value: number) => setParameters((current) => ({ ...current, [key]: value }));
              if (options) {
                return (
                  <label key={key} className="block space-y-1 text-sm">
                    <span>{fieldLabel}</span>
                    <select value={parameters[key]} onChange={(event) => update(Number(event.currentTarget.value))}
                      className="w-full rounded-xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-2 text-sm">
                      {options.map((option, index) => (
                        <option key={option} value={index}>{t(`avatar.humanForge.option.${key}.${option}`)}</option>
                      ))}
                    </select>
                  </label>
                );
              }
              return (
                <CreatorSlider key={key} label={fieldLabel}
                  min={min} max={max} step={step} value={parameters[key]}
                  onChange={update} />
              );
            })}
            <Button type="button" size="sm" variant="ghost" onClick={() => setParameters(defaultHumanForgeParameters)}>
              {t("avatar.humanForge.reset")}
            </Button>
          </fieldset>

          <fieldset disabled={!preview || saving} className="space-y-3">
            <legend className="mb-2 font-semibold">{t("avatar.humanForge.expression")}</legend>
            <CreatorSlider label={t("avatar.humanForge.jaw")} min={0} max={100} step={1} value={jaw} onChange={setJaw} />
            <CreatorSlider label={t("avatar.humanForge.blink")} min={0} max={100} step={1} value={blink} onChange={setBlink} />
          </fieldset>

          <div className="space-y-3">
            <label className="block space-y-1 text-sm">
              <span>{t("avatar.humanForge.name")}</span>
              <input value={name} onChange={(event) => setName(event.currentTarget.value)} maxLength={maxAvatarNameLength}
                required disabled={saving}
                className="w-full rounded-xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-2 text-sm" />
            </label>
            <Button type="submit" disabled={!preview || !name.trim() || saving || previewError}>
              {t(saving ? "avatar.humanForge.saving" : "avatar.humanForge.save")}
            </Button>
            {saveError && <p role="alert" className="text-sm">{t("avatar.humanForge.saveError")}</p>}
          </div>
        </form>
      </div>
    </section>
  );
}
