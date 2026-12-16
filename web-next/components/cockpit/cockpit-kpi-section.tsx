"use client";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { Panel, StatCard } from "@/components/ui/panel";
import { CockpitMetricCard, CockpitTokenCard } from "@/components/cockpit/kpi-card";
import { TokenChart } from "@/components/cockpit/token-chart";
import type { TokenSample } from "@/components/cockpit/token-types";
import { Bot } from "lucide-react";
import { memo, useEffect, useState } from "react";
import type { Metrics } from "@/lib/types";
import { useTranslation } from "@/lib/i18n";

type QueueSnapshot = {
  active?: number | null;
  limit?: number | string | null;
};

type CockpitKpiSectionProps = Readonly<{
  metrics: Metrics | null;
  successRate: number | null;
  queue: QueueSnapshot | null;
  feedbackScore: number | null;
  feedbackUp: number;
  feedbackDown: number;
}>;

type CockpitQueueKpiProps = Pick<CockpitKpiSectionProps, "metrics" | "successRate"> & Readonly<{
  metricsLoading: boolean;
  tasksCreated: number;
}>;

type CockpitTokenMetricsProps = Readonly<{
  tokenMetricsLoading: boolean;
  tokenSplits: { label: string; value: number }[];
  tokenHistory: TokenSample[];
  tokenTrendDelta: number | null;
  tokenTrendLabel: string;
  totalTokens: number;
}>;

const formatSystemClock = (date: Date) =>
  date.toLocaleTimeString("pl-PL", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });

type SystemClockProps = Readonly<{
  label: string;
  hint: string;
}>;

const SystemClock = memo(function SystemClock({ label, hint }: SystemClockProps) {
  const [systemTime, setSystemTime] = useState(() => formatSystemClock(new Date()));
  useEffect(() => {
    const timer = globalThis.window.setInterval(() => {
      setSystemTime(formatSystemClock(new Date()));
    }, 1000);
    return () => globalThis.window.clearInterval(timer);
  }, []);

  return (
    <div className="shrink-0 text-right" title={hint}>
      <p className="text-caption">{label}</p>
      <time className="font-mono text-sm tabular-nums text-theme-primary" suppressHydrationWarning>
        {systemTime}
      </time>
    </div>
  );
});

const formatUptime = (totalSeconds: number) => {
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  return `${hours}h ${minutes}m`;
};

const getTasksSummaryLabel = (
  tasksCreated: number,
  t: (key: string) => string,
): string => {
  if (tasksCreated > 0) {
    return `${tasksCreated.toLocaleString("pl-PL")} ${t("cockpit.insights.queue.tasksSuffix")}`;
  }
  return t("cockpit.insights.queue.noTasks");
};

const getUptimeLabel = (metrics: Metrics | null): string => {
  if (metrics?.uptime_seconds == null) return "Uptime: —";
  return `Uptime: ${formatUptime(metrics.uptime_seconds)}`;
};

const getTokenTrendTone = (tokenTrendDelta: number | null): "success" | "warning" => {
  if (tokenTrendDelta !== null && tokenTrendDelta < 0) return "success";
  return "warning";
};

const getTokenSplits = (
  tokenSplits: { label: string; value: number }[],
  t: (key: string) => string,
) => {
  if (tokenSplits.length > 0) return tokenSplits;
  return [{ label: t("cockpit.insights.tokens.noData"), value: 0 }];
};

