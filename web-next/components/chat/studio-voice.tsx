"use client";
import { useEffect, useRef, useState } from "react";
import { Headphones, Mic, MicOff, Paperclip, Square, X } from "lucide-react";
import { VoiceCameraButton } from "@/components/voice/voice-camera-button";
import { VoicePipelinePicker } from "@/components/voice/voice-pipeline-picker";
import type { AvatarState } from "@/components/avatar/avatar-state";
import type { NativeVoiceGenerationMode } from "@/lib/chat-audio";
import { useLanguage } from "@/lib/i18n";
import { useStudioVoice, type StudioVoiceOptions } from "./use-studio-voice";
const NATIVE_VOICE_ERRORS: Partial<Record<string, string>> = {
  voiceNativeUnavailable: "voice.nativeDialogue.unavailable",
  voiceNativeAudioTooLong: "voice.nativeDialogue.audioTooLong",
  voiceNativeSessionCleared: "voice.nativeDialogue.sessionCleared",
};
type StudioVoiceAvatarActivity = (state: AvatarState, getSpeechJaw?: () => number) => void;

function studioVoiceAvatarState(
  audioPlaying: boolean,
  hasError: boolean,
  capturing: boolean,
  processing: boolean,
): AvatarState {
  if (audioPlaying) return "SPEAKING";
  if (hasError) return "ERROR";
  if (capturing) return "LISTENING";
  return processing ? "THINKING" : "IDLE";
}

/** Keep recording and pipeline switching mutually exclusive in the Studio voice panel. */
export function StudioVoice({ onAvatarActivity, onBusyChange, ...props }: Readonly<Omit<StudioVoiceOptions, "language" | "generationMode" | "animateAvatar"> & { activeModel?: string | null; activeServer?: string | null; recordingAvailable: boolean; onModelApplied?: (model: string) => void; onBusyChange: (busy: boolean) => void; onAvatarActivity?: StudioVoiceAvatarActivity }>) {
  const { t, language } = useLanguage();
  const [switching, setSwitching] = useState(false);
  const [cameraBusy, setCameraBusy] = useState(false);
  const [generationMode, setGenerationMode] = useState<NativeVoiceGenerationMode | null>(null);
  const voice = useStudioVoice({ ...props, language, generationMode, animateAvatar: !!onAvatarActivity, busy: props.busy || switching });
  const imagePicker = useRef<HTMLInputElement>(null);
  const capturing = voice.status === "listening";
  const processing = ["permission", "transcribing", "generating", "speaking"].includes(voice.status);
  const busy = capturing || processing || switching || cameraBusy;
  useEffect(() => {
    if (!busy) return;
    onBusyChange(true);
    return () => onBusyChange(false);
  }, [busy, onBusyChange]);
  const avatarState = studioVoiceAvatarState(voice.audioPlaying, !!voice.error, capturing, processing);
  useEffect(() => {
    onAvatarActivity?.(avatarState, voice.getSpeechJaw);
  }, [avatarState, onAvatarActivity, voice.getSpeechJaw]);
  useEffect(() => () => { onAvatarActivity?.("IDLE"); }, [onAvatarActivity]);
  const recordButton = useRef<HTMLButtonElement>(null);
  useEffect(() => { recordButton.current?.focus({ preventScroll: true }); }, []);
  const dictating = props.mode === "dictation";
  const title = t(dictating ? "chat2.dictate" : "chat2.voice");
  const canStop = voice.status === "speaking" || voice.status === "generating";
  const blocked = !props.recordingAvailable || processing || props.busy || switching || cameraBusy
    || (generationMode !== null && !props.multimodalEnabled);
  return <section className="studio-voice" aria-label={title}>
    <header className="studio-voice-bar">
      <div className="studio-voice-state">
        {dictating ? <Mic size={18} aria-hidden /> : <Headphones size={18} aria-hidden />}
        <div>
          <h2>{title}</h2>
          <output aria-live="polite" data-listening={capturing}>{t("chat2." + voice.status)}</output>
        </div>
      </div>
      <div className="studio-voice-actions">
        {canStop ? <button type="button" className="studio-button studio-stop" onClick={voice.stop}>
          <Square size={15} />{t("chat2.stop")}
        </button> : <button ref={recordButton} type="button" className="studio-button studio-record"
          disabled={!capturing && blocked} onClick={capturing ? voice.finish : voice.start}>
          {capturing ? <><Square size={15} />{t(dictating ? "chat2.finishDictation" : "chat2.finishTurn")}</>
            : <><Mic size={16} />{t(voice.status === "muted" ? "chat2.unmute" : "chat2.listen")}</>}
        </button>}
        {capturing && <button type="button" className="studio-icon" aria-label={t("chat2.mute")}
          title={t("chat2.mute")} onClick={voice.mute}><MicOff size={17} /></button>}
        <button type="button" className="studio-icon" aria-label={t("chat2.endVoice")}
          title={t("chat2.endVoice")} onClick={voice.end}><X size={18} /></button>
      </div>
    </header>
    <div className="studio-voice-details">
      {!generationMode && <p>{t(props.mode === "dictation" ? "chat2.dictationHint" : "chat2.voiceHint")}</p>}
      {voice.error && <p role="alert">{t(NATIVE_VOICE_ERRORS[voice.error] ?? "chat2." + voice.error)}</p>}
      {voice.nativeAudioOnly && <output className="block">{t("voice.nativeDialogue.audioReply")}</output>}
      {voice.sources.length > 0 && <p className="break-words" aria-live="polite">{t("chat2.voiceSources")}: {voice.sources.join(", ")}</p>}
      {props.mode === "conversation" && <VoicePipelinePicker surface="chat2" disabled={props.busy || capturing || processing || cameraBusy}
        onApplied={props.onModelApplied} onSwitching={setSwitching} refreshKey={JSON.stringify([props.activeServer, props.activeModel])}
        generationMode={generationMode} onGenerationModeChange={setGenerationMode} />}
      {props.mode === "conversation" && props.multimodalEnabled && <div className="studio-voice-controls">
        <input ref={imagePicker} type="file" accept="image/png,image/jpeg" hidden onChange={event => {
          const file = event.currentTarget.files?.item(0);
          event.currentTarget.value = "";
          if (file) voice.selectImage(file);
        }} />
        <button type="button" className="studio-button" disabled={processing || capturing || props.busy || cameraBusy}
          onClick={() => imagePicker.current?.click()}><Paperclip size={15} />{t("chat2.attachVoiceImage")}</button>
        <VoiceCameraButton className="studio-button" disabled={processing || capturing || props.busy || switching}
          onBusy={setCameraBusy} onCapture={voice.selectImage} />
        {voice.image && <button type="button" className="studio-chip" disabled={processing || capturing || props.busy || cameraBusy}
          aria-label={t("chat2.detach") + ": " + voice.image.name} onClick={() => voice.selectImage(null)}>{voice.image.name}<X size={14} /></button>}
      </div>}
    </div>
  </section>;
}
