import { useEffect, useRef, useState } from "react";
import { AudioLines, Square } from "lucide-react";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api-client";
import { useLanguage } from "@/lib/i18n";
import { avatarSpeechJaw, prepareSpeechCues, type AvatarSpeechCue } from "./avatar-speech-timeline";

// The local alignment endpoint requires a Polish Piper voice in every UI locale.
const samples = {
  test: "Witaj. Jestem Venom. System jest gotowy do pracy.",
  comparison: "Mama pakuje mapę. Wojtek włożył buty. Proszę włączyć światło.",
};
type SampleSource = keyof typeof samples;
const motionModes = {
  legacy: "avatar.speechLegacyMotion",
  synced: "avatar.speechPiperMotion",
} as const;

type SpeechState = { source: SampleSource; status: "pending" | "speaking" | "error" };
type PiperSample = { audio_base64: string; mime_type: "audio/wav"; cues: AvatarSpeechCue[] };

export function useAvatarSpeech() {
  const [speech, setSpeech] = useState<SpeechState>();
  const [mode, setMode] = useState<keyof typeof motionModes>("synced");
  const active = useRef<(() => void) | null>(null);
  const recordings = useRef<Partial<Record<SampleSource, PiperSample>>>({});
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

  async function play(source: SampleSource) {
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
    const error: SpeechState = { source, status: "error" };
    audio.onplaying = () => {
      if (active.current === cleanup) setSpeech({ source, status: "speaking" });
    };
    audio.onended = () => finish();
    audio.onerror = () => finish(error);
    active.current = cleanup;
    setSpeech({ source, status: "pending" });
    try {
      let sample = recordings.current[source];
      if (!sample) {
        const recording = await apiFetch<PiperSample>("/api/v1/audio/avatar/lip-sync", {
          method: "POST",
          body: JSON.stringify({ text: samples[source] }),
          signal: controller.signal,
        });
        if (active.current !== cleanup) return;
        if (!recording.cues.length || !recording.audio_base64 || recording.mime_type !== "audio/wav") {
          finish(error);
          return;
        }
        sample = { ...recording, cues: prepareSpeechCues(recording.cues) };
        recordings.current[source] = sample;
      }
      playback.current = { audio, cues: sample.cues };
      audio.src = `data:audio/wav;base64,${sample.audio_base64}`;
      await audio.play();
    } catch {
      finish(error);
    }
  }

  function getSpeechJaw() {
    const current = playback.current;
    return current ? avatarSpeechJaw(current.cues, current.audio.currentTime * 1000) : 0;
  }

  // Only an explicit A/B comparison may use the old rhythmic animation.
  const legacy = speech?.source === "comparison" && speech.status === "speaking" && mode === "legacy";
  return { speech, play, stopSpeech, mode, setMode, getSpeechJaw: legacy ? undefined : getSpeechJaw };
}

export function AvatarSpeechComparison({ sample, manualJaw }: Readonly<{
  sample: ReturnType<typeof useAvatarSpeech>;
  manualJaw: boolean;
}>) {
  const { t } = useLanguage();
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
      <AvatarSpeechPlayer sample={sample} source="comparison" manualJaw={manualJaw} />
    </div>
  );
}

export function AvatarSpeechPlayer({ sample, source, manualJaw }: Readonly<{
  sample: ReturnType<typeof useAvatarSpeech>;
  source: SampleSource;
  manualJaw: boolean;
}>) {
  const { t } = useLanguage();
  const status = sample.speech?.source === source ? sample.speech.status : undefined;
  const playing = status === "speaking" || status === "pending";
  const label = source === "test" ? "avatar.testSpeech" : "avatar.speechPlayPolish";
  return (
    <div className="space-y-3">
      <p className="text-sm text-[color:var(--text-secondary)]" lang="pl">{samples[source]}</p>
      <Button className="w-full" variant="secondary" size="sm"
        onClick={playing ? sample.stopSpeech : () => void sample.play(source)}>
        {playing ? <Square className="size-4" aria-hidden="true" /> : <AudioLines className="size-4" aria-hidden="true" />}
        {t(playing ? "avatar.stopSpeech" : label)}
      </Button>
      {status === "pending" && <output className="text-sm">{t("avatar.speechPreparing")}</output>}
      {status === "error" && <p role="alert" className="text-sm">{t("avatar.speechPiperError")}</p>}
      {manualJaw && <p className="text-sm text-[color:var(--text-secondary)]">{t("avatar.speechManualJaw")}</p>}
    </div>
  );
}
