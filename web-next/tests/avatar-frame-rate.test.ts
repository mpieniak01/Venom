import assert from "node:assert/strict";
import { it } from "node:test";
import {
  Box3, BoxGeometry, Color, Mesh, MeshBasicMaterial, Object3D, PerspectiveCamera, Scene, Vector3, Vector4,
  type WebGLRenderer, type WebGLRenderTarget,
} from "three";
import {
  canCachePortrait, createStudioPortrait, latticeProjection, portraitBloomBounds, portraitBounds,
} from "../components/avatar/studio-portrait";
import { createAvatarBloom } from "../components/avatar/avatar-bloom";
import { createAvatarSparks, sparkSurfaceIds } from "../components/avatar/avatar-sparks";
import { avatarRenderPlan } from "../components/avatar/avatar-scene";
import { canCacheStudioSweep, sameSweepBase, sweepBounds } from "../components/avatar/studio-sweep";
import { builtInAvatarEffects, horizontalAvatarEffect, verticalAvatarEffect } from "../lib/avatar/effect-presets";
import {
  avatarSweepStep, createConversationFrameGate, createStudioFrameLoop, idleSweepDelta, studioFrameDelay, verticalSweepFrequency,
} from "../components/avatar/avatar-frame-rate";
import { createConversationMotion } from "../components/avatar/conversation-motion";

it("keeps lattice spark IDs and order, including the mask boundary, across view changes", () => {
  const points = new Float32Array([-1, 0, 0, 0.6, 0, 0, 0, 0, 0, 0.29, 0, 0, 0.9, 0, 0]);
  const sparks = createAvatarSparks(points, {});
  const camera = new PerspectiveCamera();
  const root = new Object3D().add(sparks);
  const ids = () => {
    const { start, count } = sparks.geometry.drawRange;
    return Array.from(sparks.geometry.index!.array.slice(start, start + count));
  };
  sparks.selectLattice();
  assert.equal(sparks.geometry.index, null);
  sparks.selectLattice(camera);
  assert.deepEqual(ids(), [1, 3, 4]);
  const buffer = sparks.geometry.index!;
  const version = buffer.version;
  sparks.selectLattice(camera);
  assert.equal(buffer.version, version);
  camera.position.x = 0.5;
  sparks.selectLattice(camera);
  assert.deepEqual(ids(), [4]);
  root.rotation.y = Math.PI;
  sparks.selectLattice(camera);
  assert.deepEqual(ids(), [0]);
  sparks.selectLattice();
  assert.deepEqual(ids(), [0, 1, 2, 3, 4]);
  assert.equal(sparks.geometry.index, buffer);
  sparks.geometry.dispose();
  sparks.material.dispose();
});

it("fits an angled lattice to projected vertices and falls back for a deformed mesh", () => {
  const mesh = new Mesh(new BoxGeometry(), new MeshBasicMaterial());
  mesh.rotation.y = Math.PI / 4;
  mesh.updateMatrixWorld();
  const camera = new PerspectiveCamera(35, 1, 0.05, 32);
  camera.position.set(3, 0, 3);
  camera.lookAt(0, 0, 0);
  camera.updateMatrixWorld();
  const box = new Box3().setFromObject(mesh).applyMatrix4(camera.matrixWorldInverse)
    .applyMatrix4(camera.projectionMatrix);
  const bounds = latticeProjection(mesh, camera)!;
  assert.ok(bounds.min.x > box.min.x && bounds.max.x < box.max.x);
  const vertices = mesh.geometry.attributes.position;
  for (let i = 0; i < vertices.count; i++) {
    const point = new Vector3().fromBufferAttribute(vertices, i).applyMatrix4(mesh.matrixWorld).project(camera);
    assert.ok(bounds.distanceToPoint(point) < 1e-6);
  }
  mesh.morphTargetInfluences = [0.2];
  assert.equal(latticeProjection(mesh, camera), undefined);
  mesh.geometry.dispose();
  mesh.material.dispose();
});

