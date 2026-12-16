"use client";

import { Rows2, Rows3 } from "lucide-react";
import { useSyncExternalStore } from "react";
import { useTranslation } from "@/lib/i18n";
import { useTheme } from "@/lib/theme";
import { normalizeUiStyle } from "@/lib/ui-style";

const subscribe = () => () => {};

export function UiStylePicker({ showLabel = false }: Readonly<{ showLabel?: boolean }>) {
  const { uiStyle, setUiStyle } = useTheme();
  const t = useTranslation();
  const mounted = useSyncExternalStore(subscribe, () => true, () => false);
  const current = mounted ? uiStyle : "classic";
  const Icon = current === "compact" ? Rows3 : Rows2;
  const label = t("theme.style.label");
  const value = t(`theme.style.${current}`);

  return (
    <label className="ui-style-picker" title={`${label} · ${value}`}>
      <Icon aria-hidden size={18} />
      {showLabel && <span aria-hidden>{value}</span>}
      <select
        aria-label={label}
        data-testid="ui-style-picker"
        value={current}
        onChange={event => setUiStyle(normalizeUiStyle(event.target.value))}
      >
        <option value="classic">{t("theme.style.classic")}</option>
        <option value="compact">{t("theme.style.compact")}</option>
      </select>
    </label>
  );
}
