export type AvatarSpeechCue = { time_ms: number; jaw: number };

const transitionWindowMs = 24;
const closureBlendRange = 0.12;
const blendStrength = 0.4;

// Live speech has no future phonemes. Compress loud peaks continuously so
// consecutive stressed syllables don't all hold the jaw at its hard limit.
export function advanceVoiceJaw(jaw: number, rms: number, elapsedSeconds: number): number {
  const level = Math.max(0, rms - 0.012) * 5.5;
  const target = 0.9 * level / (0.9 + level);
  const seconds = target > jaw ? 0.048 : 0.085;
  return target + (jaw - target) * Math.exp(-Math.max(0, elapsedSeconds) / seconds);
}

// Piper emits several identical targets while a vowel is held. Borrow time
// from that hold for the opening and closing strokes, never from a closure.
export function prepareSpeechCues(cues: readonly AvatarSpeechCue[]): AvatarSpeechCue[] {
  const result: AvatarSpeechCue[] = [];
  for (let i = 0; i < cues.length; i++) {
    const first = cues[i];
    const previous = cues[i - 1];
    while (cues[i + 1]?.jaw === first.jaw) i++;
    const last = cues[i];
    const next = cues[i + 1];
    const middle = (first.time_ms + last.time_ms) / 2;
    let start = first.time_ms;
    let end = last.time_ms;
    // Small lip movements need less lead time. Keep the centre of even
    // a short vowel intact when the two transitions meet.
    if (previous && first.jaw > previous.jaw) {
      const attack = Math.min(60, 35 + 40 * (first.jaw - previous.jaw));
      start = Math.min(middle, Math.max(start, previous.time_ms + attack));
    }
    if (next && last.jaw > next.jaw) {
      const release = Math.min(85, 55 + 45 * (last.jaw - next.jaw));
      end = Math.max(middle, Math.min(end, next.time_ms - release));
    }
    result.push({ time_ms: start, jaw: first.jaw });
    if (end > start) result.push({ time_ms: end, jaw: first.jaw });
  }
  return result;
}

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
