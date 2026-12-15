import { useEffect, useRef, useState } from "react";
import { AudioLines, Square } from "lucide-react";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api-client";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { avatarSpeechJaw, type AvatarSpeechCue } from "./avatar-speech-timeline";

const polishSample = "Mama pakuje mapę. Wojtek włożył buty. Proszę włączyć światło.";
const speechLocales = { pl: "pl-PL", en: "en-US", de: "de-DE" };
const motionModes = {
  legacy: "avatar.speechLegacyMotion",
  synced: "avatar.speechPiperMotion",
} as const;

type SpeechState = { source: "browser" | "piper"; status: "pending" | "speaking" | "error" };
type PiperSample = { audio_base64: string; mime_type: "audio/wav"; cues: AvatarSpeechCue[] };

export function useAvatarSpeech(text: string, language: LanguageCode) {
  const [speech, setSpeech] = useState<SpeechState>();
  const [mode, setMode] = useState<keyof typeof motionModes>("synced");
  const active = useRef<(() => void) | null>(null);
  const polishRecording = useRef<PiperSample | null>(null);
  const playback = useRef<{ audio: HTMLAudioElement; cues: AvatarSpeechCue[] } | null>(null);

  function cancelPlayback() {
    const cleanup = active.current;
    active.current = null;
    cleanup?.();
  }

  useEffect(() => cancelPlayback, []);

  function stopSpeech() {
    cancelPlayback();
    setSpeech(undefined);
  }

  function speak() {
    stopSpeech();
    if (!("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window)) {
      setSpeech({ source: "browser", status: "error" });
      return;
    }
    const sample = new SpeechSynthesisUtterance(text);
    sample.lang = speechLocales[language];
    const cleanup = () => window.speechSynthesis.cancel();
    active.current = cleanup;
    sample.onstart = () => {
      if (active.current === cleanup) setSpeech({ source: "browser", status: "speaking" });
    };
    function finish(next?: SpeechState) {
      if (active.current !== cleanup) return;
      active.current = null;
      setSpeech(next);
    }
    sample.onend = () => finish();
    sample.onerror = () => finish({ source: "browser", status: "error" });
    setSpeech({ source: "browser", status: "pending" });
    window.speechSynthesis.speak(sample);
  }

  async function playPolishSample() {
    stopSpeech();
    const controller = new AbortController();
    const audio = new Audio();
    function cleanup() {
      controller.abort();
      playback.current = null;
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
    }
    function finish(next?: SpeechState) {
      if (active.current !== cleanup) return;
      active.current = null;
      cleanup();
      setSpeech(next);
    }
    const error: SpeechState = { source: "piper", status: "error" };
    audio.onplaying = () => {
      if (active.current === cleanup) setSpeech({ source: "piper", status: "speaking" });
    };
    audio.onended = () => finish();
    audio.onerror = () => finish(error);
    active.current = cleanup;
    setSpeech({ source: "piper", status: "pending" });
    try {
      const sample = polishRecording.current ?? await apiFetch<PiperSample>("/api/v1/audio/avatar/lip-sync", {
        method: "POST",
        body: JSON.stringify({ text: polishSample }),
        signal: controller.signal,
      });
      if (active.current !== cleanup) return;
      if (!sample.cues.length || !sample.audio_base64 || sample.mime_type !== "audio/wav") {
        finish(error);
        return;
      }
      polishRecording.current = sample;
      playback.current = { audio, cues: sample.cues };
      audio.src = `data:audio/wav;base64,${sample.audio_base64}`;
      await audio.play();
    } catch {
      finish(error);
    }
  }

  function getSpeechJaw() {
    const current = playback.current;
    return current ? avatarSpeechJaw(current.cues, current.audio.currentTime * 1000) : undefined;
  }

  return { speech, speak, stopSpeech, playPolishSample, mode, setMode,
    getSpeechJaw: mode === "synced" ? getSpeechJaw : undefined };
}

export function AvatarSpeechComparison({ sample, manualJaw }: Readonly<{
  sample: ReturnType<typeof useAvatarSpeech>;
  manualJaw: boolean;
}>) {
  const { t } = useLanguage();
  const status = sample.speech?.source === "piper" ? sample.speech.status : undefined;
  const playing = status === "speaking" || status === "pending";
  return (
    <div className="space-y-3">
      <fieldset className="flex min-w-0 flex-wrap gap-2">
        <legend className="sr-only">{t("avatar.speechComparison")}</legend>
        {(Object.keys(motionModes) as (keyof typeof motionModes)[]).map((mode) => (
          <Button key={mode} variant={mode === sample.mode ? "primary" : "secondary"} size="sm"
            aria-pressed={mode === sample.mode} onClick={() => sample.setMode(mode)}>
            {t(motionModes[mode])}
          </Button>
        ))}
      </fieldset>
      <p className="text-sm text-[color:var(--text-secondary)]" lang="pl">{polishSample}</p>
      <Button className="w-full" variant="secondary" size="sm"
        onClick={playing ? sample.stopSpeech : () => void sample.playPolishSample()}>
        {playing ? <Square className="size-4" aria-hidden="true" /> : <AudioLines className="size-4" aria-hidden="true" />}
        {t(playing ? "avatar.stopSpeech" : "avatar.speechPlayPolish")}
      </Button>
      {status === "pending" && <output className="text-sm">{t("avatar.speechPreparing")}</output>}
      {status === "error" && <p role="alert" className="text-sm">{t("avatar.speechPiperError")}</p>}
      {manualJaw && <p className="text-sm text-[color:var(--text-secondary)]">{t("avatar.speechManualJaw")}</p>}
    </div>
  );
}
