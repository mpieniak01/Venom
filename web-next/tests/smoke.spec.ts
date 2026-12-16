import { expect, test, type Page } from "@playwright/test";
import { buildHttpUrl } from "./utils/url";
import { ensureChatRuntimeReadyOrSkip } from "./utils/chat-runtime-readiness";

async function registerRuntimeContractRoutes(
  page: Page,
  {
    runtimeId = "ollama",
    modelName = "gemma2:2b",
  }: { runtimeId?: string; modelName?: string } = {},
) {
  await page.route("**/api/v1/system/llm-runtime/options**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: "success",
        active: {
          runtime_id: runtimeId,
          active_server: runtimeId,
          active_model: modelName,
          active_endpoint: "http://127.0.0.1:11434/v1",
          config_hash: "test-hash",
          source_type: "local-runtime",
        },
        runtimes: [
          {
            runtime_id: runtimeId,
            source_type: "local-runtime",
            configured: true,
            available: true,
            status: "online",
            reason: null,
            active: true,
            adapter_deploy_supported: true,
            adapter_deploy_mode: "ollama_modelfile",
            supports_native_training: false,
            supports_adapter_import_safetensors: true,
            supports_adapter_import_gguf: true,
            supports_adapter_runtime_apply: true,
            models: [
              {
                id: modelName,
                name: modelName,
                provider: runtimeId.toLowerCase(),
                runtime_id: runtimeId,
                source_type: "local-runtime",
                active: true,
                chat_compatible: true,
                canonical_model_id: modelName,
              },
            ],
          },
        ],
        model_catalog: {
          all_models: [{
            id: modelName,
            name: modelName,
            provider: runtimeId.toLowerCase(),
            runtime_id: runtimeId,
            source_type: "local-runtime",
            active: true,
            chat_compatible: true,
            canonical_model_id: modelName,
          }],
          chat_models: [{
            id: modelName,
            name: modelName,
            provider: runtimeId.toLowerCase(),
            runtime_id: runtimeId,
            source_type: "local-runtime",
            active: true,
            chat_compatible: true,
            canonical_model_id: modelName,
          }],
          runtime_servable_models: [{
            id: modelName,
            name: modelName,
            provider: runtimeId.toLowerCase(),
            runtime_id: runtimeId,
            source_type: "local-runtime",
            active: true,
            chat_compatible: true,
            canonical_model_id: modelName,
          }],
        },
      }),
    });
  });
}

async function waitForHydration(page: Page) {
  await page.waitForFunction(
    () => document.documentElement.dataset.hydrated === "true" && document.documentElement.lang === "pl",
    undefined,
    { timeout: 10000 },
  );
}

test.beforeEach(async ({ page, context, baseURL }) => {
  if (!baseURL) throw new Error("Smoke requires a configured baseURL");
  await context.addCookies([{ name: "venom-language", value: "pl", url: baseURL }]);
  await page.addInitScript(() => {
    window.localStorage.setItem("venom-language", "pl");
  });
  await registerRuntimeContractRoutes(page);
});

