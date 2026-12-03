import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";

const originalRiderFlag = process.env.NEXT_PUBLIC_FEATURE_RIDER;
const originalFlag = process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE;
const originalSmartHomeFlag = process.env.NEXT_PUBLIC_FEATURE_SMART_HOME;

afterEach(() => {
  if (originalRiderFlag === undefined) delete process.env.NEXT_PUBLIC_FEATURE_RIDER;
  else process.env.NEXT_PUBLIC_FEATURE_RIDER = originalRiderFlag;
  if (originalFlag === undefined) {
    delete process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE;
  } else {
    process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE = originalFlag;
  }

  if (originalSmartHomeFlag === undefined) {
    delete process.env.NEXT_PUBLIC_FEATURE_SMART_HOME;
    return;
  }
  process.env.NEXT_PUBLIC_FEATURE_SMART_HOME = originalSmartHomeFlag;
});

async function loadNavigationItems() {
  const mod = await import(`../components/layout/sidebar-helpers.ts?ts=${Date.now()}`);
  return mod.getNavigationItems();
}

describe("sidebar optional modules", () => {
  it("does not include Rider when its feature flag is disabled", async () => {
    process.env.NEXT_PUBLIC_FEATURE_RIDER = "false";
    const items = await loadNavigationItems();
    assert.equal(items.some((item: { href?: string }) => item.href === "/rider"), false);
  });
  it("includes Rider when enabled while preserving the other modules", async () => {
    process.env.NEXT_PUBLIC_FEATURE_RIDER = "true";
    process.env.NEXT_PUBLIC_FEATURE_SMART_HOME = "true";
    const items = await loadNavigationItems();
    assert.equal(items.some((item: { href?: string }) => item.href === "/rider"), true);
    assert.equal(items.some((item: { href?: string }) => item.href === "/smart-home"), true);
  });

  it("does not include module-example when feature flag is disabled", async () => {
    process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE = "false";
    const items = await loadNavigationItems();
    assert.equal(items.some((item: { href?: string }) => item.href === "/module-example"), false);
  });

  it("includes module-example when feature flag is enabled", async () => {
    process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE = "true";
    const items = await loadNavigationItems();
    assert.equal(items.some((item: { href?: string }) => item.href === "/module-example"), true);
  });

  it("hides Smart Home when its feature flag is disabled", async () => {
    process.env.NEXT_PUBLIC_FEATURE_SMART_HOME = "false";
    const items = await loadNavigationItems();
    assert.equal(items.some((item: { href?: string }) => item.href === "/smart-home"), false);
  });
});
