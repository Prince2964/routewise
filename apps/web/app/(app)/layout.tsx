import { DEMO_STRIP, DemoBanner } from "@/components/shell/demo-badge";
import { IconDock } from "@/components/shell/icon-dock";
import { requireSession } from "@/lib/session";

// Every console page: verified session (redirects otherwise) + the icon dock. A demo org's
// banner (#120) is a strip above everything; `--demo-strip` (its height) moves the dock and the
// layouts' full-height boxes down by as much.
export default async function AppLayout({ children }: { children: React.ReactNode }) {
  const me = await requireSession();
  const demo = me.org.isDemo;
  return (
    <div className={demo ? DEMO_STRIP : undefined}>
      {demo ? <DemoBanner /> : null}
      <IconDock />
      {children}
    </div>
  );
}
