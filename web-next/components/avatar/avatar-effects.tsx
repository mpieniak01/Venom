"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useTranslation } from "@/lib/i18n";
import {
  builtInAvatarEffects, resolveAvatarEffect, resolveAvatarEffectOrigin,
  type AvatarEffect, type AvatarEffectSettings, type AvatarEffectSource,
} from "@/lib/avatar/effect-presets";
import { assignAvatarEffect, readAvatarEffectLibrary, removeAvatarEffect, saveAvatarEffect } from "@/lib/avatar/model-library";
import type { useAvatarOperation } from "./use-avatar-operation";

type EffectChangeCompletion = (currentModel: boolean) => void;

export function useAvatarEffects(
  modelId: string | undefined, operation: ReturnType<typeof useAvatarOperation>, blocked: boolean, localModel = true,
) {
  const [library, setLibrary] = useState<Awaited<ReturnType<typeof readAvatarEffectLibrary>>>([builtInAvatarEffects, [], []]);
  const [status, setStatus] = useState<"loading" | "ready" | "unavailable">("loading");
  const [error, setError] = useState(false);
  const [syncError, setSyncError] = useState(false);
  const pending = useRef<{ modelId: string | undefined; complete?: EffectChangeCompletion } | undefined>(undefined);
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
    } catch {
      setSyncError(true);
      throw new Error("Could not refresh the effect library");
    }
    setStatus("ready");
    setSyncError(false);
    const committed = pending.current;
    pending.current = undefined;
    committed?.complete?.(committed.modelId === modelId);
  }

  function change(action: () => Promise<unknown>, complete?: EffectChangeCompletion) {
    return operation.run(async () => {
      if (pending.current || syncError || blocked) return;
      setError(false);
      try { await action(); }
      catch {
        setError(true);
        return;
      }
      pending.current = { modelId, complete };
      await refresh().catch(() => undefined);
    });
  }

  return {
    localModel, effects, effect, status, busy: operation.busy, error, syncError, refresh,
    canEdit: status === "ready" && !operation.busy && !syncError && !blocked,
    retry: () => operation.run(() => refresh().catch(() => undefined)),
    originFor: (id: string) => resolveAvatarEffectOrigin(origins, modelId, id),
    assign: (id: string, complete: EffectChangeCompletion, origin?: AvatarEffectSource | null) =>
      modelId ? change(() => assignAvatarEffect(modelId, id, origin), complete) : undefined,
    remove: (id: string) => change(() => removeAvatarEffect(id)),
    save: (name: string, settings: AvatarEffectSettings, complete: EffectChangeCompletion) =>
      modelId ? change(() => saveAvatarEffect(name, settings, modelId), complete) : undefined,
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

export function AvatarEffectLibrary({ externalEffect, library, modelName, settings, previewEffectId, comparing, onPreview, prepareAssignment }: Readonly<{
  externalEffect?: AvatarEffect;
  library: ReturnType<typeof useAvatarEffects>;
  modelName: string | undefined;
  settings: AvatarEffectSettings;
  previewEffectId?: string;
  comparing: boolean;
  onPreview: (id: string) => void;
  prepareAssignment: () => EffectChangeCompletion;
}>) {
  const t = useTranslation();
  const [name, setName] = useState("");
  const { effects, effect, status, busy, error, syncError } = library;
  const canEdit = library.canEdit && !comparing;
  const canRetry = status === "unavailable" || syncError;

  return (
    <section aria-label={t("avatar.effectsLibrary")} className="glass-panel @container/effects min-w-0 space-y-3 p-4 [overflow-wrap:anywhere]">
      <h2 className="heading-h3 leading-tight">{t("avatar.effectsLibrary")}</h2>
      <p className="text-xs text-[color:var(--text-secondary)]">
        {modelName ? t("avatar.effectTarget", { name: modelName }) : t("avatar.effectChooseModel")}
      </p>
      <ul className="grid max-h-80 gap-1 overflow-y-auto @min-[32rem]/effects:grid-cols-2" aria-label={t("avatar.effectsLibrary")}
        aria-busy={status === "loading" || busy}>
        {externalEffect && <li className="min-w-0">
          <Button size="sm" className="w-full justify-start" aria-pressed disabled>
            <span className="truncate">{avatarEffectLabel(externalEffect, t)}</span>
          </Button>
        </li>}
        {effects.map((entry) => {
          const label = avatarEffectLabel(entry, t);
          return (
            <li key={entry.id} className="flex min-w-0 items-center gap-1">
              <Button className="min-w-0 flex-1 justify-start" size="sm" title={label}
                variant={previewEffectId === entry.id ? "primary" : "secondary"} aria-pressed={previewEffectId === entry.id}
                disabled={!canEdit || !modelName} onClick={() => onPreview(entry.id)}>
                <span className="truncate">{label}</span>
              </Button>
              {library.localModel && previewEffectId === entry.id && effect?.id !== entry.id && <Button size="sm" variant="ghost" icon
                className="size-9 shrink-0 p-0" disabled={!canEdit || !modelName}
                aria-label={t("avatar.saveModelEffect", { name: label })} title={t("avatar.saveModelEffect", { name: label })}
                onClick={() => void library.assign(entry.id, prepareAssignment())}>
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
      {status === "ready" && !externalEffect && effects.length === 0 && <p className="text-sm">{t("avatar.effectsEmpty")}</p>}
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
        event.preventDefault();
        if (!library.localModel || !canEdit || !modelName || !name.trim()) return;
        const finish = prepareAssignment();
        void library.save(name.trim(), settings, (currentModel) => {
          setName("");
          finish(currentModel);
        });
      }}>
        <label className="min-w-0 flex-1 basis-32 space-y-1 text-sm">
          <span>{t("avatar.effectName")}</span>
          <input value={name} onChange={(event) => setName(event.currentTarget.value)} maxLength={70} required
            disabled={!library.localModel || !canEdit || !modelName}
            className="w-full rounded-xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-2 text-sm" />
        </label>
        <Button type="submit" size="sm" variant="secondary" disabled={!library.localModel || !canEdit || !modelName || !name.trim()}>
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
