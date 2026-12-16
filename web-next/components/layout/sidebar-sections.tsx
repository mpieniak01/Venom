import Link from "next/link";
import { useId, useState } from "react";
import * as Accordion from "@radix-ui/react-accordion";
import { isPriorityNavigation } from "@/lib/navigation-prefetch";
import {
    ChevronRight,
    Sparkles,
    Shield,
    PanelLeftClose,
    PanelLeftOpen
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { useAppMeta } from "@/lib/app-meta";
import { canonicalRuntimeId } from "@/lib/runtime-id";
import { activeSidebarRoute, getSidebarNavigation, AUTONOMY_LEVELS, type AutonomySnapshot, type NavItem } from "./sidebar-helpers";
import type { LanguageCode } from "@/lib/i18n";

export function BrandSection({
    collapsed,
    isSynced,
    onToggle,
    t
}: Readonly<{
    collapsed: boolean;
    isSynced: boolean;
    onToggle: () => void;
    t: (key: string) => string;
}>) {
    const appMeta = useAppMeta();
    const versionBadge = appMeta?.version ? `v${appMeta.version}` : "v...";
    const ToggleIcon = collapsed ? PanelLeftOpen : PanelLeftClose;

    return (
        <div className={cn("flex shrink-0 items-center", collapsed ? "flex-col gap-2" : "justify-between gap-2")}>
            <div className="flex items-center">
                <div className="ui-nav-icon flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface-hover)] text-xl">
                    🐍
                </div>
                <div className={cn(
                    isSynced && "motion-safe:transition-all duration-300 ease-in-out",
                    collapsed ? "max-w-0 overflow-hidden opacity-0" : "ml-3 max-w-[200px] opacity-100",
                )}>
                    <div className="flex items-center gap-2 whitespace-nowrap">
                        <p className="eyebrow">{t("sidebar.brand.caption")}</p>
                        <span className="pill-badge" data-testid="sidebar-brand-version" suppressHydrationWarning>
                            {versionBadge}
                        </span>
                    </div>
                </div>
            </div>
            <button
                type="button"
                aria-label={t(collapsed ? "sidebar.expand" : "sidebar.collapse")}
                aria-expanded={!collapsed}
                className="flex size-10 shrink-0 items-center justify-center rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] text-[color:var(--text-primary)] shadow-card transition hover:border-[color:var(--ui-border-strong)] hover:bg-[color:var(--ui-surface-hover)]"
                onClick={onToggle}
                data-testid="sidebar-toggle"
            >
                <ToggleIcon aria-hidden="true" className="size-4" />
            </button>
        </div>
    );
}

type SidebarNavProps = Readonly<{
    collapsed?: boolean;
    isSynced?: boolean;
    mobile?: boolean;
    pathname: string;
    language: LanguageCode;
    t: (key: string) => string;
    onNavigate?: () => void;
}>;

function NavigationLink({
    item,
    active,
    collapsed,
    isSynced,
    mobile,
    onNavigate,
    t,
}: Omit<SidebarNavProps, "pathname" | "language"> & { item: NavItem; active: boolean }) {
    const [intended, setIntended] = useState(false);
    const Icon = item.icon;
    const label = item.labelKey ? t(item.labelKey) : item.label;
    return (
        <Link
            href={item.href}
            prefetch={item.href !== "/chat2" && (isPriorityNavigation(item.href) || intended) ? null : false}
            onMouseEnter={() => setIntended(true)}
            onFocus={() => setIntended(true)}
            onTouchStart={() => setIntended(true)}
            onClick={onNavigate}
            title={label}
            aria-label={label}
            aria-current={active ? "page" : undefined}
            className={cn(
                "ui-nav-item flex w-full items-center rounded-2xl border text-sm font-medium",
                isSynced && "motion-safe:transition-all duration-300 ease-in-out",
                mobile ? "min-h-11" : "min-h-9",
                collapsed ? "justify-center px-0" : "gap-3 px-3 py-1.5",
                active
                    ? "border-[color:var(--primary)]/30 bg-gradient-to-r from-[color:var(--primary)]/10 to-transparent text-[color:var(--text-heading)] shadow-sm"
                    : "border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] text-[color:var(--text-primary)] hover:border-[color:var(--ui-border-strong)] hover:bg-[color:var(--ui-surface-hover)]",
            )}
        >
            <Icon aria-hidden="true" className={cn("h-4 w-4 shrink-0 transition-colors", active ? "text-[color:var(--primary)]" : "text-[color:var(--ui-muted)]")} />
            <span className={cn("min-w-0", isSynced && "motion-safe:transition-all duration-300", collapsed ? "max-w-0 overflow-hidden opacity-0" : "opacity-100")}>
                {label}
            </span>
        </Link>
    );
}

export function NavigationSection({ pathname, language, ...props }: SidebarNavProps) {
    const { primary, groups } = getSidebarNavigation(language);
    const groupedItems = groups.flatMap(group => group.items);
    const activeHref = activeSidebarRoute(pathname, [...primary, ...groupedItems]);
    const activeGroup = groups.find(group => group.items.some(item => item.href === activeHref))?.id;
    const renderLink = (item: NavItem) => (
        <NavigationLink key={item.href} item={item} active={item.href === activeHref} {...props} />
    );
    return (
        <nav aria-label={props.t("sidebar.modulesTitle")} className="space-y-2 py-1 [@media(max-height:48rem)]:space-y-0.5 [@media(max-height:48rem)]:py-0">
            <div className="space-y-1.5 [@media(max-height:48rem)]:space-y-0.5">{primary.map(renderLink)}</div>
            {props.collapsed ? (
                <div className="space-y-1.5">{groupedItems.map(renderLink)}</div>
            ) : (
                <Accordion.Root key={pathname} type="single" collapsible defaultValue={activeGroup ?? "models"} className="space-y-1 [@media(max-height:48rem)]:space-y-0.5">
                    {groups.map(({ id, icon: Icon, items }) => (
                        <Accordion.Item key={id} value={id}>
                            <Accordion.Header>
                                <Accordion.Trigger
                                    className={cn(
                                        "ui-nav-item group flex w-full items-center gap-2.5 rounded-xl border border-transparent px-3 py-1.5 text-left text-sm font-semibold hover:bg-[color:var(--ui-surface-hover)] motion-safe:transition-colors",
                                        props.mobile ? "min-h-11" : "min-h-9",
                                        activeGroup === id && "data-[state=closed]:border-[color:var(--primary)]/30 data-[state=closed]:text-[color:var(--primary)]",
                                    )}
                                >
                                    <Icon aria-hidden="true" className="size-4 shrink-0 text-[color:var(--ui-muted)]" />
                                    <span className="min-w-0 flex-1">{props.t(`sidebar.groups.${id}`)}</span>
                                    <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-[color:var(--ui-muted)] motion-safe:transition-transform group-data-[state=open]:rotate-90" />
                                </Accordion.Trigger>
                            </Accordion.Header>
                            <Accordion.Content className="sidebar-group-content overflow-hidden">
                                <div className="space-y-1 border-l border-[color:var(--ui-border)] pb-1 pl-2.5 ml-3 [@media(max-height:48rem)]:space-y-0.5 [@media(max-height:48rem)]:pb-0">
                                    {items.map(renderLink)}
                                </div>
                            </Accordion.Content>
                        </Accordion.Item>
                    ))}
                </Accordion.Root>
            )}
        </nav>
    );
}

export function SettingsLink({ pathname, language, ...props }: SidebarNavProps) {
    const { settings } = getSidebarNavigation(language);
    return settings ? <NavigationLink item={settings} active={Boolean(activeSidebarRoute(pathname, [settings]))} {...props} /> : null;
}

export function CostModeSection({
    costMode,
    costLoading,
    onToggle,
    t
}: Readonly<{
    costMode: { enabled: boolean; provider?: string } | null;
    costLoading: boolean;
    onToggle: () => void;
    t: (key: string) => string;
}>) {
    const canonicalProvider = canonicalRuntimeId(costMode?.provider ?? "");
    let toggleLabel = t("sidebar.cost.switchToPro");
    if (costLoading) {
        toggleLabel = t("sidebar.cost.switching");
    } else if (costMode?.enabled) {
        toggleLabel = t("sidebar.cost.switchToEco");
    }
    return (
        <section className="rounded-2xl card-shell bg-gradient-to-b from-emerald-500/5 to-transparent p-4 text-sm" data-testid="sidebar-cost-mode">
            <div className="flex items-start justify-between gap-3">
                <div>
                    <p className="eyebrow">{t("sidebar.cost.title")}</p>
                    <p className="text-lg font-semibold text-[color:var(--text-heading)]">
                        {costMode?.enabled ? t("sidebar.cost.pro") : t("sidebar.cost.eco")}
                    </p>
                    <p className="text-xs text-[color:var(--ui-muted)]">
                        {t("common.provider")}: {canonicalProvider || t("common.unknown")}
                    </p>
                </div>
                <Sparkles className="h-5 w-5 text-emerald-200" />
            </div>
            <Button
                className="mt-3 w-full justify-center"
                size="sm"
                variant={costMode?.enabled ? "warning" : "secondary"}
                disabled={costLoading}
                onClick={onToggle}
            >
                {toggleLabel}
            </Button>
        </section>
    );
}

export function AutonomySection({
    autonomyInfo,
    selectedAutonomy,
    autonomyLoading,
    onAutonomyChange,
    t
}: Readonly<{
    autonomyInfo: AutonomySnapshot;
    selectedAutonomy: string;
    autonomyLoading: number | null;
    onAutonomyChange: (level: number) => void;
    t: (key: string, values?: Record<string, string | number>) => string;
}>) {
    const selectId = useId();
    return (
        <section className="rounded-2xl card-shell bg-gradient-to-b from-violet-500/5 to-transparent p-4 text-sm" data-testid="sidebar-autonomy">
            <div className="flex items-start justify-between gap-3">
                <div>
                    <p className="eyebrow">{t("sidebar.autonomy.title")}</p>
                    <p className="text-lg font-semibold text-[color:var(--text-heading)]">{autonomyInfo.name}</p>
                    <p className="text-xs text-[color:var(--ui-muted)]">
                        {t("sidebar.autonomy.summary", { level: autonomyInfo.level ?? t("sidebar.autonomy.noData"), risk: autonomyInfo.risk })}
                    </p>
                </div>
                <Shield className="h-5 w-5 text-violet-200" />
            </div>
            <div className="mt-3">
                <label className="text-xs text-[color:var(--text-secondary)]" htmlFor={selectId}>
                    {t("sidebar.autonomy.selectLabel")}
                </label>
                <select
                    id={selectId}
                    data-testid="sidebar-autonomy-select"
                    className="mt-1 w-full rounded-xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] px-3 py-2 text-sm text-[color:var(--text-primary)] outline-none focus:border-violet-400 focus:ring-0"
                    value={selectedAutonomy}
                    onChange={(e) => onAutonomyChange(Number(e.target.value))}
                    disabled={autonomyLoading !== null}
                >
                    <option value="" disabled>
                        {autonomyInfo.level === null ? t("sidebar.autonomy.noData") : t("sidebar.autonomy.select")}
                    </option>
                    {AUTONOMY_LEVELS.map((level) => (
                        <option key={level} value={level}>
                            {t(`sidebar.autonomy.levels.${level}`)}
                        </option>
                    ))}
                </select>
            </div>
            <p className="mt-3 text-xs text-[color:var(--ui-muted)]">{autonomyInfo.description}</p>
        </section>
    );
}
