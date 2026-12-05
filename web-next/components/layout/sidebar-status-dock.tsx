import type { ReactNode } from "react";
import { Shield, Sparkles } from "lucide-react";
import { useTranslation } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { AutonomySection, CostModeSection } from "./sidebar-sections";
import { SidebarStatusDialog } from "./sidebar-status-dialog";
import { SystemStatusPanel } from "./system-status-panel";
import { useSidebarControls } from "./use-sidebar-logic";

export function SidebarStatusDock({
  collapsed = false,
  mobile = false,
  systemDetails,
}: Readonly<{
  collapsed?: boolean;
  mobile?: boolean;
  systemDetails?: ReactNode;
}>) {
  const t = useTranslation();
  const {
    costMode, costLoading, handleCostToggle,
    autonomyInfo, autonomyLoading, selectedAutonomy, handleAutonomyChange,
    costMessage, autonomyMessage,
  } = useSidebarControls(t);

  const costLabel = costMode?.enabled ? t("sidebar.cost.proCompact") : t("sidebar.cost.eco");
  const autonomyLabel = autonomyInfo.name;
  const costTitle = t("sidebar.cost.title");
  const autonomyTitle = t("sidebar.autonomy.title");
  const actionClass = cn(
    "flex min-w-0 items-center justify-center gap-1.5 rounded-lg border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] px-1.5 text-xs font-medium hover:border-[color:var(--ui-border-strong)] hover:bg-[color:var(--ui-surface-hover)] motion-safe:transition-colors",
    mobile ? "min-h-11 gap-1 px-1" : "min-h-8",
  );

  return (
    <div
      className={mobile ? "grid grid-cols-[minmax(0,3fr)_minmax(0,1.15fr)_minmax(0,1.8fr)] gap-1.5" : "space-y-1.5"}
      data-testid="sidebar-status-dock"
    >
      <SystemStatusPanel collapsed={collapsed} mobile={mobile}>{systemDetails}</SystemStatusPanel>
      <div className={cn(mobile ? "contents" : "grid gap-1.5", !mobile && !collapsed && "grid-cols-2")}>
        <SidebarStatusDialog
          title={costTitle}
          description={costLabel}
          trigger={
            <button type="button" className={actionClass} data-testid="sidebar-cost-trigger"
              aria-label={`${costTitle} · ${costLabel}`} title={`${costTitle} · ${costLabel}`}>
              <Sparkles aria-hidden="true" className="size-4 shrink-0 text-emerald-300" />
              {!collapsed && <span className="truncate">{costLabel}</span>}
            </button>
          }
        >
          <CostModeSection costMode={costMode} costLoading={costLoading} onToggle={handleCostToggle} t={t} />
          <StatusFeedback message={costMessage} />
        </SidebarStatusDialog>
        <SidebarStatusDialog
          title={autonomyTitle}
          description={autonomyLabel}
          trigger={
            <button type="button" className={actionClass} data-testid="sidebar-autonomy-trigger"
              aria-label={`${autonomyTitle} · ${autonomyLabel}`} title={`${autonomyTitle} · ${autonomyLabel}`}>
              <Shield aria-hidden="true" className="size-4 shrink-0 text-violet-300" />
              {!collapsed && <span className="truncate">{autonomyLabel}</span>}
            </button>
          }
        >
          <AutonomySection
            autonomyInfo={autonomyInfo}
            selectedAutonomy={selectedAutonomy}
            autonomyLoading={autonomyLoading}
            onAutonomyChange={handleAutonomyChange}
            t={t}
          />
          <StatusFeedback message={autonomyMessage} />
        </SidebarStatusDialog>
      </div>
    </div>
  );
}

function StatusFeedback({ message }: Readonly<{ message: string | null }>) {
  return (
    <output className="block empty:hidden text-xs text-[color:var(--text-secondary)]" data-testid="sidebar-status-message">
      {message}
    </output>
  );
}
