import { avatarLighting, type AvatarState } from "./avatar-state";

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
