import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { it } from "node:test";
import {
  BufferGeometry, Float32BufferAttribute, Group, InstancedMesh, Line, LineBasicMaterial, Matrix4, Mesh,
  MeshPhongMaterial, MeshStandardMaterial, PerspectiveCamera, PlaneGeometry, Points, PointsMaterial, Raycaster, Texture, Vector3,
  type WebGLRenderer,
} from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { FBXLoader } from "three/addons/loaders/FBXLoader.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OBJLoader } from "three/addons/loaders/OBJLoader.js";
import {
  applyAvatarView, readAvatarView, avatarFaceProfile, avatarFaceRegionAttribute, avatarLipSeam, fitAvatarFace, portraitFraming,
  setAvatarFaceRegionCoordinates,
} from "../components/avatar/avatar-face-fit";
import {
  animateAvatarFace, avatarLayers, avatarLighting, avatarStageEffects, avatarStates,
  chatAvatarState, initialAvatarPose, updateAvatarPose,
} from "../components/avatar/avatar-state";
import { advanceVoiceJaw, avatarSpeechJaw, prepareSpeechCues } from "../components/avatar/avatar-speech-timeline";
import { disposeAvatarModel, mouthInteriorMeshName, prepareAvatarModel, restoreTripoMaps } from "../components/avatar/avatar-model";
import { createAvatarFaceMaterial } from "../components/avatar/avatar-materials";
import { sampleAvatarSurface } from "../components/avatar/avatar-sampling";
import { builtInAvatarEffects, cinematicAvatarEffects, resolveAvatarEffect, restoredAvatarEffect } from "../lib/avatar/effect-presets";
import { avatarAppearance, builtInAvatarModels, importedAvatarLabel, isAvatarModelFile } from "../lib/avatar/model-library";

it("classifies imported geometry and every native material before caching the Studio overlay", () => {
  const prepare = (material: MeshStandardMaterial, extra = new Group()) => {
    const body = new Mesh(new PlaneGeometry(), [new MeshPhongMaterial(), material]);
    return prepareAvatarModel(new Group().add(body, new Mesh(new PlaneGeometry()), extra));
  };
  const solid = prepare(new MeshStandardMaterial());
  assert.ok(solid.meshOnly && solid.originalSweepReady());
  const map = new Texture();
  const textured = prepare(new MeshStandardMaterial({ map }));
  assert.equal(textured.originalSweepReady(), false);
  map.image = { width: 16, height: 16 };
  assert.equal(textured.originalSweepReady(), true);
  for (const options of [{ transparent: true }, { alphaTest: 0.3 }, { depthWrite: false }]) {
    assert.equal(prepare(new MeshStandardMaterial(options)).originalSweepReady(), false);
  }
  for (const primitive of [new Line(), new Points()]) {
    assert.equal(prepare(new MeshStandardMaterial(), new Group().add(primitive)).meshOnly, false);
  }
});

it("restores legacy effect selection and preserves customized settings independently of local presets", () => {
  for (const { id, name, ...settings } of builtInAvatarEffects) {
    const saved = { ...settings, glow: 0, speed: 0.13, origin: { point: [0, 0, 1] as [number, number, number] } };
    assert.deepEqual(restoredAvatarEffect(saved), { ...saved, id, name });
    const custom = { ...saved, id: "my-effect", name: "Blue" };
    assert.deepEqual(restoredAvatarEffect(custom), custom);
  }
});

it("restores both Studio angles independently of chat framing and resets legacy profiles", () => {
  const studio = new OrbitControls(new PerspectiveCamera());
  studio.object.position.setFromSphericalCoords(4.71, 1.87, -0.91);
  studio.update();
  const saved = readAvatarView(studio, 4.71);
  assert.equal(saved.distanceScale, 1);
  const chat = new OrbitControls(new PerspectiveCamera());
  chat.enableDamping = true;
  applyAvatarView(chat, 6, 0.154, saved);
  chat.update();
  assert.ok(Math.abs(chat.object.position.length() - 6) < 1e-10);
  assert.ok(Math.abs(chat.getAzimuthalAngle() + 0.91) < 1e-10);
  assert.ok(Math.abs(chat.getPolarAngle() - 1.87) < 1e-10);
  assert.equal(chat.enableDamping, true);
  applyAvatarView(chat, 4.22, 0.154, { azimuth: 0, polar: 1.2 });
  assert.equal(chat.getAzimuthalAngle(), 0);
  assert.ok(Math.abs(chat.getPolarAngle() - 1.2) < 1e-10);
  applyAvatarView(chat, 4.22, 0.154);
  assert.ok(Math.abs(chat.getAzimuthalAngle() - 0.154) < 1e-10);
  assert.ok(Math.abs(chat.object.position.y / chat.object.position.z - 0.034 / Math.cos(0.154)) < 1e-10);
});

it("keeps relative zoom across portrait sizes and clamps wheel travel before saving", () => {
  const camera = new PerspectiveCamera();
  const controls = new OrbitControls(camera);
  applyAvatarView(controls, 4.22, 0.154);
  camera.position.setLength(4.22 * 1.25);
  controls.update();
  const view = readAvatarView(controls, 4.22);
  assert.equal(view.distanceScale, 1.25);
  applyAvatarView(controls, 6, 0, view);
  assert.ok(Math.abs(controls.getDistance() - 7.5) < 1e-10);
  for (const [radius, scale] of [[0.1, 0.6], [200, 2]]) {
    camera.position.setLength(radius);
    controls.update();
    assert.ok(Math.abs(controls.getDistance() - 6 * scale) < 1e-10);
    assert.equal(readAvatarView(controls, 6).distanceScale, scale);
  }
  applyAvatarView(controls, 4.71, 0);
  assert.equal(readAvatarView(controls, 4.71).distanceScale, 1);
});

it("uses the saved chat pose between words and composes blinks without locking speech", () => {
  const rest = { ...initialAvatarPose, jaw: 0.2, blink: 0.4 };
  const speaking = { ...rest, state: "SPEAKING" as const, getSpeechJaw: () => 0.85 };
  assert.deepEqual(animateAvatarFace(rest, 0, false, 0), { jaw: 0.2, blink: 0.4 });
  assert.deepEqual(animateAvatarFace(speaking, 1, false, 0.5), { jaw: 0.85, blink: 0.7 });
  assert.deepEqual(animateAvatarFace(rest, 2, false, 1), { jaw: 0.2, blink: 1 });
  assert.deepEqual(animateAvatarFace(rest, 3, false, 0), { jaw: 0.2, blink: 0.4 });
  assert.deepEqual(animateAvatarFace(speaking, 4, true, 0), { jaw: 0.2, blink: 0.4 });
  assert.deepEqual(animateAvatarFace(initialAvatarPose, 5, false, 0), { jaw: 0, blink: 0 });
});

