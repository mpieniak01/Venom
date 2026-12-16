"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ScanFace, SlidersHorizontal } from "lucide-react";
import { SectionHeading } from "@/components/ui/section-heading";
import { useTranslation } from "@/lib/i18n";
import { getThemeTabClass, THEME_TAB_BAR_CLASS } from "@/lib/theme-ui";
import { cn } from "@/lib/utils";

const sections = [
  { href: "/avatar", label: "avatar.navigation.studio", Icon: ScanFace },
  { href: "/avatar/kreator", label: "avatar.navigation.creator", Icon: SlidersHorizontal },
] as const;

export function AvatarNavigation() {
  const pathname = usePathname();
  const t = useTranslation();

  return (
    <header className="space-y-6">
      <SectionHeading
        eyebrow={t("avatar.header.eyebrow")}
        title={t("avatar.title")}
        description={<span className="text-[color:var(--text-primary)]">{t("avatar.header.description")}</span>}
        as="h1"
        size="lg"
        rightSlot={<ScanFace className="page-heading-icon" aria-hidden="true" />}
      />
      <nav aria-label={t("avatar.navigation.label")} className={THEME_TAB_BAR_CLASS}>
        {sections.map(({ href, label, Icon }) => {
          const active = pathname === href;
          return (
            <Link
              key={href}
              href={href}
              aria-current={active ? "page" : undefined}
              className={cn("ui-nav-item inline-flex items-center font-sans transition-colors", getThemeTabClass(active))}
            >
              <Icon className="size-4 shrink-0" aria-hidden="true" />
              {t(label)}
            </Link>
          );
        })}
      </nav>
    </header>
  );
}
