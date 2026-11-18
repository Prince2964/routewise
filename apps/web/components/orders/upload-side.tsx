"use client";

import type { OrderImport } from "@routewise/shared";

import { SidePanel } from "@/components/fleet/side-panel";
import { UploadPanel } from "@/components/orders/upload-panel";
import { useHrefWith } from "@/lib/use-href";

/** The upload card beside the table (a sheet on small screens). Open while ?upload= is set. */
export function UploadSide({
  open,
  job,
  defaultDate,
}: {
  open: boolean;
  job: OrderImport | null;
  defaultDate: string;
}) {
  const hrefWith = useHrefWith();
  return (
    <SidePanel
      open={open}
      title="Upload orders"
      description="Import a CSV or Excel file; addresses are pinned automatically."
      closeHref={hrefWith({ upload: null })}
    >
      {/* No key: the panel keeps its own state when the URL gains ?upload=<id> after an
          upload (a remount would close whatever the user just opened). */}
      {open ? <UploadPanel initial={job} defaultDate={defaultDate} /> : null}
    </SidePanel>
  );
}
