import { BrainHome } from "./brain-home";
import { EMPTY_BRAIN_INITIAL_DATA } from "@/lib/server-data";

export function BrainWrapper() {
    return <BrainHome initialData={EMPTY_BRAIN_INITIAL_DATA} />;
}

export function BrainSkeleton() {
    return (
        <div className="space-y-6 animate-pulse">
            <div className="h-10 w-1/4 rounded bg-white/5" />
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-4">
                <div className="console-box lg:col-span-3 h-[700px] rounded border border-white/10 bg-black/20" />
                <div className="space-y-6">
                    <div className="console-box h-[340px] rounded border border-white/10 bg-black/20" />
                    <div className="console-box h-[340px] rounded border border-white/10 bg-black/20" />
                </div>
            </div>
        </div>
    );
}