it("uses the native texture orientation for glTF and FBX while preserving projected coordinates", () => {
  const support = { iris: true, lips: true };
  const shaderSource = "#include <begin_vertex>";
  const nativeGlTf = createAvatarFaceMaterial(support, undefined, new MeshPhongMaterial(), false);
  const nativeFbx = createAvatarFaceMaterial(support, undefined, new MeshPhongMaterial(), true);
  const base = new MeshStandardMaterial();
  for (const region of ["iris", "lips", "projected"] as const) {
    const source = (faceMaterial: typeof nativeGlTf) => {
      const material = faceMaterial.decorate(base, region);
      const shader = {
        uniforms: {}, vertexShader: shaderSource, fragmentShader: "#include <map_fragment>",
      } as Parameters<typeof material.onBeforeCompile>[0];
      material.onBeforeCompile(shader, {} as WebGLRenderer);
      return { vertex: shader.vertexShader, key: material.customProgramCacheKey() };
    };
    const gltf = source(nativeGlTf);
    const fbx = source(nativeFbx);
    if (region === "projected") {
      assert.equal(gltf.vertex, fbx.vertex);
      assert.ok(gltf.vertex.includes(`vAvatarFaceRegion = ${avatarFaceRegionAttribute};`));
    } else {
      assert.ok(gltf.vertex.includes("vAvatarFaceRegion = vec4(uv.x, 1. - uv.y, 0., 0.);"));
      assert.ok(fbx.vertex.includes("vAvatarFaceRegion = vec4(uv, 0., 0.);"));
      assert.notEqual(gltf.key, fbx.key);
    }
  }
  nativeGlTf.dispose();
  nativeFbx.dispose();
});

it("follows the current chat turn after a failure without clearing the conversation", () => {
  const failed = { role: "assistant", status: "FAILED" } as const;
  const retry = { role: "user" } as const;
  const completed = { role: "assistant", status: "COMPLETED" } as const;
  assert.equal(chatAvatarState([failed], false), "ERROR");
  assert.equal(chatAvatarState([failed, retry], true), "THINKING");
  assert.equal(chatAvatarState([failed, retry, completed], false), "IDLE");
  assert.equal(chatAvatarState([failed, retry, { ...completed, policyBlocked: true }], false), "ERROR");
  assert.equal(chatAvatarState([failed, retry, { ...completed, status: "CANCELLED" }], false), "IDLE");
});

it("boosts idle light only in conversation and preserves alert and offline signals", () => {
  const idle = avatarLighting("IDLE", true);
  assert.ok(idle.activity > avatarStates.IDLE.activity && idle.tempo > avatarStates.IDLE.tempo);
  assert.ok(idle.activity < avatarLighting("LISTENING", true).activity);
  const states = ["IDLE", "LISTENING", "THINKING", "SPEAKING"] as const;
  assert.equal(new Set(states.map(state => avatarLighting(state, true).color)).size, states.length);
  for (const state of states) assert.equal(avatarLighting(state, false), avatarStates[state]);
  for (const state of ["ERROR", "OFFLINE", "SWARM"] as const) {
    assert.equal(avatarLighting(state, true), avatarStates[state]);
  }
});

it("rests with open eyes and a closed jaw, retaining automatic speech and active blinking", () => {
  for (const reduced of [true, false]) {
    for (const time of [0, 4.8, 9.9]) {
      assert.deepEqual(animateAvatarFace(initialAvatarPose, time, reduced), { jaw: 0, blink: 0 });
    }
  }
  const listening = updateAvatarPose(initialAvatarPose, { state: "LISTENING" });
  assert.equal(animateAvatarFace(listening, 4.8, false).blink, 1);
  assert.equal(animateAvatarFace(listening, 4.8, true).blink, 0);
});

it("keeps partial updates and returns to procedural motion when an override is released", () => {
  const pose = updateAvatarPose(initialAvatarPose, { state: "SPEAKING", jaw: 1.2, blink: 0 });
  assert.deepEqual(pose, { state: "SPEAKING", jaw: 1, blink: 0 });
  const next = updateAvatarPose(pose, { state: "toString", jaw: null, blink: Number.NaN });
  assert.equal(next.state, "SPEAKING");
  assert.deepEqual(animateAvatarFace(next, 0, false), { jaw: 0.4, blink: 0 });
  assert.deepEqual(animateAvatarFace(next, 0, true), { jaw: 0, blink: 0 });
});

