import { getLocalAdminApiUrl } from "./env";

type RuntimeConfigReply = {
  status?: string;
  message?: string;
  restart_required?: unknown;
};

export type RuntimeConfigSave =
  | { ok: true; message: string; restartRequired: string[] }
  | { ok: false; message: string; status: number };

export async function writeRuntimeConfig(updates: Record<string, string>): Promise<RuntimeConfigSave> {
  const response = await fetch(getLocalAdminApiUrl("/api/v1/config/runtime"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ updates }),
  });
  const reply: RuntimeConfigReply | null = await response.json().catch(() => null);
  const message = typeof reply?.message === "string" ? reply.message : "";
  if (!response.ok || reply?.status !== "success") {
    return { ok: false, message, status: response.status };
  }
  return {
    ok: true,
    message,
    restartRequired: Array.isArray(reply.restart_required)
      ? reply.restart_required.filter(item => typeof item === "string")
      : [],
  };
}
