"use client";

import { useLanguage, useTranslation, type LanguageCode } from "@/lib/i18n";
import { isLanguageCode } from "@/lib/i18n/preferences";
import { PreferenceSelect } from "@/components/ui/preference-select";
import { SelectItem } from "@/components/ui/select";

const LANGUAGE_OPTIONS = [
  { code: "pl", name: "Polski" },
  { code: "en", name: "English" },
  { code: "de", name: "Deutsch" },
] as const;

function FlagIcon({ code }: Readonly<{ code: LanguageCode }>) {
  if (code === "pl") {
    return (
      <svg aria-hidden="true" viewBox="0 0 24 16" className="h-4 w-6 rounded-sm shadow-sm">
        <rect width="24" height="16" fill="#f4f4f5" />
        <rect y="8" width="24" height="8" fill="#d32f45" />
      </svg>
    );
  }
  if (code === "en") {
    return (
      <svg aria-hidden="true" viewBox="0 0 24 16" className="h-4 w-6 rounded-sm shadow-sm">
        <rect width="24" height="16" fill="#1f2a44" />
        <path
          d="M0 1.5L22.5 16H24v-1.5L1.5 0H0v1.5zM24 1.5L1.5 16H0v-1.5L22.5 0H24v1.5z"
          fill="#f4f4f5"
        />
        <path
          d="M10 0h4v16h-4V0zM0 6h24v4H0V6z"
          fill="#f04b59"
        />
      </svg>
    );
  }
  return (
    <svg aria-hidden="true" viewBox="0 0 24 16" className="h-4 w-6 rounded-sm shadow-sm">
      <rect width="24" height="16" fill="#000" />
      <rect y="5.33" width="24" height="5.34" fill="#dd0000" />
      <rect y="10.67" width="24" height="5.33" fill="#ffce00" />
    </svg>
  );
}

export function LanguageSwitcher({
  compact = false,
}: Readonly<{
  compact?: boolean;
}>) {
  const { language, setLanguage } = useLanguage();
  const t = useTranslation();
  const current = LANGUAGE_OPTIONS.find(option => option.code === language) ?? LANGUAGE_OPTIONS[0];

  return (
    <PreferenceSelect
      value={current.code}
      onValueChange={value => {
        if (isLanguageCode(value)) setLanguage(value);
      }}
      label={t("common.switchLanguage")}
      currentLabel={current.name}
      testId="topbar-language-switcher"
      trigger={
        <>
          <FlagIcon code={current.code} />
          {!compact && <span>{current.code.toUpperCase()}</span>}
        </>
      }
    >
      {LANGUAGE_OPTIONS.map(({ code, name }) => (
        <SelectItem key={code} value={code}>
          <span className="flex items-center gap-2"><FlagIcon code={code} />{name}</span>
        </SelectItem>
      ))}
    </PreferenceSelect>
  );
}