it("registers eye centers, aperture and lip seams from the four imported meshes independently of units", () => {
  const samples = [
    { name: "Mira", size: [0.781738, 0.999512, 0.671387], count: 44439,
      eyes: [-0.281, 0.276, 0.305, 0.571], height: 0.089, mouth: [0.001, -0.237] },
    { name: "Vega", size: [0.748535, 0.999512, 0.633301], count: 41016,
      eyes: [-0.249, 0.270, 0.291, 0.622], height: 0.087, mouth: [0.009, -0.272] },
    { name: "Tutankhamun", size: [82.373, 99.951, 82.080], count: 70506,
      eyes: [-0.191, 0.179, 0.483, 0.484], height: 0.059, mouth: [0.014, 0.159] },
    { name: "Tripo OBJ", size: [0.587402, 0.950684, 0.697754], count: 46404,
      eyes: [-0.234, 0.242, 0.153, 0.550], height: 0.081, mouth: [0.003, -0.357] },
  ];
  for (const { name, size, count, eyes: [left, right, y, z], height, mouth } of samples) {
    const bounds = new Vector3().fromArray(size);
    const profile = avatarFaceProfile(bounds, count);
    assert.ok(profile);
    const { sclera, lids } = setAvatarFaceRegionCoordinates(new Mesh(new PlaneGeometry()), profile, new Matrix4());
    assert.ok(sclera[0] > 0 && sclera[0] < 0.11);
    assert.ok(sclera[1] >= 0 && sclera[1] < 0.58);
    assert.ok(lids.every(rim => rim.x <= rim.y && rim.z <= rim.w));
    if (name === "Vega") assert.ok(lids[18].y > lids[18].x && lids[2].w > lids[2].z);
    if (name === "Tutankhamun") assert.ok(lids[2].y > lids[2].x && lids[19].w > lids[19].z);
    const { lipX, lipY, halfMouth, lipOffsets } = profile;
    for (let i = 0; i < lipOffsets.length - 1; i++) {
      const a = lipY + lipOffsets[i] / 1000;
      const b = lipY + lipOffsets[i + 1] / 1000;
      for (let k = 0; k <= 10; k++) {
        const x = lipX + halfMouth * (2 * (i + k / 10) / (lipOffsets.length - 1) - 1);
        const y = avatarLipSeam(x, profile);
        assert.ok(y >= Math.min(a, b) - 1e-8 && y <= Math.max(a, b) + 1e-8);
        if (k === 0) assert.ok(Math.abs(y - a) < 1e-8);
      }
    }
    const fit = fitAvatarFace(bounds.clone().multiplyScalar(5), count);
    assert.ok(fit);
    assert.equal(fit.name, name);
    for (const x of [left, right]) {
      const pupil = new Vector3(x, y, z).applyMatrix4(fit.transform);
      assert.ok(pupil.distanceTo(new Vector3(Math.sign(x) * 0.316, 0.159, 0.61)) < 0.003);
    }
    const lip = new Vector3(mouth[0], mouth[1], 0).applyMatrix4(fit.transform);
    assert.ok(Math.abs(lip.x) < 0.001 && Math.abs(lip.y + 0.5) < 0.001);
    assert.ok(Math.abs(height * fit.transform.elements[5] * fit.eye.y - 0.116) < 0.001);
    assert.ok(fit.shape.y < -0.5 && fit.shape.x > -0.5 && fit.shape.x < 0.159);
    const frame = portraitFraming(fit, 0.56, 4.22, 35, 1);
    const eyeLine = 0.5 - frame.top - frame.scale * (y - 0.034 * z) / (2 * (4.22 - z) * Math.tan(35 * Math.PI / 360));
    assert.ok(eyeLine > 0.30 && eyeLine < 0.34);
    assert.equal(fitAvatarFace(bounds, count + 1), undefined);
    assert.equal(fitAvatarFace(bounds.setX(size[0] * 1.2), count), undefined);
  }
});

it("loads archived heads without shifting their neutral vertices or separating their lips", () => {
  for (const [name, path] of [
    ["Mira", "wsPFyoAjIRq-bKeV3-TQq_model.fbx"],
    ["Vega", "adybemkpPAqaw-QPMMZkV_model.fbx"],
    ["Tripo OBJ", "KMqQUO_gguSnJfG9CmgzW_model.obj"],
  ]) {
    const bytes = readFileSync(new URL("../../data/avatar/source/" + path, import.meta.url));
    const obj = path.endsWith(".obj");
    const root = obj ? new OBJLoader().parse(bytes.toString()) : new FBXLoader().parse(new Uint8Array(bytes).buffer, "");
    const skin = root.getObjectByProperty("isMesh", true) as Mesh;
    const rest = skin.geometry.attributes.position.array.slice();
    const model = prepareAvatarModel(root, obj ? "+Z" : "+X");
    assert.equal(model.faceFit?.name, name);
    assert.deepEqual(model.morphs.map(m => m.weights[m.index]), [0, 0, 0]);
    assert.deepEqual(skin.geometry.attributes.position.array.slice(0, rest.length), rest);
    const lining = root.getObjectByName(mouthInteriorMeshName) as Mesh;
    for (let i = 0; i < lining.geometry.attributes.position.count; i += 6) {
      assert.ok(lining.getVertexPosition(i, new Vector3()).equals(lining.getVertexPosition(i + 5, new Vector3())));
    }
  }
});

it("keeps the inside of Vega's mouth visible across the left corner as the jaw opens", () => {
  const file = readFileSync(new URL("../../data/avatar/source/adybemkpPAqaw-QPMMZkV_model.fbx", import.meta.url));
  const root = new FBXLoader().parse(new Uint8Array(file).buffer, "");
  const model = prepareAvatarModel(root, "+X");
  root.updateMatrixWorld(true);
  const lining = root.getObjectByName(mouthInteriorMeshName) as Mesh;
  for (const weight of [0.5, 1]) {
    for (const m of model.morphs) m.weights[m.index] = m.channel === "jaw" ? weight : 0;
    for (const z of [0.137, 0.145, 0.155]) {
      // Sample just inside the shortened opening, near the rising crease.
      const ray = new Raycaster(new Vector3(1, -0.275, z), new Vector3(-1, 0, 0));
      assert.ok(ray.intersectObject(lining).length > 0);
    }
  }
});

it("separates Mira's eye shading from the lower lid on every archive load", () => {
  const file = readFileSync(new URL("../../data/avatar/source/wsPFyoAjIRq-bKeV3-TQq_model.fbx", import.meta.url));
  const root = new FBXLoader().parse(new Uint8Array(file).buffer, "");
  const skin = root.getObjectByProperty("isMesh", true) as Mesh;
  const before = skin.geometry.attributes.normal.array.slice();
  const model = prepareAvatarModel(root, "+X");
  root.updateMatrixWorld(true);
  const normals = skin.geometry.attributes.normal;
  const changed: number[] = [];
  for (let i = 0; i < before.length / 3; i++) {
    const normal = new Vector3().fromBufferAttribute(normals, i);
    if (normal.equals(new Vector3().fromArray(before, i * 3))) continue;
    changed.push(i);
    assert.ok(Math.abs(normal.length() - 1) < 1e-6);
    assert.ok(normal.transformDirection(skin.matrixWorld).y < -0.29);
  }
  assert.equal(changed.length, 13);
  const blink = model.morphs.find(m => m.channel === "blink")!;
  for (const [eye, lid] of [[11639 * 3, 11627 * 3 + 2], [12083 * 3, 12080 * 3]]) {
    assert.ok(changed.includes(eye));
    assert.ok(new Vector3().fromBufferAttribute(normals, lid).transformDirection(skin.matrixWorld).y > 0.9);
    for (const weight of [0, 0.25, 0.5, 0.75, 1]) {
      blink.weights[blink.index] = weight;
      assert.ok(skin.getVertexPosition(eye, new Vector3()).equals(skin.getVertexPosition(lid, new Vector3())));
    }
  }
});

