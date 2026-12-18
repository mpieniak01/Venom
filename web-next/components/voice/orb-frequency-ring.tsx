"use client";

import { RefObject, useEffect, useRef } from "react";
import { subscribeOrbFrames } from "./orb-frames";

const N = 40;
const directions = Array.from({ length: N }, (_, index) => {
  const angle = (2 * Math.PI * index) / N - Math.PI / 2;
  return { x: Math.cos(angle), y: Math.sin(angle) };
});

// Concentrate samples on speech. A peak per band preserves narrow harmonics
// even when microphone and playback use different FFT sizes.
export function speechBands(data: Uint8Array, sampleRate: number): number[] {
  const binsPerHz = 2 * data.length / sampleRate;
  let start = Math.round(80 * binsPerHz);
  return directions.map((_, i) => {
    const end = Math.round(80 * 100 ** ((i + 1) / N) * binsPerHz);
    let peak = 0;
    for (let bin = start; bin < Math.max(start + 1, end) && bin < data.length; bin++) {
      peak = Math.max(peak, data[bin]);
    }
    start = end;
    return (peak / 255) ** 0.72;
  });
}

export function approachRadius(radius: number, target: number): number {
  return radius + (target - radius) * (target > radius ? 0.55 : 0.22);
}

type OrbPoint = Readonly<{ x: number; y: number }>;

function buildSmoothClosedPath(points: readonly OrbPoint[]): string {
  if (points.length === 0) return "";
  if (points.length === 1) {
    const point = points[0];
    if (!point) return "";
    return `M ${point.x.toFixed(2)} ${point.y.toFixed(2)} Z`;
  }

  const commands = [`M ${points[0].x.toFixed(2)} ${points[0].y.toFixed(2)}`];
  for (let i = 0; i < points.length; i++) {
    const p0 = points[(i - 1 + points.length) % points.length];
    const p1 = points[i];
    const p2 = points[(i + 1) % points.length];
    const p3 = points[(i + 2) % points.length];
    if (!p0 || !p1 || !p2 || !p3) continue;
    const cp1x = p1.x + (p2.x - p0.x) / 6;
    const cp1y = p1.y + (p2.y - p0.y) / 6;
    const cp2x = p2.x - (p3.x - p1.x) / 6;
    const cp2y = p2.y - (p3.y - p1.y) / 6;
    commands.push(
      `C ${cp1x.toFixed(2)} ${cp1y.toFixed(2)} ${cp2x.toFixed(2)} ${cp2y.toFixed(2)} ${p2.x.toFixed(2)} ${p2.y.toFixed(2)}`,
    );
  }
  commands.push("Z");
  return commands.join(" ");
}

type OrbFrequencyRingProps = Readonly<{
  analyserRef: RefObject<AnalyserNode | null>;
  active: boolean;
  frozen?: boolean;
  color: string;
  size: number;
}>;

export function OrbFrequencyRing({ analyserRef, active, frozen = false, color, size }: OrbFrequencyRingProps) {
  const bufferRef = useRef<Uint8Array | null>(null);
  const currentRadiiRef = useRef<number[]>([]);
  const targetRadiiRef = useRef<number[]>([]);
  const lastFrameRef = useRef(0);
  const pathRef = useRef<SVGPathElement | null>(null);

  useEffect(() => {
    if (!active || frozen) return;

    const cx = size / 2;
    const cy = size / 2;
    const baseR = size * 0.41;
    const safeMaxR = size * 0.46;
    const maxDisp = Math.min(size * 0.085, safeMaxR - baseR);
    const FRAME_MS = 1000 / 30;

    currentRadiiRef.current = Array.from({ length: N }, () => baseR);
    targetRadiiRef.current = Array.from({ length: N }, () => baseR);
    lastFrameRef.current = 0;

    let waitingForAudio = true;
    return subscribeOrbFrames(FRAME_MS, (now) => {
      const analyser = analyserRef.current;
      // Draw the resting outline once during TTS preparation. After playback
      // starts keep the usual decay when the analyser is disconnected.
      if (!analyser && waitingForAudio && lastFrameRef.current) return;
      if (analyser) {
        waitingForAudio = false;
        const binCount = analyser.frequencyBinCount;
        if (!bufferRef.current || bufferRef.current.length !== binCount) {
          bufferRef.current = new Uint8Array(new ArrayBuffer(binCount));
        }
        analyser.getByteFrequencyData(bufferRef.current as Uint8Array<ArrayBuffer>);
        const bands = speechBands(bufferRef.current, analyser.context.sampleRate);
        targetRadiiRef.current = targetRadiiRef.current.map((radius, index) =>
          approachRadius(radius, baseR + bands[index] * maxDisp),
        );
      } else {
        targetRadiiRef.current.fill(baseR);
      }

      const frameDelta = lastFrameRef.current === 0 ? 16 : Math.max(8, now - lastFrameRef.current);
      lastFrameRef.current = now;
      const smoothing = Math.min(0.45, frameDelta / 1000 * 14);

      const points: OrbPoint[] = currentRadiiRef.current.map((currentRadius, index) => {
        const targetRadius = targetRadiiRef.current[index] ?? baseR;
        const nextRadius = currentRadius + (targetRadius - currentRadius) * smoothing;
        currentRadiiRef.current[index] = Math.min(safeMaxR, Math.max(baseR, nextRadius));
        return {
          x: cx + currentRadiiRef.current[index] * directions[index].x,
          y: cy + currentRadiiRef.current[index] * directions[index].y,
        };
      });

      const d = buildSmoothClosedPath(points);
      const pathEl = pathRef.current;
      if (pathEl && pathEl.getAttribute("d") !== d) {
        pathEl.setAttribute("d", d);
      }
    });
  }, [active, frozen, analyserRef, size]);

  if (!active) return null;

  return (
    <svg
      width={size}
      height={size}
      className="voice-spectrum pointer-events-none absolute inset-0"
      aria-hidden="true"
    >
      <path
        ref={pathRef}
        d=""
        fill="none"
        stroke={color}
        strokeWidth="1.5"
        strokeLinejoin="round"
        strokeLinecap="round"
        opacity="0.86"
      />
    </svg>
  );
}
