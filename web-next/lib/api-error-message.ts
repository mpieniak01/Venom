import { ApiError } from "./api-client";

type StructuredModelErrorDetail = {
  message?: unknown;
  reason_code?: unknown;
  adapter_id?: unknown;
  requested_runtime_id?: unknown;
  requested_base_model?: unknown;
  requested_model_id?: unknown;
  compatible_runtimes?: unknown;
};

type ParsedErrorBody = {
  message?: unknown;
  detail?: unknown;
  errors?: unknown;
};

function normalizeStructuredErrorField(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function resolveStructuredErrorContext(detail: StructuredModelErrorDetail): {
  contextParts: string[];
  compatibleRuntimes: string[];
} {
  const contextParts: string[] = [];
  const fieldMap: Array<[string, unknown]> = [
    ["adapter", detail.adapter_id],
    ["runtime", detail.requested_runtime_id],
    ["base_model", detail.requested_base_model],
    ["model_id", detail.requested_model_id],
  ];
  for (const [label, value] of fieldMap) {
    const normalized = normalizeStructuredErrorField(value);
    if (normalized) {
      contextParts.push(`${label}=${normalized}`);
    }
  }
  const compatibleRuntimes = Array.isArray(detail.compatible_runtimes)
    ? detail.compatible_runtimes
        .map((value) => String(value || "").trim())
        .filter((value) => value.length > 0)
    : [];
  return { contextParts, compatibleRuntimes };
}

function formatStructuredModelErrorDetail(detail: StructuredModelErrorDetail): string | null {
  const message = normalizeStructuredErrorField(detail.message);
  if (!message) return null;
  const { contextParts, compatibleRuntimes } = resolveStructuredErrorContext(detail);
  if (compatibleRuntimes.length > 0) {
    contextParts.push(`compatible_runtimes=${compatibleRuntimes.join("|")}`);
  }
  if (contextParts.length === 0) return message;
  return `${message} (${contextParts.join(", ")})`;
}

function extractErrorMessageFromArray(items: unknown[]): string | null {
  const messages: string[] = [];
  for (const item of items) {
    if (typeof item === "string") {
      messages.push(item);
      continue;
    }
    if (item && typeof item === "object") {
      const obj = item as { msg?: unknown; message?: unknown; detail?: unknown };
      const nested =
        (typeof obj.msg === "string" && obj.msg) ||
        (typeof obj.message === "string" && obj.message) ||
        (typeof obj.detail === "string" && obj.detail);
      if (nested) messages.push(nested);
    }
  }
  return messages.length > 0 ? messages.join("; ") : null;
}

function extractErrorMessage(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return extractErrorMessageFromArray(value);
  if (value && typeof value === "object") {
    const obj = value as { message?: unknown; detail?: unknown };
    if (typeof obj?.message === "string") return obj.message;
    if (typeof obj?.detail === "string") return obj.detail;
  }
  return null;
}

function parseErrorBody(text: string): ParsedErrorBody | null {
  try {
    const parsed: ParsedErrorBody = JSON.parse(text);
    if (!parsed || typeof parsed !== "object") return null;
    return parsed;
  } catch {
    return null;
  }
}

function resolveErrorMessage(body: ParsedErrorBody): string | null {
  return (
    extractErrorMessage(body.message) ||
    extractErrorMessage(body.detail) ||
    extractErrorMessage(body.errors)
  );
}

export function resolveApiErrorMessage(error: unknown): string {
  if (error instanceof ApiError) return resolveResponseErrorMessage(error);
  if (error instanceof Error) {
    return error.message;
  }
  return "";
}

function resolveResponseErrorMessage(error: ApiError): string {
  const payload = parseApiErrorPayload(error);
  if (payload) {
    const structured = resolveStructuredModelErrorMessage(payload);
    if (structured) return structured;
    const resolved = resolveErrorMessage(payload);
    if (resolved) return resolved;
  }
  return error.message;
}

function parseApiErrorPayload(error: ApiError): ParsedErrorBody | null {
  if (!error.data || typeof error.data !== "object") return null;
  return error.data;
}

function isStructuredModelErrorDetail(
  detail: unknown,
): detail is StructuredModelErrorDetail {
  return Boolean(detail && typeof detail === "object" && !Array.isArray(detail));
}

function resolveStructuredModelErrorMessage(body: ParsedErrorBody): string | null {
  if (!isStructuredModelErrorDetail(body.detail)) {
    return null;
  }
  return formatStructuredModelErrorDetail(body.detail);
}

export function resolveApiResponseErrorBody(text: string): string {
  const body = parseErrorBody(text);
  return (body && resolveErrorMessage(body)) || text;
}
