import {
    Command,
    BugPlay,
    Brain,
    Radar,
    Layers,
    Workflow,
    Gauge,
    GraduationCap,
    Settings,
    Radio,
    ScanFace,
    MessagesSquare,
    FlaskConical,
    Bot,
    HousePlug,
    type LucideIcon,
} from "lucide-react";
import { getEnabledOptionalModuleNavItems } from "@/lib/generated/optional-modules.generated";
import type { LanguageCode } from "@/lib/i18n";

export type NavItem = {
    href: string;
    label: string;
    labelKey?: string;
    labels?: Partial<Record<LanguageCode, string>>;
    icon: LucideIcon;
    featureFlagEnv?: string;
};

export const coreNavItems: NavItem[] = [
    { href: "/", label: "Kokpit", labelKey: "sidebar.nav.cockpit", icon: Command },
    { href: "/voice", label: "Głos", labelKey: "sidebar.nav.voice", icon: Radio },
    { href: "/avatar", label: "Awatar", labelKey: "sidebar.nav.avatar", icon: ScanFace },
    { href: "/inspector", label: "Inspektor", labelKey: "sidebar.nav.inspector", icon: BugPlay },
    { href: "/inspector/model-introspection", label: "Introspekcja modelu", labelKey: "sidebar.nav.modelIntrospection", icon: Radar },
    { href: "/brain", label: "Graf wiedzy", labelKey: "sidebar.nav.brain", icon: Brain },
    { href: "/models", label: "Przeglad modeli", labelKey: "sidebar.nav.models", icon: Layers },
    { href: "/workflow-control", label: "Workflow", labelKey: "sidebar.nav.workflowControl", icon: Workflow },
    { href: "/benchmark", label: "Benchmark", labelKey: "sidebar.nav.benchmark", icon: Gauge },
    { href: "/config", label: "Konfiguracja", labelKey: "sidebar.nav.config", icon: Settings },
];

const optionalIcons: Record<string, LucideIcon> = {
    "/academy": GraduationCap,
    "/cooperation-lab": FlaskConical,
    "/rider": Bot,
    "/smart-life": HousePlug,
};

const chatItem: NavItem = { href: "/chat2", label: "Chat 2.0", labelKey: "sidebar.nav.chat", icon: MessagesSquare };

function optionalNavItems(): NavItem[] {
    return getEnabledOptionalModuleNavItems().map((item) => ({
        href: item.href,
        label: item.label,
        labels: item.labels,
        icon: optionalIcons[item.href] ?? item.icon ?? Settings,
        featureFlagEnv: item.featureFlagEnv,
    }));
}

export function getNavigationItems(language: LanguageCode = "pl"): NavItem[] {
    const localizedOptional = optionalNavItems().map((item) => ({
        ...item,
        label: item.labels?.[language] ?? item.label,
    }));
    return [...coreNavItems, ...localizedOptional];
}

const sidebarGroups = [
    { id: "models", icon: Layers, routes: ["/models", "/academy", "/benchmark", "/cooperation-lab"] },
    { id: "analysis", icon: Radar, routes: ["/inspector", "/inspector/model-introspection", "/brain"] },
    { id: "automation", icon: Workflow, routes: ["/smart-life", "/vision", "/rider"] },
] as const;

export function getSidebarNavigation(language: LanguageCode) {
    const items = getNavigationItems(language);
    const byRoute = new Map(items.map(item => [item.href, item]));
    const select = (routes: readonly string[]) => routes.flatMap(route => byRoute.get(route) ?? []);
    const primaryRoutes = ["/", "/voice", "/avatar"];
    const primary = select(primaryRoutes);
    if (process.env.NEXT_PUBLIC_FEATURE_CHAT2 === "true") primary.unshift(chatItem);
    const settings = byRoute.get("/config");
    const assigned = new Set([...primaryRoutes, "/config", "/workflow-control", ...sidebarGroups.flatMap(group => [...group.routes])]);
    const remaining = items.filter(item => !assigned.has(item.href));
    const groups = sidebarGroups.map(({ id, icon, routes }) => ({
        id,
        icon,
        items: id === "automation"
            ? [...select(routes), ...remaining, ...select(["/workflow-control"])]
            : select(routes),
    }));
    return { primary, groups, settings };
}

export function activeSidebarRoute(pathname: string, items: NavItem[]): string | undefined {
    if (items.some(item => item.href === pathname)) return pathname;
    return items.reduce<string | undefined>((current, item) => (
        item.href !== "/" && pathname.startsWith(`${item.href}/`) && item.href.length > (current?.length ?? 0)
            ? item.href
            : current
    ), undefined);
}

export const AUTONOMY_LEVELS = [0, 10, 20, 30, 40];

export const getAutonomyDetails = (level: number) => {
    const detailsMap: Record<number, { name: string; riskKey: string; descriptionKey: string }> = {
        0: { name: "ISOLATED", riskKey: "zero", descriptionKey: "0" },
        10: { name: "CONNECTED", riskKey: "low", descriptionKey: "10" },
        20: { name: "FUNDED", riskKey: "medium", descriptionKey: "20" },
        30: { name: "BUILDER", riskKey: "high", descriptionKey: "30" },
        40: { name: "ROOT", riskKey: "critical", descriptionKey: "40" },
    };
    return detailsMap[level];
};

export type AutonomySnapshot = {
    level: number | null;
    name: string;
    risk: string;
    description: string;
};

export type SidebarStoredState = {
    collapsed: boolean | null;
    autonomySnapshot: AutonomySnapshot | null;
};

export const readSidebarStoredState = (): SidebarStoredState => {
    if (globalThis.window === undefined) {
        return { collapsed: null, autonomySnapshot: null };
    }

    const storedCollapsed = globalThis.window.localStorage.getItem("sidebar-collapsed");
    const storedAutonomy = globalThis.window.localStorage.getItem("sidebar-autonomy");
    let autonomySnapshot: AutonomySnapshot | null = null;

    if (storedAutonomy) {
        try {
            autonomySnapshot = JSON.parse(storedAutonomy) as AutonomySnapshot;
        } catch {
            autonomySnapshot = null;
        }
    }

    return {
        collapsed: storedCollapsed ? storedCollapsed === "true" : null,
        autonomySnapshot,
    };
};

export const persistSidebarWidth = (collapsed: boolean) => {
    if (globalThis.window === undefined) return;
    globalThis.window.localStorage.setItem("sidebar-collapsed", String(collapsed));
    const root = document.documentElement;
    if (!root) return;

    const styles = getComputedStyle(root);
    const expandedWidth = styles.getPropertyValue("--sidebar-width-expanded").trim() || "18rem";
    const collapsedWidth = styles.getPropertyValue("--sidebar-width-collapsed").trim() || "6rem";
    root.style.setProperty("--sidebar-width", collapsed ? collapsedWidth : expandedWidth);
};

export const persistAutonomySnapshot = (snapshot: AutonomySnapshot) => {
    if (globalThis.window === undefined) return;
    globalThis.window.localStorage.setItem("sidebar-autonomy", JSON.stringify(snapshot));
};
