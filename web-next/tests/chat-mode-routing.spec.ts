import { expect, test, type Page } from "@playwright/test";
import { ensureChatRuntimeReadyOrSkip } from "./utils/chat-runtime-readiness";

const emptyJson = JSON.stringify([]);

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
                canonical_model_id: "gemma-2-2b-it",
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
            canonical_model_id: "gemma-2-2b-it",
          }],
          chat_models: [{
            id: modelName,
            name: modelName,
            provider: runtimeId.toLowerCase(),
            runtime_id: runtimeId,
            source_type: "local-runtime",
            active: true,
            chat_compatible: true,
            canonical_model_id: "gemma-2-2b-it",
          }],
          runtime_servable_models: [{
            id: modelName,
            name: modelName,
            provider: runtimeId.toLowerCase(),
            runtime_id: runtimeId,
            source_type: "local-runtime",
            active: true,
            chat_compatible: true,
            canonical_model_id: "gemma-2-2b-it",
          }],
        },
      }),
    });
  });
  await page.route("**/api/v1/system/llm-servers/active**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: "success",
        active_server: runtimeId,
        active_model: modelName,
        active_endpoint: "http://127.0.0.1:11434/v1",
        config_hash: "test-hash",
        runtime_id: runtimeId,
        source_type: "local-runtime",
      }),
    });
  });
}

async function selectChatMode(page: Page, label: "Direct" | "Normal" | "Complex") {
  const trigger = page.getByTestId("chat-mode-select");
  await expect(trigger).toBeEnabled();
  await trigger.click();
  await page.getByTestId(`chat-mode-option-${label.toLowerCase()}`).click({ timeout: 10000 });
  await expect(trigger).toContainText(new RegExp(label, "i"));
}

async function waitForSessionReady(page: Page) {
  await page.waitForFunction(
    () => Boolean(window.localStorage.getItem("venom-session-id")),
    undefined,
    { timeout: 5000 },
  );
}

async function waitForHydration(page: Page) {
  await page.waitForFunction(
    () => document.documentElement.dataset.hydrated === "true",
    undefined,
    { timeout: 10000 },
  );
}

async function waitForCockpitReady(page: Page) {
  await page.getByTestId("cockpit-send-button").waitFor({ state: "visible", timeout: 10000 });
}

type EventSourcePayload = {
  event: string;
  data: Record<string, unknown>;
  waitFor?: string;
};

async function installMockTaskEventSource(
  page: Page,
  payloads: EventSourcePayload[],
  openDelayMs: number,
  stepDelayMs: number,
) {
  await page.addInitScript(
    ({ payloads, openDelayMs, stepDelayMs }) => {
      class MockEventSource {
        url: string;
        onopen: ((event: Event) => void) | null = null;
        onerror: ((event: Event) => void) | null = null;
        private listeners: Record<string, Array<(event: MessageEvent) => void>> = {};
        private emittedEvents: Record<string, MessageEvent[]> = {};

        constructor(url: string) {
          this.url = url;
          if (url !== `/api/v1/tasks/${payloads[0].data.task_id}/stream`) return;
          setTimeout(() => {
            this.onopen?.(new Event("open"));
            this.schedulePayloads(payloads, stepDelayMs);
          }, openDelayMs);
        }

        private emitPayload(payload: EventSourcePayload) {
          const event = new MessageEvent(payload.event, { data: JSON.stringify(payload.data) });
          this.emittedEvents[payload.event] = [...(this.emittedEvents[payload.event] ?? []), event].slice(-10);
          for (const handler of this.listeners[payload.event] || []) {
            handler(event);
          }
        }

        private schedulePayload(payload: EventSourcePayload, delayMs: number) {
          if (payload.waitFor) {
            window.addEventListener(payload.waitFor, () => this.emitPayload(payload), { once: true });
            return;
          }
          setTimeout(() => this.emitPayload(payload), delayMs);
        }

        private schedulePayloads(payloads: EventSourcePayload[], delayStepMs: number) {
          for (let index = 0; index < payloads.length; index += 1) {
            this.schedulePayload(payloads[index], delayStepMs * (index + 1));
          }
        }

        addEventListener(event: string, handler: (event: MessageEvent) => void) {
          this.listeners[event] = this.listeners[event] || [];
          this.listeners[event].push(handler);
          for (const emittedEvent of this.emittedEvents[event] || []) {
            setTimeout(() => handler(emittedEvent), 0);
          }
        }

        close() {
          this.listeners = {};
        }
      }

      // @ts-expect-error - mock EventSource in test runtime
      window.EventSource = MockEventSource;
    },
    { payloads, openDelayMs, stepDelayMs },
  );
}

