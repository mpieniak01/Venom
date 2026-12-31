import { test, expect, type Page } from "@playwright/test";

const id = "a1234567-abcd-4567-9876-123456789012";
const stamp = "2026-12-30T12:34:56.123Z";
async function fixture(page: Page, language = "pl") {
  await page.addInitScript(
    (lang) => localStorage.setItem("venom-language", lang),
    language,
  );
  const calls: string[] = [];
  let aborted = false;
  const searches: string[] = [];
  await page.route("**/api/v1/queue/task/*/abort", (route) => {
    calls.push(
      route.request().method() + " " + new URL(route.request().url()).pathname,
    );
    aborted = true;
    return route.fulfill({ json: { success: true } });
  });
  await page.route("**/api/v1/workflow/**", (route) => {
    const url = new URL(route.request().url());
    calls.push(route.request().method() + " " + url.pathname);
    const item = {
      request_id: id,
      created_at: stamp,
      title: "Podsumuj raport kwartalny",
      task_status: aborted ? "FAILED" : "PROCESSING",
      display_status: aborted ? "ABORTED" : "PROCESSING",
    };
    if (url.pathname.endsWith("/executions")) {
      const q = route.request().headers()["x-flow-search"];
      if (q) searches.push(decodeURIComponent(q));
      return route.fulfill({
        json: {
          items: q ? [] : [item],
          counts: { [item.display_status]: 1 },
          total: q ? 0 : 1,
          as_of: stamp,
        },
      });
    }
    if (url.pathname.endsWith(id))
      return route.fulfill({
        json: {
          ...item,
          task_id: id,
          can_abort: !aborted,
          llm_model: "example-model",
          llm_provider: "ollama",
          steps: [
            "tool_requirement",
            "context_preview",
            "classify_intent",
            "start",
            "single_model_execution",
          ].map((action, index) => ({
            index,
            action,
            component: [
              "DecisionGate",
              "DecisionGate",
              "Orchestrator",
              "LLM",
              "DecisionGate",
            ][index],
            status: "ok",
            timestamp: stamp,
            details: "Kontrolny wpis " + index,
          })),
        },
      });
    if (url.pathname.endsWith("/configuration"))
      return route.fulfill({
        json: {
          active_runtime: { provider: "ollama", model: "active-model" },
          settings: null,
          section_errors: ["settings"],
          warnings: [],
          services: [],
          as_of: stamp,
        },
      });
    if (
      url.pathname.endsWith("/audit") &&
      url.searchParams.get("view") === "summary" &&
      url.searchParams.get("resource_type") === "config"
    ) {
      const entries = url.searchParams.has("result")
        ? []
        : [
            {
              operation_id: "op-id",
              operation_type: "plan",
              resource_id: "demo-resource",
              result: "success",
              params: { changes_count: 4 },
              timestamp: stamp,
            },
          ];
      return route.fulfill({
        json: { entries, total_count: entries.length, page: 1, page_size: 15 },
      });
    }
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto("/workflow-control");
  await expect(page.locator(".flows .row")).toBeVisible({ timeout: 15000 });
  return { calls, searches };
}

test("flows scope selection, abort confirmation and read-only tabs", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  const { calls, searches } = await fixture(page);
  const root = page.locator(".flows");
  await expect(root.locator(".details")).toContainText("example-model");
  await expect(root.locator(".details a")).toHaveAttribute(
    "href",
    "/inspector?request_id=" + id,
  );
  await root.locator(".step").first().click();
  await expect(root.locator(".details")).toContainText("Kontrolny wpis 0");
  await expect(root.locator(".timeline .danger")).toBeInViewport({ ratio: 1 });
  await expect(root.locator(".details a")).toBeInViewport({ ratio: 1 });
  await page.screenshot({ path: info.outputPath("desktop.png") });
  const abort = root.locator(".timeline .danger");
  await abort.click();
  await expect(root.getByRole("dialog")).toContainText(id);
  await page.keyboard.press("Escape");
  await expect(root.getByRole("dialog")).toHaveCount(0);
  expect(calls.filter((s) => s.startsWith("POST"))).toEqual([]);
  await abort.click();
  await root.locator("dialog .danger").click();
  await expect(root.locator(".timeline .state")).toHaveAttribute(
    "data-status",
    "ABORTED",
  );
  await expect(abort).toHaveCount(0);
  await root.getByRole("searchbox").fill("ćma");
  await expect(root.locator(".rows")).toContainText("Brak pasujących");
  expect(searches).toContain("ćma");
  expect(page.url()).not.toContain("%C4%87");
  await root.locator(".tabs button").nth(1).click();
  await expect(root).toContainText("active-model");
  await expect(root.getByRole("alert")).toBeVisible();
  await root.locator(".tabs button").nth(2).click();
  await root.locator(".row").click();
  await expect(root).toContainText("op-id");
  await root.locator("select").selectOption("partial");
  await expect(root).toContainText("Brak wpisów");
  await expect(root).not.toContainText("op-id");
  expect(calls.filter((s) => s.startsWith("POST"))).toEqual([
    "POST /api/v1/queue/task/" + id + "/abort",
  ]);
  expect(calls.some((s) => /control\/(state|options)/.test(s))).toBe(false);
});

test("mobile flows list, timeline, detail and back", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await fixture(page);
  const root = page.locator(".flows");
  await expect(root.locator(".timeline")).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("list.png") });
  await root.locator(".row").click();
  await expect(root.locator(".step")).toHaveCount(5);
  await expect(root.locator(".timeline footer .wide")).toBeHidden();
  await expect(root.locator(".timeline .danger")).toBeInViewport({ ratio: 1 });
  await page.screenshot({ path: info.outputPath("mobile.png") });
  await root.locator(".step").last().click();
  await expect(root.locator(".details")).toBeVisible();
  await expect(page).toHaveURL(/step=5/);
  await page.screenshot({ path: info.outputPath("step.png") });
  await root.locator(".back").click();
  await expect(root.locator(".timeline")).toBeVisible();
  await root.locator(".back").click();
  await expect(root.locator(".row")).toBeVisible();
});

