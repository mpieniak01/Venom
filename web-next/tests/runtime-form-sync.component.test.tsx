import "./component-test-setup";
import assert from "node:assert/strict";
import { test } from "node:test";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { useActiveLlmServer, useLlmRuntimeOptions, useUnifiedModelCatalog } from "../hooks/use-api";
import { useRuntimeFormSelection } from "../hooks/use-runtime-form-selection";

test("forms follow startup and confirmed cross-form changes, preserving only a current draft", () => {
  const initial = { active_server: "multi_runtime", active_model: "google/gemma-4-E2B-it" };
  const hook = renderHook(({ active }) => useRuntimeFormSelection(active), { initialProps: { active: initial } });
  try {
    assert.equal(hook.result.current.selectedModel, initial.active_model);
    act(() => hook.result.current.setSelectedModel(""));
    assert.equal(hook.result.current.selectedModel, "");
    hook.rerender({ active: { ...initial } });
    assert.equal(hook.result.current.selectedModel, "");
    act(() => hook.result.current.setSelectedServer("ollama"));
    assert.deepEqual([hook.result.current.selectedServer, hook.result.current.selectedModel], ["ollama", ""]);
    act(() => hook.result.current.setSelectedModel("gemma4:e4b"));
    hook.rerender({ active: { ...initial } });
    assert.equal(hook.result.current.selectedModel, "gemma4:e4b");
    hook.rerender({ active: { active_server: "onnx", active_model: "new-model" } });
    assert.deepEqual([hook.result.current.selectedServer, hook.result.current.selectedModel], ["onnx", "new-model"]);
    hook.rerender({ active: initial });
    assert.equal(hook.result.current.selectedModel, initial.active_model);
  } finally { cleanup(); }
});

test("one socket and one shared catalog request synchronize every subscriber after a burst", async () => {
  const originalFetch = globalThis.fetch;
  const originalSocket = globalThis.WebSocket;
  const originalNow = Date.now;
  const sameTimestamp = Date.now();
  Date.now = () => sameTimestamp;
  const originalDisable = process.env.NEXT_PUBLIC_DISABLE_WS_EVENTS;
  const sockets: TestSocket[] = [];
  class TestSocket {
    onmessage?: (event: { data: string }) => void;
    onopen?: () => void;
    onclose?: () => void;
    onerror?: () => void;
    constructor() { sockets.push(this); }
    close() {}
    publish(phase: string) {
      this.onmessage?.({ data: JSON.stringify({ type: "RUNTIME_STATE_CHANGED", data: { phase } }) });
    }
  }
  process.env.NEXT_PUBLIC_DISABLE_WS_EVENTS = "false";
  globalThis.WebSocket = TestSocket as unknown as typeof WebSocket;
  let active = { active_server: "multi_runtime", active_model: "google/gemma-4-E2B-it" };
  let activeRequests = 0;
  let catalogRequests = 0;
  let holdResponses = false;
  const releases: (() => void)[] = [];
  const originalVisibility = Object.getOwnPropertyDescriptor(document, "visibilityState");
  const respond = (response: Response) => holdResponses
    ? new Promise<Response>(resolve => releases.push(() => resolve(response)))
    : Promise.resolve(response);
  globalThis.fetch = async (input) => {
    if (String(input).endsWith("/llm-runtime/options")) {
      catalogRequests++;
      return respond(Response.json({ active, runtimes: [], model_catalog: { runtime_servable_models: [{ name: active.active_model }] } }));
    }
    activeRequests++;
    return respond(Response.json(active));
  };
  try {
    const hook = renderHook(() => {
      const current = useActiveLlmServer();
      const options = useLlmRuntimeOptions();
      const catalog = useUnifiedModelCatalog();
      const first = useRuntimeFormSelection(current.data ?? options.data?.active);
      const second = useRuntimeFormSelection(current.data ?? catalog.data?.active);
      return { first, second, catalog, current, options };
    });
    await waitFor(() => assert.equal(hook.result.current.first.selectedModel, active.active_model));
    await waitFor(() => assert.equal(hook.result.current.catalog.data?.runtime_servable_models[0]?.name, active.active_model));
    assert.deepEqual([sockets.length, activeRequests, catalogRequests], [1, 1, 1]);
    active = { active_server: "ollama", active_model: "gemma4:e4b" };
    await act(async () => {
      sockets[0].publish("switching");
      sockets[0].publish("settled");
      sockets[0].publish("settled");
    });
    await waitFor(() => assert.equal(hook.result.current.second.selectedModel, active.active_model));
    assert.equal(hook.result.current.first.selectedServer, "ollama");
    assert.deepEqual([activeRequests, catalogRequests], [2, 2]);

    holdResponses = true;
    act(() => {
      void hook.result.current.current.refresh();
      void hook.result.current.options.refresh();
    });
    assert.equal(releases.length, 2);
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    active = { active_server: "onnx", active_model: "new-model" };
    await act(async () => {
      sockets[0].publish("settled");
      await new Promise(resolve => setTimeout(resolve, 250));
    });
    assert.deepEqual([activeRequests, catalogRequests], [3, 3]);
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    holdResponses = false;
    await act(async () => { releases.splice(0).forEach(release => release()); });
    await waitFor(() => assert.equal(hook.result.current.first.selectedModel, "new-model"));
    await waitFor(() => assert.equal(hook.result.current.catalog.data?.runtime_servable_models[0]?.name, "new-model"));
    assert.deepEqual([activeRequests, catalogRequests], [4, 4]);
  } finally {
    if (originalVisibility) Object.defineProperty(document, "visibilityState", originalVisibility);
    else Reflect.deleteProperty(document, "visibilityState");
    cleanup();
    globalThis.fetch = originalFetch;
    globalThis.WebSocket = originalSocket;
    Date.now = originalNow;
    if (originalDisable === undefined) delete process.env.NEXT_PUBLIC_DISABLE_WS_EVENTS;
    else process.env.NEXT_PUBLIC_DISABLE_WS_EVENTS = originalDisable;
  }
});
