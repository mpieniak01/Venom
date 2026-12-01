import { StudioShell } from "@/components/chat/studio-shell";

export default function StudioChatPage() {
  const lightNormal = process.env.NEXT_PUBLIC_STUDIO_LIGHT_NORMAL !== "0";
  const operationSimulatorEnabled = process.env.NEXT_PUBLIC_STUDIO_OPERATION_SIMULATOR === "1";
  const operationChatProposalsEnabled = process.env.NEXT_PUBLIC_STUDIO_OPERATION_CHAT_PROPOSALS === "1";
  return <StudioShell showLegacyLink={false} lightNormal={lightNormal} nativeTextEnabled={false}
    operationSimulatorEnabled={operationSimulatorEnabled} operationChatProposalsEnabled={operationChatProposalsEnabled} />;
}