it("opens both lips continuously, keeps the lining sealed and blinks independently on the original FBX", () => {
  const file = readFileSync(new URL("../../data/avatar/source/venom-tripo-p2.fbx", import.meta.url));
  const root = new FBXLoader().parse(new Uint8Array(file).buffer, "");
  const skin = root.getObjectByProperty("isMesh", true) as Mesh;
  const rest = skin.geometry.attributes.position;
  const prepared = prepareAvatarModel(root, "+X");
  assert.equal(prepared.faceFit, undefined);
  assert.deepEqual(prepared.morphs.map(m => m.channel), ["jaw", "blink", "jaw"]);
  const lining = root.getObjectByName(mouthInteriorMeshName) as Mesh;
  const { position, uv } = skin.geometry.attributes;
  assert.equal(uv.count, position.count);
  assert.deepEqual(position.array.slice(0, rest.array.length), rest.array);
  const [jaw, blink] = skin.geometry.morphAttributes.position!;
  assert.ok(blink.array.some(n => n > 0) && blink.array.some(n => n < 0));
  assert.ok(blink.array.every((n, i) => Math.abs(n * jaw.array[i]) < 1e-8));
  const vertex = (mesh: Mesh, index: number) => mesh.getVertexPosition(index, new Vector3());
  const openings = [0, 0.5, 1].map(weight => {
    for (const m of prepared.morphs) m.weights[m.index] = m.channel === "jaw" ? weight : 1 - weight;
    let gap = 0;
    for (let i = 0; i < lining.geometry.attributes.position.count; i += 6) {
      const top = vertex(lining, i);
      const bottom = vertex(lining, i + 5);
      assert.ok(top.equals(vertex(skin, rest.count + i / 6 * 4)));
      assert.ok(bottom.equals(vertex(skin, rest.count + i / 6 * 4 + 1)));
      gap = Math.max(gap, top.distanceTo(bottom));
    }
    return gap;
  });
  assert.equal(openings[0], 0);
  assert.ok(openings[2] > 0 && Math.abs(2 * openings[1] - openings[2]) < 1e-6);
});

it("keeps authored jaw and blink channels intact and leaves unknown meshes alone", () => {
  const mesh = new Mesh(new PlaneGeometry());
  assert.deepEqual(prepareAvatarModel(mesh).morphs, []);
  const targets = ["mouthOpen", "eyeBlinkLeft", "eyeBlinkRight", "mouthSmile"].map(name => {
    const attr = mesh.geometry.attributes.position.clone();
    attr.name = name;
    return attr;
  });
  mesh.geometry.morphAttributes.position = targets;
  mesh.updateMorphTargets();
  assert.deepEqual(prepareAvatarModel(mesh).morphs.map(m => m.channel), ["jaw", "blink", "blink"]);
  assert.equal(mesh.geometry.morphAttributes.position, targets);
});

it("includes the combined eyelid displacement in the cached portrait bounds", () => {
  const geometry = new PlaneGeometry();
  geometry.computeBoundingBox();
  geometry.morphTargetsRelative = true;
  geometry.morphAttributes.position = ["eyeBlinkLeft", "eyeBlinkRight"].map(name => {
    const target = new Float32BufferAttribute(new Float32Array(12), 3);
    target.name = name;
    target.setZ(0, 0.125);
    return target;
  });
  const mesh = new Mesh(geometry);
  prepareAvatarModel(mesh);
  assert.deepEqual(mesh.morphTargetInfluences, [0, 0]);
  assert.ok(geometry.boundingBox && geometry.boundingBox.max.z >= 0.25);
});

it("accepts supported, nonempty 3D model files", () => {
  assert.equal(isAvatarModelFile(new File(["model"], "head.GLB")), true);
  assert.equal(isAvatarModelFile(new File(["model"], "head.obj")), true);
  assert.equal(isAvatarModelFile(new File(["model"], "head.png")), false);
  assert.equal(isAvatarModelFile(new File([], "head.fbx")), false);
});

it("labels previous FBX imports without mutating filenames and respects personal names", () => {
  const mask = { name: "COi-dxl7ccOKYhCDBLQDr_model.fbx" };
  assert.equal(importedAvatarLabel(mask, "Tutenchamon"), "Tutenchamon");
  assert.equal(importedAvatarLabel({ ...mask, displayName: "Ra" }, "Tutankhamun"), "Ra");
  assert.equal(mask.name, "COi-dxl7ccOKYhCDBLQDr_model.fbx");
  assert.equal(importedAvatarLabel({ name: "wsPFyoAjIRq-bKeV3-TQq_model.fbx" }, "Tutankhamun"), "Mira");
  assert.equal(importedAvatarLabel({ name: "adybemkpPAqaw-QPMMZkV_model (2).FBX" }, "Tutankhamun"), "Vega (2)");
  assert.equal(importedAvatarLabel({ name: "custom_model.fbx" }, "Tutankhamun"), "custom_model.fbx");
});

it("defaults the mask to its original palette and keeps user choices on renamed models", () => {
  const mask = { id: "mask", source: "imported", format: "fbx", name: "COi-dxl7ccOKYhCDBLQDr_model.fbx" } as const;
  assert.equal(avatarAppearance({ ...mask, displayName: "Ra" }).mode, "original");
  assert.equal(avatarAppearance({ ...mask, name: "other.fbx" }).mode, "neural");
  const appearance = { mode: "color", color: "#cc9876" } as const;
  assert.deepEqual(avatarAppearance({ ...mask, appearance }), appearance);
});

it("keeps the selected base in overlays and temporary A/B previews, including zero strength", () => {
  for (const mode of ["original", "color", "texture", "clay", "pearl", "copper"] as const) {
    const base = { mode, color: "#cc9876" };
    const plain = { material: mode, effectMode: "legacy", overlay: false, overlayStrength: 0, showEffect: false };
    assert.deepEqual(avatarLayers(base, true, false), plain);
    assert.deepEqual(avatarLayers(base, true, true),
      { material: mode, effectMode: "legacy", overlay: true, overlayStrength: 0.75, showEffect: true });
    const mixed = { ...base, overlay: true, overlayStrength: 0.42 };
    assert.equal(avatarLayers(mixed, true, false).overlayStrength, 0.42);
    assert.equal(avatarLayers({ ...mixed, overlayStrength: 0 }, true, false).overlayStrength, 0);
    assert.equal(avatarLayers({ ...mixed, overlayStrength: 0 }, true, true).overlayStrength, 0);
    assert.equal(avatarLayers(mixed, true, true).overlayStrength, 0.42);
    assert.deepEqual(avatarLayers(mixed, false, false), plain);
  }
});

it("uses a single effect in neural mode and falls back to clay with an empty library", () => {
  const neural = { mode: "neural", color: "#cc9876", overlay: true } as const;
  assert.deepEqual(avatarLayers(neural, true, true),
    { material: "neural", effectMode: "legacy", overlay: false, overlayStrength: 0, showEffect: true });
  assert.equal(avatarLayers(neural, false, false).material, "clay");
});

