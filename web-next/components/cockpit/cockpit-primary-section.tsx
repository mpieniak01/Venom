"use client";

import { chatAvatarState } from "@/components/avatar/avatar-state";
import { AnimatePresence } from "framer-motion";
import { CockpitActions } from "@/components/cockpit/cockpit-actions";
import { useSyncExternalStore } from "react";
import type { ComponentProps, ComponentPropsWithRef, RefObject } from "react";
import {
  ChatComposer,
  CockpitChatThread,
} from "@/components/cockpit/cockpit-chat-thread";
import { CockpitChatConsole } from "@/components/cockpit/cockpit-chat-console";
import { CockpitHiddenPromptsPanel } from "@/components/cockpit/cockpit-hidden-prompts-panel";
import { CockpitHistoryPanel } from "@/components/cockpit/cockpit-history-panel";
import { CockpitLogs } from "@/components/cockpit/cockpit-logs";
import { CockpitKpiSection, CockpitQueueKpi, CockpitTokenMetrics } from "@/components/cockpit/cockpit-kpi-section";
import { CockpitTelemetryPanel } from "@/components/cockpit/cockpit-telemetry-panel";
import { CockpitSidebar } from "@/components/cockpit/cockpit-sidebar";

type ChatThreadProps = ComponentProps<typeof CockpitChatThread>;
type ChatComposerProps = ComponentPropsWithRef<typeof ChatComposer>;
type LogsProps = ComponentProps<typeof CockpitLogs>;
type HiddenPromptsPanelProps = ComponentProps<typeof CockpitHiddenPromptsPanel>;
type HistoryPanelProps = ComponentProps<typeof CockpitHistoryPanel>;
type CockpitMetricsProps = ComponentProps<typeof CockpitKpiSection>
  & ComponentProps<typeof CockpitQueueKpi>
  & ComponentProps<typeof CockpitTokenMetrics>
  & ComponentProps<typeof CockpitTelemetryPanel>;

type CockpitPrimarySectionProps = Readonly<{
  chatFullscreen: boolean;
  setChatFullscreen: (value: boolean) => void;
  showArtifacts: boolean;
  showReferenceSections: boolean;
  showSharedSections: boolean;
  labMode: boolean;
  responseBadgeTone: "success" | "warning" | "neutral" | "danger";
  responseBadgeTitle: string;
  responseBadgeText: string;
  chatThreadProps: ChatThreadProps;
  chatScrollRef: RefObject<HTMLDivElement>;
  onChatScroll: () => void;
  composerProps: ChatComposerProps;
  quickActionsOpen: boolean;
  setQuickActionsOpen: (value: boolean) => void;
  message: string | null;
  promptPresets: ReadonlyArray<{ id: string; category: string; description: string; prompt: string; icon: string }>;
  onSuggestionClick: (prompt: string) => void;
  onNewChat: () => void;
  logsProps: LogsProps;
  hiddenPromptsPanelProps: HiddenPromptsPanelProps;
  historyPanelProps: HistoryPanelProps;
  metricsProps: CockpitMetricsProps;
}>;

export function CockpitPrimarySection({
  chatFullscreen,
  setChatFullscreen,
  showArtifacts,
  showReferenceSections,
  showSharedSections,
  labMode,
  responseBadgeTone,
  responseBadgeTitle,
  responseBadgeText,
  chatThreadProps,
  chatScrollRef,
  onChatScroll,
  composerProps,
  quickActionsOpen,
  setQuickActionsOpen,
  message,
  promptPresets,
  onSuggestionClick,
  onNewChat,
  logsProps,
  hiddenPromptsPanelProps,
  historyPanelProps,
  metricsProps,
}: CockpitPrimarySectionProps) {
  const mounted = useSyncExternalStore(
    () => () => { },
    () => true,
    () => false,
  );

  const hiddenPromptsPanel = <CockpitHiddenPromptsPanel {...hiddenPromptsPanelProps} />;
  const historyRequestsPanel = <CockpitHistoryPanel {...historyPanelProps} />;

  const showDashboard = showArtifacts && !chatFullscreen;
  const systemStatus = <CockpitKpiSection {...metricsProps} />;
  const { chatMessages } = chatThreadProps;
  const getAvatarState = () => chatAvatarState(chatMessages, composerProps.sending || chatMessages.some(message => message.pending));

  return (
    <section
      data-cockpit-primary
      className={`grid min-w-0 gap-6 lg:items-start ${showDashboard
        ? "@min-[54rem]/cockpit:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]"
        : ""
        }`}
    >
      <div
        data-cockpit-chat-column
        className={`min-w-0 space-y-6 ${showDashboard
          ? "@min-[54rem]/cockpit:col-start-2 @min-[54rem]/cockpit:row-start-1"
          : ""
          }`}
      >
        <CockpitChatConsole
          getAvatarState={getAvatarState}
          chatFullscreen={chatFullscreen}
          onToggleFullscreen={() => setChatFullscreen(!chatFullscreen)}
          labMode={labMode}
          responseBadgeTone={responseBadgeTone}
          responseBadgeTitle={responseBadgeTitle}
          responseBadgeText={responseBadgeText}
          chatList={<CockpitChatThread {...chatThreadProps} />}
          chatScrollRef={chatScrollRef}
          onChatScroll={onChatScroll}
          composer={<ChatComposer
            {...composerProps}
            mobilePresets={showArtifacts && showSharedSections ? promptPresets : undefined}
          />}
          quickActions={(
            <CockpitActions
              open={quickActionsOpen}
              onOpenChange={setQuickActionsOpen}
            />
          )}
          message={message}
          showArtifacts={showArtifacts}
          showSharedSections={showSharedSections}
          promptPresets={promptPresets}
          onSuggestionClick={onSuggestionClick}
          onNewChat={onNewChat}
        />
        {showDashboard && (
          <div className="hidden lg:block">
            {showReferenceSections ? <CockpitTokenMetrics {...metricsProps} /> : systemStatus}
          </div>
        )}
      </div>
      <AnimatePresence initial={false}>
        <CockpitSidebar
          key="cockpit-sidebar"
          chatFullscreen={chatFullscreen}
          showArtifacts={showArtifacts}
          showReferenceSections={showReferenceSections}
          referencePanel={(
            <>
              {systemStatus}
              <CockpitLogs {...logsProps} />
              <CockpitQueueKpi {...metricsProps} />
            </>
          )}
          fallbackPanels={(
            <>
              {historyRequestsPanel}
              {hiddenPromptsPanel}
            </>
          )}
          skipEntrance={!mounted}
        />
      </AnimatePresence>
      {showDashboard && showReferenceSections && (
        <div className="hidden min-w-0 lg:block @min-[54rem]/cockpit:col-span-2">
          <CockpitTelemetryPanel telemetryFeed={metricsProps.telemetryFeed} />
        </div>
      )}
    </section>
  );
}
