"use client";

import type { ReactNode } from "react";
import { CircleAlert, CirclePause } from "lucide-react";
import { useActiveLlmServer, useQueueStatus } from "@/hooks/use-api";
import type { ActiveLlmServerResponse, QueueStatus } from "@/lib/types";
import { useTranslation } from "@/lib/i18n";
import { canonicalRuntimeId } from "@/lib/runtime-id";
import { cn } from "@/lib/utils";
import { SidebarStatusDialog } from "./sidebar-status-dialog";

const indicatorClasses = {
  success: "bg-emerald-400 shadow-[0_0_10px_rgba(52,211,153,0.6)]",
  warning: "bg-amber-400 shadow-[0_0_10px_rgba(251,191,36,0.6)]",
  neutral: "bg-[color:var(--ui-muted)]",
};

type StatusTone = keyof typeof indicatorClasses | "paused" | "danger";
type Status = { hint: string; tone: StatusTone };
type Translate = ReturnType<typeof useTranslation>;

function StatusIndicator({ tone }: Readonly<{ tone: StatusTone }>) {
  if (tone === "danger") return <CircleAlert aria-hidden="true" className="size-3 shrink-0 text-rose-400" />;
  if (tone === "paused") return <CirclePause aria-hidden="true" className="size-3 shrink-0 text-amber-400" />;
  return <span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", indicatorClasses[tone])} />;
}

function apiStatus(queue: QueueStatus | null | undefined, error: string | null, t: Translate): Status {
  if (error) return { hint: t("systemStatus.hints.apiUnavailable"), tone: "danger" };
  if (queue) return { hint: t("systemStatus.hints.apiReady"), tone: "success" };
  return { hint: t("systemStatus.hints.waiting"), tone: "neutral" };
}

function queueStatus(queue: QueueStatus | null | undefined, error: string | null, t: Translate): Status {
  if (!queue) return { hint: t("systemStatus.hints.queueEmpty"), tone: "neutral" };
  if (queue.paused) return { hint: t("systemStatus.hints.queuePaused"), tone: error ? "neutral" : "paused" };
  return {
    hint: t("systemStatus.hints.queueDetails", { active: queue.active ?? "—", pending: queue.pending ?? "—" }),
    tone: error ? "neutral" : "success",
  };
}

function llmStatus(llm: ActiveLlmServerResponse | null | undefined, error: string | null, t: Translate): Status {
  if (error) return { hint: t("systemStatus.hints.llmUnavailable"), tone: "danger" };
  if (!llm) return { hint: t("systemStatus.hints.waiting"), tone: "neutral" };
  if (!llm.active_server && !llm.active_model) {
    return { hint: t("systemStatus.hints.llmNone"), tone: "warning" };
  }
  return {
    hint: t("systemStatus.hints.llmDetails", {
      server: canonicalRuntimeId(llm.active_server ?? "") || t("systemStatus.hints.unknown"),
      model: llm.active_model ?? t("systemStatus.hints.unknown"),
    }),
    tone: "success",
  };
}

export function SystemStatusPanel({
  collapsed,
  mobile,
  children,
}: Readonly<{ collapsed: boolean; mobile: boolean; children?: ReactNode }>) {
  const { data: queue, error: queueError } = useQueueStatus(10000);
  const { data: llmActive, error: llmError } = useActiveLlmServer(10000);
  const t = useTranslation();
  const title = t("systemStatus.title");
  const statuses = [
    { id: "api", label: t("systemStatus.api"), ...apiStatus(queue, queueError, t) },
    { id: "queue", label: t("systemStatus.queue"), ...queueStatus(queue, queueError, t) },
    { id: "llm", label: t("systemStatus.llm"), ...llmStatus(llmActive, llmError, t) },
  ];
  const summary = statuses.map(({ label, hint }) => `${label} · ${hint}`).join(". ");

  return (
    <SidebarStatusDialog
      title={title}
      description={summary}
      trigger={
        <button
          type="button"
          className={cn(
            "flex w-full items-center justify-between gap-1 rounded-lg border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] px-2 text-[0.6875rem] font-semibold hover:border-[color:var(--ui-border-strong)] hover:bg-[color:var(--ui-surface-hover)] motion-safe:transition-colors",
            mobile ? "min-h-11 min-w-0 px-1.5" : "min-h-8",
          )}
          data-testid="system-status-panel"
          aria-label={`${title}. ${summary}`}
          title={`${title}. ${summary}`}
        >
          {statuses.map(({ id, label, tone }) => (
            <span className={cn("inline-flex min-w-0 items-center gap-1.5", mobile && "gap-1")} key={id} data-testid={`system-status-${id}`}>
              <StatusIndicator tone={tone} />
              {!collapsed && <span className="truncate">{label}</span>}
            </span>
          ))}
        </button>
      }
    >
      <div className="surface-card space-y-3 p-4">
        {statuses.map(({ id, label, hint, tone }) => (
          <div className="flex items-start gap-2.5" key={id}>
            <span className="mt-1 flex"><StatusIndicator tone={tone} /></span>
            <div className="min-w-0">
              <p className="text-xs font-semibold uppercase tracking-wide">{label}</p>
              <p className="text-hint break-words">{hint}</p>
            </div>
          </div>
        ))}
        {queueError && (
          <p className="break-words text-xs text-amber-300" data-testid="system-status-error">{queueError}</p>
        )}
      </div>
      {children}
    </SidebarStatusDialog>
  );
}
