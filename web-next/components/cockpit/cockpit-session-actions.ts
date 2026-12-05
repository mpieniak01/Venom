"use client";

import { useCallback } from "react";

type CockpitSessionActionsParams = {
  sessionId: string | null;
  resetSession: () => string | null;
  clearSessionMemory: (sessionId: string) => Promise<{ deleted_vectors: number }>;
  clearGlobalMemory: () => Promise<{ deleted_vectors: number }>;
  setMessage: React.Dispatch<React.SetStateAction<string | null>>;
  setMemoryAction: React.Dispatch<React.SetStateAction<null | "session" | "global">>;
  t: (key: string, values?: Record<string, string | number>) => string;
  pushToast: (message: string, tone?: "success" | "warning" | "error" | "info") => void;
};

export function useCockpitSessionActions({
  sessionId,
  resetSession,
  clearSessionMemory,
  clearGlobalMemory,
  setMessage,
  setMemoryAction,
  pushToast,
  t,
}: CockpitSessionActionsParams) {
  const handleSessionReset = useCallback(() => {
    const newSession = resetSession();
    if (globalThis.window !== undefined) {
      globalThis.window.dispatchEvent(
        new CustomEvent("venom-session-reset", {
          detail: { sessionId: newSession },
        }),
      );
    }
    setMessage(t("cockpit.engine.newSession"));
  }, [resetSession, setMessage, t]);

  const handleServerSessionReset = useCallback(async () => {
    const previousSession = sessionId;
    const newSession = resetSession();
    if (globalThis.window !== undefined) {
      globalThis.window.dispatchEvent(
        new CustomEvent("venom-session-reset", {
          detail: { sessionId: newSession },
        }),
      );
    }
    setMessage(t("cockpit.engine.newSession"));
    if (!previousSession) return;
    setMemoryAction("session");
    try {
      await clearSessionMemory(previousSession);
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : t("cockpit.engine.serverResetFailed");
      pushToast(msg, "warning");
    } finally {
      setMemoryAction(null);
    }
  }, [clearSessionMemory, resetSession, sessionId, setMemoryAction, setMessage, pushToast, t]);

  const handleClearSessionMemory = useCallback(async () => {
    if (!sessionId) return;
    setMemoryAction("session");
    try {
      const resp = await clearSessionMemory(sessionId);
      pushToast(t("cockpit.engine.sessionCleared", { count: resp.deleted_vectors }), "success");
    } catch (err) {
      const msg = err instanceof Error ? err.message : t("cockpit.engine.sessionClearFailed");
      setMessage(msg);
    } finally {
      setMemoryAction(null);
    }
  }, [clearSessionMemory, pushToast, sessionId, setMemoryAction, setMessage, t]);

  const handleClearGlobalMemory = useCallback(async () => {
    setMemoryAction("global");
    try {
      const resp = await clearGlobalMemory();
      pushToast(t("cockpit.engine.globalCleared", { count: resp.deleted_vectors }), "success");
    } catch (err) {
      const msg = err instanceof Error ? err.message : t("cockpit.engine.globalClearFailed");
      setMessage(msg);
    } finally {
      setMemoryAction(null);
    }
  }, [clearGlobalMemory, pushToast, setMemoryAction, setMessage, t]);

  return {
    handleClearGlobalMemory,
    handleClearSessionMemory,
    handleServerSessionReset,
    handleSessionReset,
  };
}
