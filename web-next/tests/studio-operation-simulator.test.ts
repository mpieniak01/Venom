import assert from "node:assert/strict";
import { test } from "node:test";
import {
  parseStudioChatOperation, readOrUpdateSimulation, validSimulatedValue, type SimulatedOperation,
} from "../lib/studio-operation-simulator";

test("simulator sends only approval identity and reads the same server scope", async context => {
  const calls: { url: string; options?: RequestInit }[] = [];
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
