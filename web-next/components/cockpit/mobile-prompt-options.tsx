"use client";

import { useEffect, type ReactNode } from "react";
import { Settings } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import type { SelectMenuOption } from "@/components/ui/select-menu";
import { useTranslation } from "@/lib/i18n";

export function MobilePromptOptions({
  open,
  onOpenChange,
  children,
}: Readonly<{
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: ReactNode;
}>) {
  const t = useTranslation();

  useEffect(() => {
    if (!open) return;
    const desktop = window.matchMedia?.("(min-width: 64rem)");
    if (!desktop) return;
    const closeOnDesktop = (event: MediaQueryListEvent) => {
      if (event.matches) onOpenChange(false);
    };
    desktop.addEventListener("change", closeOnDesktop);
    return () => desktop.removeEventListener("change", closeOnDesktop);
  }, [open, onOpenChange]);

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetTrigger asChild>
        <Button type="button" variant="outline" size="sm" className="min-h-11">
          <Settings className="h-4 w-4" aria-hidden="true" />
          {t("cockpit.mobile.promptOptions")}
        </Button>
      </SheetTrigger>
      <SheetContent side="bottom" aria-describedby={undefined} className="flex flex-col overflow-hidden bg-[color:var(--ui-menu-bg)] p-0">
        <SheetTitle className="shrink-0 border-b border-[color:var(--ui-border)] px-4 py-4 pr-14 text-base">
          {t("cockpit.mobile.promptOptions")}
        </SheetTitle>
        <div className="min-h-0 space-y-4 overflow-y-auto overscroll-contain px-4 pt-4 pb-[max(1rem,env(safe-area-inset-bottom))]">
          {children}
        </div>
      </SheetContent>
    </Sheet>
  );
}

export function MobilePromptSelect({
  label,
  value,
  options,
  placeholder,
  disabled,
  onChange,
}: Readonly<{
  label: string;
  value: string;
  options: readonly SelectMenuOption[];
  placeholder?: string;
  disabled?: boolean;
  onChange: (value: string) => void;
}>) {
  const seen = new Set<string>();
  const choices = options.filter((option) => {
    const key = option.value.trim();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  const selected = choices.some((option) => option.value === value) ? value : "";

  return (
    <label className="grid min-w-0 gap-1">
      <span className="text-sm text-[color:var(--text-secondary)]">{label}</span>
      <select
        className="min-h-11 w-full min-w-0 truncate rounded-xl border border-[color:var(--ui-border)] bg-[color:var(--ui-menu-bg)] px-3 text-base text-[color:var(--text-primary)] disabled:opacity-60"
        value={selected}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
      >
        {selected === "" && <option value="" disabled>{placeholder ?? "—"}</option>}
        {choices.map((option) => (
          <option key={option.value} value={option.value} disabled={option.disabled}>
            {option.label ?? option.value}
          </option>
        ))}
      </select>
    </label>
  );
}
