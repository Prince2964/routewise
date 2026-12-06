import type { CarriedOverFrom, Order } from "@routewise/shared";
import Link from "next/link";

import { OrderStatusBadge, PinBadge } from "@/components/orders/badges";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDay, formatRupees, maskPhone, timeWindow } from "@/lib/format";
import { cn } from "@/lib/utils";

/** Orders for the day. Phones are masked here (personal data); the full number is in the
 * order's detail. The Route column names the order's route in its current plan, links to it in
 * the planner, and says where a carried-over or failed order was left (#80). */
const REVIEW = new Set(["low_confidence", "pincode_fallback", "failed"]);

/** Ticking rows for a bulk action (#80: move to a date, cancel). */
export type RowSelection = {
  selected: ReadonlySet<string>;
  onToggle: (id: string) => void;
  onToggleAll: () => void;
};

/** "Thu, 4 Dec · DL-1LA-4501 · Suresh Yadav" */
export function carriedOverText(c: CarriedOverFrom): string {
  return [formatDay(c.date), c.vehicle, c.driver].filter(Boolean).join(" · ");
}

export function OrdersTable({
  orders,
  reviewHref,
  selectedId,
  selection,
}: {
  orders: Order[];
  /** Where a flagged pin's badge links to (the review card). */
  reviewHref?: (order: Order) => string;
  selectedId?: string | null;
  selection?: RowSelection;
}) {
  const all = selection ? orders.length > 0 && orders.every((o) => selection.selected.has(o.id)) : false;
  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          {selection ? (
            <TableHead className="w-10 pl-5">
              <input
                type="checkbox"
                aria-label="Select all orders on this page"
                checked={all}
                onChange={selection.onToggleAll}
                className="size-4 accent-brand"
              />
            </TableHead>
          ) : null}
          <TableHead className={cn(!selection && "pl-5")}>Order</TableHead>
          <TableHead>Customer</TableHead>
          <TableHead>Address</TableHead>
          <TableHead>Window</TableHead>
          <TableHead className="text-right">Units</TableHead>
          <TableHead className="text-right">COD</TableHead>
          <TableHead>Pin</TableHead>
          <TableHead>Route</TableHead>
          <TableHead className="pr-5">Status</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {orders.map((o) => (
          <TableRow
            key={o.id}
            className="h-14 data-[state=selected]:bg-brand-subtle"
            data-state={o.id === selectedId ? "selected" : undefined}
            data-testid="order-row"
          >
            {selection ? (
              <TableCell className="pl-5">
                <input
                  type="checkbox"
                  aria-label={`Select ${o.externalRef}`}
                  checked={selection.selected.has(o.id)}
                  onChange={() => selection.onToggle(o.id)}
                  className="size-4 accent-brand"
                />
              </TableCell>
            ) : null}
            <TableCell className={cn("font-mono text-[13px] font-semibold", !selection && "pl-5")}>
              {o.externalRef}
            </TableCell>
            <TableCell>
              <div className="max-w-44 truncate font-medium">{o.customerName ?? "—"}</div>
              {o.customerPhone ? (
                <div className="font-mono text-xs text-muted-foreground tabular-nums">
                  {maskPhone(o.customerPhone)}
                </div>
              ) : null}
            </TableCell>
            <TableCell>
              <div className="max-w-56 truncate" title={o.address.text}>
                {o.address.area}
                {o.address.pincode ? `, ${o.address.pincode}` : ""}
              </div>
            </TableCell>
            <TableCell className="font-mono text-[13px] whitespace-nowrap tabular-nums">
              {timeWindow(o.timeWindowStartS, o.timeWindowEndS)}
            </TableCell>
            <TableCell className="text-right tabular-nums">{o.demand}</TableCell>
            <TableCell className="text-right whitespace-nowrap tabular-nums">
              {o.codPaise > 0 ? (
                formatRupees(o.codPaise)
              ) : (
                <span className="text-muted-foreground">— Prepaid</span>
              )}
            </TableCell>
            <TableCell>
              {reviewHref && REVIEW.has(o.address.geocodeStatus) ? (
                <Link href={reviewHref(o)} className="rounded-full">
                  <PinBadge status={o.address.geocodeStatus} />
                  <span className="sr-only">: review pin for {o.externalRef}</span>
                </Link>
              ) : (
                <PinBadge status={o.address.geocodeStatus} />
              )}
            </TableCell>
            <TableCell>
              {o.carriedOverFrom ? (
                <div className="text-xs" data-testid="carried-over-from">
                  <div className="font-medium text-foreground">
                    {o.carriedOverFrom.stopStatus === "failed" ? "Failed on" : "Not attempted on"}
                  </div>
                  <div className="max-w-56 truncate text-muted-foreground">{carriedOverText(o.carriedOverFrom)}</div>
                </div>
              ) : o.route ? (
                <Link
                  href={`/route-planner?date=${o.route.date}&plan=${o.route.planId}&route=${o.route.routeId}`}
                  className="block max-w-48 truncate text-sm font-medium text-brand underline-offset-2 hover:underline"
                  data-testid="order-route"
                >
                  {[o.route.vehicle ?? "Route", o.route.driver].filter(Boolean).join(" · ")}
                </Link>
              ) : (
                <span className="text-sm text-muted-foreground italic">
                  {o.planId ? "Not on a route" : "Unassigned"}
                </span>
              )}
            </TableCell>
            <TableCell className="pr-5">
              <OrderStatusBadge status={o.status} />
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
