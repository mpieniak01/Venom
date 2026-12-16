import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { it } from "node:test";
import { scleraStrength } from "../components/avatar/avatar-materials";
import { irisAtlas, irisPresets, irisPresetUrl, isIrisPreset } from "../lib/avatar/iris-presets";
import { lipPresets, lipPresetUrl } from "../lib/avatar/lip-presets";
import {
  activeAvatarFace, avatarAppearance, avatarFaceAppearance, builtInAvatarModels, type AvatarAppearance,
} from "../lib/avatar/model-library";

it("uses independent overlays for fresh models without rewriting old appearances or checkpoints", () => {
  const [tripo] = builtInAvatarModels;
  assert.equal(avatarAppearance(tripo).effectMode, "overlay");
  assert.equal(avatarAppearance(tripo).overlay, true);
  const old = { ...tripo, appearance: undefined };
  assert.equal(avatarAppearance(old).effectMode, undefined);
  assert.equal(avatarAppearance(old).mode, "neural");
  const appearance: AvatarAppearance = {
    mode: "texture", texture: new File(["skin"], "skin.png"), color: "#882244", overlay: true, overlayStrength: 0,
  };
  assert.equal(avatarAppearance({ ...tripo, appearance }), appearance);
  assert.equal(appearance.effectMode, undefined);
});

it("keeps natural face edits separate from the model's other materials", () => {
  const appearance: AvatarAppearance = {
    mode: "natural", color: "#c78c68",
    face: { iris: { mode: "color", strength: 1, color: "#536e40" } },
  };
  assert.equal(activeAvatarFace(appearance)?.iris?.irisPreset, "brownlight");
  assert.equal(activeAvatarFace(appearance)?.lips?.lipPreset, "rose");
  appearance.naturalFace = { lips: { mode: "original", color: "#ae6c62", strength: 1 } };
  const saved = structuredClone(appearance);
  assert.equal(activeAvatarFace(saved)?.lips?.mode, "original");
  assert.equal(activeAvatarFace(saved)?.iris?.sclera, "white");
  assert.deepEqual(activeAvatarFace({ ...saved, mode: "clay" }), appearance.face);
});

it("keeps a saved lip preset and custom upload, ignoring invalid or misplaced presets", () => {
  const texture = new File(["lip"], "lip.webp", { type: "image/webp" });
  const lips = { mode: "texture", color: "#a85f62", strength: 0.6, texture, lipPreset: "cocoa" } as const;
  assert.deepEqual(avatarFaceAppearance({ lips }, "lips"), lips);
  assert.equal(avatarFaceAppearance({ iris: lips }, "iris").lipPreset, undefined);
  const invalid = { ...lips, lipPreset: JSON.parse('"retired"') };
  assert.equal(avatarFaceAppearance({ lips: invalid }, "lips").texture, texture);
  assert.equal(avatarFaceAppearance({ lips: invalid }, "lips").lipPreset, undefined);
  for (const id of lipPresets) {
    const data = readFileSync(new URL("../public" + lipPresetUrl(id), import.meta.url));
    assert.equal(data.toString("ascii", 8, 12), "WEBP");
  }
});

it("preserves automatic sclera shading and lets each model override it independently of iris paint", () => {
  const iris = { mode: "color", strength: 0.35, color: "#486e54" } as const;
  assert.equal(scleraStrength(iris, "original", true), 0);
  assert.equal(scleraStrength(iris, "color", true), 0.5);
  assert.equal(scleraStrength(iris, "texture", false), 0);
  assert.equal(scleraStrength({ ...iris, sclera: "off" }, "color", true), 0);
  assert.equal(scleraStrength({ ...iris, mode: "original", sclera: "white" }, "original", false), 1);
});

it("ships the nine MakeHuman eye atlases and samples the centered upper-right pupil", () => {
  const files = new Set(irisPresets.map(irisPresetUrl));
  assert.equal(files.size, 9);
  for (const file of files) {
    const webp = readFileSync(new URL("../public" + file, import.meta.url));
    assert.equal(webp.toString("ascii", 0, 4), "RIFF");
    assert.equal(webp.toString("ascii", 8, 16), "WEBPVP8L");
    const dimensions = webp.readUInt32LE(21);
    assert.equal((dimensions & 0x3fff) + 1, 1024);
    assert.equal(((dimensions >>> 14) & 0x3fff) + 1, 1024);
  }
  assert.equal((irisAtlas.u + irisAtlas.scale / 2) * 1024, 723);
  assert.equal((1 - irisAtlas.v - irisAtlas.scale / 2) * 1024, 304);
});

it("keeps the uploaded iris available and ignores unrecognized or misplaced presets", () => {
  const texture = new File(["test"], "mine.png");
  const iris = { mode: "texture", color: "#486e54", strength: 0.6, texture, irisPreset: "green" } as const;
  assert.deepEqual(avatarFaceAppearance({ iris }, "iris"), iris);
  assert.equal(avatarFaceAppearance({ lips: iris }, "lips").irisPreset, undefined);
  assert.equal(isIrisPreset("../other"), false);
  const old = JSON.parse('{"irisPreset":"retired"}');
  const restored = avatarFaceAppearance({ iris: { ...iris, ...old } }, "iris");
  assert.equal(restored.irisPreset, undefined);
  assert.equal(restored.texture, texture);
});

it("keeps both facial regions original when loading an older appearance", () => {
  const legacy: AvatarAppearance = { mode: "original", color: "#c78c68", overlay: true, overlayStrength: 0.4 };

  assert.equal(avatarFaceAppearance(legacy.face, "iris").mode, "original");
  assert.equal(avatarFaceAppearance(legacy.face, "lips").mode, "original");
  assert.equal(avatarFaceAppearance(undefined, "iris").mode, "original");
});

it("resolves each region independently and retains inactive settings", () => {
  const texture = new File([new Uint8Array([1, 2, 3])], "iris.webp", { type: "image/webp" });
  const iris = { mode: "texture", color: "#486e54", strength: 0, texture } as const;
  const lips = { mode: "original", color: "#8e3f52", strength: 0.68 } as const;

  assert.deepEqual(avatarFaceAppearance({ iris, lips }, "iris"), iris);
  assert.deepEqual(avatarFaceAppearance({ iris, lips }, "lips"), lips);
  assert.equal(avatarFaceAppearance({ lips }, "iris").mode, "original");
  assert.equal(avatarFaceAppearance({ iris }, "lips").mode, "original");
});
