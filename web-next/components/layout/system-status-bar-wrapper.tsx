import { SystemStatusBar } from "./system-status-bar";
import { fetchLayoutInitialData } from "@/lib/server-data";

export async function SystemStatusBarWrapper() {
    const layoutData = await fetchLayoutInitialData();

    const initialSystemStatus = {
        modelsUsage: layoutData.modelsUsage,
        tokenMetrics: layoutData.tokenMetrics,
        gitStatus: layoutData.gitStatus,
    };

    return <SystemStatusBar initialData={initialSystemStatus} />;
}

export function SystemStatusBarSkeleton() {
    return (
        <div className="pointer-events-none hidden lg:absolute lg:inset-x-0 lg:bottom-6 lg:z-30 lg:block lg:px-10 lg:pl-[calc(var(--sidebar-width)+2.5rem)] xl:px-12 xl:pl-[calc(var(--sidebar-width)+3rem)]">
            <div className="ui-status-bar ui-bar-placeholder mr-auto w-full max-w-[1320px] xl:max-w-[1536px] 2xl:max-w-[85vw] glass-panel px-5 py-4 h-[58px] shadow-2xl backdrop-blur-2xl animate-pulse">
                <div className="flex items-center justify-between">
                    <div className="h-4 w-1/2 rounded bg-[color:var(--ui-border)]" />
                    <div className="h-4 w-1/4 rounded bg-[color:var(--ui-border)]" />
                </div>
            </div>
        </div>
    );
}
