import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";

import { ChatComposer, type ChatMode } from "../components/cockpit/cockpit-chat-thread";
import { LanguageProvider } from "../lib/i18n";

const originalFetch = globalThis.fetch;
const LANGUAGE_STORAGE_KEY = "venom-language";

type CatalogState = {
  activeAdapterId: string | null;
  catalogActiveAdapterId?: string | null;
  rejectDeactivation?: boolean;
};

function TestHarness(params: {
  onSend: (payload: string) => Promise<boolean>;
  onActivateModelCall?: (value: string) => void;
  waitForActivation?: () => Promise<boolean>;
}) {
  const [selectedLlmServer, setSelectedLlmServer] = useState("vllm");
  const [selectedLlmModel, setSelectedLlmModel] = useState("phi3-mini");
  const [chatMode, setChatMode] = useState<ChatMode>("normal");
  const [labMode, setLabMode] = useState(false);

  const llmServerOptions = [
    { value: "vllm", label: "VLLM" },
    { value: "ollama", label: "OLLAMA" },
  ];
  const llmModelOptions =
    selectedLlmServer === "ollama"
      ? [
        { value: "gemma3:latest", label: "gemma3:latest" },
        { value: "qwen3:4b", label: "qwen3:4b" },
      ]
      : [{ value: "phi3-mini", label: "phi3-mini" }];

  return (
    <LanguageProvider>
      <ChatComposer
        onSend={params.onSend}
        sending={false}
        chatMode={chatMode}
        setChatMode={setChatMode}
        labMode={labMode}
        setLabMode={setLabMode}
        selectedLlmServer={selectedLlmServer}
        llmServerOptions={llmServerOptions}
        setSelectedLlmServer={setSelectedLlmServer}
        selectedLlmModel={selectedLlmModel}
        llmModelOptions={llmModelOptions}
        llmModelMetadata={{
          "gemma3:latest": { canonical_model_id: "gemma-3-4b-it" },
          "phi3-mini": { canonical_model_id: "unsloth/phi-3-mini-4k-instruct" },
        }}
        setSelectedLlmModel={setSelectedLlmModel}
        onActivateModel={async (value) => {
          params.onActivateModelCall?.(value);
          if (params.waitForActivation && !(await params.waitForActivation())) return false;
          setSelectedLlmModel(value);
          return true;
        }}
        hasModels
        onOpenTuning={() => {}}
        mobilePresets={[{ id: "example", category: "Przykład", prompt: "Napisz krótkie podsumowanie" }]}
        tuningLabel="Tune"
        adapterDeploySupported
      />
    </LanguageProvider>
  );
}

async function flushEffects() {
  await act(async () => {
    await Promise.resolve();
  });
  await act(async () => {
    await Promise.resolve();
  });
}

