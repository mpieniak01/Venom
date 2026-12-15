"use client";

import { Columns2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useTranslation } from "@/lib/i18n";
import type { AvatarEffect } from "@/lib/avatar/effect-presets";
import { avatarEffectLabel } from "./avatar-effects";

export type AvatarComparison = { modelId: string; A: string; B: string; active: "A" | "B"; playing: boolean };

export function AvatarComparisonControls({ effects, comparison, disabled, onStart, onChange, onClose, onAssign }: Readonly<{
  effects: readonly AvatarEffect[];
  comparison: AvatarComparison | undefined;
  disabled: boolean;
  onStart: () => void;
  onChange: (comparison: AvatarComparison) => void;
  onClose: () => void;
  onAssign: (id: string) => void;
}>) {
  const t = useTranslation();
  const sides = ["A", "B"] as const;
  if (!comparison) {
    return (
      <Button size="sm" variant="secondary" disabled={disabled || effects.length < 2} onClick={onStart}>
        <Columns2 className="size-4" aria-hidden="true" />
        {t("avatar.effectCompare")}
      </Button>
    );
  }
  return (
    <section aria-label={t("avatar.effectCompare")} className="glass-panel space-y-3 p-4 sm:px-6 sm:py-5">
      <div className="grid gap-3 sm:grid-cols-2">
        {sides.map((side) => {
          const other = side === "A" ? "B" : "A";
          return (
            <div key={side} className="flex items-end gap-2">
              <label className="min-w-0 flex-1 space-y-1 text-sm">
                <span>{t("avatar.effectVariant", { side })}</span>
                <select
                  className="w-full rounded-xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-2 text-sm"
                  disabled={disabled} value={comparison[side]}
                  onChange={(event) => onChange({ ...comparison, [side]: event.currentTarget.value, active: side })}
                >
                  {effects.map((effect) => (
                    <option key={effect.id} value={effect.id} disabled={effect.id === comparison[other]}>
                      {avatarEffectLabel(effect, t)}
                    </option>
                  ))}
                </select>
              </label>
              <Button size="sm" aria-pressed={comparison.active === side} disabled={disabled}
                variant={comparison.active === side ? "primary" : "secondary"}
                onClick={() => onChange({ ...comparison, active: side })}>
                {t("avatar.effectShowVariant", { side })}
              </Button>
            </div>
          );
        })}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={disabled} onClick={() => onAssign(comparison[comparison.active])}>
          {t("avatar.effectAssignVariant", { side: comparison.active })}
        </Button>
        <Button size="sm" variant="secondary" disabled={disabled} aria-pressed={comparison.playing}
          onClick={() => onChange({ ...comparison, playing: !comparison.playing })}>
          {t(comparison.playing ? "avatar.effectComparePause" : "avatar.effectComparePlay")}
        </Button>
        <Button size="sm" variant="secondary" disabled={disabled} onClick={onClose}>
          {t("avatar.effectCloseComparison")}
        </Button>
      </div>
    </section>
  );
}