export function CockpitKpiSection({
  metrics,
  successRate,
  queue,
  feedbackScore,
  feedbackUp,
  feedbackDown,
}: CockpitKpiSectionProps) {
  const t = useTranslation();

  return (
    <Panel
      eyebrow={t("cockpit.metrics.title")}
      title={t("cockpit.metrics.statusTitle")}
      description={t("cockpit.metrics.statusDescription")}
      className="kpi-panel"
      action={
        <SystemClock
          label={t("cockpit.metrics.labels.time")}
          hint={t("cockpit.metrics.labels.systemTime")}
        />
      }
    >
      <div className="grid grid-cols-2 gap-3 [overflow-wrap:anywhere]">
        <StatCard
          label={t("cockpit.metrics.kpi.tasks")}
          value={metrics?.tasks?.created ?? "—"}
          hint={t("cockpit.metrics.labels.created")}
        />
        <StatCard
          label={t("cockpit.metrics.labels.quality")}
          value={successRate === null ? "—" : `${successRate}%`}
          hint={t("cockpit.metrics.labels.currentQuality")}
          accent="green"
        />
        <StatCard
          label={t("cockpit.metrics.kpi.queue")}
          value={queue ? `${queue.active ?? 0} / ${queue.limit ?? "∞"}` : "—"}
          hint={t("cockpit.metrics.labels.activeLimit")}
          accent="blue"
        />
        <StatCard
          label={t("cockpit.metrics.labels.quality")}
          value={feedbackScore === null ? "—" : `${feedbackScore}%`}
          hint={`${feedbackUp} 👍 / ${feedbackDown} 👎`}
          accent="violet"
        />
      </div>
    </Panel>
  );
}

export function CockpitQueueKpi({
  metrics,
  metricsLoading,
  successRate,
  tasksCreated,
}: CockpitQueueKpiProps) {
  const t = useTranslation();

  return (
    <Panel
      eyebrow={t("cockpit.insights.queue.eyebrow")}
      title={t("cockpit.insights.queue.title")}
      description={t("cockpit.insights.queue.description")}
      className="kpi-panel"
    >
      {(() => {
        if (metricsLoading && !metrics) {
          return (
            <div className="console-row rounded-2xl border border-dashed border-white/10 bg-black/20 px-4 py-3 text-sm text-zinc-400">
              {t("cockpit.insights.queue.loading")}
            </div>
          );
        }
        if (successRate === null) {
          return (
            <EmptyState
              icon={<Bot className="h-4 w-4" />}
              title={t("cockpit.insights.queue.emptyTitle")}
              description={t("cockpit.insights.queue.emptyDescription")}
            />
          );
        }
        return (
          <CockpitMetricCard
            primaryValue={`${successRate}%`}
            secondaryLabel={getTasksSummaryLabel(tasksCreated, t)}
            progress={successRate}
            footer={getUptimeLabel(metrics)}
          />
        );
      })()}
    </Panel>
  );
}

export function CockpitTokenMetrics({
  tokenMetricsLoading,
  tokenSplits,
  tokenHistory,
  tokenTrendDelta,
  tokenTrendLabel,
  totalTokens,
}: CockpitTokenMetricsProps) {
  const t = useTranslation();
  const tokenTrendTone = getTokenTrendTone(tokenTrendDelta);
  const displayTokenSplits = getTokenSplits(tokenSplits, t);

  return (
    <Panel
      eyebrow={t("cockpit.insights.tokens.eyebrow")}
      title={t("cockpit.insights.tokens.title")}
      description={t("cockpit.insights.tokens.description")}
      className="kpi-panel"
    >
      {tokenMetricsLoading ? (
        <div className="console-row rounded-2xl border border-dashed border-white/10 bg-black/20 px-4 py-3 text-sm text-zinc-400">
          {t("cockpit.insights.tokens.loading")}
        </div>
      ) : (
        <CockpitTokenCard
          totalValue={totalTokens}
          splits={displayTokenSplits}
          chartSlot={
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <p className="text-caption">{t("cockpit.insights.tokens.trend")}</p>
                <Badge tone={tokenTrendTone}>
                  {tokenTrendLabel}
                </Badge>
              </div>
              {tokenHistory.length < 2 ? (
                <p className="console-box rounded-2xl border border-dashed border-white/10 bg-black/20 px-3 py-2 text-hint">
                  {t("cockpit.insights.tokens.insufficientData")}
                </p>
              ) : (
                <div className="rounded-2xl box-subtle p-4">
                  <p className="text-caption">{t("cockpit.insights.tokens.history")}</p>
                  <div className="mt-3 h-32">
                    <TokenChart history={tokenHistory} height={128} />
                  </div>
                </div>
              )}
            </div>
          }
        />
      )}
    </Panel>
  );
}