function installFetchMock(state: CatalogState) {
  let activationCount = 0;
  let deactivationCount = 0;
  let deactivationUsedExplicitNoDeploy = false;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);

    if (url.includes("/api/v1/system/llm-runtime/options")) {
      const adapterList = [
        {
          adapter_id: "adapter-gemma",
          adapter_path: "/tmp/adapter-gemma",
          base_model: "gemma-3-4b-it",
          canonical_base_model_id: "gemma-3-4b-it",
          is_active:
            (state.catalogActiveAdapterId ?? state.activeAdapterId) === "adapter-gemma",
          compatible_runtimes: ["ollama"],
        },
      ];
      return new Response(
        JSON.stringify({
          active: {
            runtime_id: "ollama",
            active_model: "gemma3:latest",
          },
          runtimes: [
            {
              runtime_id: "vllm",
              source_type: "local-runtime",
              configured: true,
              available: true,
              status: "running",
              active: false,
              supports_adapter_runtime_apply: true,
            },
            {
              runtime_id: "ollama",
              source_type: "local-runtime",
              configured: true,
              available: true,
              status: "running",
              active: true,
              supports_adapter_runtime_apply: true,
            },
          ],
          model_catalog: {
            chat_models: [
              {
                id: "phi3-mini",
                name: "phi3-mini",
                provider: "vllm",
                runtime_id: "vllm",
                source_type: "local-runtime",
                active: false,
                canonical_model_id: "unsloth/phi-3-mini-4k-instruct",
              },
              {
                id: "gemma3:latest",
                name: "gemma3:latest",
                provider: "ollama",
                runtime_id: "ollama",
                source_type: "local-runtime",
                active: true,
                canonical_model_id: "gemma-3-4b-it",
              },
            ],
          },
          adapter_catalog: {
            all_adapters: adapterList,
            by_runtime: {
              vllm: [],
              ollama: adapterList,
            },
            by_runtime_model: {
              vllm: {
                "unsloth/phi-3-mini-4k-instruct": [],
              },
              ollama: {
                "gemma-3-4b-it": adapterList,
              },
            },
          },
          selector_flow: ["server", "model", "adapter"],
        }),
        { status: 200 },
      );
    }

    if (url.includes("/api/v1/models/adapters/audit")) {
      const search = new URL(url, window.location.origin).searchParams;
      const runtimeId = search.get("runtime_id");
      const modelId = search.get("model_id");
      const adapters =
        runtimeId === "ollama" && modelId === "gemma3:latest"
          ? [
              {
                adapter_id: "adapter-gemma",
                adapter_path: "/tmp/adapter-gemma",
                base_model: "gemma-3-4b-it",
                canonical_base_model: "gemma-3-4b-it",
                trusted_metadata: true,
                category: "compatible",
                reason_code: null,
                message: "Adapter metadata is consistent",
                is_active: state.activeAdapterId === "adapter-gemma",
                sources: [],
                manual_repair_hint: null,
              },
            ]
          : [];
      return new Response(
        JSON.stringify({
          count: adapters.length,
          adapters,
          summary: {
            compatible: adapters.length,
            blocked_unknown_base: 0,
            blocked_mismatch: 0,
          },
          runtime_id: runtimeId,
          model_id: modelId,
        }),
        { status: 200 },
      );
    }

    if (url.includes("/api/v1/models/adapters/activate")) {
      assert.equal(init?.method, "POST");
      const payload = JSON.parse(String(init?.body || "{}")) as Record<string, string>;
      assert.equal(payload.runtime_id, "ollama");
      assert.equal(payload.model_id, "gemma-3-4b-it");
      assert.equal(payload.adapter_id, "adapter-gemma");
      state.activeAdapterId = "adapter-gemma";
      activationCount += 1;
      return new Response(
        JSON.stringify({
          success: true,
          message: "Adapter activated",
        }),
        { status: 200 },
      );
    }

    if (url.includes("/api/v1/models/adapters/deactivate")) {
      deactivationCount += 1;
      if (state.rejectDeactivation) {
        return Response.json({ detail: "Adapter is busy" }, { status: 409 });
      }
      state.activeAdapterId = null;
      const search = new URL(url, window.location.origin).searchParams;
      deactivationUsedExplicitNoDeploy =
        deactivationUsedExplicitNoDeploy ||
        search.get("deploy_to_chat_runtime") === "false";
      return new Response(
        JSON.stringify({
          success: true,
          message: "Adapter deactivated",
        }),
        { status: 200 },
      );
    }

    throw new Error(`Unexpected fetch URL: ${url}`);
  }) as typeof fetch;
  return {
    getActivationCount: () => activationCount,
    getDeactivationCount: () => deactivationCount,
    usedExplicitNoDeploy: () => deactivationUsedExplicitNoDeploy,
  };
}

