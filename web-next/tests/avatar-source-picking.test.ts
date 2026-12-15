import assert from "node:assert/strict";
import { it } from "node:test";
import { BufferGeometry, Float32BufferAttribute, Group, Mesh, MeshBasicMaterial, PerspectiveCamera } from "three";
import { mouthInteriorMeshName } from "../components/avatar/avatar-model";
import { createAvatarSourcePicking } from "../components/avatar/avatar-source-picking";
import type { AvatarEffectSource } from "../lib/avatar/effect-presets";

class TestCanvas extends EventTarget {
  style = { cursor: "" };

  getBoundingClientRect() {
    return { left: 20, top: 40, width: 400, height: 300 };
  }

  emit(name: string, x = 220, y = 190) {
    this.dispatchEvent(Object.assign(new Event(name), {
      pointerId: 1, clientX: x, clientY: y, isPrimary: true, button: 0,
    }));
  }
}

it("picks a rest-space source on a rotated model and moves the marker with its morph", () => {
  const canvas = new TestCanvas();
  const turntable = new Group();
  turntable.rotation.y = Math.PI / 2;
  const model = new Group();
  turntable.add(model);
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new Float32BufferAttribute([-2, -2, 0, 2, -2, 0, 0, 2, 0], 3));
  geometry.morphAttributes.position = [new Float32BufferAttribute([-2, -1.5, 0, 2, -1.5, 0, 0, 2.5, 0], 3)];
  const material = new MeshBasicMaterial();
  const mesh = new Mesh(geometry, material);
  assert.ok(mesh.morphTargetInfluences);
  mesh.morphTargetInfluences[0] = 1;
  model.add(mesh);
  const camera = new PerspectiveCamera(35, 4 / 3, 0.05, 32);
  camera.position.set(5, 0, 0);
  camera.lookAt(0, 0, 0);

  const sources: AvatarEffectSource[] = [];
  const picking = createAvatarSourcePicking(
    canvas as unknown as HTMLCanvasElement, camera, turntable, (source) => sources.push(source),
  );
  const marker = turntable.children.find((child) => child !== model);
  assert.ok(marker);
  picking.setModel(model);
  picking.update(true, undefined);
  assert.equal(canvas.style.cursor, "crosshair");

  // Returning to the starting coordinates before releasing still counts as a drag.
  canvas.emit("pointerdown");
  canvas.emit("pointermove", 280, 225);
  canvas.emit("pointermove");
  canvas.emit("pointerup");
  assert.equal(sources.length, 0);

  canvas.emit("pointerdown");
  canvas.emit("pointerup");
  assert.equal(sources.length, 1);
  const [source] = sources;
  assert.equal(source.meshIndex, 0);
  assert.ok(Math.abs(source.point[1] + 0.5) < 1e-5);
  picking.update(true, source);
  assert.equal(marker.visible, true);
  assert.ok(Math.abs(marker.position.y) < 1e-5);

  mesh.morphTargetInfluences[0] = 0;
  picking.update(true, source);
  assert.ok(Math.abs(marker.position.y + 0.5) < 0.01);
  picking.update(false, source);
  assert.equal(marker.visible, false);
  assert.equal(canvas.style.cursor, "");

  // A click into the mouth should not select a triangle behind its interior.
  const interior = new Mesh(geometry, material);
  interior.name = mouthInteriorMeshName;
  interior.position.z = 0.5;
  model.add(interior);
  picking.setModel(model);
  picking.update(true, source);
  canvas.emit("pointerdown");
  canvas.emit("pointerup");
  assert.equal(sources.length, 1);

  picking.dispose();
  assert.deepEqual(turntable.children, [model]);
  geometry.dispose();
  material.dispose();
});
