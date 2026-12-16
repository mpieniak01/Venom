"use client";

import { useEffect, useState } from "react";
import { Menu, Sparkles, Terminal } from "lucide-react";
import { usePathname } from "next/navigation";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useMetrics, useQueueStatus } from "@/hooks/use-api";
import { useTelemetryFeed } from "@/hooks/use-telemetry";
import { useLanguage, useTranslation } from "@/lib/i18n";
import { ModelIntrospectionMechanismControl } from "@/components/inspector/model-introspection-mechanism";
import { LanguageSwitcher } from "./language-switcher";
import { ThemeSwitcher } from "./theme-switcher";
import { NavigationSection, SettingsLink } from "./sidebar-sections";
import { SidebarStatusDock } from "./sidebar-status-dock";
import { getTelemetryContent, type TelemetryTab } from "./mobile-nav-helpers";

export function MobileNav() {
  const [open, setOpen] = useState(false);
  const [drawer, setDrawer] = useState<HTMLDivElement | null>(null);
  const t = useTranslation();
  const pathname = usePathname();
  const { language } = useLanguage();
  const navigationProps = { pathname, language, t, mobile: true, onNavigate: () => setOpen(false) };

  useEffect(() => {
    if (!open) return;
    const desktop = globalThis.matchMedia("(min-width: 64rem)");
    function closeOnDesktop(event: MediaQueryListEvent) {
      if (event.matches) setOpen(false);
    }
    desktop.addEventListener("change", closeOnDesktop);
    return () => desktop.removeEventListener("change", closeOnDesktop);
  }, [open]);

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <Button
          className="h-11 shrink-0 gap-2 text-sm lg:hidden"
          variant="outline"
          size="sm"
          aria-label={t("common.openNavigation")}
          suppressHydrationWarning
        >
          <Menu className="size-4" aria-hidden="true" />
          <span suppressHydrationWarning>{t("common.menu")}</span>
        </Button>
      </SheetTrigger>
      <SheetContent
        ref={setDrawer}
        onEscapeKeyDown={(event) => {
          if (event.target instanceof Element && event.target.closest(
            '[role="listbox"], button[aria-haspopup="listbox"][aria-expanded="true"]',
          )) {
            event.preventDefault();
          }
        }}
        className="ui-mobile-nav glass-panel flex min-h-0 flex-col overflow-hidden overscroll-contain border-[color:var(--ui-border)] bg-[color:var(--bg-panel)] !px-4 !pt-[max(0.75rem,env(safe-area-inset-top))] !pb-[max(1rem,env(safe-area-inset-bottom))] text-[color:var(--text-primary)]"
        closeClassName="right-2 top-[max(0.75rem,env(safe-area-inset-top))] grid size-11 place-items-center"
      >
        <SheetHeader className="mb-2 flex shrink-0 items-center justify-between gap-2 space-y-0 pr-10">
          <SheetTitle className="flex min-w-0 items-center gap-2 !text-base !leading-tight text-[color:var(--text-heading)]">
            <span aria-hidden="true" className="ui-nav-icon grid size-9 shrink-0 place-items-center rounded-xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface-hover)] text-lg">
              🐍
            </span>
            {t("mobileNav.navTitle")}
          </SheetTitle>
          <div className="flex shrink-0 gap-1" data-testid="mobile-nav-preferences">
            <ThemeSwitcher compact portalContainer={drawer} />
            <LanguageSwitcher compact portalContainer={drawer} />
          </div>
          <SheetDescription className="sr-only">{t("mobileNav.navDescription")}</SheetDescription>
        </SheetHeader>

        <div
          className="min-h-0 flex-1 overflow-y-auto overscroll-contain [scrollbar-width:thin]"
          data-testid="mobile-navigation-scroll"
        >
          <NavigationSection {...navigationProps} />
        </div>

        <footer className="mt-2 shrink-0 space-y-1.5 border-t border-[color:var(--ui-border)] pt-2">
          <SettingsLink {...navigationProps} />
          <SidebarStatusDock mobile systemDetails={<MobileSystemDetails />} />
        </footer>
      </SheetContent>
    </Sheet>
  );
}