afterEach(() => {
  cleanup();
  globalThis.fetch = originalFetch;
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("ChatComposer adapter flow", () => {
  it("activates adapter for selected server and model before sending prompt", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    const sendCalls: string[] = [];
    const state: CatalogState = {
      activeAdapterId: null,
    };
    const fetchControl = installFetchMock(state);

    render(
      <TestHarness
        onSend={async (payload) => {
          sendCalls.push(payload);
          return true;
        }}
      />,
    );
    await flushEffects();

    fireEvent.click(screen.getByTestId("llm-server-select"));
    fireEvent.click(screen.getByText("OLLAMA"));
    await flushEffects();

    fireEvent.click(screen.getByTestId("llm-model-select"));
    fireEvent.click(screen.getByText("gemma3:latest"));
    await flushEffects();

    fireEvent.click(screen.getByTestId("chat-adapter-select"));
    const adapterOption = document.querySelector(
      '[data-value="adapter-gemma"]',
    ) as HTMLButtonElement | null;
    assert.ok(adapterOption);
    fireEvent.click(adapterOption);
    await flushEffects();

    assert.equal(fetchControl.getActivationCount(), 1);
    assert.ok(screen.getByText("Adapter metadata is consistent"));
    assert.match(
      String(screen.getByTestId("chat-adapter-select").textContent || ""),
      /adapter-gemma/i,
    );

    fireEvent.change(screen.getByTestId("cockpit-prompt-input"), {
      target: { value: "co to jest Venom" },
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId("cockpit-send-button"));
    });

    assert.deepEqual(sendCalls, ["co to jest Venom"]);
  });

  it("switches to base profile with explicit no-adapter deploy path", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    const activatedModels: string[] = [];
    const state: CatalogState = {
      activeAdapterId: null,
    };
    const fetchControl = installFetchMock(state);

    render(
      <TestHarness
        onSend={async () => true}
        onActivateModelCall={(value) => activatedModels.push(value)}
      />,
    );
    await flushEffects();

    fireEvent.click(screen.getByTestId("llm-server-select"));
    fireEvent.click(screen.getByText("OLLAMA"));
    await flushEffects();

    fireEvent.click(screen.getByTestId("llm-model-select"));
    fireEvent.click(screen.getByText("gemma3:latest"));
    await flushEffects();

    fireEvent.click(screen.getByTestId("chat-adapter-select"));
    const adapterOption = document.querySelector(
      '[data-value="adapter-gemma"]',
    ) as HTMLButtonElement | null;
    assert.ok(adapterOption);
    fireEvent.click(adapterOption);
    await flushEffects();

    fireEvent.click(screen.getByTestId("chat-adapter-select"));
    const baseOption = document.querySelector(
      '[data-value="__base_model__"]',
    ) as HTMLButtonElement | null;
    assert.ok(baseOption);
    fireEvent.click(baseOption);
    await flushEffects();

    assert.equal(fetchControl.getDeactivationCount(), 1);
    assert.equal(fetchControl.usedExplicitNoDeploy(), true);
    assert.ok(activatedModels.includes("gemma3:latest"));
  });

  it("defaults selector to base model when runtime audit has no active adapter", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    const state: CatalogState = {
      activeAdapterId: null,
      catalogActiveAdapterId: "adapter-gemma",
    };
    installFetchMock(state);

    render(<TestHarness onSend={async () => true} />);
    await flushEffects();

    fireEvent.click(screen.getByTestId("llm-server-select"));
    fireEvent.click(screen.getByText("OLLAMA"));
    await flushEffects();

    fireEvent.click(screen.getByTestId("llm-model-select"));
    fireEvent.click(screen.getByText("gemma3:latest"));
    await flushEffects();

    assert.match(
      String(screen.getByTestId("chat-adapter-select").textContent || ""),
      /base model/i,
    );
  });
});


it("a delayed ACK in the existing composer preserves a newer unsent draft", async () => {
  installFetchMock({ activeAdapterId: null });
  let release!: (value: boolean) => void;
  const sent: string[] = [];
  render(<TestHarness onSend={text => { sent.push(text); return new Promise<boolean>(resolve => { release = resolve; }); }} />);
  await flushEffects();
  const input = screen.getByTestId("cockpit-prompt-input") as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: "snapshot A" } });
  fireEvent.click(screen.getByTestId("cockpit-send-button"));
  assert.deepEqual(sent, ["snapshot A"]);
  fireEvent.change(input, { target: { value: "new unsent B" } });
  await act(async () => { release(true); });
  assert.equal(input.value, "new unsent B");
});

