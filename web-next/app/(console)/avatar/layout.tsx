import type { ReactNode } from "react";
import { AvatarNavigation } from "@/components/avatar/avatar-navigation";

export default function AvatarLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <div className="@container/avatar min-w-0 space-y-6 pb-10">
      <AvatarNavigation />
      {children}
    </div>
  );
}
