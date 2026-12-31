import "./component-test-setup";
import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { act, cleanup, renderHook } from "@testing-library/react";
import { useModelIntrospectionAnalysisStream } from "../components/inspector/use-model-introspection-analysis-stream";
import { useModelIntrospectionSnapshot } from "../components/inspector/use-model-introspection-snapshot";

const originalFetch = globalThis.fetch;
const args = { analysisMechanismEnabled: true, analysisPrompt: "Pytanie" };
const running = {
  status: "running",
  analysis: {
    prompt: "Pytanie", response: "", chunk_count: 0, events: [], timeline: [],
    elapsed_ms: 0, provider: "ollama", model: "test", runtime_label: "test",
  },
};
const start = `event: analysis_start\ndata: ${JSON.stringify(running)}\n\n`;
const content = 'event: content\ndata: {"text":"Fragment"}\n\n';
const final = `event: analysis_done\ndata: ${JSON.stringify({
  status: "completed", analysis: { ...running.analysis, response: "Całość" },
})}\n\n`;

afterEach(() => {
  cleanup();
  globalThis.fetch = originalFetch;
});

function mockPendingStream() {
  let signal: AbortSignal | null | undefined;
  let push!: (block: string) => void;
  globalThis.fetch = async (_, options) => {
    signal = options?.signal;
    return new Response(new ReadableStream({
      start(controller) {
        push = block => controller.enqueue(new TextEncoder().encode(block));
        push(start);
      },
    }));
  };
  return { send: (block: string) => push(block), aborted: () => signal?.aborted };
}

