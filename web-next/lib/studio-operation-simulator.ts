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

export type StudioChatOperation =
  | { kind: "preview"; value: number }
  | { kind: "clarify" | "unsupported" };

type ChatPreparation = {
  state: SimulatorState;
  prepared: boolean;
  notice: "clarify" | "unsupported" | "stale" | "filePilotRequired" | "pilotComplete" | null;
};

const OPERATION_REQUEST = /^(?:(?:proszę|prosze),?\s+)?(?:ustaw|zmień|zmien|popraw)\s+(?:wpis\s+)?(st-\d+)\b/iu;
const CENTIMETRES = /^na\s+(\d{1,5})\s+(?:cm|centymetr|centymetry|centymetrów)\s*[.!?]?$/iu;

/** Recognize only a direct request for the isolated Studio test entry. */
export function parseStudioChatOperation(text: string): StudioChatOperation | null {
  const clean = text.trim();
  const request = OPERATION_REQUEST.exec(clean);
  if (!request) return null;
  if (request[1].toUpperCase() !== "ST-01") return { kind: "unsupported" };
  const quantity = CENTIMETRES.exec(clean.slice(request[0].length).trim());
  const value = Number(quantity?.[1]);
  return validSimulatedValue(value) ? { kind: "preview", value } : { kind: "clarify" };
}

export async function prepareStudioChatOperation(proposal: StudioChatOperation): Promise<ChatPreparation> {
  let { state } = await readOrUpdateSimulation();
  if (state.mode !== "filePilot") return { state, prepared: false, notice: "filePilotRequired" };
  if (state.writes > 0) return { state, prepared: false, notice: "pilotComplete" };

  const operation = state.operation;
  if (operation?.status === "review") {
    const edited = await readOrUpdateSimulation({ kind: "edit", expected: operation });
    state = edited.state;
    if (!edited.changed) return { state, prepared: false, notice: "stale" };
  } else if (operation?.status === "cancelled" && proposal.kind === "preview") {
    const restarted = await readOrUpdateSimulation({ kind: "restart", expected: operation });
    state = restarted.state;
    if (!restarted.changed) return { state, prepared: false, notice: "stale" };
  }
  if (proposal.kind !== "preview") return { state, prepared: false, notice: proposal.kind };

  const preview = await readOrUpdateSimulation({
    kind: "preview", expected: state.operation ?? null, value: proposal.value, loseReceipt: false,
  });
  return { state: preview.state, prepared: preview.changed, notice: preview.changed ? null : "stale" };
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
