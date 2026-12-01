import assert from "node:assert/strict";
import { test } from "node:test";
import {
  readOrUpdateSimulation, validSimulatedValue, type SimulatedOperation,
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
