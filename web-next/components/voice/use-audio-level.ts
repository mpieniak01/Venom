"use client";

import { useEffect, useRef, useState } from "react";
import type { RefObject } from "react";

const rmsSamples = new WeakMap<AnalyserNode, {
  buffer: Float32Array<ArrayBuffer>;
  next: number;
  rms: number;
}>();

// The orb and jaw pull the same raw level, then apply their own envelopes.
// Use the audio clock so the avatar doesn't need a separate sampling timer.
export function computeAudioRms(analyser: AnalyserNode): number {
  const now = analyser.context.currentTime;
  const period = 1 / 24;
  let sample = rmsSamples.get(analyser);
  if (!sample || sample.buffer.length !== analyser.fftSize) {
    sample = { buffer: new Float32Array(analyser.fftSize), next: now, rms: 0 };
    rmsSamples.set(analyser, sample);
  }
  if (now < sample.next) return sample.rms;
  sample.next = (now - sample.next >= period ? now : sample.next) + period;
  const { buffer } = sample;
  analyser.getFloatTimeDomainData(buffer);
  let sum = 0;
  for (const value of buffer) {
    sum += value ** 2;
  }
  sample.rms = Math.sqrt(sum / buffer.length);
  return sample.rms;
}

export const useAudioLevel = (
  analyserRef: RefObject<AnalyserNode | null>,
  active: boolean,
): number => {
  const [level, setLevel] = useState(0);
  const decayRef = useRef(0);

  useEffect(() => {
    if (!active) {
      decayRef.current = 0;
      setLevel(0);
      return;
    }

    const SAMPLE_MS = 48;
    let intervalId: ReturnType<typeof setInterval> | null = null;

    const tick = () => {
      const analyser = analyserRef.current;
      if (analyser) {
        const rms = computeAudioRms(analyser);
        decayRef.current = Math.max(rms, decayRef.current * 0.85);
      } else {
        decayRef.current *= 0.85;
      }
      setLevel(Math.min(1, decayRef.current * 4));
    };

    tick();
    intervalId = globalThis.setInterval(tick, SAMPLE_MS);
    return () => {
      if (intervalId !== null) globalThis.clearInterval(intervalId);
    };
    // analyserRef is a stable RefObject — intentionally excluded from deps
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);

  return level;
};
