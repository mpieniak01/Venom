import type { ReactElement, ReactNode } from "react";
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from "@/components/ui/dialog";

export function SidebarStatusDialog({
  title,
  description,
  trigger,
  children,
}: Readonly<{
  title: string;
  description: string;
  trigger: ReactElement;
  children: ReactNode;
}>) {
  return (
    <Dialog>
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent
        className="max-h-[calc(100dvh_-_2rem)] !w-[calc(100%_-_2rem)] !max-w-sm overflow-y-auto overscroll-contain border-[color:var(--ui-border)] !bg-[color:var(--bg-panel)] text-[color:var(--text-primary)]"
      >
        <DialogTitle className="pr-8 text-[color:var(--text-heading)]">{title}</DialogTitle>
        <DialogDescription className="sr-only">{description}</DialogDescription>
        {children}
      </DialogContent>
    </Dialog>
  );
}
