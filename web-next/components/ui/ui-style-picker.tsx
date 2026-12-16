"use client";

import { Rows2, Rows3 } from "lucide-react";
import { useSyncExternalStore } from "react";
import { PreferenceSelect } from "@/components/ui/preference-select";
import { SelectItem } from "@/components/ui/select";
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
    <PreferenceSelect
      value={current}
      onValueChange={value => setUiStyle(normalizeUiStyle(value))}
      label={label}
      currentLabel={value}
      testId="ui-style-picker"
      style={current}
      trigger={showLabel ? <span>{value}</span> : <Icon aria-hidden size={16} />}
    >
      <SelectItem value="classic" data-testid="ui-style-option-classic">{t("theme.style.classic")}</SelectItem>
      <SelectItem value="compact" data-testid="ui-style-option-compact">{t("theme.style.compact")}</SelectItem>
    </PreferenceSelect>
  );
}
