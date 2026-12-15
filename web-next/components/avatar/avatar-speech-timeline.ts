export type AvatarSpeechCue = { time_ms: number; jaw: number };

const transitionWindowMs = 24;
const closureBlendRange = 0.12;
const blendStrength = 0.4;

// Cues are ordered by the audio sample clock on the server.
function easedJawAt(cues: readonly AvatarSpeechCue[], timeMs: number): number {
  const first = cues[0];
  const last = cues.at(-1);
  if (!first || !last || timeMs < first.time_ms || timeMs > last.time_ms) return 0;
  let left = 0;
  let right = cues.length - 1;
  while (left + 1 < right) {
    const middle = Math.floor((left + right) / 2);
    if (cues[middle].time_ms <= timeMs) left = middle;
    else right = middle;
  }
  const start = cues[left];
  const end = cues[right];
  if (end.time_ms <= start.time_ms) return end.jaw;
  const progress = (timeMs - start.time_ms) / (end.time_ms - start.time_ms);
  const eased = progress * progress * (3 - 2 * progress);
  return start.jaw + (end.jaw - start.jaw) * eased;
}

export function avatarSpeechJaw(cues: readonly AvatarSpeechCue[], timeMs: number): number {
  const jaw = easedJawAt(cues, timeMs);
  if (jaw === 0) return 0;

  // Blend neighboring articulation without introducing playback lag. Fade out
  // the blend near zero so consonant closures and silence stay intact.
  const nearbyJaw = (easedJawAt(cues, timeMs - transitionWindowMs)
    + easedJawAt(cues, timeMs + transitionWindowMs)) / 2;
  const blend = blendStrength * Math.min(jaw / closureBlendRange, 1);
  return jaw + (nearbyJaw - jaw) * blend;
}
