"use client";

import { useSyncExternalStore } from "react";
import { Palette } from "lucide-react";
import { PreferenceSelect } from "@/components/ui/preference-select";
import { SelectItem } from "@/components/ui/select";
import { useTheme } from "@/lib/theme";
import { useTranslation } from "@/lib/i18n";
import { DEFAULT_THEME, THEME_REGISTRY, isThemeId } from "@/lib/theme-registry";

export function ThemeSwitcher({
  compact = false,
}: Readonly<{
  compact?: boolean;
}>) {
  const { theme, setTheme, availableThemes } = useTheme();
  const t = useTranslation();
  const mounted = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  );

  const current = mounted ? theme : DEFAULT_THEME;
  const currentLabel = t(`${THEME_REGISTRY[current].translationKey}.short`);

  return (
    <PreferenceSelect
      value={current}
      onValueChange={(next) => {
        if (isThemeId(next)) {
          setTheme(next);
        }
      }}
      label={t("theme.label")}
      currentLabel={currentLabel}
      testId="topbar-theme-switcher"
      trigger={
        <>
          <Palette className="size-4 shrink-0 text-[color:var(--primary)]" aria-hidden />
          {!compact && (
            <span>{t("theme.label")} {currentLabel}</span>
          )}
        </>
      }
    >
      {availableThemes.map((themeId) => {
        const key = THEME_REGISTRY[themeId].translationKey;
        return (
          <SelectItem key={themeId} value={themeId} data-testid={`theme-option-${themeId}`}>
            <span className="block">{t(`${key}.short`)}</span>
            <span className="block text-xs font-normal text-[color:var(--text-secondary)]">
              {t(`${key}.description`)}
            </span>
          </SelectItem>
        );
      })}
    </PreferenceSelect>
  );
}
