"use client";

import { Menu } from "lucide-react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useState } from "react";

import { Logo } from "@/components/brand/logo";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { DEPOT_PARAM, withDepot } from "@/lib/depot-param";
import { NAV, SETTINGS, isActive } from "@/lib/nav";
import { cn } from "@/lib/utils";

/** Below 768px the dock becomes a slide-out menu. */
export function MobileNav({ orgName }: { orgName: string }) {
  const pathname = usePathname();
  const depot = useSearchParams().get(DEPOT_PARAM);
  const [open, setOpen] = useState(false);
  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <Button variant="ghost" size="icon" className="size-11 md:hidden" aria-label="Open menu">
          <Menu aria-hidden className="size-5" />
        </Button>
      </SheetTrigger>
      <SheetContent side="left" className="w-72 p-0">
        <div className="border-b border-border p-4">
          <SheetTitle className="sr-only">Menu</SheetTitle>
          <Logo size={28} />
          <p className="mt-2 text-xs text-muted-foreground">{orgName}</p>
        </div>
        <nav aria-label="Main" className="flex flex-col gap-1 p-2">
          {[...NAV, SETTINGS].map((item) => {
            const active = isActive(pathname, item.href);
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={withDepot(item.href, depot)}
                onClick={() => setOpen(false)}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex h-11 items-center gap-3 rounded-lg px-3 text-sm font-medium",
                  active ? "bg-brand-subtle text-brand" : "text-foreground hover:bg-accent",
                )}
              >
                <Icon aria-hidden className="size-5" />
                {item.label}
              </Link>
            );
          })}
        </nav>
      </SheetContent>
    </Sheet>
  );
}
