"use client";

import { useEffect, useState } from "react";
import { Check, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useTranslation } from "@/lib/i18n";
import {
  builtInAvatarEffects, resolveAvatarEffect, resolveAvatarEffectOrigin,
  type AvatarEffect, type AvatarEffectSettings, type AvatarEffectSource,
} from "@/lib/avatar/effect-presets";
import { assignAvatarEffect, readAvatarEffectLibrary, removeAvatarEffect, saveAvatarEffect } from "@/lib/avatar/model-library";
import type { useAvatarOperation } from "./use-avatar-operation";

export function useAvatarEffects(
  modelId: string | undefined, operation: ReturnType<typeof useAvatarOperation>, blocked: boolean,
) {
  const [library, setLibrary] = useState<Awaited<ReturnType<typeof readAvatarEffectLibrary>>>([builtInAvatarEffects, [], []]);
  const [status, setStatus] = useState<"loading" | "ready" | "unavailable">("loading");
  const [error, setError] = useState(false);
  const [syncError, setSyncError] = useState(false);
  const [effects, assignments, origins] = library;
  const effect = resolveAvatarEffect(effects, assignments, modelId, origins);

  useEffect(() => {
    let active = true;
    void readAvatarEffectLibrary().then((snapshot) => {
      if (!active) return;
      setLibrary(snapshot);
      setStatus("ready");
    }).catch(() => {
      if (active) setStatus("unavailable");
    });
    return () => { active = false; };
  }, []);

  async function refresh() {
    try {
      setLibrary(await readAvatarEffectLibrary());
      setStatus("ready");
      setSyncError(false);
    } catch {
      setSyncError(true);
      throw new Error("Could not refresh the effect library");
    }
  }

  function change(action: () => Promise<unknown>) {
    return operation.run(async () => {
      if (syncError || blocked) return false;
      setError(false);
      try { await action(); }
      catch {
        setError(true);
        return false;
      }
      await refresh().catch(() => undefined);
      return true;
    });
  }

  return {
    effects, effect, status, busy: operation.busy, error, syncError, refresh,
    canEdit: status === "ready" && !operation.busy && !syncError && !blocked,
    retry: () => operation.run(() => refresh().catch(() => undefined)),
    originFor: (id: string) => resolveAvatarEffectOrigin(origins, modelId, id),
    assign: (id: string, origin?: AvatarEffectSource | null) =>
      modelId ? change(() => assignAvatarEffect(modelId, id, origin)) : Promise.resolve(false),
    remove: (id: string) => change(() => removeAvatarEffect(id)),
    save: (name: string, settings: AvatarEffectSettings) =>
      modelId ? change(() => saveAvatarEffect(name, settings, modelId)) : Promise.resolve(false),
  };
}

export function avatarEffectLabel(effect: AvatarEffect, t: ReturnType<typeof useTranslation>) {
  switch (effect.id) {
    case "neural-horizontal": return t("avatar.effectHorizontal");
    case "neural-vertical": return t("avatar.effectVertical");
    case "surface-crystal": return t("avatar.effectCrystal");
    case "surface-eclipse": return t("avatar.effectEclipse");
    case "surface-cyber": return t("avatar.effectCyber");
    case "surface-lattice": return t("avatar.effectLattice");
    case "surface-nova": return t("avatar.effectNova");
    case "surface-hologram": return t("avatar.effectHologram");
    default: return effect.name;
  }
}

export function AvatarEffectLibrary({ library, modelName, settings, previewEffectId, comparing, onPreview, onApply }: Readonly<{
  library: ReturnType<typeof useAvatarEffects>;
  modelName: string | undefined;
  settings: AvatarEffectSettings;
  previewEffectId?: string;
  comparing: boolean;
  onPreview: (id: string) => void;
  onApply: () => void;
}>) {
  const t = useTranslation();
  const [name, setName] = useState("");
  const { effects, effect, status, busy, error, syncError } = library;
  const canEdit = library.canEdit && !comparing;
  const canRetry = status === "unavailable" || syncError;

  return (
    <section aria-label={t("avatar.effectsLibrary")} className="glass-panel space-y-3 p-4 sm:px-6 sm:py-5">
      <h2 className="heading-h3 leading-tight">{t("avatar.effectsLibrary")}</h2>
      <p className="text-xs text-[color:var(--text-secondary)]">
        {modelName ? t("avatar.effectTarget", { name: modelName }) : t("avatar.effectChooseModel")}
      </p>
      <ul className="grid max-h-60 gap-2 overflow-y-auto sm:grid-cols-2" aria-label={t("avatar.effectsLibrary")}
        aria-busy={status === "loading" || busy}>
        {effects.map((entry) => {
          const label = avatarEffectLabel(entry, t);
          return (
            <li key={entry.id} className="flex items-center gap-2">
              <Button className="min-w-0 flex-1 justify-start" size="sm" title={label}
                variant={previewEffectId === entry.id ? "primary" : "secondary"} aria-pressed={previewEffectId === entry.id}
                disabled={!canEdit || !modelName} onClick={() => onPreview(entry.id)}>
                <span className="truncate">{label}</span>
              </Button>
              {previewEffectId === entry.id && effect?.id !== entry.id && <Button size="sm" variant="ghost" icon
                className="size-9 shrink-0 p-0" disabled={!canEdit || !modelName}
                aria-label={t("avatar.saveModelEffect", { name: label })} title={t("avatar.saveModelEffect", { name: label })}
                onClick={async () => {
                  if (await library.assign(entry.id)) onApply();
                }}>
                <Check className="size-4" aria-hidden="true" />
              </Button>}
              <Button size="sm" variant="ghost" icon className="size-9 shrink-0 p-0" disabled={!canEdit}
                aria-label={t("avatar.effectRemove", { name: label })} title={t("avatar.effectRemove", { name: label })}
                onClick={() => void library.remove(entry.id)}>
                <Trash2 className="size-4" aria-hidden="true" />
              </Button>
            </li>
          );
        })}
      </ul>
      {status === "ready" && effects.length === 0 && <p className="text-sm">{t("avatar.effectsEmpty")}</p>}
      <form className="flex flex-wrap items-end gap-2" onSubmit={async (event) => {
        event.preventDefault();
        if (!canEdit || !modelName || !name.trim()) return;
        if (await library.save(name.trim(), settings)) {
          setName("");
          onApply();
        }
      }}>
        <label className="min-w-0 flex-1 basis-40 space-y-1 text-sm">
          <span>{t("avatar.effectName")}</span>
          <input value={name} onChange={(event) => setName(event.currentTarget.value)} maxLength={70} required
            disabled={!canEdit || !modelName}
            className="w-full rounded-xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-2 text-sm" />
        </label>
        <Button type="submit" variant="secondary" disabled={!canEdit || !modelName || !name.trim()}>
          {t("avatar.effectSave")}
        </Button>
      </form>
      {status === "unavailable" && <p role="alert" className="text-sm">{t("avatar.effectsUnavailable")}</p>}
      {error && <p role="alert" className="text-sm">{t("avatar.effectWriteError")}</p>}
      {status === "ready" && syncError && <p role="alert" className="text-sm">{t("avatar.effectRefreshError")}</p>}
      {canRetry && <Button size="sm" variant="secondary" disabled={busy} onClick={() => void library.retry()}>
        {t("avatar.retryRefresh")}
      </Button>}
    </section>
  );
}
