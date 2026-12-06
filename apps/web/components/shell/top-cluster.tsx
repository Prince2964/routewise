import type { Depot, MeResponse } from "@routewise/shared";
import { Building2 } from "lucide-react";

import { DemoBadge } from "@/components/shell/demo-badge";
import { DepotSelect } from "@/components/shell/depot-select";
import { MobileNav } from "@/components/shell/mobile-nav";
import { UserMenu } from "@/components/shell/user-menu";

/**
 * Top-right cluster: org name, depot select (#10) and user menu. Below 768px the menu button
 * for the slide-out navigation sits here too. A demo org's badge (#120) comes first.
 */
export function TopCluster({ me, depots }: { me: MeResponse; depots: Pick<Depot, "id" | "name">[] }) {
  return (
    <div className="flex items-center gap-2 rounded-xl bg-panel p-1.5 shadow-panel backdrop-blur-[16px]">
      {me.org.isDemo ? <DemoBadge /> : null}
      <MobileNav orgName={me.org.name} />
      <span
        data-testid="org-name"
        className="hidden items-center gap-1.5 px-2 text-sm font-medium text-muted-foreground sm:flex"
      >
        <Building2 aria-hidden className="size-4 shrink-0" />
        <span className="max-w-64 truncate whitespace-nowrap" title={me.org.name}>
          {me.org.name}
        </span>
      </span>
      <DepotSelect depots={depots} />
      <UserMenu me={me} />
    </div>
  );
}
