import { avatarLighting, studioBlinkDelay, type AvatarDisplay, type AvatarState } from "./avatar-state";

// Milliseconds until the next visible change. An infinite delay sleeps until
// the preview is invalidated by input, a new display or a scene change.
export function studioFrameDelay(display: Pick<AvatarDisplay,
  "state" | "jaw" | "blink" | "compareEffects" | "playComparedEffects" | "speed" | "surface" | "getSpeechJaw">,
  elapsed: number, effect: boolean, transitioning: boolean, hasBlink: boolean, hasJaw: boolean,
) {
  if (display.state === "OFFLINE") return transitioning ? 1000 / 36 : Infinity;
  const liveFace = !display.compareEffects;
  const animatedJaw = liveFace || !!display.getSpeechJaw;
  if (animatedJaw && display.state === "SPEAKING" && display.jaw === null && hasJaw) return 1000 / 72;
  const animated = effect && display.speed > 0 && (liveFace || display.playComparedEffects);
  if (transitioning || (animated && display.state !== "IDLE")) return 1000 / 36;
  if (animated) return 1000 / (display.surface || display.speed > 0.5 ? 24 : 18);
  if (liveFace && display.state !== "IDLE" && display.blink === null && hasBlink) {
    return Math.max(1000 / 36, studioBlinkDelay(elapsed));
  }
  return Infinity;
}

export function createStudioFrameLoop(draw: (now: number) => number) {
  let visible = false;
  let frame: number | undefined;
  let timer: number | undefined;
  let deadline = 0;
  function tick(now: number) {
    if (now + 0.1 < deadline) {
      frame = requestAnimationFrame(tick);
      return;
    }
    frame = undefined;
    const delay = draw(now);
    // A camera change during draw may have already requested another frame.
    if (!visible || frame !== undefined || !Number.isFinite(delay)) return;
    if (delay > 100) {
      timer = window.setTimeout(invalidate, delay);
      return;
    }
    // Carry fractional display intervals forward, dropping missed deadlines.
    deadline = (now - deadline >= delay ? now : deadline) + delay;
    frame = requestAnimationFrame(tick);
  }
  function invalidate() {
    if (timer !== undefined) window.clearTimeout(timer);
    timer = undefined;
    deadline = 0;
    if (visible && frame === undefined) frame = requestAnimationFrame(tick);
  }
  function setVisible(next: boolean) {
    visible = next;
    if (!visible && frame !== undefined) {
      cancelAnimationFrame(frame);
      frame = undefined;
    }
    invalidate();
  }
  return { invalidate, setVisible };
}

const conversationFps: Record<AvatarState, number> = {
  IDLE: 8,
  LISTENING: 20,
  THINKING: 15,
  SPEAKING: 30,
  SWARM: 15,
  ERROR: 15,
  OFFLINE: 12,
};

// Limit travel per frame at 4 FPS without slowing the face or spark animation.
export function idleSweepDelta(seconds: number) {
  return Math.min(seconds * 0.65, 0.09);
}

// In model space +Y points up. With sin(y * frequency - phase) negative frequency moves down.
export const verticalSweepFrequency = -19.0;

export function avatarSweepStep(seconds: number, state: AvatarState, compact: boolean, vertical: boolean) {
  // Use Studio time even at the lower conversation frame rates.
  const limited = compact && !vertical;
  const elapsed = limited && state === "IDLE" ? idleSweepDelta(seconds) : seconds;
  return elapsed * avatarLighting(state, limited).tempo;
}

export function createConversationFrameGate() {
  let previous: AvatarState | undefined;
  let next = 0;
  let idleSince = 0;
  let lastFps = 0;
  let lastDraw = 0;
  return (now: number, state: AvatarState, hidden: boolean, blinking = false, still = false, interacting = false) => {
    if (hidden) {
      previous = undefined;
      return false;
    }
    const transition = previous !== state;
    if (transition || interacting) idleSince = now;
    if (!transition && still && !interacting) return false;
    const resting = state === "IDLE" && now - idleSince >= 15000;
    const base = resting ? 4 : conversationFps[state];
    const blinkFps = blinking ? 24 : 0;
    const fps = interacting ? 30 : Math.max(base, blinkFps);
    const interval = 1000 / fps;
    // Speed up the frame after blink onset, even from a 250 ms idle interval.
    if (transition) next = now;
    else if (fps !== lastFps) next = lastDraw + interval;
    lastFps = fps;
    if (now + 0.1 < next) return false;
    previous = state;
    lastDraw = now;
    // Drop missed frames after a stall instead of replaying them.
    next = (now - next >= interval ? now : next) + interval;
    return true;
  };
}
