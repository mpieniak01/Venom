"use client";

import { usePathname } from "next/navigation";
import { ConversationAvatarControlSlot } from "@/components/avatar/conversation-avatar-controls";
import { cn } from "@/lib/utils";
import { useLanguage, useTranslation } from "@/lib/i18n";
import { AuthorSignature } from "./author-signature";
import { BrandSection, NavigationSection, SettingsLink } from "./sidebar-sections";
import { SidebarStatusDock } from "./sidebar-status-dock";
import { useSidebarWidth } from "./use-sidebar-logic";

export function Sidebar() {
  const pathname = usePathname();
  const t = useTranslation();
  const { language } = useLanguage();
  const { collapsed, toggleCollapsed, isSynced } = useSidebarWidth();
  const navigationProps = { pathname, language, t, collapsed, isSynced };

  return (
    <aside
      className={cn(
        "ui-sidebar group/sidebar glass-panel fixed inset-y-0 left-0 z-40 hidden flex-col border-r border-[color:var(--ui-border)] bg-[color:var(--bg-sidebar)] text-[color:var(--text-primary)] shadow-card lg:flex",
        isSynced && "motion-safe:transition-[width,padding] duration-300 ease-in-out",
        collapsed ? "w-24 px-3 py-4" : "w-72 px-5 py-4",
      )}
      data-testid="sidebar"
      data-collapsed={collapsed}
    >
      <BrandSection
        collapsed={collapsed}
        isSynced={isSynced}
        onToggle={toggleCollapsed}
        t={t}
      />

      <div
        className="mt-4 [@media(max-height:48rem)]:mt-2 min-h-0 flex-1 overflow-y-auto overscroll-contain [scrollbar-width:thin]"
        id="desktop-sidebar-navigation"
        data-testid="sidebar-navigation-scroll"
      >
        <NavigationSection {...navigationProps} />
      </div>

      <footer className="mt-2 shrink-0 space-y-2 border-t border-[color:var(--ui-border)] pt-2">
        <ConversationAvatarControlSlot placement="sidebar" />
        <SettingsLink {...navigationProps} />
        <SidebarStatusDock collapsed={collapsed} systemDetails={<AuthorSignature />} />
      </footer>
    </aside>
  );
}
