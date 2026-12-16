"use client";

import type { ReactNode } from "react";
import { Select, SelectContent, SelectTrigger } from "@/components/ui/select";

export function PreferenceSelect({
  value,
  onValueChange,
  label,
  currentLabel,
  testId,
  style,
  trigger,
  children,
}: Readonly<{
  value: string;
  onValueChange: (value: string) => void;
  label: string;
  currentLabel: string;
  testId: string;
  style?: string;
  trigger: ReactNode;
  children: ReactNode;
}>) {
  return (
    <Select value={value} onValueChange={onValueChange}>
      <SelectTrigger
        className="ui-preference-picker"
        aria-label={label}
        aria-description={currentLabel}
        title={`${label} · ${currentLabel}`}
        data-testid={testId}
        data-style={style}
      >
        {trigger}
      </SelectTrigger>
      <SelectContent className="ui-preference-menu" aria-label={label} align="start" collisionPadding={8}>
        {children}
      </SelectContent>
    </Select>
  );
}
