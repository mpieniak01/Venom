import { Euler, PerspectiveCamera, Quaternion } from "three";
import type { AvatarState } from "./avatar-state";

// Move the viewpoint around the face so world-space effects stay attached
// and the small offsets never feed back into the user's orbit controls.
export function createConversationMotion(random = Math.random) {
  const view = new PerspectiveCamera();
  const angles = new Euler();
  const rotation = new Quaternion();
  let listening = 0;
  const interval = () => 3 + random() * 4;
  let nextBlink = interval();
  let blinkStart = -1;

  return (camera: PerspectiveCamera, state: AvatarState, elapsed: number, delta: number, reduced: boolean,
    canBlink = true) => {
    if (reduced || state === "OFFLINE" || state === "ERROR") {
      listening = 0;
      blinkStart = -1;
      nextBlink = elapsed + 3;
      return { camera, blink: 0, blinking: false };
    }

    if (!canBlink) {
      blinkStart = -1;
      nextBlink = elapsed + 3;
    } else if (elapsed >= nextBlink) {
      blinkStart = elapsed;
      nextBlink = elapsed + interval();
    }
    // Signal onset even on the first frame when the lids are still open.
    const age = elapsed - blinkStart;
    const blink = Math.max(0, Math.min(1, age / 0.08, (0.30 - age) / 0.13));
    listening += ((state === "LISTENING" ? 1 : 0) - listening) * (1 - Math.exp(-delta * 5));
    const breath = Math.sin(elapsed * 1.48);
    const yaw = 0.019 * Math.sin(elapsed * 0.94) + 0.007 * Math.sin(elapsed * 1.61);
    rotation.setFromEuler(angles.set(0.006 * breath - 0.032 * listening, yaw, 0));
    view.copy(camera, false);
    view.position.applyQuaternion(rotation);
    view.quaternion.premultiply(rotation);
    view.translateY(-0.013 * breath);
    view.rotateZ(0.032 * listening);
    return { camera: view, blink, blinking: age < 0.30 };
  };
}