it("keeps each base independent of overlay, full styling and visibility", () => {
  for (const mode of ["natural", "original", "texture", "neural", "color", "pearl", "copper", "clay"] as const) {
    for (const effectMode of ["overlay", "full"] as const) {
      const appearance = { mode, color: "#ac9078", overlay: true, effectMode, overlayStrength: 0.42 };
      const layer = avatarLayers(appearance, true, false);
      const config = { ...layer, baseMaterial: mode, picking: true, state: "IDLE" } as const;
      const active = avatarStageEffects({ ...config, visible: true });
      const hidden = avatarStageEffects({ ...config, visible: false });
      assert.equal(active.material, effectMode === "full" ? "neural" : mode);
      assert.equal(active.effectMode, effectMode);
      assert.equal(active.overlayStrength, effectMode === "full" ? 0 : 0.42);
      assert.equal(hidden.material, mode);
      assert.equal(hidden.effectMode, "off");
      assert.equal(hidden.sourcePicking, false);
      assert.equal(hidden.keepNeuralFraming, effectMode === "full");
      if (effectMode === "overlay") assert.equal(active.dimLighting, hidden.dimLighting);
      for (const disabled of [avatarLayers(appearance, false, false),
        avatarLayers({ ...appearance, overlay: false }, true, false)]) {
        assert.equal(disabled.material, mode);
        assert.equal(disabled.effectMode, "off");
        assert.equal(disabled.showEffect, false);
      }
    }
  }
});

it("respects zero overlay intensity in comparisons without losing the neural base", () => {
  const appearance = { mode: "neural", effectMode: "overlay", color: "#ffffff", overlayStrength: 0 } as const;
  const layer = avatarLayers(appearance, true, true);
  assert.equal(layer.overlay, true);
  const stage = avatarStageEffects({ ...layer, visible: true, picking: false, state: "IDLE" });
  assert.equal(stage.effectMode, "off");
  assert.equal(stage.material, "neural");
  assert.equal(stage.overlayStrength, 0);
});

it("keeps a paused effect comparison and its framing when hiding effects", () => {
  const stage = avatarStageEffects({
    material: "neural", overlayStrength: 0.75, visible: false,
    comparison: { playing: false }, picking: false, state: "IDLE",
  });
  assert.equal(stage.compareEffects, true);
  assert.equal(stage.playComparedEffects, false);
  assert.equal(stage.keepNeuralFraming, true);
  assert.equal(stage.overlayStrength, 0);
  assert.equal(stage.material, "original");
});

it("restores all four Tripo maps after a skin override, preserving native UVs", () => {
  const maps = ["base_color_texture", "normalmap_texture", "roughness_texture", "metallic_texture"]
    .map((name) => Object.assign(new Texture(), { name }));
  const original = new MeshPhongMaterial({ map: maps[0], normalMap: maps[1] });
  const mesh: Mesh = new Mesh(new PlaneGeometry(), original);
  const uv = mesh.geometry.attributes.uv;
  restoreTripoMaps(mesh, maps);
  const prepared = prepareAvatarModel(mesh);
  const skin = new MeshStandardMaterial();
  prepared.applyMaterial(skin);
  assert.ok(mesh.material === skin);
  prepared.applyMaterial();
  const restored = mesh.material;
  assert.ok(restored instanceof MeshStandardMaterial);
  assert.deepEqual([restored.map, restored.normalMap, restored.roughnessMap, restored.metalnessMap], maps);
  assert.equal(mesh.geometry.attributes.uv, uv);
});

it("projects missing UVs with the glTF vertical convention and keeps the mouth separate", () => {
  const face: Mesh = new Mesh(new PlaneGeometry().deleteAttribute("uv"));
  const mouth = new Mesh(new PlaneGeometry());
  mouth.name = mouthInteriorMeshName;
  const root = new Group().add(face, mouth);
  const model = prepareAvatarModel(root, "+Z", false);
  assert.deepEqual([...face.geometry.attributes.uv.array], [0, 0, 1, 0, 0, 1, 1, 1]);
  const interior = new MeshStandardMaterial();
  model.applyMaterial(new MeshStandardMaterial(), interior);
  assert.equal(mouth.material, interior);
});

it("projects shared meshes independently and releases shared resources once", () => {
  const geometry = new PlaneGeometry().deleteAttribute("uv");
  const left = new Mesh(geometry);
  const right = new Mesh(geometry);
  left.position.x = -1;
  right.position.x = 1;
  const line = new Line(geometry, new LineBasicMaterial());
  const points = new Points(geometry, new PointsMaterial());
  const instanced = new InstancedMesh(new PlaneGeometry(), new MeshStandardMaterial(), 1);
  const root = new Group().add(left, right, line, points, instanced);
  prepareAvatarModel(root);
  assert.notEqual(left.geometry, right.geometry);
  assert.ok(left.geometry.attributes.uv.getX(0) < right.geometry.attributes.uv.getX(0));
  assert.equal(geometry.attributes.uv, undefined);
  const released = { geometry: 0, line: 0, points: 0, instance: 0 };
  geometry.addEventListener("dispose", () => released.geometry++);
  line.material.addEventListener("dispose", () => released.line++);
  points.material.addEventListener("dispose", () => released.points++);
  instanced.addEventListener("dispose", () => released.instance++);
  disposeAvatarModel(root);
  assert.deepEqual(released, { geometry: 1, line: 1, points: 1, instance: 1 });
});

function visibleLipPositions(face: Mesh) {
  const skin = new Set<string>();
  const p = new Vector3();
  for (let i = 0; i < face.geometry.attributes.position.count; i++) {
    face.getVertexPosition(i, p);
    if (p.x > 0.55 && p.y < -0.4) skin.add(p.toArray().join(","));
  }
  return skin;
}

