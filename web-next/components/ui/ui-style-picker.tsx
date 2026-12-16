"use client";

import { Rows2, Rows3 } from "lucide-react";
import { useSyncExternalStore } from "react";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select";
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
    <Select value={current} onValueChange={value => setUiStyle(normalizeUiStyle(value))}>
      <SelectTrigger
        className="ui-preference-picker"
        aria-label={label}
        aria-description={value}
        title={`${label} · ${value}`}
        data-testid="ui-style-picker"
        data-style={current}
      >
        {showLabel ? <strong>{value}</strong> : <Icon aria-hidden size={18} />}
      </SelectTrigger>
      <SelectContent className="ui-preference-menu" aria-label={label} align="start" collisionPadding={8}>
        <SelectItem value="classic" data-testid="ui-style-option-classic">{t("theme.style.classic")}</SelectItem>
        <SelectItem value="compact" data-testid="ui-style-option-compact">{t("theme.style.compact")}</SelectItem>
      </SelectContent>
    </Select>
  );
}
