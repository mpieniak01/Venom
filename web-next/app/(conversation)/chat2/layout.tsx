import type { ReactNode } from "react";
import { StudioRouteShell } from "@/components/chat/studio-route-shell";
import { isStudioPilotEnabled } from "@/lib/studio-pilot.server";
import { notFound } from "next/navigation";

export const metadata = { title: "Venom Chat 2.0" };

export default function Chat2Layout({ children }: Readonly<{ children: ReactNode }>) {
  if (process.env.NEXT_PUBLIC_FEATURE_CHAT2 !== "true") notFound();
  return <StudioRouteShell pilotEnabled={isStudioPilotEnabled()}>{children}</StudioRouteShell>;
}
