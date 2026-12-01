import assert from "node:assert/strict";
import { test, type TestContext } from "node:test";
import {
  parseStudioChatOperation, prepareStudioChatOperation, readOrUpdateSimulation, validSimulatedValue,
  type SimulatedOperation, type SimulatorState,
} from "../lib/studio-operation-simulator";

function mockLocalStorage(context: TestContext) {
  const stored = new Map<string, string>();
  const original = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: {
      getItem: (key: string) => stored.get(key) ?? null,
      setItem: (key: string, value: string) => stored.set(key, value),
    },
  });
  context.after(() => {
    if (original) Object.defineProperty(globalThis, "localStorage", original);
    else Reflect.deleteProperty(globalThis, "localStorage");
  });
}

test("simulator sends only approval identity and reads the same server scope", async context => {
  mockLocalStorage(context);
  const calls: { url: string; options?: RequestInit }[] = [];
  context.mock.method(globalThis, "fetch", async (url: string, options?: RequestInit) => {
    calls.push({ url, options });
    return new Response(JSON.stringify({ state: { value: 20, writes: 0 }, changed: false }));
  });

  const operation: SimulatedOperation = {
    id: crypto.randomUUID(), revision: 3, before: 20, value: 24,
    loseReceipt: false, status: "review", receipt: null,
  };
  await readOrUpdateSimulation({ kind: "confirm", expected: operation });
  await readOrUpdateSimulation();
  const [submitted, lookup] = calls;
  assert.match(submitted.url, /^\/api\/v1\/studio\/operation-simulations\/[0-9a-f-]{36}$/);
  assert.equal(lookup.url, submitted.url);
  assert.equal(submitted.options?.method, "POST");
  assert.deepEqual(JSON.parse(String(submitted.options?.body)), {
    kind: "confirm", expected: { id: operation.id, revision: 3 },
  });
  assert.equal(lookup.options?.method ?? "GET", "GET");
  assert.equal(lookup.options?.body, undefined);
});

test("simulated value validation agrees with strict server integer limits", () => {
  for (const value of [-1, 0, 10001, 1.5, NaN, Infinity]) assert.equal(validSimulatedValue(value), false);
  for (const value of [1, 24, 10000]) assert.equal(validSimulatedValue(value), true);
});

test("only explicit Polish requests for the fixed entry can prepare a preview", () => {
  for (const text of [
    "Czy mam ustawić wpis ST-01 na 14 cm?",
    "Nie zmieniaj wpisu ST-01 na 14 cm.",
    "Potwierdzam wykonanie operacji.",
    'Przytocz: "Ustaw ST-01 na 14 cm".',
  ]) assert.equal(parseStudioChatOperation(text), null);

  assert.deepEqual(parseStudioChatOperation("Proszę, ustaw ST-01 na 10000 centymetrów."), {
    kind: "preview", value: 10000,
  });
  assert.deepEqual(parseStudioChatOperation("Ustaw wpis ST-019 na 14 cm"), { kind: "unsupported" });
  for (const text of [
    "Zmień wpis ST-01 na 12 albo 13 cm",
    "Ustaw wpis ST-01",
    "Ustaw ST-01 na 12,5 cm",
    "Ustaw ST-01 na 12 m",
    "Ustaw ST-01 na 10001 cm",
    "Ustaw ST-01 na 12 cm i potwierdź",
  ]) assert.deepEqual(parseStudioChatOperation(text), { kind: "clarify" });
});

type PilotReply = { state: SimulatorState; changed: boolean };

function pilotReply(operation: SimulatedOperation | null, changed = false): PilotReply {
  return { state: { mode: "filePilot", value: 20, writes: 0, operation }, changed };
}

function mockPilotTransport(context: TestContext, replies: readonly (PilotReply | Response)[]) {
  mockLocalStorage(context);
  const calls: { url: string; method: string; body: unknown }[] = [];
  context.mock.method(globalThis, "fetch", async (url: string, options?: RequestInit) => {
    const reply = replies[calls.length];
    calls.push({
      url,
      method: options?.method ?? "GET",
      body: options?.body ? JSON.parse(String(options.body)) : undefined,
    });
    assert.ok(reply, "unexpected pilot request");
    return reply instanceof Response ? reply : Response.json(reply);
  });
  return calls;
}

