import { randomUUID } from "node:crypto";
import { mkdir, unlink, writeFile } from "node:fs/promises";
import { dirname } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import baseline from "./fixtures/theme-cascade-baseline.json";

const properties = [
  "background-color", "background-image", "border-top-color", "border-top-width",
  "border-right-color", "border-right-width", "border-left-style", "border-radius",
  "backdrop-filter", "padding-top", "padding-right", "font-family", "color",
  "outline-style", "outline-width", "box-shadow",
];
const legacyOverrides = baseline.declarations
  .map(({ selector, property, value }) => `${selector} { ${property}: ${value} !important; }`)
  .join("\n");
const fixtureHtml = `
  <main class="cascade-grid">
    <section id="panel" data-cascade-fixture class="glass-panel cascade-utility">Panel</section>
    <section id="kpi" data-cascade-fixture class="glass-panel kpi-panel cascade-utility">KPI</section>
    <section id="queue" data-cascade-fixture class="glass-panel queue-panel cascade-utility">Queue</section>
    <section id="console" data-cascade-fixture class="glass-panel command-console-panel cascade-utility">Console</section>
    <aside id="sidebar" data-cascade-fixture class="sidebar glass-panel cascade-utility">Sidebar</aside>
    <aside id="aside-panel" data-cascade-fixture class="glass-panel cascade-utility">Aside panel</aside>
    <nav id="nav-panel" data-cascade-fixture class="glass-panel cascade-utility">Navigation</nav>
    <div class="cascade-fields">
      <input id="text-input" data-cascade-fixture class="cascade-utility" aria-label="Text fixture" value="Text" />
      <input id="disabled-input" data-cascade-fixture class="cascade-utility" aria-label="Disabled fixture" value="Disabled" disabled />
      <input id="readonly-input" data-cascade-fixture class="cascade-utility" aria-label="Read only fixture" value="Read only" readonly />
      <textarea id="textarea" data-cascade-fixture class="cascade-utility" aria-label="Textarea fixture">Text area</textarea>
    </div>
    <button id="reset-focus">Reset fixture focus</button>
  </main>`;
const fixtureCss = `
  .cascade-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px; padding:16px; }
  .cascade-grid > section, .cascade-grid > aside, .cascade-grid > nav { min-height:80px; }
  .cascade-fields { display:grid; gap:12px; grid-column:1 / -1; }
  @layer utilities {
    .cascade-utility { background:rgb(255,0,0); border:0; border-radius:99px; padding:3px;
      backdrop-filter:none; color:rgb(0,255,0); font-family:serif; outline:5px solid red; box-shadow:none; }
    .cascade-utility:focus { border-color:blue; outline:5px solid blue; box-shadow:none; }
  }
  @media (max-width:500px) { .cascade-grid { grid-template-columns:1fr; } }
`;

async function captureStyles(page: Page) {
  await page.locator("#reset-focus").focus();
  const normal = await page.locator("[data-cascade-fixture]").evaluateAll((elements, names) =>
    Object.fromEntries(elements.map((element) => {
      const style = getComputedStyle(element);
      const after = getComputedStyle(element, "::after");
      return [element.id, { ...Object.fromEntries(names.map((name) => [name, style.getPropertyValue(name)])), afterDisplay: after.display }];
    })), properties);
  const focused: Record<string, Record<string, string>> = {};
  for (const id of ["text-input", "textarea"]) {
    await page.locator(`#${id}`).focus();
    focused[id] = await page.locator(`#${id}`).evaluate((element, names) => {
      const style = getComputedStyle(element);
      return Object.fromEntries(names.map((name) => [name, style.getPropertyValue(name)]));
    }, properties);
  }
  return { normal, focused };
}

test("compact permissions table saves space and restores the classic row height", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/config?tab=permissions");
  await expect(page.locator("html")).toHaveAttribute("data-hydrated", "true");
  const table = page.locator("#config-panel-permissions table");
  const header = table.locator("th").first();
  await expect(header).toBeVisible();
  const classic = await header.evaluate((cell) => cell.clientHeight);
  await page.evaluate(() => window.dispatchEvent(new StorageEvent("storage", { key: "venom-ui-style", newValue: "compact" })));
  await expect(header).toHaveCSS("padding-top", "5px");
  expect(await header.evaluate((cell) => cell.clientHeight)).toBeLessThan(classic);
  expect(await table.evaluate((element) => {
    const scroller = element.parentElement!;
    return scroller.scrollWidth > scroller.clientWidth && scroller.getBoundingClientRect().right <= innerWidth;
  })).toBe(true);
  await page.evaluate(() => window.dispatchEvent(new StorageEvent("storage", { key: "venom-ui-style", newValue: "classic" })));
  await expect.poll(() => header.evaluate((cell) => cell.clientHeight)).toBe(classic);
});

