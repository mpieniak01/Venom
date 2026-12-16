import { expect, test } from "@playwright/test";
import runChat2Acceptance from "./chat2-acceptance.mjs";

test("Studio restores style before hydration and keeps the editor on a live change", async ({ page }) => {
  test.skip(process.env.E2E_CHAT2 !== "1", "Requires Chat 2.0.");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/chat2");
  const picker = page.getByTestId("ui-style-picker");
  const draft = page.locator(".studio-compose textarea");
  await draft.fill("Unsent draft");
  await picker.selectOption("compact");
  await expect(page.locator("html")).toHaveAttribute("data-ui-style", "compact");
  await expect(draft).toHaveValue("Unsent draft");
  await page.route("**/_next/**/*.js*", route => route.abort());
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.locator("html")).toHaveAttribute("data-ui-style", "compact");
  await page.unroute("**/_next/**/*.js*");
  await page.reload();
  await expect(picker).toHaveValue("compact");
  await picker.selectOption("classic");
  await expect(page.locator("html")).toHaveAttribute("data-ui-style", "classic");
});

test.describe("Chat 2.0 Studio — fake API and audio acceptance", () => {
  test.skip(process.env.E2E_CHAT2 !== "1", "Opt in with E2E_CHAT2=1 and NEXT_PUBLIC_FEATURE_CHAT2=true on the tested UI.");

  test("isolated shell retains history, materials, Stop and shared voice context", async ({ page, baseURL }) => {
    test.setTimeout(180_000);
    const result = await runChat2Acceptance(page, baseURL || "http://127.0.0.1:3300", {
      localAdminOrigin: process.env.E2E_CHAT2_LOCAL_ADMIN_ORIGIN,
    });
    expect(result.fakeAPI).toBe(true);
    expect(result.realProviderCalls).toBe(0);
    expect(result.realMicrophoneCalls).toBe(0);
    expect(result.assertions.length).toBeGreaterThanOrEqual(30);
    expect(result.counters.externalAttempts).toBe(0);
    expect(result.counters.unexpectedWrites).toBe(0);
    expect(result.counters.tracksStopped).toBe(result.counters.tracksCreated);
    expect(result.counters.playbackActive).toBe(0);
    expect(result.counters.hydrationErrors).toBe(0);
  });
});

test("mobile Chat 2.0 restores one avatar from the navigation bar after closing it", async ({ page }) => {
  test.skip(process.env.E2E_CHAT2 !== "1" || process.env.NEXT_PUBLIC_CHAT2_AVATAR_ENABLED === "false",
    "Requires Chat 2.0 with conversation avatars enabled.");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/chat2");
  const toggle = page.locator(".studio-rail").getByRole("button", { name: /awatar|avatar/i });
  const panel = page.getByTestId("conversation-avatar");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  await expect(panel).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await panel.getByRole("button", { name: /Ukryj awatara|Hide avatar|Avatar ausblenden/i }).click();
  await expect(panel).toHaveCount(0);
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  await expect(panel).toHaveCount(1);
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
});
