"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { HelpCircle, Settings2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Gemma4RuntimeControl } from "@/components/gemma4/gemma4-runtime-control";
import { useTranslation } from "@/lib/i18n";

export function CockpitChatTools({
  sessionId,
  memoryBusy,
  onResetContext,
  onClearSession,
  onClearGlobal,
  showGemmaControls,
  assistantModels,
  runtimeLogPath,
  runtimePidPath,
  children,
}: Readonly<{
  sessionId: string;
  memoryBusy: boolean;
  onResetContext: () => void;
  onClearSession: () => void;
  onClearGlobal: () => void;
  showGemmaControls: boolean;
  assistantModels?: string[];
  runtimeLogPath?: string | null;
  runtimePidPath?: string | null;
  children?: ReactNode;
}>) {
  const t = useTranslation();
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button type="button" size="xs" variant="outline" className="min-h-11 shrink-0 gap-1.5 lg:min-h-8" data-testid="cockpit-chat-tools" aria-label={t("cockpit.engine.tools")}>
          <Settings2 aria-hidden className="size-4" />
          {t("cockpit.engine.toolsButton")}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[calc(100dvh_-_2rem)] !w-[calc(100%_-_2rem)] !max-w-2xl overflow-y-auto overscroll-contain p-4 sm:p-6">
        <DialogTitle className="pr-8">{t("cockpit.engine.tools")}</DialogTitle>
        <DialogDescription className="sr-only">{t("cockpit.engine.tools")}</DialogDescription>
        <div className="min-w-0 space-y-3 text-xs">
          <Link href="/docs/llm-models" className="inline-flex items-center gap-1.5 underline underline-offset-2">
            <HelpCircle aria-hidden className="size-4" />
            {t("cockpit.engine.modelsHelp")}
          </Link>
          {sessionId && <p className="break-all text-hint">{t("cockpit.engine.sessionId")} · {sessionId}</p>}
          <div className="flex flex-wrap gap-1.5">
            <Button type="button" size="xs" variant="outline" className="min-h-11 lg:min-h-8" disabled={memoryBusy || !sessionId} onClick={onResetContext}>
              {t("cockpit.engine.resetContext")}
            </Button>
            <Button type="button" size="xs" variant="outline" className="min-h-11 lg:min-h-8" disabled={memoryBusy || !sessionId} onClick={onClearSession}>
              {t("cockpit.engine.clearSession")}
            </Button>
            <Button type="button" size="xs" variant="outline" className="min-h-11 lg:min-h-8" disabled={memoryBusy} onClick={onClearGlobal}>
              {t("cockpit.engine.clearGlobal")}
            </Button>
          </div>
          {children}
          {showGemmaControls && (
            <>
              <Gemma4RuntimeControl variant="cockpit" assistantModels={assistantModels ?? []} />
              {runtimeLogPath && <p className="break-all text-hint">{t("cockpit.engine.logPath")} · {runtimeLogPath}</p>}
              {runtimePidPath && <p className="break-all text-hint">{t("cockpit.engine.pidPath")} · {runtimePidPath}</p>}
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
