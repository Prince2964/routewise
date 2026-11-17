"use client";

import type { MeResponse } from "@routewise/shared";
import { ChevronDown, LogOut } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { postJson } from "@/lib/client-api";
import { ROLE_LABEL } from "@/lib/roles";

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const first = parts[0]?.[0] ?? "";
  const last = parts.length > 1 ? parts[parts.length - 1][0] : "";
  return (first + last).toUpperCase();
}

export function UserMenu({ me }: { me: MeResponse }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);

  async function logOut() {
    setBusy(true);
    const res = await postJson("/api/auth/logout", {}).catch(() => null);
    if (res?.ok) {
      router.replace("/login");
      router.refresh();
    } else {
      setBusy(false);
      toast.error("Couldn't log out. Refresh the page and try again.");
    }
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        data-testid="user-menu"
        className="flex items-center gap-2 rounded-lg py-1 pr-2 pl-1 hover:bg-accent"
      >
        {/* Named by its text (WCAG 2.5.3): the name is visible from lg, screen-reader-only below. */}
        <span className="sr-only lg:hidden">{me.user.name}</span>
        <Avatar aria-hidden className="size-8">
          <AvatarFallback className="bg-brand text-xs font-semibold text-white">
            {initials(me.user.name)}
          </AvatarFallback>
        </Avatar>
        <span className="hidden text-left leading-tight lg:block">
          <span className="block text-sm font-medium">{me.user.name}</span>
          <span className="block text-xs text-muted-foreground">{ROLE_LABEL[me.user.role]}</span>
        </span>
        <ChevronDown aria-hidden className="size-4 text-muted-foreground" />
      </DropdownMenuTrigger>
      {/* Opens below the trigger; never covers page content (design/README.md). */}
      <DropdownMenuContent align="end" sideOffset={8} className="w-60">
        <DropdownMenuLabel className="font-normal">
          <span className="block text-sm font-semibold">{me.user.name}</span>
          {me.user.email ? (
            <span className="block truncate text-xs text-muted-foreground">{me.user.email}</span>
          ) : null}
          <span className="mt-2 inline-block rounded-md bg-brand-subtle px-2 py-0.5 text-xs font-medium text-brand">
            {ROLE_LABEL[me.user.role]}
          </span>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          disabled={busy}
          onSelect={(e) => {
            e.preventDefault();
            void logOut();
          }}
          className="text-destructive focus:text-destructive"
        >
          <LogOut aria-hidden className="text-destructive" />
          Log out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
