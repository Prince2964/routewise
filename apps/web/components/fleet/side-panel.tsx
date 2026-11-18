"use client";

import { useRouter } from "next/navigation";
import { useSyncExternalStore } from "react";

import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { cn } from "@/lib/utils";

const DESKTOP = "(min-width: 1024px)";

function subscribe(onChange: () => void): () => void {
  const mq = window.matchMedia(DESKTOP);
  mq.addEventListener("change", onChange);
  return () => mq.removeEventListener("change", onChange);
}

/** True at 1024px and wider. Renders as desktop on the server. */
export function useIsDesktop(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia(DESKTOP).matches,
    () => true,
  );
}

/**
 * The edit/detail card beside a list (design: a card next to the table, not an overlay).
 * Below 1024px it becomes a slide-over sheet; closing it goes to `closeHref`.
 */
export function SidePanel({
  open,
  title,
  description,
  closeHref,
  placeholder,
  showTitle = true,
  children,
}: {
  open: boolean;
  title: string;
  /** False when the content shows its own heading (the title still names the panel). */
  showTitle?: boolean;
  description?: string;
  closeHref: string;
  /** Shown in the card on desktop when nothing is selected. */
  placeholder?: React.ReactNode;
  children: React.ReactNode;
}) {
  const desktop = useIsDesktop();
  const router = useRouter();

  if (desktop) {
    if (!open && !placeholder) return null;
    return (
      <aside
        aria-label={open ? title : undefined}
        className={cn("rounded-xl bg-card p-6 shadow-card lg:sticky lg:top-6")}
      >
        {open ? (
          <>
            {showTitle ? (
              <>
                <h2 className="text-lg font-bold tracking-[-0.01em]">{title}</h2>
                {description ? (
                  <p className="mt-0.5 text-sm text-muted-foreground">{description}</p>
                ) : null}
              </>
            ) : null}
            <div className={showTitle ? "mt-5" : undefined}>{children}</div>
          </>
        ) : (
          placeholder
        )}
      </aside>
    );
  }

  return (
    <Sheet open={open} onOpenChange={(o) => (o ? undefined : router.push(closeHref))}>
      <SheetContent side="right" className="w-full overflow-y-auto p-6 sm:max-w-md">
        <SheetTitle className={showTitle ? "text-lg font-bold" : "sr-only"}>{title}</SheetTitle>
        {description ? (
          <SheetDescription className="-mt-1">{description}</SheetDescription>
        ) : (
          <SheetDescription className="sr-only">{title}</SheetDescription>
        )}
        <div className="mt-2">{children}</div>
      </SheetContent>
    </Sheet>
  );
}