it("ships only Tripo 2 with fully closed resting lips and gently rising, sealed lip corners", async () => {
  assert.deepEqual(builtInAvatarModels.map(m => m.name), ["Tripo 2"]);
  const file = readFileSync(new URL("../public" + builtInAvatarModels[0].url, import.meta.url));
  const { scene } = await new GLTFLoader().parseAsync(new Uint8Array(file).buffer, "");
  const lining = scene.getObjectByName(mouthInteriorMeshName) as Mesh;
  const face = scene.getObjectByName("Tripo_P2_face") as Mesh;
  assert.deepEqual(Object.keys(face.morphTargetDictionary!), ["jawOpen", "eyeBlink"]);
  const count = lining.geometry.attributes.position.count;
  let lastGap = -1;
  for (const weight of [0, 0.5, 1]) {
    lining.morphTargetInfluences![0] = weight;
    face.morphTargetInfluences![0] = weight;
    const vertex = (i: number) => lining.getVertexPosition(i, new Vector3());
    // Each segment contains two quads, connecting the top and bottom lips via a middle row.
    const rim = Array.from({ length: count / 12 }, (_, i) => ({
      top: vertex(i * 12), bottom: vertex(i * 12 + 8),
    }));
    rim.push({ top: vertex(count - 11), bottom: vertex(count - 2) });
    const skin = visibleLipPositions(face);
    for (const { top, bottom } of rim) {
      if (weight === 0) assert.ok(top.equals(bottom));
      assert.ok(skin.has(top.toArray().join(",")) && skin.has(bottom.toArray().join(",")));
    }
    const middle = rim.reduce((a, b) => Math.abs(a.top.z) < Math.abs(b.top.z) ? a : b);
    const gap = middle.top.y - middle.bottom.y;
    if (weight === 1) assert.ok(gap > 0.19 && gap < 0.20);
    assert.ok(gap > lastGap);
    lastGap = gap;
    for (const { top: tip, bottom } of [rim[0], rim[rim.length - 1]]) {
      assert.ok(tip.distanceTo(bottom) < 1e-6);
      assert.ok(Math.abs(tip.z) > 0.27 && Math.abs(tip.z) < 0.30);
      const inner = rim.find(p => Math.abs(p.top.z - Math.sign(tip.z) * 0.22) < 0.005)!;
      assert.ok(tip.y > (inner.top.y + inner.bottom.y) / 2);
    }
  }
});

it("narrows Tripo 2's corners while preserving the bow and the pigment coordinates", async () => {
  const file = readFileSync(new URL("../public" + builtInAvatarModels[0].url, import.meta.url));
  const { scene } = await new GLTFLoader().parseAsync(new Uint8Array(file).buffer, "");
  const face = scene.getObjectByName("Tripo_P2_face") as Mesh;
  const lining = scene.getObjectByName(mouthInteriorMeshName) as Mesh;
  const original = face.geometry.attributes.position.clone();
  const rim = lining.geometry.attributes.position;
  const width = () => Math.abs(rim.getZ(0) - rim.getZ(rim.count - 11));
  const before = width();
  const { regionFit } = prepareAvatarModel(scene, "+X");
  assert.ok(regionFit);
  const ratio = width() / (regionFit.right[0] - regionFit.left[0]);
  assert.ok(ratio > 0.84 && ratio < 0.86);
  assert.ok(width() / before > 0.90 && width() / before < 0.92);
  const { position, normal } = face.geometry.attributes;
  const mask = face.geometry.getAttribute(avatarFaceRegionAttribute);
  const n = new Vector3();
  for (let i = 0; i < original.count; i++) {
    const side = original.getZ(i);
    assert.ok(Math.abs(mask.getX(i) + side) < 1e-6);
    assert.equal(position.getY(i), original.getY(i));
    if (Math.abs(side) < 0.14 || original.getY(i) > -0.29 || original.getX(i) < 0.42) {
      assert.equal(position.getZ(i), side);
    } else if (position.getZ(i) !== side) {
      // Only the lip pads may now extend beyond the raw GLB contour.
      const onPad = Math.abs(side) < 0.264 && Math.abs(original.getY(i) + 0.502) < 0.11
        && original.getX(i) > 0.57;
      const delta = Math.abs(position.getZ(i)) - Math.abs(side);
      assert.ok(delta < (onPad ? 0.005 : 0));
      assert.ok(Math.abs(n.fromBufferAttribute(normal, i).length() - 1) < 1e-6);
    }
  }
});

it("keeps Tripo 2's outer lip creases in contact and shades the attached lining", async () => {
  const file = readFileSync(new URL("../public" + builtInAvatarModels[0].url, import.meta.url));
  const { scene } = await new GLTFLoader().parseAsync(new Uint8Array(file).buffer, "");
  const model = prepareAvatarModel(scene, "+X");
  const face = scene.getObjectByName("Tripo_P2_face") as Mesh;
  const lining = scene.getObjectByName(mouthInteriorMeshName) as Mesh;
  const { position, color } = lining.geometry.attributes;
  assert.equal(position.count, color.count);
  for (const weight of [0, 0.15, 0.5, 1]) {
    for (const m of model.morphs) m.weights[m.index] = m.channel === "jaw" ? weight : 0;
    // Portrait-space measurements before extending the pads. Sample the
    // rim at the vertices nearest the midpoint of the lateral pigment fade.
    const x = (i: number) => -lining.getVertexPosition(i, new Vector3()).z;
    const right = x(0), left = x(position.count - 11);
    assert.ok(Math.abs(right - 0.266558) < 1e-6 && Math.abs(left + 0.261865) < 1e-6);
    assert.ok(Math.abs((right - x(7 * 12)) / 0.055038 - 0.75) < 0.0001);
    assert.ok(Math.abs((x(30 * 12) - left) / 0.051187 - 0.75) < 0.0001);
    const skin = visibleLipPositions(face);
    let gap = 0;
    const open: number[] = [];
    // Both endpoints of each quad pair, including the final corner.
    for (let segment = 0; segment < position.count; segment += 12) {
      for (const [upper, lower] of [[0, 8], [1, 10]]) {
        const i = segment + upper;
        const top = lining.getVertexPosition(i, new Vector3());
        const bottom = lining.getVertexPosition(segment + lower, new Vector3());
        assert.ok(skin.has(top.toArray().join(",")) && skin.has(bottom.toArray().join(",")));
        if (weight === 0 || Math.abs(top.z) > 0.25) assert.ok(top.equals(bottom));
        if (top.y > bottom.y) open.push(top.z);
        if (Math.abs(top.z) < 0.02) assert.ok(color.getX(i) < color.getX(segment + lower));
        gap = Math.max(gap, top.y - bottom.y);
      }
    }
    assert.ok(Math.abs(gap - weight * 0.1706) < 0.0001);
    if (weight > 0) {
      const span = Math.max(...open) - Math.min(...open);
      assert.ok(Math.abs(span - 0.4886) < 0.0001);
    }
  }
});

