import assert from "node:assert/strict";
import { afterEach, beforeEach, it } from "node:test";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { FlowsView } from "../components/flows/FlowsView";
import { localDay, parseRoute } from "../components/flows/flow-data";

const fetchOriginal = globalThis.fetch;
const media = window.matchMedia;
const a = "11111111-1234-1234-1234-111111111111";
const b = "22222222-1234-1234-1234-222222222222";
const stamp = "2026-12-30T12:34:56Z";
const row = (request_id: string, display_status = "PROCESSING") => ({
  request_id,
  display_status,
  title: request_id.slice(0, 8),
  created_at: stamp,
  task_status: display_status,
});
const detail = (request_id: string, title: string) => ({
  ...row(request_id),
  title,
  task_id: request_id,
  can_abort: true,
  steps: [],
});
function respond(body: unknown, status = 200) {
  return Response.json(body, { status });
}
function list(...items: ReturnType<typeof row>[]) {
  return respond({ items, counts: {}, total: items.length });
}
const hidden = Object.getOwnPropertyDescriptor(document, "hidden");
function visibility(value: boolean) {
  Object.defineProperty(document, "hidden", { configurable: true, value });
  document.dispatchEvent(new Event("visibilitychange"));
}
beforeEach(() => {
  window.history.replaceState(null, "", "/workflow-control");
  window.matchMedia = () => ({ matches: false }) as MediaQueryList;
  visibility(false);
});
afterEach(() => {
  cleanup();
  globalThis.fetch = fetchOriginal;
  window.matchMedia = media;
  if (hidden) Object.defineProperty(document, "hidden", hidden);
  else Reflect.deleteProperty(document, "hidden");
});
it("handles local midnight and one-based links without executing an invalid ID", () => {
  const now = new Date(2026, 2, 29, 14);
  const { from, to } = localDay(now);
  assert.equal(new Date(from).getHours(), 0);
  assert.equal(new Date(to).getDate(), 30);
  assert.equal(parseRoute("?tab=bad&step=0").step, null);
  assert.equal(parseRoute("?request_id=" + a + "&step=3").step, 3);
});
it("selects running over pending, discards late results and cancels hidden reads", async () => {
  let finish!: (value: Response) => void;
  let signal: AbortSignal | undefined;
  let calls = 0;
  globalThis.fetch = async (url, init) => {
    calls++;
    if (String(url).endsWith(a)) {
      signal = init?.signal ?? undefined;
      return new Promise((resolve) => {
        finish = resolve;
      });
    }
    if (String(url).endsWith(b)) return respond(detail(b, "second result"));
    return list(row(b, "PENDING"), row(a));
  };
  render(<FlowsView />);
  await waitFor(() => assert.ok(signal));
  fireEvent.click(screen.getByText("22222222"));
  await screen.findByText("second result");
  assert.equal(signal?.aborted, true);
  await act(async () => finish(respond(detail(a, "late"))));
  assert.equal(screen.queryByText("late"), null);
  act(() => visibility(true));
  const count = calls;
  act(() => visibility(false));
  await waitFor(() => assert.equal(calls, count + 2));
});
it("keeps a missing explicit ID even when a different task is available", async () => {
  window.history.replaceState(null, "", "/workflow-control?request_id=" + b);
  globalThis.fetch = async (url) =>
    String(url).endsWith(b) ? respond({}, 404) : list(row(a));
  render(<FlowsView />);
  await screen.findByText(/Nie znaleziono wykonania/);
  assert.equal(window.location.search, "?request_id=" + b);
  assert.equal(screen.queryByText("Przerwij zadanie"), null);
});
it("retains a stale read on transient failure and removes it on access loss", async () => {
  let failure = 0;
  globalThis.fetch = async (url) => {
    if (!String(url).endsWith(a)) return list(row(a));
    if (failure === 1) throw new Error("offline");
    if (failure === 2) return respond({}, 403);
    return respond(detail(a, "private task"));
  };
  render(<FlowsView />);
  await screen.findByText("Przerwij zadanie");
  const refresh = screen.getByTitle("Odśwież");
  failure = 1;
  fireEvent.click(refresh);
  await screen.findByText(/Ostatni odczyt/);
  assert.ok(screen.getByText("private task"));
  assert.equal(screen.queryByText("Przerwij zadanie"), null);
  failure = 2;
  fireEvent.click(refresh);
  await screen.findByText(/Brak dostępu/);
  assert.equal(screen.queryByText("private task"), null);
});
it("shows empty history and loads only the current tab", async () => {
  const paths: string[] = [];
  globalThis.fetch = async (url) => {
    paths.push(String(url));
    return list();
  };
  render(<FlowsView />);
  await screen.findByText(/Brak wykonań/);
  assert.equal(paths.length, 1);
  assert.ok(paths[0].includes("executions?from="));
});
it("updates the continuation when a new execution displaces a row", async () => {
  let changed = false;
  window.matchMedia = () => ({ matches: true }) as MediaQueryList;
  globalThis.fetch = async (url) => {
    const cursor = new URL(String(url), "http://localhost").searchParams.get(
      "cursor",
    );
    if (cursor === "first") return list(row(b));
    if (cursor === "second") return list(row(a), row(b));
    return respond({
      items: [row(changed ? "33333333" : a)],
      next_cursor: changed ? "second" : "first",
      counts: {},
      total: changed ? 3 : 2,
    });
  };
  render(<FlowsView />);
  fireEvent.click(await screen.findByText("Wczytaj więcej"));
  await screen.findByText("22222222");
  changed = true;
  fireEvent.click(screen.getByTitle("Odśwież"));
  await screen.findByText("33333333");
  await screen.findByText("11111111");
  assert.equal(screen.getAllByText("22222222").length, 1);
});
