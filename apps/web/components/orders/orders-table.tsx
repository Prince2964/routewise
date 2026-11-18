import type { Order } from "@routewise/shared";

import { OrderStatusBadge, PinBadge } from "@/components/orders/badges";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatRupees, maskPhone, timeWindow } from "@/lib/format";

/** Orders for the day. Phones are masked here (personal data); the full number is in the
 * order's detail. The Route column fills in once routes are planned (#12, #14). */
export function OrdersTable({ orders }: { orders: Order[] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead className="pl-5">Order</TableHead>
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
          <TableRow key={o.id} className="h-14" data-testid="order-row">
            <TableCell className="pl-5 font-mono text-[13px] font-semibold">{o.externalRef}</TableCell>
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
              <PinBadge status={o.address.geocodeStatus} />
            </TableCell>
            <TableCell>
              <span className="text-sm text-muted-foreground italic">Unassigned</span>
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
