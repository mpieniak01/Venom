import assert from "node:assert/strict";
import { it } from "node:test";
import { createConversationFrameGate } from "../components/avatar/avatar-frame-rate";

it("paces conversation rendering independently of display refresh rate", () => {
  for (const hz of [60, 90, 120, 144]) {
    for (const [state, fps] of [
      ["IDLE", 12], ["LISTENING", 20], ["THINKING", 15], ["SPEAKING", 30],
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

it("draws new states immediately, skips hidden frames and drops missed deadlines", () => {
  const render = createConversationFrameGate();
  assert.ok(render(0, "IDLE", false));
  assert.ok(render(7, "SPEAKING", false));
  assert.ok(!render(14, "SPEAKING", true));
  assert.ok(render(21, "SPEAKING", false));
  assert.ok(render(5000, "SPEAKING", false));
  assert.ok(!render(5007, "SPEAKING", false));
});