const pendingReview: SimulatedOperation = {
  id: "10000000-0000-4000-8000-000000000001", revision: 3, status: "review", before: 20,
  value: 24, loseReceipt: false, receipt: null,
};
const revised: SimulatedOperation = { ...pendingReview, revision: 4, status: "editing" };
const cancelled: SimulatedOperation = { ...pendingReview, status: "cancelled" };
const proposal = { kind: "preview", value: 31 } as const;

test("replacing a review uses the server's revised approval identity", async context => {
  const preview = pilotReply({ ...revised, status: "review", value: 31 }, true);
  const calls = mockPilotTransport(context, [pilotReply(pendingReview), pilotReply(revised, true), preview]);

  assert.deepEqual(await prepareStudioChatOperation(proposal), {
    state: preview.state, prepared: true, notice: null,
  });
  const url = calls[0].url;
  assert.match(url, /^\/api\/v1\/studio\/operation-simulations\/[0-9a-f-]{36}$/);
  assert.deepEqual(calls, [
    { url, method: "GET", body: undefined },
    { url, method: "POST", body: { kind: "edit", expected: { id: pendingReview.id, revision: 3 } } },
    { url, method: "POST", body: { kind: "preview", expected: { id: revised.id, revision: 4 }, value: 31, loseReceipt: false } },
  ]);
});

test("restarting a cancelled review creates an independent preview", async context => {
  const replacement = { ...pendingReview, id: "10000000-0000-4000-8000-000000000002", revision: 1, value: 31 };
  const preview = pilotReply(replacement, true);
  const calls = mockPilotTransport(context, [pilotReply(cancelled), pilotReply(null, true), preview]);

  assert.deepEqual(await prepareStudioChatOperation(proposal), {
    state: preview.state, prepared: true, notice: null,
  });
  assert.deepEqual(calls.map(call => call.body), [
    undefined,
    { kind: "restart", expected: { id: cancelled.id, revision: 3 } },
    { kind: "preview", expected: null, value: 31, loseReceipt: false },
  ]);
});

for (const [command, initial] of [["edit", pendingReview], ["restart", cancelled]] as const) {
  test("stops a proposal when " + command + " loses a revision conflict", async context => {
    const conflict = pilotReply({ ...revised, status: "review" });
    const calls = mockPilotTransport(context, [pilotReply(initial), conflict]);

    assert.deepEqual(await prepareStudioChatOperation(proposal), {
      state: conflict.state, prepared: false, notice: "stale",
    });
    assert.deepEqual(calls.map(call => call.body), [
      undefined,
      { kind: command, expected: { id: initial.id, revision: initial.revision } },
    ]);
  });
}

test("reports a preview conflict after a successful edit without sending another mutation", async context => {
  const conflict = pilotReply({ ...revised, status: "review" });
  const calls = mockPilotTransport(context, [pilotReply(pendingReview), pilotReply(revised, true), conflict]);

  assert.deepEqual(await prepareStudioChatOperation(proposal), {
    state: conflict.state, prepared: false, notice: "stale",
  });
  assert.deepEqual(calls.map(call => call.body), [
    undefined,
    { kind: "edit", expected: { id: pendingReview.id, revision: 3 } },
    { kind: "preview", expected: { id: revised.id, revision: 4 }, value: 31, loseReceipt: false },
  ]);
});

test("propagates a preview transport failure without replaying the edit or preview", async context => {
  const calls = mockPilotTransport(context, [
    pilotReply(pendingReview), pilotReply(revised, true), new Response(null, { status: 503 }),
  ]);

  await assert.rejects(prepareStudioChatOperation(proposal), { status: 503 });
  assert.deepEqual(calls.map(call => call.method), ["GET", "POST", "POST"]);
  assert.deepEqual(calls[2].body, {
    kind: "preview", expected: { id: revised.id, revision: 4 }, value: 31, loseReceipt: false,
  });
});