it("keeps the message draft while changing mode or dismissing the mobile prompt options", async () => {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "pl");
  installFetchMock({ activeAdapterId: null });
  render(<TestHarness onSend={async () => true} />);
  await flushEffects();

  const input = screen.getByTestId("cockpit-prompt-input") as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: "Mój szkic" } });
  const trigger = screen.getByRole("button", { name: "Opcje promptu" });
  fireEvent.click(trigger);
  const dialog = within(screen.getByRole("dialog", { name: "Opcje promptu" }));
  const mode = dialog.getByLabelText<HTMLSelectElement>("Tryb");
  assert.equal(mode.value, "normal");
  assert.ok(dialog.getByLabelText("Model"));
  assert.equal(dialog.getByText("Zaawansowane").closest("details")?.open, false);
  fireEvent.change(mode, { target: { value: "direct" } });
  assert.equal(mode.value, "direct");

  fireEvent.click(dialog.getByRole("button", { name: "Zamknij" }));
  assert.equal(input.value, "Mój szkic");
  assert.equal(screen.queryByRole("dialog"), null);
  fireEvent.click(trigger);
  fireEvent.click(screen.getByRole("button", { name: "Przykład" }));
  assert.equal(input.value, "Napisz krótkie podsumowanie");
  assert.equal(screen.queryByRole("dialog"), null);
});

it("keeps runtime switching and chat sends mutually exclusive until activation completes", async () => {
  installFetchMock({ activeAdapterId: null });
  const activationCalls: string[] = [];
  const sendCalls: string[] = [];
  let finishActivation!: (ok: boolean) => void;
  render(
    <TestHarness
      onSend={async (text) => { sendCalls.push(text); return true; }}
      onActivateModelCall={(value) => activationCalls.push(value)}
      waitForActivation={() => new Promise((resolve) => { finishActivation = resolve; })}
    />,
  );
  await flushEffects();

  fireEvent.click(screen.getByTestId("llm-server-select"));
  fireEvent.click(screen.getByText("OLLAMA"));
  fireEvent.click(screen.getByTestId("llm-model-select"));
  fireEvent.click(screen.getByText("gemma3:latest"));

  const input = screen.getByTestId("cockpit-prompt-input") as HTMLTextAreaElement;
  const send = screen.getByTestId("cockpit-send-button") as HTMLButtonElement;
  fireEvent.change(input, { target: { value: "zachowaj wersję roboczą" } });
  assert.equal(send.disabled, true);
  assert.equal((screen.getByTestId("llm-server-select") as HTMLButtonElement).disabled, true);
  assert.equal((screen.getByTestId("llm-model-select") as HTMLButtonElement).disabled, true);
  await act(async () => { fireEvent.keyDown(input, { key: "Enter" }); });
  assert.deepEqual(sendCalls, []);
  assert.deepEqual(activationCalls, ["gemma3:latest"]);

  await act(async () => { finishActivation(true); });
  assert.equal(send.disabled, false);
  assert.equal(input.value, "zachowaj wersję roboczą");
  await act(async () => { fireEvent.click(send); });
  assert.deepEqual(sendCalls, ["zachowaj wersję roboczą"]);
});

for (const rejectDeactivation of [false, true]) {
  const name = rejectDeactivation
    ? "keeps the previous model when adapter removal is rejected"
    : "removes the adapter and activates the new model without reactivating the previous model";
  it(name, async () => {
    const activated: string[] = [];
    const fixture = installFetchMock({ activeAdapterId: null, rejectDeactivation });
    render(<TestHarness onSend={async () => true} onActivateModelCall={(value) => activated.push(value)} />);
    await flushEffects();

    fireEvent.click(screen.getByTestId("llm-server-select"));
    fireEvent.click(screen.getByText("OLLAMA"));
    fireEvent.click(screen.getByTestId("llm-model-select"));
    fireEvent.click(screen.getByText("gemma3:latest"));
    await flushEffects();

    fireEvent.click(screen.getByTestId("chat-adapter-select"));
    fireEvent.click(screen.getByRole("option", { name: /adapter-gemma/i }));
    await flushEffects();

    fireEvent.click(screen.getByTestId("llm-model-select"));
    fireEvent.click(screen.getByText("qwen3:4b"));
    await flushEffects();

    assert.equal(fixture.getDeactivationCount(), 1);
    assert.deepEqual(activated, rejectDeactivation ? ["gemma3:latest"] : ["gemma3:latest", "qwen3:4b"]);
    assert.match(screen.getByTestId("llm-model-select").textContent || "", rejectDeactivation ? /gemma3:latest/ : /qwen3:4b/);
  });
}