it("clips Tripo 2 irises at the inner rims and follows both lobes of the upper lip", async () => {
  const file = readFileSync(new URL("../public" + builtInAvatarModels[0].url, import.meta.url));
  const { scene } = await new GLTFLoader().parseAsync(new Uint8Array(file).buffer, "");
  const { regionFit } = prepareAvatarModel(scene, "+X");
  assert.ok(regionFit);
  const { lips, lids, left, right } = regionFit;
  assert.deepEqual(regionFit.sclera, [0.11, 0.58]);
  const eyeNormal = new Vector3(0, 0, 1).applyMatrix3(regionFit.portraitNormalToMesh).normalize();
  assert.ok(eyeNormal.distanceTo(new Vector3(1, 0, 0)) < 1e-5, "eye highlights follow the +X front of Tripo");
  assert.ok(lips[8].y > lips[10].y && lips[12].y > lips[10].y);
  assert.ok(lips[10].x < lips[5].x && lips[10].x < lips[15].x);
  const face = scene.getObjectByName("Tripo_P2_face") as Mesh;
  const coords = face.geometry.getAttribute(avatarFaceRegionAttribute);
  assert.equal(lids.length, 21);
  for (const [eye, lower, upper] of [[left, lids[10].x, lids[10].y], [right, lids[10].z, lids[10].w]] as const) {
    const [x, y, radius, depth] = eye;
    assert.ok(y - radius < lower && lower < y && y < upper && upper < y + radius);
    const closed: number[] = [];
    for (let i = 0; i < coords.count; i++) {
      if (Math.abs(coords.getX(i) - x) > 0.02 || Math.abs(coords.getZ(i) - depth) > 0.03) continue;
      const restY = coords.getY(i);
      if (restY >= lower && restY <= upper) closed.push(restY + coords.getW(i));
    }
    assert.ok(closed.length > 1);
    assert.ok(Math.max(...closed) - Math.min(...closed) < 0.007);
  }
});

it("preserves Tripo 2's face controls when the lining is loaded before the face", async () => {
  const file = readFileSync(new URL("../public" + builtInAvatarModels[0].url, import.meta.url));
  const { scene } = await new GLTFLoader().parseAsync(new Uint8Array(file).buffer, "");
  const face = scene.getObjectByName("Tripo_P2_face") as Mesh;
  const lining = scene.getObjectByName(mouthInteriorMeshName) as Mesh;
  const parent = face.parent;
  assert.ok(parent);
  assert.equal(lining.parent, parent);
  parent.remove(face);
  parent.add(face);
  assert.ok(parent.children.indexOf(lining) < parent.children.indexOf(face));
  const { faceSupport, morphs, regionFit } = prepareAvatarModel(scene, "+X");
  assert.deepEqual(faceSupport, { iris: true, lips: true, sclera: true });
  assert.ok(regionFit);
  assert.ok(face.geometry.getAttribute(avatarFaceRegionAttribute));
  assert.ok(lining.geometry.getAttribute("color"));
  assert.deepEqual(morphs.map(({ channel }) => channel).sort(), ["blink", "jaw", "jaw"]);
});

it("ships a blinking Tripo 2 GLB without visible movement along the resting lips", async () => {
  const file = readFileSync(new URL("../public" + builtInAvatarModels[0].url, import.meta.url));
  const { scene } = await new GLTFLoader().parseAsync(new Uint8Array(file).buffer, "");
  const face = scene.getObjectByName("Tripo_P2_face") as Mesh;
  const blink = face.morphTargetDictionary!.eyeBlink;
  const rest = new Vector3();
  const moved = new Vector3();
  let left = 0, right = 0, lipMovement = 0, lipVertices = 0;
  for (let i = 0; i < face.geometry.attributes.position.count; i++) {
    face.morphTargetInfluences![blink] = 0;
    face.getVertexPosition(i, rest);
    if (rest.x < 0.54) continue;
    face.morphTargetInfluences![blink] = 1;
    const distance = face.getVertexPosition(i, moved).distanceTo(rest);
    if (rest.y > 0.06 && rest.y < 0.31 && Math.abs(Math.abs(rest.z) - 0.35) < 0.15) {
      if (rest.z < 0) left = Math.max(left, distance);
      else right = Math.max(right, distance);
    }
    if (rest.y < -0.43 && rest.y > -0.56 && Math.abs(rest.z) < 0.27) {
      lipVertices++;
      lipMovement = Math.max(lipMovement, distance);
    }
  }
  assert.ok(left > 0.02 && right > 0.02, `Lid movement left ${left}, right ${right}`);
  assert.ok(lipVertices > 0 && lipMovement < 0.00001, `Lip movement ${lipMovement} across ${lipVertices} vertices`);
});

it("preserves pulse defaults and resolves a saved surface independently of its preset", () => {
  const cut = builtInAvatarModels[0].id;
  assert.equal(resolveAvatarEffect(builtInAvatarEffects, [], cut)?.id, "neural-horizontal");
  assert.deepEqual(cinematicAvatarEffects.map(({ surface }) => surface), [
    "crystal", "eclipse", "cyber", "lattice", "nova", "hologram",
  ]);
  for (const preset of cinematicAvatarEffects) {
    const copy = { ...preset, id: "custom", density: 0.1 };
    const assignments = [{ modelId: cut, effectId: copy.id }];
    const effects = [...builtInAvatarEffects.filter(({ id }) => id !== preset.id), copy];
    assert.deepEqual(resolveAvatarEffect(effects, assignments, cut), copy);
    assert.equal(resolveAvatarEffect(effects, assignments, "imported")?.id, "neural-horizontal");
  }
});

function finishSampling(sampling: ReturnType<typeof sampleAvatarSurface>) {
  let step = sampling.next();
  while (!step.done) step = sampling.next();
  return step.value;
}

it("distributes dust by area, excluding the mouth and applying the scene rotation only once", () => {
  const turntable = new Group();
  turntable.rotation.y = Math.PI / 2;
  const root = new Group();
  turntable.add(root);
  root.scale.setScalar(0.5);
  const small = new Mesh(new PlaneGeometry(1, 1, 10, 10));
  const large = new Mesh(new PlaneGeometry(2, 2));
  large.position.z = 2;
  const interior = new Mesh(new PlaneGeometry(4, 4));
  interior.name = mouthInteriorMeshName;
  interior.position.z = 4;
  root.add(small, large, interior);
  const points = finishSampling(sampleAvatarSurface(root));
  const depths = points.filter((_, i) => i % 3 === 2);
  assert.equal(depths.length, 18000);
  const compact = finishSampling(sampleAvatarSurface(root, true));
  assert.equal(compact.length, 12000 * 3);
  assert.equal(compact.filter((z, i) => i % 3 === 2 && z === 1).length, 9600);
  assert.equal(depths.filter(z => z === 0).length, depths.length / 5);
  assert.equal(depths.filter(z => z === 1).length, depths.length * 4 / 5);
});

