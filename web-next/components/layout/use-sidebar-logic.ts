import { useState, useCallback, useEffect, useMemo } from "react";
import {
    useAutonomyLevel,
    useCostMode,
    setAutonomy as apiSetAutonomy,
    setCostMode as apiSetCostMode
} from "@/hooks/use-api";
import {
    readSidebarStoredState,
    persistSidebarWidth,
    persistAutonomySnapshot,
    getAutonomyDetails,
    AutonomySnapshot
} from "./sidebar-helpers";

export function useSidebarWidth() {
    const [collapsed, setCollapsed] = useState<boolean | null>(null);
    const [isSynced, setIsSynced] = useState(false);

    useEffect(() => {
        const frame = globalThis.requestAnimationFrame(() => {
            const { collapsed: storedCollapsed } = readSidebarStoredState();
            setCollapsed((value) => value ?? storedCollapsed ?? false);
        });
        const timer = setTimeout(() => setIsSynced(true), 100);
        return () => {
            globalThis.cancelAnimationFrame(frame);
            clearTimeout(timer);
        };
    }, []);

    useEffect(() => {
        if (collapsed !== null) persistSidebarWidth(collapsed);
    }, [collapsed]);

    return {
        collapsed: collapsed ?? false,
        isSynced,
        toggleCollapsed: () => setCollapsed((value) => !value),
    };
}

export function useSidebarControls(t: (key: string, options?: Record<string, string | number>) => string) {
    const { data: costMode, refresh: refreshCost } = useCostMode(15000);
    const { data: autonomy, refresh: refreshAutonomy } = useAutonomyLevel(20000);

    const [costLoading, setCostLoading] = useState(false);
    const [autonomyLoading, setAutonomyLoading] = useState<number | null>(null);
    const [costMessage, setCostMessage] = useState<string | null>(null);
    const [autonomyMessage, setAutonomyMessage] = useState<string | null>(null);
    const [selectedAutonomy, setSelectedAutonomy] = useState<string>("");
    const [localAutonomy, setLocalAutonomy] = useState<AutonomySnapshot | null>(null);

    const resolveAutonomyDetails = useCallback(
        (level: number | null) => {
            if (level === null || level === undefined) return null;
            const details = getAutonomyDetails(level);
            if (!details) return null;
            return {
                level,
                name: details.name,
                risk: t(`sidebar.autonomy.risks.${details.riskKey}`),
                description: t(`sidebar.autonomy.descriptions.${details.descriptionKey}`),
            };
        },
        [t],
    );

    const autonomyInfo = useMemo(() => {
        if (autonomy) {
            return {
                level: autonomy.current_level,
                name: autonomy.current_level_name,
                risk: autonomy.risk_level,
                description: autonomy.description,
            };
        }
        if (localAutonomy) return localAutonomy;

        const fallbackLevel = selectedAutonomy ? Number(selectedAutonomy) : null;
        return (
            resolveAutonomyDetails(fallbackLevel) ?? {
                level: null,
                name: t("sidebar.autonomy.noData"),
                risk: "n/a",
                description: t("sidebar.autonomy.offline"),
            }
        );
    }, [autonomy, localAutonomy, selectedAutonomy, resolveAutonomyDetails, t]);

    const handleCostToggle = async () => {
        const targetState = !(costMode?.enabled ?? false);
        if (
            targetState &&
            globalThis.window !== undefined &&
            !globalThis.window.confirm(t("sidebar.messages.costConfirm"))
        ) {
            setCostMessage(t("sidebar.messages.costCancelled"));
            return;
        }
        setCostLoading(true);
        setCostMessage(null);
        try {
            await apiSetCostMode(targetState);
            void refreshCost();
            setCostMessage(
                t("sidebar.messages.costSuccess", {
                    mode: targetState ? t("sidebar.cost.pro") : t("sidebar.cost.eco"),
                }),
            );
        } catch (error) {
            setCostMessage(error instanceof Error ? error.message : t("sidebar.messages.costError"));
        } finally {
            setCostLoading(false);
        }
    };

    const handleAutonomyChange = async (level: number) => {
        if (autonomy?.current_level === level) return;
        const prevLevel = selectedAutonomy;
        setSelectedAutonomy(String(level));
        setAutonomyLoading(level);
        setAutonomyMessage(null);
        try {
            await apiSetAutonomy(level);
            void refreshAutonomy();
            setAutonomyMessage(t("sidebar.messages.autonomySuccess", { level }));
        } catch (error) {
            setSelectedAutonomy(prevLevel);
            const fallback = resolveAutonomyDetails(level);
            if (fallback) {
                setLocalAutonomy(fallback);
                persistAutonomySnapshot(fallback);
            }
            setAutonomyMessage(error instanceof Error ? error.message : t("sidebar.messages.autonomyError"));
        } finally {
            setAutonomyLoading(null);
        }
    };

    useEffect(() => {
        const storedState = readSidebarStoredState();
        if (storedState.autonomySnapshot) {
            setLocalAutonomy(storedState.autonomySnapshot);
            setSelectedAutonomy(String(storedState.autonomySnapshot.level));
        }
    }, []);

    useEffect(() => {
        if (!autonomy) return;
        const detailsComp = resolveAutonomyDetails(autonomy.current_level);
        const snapshot: AutonomySnapshot = {
            level: autonomy.current_level,
            name: autonomy.current_level_name,
            risk: autonomy.risk_level,
            description: autonomy.description ?? detailsComp?.description ?? "AutonomyGate",
        };
        setLocalAutonomy(snapshot);
        setSelectedAutonomy(String(autonomy.current_level));
        persistAutonomySnapshot(snapshot);
    }, [autonomy, resolveAutonomyDetails]);

    return {
        costMode,
        costLoading,
        handleCostToggle,
        autonomyInfo,
        selectedAutonomy,
        autonomyLoading,
        handleAutonomyChange,
        costMessage,
        autonomyMessage,
    };
}