it("caches full Cyber and Lattice portraits independently of the model name", () => {
  const idle = { ...builtInAvatarEffects[0], material: "neural", front: "+Z", state: "IDLE",
    surface: "cyber", jaw: null, blink: null } as const;
  for (const surface of ["cyber", "lattice"] as const) {
    const display = { ...idle, surface };
    assert.ok(canCachePortrait(display, true));
    assert.ok(canCachePortrait({ ...display, state: "LISTENING", effectMode: "full" }, true));
    assert.equal(canCachePortrait(display, false), false);
    for (const patch of [{ material: "clay" }, { surface: "nova" }, { effectMode: "off" },
      { effectMode: "overlay" }, { overlayStrength: 0.1 }, { speed: 0 }, { sourcePicking: true },
      { compareEffects: true }, { state: "OFFLINE" }, { state: "SPEAKING" }] as const) {
      assert.equal(canCachePortrait({ ...display, ...patch }, true), false);
    }
  }
});

it("preserves derivative alignment, scan rails and the entire spark side of the bloom", () => {
  const box = new Box3(new Vector3(-0.45, -0.75, 0), new Vector3(0.35, 0.87, 1));
  const rect = portraitBounds(box, 930, 672)!;
  assert.equal(rect.x % 2, 0);
  assert.equal(rect.y % 2, 0);
  assert.equal(portraitBounds(box, 4096, 4096), undefined);
  const mask = portraitBloomBounds(rect, 930, 672)!;
  assert.ok(mask.x < 166 && mask.x + mask.z > 763);
  assert.ok(mask.z < 930);
  const lattice = portraitBloomBounds(rect, 930, 672, 400)!;
  assert.ok(lattice.x <= rect.x - 50);
  assert.equal(lattice.x + lattice.z, 930);
  assert.equal(portraitBloomBounds(new Vector4(0, 0, 930, 672), 930, 672), undefined);
});

it("keeps paint and depth across listening, restores the live scene and invalidates after orbit", () => {
  const scene = new Scene();
  const root = new Mesh(new BoxGeometry(), new MeshBasicMaterial());
  const sparks = new Object3D();
  const mouth = new MeshBasicMaterial();
  scene.add(root, sparks);
  const camera = new PerspectiveCamera(35, 1, 0.05, 32);
  camera.position.z = 4;
  const passes: number[] = [];
  const uniforms = {
    uCachePass: { value: 0 }, uSweepTime: { value: 0 }, uGlow: { value: 1 }, uActivity: { value: 1 },
    uTint: { value: new Color() }, uCustomTint: { value: false }, uGradation: { value: 0.5 },
  };
  const renderer = {
    extensions: { has: () => true }, domElement: { width: 930, height: 672 },
    getRenderTarget: () => null, setRenderTarget() {},
    render() {
      assert.equal(sparks.visible, false);
      passes.push(uniforms.uCachePass.value);
    },
  } as unknown as WebGLRenderer;
  const cache = createStudioPortrait(renderer, uniforms)!;
  const idle = { ...builtInAvatarEffects[0], material: "neural", front: "+Z", state: "IDLE",
    surface: "cyber", jaw: null, blink: null } as const;
  const draw = () => {
    assert.ok(!root.visible && sparks.visible);
    assert.equal(uniforms.uCachePass.value, 0);
    assert.equal(mouth.color.getHex(), 0xffffff);
  };
  const render = (display: Parameters<typeof cache.render>[0]) =>
    cache.render(display, root, scene, camera, { mouth, sparks, painted: true }, draw);
  assert.ok(render(idle));
  assert.ok(render({ ...idle, state: "LISTENING", glow: 0.5, tint: "#eeeeee" }));
  assert.ok(render(idle));
  assert.deepEqual(passes, [3, 4, 5, 6]);
  cache.invalidate();
  assert.ok(render(idle));
  assert.ok(render({ ...idle, surface: "lattice" }));
  assert.deepEqual(passes, [3, 4, 5, 6, 3, 4, 5, 6, 3, 4, 6]);
  assert.ok(root.visible && sparks.visible);
  assert.equal(scene.children.length, 2);
  cache.dispose();
});