it("weights nonuniformly scaled triangles by the area of each visible instance", () => {
  const triangles = new BufferGeometry().setAttribute("position", new Float32BufferAttribute([
    0, 0, 0, 1, 0, 0, 0, 1, 0,
    0, 0, 1, 0, 1, 1, 0, 0, 2,
  ], 3));
  const copies = new InstancedMesh(triangles, new MeshStandardMaterial(), 2);
  copies.setMatrixAt(0, new Matrix4().makeScale(10, 1, 1));
  copies.setMatrixAt(1, new Matrix4().makeScale(10, 1, 1).setPosition(15, 0, 0));
  const attribute = triangles.getAttribute("position");
  const readX = attribute.getX.bind(attribute);
  let reads = 0;
  attribute.getX = (index) => {
    reads++;
    return readX(index);
  };
  const positions = finishSampling(sampleAvatarSurface(new Group().add(copies)));
  const perCopy = [0, 0], xy = [0, 0];
  for (let i = 0; i < positions.length; i += 3) {
    const copy = Number(positions[i] >= 15);
    perCopy[copy]++;
    if (positions[i + 2] === 0) xy[copy]++;
  }
  assert.deepEqual(perCopy, [9000, 9000]);
  for (const count of xy) assert.ok(count > 7900 && count < 8450, `XY samples ${count}`);
  assert.ok(reads <= positions.length + 2 * attribute.count, "instances sharing the linear transform reuse their distribution");
});

it("yields before finishing the area scan of a large indexed model", () => {
  const mesh = new Mesh(new PlaneGeometry(1, 1, 100, 100));
  assert.ok(mesh.geometry.index);
  const attribute = mesh.geometry.getAttribute("position");
  const readX = attribute.getX.bind(attribute);
  let reads = 0;
  attribute.getX = (index) => {
    reads++;
    return readX(index);
  };
  const sampling = sampleAvatarSurface(mesh);
  assert.equal(sampling.next().done, false);
  assert.ok(reads > 0 && reads < mesh.geometry.index.count);
  assert.equal(finishSampling(sampling).length, 54000);
});

it("Piper mouth motion follows the audio clock and honors manual and reduced-motion settings", () => {
  const cues = [
    { time_ms: 0, jaw: 0 },
    { time_ms: 100, jaw: 0.6 },
    { time_ms: 200, jaw: 0 },
    { time_ms: 300, jaw: 0 },
  ];
  let audioTime = 50;
  const display = { ...initialAvatarPose, state: "SPEAKING" as const, getSpeechJaw: () => avatarSpeechJaw(cues, audioTime) };
  assert.equal(animateAvatarFace(display, 0, false).jaw, 0.3);
  assert.equal(animateAvatarFace(display, 500, false).jaw, 0.3);
  assert.equal(animateAvatarFace(display, 0, true).jaw, 0);
  assert.equal(animateAvatarFace({ ...display, jaw: 0.8 }, 0, false).jaw, 0.8);

  audioTime = 250;
  assert.equal(animateAvatarFace(display, 0, false).jaw, 0);
  assert.equal(animateAvatarFace({ ...display, getSpeechJaw: undefined }, 0, false).jaw, 0.4);
  assert.equal(avatarSpeechJaw(cues, 300), 0);
  assert.equal(avatarSpeechJaw(cues, 350), 0);
  assert.equal(avatarSpeechJaw([], 50), 0);
});

it("uses the vowel hold for smoother movement without delaying consonants or changing the audio clock", () => {
  const raw = [
    { time_ms: 0, jaw: 0 }, { time_ms: 80, jaw: 0 },
    { time_ms: 105, jaw: 0.63 }, { time_ms: 155, jaw: 0.63 }, { time_ms: 200, jaw: 0.63 },
    { time_ms: 225, jaw: 0 }, { time_ms: 245, jaw: 0 },
    { time_ms: 265, jaw: 0.63 }, { time_ms: 285, jaw: 0.63 },
    { time_ms: 305, jaw: 0 }, { time_ms: 500, jaw: 0 },
  ];
  const cues = prepareSpeechCues(raw);
  assert.ok(cues.every((cue, i) => !i || cue.time_ms > cues[i - 1].time_ms));
  assert.ok(avatarSpeechJaw(cues, 105) < avatarSpeechJaw(raw, 105));
  assert.ok(avatarSpeechJaw(cues, 200) < avatarSpeechJaw(raw, 200));
  assert.ok(avatarSpeechJaw(cues, 150) > 0.55);
  assert.ok(avatarSpeechJaw(cues, 275) > 0.35);
  for (const t of [0, 80, 225, 235, 245, 305, 400, 500]) assert.equal(avatarSpeechJaw(cues, t), 0);
  assert.deepEqual(prepareSpeechCues([]), []);
});

it("keeps live jaw motion responsive to loud syllables across different frame rates", () => {
  const partial = advanceVoiceJaw(0, 0.3, 1 / 30);
  const full = advanceVoiceJaw(0, 0.3, 1);
  assert.ok(partial > 0.2 && partial < full);
  assert.ok(full < advanceVoiceJaw(0, 0.5, 1));
  assert.ok(advanceVoiceJaw(0, 1, 1) < 0.9);
  assert.equal(advanceVoiceJaw(0, 0.012, 1), 0);
  assert.ok(Math.abs(advanceVoiceJaw(partial, 0.3, 1 / 30) - advanceVoiceJaw(0, 0.3, 2 / 30)) < 1e-10);
  assert.ok(advanceVoiceJaw(full, 0, 0.5) < 0.003);
});

it("softens short openings without reopening consonant closures", () => {
  const cues = [
    { time_ms: 0, jaw: 0 },
    { time_ms: 80, jaw: 0 },
    { time_ms: 120, jaw: 0.6 },
    { time_ms: 160, jaw: 0 },
    { time_ms: 190, jaw: 0 },
  ];
  const peak = avatarSpeechJaw(cues, 120);

  assert.ok(peak > 0.4 && peak < 0.6);
  assert.ok(avatarSpeechJaw(cues, 85) < 0.075);
  assert.ok(Math.abs(avatarSpeechJaw(cues, 100) - avatarSpeechJaw(cues, 140)) < 1e-9);
  for (const time of [70, 80, 160, 170, 190, 200]) {
    assert.equal(avatarSpeechJaw(cues, time), 0);
  }
});
