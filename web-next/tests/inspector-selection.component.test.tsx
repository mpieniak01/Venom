import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";

import { useInspectorState } from "../app/(console)/inspector/use-inspector-state";

const first = "019bdac5-2570-7000-8000-000000000001";
const linked = "019bdac5-2570-7000-8000-000000000002";
const originalFetch = globalThis.fetch;
const t = (key: string) => key;
const request = (id: string) => ({
  request_id: id,
  prompt: "Request " + id,
  status: "COMPLETED",
  created_at: "2026-12-31T12:00:00Z",
  steps: [{ component: "Router", action: id }],
  mermaid_diagram: "graph TD\nA[Router]",
});

function openInspector(
  id: string | null,
  resolve: (path: string, signal?: AbortSignal | null) => Response | Promise<Response>,
) {
  window.history.replaceState(null, "", "/inspector" + (id === null ? "" : "?request_id=" + id));
  const reads: string[] = [];
  globalThis.fetch = async (input, options) => {
    const path = new URL(String(input), window.location.href).pathname;
    if (path === "/api/v1/tasks") return Response.json([]);
    if (path === "/api/v1/history/requests") return Response.json([request(first)]);
    reads.push(path);
    return resolve(path, options?.signal);
  };
  return { ...renderHook(() => useInspectorState(t)), reads };
}

afterEach(() => {
  cleanup();
  globalThis.fetch = originalFetch;
  window.history.replaceState(null, "", "/");
});

describe("Inspector selection", () => {
  it("hydrates a linked UUID outside the history page and keeps it after refresh", async () => {
    const { result, reads } = openInspector(linked.toUpperCase(), () => Response.json(request(linked)));
    await waitFor(() => assert.equal(result.current.selectedRequest?.request_id, linked));
    await act(() => result.current.handleHistoryRefresh());
    assert.equal(result.current.history?.[0]?.request_id, first);
    assert.equal(result.current.selectedId, linked);
    assert.equal(result.current.selectedRequest?.prompt, request(linked).prompt);
    assert.equal(result.current.steps[0]?.action, linked);
    assert.equal(result.current.diagram, request(linked).mermaid_diagram);
    assert.deepEqual(reads, ["/api/v1/history/requests/" + linked, "/api/v1/flow/" + linked]);
  });

  it("keeps the first history entry as the default without a link", async () => {
    const { result, reads } = openInspector(null, () => Response.json(request(first)));
    await waitFor(() => assert.equal(result.current.steps[0]?.action, first));
    assert.deepEqual(reads, ["/api/v1/flow/" + first]);
  });

  for (const id of ["", "not-a-uuid", linked]) {
    it("never substitutes a different request for a missing ID " + id, async () => {
      const { result, reads } = openInspector(id, () => new Response(null, { status: 404 }));
      await waitFor(() => assert.equal(result.current.detailError, "workflowControl.missing"));
      await act(() => result.current.handleHistoryRefresh());
      assert.equal(result.current.selectedRequest, null);
      assert.equal(result.current.steps.length, 0);
      assert.equal(result.current.diagram, "");
      assert.deepEqual(reads, id === linked ? ["/api/v1/history/requests/" + linked] : []);
    });
  }

  it("discards a diagram whose ID does not match the detail", async () => {
    const { result } = openInspector(linked, (path) =>
      Response.json(request(path.startsWith("/api/v1/flow/") ? first : linked)),
    );
    await waitFor(() => assert.equal(result.current.detailError, "workflowControl.missing"));
    assert.equal(result.current.selectedRequest, null);
    assert.equal(result.current.steps.length, 0);
  });

  it("cancels the previous selection and ignores a late result after manual navigation", async () => {
    let finish!: (response: Response) => void;
    let pendingSignal: AbortSignal | null | undefined;
    const pending = new Promise<Response>((resolve) => { finish = resolve; });
    const { result, reads } = openInspector(linked, (path, signal) => {
      if (path.endsWith(linked)) {
        pendingSignal = signal;
        return pending;
      }
      return Response.json(request(first));
    });
    await waitFor(() => assert.equal(reads.length, 1));
    await act(() => result.current.handleHistorySelect(first));
    assert.equal(pendingSignal?.aborted, true);
    await act(async () => { finish(Response.json(request(linked))); });
    assert.equal(result.current.selectedRequest?.request_id, first);
    assert.equal(result.current.steps[0]?.action, first);
    assert.equal(new URLSearchParams(window.location.search).get("request_id"), first);
    assert.equal(reads.includes("/api/v1/flow/" + linked), false);
  });

  it("keeps an authorized detail as the diagram fallback for a transient flow error", async () => {
    const { result } = openInspector(linked, (path) => {
      if (path.startsWith("/api/v1/flow/")) throw new Error("offline");
      return Response.json(request(linked));
    });
    await waitFor(() => assert.equal(result.current.steps[0]?.action, linked));
    assert.equal(result.current.detailError, null);
    assert.match(result.current.diagram, /Router/);
  });
});
