type Receipt = { value: string; unit: string };
export type StudioEvidence = { calculator?: Receipt; links: string[] };

function fields(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}

function calculatorReceipt(raw: unknown): Receipt | undefined {
  const { tool, status, value, unit, recomputed } = fields(raw);
  if (tool !== "calculator" || status !== "succeeded" || typeof recomputed !== "boolean"
    || typeof value !== "string" || !value.trim() || value.length > 160
    || (unit != null && (typeof unit !== "string" || unit.length > 16))) return;
  return { value, unit: unit ?? "" };
}

// Only the server's SSE done envelope can carry a live calculator receipt.
export function studioCalculatorDone(raw: unknown, native: boolean) {
  const data = fields(raw);
  const proof = native ? fields(data.model_identity) : data;
  return proof.response_source === "calculator" ? calculatorReceipt(proof.tool_result) : undefined;
}

function wikiLinks(raw: unknown) {
  const { scope, excerpt } = fields(raw);
  if (scope !== "wiki" || typeof excerpt !== "string") return [];
  const links = new Set<string>();
  for (const line of excerpt.split("\n")) {
    const [, url] = /^\[\d+\] [^|]+ \| (https:\/\/pl\.wikipedia\.org\/wiki\/[^\s|]+) \| /.exec(line) ?? [];
    if (!url || !URL.canParse(url)) continue;
    const parsed = new URL(url);
    if (parsed.origin === "https://pl.wikipedia.org" && parsed.pathname.startsWith("/wiki/")) {
      links.add(parsed.href);
    }
  }
  return [...links];
}

type Turn = { role: string; requestId: string | null; text: string; pending?: boolean };

// Use server history only. Optimistic, cached and generated text are not evidence.
export function bindStudioEvidence<T extends Turn>(
  messages: T[], history: readonly unknown[], sessionId: string,
): (T & { studioEvidence?: StudioEvidence })[] {
  const byId = new Map<string, Record<string, unknown>>();
  for (const row of history) {
    const entry = fields(row);
    if (entry.session_id === sessionId && entry.role === "assistant" && entry.mode === "studio_normal"
      && entry.status === "COMPLETED" && entry.finish_reason !== "length" && typeof entry.request_id === "string") {
      byId.set(entry.request_id, entry);
    }
  }
  return messages.map(message => {
    if (message.role !== "assistant" || message.pending || !message.requestId) return message;
    const entry = byId.get(message.requestId);
    if (!entry || !message.text || entry.content !== message.text) return message;
    const calculator = calculatorReceipt(entry.tool_result);
    const links = wikiLinks(entry.public_source_evidence);
    return calculator || links.length ? { ...message, studioEvidence: { calculator, links } } : message;
  });
}
