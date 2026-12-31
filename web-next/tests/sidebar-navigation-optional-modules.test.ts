import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { activeSidebarRoute, coreNavItems, getNavigationItems, getSidebarNavigation } from "../components/layout/sidebar-helpers";

const featureFlags = [
  "NEXT_PUBLIC_FEATURE_ACADEMY",
  "NEXT_PUBLIC_FEATURE_CHAT2",
  "NEXT_PUBLIC_FEATURE_SMART_HOME",
  "NEXT_PUBLIC_FEATURE_VISION",
  "NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE",
] as const;
const originalFlags = featureFlags.map((key) => [key, process.env[key]] as const);

afterEach(() => {
  for (const [key, value] of originalFlags) {
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
});

describe("sidebar optional modules", () => {
  it("does not include module-example when its flag is disabled", () => {
    process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE = "false";
    assert.equal(getNavigationItems().some((item) => item.href === "/module-example"), false);
  });

  it("uses the enabled module's localized labels from the manifest", () => {
    process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE = "true";
    const labels = [
      ["pl", "Moduł przykładowy"],
      ["en", "Module Example"],
      ["de", "Beispielmodul"],
    ] as const;
    for (const [language, label] of labels) {
      const item = getNavigationItems(language).find(({ href }) => href === "/module-example");
      assert.equal(item?.label, label);
    }
  });

  it("shows Academy only through the optional module registry", () => {
    process.env.NEXT_PUBLIC_FEATURE_ACADEMY = "false";
    assert.ok(coreNavItems.every(({ href }) => href !== "/academy"));
    assert.ok(getNavigationItems().every(({ href }) => href !== "/academy"));
  });
});

describe("grouped sidebar", () => {
  it("places each enabled route once and respects the Chat 2.0 flag", () => {
    process.env.NEXT_PUBLIC_FEATURE_CHAT2 = "true";
    process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE = "true";
    const { primary, groups, settings } = getSidebarNavigation("pl");
    assert.deepEqual(primary.map((item) => item.href), ["/chat2", "/", "/voice", "/avatar"]);
    assert.deepEqual(groups.map((group) => group.id), ["models", "analysis", "automation"]);
    assert.equal(settings?.href, "/config");
    const routes = [...primary, ...groups.flatMap((group) => group.items), settings]
      .map((item) => item?.href);
    assert.deepEqual(routes.toSorted(), ["/chat2", ...getNavigationItems().map((item) => item.href)].toSorted());
    assert.ok(groups.find((group) => group.id === "automation")?.items.some((item) => item.href === "/module-example"));

    process.env.NEXT_PUBLIC_FEATURE_CHAT2 = "false";
    assert.ok(getSidebarNavigation("pl").primary.every((item) => item.href !== "/chat2"));
  });

  it("keeps optional devices between Smart Life and Workflow", () => {
    process.env.NEXT_PUBLIC_FEATURE_SMART_HOME = "true";
    process.env.NEXT_PUBLIC_FEATURE_VISION = "true";
    process.env.NEXT_PUBLIC_FEATURE_MODULE_EXAMPLE = "true";
    const automation = getSidebarNavigation("pl").groups.find(group => group.id === "automation");
    const routes = automation?.items.map(item => item.href) ?? [];
    assert.equal(routes.at(-1), "/workflow-control");
    assert.ok(routes.includes("/module-example"));
    if (routes.includes("/smart-life")) assert.equal(routes[0], "/smart-life");
    if (routes.includes("/smart-life") && routes.includes("/vision")) assert.equal(routes[1], "/vision");
  });

  it("marks the most specific link current on nested routes", () => {
    const items = getNavigationItems();
    assert.equal(activeSidebarRoute("/inspector/model-introspection", items), "/inspector/model-introspection");
    assert.equal(activeSidebarRoute("/inspector/model-introspection/details", items), "/inspector/model-introspection");
    assert.equal(activeSidebarRoute("/inspector-extra", items), undefined);
  });
});
