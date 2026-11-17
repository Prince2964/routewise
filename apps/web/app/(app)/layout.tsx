import { IconDock } from "@/components/shell/icon-dock";
import { requireSession } from "@/lib/session";

// Every console page: verified session (redirects otherwise) + the icon dock.
export default async function AppLayout({ children }: { children: React.ReactNode }) {
  await requireSession();
  return (
    <>
      <IconDock />
      {children}
    </>
  );
}
