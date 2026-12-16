import type { AvatarState } from "./avatar-state";

const conversationFps: Record<AvatarState, number> = {
  IDLE: 12,
  LISTENING: 20,
  THINKING: 15,
  SPEAKING: 30,
  SWARM: 15,
  ERROR: 15,
  OFFLINE: 12,
};

export function createConversationFrameGate() {
  let previous: AvatarState | undefined;
  let next = 0;
  return (now: number, state: AvatarState, hidden: boolean) => {
    if (hidden) {
      previous = undefined;
      return false;
    }
    // Draw transitions immediately. Keep fractional intervals across refreshes.
    if (previous !== state) next = now;
    if (now + 0.1 < next) return false;
    previous = state;
    const interval = 1000 / conversationFps[state];
    // Drop missed frames after a stall instead of replaying them.
    next = (now - next >= interval ? now : next) + interval;
    return true;
  };
}