it("skips zero-strength mip generation and restores the canvas scissor for the next portrait", () => {
  let target: WebGLRenderTarget | null = null;
  let scissor = false;
  const draws: (boolean | string)[] = [];
  const renderer = {
    extensions: { has: () => true }, domElement: { width: 930, height: 672 }, autoClear: true,
    getRenderTarget: () => target, setRenderTarget(next: WebGLRenderTarget | null) { target = next; },
    getScissorTest: () => scissor, setScissorTest(value: boolean) { scissor = value; },
    getPixelRatio: () => 1, getScissor() {}, setScissor() {}, clear() {},
    render() { draws.push(target ? target.texture.generateMipmaps : scissor ? "bounded" : "full"); },
  } as unknown as WebGLRenderer;
  const bloom = createAvatarBloom(renderer);
  const scene = new Scene();
  const camera = new PerspectiveCamera();
  bloom.render(scene, camera, 0, 0, 0, new Vector4(10, 0, 800, 672));
  bloom.render(scene, camera, 0.5, 0);
  assert.deepEqual(draws, [false, "bounded", true, "full"]);
  assert.ok(renderer.autoClear);
  bloom.dispose();
});

it("reuses the lit face across listening transitions but rebuilds changed details", () => {
  const iris = { mode: "color", strength: 1, color: "#222222" } as const;
  const idle = { ...builtInAvatarEffects[0], material: "neural", front: "+Z", state: "IDLE", face: { iris } } as const;
  const listening = { ...idle, state: "LISTENING", glow: 0.9, speed: 0.6, tint: "#ddffff", face: { iris: { ...iris } } };
  assert.ok(sameSweepBase(idle, listening));
  assert.ok(sameSweepBase(listening, idle));
  for (const patch of [{ face: {} }, { face: { iris: { ...iris, strength: 0.5 } } },
    { front: "+X" }, { density: 0.21 }, { gradation: 0.67 }, { material: "pearl" },
    { effectMode: "overlay" }, { skinColor: "#111111" }, { skinTexture: {} as HTMLImageElement },
    { direction: idle.direction === "vertical" ? "horizontal" : "vertical" }, { dimLighting: true }] as const) {
    assert.equal(sameSweepBase(idle, { ...idle, ...patch }), false);
  }
});

it("shares the static sweep across materials and states without freezing live geometry", () => {
  const model = { meshOnly: true, originalSweepReady: () => true };
  const display = { ...verticalAvatarEffect, front: "+Z", material: "neural", effectMode: "overlay",
    overlayStrength: 0.6, state: "IDLE", jaw: null, blink: null } as const;
  const eligible = (patch: Partial<Parameters<typeof canCacheStudioSweep>[0]>, caps = model, hasJaw = true) => {
    const next = { ...display, ...patch };
    return canCacheStudioSweep(next, avatarRenderPlan(next), caps, hasJaw);
  };
  for (const effect of [horizontalAvatarEffect, verticalAvatarEffect]) {
    for (const material of ["original", "natural", "neural", "texture", "pearl", "color", "copper", "clay"] as const) {
      for (const state of ["IDLE", "LISTENING", "THINKING", "SWARM", "ERROR"] as const) {
        assert.ok(eligible({ ...effect, material, state }));
      }
    }
  }
  assert.ok(eligible({ effectMode: "full", overlayStrength: 0 }));
  assert.ok(eligible({ state: "SPEAKING" }, model, false));
  assert.ok(eligible({ material: "clay" }, { ...model, originalSweepReady: () => false }));
  assert.equal(eligible({ material: "original" }, { ...model, originalSweepReady: () => false }), false);
  assert.equal(eligible({}, { ...model, meshOnly: false }), false);
  for (const patch of [{ state: "SPEAKING" }, { state: "OFFLINE" }, { compareEffects: true }, { sourcePicking: true },
    { effectMode: "off" }, { overlayStrength: 0 }, { speed: 0 }, { surface: "cyber" }, { material: "clay", effectMode: "legacy" }] as const) {
    assert.equal(eligible(patch), false);
  }
  const stronger = { ...display, overlayStrength: 0.9 };
  assert.ok(sameSweepBase(display, stronger));
});

