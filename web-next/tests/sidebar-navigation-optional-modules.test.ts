import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { activeSidebarRoute, getNavigationItems, getSidebarNavigation } from "../components/layout/sidebar-helpers";

const originalChatFlag = process.env.NEXT_PUBLIC_FEATURE_CHAT2;

const originalRiderFlag = process.env.NEXT_PUBLIC_FEATURE_RIDER;
const originalFlag = process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE;
const originalSmartHomeFlag = process.env.NEXT_PUBLIC_FEATURE_SMART_HOME;

afterEach(() => {
  if (originalChatFlag === undefined) delete process.env.NEXT_PUBLIC_FEATURE_CHAT2;
  else process.env.NEXT_PUBLIC_FEATURE_CHAT2 = originalChatFlag;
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
    assert.equal(items.some((item: { href?: string }) => item.href === "/smart-life"), true);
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

  it("hides Smart Life when its feature flag is disabled", async () => {
    process.env.NEXT_PUBLIC_FEATURE_SMART_HOME = "false";
    const items = await loadNavigationItems();
    assert.equal(items.some((item: { href?: string }) => item.href === "/smart-life"), false);
  });
});

describe("grouped sidebar", () => {
  it("places each enabled route once and respects the Chat 2.0 flag", () => {
    process.env.NEXT_PUBLIC_FEATURE_CHAT2 = "true";
    process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE = "true";
    const { primary, groups, settings } = getSidebarNavigation("pl");
    assert.deepEqual(primary.map((item) => item.href), ["/chat2", "/", "/voice"]);
    assert.deepEqual(groups.map((group) => group.id), ["models", "analysis", "automation"]);
    assert.equal(settings?.href, "/config");
    const routes = [...primary, ...groups.flatMap((group) => group.items), settings]
      .map((item) => item?.href);
    assert.deepEqual(routes.toSorted(), ["/chat2", ...getNavigationItems().map((item) => item.href)].toSorted());
    assert.ok(groups.find((group) => group.id === "automation")?.items.some((item) => item.href === "/module-example"));

    process.env.NEXT_PUBLIC_FEATURE_CHAT2 = "false";
    assert.ok(getSidebarNavigation("pl").primary.every((item) => item.href !== "/chat2"));
  });

  it("marks the most specific link current on nested routes", () => {
    const items = getNavigationItems();
    assert.equal(activeSidebarRoute("/inspector/model-introspection", items), "/inspector/model-introspection");
    assert.equal(activeSidebarRoute("/inspector/model-introspection/details", items), "/inspector/model-introspection");
    assert.equal(activeSidebarRoute("/inspector-extra", items), undefined);
  });
});