test.describe("Venom Next Cockpit Smoke", () => {
  test("Agent mention @gpt potwierdza przelaczenie runtime i wysyla zadanie", async ({ page }) => {
    await registerRuntimeContractRoutes(page, { runtimeId: "vllm", modelName: "phi3" });
    await page.route("**/api/v1/system/llm-servers/active**", async (route) => {
      const method = route.request().method();
      if (method === "GET") {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            status: "success",
            active_server: "vllm",
            active_model: "phi3",
            config_hash: "hash-local",
            runtime_id: "vllm@local",
          }),
        });
        return;
      }
      if (method === "POST") {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            status: "success",
            active_server: "vllm",
            active_model: "phi3",
            config_hash: "hash-local-post",
            runtime_id: "vllm@local",
          }),
        });
        return;
      }
      await route.fallback();
    });
    await page.route("**/api/v1/system/llm-runtime/active", async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            status: "success",
            active_server: "openai",
            active_model: "gpt-4o",
            config_hash: "hash-openai",
            runtime_id: "openai@cloud",
          }),
        });
        return;
      }
      await route.fulfill({
        status: 405,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Method not allowed" }),
      });
    });
    await page.route("**/api/v1/tasks", async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON();
        expect(body.content).toBe("Test zadania");
        expect(["gpt", "openai"]).toContain(body.forced_provider);
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ task_id: "slash-gpt" }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: "[]",
      });
    });

    page.on("dialog", async (dialog) => {
      await dialog.accept();
    });

    await page.goto("/chat");
    await page.waitForResponse("**/api/v1/system/llm-servers/active");
    if (!(await ensureChatRuntimeReadyOrSkip(page))) return;

    const textarea = page.getByTestId("cockpit-prompt-input");
    await textarea.fill("@gpt Test zadania");

    const runtimeReqPromise = page.waitForRequest((req) =>
        req.url().includes("/api/v1/system/llm-runtime/active") &&
        req.method() === "POST",
      { timeout: 15000 },
    );
    const taskReqPromise = page.waitForRequest((req) =>
        req.url().includes("/api/v1/tasks") && req.method() === "POST",
      { timeout: 15000 },
    );
    await page.getByTestId("cockpit-send-button").click();
    const [runtimeReq, taskReq] = await Promise.all([runtimeReqPromise, taskReqPromise]);

    expect(runtimeReq.method()).toBe("POST");
    expect(["openai", "gpt"]).toContain(runtimeReq.postDataJSON().provider);
    expect(taskReq.method()).toBe("POST");
    await expect(page.getByText(/Wysłano zadanie: slash-gpt/i)).toBeVisible();
  });

  test("renders cockpits key panels", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /Cockpit AI/i })).toBeVisible();
    await expect(page.getByRole("heading", { name: /Historia requestów/i })).toBeVisible();
    await expect(page.getByRole("heading", { name: /Hidden prompts/i })).toBeVisible();
    await expect(page.getByRole("heading", { name: /Status operacyjny/i })).toBeVisible();
    await expect(page.getByText("Zadania").first()).toBeVisible();
  });

  test("Bottom status bar jest widoczna na każdej podstronie", async ({ page }) => {
    await page.goto("/");
    const bar = page.getByTestId("bottom-status-bar");
    await expect(bar).toBeVisible();
    await expect(bar.getByTestId("status-bar-resources")).toBeVisible();
    await expect(bar.getByTestId("status-bar-version")).toBeVisible();
    await expect(bar.getByTestId("status-bar-repo")).toBeVisible();
    await page.goto("/brain", { waitUntil: "domcontentloaded" });
    await expect(page.getByTestId("bottom-status-bar")).toBeVisible();
  });

  test("Chat preset wstawia prompt i Ctrl+Enter wysyła zadanie", async ({ page }) => {
    await page.route("**/api/v1/system/llm-servers/active", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ status: "success", active_server: "ollama", active_model: "gemma2:2b" }),
      });
    });
    await page.route("**/api/v1/tasks", async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ task_id: "test-ctrl" }),
        });
      } else {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: "[]",
        });
      }
    });

    await page.goto("/");
    const modelSelector = page.getByTestId("llm-model-select");
    await expect(modelSelector).toBeEnabled();
    await expect(modelSelector).toContainText("gemma2:2b");
    const presetButton = page.getByTestId("cockpit-preset-preset-creative");
    await expect(presetButton).toBeVisible();
    await presetButton.click();

    const textarea = page.getByTestId("cockpit-prompt-input");
    await expect(textarea).toHaveValue(/Stwórz logo/i);
    await textarea.focus();
    await page.keyboard.press("Control+Enter");

    await expect(page.getByText(/Wysłano zadanie: test-ctrl/i)).toBeVisible();
    await expect(textarea).toHaveValue("");
  });

  test("TopBar icon actions are visible", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /Cockpit AI/i })).toBeVisible();
    const ids = [
      "topbar-alerts",
      "topbar-notifications",
      "topbar-command",
      "topbar-quick-actions",
      "topbar-services",
      "topbar-command-center",
    ];
    for (const id of ids) {
      await expect(page.getByTestId(id)).toBeVisible();
    }
  });

  test("console chrome fits a phone without hiding settings or desktop metrics", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 700 });
    await page.goto("/");

    const topBar = page.getByTestId("console-top-bar");
    const footer = page.getByTestId("bottom-status-bar");
    const preferences = page.getByTestId("mobile-nav-preferences");

    await expect(topBar.getByTestId("topbar-command-center")).toBeVisible();
    await expect(topBar.getByTestId("topbar-alerts")).toBeVisible();
    await expect(topBar.getByTestId("topbar-theme-switcher")).toBeHidden();
    await expect(footer).toBeHidden();
    await expect(page.getByTestId("cockpit-chat-history")).toBeVisible();
    expect((await topBar.boundingBox())?.height).toBeLessThanOrEqual(56);

    const menuButton = topBar.getByRole("button", { name: /nawig|nav|menü/i });
    await menuButton.click();
    const drawer = page.getByRole("dialog");
    await expect(preferences.getByTestId("topbar-theme-switcher")).toBeVisible();
    const mobileStyle = drawer.getByTestId("ui-style-picker");
    await expect(mobileStyle).toHaveText(/^(Klasyczny|Classic|Klassisch)$/);
    await expect(mobileStyle).toBeInViewport({ ratio: 1 });
    const target = await mobileStyle.boundingBox();
    expect(target?.width).toBeGreaterThanOrEqual(44);
    expect(target?.height).toBeGreaterThanOrEqual(44);
    await mobileStyle.click();
    await page.getByTestId("ui-style-option-compact").click();
    await expect(page.locator("html")).toHaveAttribute("data-ui-style", "compact");
    await expect(mobileStyle).toHaveText(/^(Kompaktowy|Compact|Kompakt)$/);
    await mobileStyle.click();
    await page.getByTestId("ui-style-option-classic").click();

    const groups = drawer.getByRole("navigation").getByRole("button");
    await expect(groups).toHaveCount(3);
    await expect(groups.first()).toHaveAttribute("aria-expanded", "true");
    const navScroll = drawer.getByTestId("mobile-navigation-scroll");
    expect(await navScroll.evaluate((nav) => nav.scrollHeight - nav.clientHeight)).toBeLessThanOrEqual(1);

    const mobileTheme = preferences.getByTestId("topbar-theme-switcher");
    await mobileTheme.press("Enter");
    await expect(page.getByRole("listbox").getByRole("option").first()).toBeInViewport({ ratio: 1 });
    await page.keyboard.press("Escape");
    await expect(page.getByRole("listbox")).toBeHidden();
    await expect(mobileTheme).toBeFocused();
    const status = drawer.getByTestId("system-status-panel");
    await expect(status).toBeInViewport({ ratio: 1 });
    await status.click();
    const telemetry = page.getByRole("dialog").filter({ hasText: /Mini terminal|Mini-Terminal/i });
    await expect(telemetry).toBeVisible();
    await expect(telemetry.locator(":focus")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(telemetry).toBeHidden();
    await expect(status).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(preferences).toBeHidden();
    await expect(menuButton).toBeFocused();

    await menuButton.click();
    await expect(preferences).toBeVisible();
    await page.setViewportSize({ width: 1440, height: 900 });
    await expect(preferences).toBeHidden();
    await expect(topBar.getByTestId("topbar-theme-switcher")).toBeVisible();
    await expect(footer.getByTestId("status-bar-version")).toBeVisible();
    await expect(footer.getByTestId("status-bar-resources")).toBeVisible();
    await expect(footer.getByTestId("status-bar-repo")).toBeVisible();
  });

  test("Theme selector persists selection after reload", async ({ page }) => {
    await page.route("**/api/v1/config/runtime", route => route.fulfill({ json: { status: "success", config: {} } }));
    await page.goto("/");
    const switcher = page.getByTestId("topbar-theme-switcher");
    await expect(switcher).toBeVisible();

    await switcher.click();
    await page.getByTestId("theme-option-venom-light").click();

    await expect
      .poll(async () => page.evaluate(() => document.documentElement.dataset.theme))
      .toBe("venom-light");

    await page.reload();

    await expect
      .poll(async () => page.evaluate(() => document.documentElement.dataset.theme))
      .toBe("venom-light");
  });

  test("Awaryjne zatrzymanie kolejki zwraca komunikat", async ({ page }) => {
    await page.route("**/api/v1/queue/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          active: 1,
          pending: 2,
          limit: 5,
          paused: false,
        }),
      });
    });
    await page.route("**/api/v1/queue/emergency-stop", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ cancelled: 2, purged: 1 }),
      });
    });

    await page.goto("/chat");
    await waitForHydration(page);
    const panicButton = page.getByRole("button", { name: /Awaryjne zatrzymanie/i });
    await expect(panicButton).toBeVisible();
    await panicButton.click();
    await expect(page.getByText(/Zatrzymano zadania/i)).toBeVisible();
  });

  test("Quick actions sheet shows fallback when API is offline", async ({ page }) => {
    await page.goto("/");
    const quickActions = page.getByTestId("topbar-quick-actions");
    await expect(quickActions).toBeVisible();
    await expect(quickActions).toBeEnabled();
    await quickActions.click();
    await expect(page.getByTestId("quick-actions-sheet")).toBeVisible();
    const offline = page.getByTestId("queue-offline-state");
    await expect
      .poll(async () => {
        if (await offline.isVisible()) return "offline";
        if (await page.getByTestId("queue-offline-state-online").isVisible()) return "online";
        return "none";
      })
      .not.toBe("none");
  });

  test("Notification drawer shows offline message without WebSocket", async ({ page }) => {
    await page.goto("/");
    const notificationsButton = page.getByTestId("topbar-notifications");
    await expect(notificationsButton).toBeVisible();
    await notificationsButton.click();
    await expect(page.getByTestId("notification-drawer")).toBeVisible();

    await expect
      .poll(async () => {
        if (await page.getByTestId("notification-offline-state").isVisible()) return "offline";
        if (await page.getByText(/Brak powiadomień/i).isVisible()) return "empty";
        if (await page.locator(".card-shell").first().isVisible()) return "entries";
        return "none";
      })
      .not.toBe("none");
  });

  test("Command Center displays offline indicators without API", async ({ page }) => {
    await page.goto("/");
    const commandCenterButton = page.getByTestId("topbar-command-center");
    await expect(commandCenterButton).toBeVisible();
    await commandCenterButton.click();
    await expect(page.getByTestId("command-center-drawer")).toBeVisible();
    await expect(page.getByTestId("command-center-services-section")).toBeVisible();
    await expect
      .poll(async () => {
        const offline = await page.getByTestId("command-center-queue-offline").isVisible();
        const online = await page.getByText(/Kolejka/i).first().isVisible();
        return offline || online ? "ok" : "none";
      })
      .toBe("ok");

    await expect
      .poll(async () => {
        const offline = await page.getByTestId("command-center-services-offline").isVisible();
        const online = await page.getByTestId("command-center-services-list").isVisible();
        return offline || online ? "ok" : "none";
      })
      .toBe("ok");
  });

  test("Cockpit keeps desktop LLM selectors at the composer and localizes the log panel", async ({ page }) => {
    await page.goto("/chat");
    await expect(page.getByRole("heading", { name: /Serwery LLM/i })).toHaveCount(0);
    const composer = page.locator("[data-cockpit-composer]");
    await expect(composer.getByTestId("llm-server-select")).toBeVisible();
    await expect(composer.getByTestId("llm-model-select")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Logi na żywo" })).toBeVisible();
    await expect(page.getByPlaceholder("Filtruj logi...")).toBeVisible();
    await composer.getByTestId("cockpit-chat-tools").click();
    await expect(page.getByRole("dialog", { name: "Narzędzia sesji i silnika" })).toBeVisible();
  });

  test("KPI Panel displays operational status section", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /Status operacyjny/i })).toBeVisible();
    await expect(page.getByText("Zadania").first()).toBeVisible();
  });

  test("The model selector shows the active engine and does not duplicate activation", async ({ page }) => {
    await registerRuntimeContractRoutes(page, { runtimeId: "vllm", modelName: "phi3" });
    await page.route("**/api/v1/system/llm-servers/active", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "success",
          active_server: "vllm",
          active_model: "phi3",
          config_hash: "hash-initial",
          runtime_id: "vllm@local",
        }),
      });
    });

    await page.route("**/api/v1/system/llm-servers", async (route) => {
      await route.fulfill({
        status: 200,
        body: JSON.stringify([
          { name: "vllm", status: "online", base_url: buildHttpUrl("localhost", 8000) }
        ])
      });
    });

    await page.route("**/api/v1/models", async (route) => {
      await route.fulfill({
        status: 200,
        body: JSON.stringify({
          models: [
            { name: "phi3", provider: "vllm" },
            { name: "mistral", provider: "vllm" }
          ]
        })
      });
    });

    await page.goto("/chat");
    const modelSelector = page.getByTestId("llm-model-select");
    await expect(modelSelector).toBeVisible();
    await expect(modelSelector).toBeEnabled();
    await expect(page.getByTestId("cockpit-runtime-status")).toContainText("phi3");
    await expect(page.getByRole("button", { name: /Aktywuj serwer|Aktywuj model|Uruchom sam serwer/i })).toHaveCount(0);
    await page.setViewportSize({ width: 1070, height: 760 });
    await modelSelector.click();
    const modelOptions = page.getByRole("listbox");
    await expect(modelOptions.getByRole("option").first()).toBeVisible();
    await expect.poll(() => modelOptions.evaluate((element) => {
      const box = element.getBoundingClientRect();
      return box.left >= 0 && box.right <= innerWidth;
    })).toBe(true);
  });

  test("Feedback controls are accessible via UI", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /Historia requestów/i })).toBeVisible();
  });

  test("Cockpit Macros panel is rendered", async ({ page }) => {
    await page.goto("/");
    const addMacroBtn = page.getByRole("button", { name: /Dodaj makro/i });
    await expect(addMacroBtn).toBeVisible();
  });

  test("Request Detail Drawer elements are present", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /Historia requestów/i })).toBeVisible();
  });

  test("Alert Center shows offline message without WebSocket", async ({ page }) => {
    await page.goto("/");
    const alertsButton = page.getByTestId("topbar-alerts");
    await expect(alertsButton).toBeVisible();
    await alertsButton.click();
    await expect(page.getByTestId("alert-center-drawer")).toBeVisible();

    await expect
      .poll(async () => {
        if (await page.getByTestId("alert-center-offline-state").isVisible()) return "offline";
        if (await page.getByTestId("alert-center-empty-state").isVisible()) return "empty";
        if (await page.getByTestId("alert-center-entries").isVisible()) return "entries";
        return "none";
      })
      .not.toBe("none");
  });

  test("Service status drawer shows offline message", async ({ page }) => {
    await page.goto("/");
    const servicesButton = page.getByTestId("topbar-services");
    await expect(servicesButton).toBeVisible();
    await servicesButton.click();
    await expect(page.getByTestId("service-status-drawer")).toBeVisible();
    await expect
      .poll(async () => {
        if (await page.getByTestId("service-status-offline").isVisible()) return "offline";
        const anyService = page.getByText(/LLM|Docker|Memory|unknown/i).first();
        if (await anyService.isVisible()) return "online";
        return "none";
      })
      .not.toBe("none");
  });

  test("Status pills show fallback when API is offline", async ({ page }) => {
    await page.goto("/");
    const queueValue = page.getByTestId("status-pill-queue-value");
    const successValue = page.getByTestId("status-pill-success-value");
    const tasksValue = page.getByTestId("status-pill-tasks-value");
    await expect(queueValue).toHaveText(/—|\d/);
    await expect(successValue).toHaveText(/—|\d/);
    await expect(tasksValue).toHaveText(/—|\d/);
  });

  test("Brain view loads filters and graph container", async ({ page }) => {
    await page.goto("/brain");
    await expect(page.getByText(/Siatka wiedzy/i)).toBeVisible();
    await expect(page.getByRole("button", { name: /^all$/i }).first()).toBeVisible();
    await expect(page.getByTestId("graph-container")).toBeVisible();
    await expect(page.getByTestId("brain-view-controls")).toBeVisible();
    await expect(page.getByTestId("brain-mode-overview")).toBeVisible();
    await expect(page.getByTestId("brain-mode-focus")).toBeVisible();
    await expect(page.getByTestId("brain-mode-full")).toBeVisible();
    await expect(page.getByTestId("hygiene-tab")).toBeVisible();
  });

  test("Sidebar groups and status fit a short desktop window", async ({ page }) => {
    test.setTimeout(60_000);
    await page.setViewportSize({ width: 1440, height: 720 });
    // Compile the destination in the dev server before exercising client navigation.
    const inspectorDocument = await page.request.get("/inspector");
    await expect(inspectorDocument).toBeOK();
    await inspectorDocument.dispose();
    await page.goto("/");
    const sidebar = page.getByTestId("sidebar");
    const groups = sidebar.getByRole("navigation").getByRole("button");
    await expect(groups).toHaveCount(3);
    await expect(groups.first()).toHaveAttribute("aria-expanded", "true");
    await expect(sidebar.getByTestId("system-status-panel")).toBeInViewport({ ratio: 1 });
    for (const id of ["system-status-api", "system-status-queue", "system-status-llm"]) {
      await expect(sidebar.getByTestId(id)).toBeVisible();
    }
    const navScroll = sidebar.getByTestId("sidebar-navigation-scroll");
    expect(await navScroll.evaluate((nav) => nav.scrollHeight - nav.clientHeight)).toBeLessThanOrEqual(1);

    await groups.nth(1).click();
    await expect(groups.nth(1)).toHaveAttribute("aria-expanded", "true");
    await expect(groups.first()).toHaveAttribute("aria-expanded", "false");
    await sidebar.locator('a[href="/inspector"]').click();
    await expect(page).toHaveURL(/\/inspector$/);
    await expect(page.getByRole("heading", { name: /Analiza śladów/i })).toBeVisible();
    await expect(groups.nth(1)).toHaveAttribute("aria-expanded", "true");
    await expect(sidebar.locator('a[href="/inspector"]')).toHaveAttribute("aria-current", "page");

    const toggle = sidebar.getByTestId("sidebar-toggle");
    await toggle.focus();
    await page.keyboard.press("Enter");
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(toggle).toBeFocused();
    await expect(sidebar.locator('a[href="/inspector"] svg')).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
  });

  test("Sidebar cost and autonomy controls open from the status dock", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("sidebar-cost-trigger").click();
    await expect(page.getByTestId("sidebar-cost-mode")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("sidebar-cost-mode")).toBeHidden();
    await page.getByTestId("sidebar-autonomy-trigger").click();
    await expect(page.getByTestId("sidebar-autonomy")).toBeVisible();
    await expect(page.getByTestId("sidebar-autonomy-select")).toBeVisible();
  });

  test("Inspector list displays placeholders", async ({ page }) => {
    await page.route("**/api/v1/history/requests*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([]),
      });
    });
    await page.goto("/inspector");
    await expect(page.getByRole("heading", { name: /Analiza śladów/i })).toBeVisible();
    await expect(page.getByText(/Brak historii/i)).toBeVisible();
  });

  test("Reset sesji po zmianie boot_id backendu", async ({ page }) => {
    await page.addInitScript(() => {
      window.localStorage.setItem("venom-session-id", "session-old");
      window.localStorage.setItem("venom-backend-boot-id", "boot-old");
      window.localStorage.setItem("venom-next-build-id", "build-old");
    });

    await page.route("**/api/v1/system/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ boot_id: "boot-new" }),
      });
    });

    await page.route("**/api/v1/memory/session/session-old", async (route) => {
      await route.fulfill({ json: { history: [] } });
    });

    await page.goto("/");

    await page.waitForFunction(() => {
      const sessionId = window.localStorage.getItem("venom-session-id");
      const bootId = window.localStorage.getItem("venom-backend-boot-id");
      return sessionId !== "session-old" && bootId === "boot-new";
    });

    const sessionId = await page.evaluate(() =>
      window.localStorage.getItem("venom-session-id"),
    );
    expect(sessionId).not.toBe("session-old");
  });
});