test("long labels and changes in orientation keep the selection", async ({
  page,
}) => {
  await fixture(page, "de");
  const root = page.locator(".flows");
  await expect(root.locator("h1")).toHaveText("Abläufe");
  await root.locator(".step").last().click();
  for (const width of [1500, 1366, 1024, 931, 930, 741, 740, 390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    await expect(root.locator(".details")).toContainText("Kontrolny wpis 4");
    expect(
      await root.evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
      String(width),
    ).toBe(true);
  }
});

test("flows prevents a second abort while awaiting a failed request", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await fixture(page);
  let count = 0;
  let finish!: () => void;
  const waiting = new Promise<void>((resolve) => {
    finish = resolve;
  });
  await page.route("**/api/v1/queue/task/*/abort", async (route) => {
    count++;
    await waiting;
    await route.abort("timedout");
  });
  const root = page.locator(".flows");
  const button = root.locator(".timeline .danger");
  await button.click();
  await root.locator("dialog .danger").click();
  await expect.poll(() => count).toBe(1);
  await root.locator(".reload").click();
  await expect(root).toContainText("Przerywanie…");
  await expect(button).toHaveCount(0);
  finish();
  await expect(root).toContainText("Nie udało się potwierdzić");
  await expect(root.locator(".timeline .state")).toHaveAttribute(
    "data-status",
    "PROCESSING",
  );
  expect(count).toBe(1);
});

test("flows clears empty search and keeps the selected status filter reversible", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await fixture(page, "en");
  const root = page.locator(".flows");
  const active = root.locator(".counts button").first();
  await active.click();
  await expect(active).toHaveAttribute("aria-pressed", "true");
  await root.getByRole("searchbox").fill("no matches");
  await root.getByRole("button", { name: "Clear filters" }).click();
  await expect(root.getByRole("searchbox")).toHaveValue("");
  await expect(active).toHaveAttribute("aria-pressed", "false");
  await expect(root.locator(".timeline")).toBeVisible();
});