test.describe("Chat mode routing", () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => {
      const bootId = "boot-test";
      const sessionId = "session-test";
      window.localStorage.setItem("venom-language", "pl");
      window.localStorage.setItem("venom-session-id", sessionId);
      window.localStorage.setItem("venom-backend-boot-id", bootId);
      window.localStorage.setItem("venom-next-build-id", "test-build");
    });
    await page.route("**/api/v1/history/requests?limit=6", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: emptyJson,
      });
    });
    await page.route("**/api/v1/system/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ boot_id: "boot-test" }),
      });
    });
    await page.route("**/api/v1/system/services", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ services: [] }),
      });
    });
    await page.route("**/api/v1/metrics/tokens", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({}),
      });
    });
    await page.route("**/api/v1/queue/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ active: 0, queued: 0 }),
      });
    });
    await page.route("**/api/v1/learning/logs", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: emptyJson,
      });
    });
    await page.route("**/api/v1/feedback/logs", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: emptyJson,
      });
    });
    await page.route("**/api/v1/hidden-prompts/active**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: emptyJson,
      });
    });
    await page.route("**/api/v1/hidden-prompts**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: emptyJson,
      });
    });
    await page.route("**/api/v1/git/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ status: "clean" }),
      });
    });
    await page.route("**/api/v1/models/active", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({}),
      });
    });
    await page.route("**/api/v1/models", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ providers: {} }),
      });
    });
    await registerRuntimeContractRoutes(page);
  });

  test("Pusta wiadomość nie wysyła zadania ani generacji", async ({ page }) => {
    const writes: string[] = [];
    await page.route("**/api/v1/tasks", async (route) => {
      if (route.request().method() === "POST") writes.push("tasks");
      await route.fulfill({ status: 200, contentType: "application/json", body: emptyJson });
    });
    await page.route("**/api/v1/llm/simple/stream", async (route) => {
      writes.push("simple-stream");
      await route.fulfill({ status: 500, body: "Unexpected generation" });
    });
    await page.goto("/", { waitUntil: "domcontentloaded" });
    await waitForHydration(page);
    await page.getByTestId("cockpit-prompt-input").fill("   ");
    await page.getByTestId("cockpit-send-button").click();
    await expect(page.getByText("Podaj treść zadania.")).toBeVisible();
    expect(writes).toEqual([]);
  });

  test("Normal mode routes through tasks without forced intent", async ({ page }) => {
    let taskBody: Record<string, unknown> | null = null;

    await installMockTaskEventSource(
      page,
      [{ event: "task_finished", data: { task_id: "task-normal", status: "COMPLETED", result: "OK" } }],
      30,
      120,
    );

    await page.route("**/api/v1/tasks", async (route) => {
      if (route.request().method() === "POST") {
        taskBody = route.request().postDataJSON() as Record<string, unknown>;
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ task_id: "task-normal" }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: emptyJson,
      });
    });

    await page.goto("/", { waitUntil: "domcontentloaded" });
    await waitForSessionReady(page);
    await waitForHydration(page);
    await waitForCockpitReady(page);
    if (!(await ensureChatRuntimeReadyOrSkip(page))) return;
    const userBubbles = page.getByTestId("conversation-bubble-user");
    const assistantBubbles = page.getByTestId("conversation-bubble-assistant");
    const initialUserCount = await userBubbles.count();
    const initialAssistantCount = await assistantBubbles.count();
    await selectChatMode(page, "Normal");
    await page.getByTestId("cockpit-prompt-input").fill("Test normal");
    const taskRequest = page.waitForRequest(
      (req) => req.url().includes("/api/v1/tasks") && req.method() === "POST",
      { timeout: 10000 },
    );
    await page.getByTestId("cockpit-send-button").click();

    await taskRequest;
    await expect.poll(() => taskBody, { timeout: 10000 }).not.toBeNull();
    expect((taskBody as Record<string, unknown> | null)?.forced_intent).toBeUndefined();

    // Verify one user question and one assistant response were added (no duplicates for this turn).
    await expect.poll(() => userBubbles.count(), { timeout: 10000 }).toBe(initialUserCount + 1);
    await expect.poll(() => assistantBubbles.count(), { timeout: 10000 }).toBe(initialAssistantCount + 1);
  });

  test("Direct mode uses simple stream and skips tasks", async ({ page }) => {
    let simpleCalls = 0;
    let taskCalls = 0;
    let simpleBody: Record<string, unknown> | null = null;

    await page.route("**/api/v1/llm/simple/stream", async (route) => {
      simpleCalls += 1;
      simpleBody = route.request().postDataJSON() as Record<string, unknown>;
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: 'event: content\ndata: {"text": "O"}\n\nevent: content\ndata: {"text": "K"}\n\nevent: done\ndata: {}\n\n',
      });
    });

    await page.route("**/api/v1/tasks", async (route) => {
      if (route.request().method() === "POST") {
        taskCalls += 1;
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ task_id: "task-direct" }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: emptyJson,
      });
    });

    await page.goto("/", { waitUntil: "domcontentloaded" });
    await waitForSessionReady(page);
    await waitForHydration(page);
    await waitForCockpitReady(page);
    if (!(await ensureChatRuntimeReadyOrSkip(page))) return;
    const userBubbles = page.getByTestId("conversation-bubble-user");
    const assistantBubbles = page.getByTestId("conversation-bubble-assistant");
    const initialUserCount = await userBubbles.count();
    const initialAssistantCount = await assistantBubbles.count();
    await selectChatMode(page, "Direct");
    await page.getByTestId("cockpit-prompt-input").fill("Test direct");
    const simpleRequest = page.waitForRequest(
      (req) =>
        req.url().includes("/api/v1/llm/simple/stream") && req.method() === "POST",
      { timeout: 10000 },
    );
    await page.getByTestId("cockpit-send-button").click();

    await simpleRequest;
    await expect.poll(() => simpleCalls, { timeout: 10000 }).toBeGreaterThan(0);
    expect(taskCalls).toBe(0);
    expect((simpleBody as Record<string, unknown> | null)?.session_id).toBeTruthy();

    // Verify one user question and one assistant response were added (no duplicates for this turn).
    await expect.poll(() => userBubbles.count(), { timeout: 10000 }).toBe(initialUserCount + 1);
    await expect.poll(() => assistantBubbles.count(), { timeout: 10000 }).toBe(initialAssistantCount + 1);
  });

  test("Streaming TTFT shows partial before final result", async ({ page }) => {
    await installMockTaskEventSource(
      page,
      [
        { event: "task_update", data: { task_id: "task-ttft", status: "PROCESSING", result: "Pierwszy fragment" } },
        {
          event: "task_finished",
          // Hold the final event until the user can see the partial response.
          waitFor: "finish-ttft",
          data: { task_id: "task-ttft", status: "COMPLETED", result: "Pierwszy fragment + reszta" },
        },
      ],
      40,
      120,
    );

    await page.route("**/api/v1/tasks", async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ task_id: "task-ttft" }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: emptyJson,
      });
    });

    await page.goto("/", { waitUntil: "domcontentloaded" });
    await waitForSessionReady(page);
    await waitForHydration(page);
    await waitForCockpitReady(page);
    if (!(await ensureChatRuntimeReadyOrSkip(page))) return;
    await selectChatMode(page, "Normal");
    await page.getByTestId("cockpit-prompt-input").fill("Test streaming");
    const send = page.getByTestId("cockpit-send-button");
    // Use the browser clock at both ends, excluding Playwright actionability and IPC.
    await send.evaluate((button) => {
      button.addEventListener("click", () => {
        performance.mark("ttft-start");
        const checkFrame = () => {
          const bubbles = document.querySelectorAll<HTMLElement>(
            '[data-testid="conversation-bubble-assistant"]',
          );
          const bubble = bubbles.item(bubbles.length - 1);
          if (bubble?.checkVisibility() && bubble.innerText.includes("Pierwszy fragment")) {
            performance.measure("ttft", "ttft-start");
            return;
          }
          requestAnimationFrame(checkFrame);
        };
        requestAnimationFrame(checkFrame);
      }, { capture: true, once: true });
    });
    await Promise.all([
      page.waitForRequest((req) => req.url().endsWith("/api/v1/tasks") && req.method() === "POST"),
      send.click(),
    ]);
    const response = page.getByTestId("conversation-bubble-assistant").last();
    await expect(response).toContainText("Pierwszy fragment", { timeout: 10000 });
    await expect(response).toBeVisible();
    const measurement = await page.waitForFunction(
      () => performance.getEntriesByName("ttft", "measure")[0]?.duration,
      undefined,
      { timeout: 10000 },
    );
    const ttftMs = await measurement.jsonValue();
    expect(ttftMs).toBeLessThan(3000);
    await page.evaluate(() => window.dispatchEvent(new Event("finish-ttft")));
    await expect(response).toContainText("Pierwszy fragment + reszta");
  });

  test("Complex mode forces COMPLEX_PLANNING intent and routes to Architect", async ({ page }) => {
    let taskBody: Record<string, unknown> | null = null;

    await installMockTaskEventSource(
      page,
      [
        {
          event: "task_update",
          data: {
            task_id: "task-complex",
            status: "PROCESSING",
            logs: ["Zadanie sklasyfikowane jako COMPLEX_PLANNING - delegacja do Architekta"],
          },
        },
        { event: "task_finished", data: { task_id: "task-complex", status: "COMPLETED", result: "OK" } },
      ],
      30,
      80,
    );

    await page.route("**/api/v1/tasks", async (route) => {
      if (route.request().method() === "POST") {
        taskBody = route.request().postDataJSON() as Record<string, unknown>;
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ task_id: "task-complex" }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: emptyJson,
      });
    });

    await page.goto("/", { waitUntil: "domcontentloaded" });
    await waitForSessionReady(page);
    await waitForHydration(page);
    await waitForCockpitReady(page);
    if (!(await ensureChatRuntimeReadyOrSkip(page))) return;
    await selectChatMode(page, "Complex");
    await page.getByTestId("cockpit-prompt-input").fill("Test complex");
    const taskRequest = page.waitForRequest(
      (req) => req.url().includes("/api/v1/tasks") && req.method() === "POST",
      { timeout: 10000 },
    );
    await page.getByTestId("cockpit-send-button").click();

    await taskRequest;
    await expect.poll(() => taskBody, { timeout: 10000 }).not.toBeNull();
    expect((taskBody as Record<string, unknown> | null)?.forced_intent).toBe("COMPLEX_PLANNING");
  });
});