function MobileSystemDetails() {
  const [telemetryTab, setTelemetryTab] = useState<TelemetryTab>("queue");
  const { data: queue } = useQueueStatus(10000);
  const { data: metrics } = useMetrics(10000);
  const { connected, entries } = useTelemetryFeed(100);
  const t = useTranslation();
  const latestLogs = entries.slice(0, 5);
  const telemetryContent = getTelemetryContent({
    telemetryTab,
    queue,
    metrics,
    connected,
    entriesCount: entries.length,
    latestLogsTs: latestLogs[0] ? new Date(latestLogs[0].ts).toLocaleTimeString() : null,
    t,
  });
  const telemetryLabelByTab: Record<TelemetryTab, string> = {
    queue: t("mobileNav.telemetry.queue"),
    tasks: t("mobileNav.telemetry.tasks"),
    ws: t("mobileNav.telemetry.ws"),
  };

  return (
    <>
      <section className="card-shell card-base p-4">
        <div className="flex items-center justify-between">
          <div>
            <p className="eyebrow">{t("mobileNav.introspection.eyebrow")}</p>
            <p className="text-base font-semibold text-[color:var(--text-heading)]">
              {t("mobileNav.introspection.title")}
            </p>
          </div>
          <Sparkles className="h-5 w-5 text-violet-300" />
        </div>
        <div className="mt-3">
          <ModelIntrospectionMechanismControl />
        </div>
      </section>

      <section className="card-shell card-base p-4">
        <div className="flex items-center justify-between">
          <div>
            <p className="eyebrow">{t("mobileNav.telemetry.title")}</p>
            <p className="text-base font-semibold">{telemetryContent.title}</p>
          </div>
          <Badge tone={telemetryContent.badge.tone}>{telemetryContent.badge.text}</Badge>
        </div>
        <div className="ui-nav-tabs mt-3 flex rounded-full border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] text-xs">
          {(["queue", "tasks", "ws"] as TelemetryTab[]).map((tab) => (
            <Button
              key={tab}
              variant="ghost"
              size="xs"
              aria-pressed={telemetryTab === tab}
              className={`min-h-11 flex-1 rounded-full px-2 py-1.5 uppercase ${
                telemetryTab === tab ? "bg-[color:var(--primary-glow)] text-[color:var(--text-heading)]" : "text-[color:var(--text-secondary)]"
              }`}
              onClick={() => setTelemetryTab(tab)}
            >
              {telemetryLabelByTab[tab]}
            </Button>
          ))}
        </div>
        <div className="mt-4 space-y-2 text-sm text-[color:var(--text-primary)]">
          {telemetryContent.rows.map((row) => (
            <div key={row.label} className="list-row">
              <span className="text-caption">{row.label}</span>
              <span className="font-semibold text-[color:var(--text-heading)]">{row.value}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="card-shell bg-[color:var(--ui-surface)] p-4">
        <div className="eyebrow flex items-center gap-2">
          <Terminal className="h-4 w-4 text-[color:var(--primary)]" />
          {t("mobileNav.telemetry.miniTerminal")}
        </div>
        <div className="mt-3 break-words font-mono text-xs text-[color:var(--text-secondary)]">
          {latestLogs.length === 0 && (
            <p className="text-[color:var(--ui-muted)]">
              {connected ? t("mobileNav.telemetry.logsWaiting") : t("mobileNav.telemetry.logsDisconnected")}
            </p>
          )}
          {latestLogs.map((entry) => (
            <p key={entry.id} className="ui-nav-entry mb-2 rounded-xl border border-[color:var(--ui-border)] bg-[color:var(--bg-panel)] px-3 py-2">
              <span className="text-[color:var(--primary)]">{new Date(entry.ts).toLocaleTimeString()}</span>{" "}
              <span className="text-[color:var(--text-primary)]">
                {typeof entry.payload === "string"
                  ? entry.payload
                  : JSON.stringify(entry.payload)}
              </span>
            </p>
          ))}
        </div>
      </section>
    </>
  );
}
