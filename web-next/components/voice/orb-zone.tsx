"use client";

import { Suspense, useCallback, useRef, type ReactNode, type RefObject } from "react";
import type { AvatarVisibility } from "@/components/avatar/use-conversation-avatar-visibility";
import type { AvatarState } from "@/components/avatar/avatar-state";
import { advanceVoiceJaw } from "@/components/avatar/avatar-speech-timeline";
import { VoiceOrb, type VoiceOrbState } from "@/components/voice/voice-orb";
import { OrbDialogWindow } from "@/components/voice/orb-dialog-window";
import { computeAudioRms } from "@/components/voice/use-audio-level";
import type { OrbEffectsConfig } from "@/components/voice/use-orb-effects-config";
import type { OrbMetrics } from "@/components/voice/use-orb-metrics";
import type { VoiceRenderDiagnosticMode } from "@/components/voice/voice-render-diagnostics";
import { useTranslation } from "@/lib/i18n";

import { LazyConversationAvatar } from "@/components/avatar/conversation-avatar-controls";

type OrbZoneProps = Readonly<{
  transcription: string;
  response: string;
  orbState: VoiceOrbState;
  isSpeechPlaying: boolean;
  effectsConfig: OrbEffectsConfig;
  reducedMotion: boolean;
  calmIdle?: boolean;
  audioEnabled: boolean;
  micAnalyserRef: RefObject<AnalyserNode | null>;
  ttsAnalyserRef: RefObject<AnalyserNode | null>;
  label?: string;
  metricsRef?: RefObject<OrbMetrics>;
  showOrb?: boolean;
  showDialogs?: boolean;
  plainOrbWrapper?: boolean;
  avatar?: AvatarVisibility;
  diagnosticMode?: VoiceRenderDiagnosticMode;
}>;

const avatarStatesByOrbState: Record<VoiceOrbState, AvatarState> = {
  offline: "OFFLINE",
  ready: "IDLE",
  recording: "LISTENING",
  stt: "LISTENING",
  thinking: "THINKING",
  tts: "THINKING",
  complete: "IDLE",
  error: "ERROR",
};

function VoiceAvatar({ avatar, ttsAnalyserRef, isSpeechPlaying, orbState }:
  Pick<OrbZoneProps, "ttsAnalyserRef" | "isSpeechPlaying" | "orbState"> & { avatar: AvatarVisibility }) {
  const speechEnvelope = useRef<{ analyser: AnalyserNode; time: number; jaw: number } | null>(null);
  const getSpeechJaw = useCallback(() => {
    const analyser = ttsAnalyserRef.current;
    if (analyser?.context.state !== "running") return 0;
    const time = analyser.context.currentTime;
    if (speechEnvelope.current?.analyser !== analyser) {
      speechEnvelope.current = { analyser, time: time - 1 / 60, jaw: 0 };
    }
    const envelope = speechEnvelope.current;
    envelope.jaw = advanceVoiceJaw(envelope.jaw, computeAudioRms(analyser), time - envelope.time);
    envelope.time = time;
    return envelope.jaw;
  }, [ttsAnalyserRef]);
  const liveState = isSpeechPlaying && orbState !== "offline" && orbState !== "recording"
    ? "SPEAKING" : avatarStatesByOrbState[orbState];
  const avatarState = avatar.active ? liveState : "IDLE";
  return <LazyConversationAvatar preferSidebar visibility={avatar}
    state={avatarState} getSpeechJaw={getSpeechJaw} />;
}

export function OrbZone({
  transcription,
  response,
  orbState,
  isSpeechPlaying,
  effectsConfig,
  reducedMotion,
  calmIdle = false,
  audioEnabled,
  micAnalyserRef,
  ttsAnalyserRef,
  label,
  metricsRef,
  showOrb = true,
  showDialogs = true,
  plainOrbWrapper = false,
  avatar,
  diagnosticMode = "off",
}: OrbZoneProps) {
  const t = useTranslation();
  const orbLabel = label ?? t(`voice.orb.stateLabel.${orbState}`);
  const orbWrapperClass = plainOrbWrapper
    ? "flex w-[360px] max-w-full aspect-square items-center justify-center rounded-2xl border border-dashed border-white/10 bg-transparent py-8 px-10 overflow-visible"
    : "flex w-[360px] max-w-full aspect-square items-center justify-center rounded-2xl box-muted py-8 px-10 overflow-visible";
  const diagnosticLabel: ReactNode = diagnosticMode === "off" ? null : (
    <div className="mt-3 text-center text-[10px] uppercase tracking-[0.28em] text-zinc-500">
      {diagnosticMode}
    </div>
  );

  return (
    <div className="relative flex w-full flex-col overflow-visible" style={{ minHeight: "620px" }}>
      {/* User bubble — above orb, full width */}
      {showDialogs && (
        <div className="absolute left-0 right-0 top-0 z-20 px-0">
          <OrbDialogWindow
            role="user"
            text={transcription}
            orbState={orbState}
            reducedMotion={reducedMotion || calmIdle}
            emptyLabel={t("voice.status.waitingForVoiceCommand")}
          />
        </div>
      )}

      {/* Orb — centered, takes remaining vertical space */}
      <div className="flex flex-1 items-center justify-center py-24">
        {showOrb ? (
          <div className={orbWrapperClass}>
            <div className="relative z-10 flex flex-col items-center">
              <VoiceOrb
                state={orbState}
                disabled={!audioEnabled}
                reducedMotion={reducedMotion}
                calmIdle={calmIdle}
                label={orbLabel}
                effectsConfig={effectsConfig}
                micAnalyserRef={micAnalyserRef}
                ttsAnalyserRef={ttsAnalyserRef}
                metricsRef={metricsRef}
              />
              {diagnosticLabel}
            </div>
          </div>
        ) : (
          <div className={orbWrapperClass}>
            <div className="flex min-h-[260px] min-w-[260px] items-center justify-center text-xs uppercase tracking-[0.28em] text-zinc-500">
              orb hidden
            </div>
          </div>
        )}
      </div>

      {/* Assistant bubble — below orb, full width */}
      {showDialogs && (
        <div className="absolute left-0 right-0 bottom-0 z-20 px-0">
          <OrbDialogWindow
            role="assistant"
            text={response}
            orbState={orbState}
            reducedMotion={reducedMotion || calmIdle}
            emptyLabel={t("voice.status.noResponseYet")}
          />
        </div>
      )}
      {avatar && (
        <Suspense fallback={null}>
          <VoiceAvatar avatar={avatar} ttsAnalyserRef={ttsAnalyserRef} isSpeechPlaying={isSpeechPlaying} orbState={orbState} />
        </Suspense>
      )}
    </div>
  );
}
