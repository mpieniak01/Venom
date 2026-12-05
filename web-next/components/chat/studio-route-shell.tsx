"use client";

import type { ReactNode } from "react";
import { usePathname } from "next/navigation";
import { StudioShell, type StudioShellProps } from "./studio-shell";

export function StudioRouteShell({
  children,
  pilotEnabled,
  ...props
}: Omit<StudioShellProps, "pilotActive" | "pilotContent"> & Readonly<{ children: ReactNode }>) {
  const pathname = usePathname();
  return <StudioShell
    {...props}
    pilotEnabled={pilotEnabled}
    pilotActive={pilotEnabled && pathname === "/chat2/pilot"}
    pilotContent={children}
  />;
}
