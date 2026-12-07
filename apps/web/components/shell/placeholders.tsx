import type { LucideIcon } from "lucide-react";

import { EmptyState } from "@/components/rw/empty-state";
import { FloatingPanel } from "@/components/rw/floating-panel";
import { PageHeader } from "@/components/rw/page-header";

type Props = { title: string; subtitle?: string; icon: LucideIcon; empty: string; hint: string };

/** Content-layout section placeholder: page header + one empty-state card. */
export function ContentPlaceholder({ title, subtitle, icon, empty, hint }: Props) {
  return (
    <>
      <PageHeader title={title} subtitle={subtitle} />
      <section className="mt-6 rounded-xl bg-card shadow-card">
        <EmptyState icon={icon} title={empty} description={hint} />
      </section>
    </>
  );
}

/** Map-layout section placeholder: title block top-left, one floating empty-state panel. */
export function MapPlaceholder({ title, subtitle, icon, empty, hint }: Props) {
  return (
    <div className="flex h-full flex-col">
      <div className="pr-[var(--cluster-space)]">
        <h1 className="text-[26px] leading-8 font-extrabold tracking-[-0.02em]">{title}</h1>
        {subtitle ? <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p> : null}
      </div>
      <div className="flex flex-1 items-center justify-center">
        <FloatingPanel className="w-full max-w-md">
          <EmptyState icon={icon} title={empty} description={hint} />
        </FloatingPanel>
      </div>
    </div>
  );
}

/** "Tue, 18 Nov · 14:20 IST" in India time, whatever the server's timezone. */
export function istNow(date = new Date()): string {
  const day = new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    weekday: "short",
    day: "numeric",
    month: "short",
  }).format(date);
  const time = new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(date);
  return `${day} · ${time} IST`;
}