test("compact Brain keeps the filters and actions below the mobile canvas", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.addInitScript(() => localStorage.setItem("venom-ui-style", "compact"));
  await page.goto("/brain");
  await expect(page.locator("html")).toHaveAttribute("data-hydrated", "true");
  const graph = page.getByTestId("brain-graph-panel");
  await expect(graph).toHaveCSS("border-radius", "0px");
  const tools = graph.locator(".brain-tools");
  await expect(tools).toHaveCount(2);
  const canvas = await graph.getByTestId("graph-container").boundingBox();
  const filters = await tools.first().boundingBox();
  const actions = await tools.last().boundingBox();
  expect(filters!.y).toBeGreaterThanOrEqual(canvas!.y + canvas!.height);
  expect(actions!.y).toBeGreaterThanOrEqual(filters!.y + filters!.height);
  expect(await page.locator(".brain-legend").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
});

test("compact workflow keeps edge endpoints aligned with the handles", async ({ page }) => {
  await page.route("**/api/v1/workflow/control/state**", (route) => route.fulfill({
    json: { system_state: {
      decision_strategy: "advanced", intent_mode: "expert", kernel: "optimized",
      runtime_services: [{ id: "backend", name: "backend", kind: "backend", status: "running" }],
      execution_steps: [
        { id: "first", component: "intent", action: "classify", status: "ok", stage: "execution", related_service_id: "backend" },
        { id: "last", component: "response", action: "answer", status: "ok", stage: "execution", depends_on_step_id: "first" },
      ],
    } },
  }));
  await page.goto("/workflow-control");
  const node = page.locator(".console-graph-node").first();
  await expect(node).toBeVisible();
  const edges = page.locator(".react-flow__edge");
  await expect(edges.nth(1)).toBeAttached();
  const classic = await node.evaluate((el) => [el.clientWidth, el.clientHeight]);
  await page.getByTestId("console-top-bar").getByTestId("ui-style-picker").click();
  await page.getByTestId("ui-style-option-compact").click();
  await expect(node).toHaveCSS("border-radius", "0px");
  expect(await node.evaluate((el) => [el.clientWidth, el.clientHeight])).toEqual(classic);
  await expect.poll(() => edges.evaluateAll((elements) => elements.length >= 2 && elements.every((edge) => {
    const path = edge.querySelector("path")!;
    return ["source", "target"].every((type, index) => {
      const endpoint = path.getPointAtLength(index ? path.getTotalLength() : 0).matrixTransform(path.getScreenCTM()!);
      return Array.from(document.querySelectorAll(`.react-flow__handle.${type}`)).some((handle) => {
        const { x, y, width, height } = handle.getBoundingClientRect();
        const distance = Math.hypot(endpoint.x - x - width / 2, endpoint.y - y - height / 2);
        return Math.abs(distance - width / 2) < 1;
      });
    });
  }))).toBe(true);
});

