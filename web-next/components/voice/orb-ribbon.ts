// One cycle contains two travelling waves. The smaller harmonics move at
// different speeds so the crest, trough and width evolve independently.
const TAU = Math.PI * 2;
const SEGMENTS = 6;
const STEP = 100 / SEGMENTS;
const DETAILS = 13;
const FRAMES = 32;

function sample(x: number, phase: number, depth: number) {
  const angle = x * TAU / 100;
  const a = 14 - 10 * depth;
  const b = 4 - 2 * depth;
  const main = angle + 2 * phase;
  const ripple = 2 * angle + phase;
  const drift = angle - phase;
  const y = 48 + 5 * depth - a * Math.sin(main) + b * Math.sin(ripple) + 2.3 * Math.sin(drift);
  const slope = TAU / 100 * (-a * Math.cos(main) + 2 * b * Math.cos(ripple) + 2.3 * Math.cos(drift));
  return { y, handle: slope * STEP / 3 };
}

// Equal tangents on both sides of each join keep the stroke smooth.
function filament(phase: number, depth: number) {
  let prev = sample(0, phase, depth);
  let d = `M0 ${prev.y.toFixed(2)}`;
  for (let i = 1; i <= SEGMENTS; i++) {
    const x = i * STEP;
    const next = sample(x, phase, depth);
    const controls = [x - 2 * STEP / 3, prev.y + prev.handle, x - STEP / 3, next.y - next.handle, x, next.y];
    d += " C" + controls.map(n => n.toFixed(2)).join(" ");
    prev = next;
  }
  return d;
}

function ribbon(phase: number) {
  return [
    filament(phase, 0),
    Array.from({ length: DETAILS }, (_, i) => filament(phase, (i + 1) / DETAILS)).join(" "),
  ];
}

export const restingRibbon = ribbon(0);
let frames: Keyframe[][] | undefined;

// Build once, only for animated orbs. The browser interpolates two compound
// paths, with no JS timer, per-frame string building or separate translation.
export function ribbonKeyframes() {
  if (!frames) {
    const cycle = Array.from({ length: FRAMES }, (_, i) => ribbon(i * TAU / FRAMES));
    cycle.push(restingRibbon);
    frames = restingRibbon.map((_, i) => cycle.map(pair => ({ d: `path("${pair[i]}")` })));
  }
  return frames;
}
