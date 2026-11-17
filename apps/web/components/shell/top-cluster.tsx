import type { MeResponse } from "@routewise/shared";
import { Building2 } from "lucide-react";

import { MobileNav } from "@/components/shell/mobile-nav";
import { UserMenu } from "@/components/shell/user-menu";

/**
 * Top-right cluster: org name and user menu. The depot select joins it in #10, when the depots
 * API exists. Below 768px the menu button for the slide-out navigation sits here too.
 */
export function TopCluster({ me }: { me: MeResponse }) {
  return (
    <div className="flex items-center gap-2 rounded-xl bg-panel p-1.5 shadow-panel backdrop-blur-[16px]">
      <MobileNav orgName={me.org.name} />
      <span
        data-testid="org-name"
        className="hidden items-center gap-1.5 px-2 text-sm font-medium text-muted-foreground sm:flex"
      >
        <Building2 aria-hidden className="size-4" />
        {me.org.name}
      </span>
      <UserMenu me={me} />
    </div>
  );
}