for (const theme of ["venom-dark", "venom-light"]) {
  test(`keeps compact controls and portals keyboard accessible in ${theme}`, async ({ page }, testInfo) => {
    // Cold compilation and two portal transitions share the scenario budget.
    testInfo.setTimeout(Math.max(testInfo.timeout, 60_000));
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.route("**/api/v1/config/runtime", route => route.fulfill({ json: { status: "success", config: {} } }));
    await page.goto("/");
    const bar = page.getByTestId("console-top-bar");
    const trigger = bar.getByTestId("topbar-theme-switcher");
    await trigger.click();
    await page.getByTestId(`theme-option-${theme}`).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    const classicRadius = await trigger.evaluate((node) => getComputedStyle(node).borderRadius);

    const stylePicker = bar.getByTestId("ui-style-picker");
    const languagePicker = bar.getByTestId("topbar-language-switcher");
    const commandCenter = bar.getByTestId("topbar-command-center");
    const actionHeight = () => commandCenter.evaluate((node) => getComputedStyle(node).height);
    for (const picker of [trigger, stylePicker, languagePicker]) {
      await expect(picker).toHaveCSS("height", await actionHeight());
      await expect(picker).toHaveCSS("border-radius", classicRadius);
      await expect(picker).toHaveCSS("font-weight", "600");
    }
    await expect(stylePicker).toHaveText(/^(Klasyczny|Classic|Klassisch)$/);
    await trigger.press("Tab");
    await expect(stylePicker).toBeFocused();
    await expect(stylePicker).toHaveCSS("outline-style", "solid");
    await stylePicker.press("ArrowDown");
    await page.getByTestId("ui-style-option-compact").click();
    await expect(stylePicker).toHaveText(/^(Kompaktowy|Compact|Kompakt)$/);
    await expect(stylePicker).toBeFocused();
    for (const picker of [trigger, stylePicker, languagePicker]) {
      await expect(picker).toHaveCSS("height", await actionHeight());
      await expect(picker).toHaveCSS("border-radius", "2px");
    }
    await expect(bar).toHaveCSS("backdrop-filter", "none");
    await trigger.press("ArrowDown");
    const menu = page.getByRole("listbox");
    await expect(menu).toHaveCSS("border-radius", "0px");
    await expect(menu.locator(":focus")).toHaveCSS("outline-style", "solid");
    await page.keyboard.press("Escape");
    await expect(trigger).toBeFocused();

    await languagePicker.press("ArrowDown");
    await expect(menu).toHaveCSS("border-radius", "0px");
    await menu.getByRole("option", { name: "English" }).click();
    await expect(page.locator("html")).toHaveAttribute("lang", "en");
    await expect(languagePicker).toBeFocused();

    const commands = bar.getByTestId("topbar-command");
    await commands.click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await expect(dialog).toHaveCSS("border-radius", "0px");
    const search = dialog.getByRole("textbox");
    await expect(search).toBeFocused();
    await search.fill("Venom");
    await page.evaluate(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: "venom-ui-style", newValue: "classic" }));
    });
    await expect(stylePicker).toHaveAttribute("data-style", "classic");
    await expect(search).toHaveValue("Venom");
    await expect(search).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(commands).toBeFocused();
    await expect(trigger).toHaveCSS("border-radius", classicRadius);

    await trigger.focus();
    await page.keyboard.press("Control+k");
    await expect(dialog).toBeVisible();
    await expect(search).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(trigger).toBeFocused();
  });

  for (const viewport of [{ width: 1280, height: 960 }, { width: 390, height: 844 }]) {
    test(`preserves the cascade and appearance for ${theme} at ${viewport.width}px`, async ({ page }, testInfo) => {
      expect(["default", "none", "missing"]).toContain(testInfo.config.updateSnapshots);
      expect(testInfo.project.ignoreSnapshots).toBe(false);
      await page.setViewportSize(viewport);
      await page.goto("/");
      const fontClasses = await page.locator("html").getAttribute("class");
      const bodyClasses = await page.locator("body").getAttribute("class");
      const links = await page.locator('link[rel="stylesheet"]').evaluateAll((elements) =>
        elements.map((element) => (element as HTMLLinkElement).href));
      expect(links.length).toBeGreaterThan(0);
      // Preserve stylesheet URL bases so relative font URLs resolve as in the app.
      const stylesheetLinks = links.map((url) => `<link rel="stylesheet" href="${url}">`).join("\n");
      // A full navigation discards the app's hydration/effects before the CSS fixture.
      const fixtureUrl = new URL(`/__theme-cascade-${randomUUID()}`, page.url()).href;
      await page.route(fixtureUrl, (route) => route.fulfill({
        contentType: "text/html",
        body: `<!doctype html><html class="${fontClasses ?? ""}" data-theme="${theme}"><head>${stylesheetLinks}</head><body class="${bodyClasses ?? ""}">${fixtureHtml}</body></html>`,
      }));
      await page.goto(fixtureUrl);
      await expect(page.locator('link[rel="stylesheet"]')).toHaveCount(links.length);
      expect(await page.locator('link[rel="stylesheet"]').evaluateAll((elements) =>
        elements.every((element) => (element as HTMLLinkElement).sheet !== null))).toBe(true);
      await page.addStyleTag({ content: fixtureCss });
      await page.evaluate(() => document.fonts.ready);
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      const current = await captureStyles(page);
      const currentImage = await page.screenshot({ fullPage: true, animations: "disabled", caret: "hide" });
      await page.addStyleTag({ content: legacyOverrides });
      const legacy = await captureStyles(page);
      const legacyImage = await page.screenshot({ fullPage: true, animations: "disabled", caret: "hide" });
      await testInfo.attach("current.png", { body: currentImage, contentType: "image/png" });
      await testInfo.attach("legacy-baseline.png", { body: legacyImage, contentType: "image/png" });
      await testInfo.attach("computed-styles.json", { body: Buffer.from(JSON.stringify({ current, legacy }, null, 2)), contentType: "application/json" });
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      expect(current).toEqual(legacy);
      const snapshotName = `legacy-cascade-${randomUUID()}.png`;
      const expectedPath = testInfo.snapshotPath(snapshotName, { kind: "snapshot" });
      await mkdir(dirname(expectedPath), { recursive: true });
      await writeFile(expectedPath, legacyImage, { flag: "wx" });
      try {
        expect(currentImage, "removing important must preserve fixture pixels").toMatchSnapshot(snapshotName, {
          // Ignore tiny antialiasing shades; geometry and CSS values remain strict.
          threshold: 0.02,
          maxDiffPixels: 0,
        });
      } finally {
        await unlink(expectedPath);
      }
    });
  }
}
