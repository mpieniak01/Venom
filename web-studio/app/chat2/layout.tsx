import type { ReactNode } from "react";
import { StudioRouteShell } from "@/components/chat/studio-route-shell";
import { isStudioPilotEnabled } from "@/lib/studio-pilot.server";

export default function StudioChatLayout({ children }: Readonly<{ children: ReactNode }>) {
  const lightNormal = process.env.NEXT_PUBLIC_STUDIO_LIGHT_NORMAL !== "0";
  const operationSimulatorEnabled = process.env.NEXT_PUBLIC_STUDIO_OPERATION_SIMULATOR === "1";
  const operationChatProposalsEnabled = process.env.NEXT_PUBLIC_STUDIO_OPERATION_CHAT_PROPOSALS === "1";
  return <StudioRouteShell
    pilotEnabled={isStudioPilotEnabled()}
    showLegacyLink={false}
    lightNormal={lightNormal}
    nativeTextEnabled={false}
    operationSimulatorEnabled={operationSimulatorEnabled}
    operationChatProposalsEnabled={operationChatProposalsEnabled}
  >
    {children}
  </StudioRouteShell>;
}
