import assert from "node:assert/strict";
import { test } from "node:test";
import { modulePost } from "../app/(console)/[moduleSlug]/module-post";
import { POST as telemetry } from "../app/(console)/[moduleSlug]/telemetry/route";
import { POST as supervision } from "../app/(console)/[moduleSlug]/supervision/route";

const request = new Request("https://example.test/shared", { method: "POST" });
const context = { params: Promise.resolve({ moduleSlug: "missing-test-module" }) };
const manifest = {
  moduleId: "test-post", routePath: "/shared", featureFlagEnv: null,
  schemaVersion: 1, displayName: "Test", navLabel: "Test",
  navLabels: { pl: "Test", en: "Test", de: "Test" },
};

test("both POST endpoints reject an unknown slug", async () => {
  for (const post of [telemetry, supervision]) {
    assert.equal((await post(request, context)).status, 404);
  }
});

test("only the chosen enabled module can load a POST handler", async () => {
  let loads = 0;
  const loaders = {
    "test-post": async () => {
      loads++;
      return async (input: Request) => {
        assert.equal(input, request);
        return new Response(null, { status: 204 });
      };
    },
  };
  const disabled = modulePost(loaders, () => ({ ...manifest, featureFlagEnv: "TEST_DISABLED" }));
  const missing = modulePost(loaders, () => ({ ...manifest, moduleId: "constructor" }));
  for (const post of [disabled, missing]) {
    assert.equal((await post(request, context)).status, 404);
  }
  assert.equal(loads, 0);
  const post = modulePost(loaders, () => manifest);
  assert.equal((await post(request, context)).status, 204);
  assert.equal(loads, 1);
});
