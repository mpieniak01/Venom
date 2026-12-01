import assert from "node:assert/strict";
import { test } from "node:test";
import {
  advanceSimulation,
  INITIAL_STATE,
  type SimulatedOperation,
  type SimulatorState,
} from "../lib/studio-operation-simulator";

const createId = () => "operation-1";

function preview(value = 22, loseReceipt = false) {
  return advanceSimulation(INITIAL_STATE, { kind: "preview", expected: null, value, loseReceipt }, createId);
}

function operationOf(state: SimulatorState): SimulatedOperation {
  assert(state.operation);
  return state.operation;
}

test("preview and revision changes do not write; only current reviewed args can apply", () => {
  const started = preview();
  const old = operationOf(started);
  assert.deepEqual([old.before, old.value, old.status, started.value, started.writes], [20, 22, "review", 20, 0]);

  const editing = advanceSimulation(started, { kind: "edit", expected: old }, createId);
  const updated = advanceSimulation(editing, {
    kind: "preview", expected: operationOf(editing), value: 24, loseReceipt: false,
  }, createId);
  const current = operationOf(updated);
  assert.equal(current.id, old.id);
  assert.equal(current.revision, old.revision + 1);
  assert.equal(advanceSimulation(updated, { kind: "confirm", expected: old }, createId), updated);
  assert.deepEqual([updated.value, updated.writes], [20, 0]);

  const confirmed = advanceSimulation(updated, { kind: "confirm", expected: current }, createId);
  assert.deepEqual([confirmed.value, confirmed.writes, confirmed.operation?.status], [24, 1, "confirmed"]);
  assert.equal(advanceSimulation(confirmed, { kind: "confirm", expected: current }, createId), confirmed);
});

test("cancelled drafts cannot apply", () => {
  const proposed = preview();
  const expected = operationOf(proposed);
  const cancelled = advanceSimulation(proposed, { kind: "cancel", expected }, createId);
  assert.deepEqual([cancelled.value, cancelled.writes, cancelled.operation?.status], [20, 0, "cancelled"]);
  assert.equal(advanceSimulation(cancelled, { kind: "confirm", expected }, createId), cancelled);
});

test("a write with a missing receipt retains the same operation without granting another write", () => {
  const proposed = preview(27, true);
  const expected = operationOf(proposed);
  const result = advanceSimulation(proposed, { kind: "confirm", expected }, createId);
  assert.deepEqual([result.value, result.writes, result.operation?.status, result.operation?.id], [
    27, 1, "receiptPending", expected.id,
  ]);
  assert.equal(advanceSimulation(result, { kind: "confirm", expected }, createId), result);
});

test("invalid arguments and retries against a different operation leave state untouched", () => {
  for (const value of [-1, 0, 10001, 1.5, NaN, Infinity]) assert.equal(preview(value), INITIAL_STATE);
  const first = preview();
  const state = advanceSimulation(first, { kind: "cancel", expected: operationOf(first) }, createId);
  const reset = advanceSimulation(state, { kind: "restart", expected: operationOf(state) }, createId);
  const next = advanceSimulation(reset, {
    kind: "preview", expected: null, value: 25, loseReceipt: false,
  }, () => "operation-2");
  assert.equal(advanceSimulation(next, { kind: "confirm", expected: operationOf(first) }, createId), next);
});
