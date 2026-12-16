import assert from "node:assert/strict";
import { it } from "node:test";
import { PerspectiveCamera } from "three";
import { createConversationFrameGate, sweepDelta } from "../components/avatar/avatar-frame-rate";
import { createConversationMotion } from "../components/avatar/conversation-motion";

it("closes and reopens the lids across state changes even at idle cadence", () => {
  const camera = new PerspectiveCamera();
  const motion = createConversationMotion(() => 0.5);
  const blink = (time: number) => motion(camera, "IDLE", time, 1 / 12, false).blink;
  assert.equal(blink(4.99), 0);
  assert.equal(blink(5), 0);
  assert.equal(blink(5 + 1 / 12), 1);
  assert.equal(motion(camera, "SPEAKING", 5.13, 1 / 30, false).blink, 1);
  assert.ok(blink(5.25) > 0 && blink(5.25) < 1);
  assert.equal(blink(5.34), 0);
  assert.equal(blink(10), 0);
  assert.equal(blink(10.09), 1);
});

it("breathes without orbit drift and eases back from listening", () => {
  const camera = new PerspectiveCamera();
  camera.position.z = 4.71;
  const motion = createConversationMotion();
  const rest = motion(camera, "IDLE", 1, 0.08, false).camera.clone();
  assert.ok(Math.abs(rest.position.x) > 0.05 && Math.abs(rest.position.y) > 0.01);
  const tilt = motion(camera, "LISTENING", 1, 0.05, false).camera.quaternion.angleTo(rest.quaternion);
  assert.ok(tilt > 0 && tilt < 0.05);
  const returning = motion(camera, "IDLE", 1, 0.08, false).camera.quaternion.angleTo(rest.quaternion);
  assert.ok(returning > 0 && returning < tilt);
  assert.deepEqual(camera.position.toArray(), [0, 0, 4.71]);
  assert.equal(camera.quaternion.w, 1);
  for (const state of ["OFFLINE", "ERROR", "IDLE"] as const) {
    const pose = motion(camera, state, 5, 0.08, state === "IDLE");
    assert.equal(pose.camera, camera);
    assert.equal(pose.blink, 0);
  }
});

it("paces conversation rendering independently of display refresh rate", () => {
  for (const hz of [60, 90, 120, 144]) {
    for (const [state, fps] of [
      ["IDLE", 8], ["LISTENING", 20], ["THINKING", 15], ["SPEAKING", 30],
      ["SWARM", 15], ["ERROR", 15], ["OFFLINE", 12],
    ] as const) {
      const render = createConversationFrameGate();
      let frames = 0;
      for (let tick = 0; tick < hz * 10; tick++) {
        if (render(tick * 1000 / hz, state, false)) frames++;
      }
      assert.equal(frames, fps * 10, state + " at " + hz + " Hz");
    }
  }
});

it("keeps a full blink at 24 FPS during deep idle without resetting the idle timer", () => {
  const render = createConversationFrameGate();
  const camera = new PerspectiveCamera();
  const motion = createConversationMotion(() => 0.5);
  const frames: number[] = [];
  const times: number[] = [];
  let blinking = false;
  for (let tick = 0; tick < 22 * 120; tick++) {
    const now = tick * 1000 / 120;
    if (!render(now, "IDLE", false, blinking)) continue;
    const pose = motion(camera, "IDLE", now / 1000, 0.05, false);
    blinking = pose.blinking;
    // At 4 FPS the scheduled blink starts on the next available frame.
    if (now >= 20000 && (blinking || (frames.length && frames.at(-1) !== 0))) {
      frames.push(pose.blink);
      times.push(now);
    }
  }
  assert.ok(frames.length >= 8);
  assert.ok(frames.includes(1));
  assert.equal(frames.at(-1), 0);
  assert.ok(Math.abs((times[1] - times[0]) - 1000 / 24) < 0.1);
  assert.ok(render(22500, "IDLE", false));
  assert.ok(!render(22625, "IDLE", false));
  assert.ok(render(22750, "IDLE", false));
  assert.ok(render(22800, "LISTENING", false));
  assert.ok(render(22801, "IDLE", false));
  assert.ok(render(22926, "IDLE", false));
});

it("pauses settled scenes and wakes for interaction, visibility and state changes", () => {
  const render = createConversationFrameGate();
  assert.ok(render(0, "IDLE", false));
  assert.ok(!render(2000, "IDLE", false, false, true));
  assert.ok(render(2010, "IDLE", false, false, true, true));
  assert.ok(!render(3000, "IDLE", true, true, false, true));
  assert.ok(render(3010, "IDLE", false, false, true));
  assert.ok(render(3020, "SPEAKING", false, true));
  assert.ok(render(3054, "SPEAKING", false, true));
});

it("draws new states immediately, skips hidden frames and drops missed deadlines", () => {
  const render = createConversationFrameGate();
  assert.ok(render(0, "IDLE", false));
  assert.ok(render(7, "SPEAKING", false));
  assert.ok(!render(14, "SPEAKING", true));
  assert.ok(render(21, "SPEAKING", false));
  assert.ok(render(5000, "SPEAKING", false));
  assert.ok(!render(5007, "SPEAKING", false));
});

it("softens idle sweeps at 8 and 4 FPS without changing Studio or active states", () => {
  assert.equal(sweepDelta(1 / 8, true, "IDLE"), 0.65 / 8);
  assert.equal(sweepDelta(1 / 4, true, "IDLE"), 0.09);
  assert.equal(sweepDelta(1 / 24, true, "IDLE"), sweepDelta(1 / 8, true, "IDLE") / 3);
  assert.equal(sweepDelta(0.1, false, "IDLE"), 0.1);
  assert.equal(sweepDelta(1 / 15, true, "THINKING"), 1 / 15);
});
