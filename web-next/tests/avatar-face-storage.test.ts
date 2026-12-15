import assert from "node:assert/strict";
import { it } from "node:test";
import { avatarFaceAppearance, type AvatarAppearance } from "../lib/avatar/model-library";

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
