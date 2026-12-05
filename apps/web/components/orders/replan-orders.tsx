"use client";

import type { Order } from "@routewise/shared";
import { CalendarClock, XCircle } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { cancelOrders, replanOrders } from "@/app/(app)/(content)/orders/actions";
import { OrdersTable } from "@/components/orders/orders-table";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatDay, plural } from "@/lib/format";
import { runAction } from "@/lib/run-action";

/** Carried-over and failed orders (#80): tick some, then move them to a delivery date (they
 * become unplanned orders of that day, for its plan to pick up) or cancel them. */
export function ReplanOrders({
  orders,
  today,
  reviewHrefs,
  selectedId,
}: {
  orders: Order[];
  today: string;
  /** Each order's pin-review link (functions can't cross from the server page). */
  reviewHrefs?: Record<string, string>;
  selectedId?: string | null;
}) {
  const router = useRouter();
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [date, setDate] = useState(today);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Only orders still on the page count (the list changes after an action).
  const ids = orders.filter((o) => selected.has(o.id)).map((o) => o.id);
  const n = ids.length;

  function toggle(id: string) {
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAll() {
    setSelected((s) => (orders.every((o) => s.has(o.id)) ? new Set() : new Set(orders.map((o) => o.id))));
  }

  async function run(kind: "move" | "cancel") {
    setBusy(true);
    setError(null);
    try {
      const result = await runAction(() => (kind === "move" ? replanOrders(ids, date) : cancelOrders(ids)));
      if (!result.ok) {
        setError(result.fieldErrors?.deliveryDate ?? result.message);
        return;
      }
      toast.success(
        kind === "move"
          ? `${plural(result.data.updated, "order")} moved to ${formatDay(date)}`
          : `${plural(result.data.updated, "order")} cancelled`,
      );
      setSelected(new Set());
      router.refresh();
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div
        className="flex flex-wrap items-center gap-3 border-b border-border px-5 py-3"
        role="group"
        aria-label="Replan selected orders"
        data-testid="replan-bar"
      >
        <span className="text-sm font-medium tabular-nums" aria-live="polite">
          {n ? `${plural(n, "order")} selected` : "Select orders to move or cancel"}
        </span>
        <span className="flex items-center gap-2">
          <label htmlFor="replan-date" className="text-sm text-muted-foreground">
            Move to
          </label>
          <Input
            id="replan-date"
            type="date"
            min={today}
            value={date}
            onChange={(e) => setDate(e.target.value)}
            className="h-9 w-40 bg-card"
          />
          <Button type="button" size="sm" disabled={!n || busy || !date || date < today} onClick={() => run("move")}>
            <CalendarClock aria-hidden />
            Move
          </Button>
        </span>
        <AlertDialog>
          <AlertDialogTrigger asChild>
            <Button type="button" size="sm" variant="ghost" disabled={!n || busy} className="text-destructive hover:text-destructive">
              <XCircle aria-hidden />
              Cancel orders
            </Button>
          </AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Cancel {plural(n, "order")}?</AlertDialogTitle>
              <AlertDialogDescription>
                They won&apos;t be planned or delivered. Upload them again if the customer still wants them.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Keep them</AlertDialogCancel>
              <AlertDialogAction
                disabled={busy}
                className="bg-destructive text-white hover:bg-destructive/90"
                onClick={() => run("cancel")}
              >
                Cancel {plural(n, "order")}
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
        {error ? (
          <p role="alert" className="w-full text-sm text-status-failed">
            {error}
          </p>
        ) : null}
      </div>
      <OrdersTable
        orders={orders}
        reviewHref={reviewHrefs ? (o) => reviewHrefs[o.id] : undefined}
        selectedId={selectedId}
        selection={{ selected, onToggle: toggle, onToggleAll: toggleAll }}
      />
    </>
  );
}