it("clips the sweep to guarded device pixels, skipping offscreen and oversized buffers", () => {
  const box = new Box3(new Vector3(-0.5, -0.5, -1), new Vector3(0.5, 0.5, 1));
  assert.deepEqual(sweepBounds(box, 930, 672)?.toArray(), [230, 166, 470, 340]);
  assert.equal(sweepBounds(box, 4096, 4096), undefined);
  box.translate(new Vector3(-0.75, 0.75, 0));
  assert.deepEqual(sweepBounds(box, 800, 600)?.toArray(), [0, 373, 302, 227]);
  box.translate(new Vector3(-1, 0, 0));
  assert.equal(sweepBounds(box, 800, 600), undefined);
});

it("sleeps on static Studio materials, paused comparisons and settled offline portraits", () => {
  const idle = { state: "IDLE", jaw: null, blink: null, speed: 0.4 } as const;
  const delay = (display: Parameters<typeof studioFrameDelay>[0], effect = true, fading = false) =>
    studioFrameDelay(display, 0, effect, fading, true, true);
  assert.equal(delay(idle, false), Infinity);
  assert.equal(delay({ ...idle, speed: 0 }), Infinity);
  assert.equal(delay({ ...idle, compareEffects: true }), Infinity);
  assert.equal(delay({ ...idle, compareEffects: true, playComparedEffects: true }), 1000 / 18);
  assert.equal(delay({ ...idle, state: "OFFLINE" }), Infinity);
  assert.equal(delay({ ...idle, state: "OFFLINE" }, false, true), 1000 / 36);
  assert.equal(delay({ ...idle, surface: "cyber" }), 1000 / 24);
  assert.equal(delay({ ...idle, state: "THINKING" }), 1000 / 36);
  assert.equal(delay({ ...idle, state: "SPEAKING" }, false), 1000 / 72);
  const paused = { ...idle, state: "SPEAKING", compareEffects: true } as const;
  assert.equal(delay(paused), Infinity);
  const playing = { ...paused, getSpeechJaw: () => 0.6 };
  assert.equal(delay(playing), 1000 / 72);
  assert.equal(delay({ ...playing, jaw: 0 }), Infinity);
});

it("wakes a static face for automatic blinks only when the model supports them", () => {
  const pose = { state: "LISTENING", jaw: null, blink: null, speed: 0.4 } as const;
  assert.equal(studioFrameDelay(pose, 0, false, false, false, false), Infinity);
  assert.equal(studioFrameDelay({ ...pose, blink: 0.5 }, 0, false, false, true, true), Infinity);
  assert.equal(studioFrameDelay(pose, 0, false, false, true, true), 4680);
  assert.equal(studioFrameDelay(pose, 4.8, false, false, true, true), 1000 / 36);
  assert.ok(studioFrameDelay(pose, 5, false, false, true, true) > 4700);
});

it("paces Studio renders, wakes on edits and cancels pending frames outside the viewport", () => {
  const callbacks = new Map<number, FrameRequestCallback>();
  const original = { requestAnimationFrame: globalThis.requestAnimationFrame, cancelAnimationFrame: globalThis.cancelAnimationFrame };
  let id = 0;
  globalThis.requestAnimationFrame = (fn) => { callbacks.set(++id, fn); return id; };
  globalThis.cancelAnimationFrame = (handle) => { callbacks.delete(handle); };
  function tick(now: number) {
    const pending = [...callbacks.values()];
    callbacks.clear();
    for (const fn of pending) fn(now);
  }
  try {
    let frames = 0;
    let delay = 1000 / 18;
    const loop = createStudioFrameLoop(() => { frames++; return delay; });
    loop.setVisible(true);
    for (let i = 0; i < 144; i++) tick(i * 1000 / 144);
    assert.equal(frames, 18);
    loop.setVisible(false);
    loop.invalidate();
    assert.equal(callbacks.size, 0);
    delay = Infinity;
    loop.setVisible(true);
    tick(2000);
    assert.equal(frames, 19);
    assert.equal(callbacks.size, 0);
    loop.invalidate();
    loop.invalidate();
    tick(2007);
    assert.equal(frames, 20);
    assert.equal(callbacks.size, 0);
  } finally {
    Object.assign(globalThis, original);
  }
});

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

