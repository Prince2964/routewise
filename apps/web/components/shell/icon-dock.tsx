"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";

import { LogoMark } from "@/components/brand/logo";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { DEPOT_PARAM, withDepot } from "@/lib/depot-param";
import { NAV, SETTINGS, isActive, type NavItem } from "@/lib/nav";
import { cn } from "@/lib/utils";

function DockLink({ item, pathname, depot }: { item: NavItem; pathname: string; depot: string | null }) {
  const active = isActive(pathname, item.href);
  const Icon = item.icon;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Link
          href={withDepot(item.href, depot)}
          aria-label={item.label}
          aria-current={active ? "page" : undefined}
          className={cn(
            "flex size-10 items-center justify-center rounded-lg text-muted-foreground transition-colors",
            "hover:bg-accent hover:text-foreground",
            active && "bg-brand-subtle text-brand hover:bg-brand-subtle hover:text-brand",
          )}
        >
          <Icon aria-hidden className="size-5" strokeWidth={active ? 2.25 : 1.75} />
        </Link>
      </TooltipTrigger>
      <TooltipContent side="right">{item.label}</TooltipContent>
    </Tooltip>
  );
}

/** Slim floating icon dock (56px), left edge, on every console page. Hidden below md. */
export function IconDock() {
  const pathname = usePathname();
  const depot = useSearchParams().get(DEPOT_PARAM);
  return (
    <nav
      aria-label="Main"
      className="fixed top-[calc(var(--demo-strip,0px)+1rem)] bottom-4 left-4 z-40 hidden w-14 flex-col items-center rounded-xl bg-panel py-3 shadow-panel backdrop-blur-[16px] md:flex"
    >
      <Link href={withDepot("/live-ops", depot)} aria-label="RouteWise home" className="mb-4 rounded-lg">
        <LogoMark size={32} />
      </Link>
      <ul className="flex flex-col items-center gap-1">
        {NAV.map((item) => (
          <li key={item.href}>
            <DockLink item={item} pathname={pathname} depot={depot} />
          </li>
        ))}
      </ul>
      <div className="mt-auto">
        <DockLink item={SETTINGS} pathname={pathname} depot={depot} />
      </div>
    </nav>
  );
}
