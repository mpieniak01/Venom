import { expect, test } from "@playwright/test";
import runChat2Acceptance from "./chat2-acceptance.mjs";

test("Studio shows the active style and opens a matching language menu", async ({ page }) => {
  test.skip(process.env.E2E_CHAT2 !== "1", "Requires Chat 2.0.");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/chat2");
  const header = page.locator(".studio-top");
  const language = header.getByTestId("studio-language-picker");
  const style = header.getByTestId("ui-style-picker");

  await language.click();
  const menu = page.getByRole("listbox");
  const options = menu.getByRole("option");
  await expect(options).toHaveText(["PL", "EN", "DE"]);
  for (const option of await options.all()) {
    await expect(option).toBeInViewport({ ratio: 1 });
  }
  await menu.getByRole("option", { name: "PL", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "pl");
  await expect(language).toBeFocused();
  await expect(style).toHaveText("Klasyczny");

  await style.click();
  await page.getByTestId("ui-style-option-compact").click();
  await expect(style).toHaveText("Kompaktowy");

  await language.click();
  await menu.getByRole("option", { name: "EN", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(language).toHaveText("EN");
  await expect(style).toHaveText("Compact");

  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Options", exact: true }).click();
  const sheet = page.getByRole("dialog");
  await expect(sheet).toHaveAccessibleName("Options");
  await sheet.getByText("Advanced", { exact: true }).click();
  const mobileLanguage = sheet.getByTestId("studio-language-picker");
  await mobileLanguage.press("ArrowDown");
  await expect(options).toHaveText(["PL", "EN", "DE"]);
  await expect(menu.getByRole("option", { name: "EN", exact: true })).toHaveAttribute("data-state", "checked");
  await menu.getByRole("option", { name: "DE", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "de");
  await expect(mobileLanguage).toHaveText("DE");
});

test("Studio restores style before hydration and keeps the editor on a live change", async ({ page }) => {
  test.skip(process.env.E2E_CHAT2 !== "1", "Requires Chat 2.0.");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/chat2");
  const picker = page.getByTestId("ui-style-picker");
  const draft = page.locator(".studio-compose textarea");
  await draft.fill("Unsent draft");
  await expect(page.locator(".studio-top").getByTestId("ui-style-picker")).toBeVisible();
  await picker.press("ArrowDown");
  await expect(page.getByTestId("ui-style-option-classic")).toHaveAttribute("data-state", "checked");
  await expect(page.getByTestId("ui-style-option-compact")).toBeInViewport();
  await page.keyboard.press("Escape");
  await expect(picker).toBeFocused();
  await picker.click();
  await page.getByTestId("ui-style-option-compact").click();
  await expect(page.locator("html")).toHaveAttribute("data-ui-style", "compact");
  await expect(draft).toHaveValue("Unsent draft");
  await page.route("**/_next/**/*.js*", route => route.abort());
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.locator("html")).toHaveAttribute("data-ui-style", "compact");
  await page.unroute("**/_next/**/*.js*");
  await page.reload();
  await expect(picker).toHaveAttribute("data-style", "compact");
  await picker.click();
  await page.getByTestId("ui-style-option-classic").click();
  await expect(page.locator("html")).toHaveAttribute("data-ui-style", "classic");
});

test("Studio resumes drafts with their own attachments and keeps other chats intact", async ({ page }) => {
  test.skip(process.env.E2E_CHAT2 !== "1", "Requires Chat 2.0.");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.addInitScript(() => {
    localStorage.setItem("venom-session-id", "draft-first");
    localStorage.setItem("venom-chat-sessions", JSON.stringify([
      { id: "draft-second", title: "Budget", updatedAt: "2026-01-01" },
      { id: "draft-empty", title: "Empty", updatedAt: "2026-01-01" },
    ]));
    localStorage.setItem("venom-chat-draft:draft-empty", "   ");
    localStorage.setItem("venom-chat-draft:materials:draft-second", JSON.stringify(["file-7"]));
  });
  await page.goto("/chat2");
  const editor = page.locator(".studio-compose textarea");
  const open = page.locator(".studio-compose").getByRole("button", { name: /Szkice|Drafts|Entwürfe/ });
  const rows = page.locator(".studio-draft-row");
  await editor.fill("First draft");
  await open.click();
  await expect(rows).toHaveCount(2);
  await expect(page.locator(".studio-drafts-empty")).toBeHidden();
  await rows.filter({ hasText: "Budget" }).click();
  await expect(editor).toBeFocused();
  await expect(editor).toHaveValue("");
  const attachment = page.locator(".studio-attachments button");
  await expect(attachment).toHaveAttribute("aria-label", /file-7/);
  await attachment.click();
  await open.click();
  await expect(rows).toHaveCount(1);
  await rows.filter({ hasText: "First draft" }).click();
  await expect(editor).toHaveValue("First draft");
  await expect(attachment).toHaveCount(0);
  await editor.clear();
  await open.click();
  await expect(page.locator(".studio-drafts-empty")).toBeVisible();
});

test.describe("Studio touch controls", () => {
  test.use({ hasTouch: true, viewport: { width: 1440, height: 900 } });

  test("wide touch screens retain full-size draft and voice controls in both styles", async ({ page }) => {
    test.skip(process.env.E2E_CHAT2 !== "1", "Requires Chat 2.0.");
    await page.route("**/api/v1/chat/materials/capabilities*", route =>
      route.fulfill({ json: { text: true, voice: true } }));
    await page.goto("/chat2");
    const picker = page.getByTestId("ui-style-picker");
    await page.locator(".studio-voice-trigger").tap();
    await expect(page.locator(".studio-record")).toBeVisible();
    const actions = page.locator(".studio-compose-actions button, .studio-voice-actions button");
    for (const style of ["classic", "compact"]) {
      await picker.tap();
      await page.getByTestId(`ui-style-option-${style}`).tap();
      await expect(page.locator("html")).toHaveAttribute("data-ui-style", style);
      await expect(actions).toHaveCount(7);
      expect(await actions.evaluateAll(buttons => buttons.every(button => {
        const { width, height } = button.getBoundingClientRect();
        return width >= 44 && height >= 44;
      }))).toBe(true);
    }
  });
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
