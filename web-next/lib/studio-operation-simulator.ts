type Status = "editing" | "review" | "cancelled" | "confirmed" | "receiptPending";
type Identity = { id: string; revision: number };

export type SimulatedOperation = Identity & {
  before: number;
  value: number;
  loseReceipt: boolean;
  status: Status;
};

export type SimulatorState = {
  value: number;
  writes: number;
  operation: SimulatedOperation | null;
};

export type SimulatorAction =
  | { kind: "preview"; expected: Identity | null; value: number; loseReceipt: boolean }
  | { kind: "edit" | "confirm" | "cancel" | "restart"; expected: Identity };

export const INITIAL_STATE: SimulatorState = { value: 20, writes: 0, operation: null };

export function validSimulatedValue(value: number): boolean {
  return Number.isInteger(value) && value >= 1 && value <= 10000;
}

function matches(operation: SimulatedOperation | null, expected: Identity | null): boolean {
  return operation === null
    ? expected === null
    : operation.id === expected?.id && operation.revision === expected.revision;
}

export function advanceSimulation(
  state: SimulatorState, action: SimulatorAction, createId: () => string,
): SimulatorState {
  const operation = state.operation;
  if (!matches(operation, action.expected)) return state;
  if (action.kind === "preview") {
    if (!validSimulatedValue(action.value) || (operation && operation.status !== "editing")) return state;
    return {
      ...state,
      operation: {
        id: operation?.id ?? createId(),
        revision: operation?.revision ?? 1,
        before: state.value,
        value: action.value,
        loseReceipt: action.loseReceipt,
        status: "review",
      },
    };
  }
  if (!operation) return state;
  switch (action.kind) {
    case "edit":
      return operation.status === "review"
        ? { ...state, operation: { ...operation, revision: operation.revision + 1, status: "editing" } }
        : state;
    case "confirm":
      if (operation.status !== "review") return state;
      return {
        value: operation.value,
        writes: state.writes + 1,
        operation: { ...operation, status: operation.loseReceipt ? "receiptPending" : "confirmed" },
      };
    case "cancel":
      if (operation.status !== "review" && operation.status !== "editing") return state;
      return { ...state, operation: { ...operation, status: "cancelled" } };
    case "restart":
      if (operation.status === "review" || operation.status === "editing") return state;
      return { ...state, operation: null };
  }
}

const STORE = "register";
const KEY = "demo-entry";

function openSimulator(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("venom-studio-operation-simulator", 1);
    request.onupgradeneeded = () => { request.result.createObjectStore(STORE); };
    request.onsuccess = () => { resolve(request.result); };
    request.onerror = () => { reject(request.error); };
  });
}

export async function readOrUpdateSimulation(action?: SimulatorAction): Promise<{
  state: SimulatorState; changed: boolean;
}> {
  const db = await openSimulator();
  try {
    return await new Promise((resolve, reject) => {
      // Read, validate the revision and write atomically, including across tabs.
      const tx = db.transaction(STORE, action ? "readwrite" : "readonly");
      const store = tx.objectStore(STORE);
      const request = store.get(KEY);
      let result = { state: INITIAL_STATE, changed: false };
      request.onsuccess = () => {
        try {
          const previous: SimulatorState = request.result ?? INITIAL_STATE;
          const state = action ? advanceSimulation(previous, action, () => crypto.randomUUID()) : previous;
          result = { state, changed: state !== previous };
          if (result.changed) store.put(state, KEY);
        } catch (error) {
          reject(error);
          tx.abort();
        }
      };
      tx.oncomplete = () => { resolve(result); };
      tx.onabort = () => { reject(tx.error ?? new Error("Simulation transaction aborted")); };
    });
  } finally { db.close(); }
}