describe("analysis stream lifecycle", () => {
  it("keeps partial output on clean EOF without analysis_done and releases loading", async () => {
    globalThis.fetch = async () => new Response(start + content + "event: done\ndata: {}\n\n");
    const { result } = renderHook(() => useModelIntrospectionAnalysisStream(args));
    await act(result.current.runAnalysis);
    const { analysisResult, analysisError, analysisLoading } = result.current;
    assert.equal(analysisResult?.status, "failed");
    assert.equal(analysisResult?.analysis?.error_code, "interrupted");
    assert.equal(analysisResult?.analysis?.response, "Fragment");
    assert.match(analysisError ?? "", /Przerwano/);
    assert.equal(analysisLoading, false);
  });

  it("aborts on Stop, preserves the partial response and allows reset", async () => {
    const stream = mockPendingStream();
    const { result } = renderHook(() => useModelIntrospectionAnalysisStream(args));
    let pending!: Promise<void>;
    await act(async () => {
      pending = result.current.runAnalysis();
      stream.send(content);
    });
    assert.equal(result.current.analysisResult?.status, "running");
    await act(async () => {
      result.current.cancelAnalysis();
      await pending;
    });
    assert.equal(stream.aborted(), true);
    assert.equal(result.current.analysisLoading, false);
    assert.equal(result.current.analysisResult?.analysis?.response, "Fragment");
    assert.equal(result.current.analysisResult?.analysis?.error_code, "cancelled");
    assert.equal(result.current.analysisError, "Analiza zatrzymana.");
    act(result.current.resetAnalysis);
    assert.equal(result.current.analysisResult, null);
    assert.equal(result.current.analysisError, null);
  });

  it("times out only after inactivity, not while the stream progresses", async context => {
    context.mock.timers.enable({ apis: ["setTimeout"] });
    const stream = mockPendingStream();
    const { result } = renderHook(() => useModelIntrospectionAnalysisStream(args));
    await act(async () => { void result.current.runAnalysis(); });
    await act(async () => {
      context.mock.timers.tick(80_000);
      stream.send(content);
    });
    act(() => context.mock.timers.tick(80_000));
    assert.equal(result.current.analysisLoading, true);
    await act(async () => { context.mock.timers.tick(10_001); });
    assert.equal(stream.aborted(), true);
    assert.equal(result.current.analysisLoading, false);
    assert.equal(result.current.analysisResult?.analysis?.error_code, "timeout");
    assert.equal(result.current.analysisResult?.analysis?.response, "Fragment");
  });

  it("guards double clicks and ignores delayed responses after reset", async () => {
    let count = 0;
    let resolve!: (response: Response) => void;
    globalThis.fetch = async () => {
      count += 1;
      if (count === 1) return new Promise<Response>(accept => { resolve = accept; });
      return new Response(start + final);
    };
    const { result } = renderHook(() => useModelIntrospectionAnalysisStream(args));
    let pending!: Promise<void>;
    await act(async () => {
      pending = result.current.runAnalysis();
      await result.current.runAnalysis();
    });
    assert.equal(count, 1);
    act(result.current.resetAnalysis);
    await act(result.current.runAnalysis);
    await act(async () => {
      resolve(new Response("Old error", { status: 500 }));
      await pending;
    });
    assert.equal(result.current.analysisError, null);
    assert.equal(result.current.analysisResult?.status, "completed");
    assert.equal(result.current.analysisResult?.analysis?.response, "Całość");
  });

  it("extracts FastAPI validation details and translates the length limit", async () => {
    globalThis.fetch = async () => Response.json({
      detail: [{ loc: ["body", "prompt"], type: "string_too_long", msg: "Too long" }],
    }, { status: 422 });
    const { result } = renderHook(() => useModelIntrospectionAnalysisStream(args));
    await act(result.current.runAnalysis);
    assert.match(result.current.analysisError ?? "", /50 000 znaków/);
    globalThis.fetch = async () => Response.json({
      detail: [{ msg: "A" }, { msg: "B" }],
    }, { status: 422 });
    await act(result.current.runAnalysis);
    assert.equal(result.current.analysisError, "A · B");
  });

  it("handles malformed content and rejects nonterminal analysis_done", async () => {
    const { result } = renderHook(() => useModelIntrospectionAnalysisStream(args));
    for (const suffix of ["event: content\ndata: {", "event: analysis_done\ndata: {}"]) {
      globalThis.fetch = async () => new Response(start + content + suffix);
      await act(result.current.runAnalysis);
      assert.equal(result.current.analysisResult?.status, "failed");
      assert.equal(result.current.analysisResult?.analysis?.response, "Fragment");
      assert.equal(result.current.analysisLoading, false);
    }
  });

  it("translates validation failures without sending a request", async () => {
    let calls = 0;
    globalThis.fetch = async () => { calls += 1; return new Response(); };
    const { result, rerender } = renderHook(useModelIntrospectionAnalysisStream, {
      initialProps: { ...args, analysisPrompt: " " },
    });
    await act(result.current.runAnalysis);
    assert.match(result.current.analysisError ?? "", /Wpisz pytanie/);
    rerender({ ...args, analysisPrompt: "x".repeat(50_001) });
    await act(result.current.runAnalysis);
    assert.match(result.current.analysisError ?? "", /50 000 znaków/);
    assert.equal(calls, 0);
  });

  it("aborts pending reads on unmount", async () => {
    const stream = mockPendingStream();
    const { result, unmount } = renderHook(() => useModelIntrospectionAnalysisStream(args));
    await act(async () => { void result.current.runAnalysis(); });
    unmount();
    assert.equal(stream.aborted(), true);
  });
});

it("retains the last good snapshot when refresh fails", async () => {
  globalThis.fetch = async () => Response.json({ snapshot: { runtime: { model: "test" } } });
  const { result } = renderHook(() => useModelIntrospectionSnapshot({ autoLoad: false }));
  await act(async () => { await result.current.loadSnapshot(); });
  globalThis.fetch = async () => Response.json({ detail: "Offline" }, { status: 503 });
  await act(async () => { assert.equal(await result.current.loadSnapshot(), null); });
  assert.equal(result.current.snapshot?.runtime.model, "test");
  assert.equal(result.current.error, "Offline");
  assert.equal(result.current.loading, false);
});