it("keeps breathing without a 24 FPS blink burst on models without movable lids", () => {
  const camera = new PerspectiveCamera();
  camera.position.z = 4.71;
  const motion = createConversationMotion(() => 0.5);
  for (const time of [5, 5.1, 10, 10.1]) {
    const pose = motion(camera, "IDLE", time, 1 / 8, false, false);
    assert.equal(pose.blinking, false);
    assert.equal(pose.blink, 0);
    assert.notEqual(pose.camera.position.x, 0);
  }
  assert.equal(motion(camera, "IDLE", 13.2, 1 / 8, false, true).blinking, true);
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

it("moves the vertical pulse down at Studio speed through idle, blinks and speech", () => {
  for (const state of ["IDLE", "LISTENING", "THINKING", "SPEAKING"] as const) {
    const studio = avatarSweepStep(1 / 60, state, false, true) * 60;
    assert.ok(studio / verticalSweepFrequency < 0);
    for (const fps of [4, 8, 15, 20, 24, 30]) {
      const chat = avatarSweepStep(1 / fps, state, true, true) * fps;
      assert.ok(Math.abs(chat - studio) < 1e-10);
    }
  }
});

it("softens idle sweeps at 8 and 4 FPS and during blinks at 24 FPS", () => {
  assert.equal(idleSweepDelta(1 / 8), 0.65 / 8);
  assert.equal(idleSweepDelta(1 / 4), 0.09);
  assert.equal(idleSweepDelta(1 / 24), idleSweepDelta(1 / 8) / 3);
});

it("keeps all eight overlays in the base camera and skips their extra pass at zero", () => {
  for (const effect of builtInAvatarEffects) {
    for (const material of ["original", "natural", "neural", "texture", "pearl", "color", "copper", "clay"] as const) {
      const display = { material, surface: effect.surface, effectMode: "overlay", overlayStrength: 0.6 } as const;
      const base = { staticNeural: material === "neural", view: undefined };
      assert.deepEqual(avatarRenderPlan(display), {
        ...base, surface: effect.surface, overlay: 0.6, detailStrength: 0.6,
      });
      const plain = { ...base, surface: undefined, overlay: 0, detailStrength: 0 };
      assert.deepEqual(avatarRenderPlan({ ...display, overlayStrength: 0 }), plain);
      assert.deepEqual(avatarRenderPlan({ ...display, effectMode: "off" }), plain);
    }
  }
});

it("keeps Supernova and Cyber on the face without sampling an extra particle cloud", () => {
  for (const surface of ["nova", "cyber"] as const) {
    for (const effectMode of ["full", "overlay"] as const) {
      const plan = avatarRenderPlan({ material: "neural", surface, effectMode,
        overlayStrength: effectMode === "overlay" ? 0.6 : 0 });
      assert.equal(plan.surface, surface);
      assert.equal(surface in sparkSurfaceIds, false);
    }
  }
  assert.ok("lattice" in sparkSurfaceIds);
});

it("retains portrait framing and the original bloom path for existing profiles", () => {
  const display = { material: "neural", surface: "cyber" } as const;
  const portrait = { surface: "cyber", view: "cyber", overlay: 0, detailStrength: 0, staticNeural: false };
  assert.deepEqual(avatarRenderPlan(display), portrait);
  assert.deepEqual(avatarRenderPlan({ ...display, effectMode: "full" }), portrait);
  assert.deepEqual(avatarRenderPlan({ ...display, material: "original", effectMode: "legacy", overlayStrength: 0.7 }),
    { ...portrait, view: undefined, overlay: 0.7 });
  assert.deepEqual(avatarRenderPlan({ ...display, effectMode: "off", keepNeuralFraming: true }),
    { ...portrait, surface: undefined, staticNeural: true });
});
