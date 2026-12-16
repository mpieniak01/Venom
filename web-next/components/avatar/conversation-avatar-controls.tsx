"use client";

import { createContext, lazy, useContext, useMemo, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ScanFace } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useTranslation } from "@/lib/i18n";
import { cn } from "@/lib/utils";

export const LazyConversationAvatar = lazy(() => import("./conversation-avatar")
  .then(module => ({ default: module.ConversationAvatar })));

type ToggleProps = Readonly<{ visible: boolean; onToggle: () => void }>;
type Placement = "sidebar" | "mobile";

const ConversationAvatarSlots = createContext<{
  sidebar: HTMLDivElement | null;
  mobile: HTMLDivElement | null;
  setSidebar: (element: HTMLDivElement | null) => void;
  setMobile: (element: HTMLDivElement | null) => void;
} | null>(null);

export function ConversationAvatarControlSlots({ children }: Readonly<{ children: ReactNode }>) {
  const [sidebar, setSidebar] = useState<HTMLDivElement | null>(null);
  const [mobile, setMobile] = useState<HTMLDivElement | null>(null);
  const slots = useMemo(() => ({ sidebar, mobile, setSidebar, setMobile }), [sidebar, mobile]);
  return <ConversationAvatarSlots.Provider value={slots}>{children}</ConversationAvatarSlots.Provider>;
}

export function ConversationAvatarControlSlot({ placement }: Readonly<{ placement: Placement }>) {
  const slots = useContext(ConversationAvatarSlots);
  if (!slots) return null;
  return (
    <div
      ref={placement === "sidebar" ? slots.setSidebar : slots.setMobile}
      className={placement === "sidebar" ? "empty:hidden" : "shrink-0 empty:hidden lg:hidden"}
      data-testid={`conversation-avatar-control-${placement}`}
    />
  );
}

export function ConsoleAvatarToggle(props: ToggleProps) {
  const slots = useContext(ConversationAvatarSlots);
  if (!slots) return <ConversationAvatarToggle {...props} />;

  return (
    <>
      {slots.sidebar && createPortal(<ConversationAvatarToggle {...props} placement="sidebar" />, slots.sidebar)}
      {slots.mobile && createPortal(<ConversationAvatarToggle {...props} placement="mobile" />, slots.mobile)}
    </>
  );
}

export function ConversationAvatarToggle({ visible, onToggle, placement }: ToggleProps & Readonly<{
  placement?: Placement;
}>) {
  const t = useTranslation();
  const label = t(visible ? "avatar.conversationHide" : "avatar.conversationExpand");
  return (
    <Button
      type="button"
      size="xs"
      variant="outline"
      aria-expanded={visible}
      title={placement ? label : undefined}
      aria-label={placement ? label : undefined}
      onClick={onToggle}
      className={cn(
        placement === "sidebar" && "min-h-9 w-full gap-3 rounded-2xl px-3 text-sm group-data-[collapsed=true]/sidebar:justify-center",
        placement === "mobile" && "size-11 justify-center p-0",
      )}
    >
      <ScanFace className={cn("shrink-0", placement ? "size-4" : "mr-1.5 size-3.5")} aria-hidden="true" />
      <span className={cn(
        placement === "sidebar" && "group-data-[collapsed=true]/sidebar:sr-only",
        placement === "mobile" && "sr-only",
      )}>
        {label}
      </span>
    </Button>
  );
}
