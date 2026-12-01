import { apiFetch } from "./api-client";
import type { components } from "./generated/api-types";

type Schemas = components["schemas"];
export type SimulatedOperation = Schemas["StudioSimulationOperation"];
export type SimulatorState = Schemas["StudioSimulationState"];
export type SimulatorAction = Schemas["StudioSimulationPreview"] | Schemas["StudioSimulationCommand"];

const STORAGE_KEY = "venom-studio-operation-simulation-id";
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function validSimulatedValue(value: number): boolean {
  return Number.isInteger(value) && value >= 1 && value <= 10000;
}

function readOrCreateSimulationId(): string {
  const saved = localStorage.getItem(STORAGE_KEY);
  if (saved && UUID_V4.test(saved)) return saved;
  const id = crypto.randomUUID();
  localStorage.setItem(STORAGE_KEY, id);
  return id;
}

export async function readOrUpdateSimulation(action?: SimulatorAction): Promise<Schemas["StudioSimulationResult"]> {
  const id = navigator.locks
    ? await navigator.locks.request(STORAGE_KEY, readOrCreateSimulationId)
    : readOrCreateSimulationId();
  const path = "/api/v1/studio/operation-simulations/" + id;
  if (!action) return apiFetch(path, { skipBaseUrl: true });

  const expected = action.expected && { id: action.expected.id, revision: action.expected.revision };
  const payload = action.kind === "preview"
    ? { kind: action.kind, expected, value: action.value, loseReceipt: action.loseReceipt }
    : { kind: action.kind, expected };
  return apiFetch(path, { skipBaseUrl: true, method: "POST", body: JSON.stringify(payload) });
}
