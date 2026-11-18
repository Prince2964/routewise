"use client";

import type { Vehicle } from "@routewise/shared";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { ActiveBadge } from "@/components/fleet/active-badge";
import { PersonChip } from "@/components/fleet/person-chip";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { clock } from "@/lib/format";
import { useHrefWith } from "@/lib/use-href";
import { cn } from "@/lib/utils";

export function capacityLabel(v: Pick<Vehicle, "capacity" | "capacityKg">): string {
  const units = `${v.capacity.toLocaleString("en-IN")} units`;
  return v.capacityKg != null ? `${units} · ${v.capacityKg.toLocaleString("en-IN")} kg` : units;
}

export function VehiclesTable({ vehicles, selectedId }: { vehicles: Vehicle[]; selectedId: string | null }) {
  const router = useRouter();
  const hrefWith = useHrefWith();
  const hrefFor = (id: string) => hrefWith({ id, new: null });

  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead className="pl-5">Vehicle</TableHead>
          <TableHead>Type</TableHead>
          <TableHead>Capacity</TableHead>
          <TableHead>Shift</TableHead>
          <TableHead>Default driver</TableHead>
          <TableHead className="pr-5">Status</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {vehicles.map((v) => {
          const selected = v.id === selectedId;
          return (
            <TableRow
              key={v.id}
              data-state={selected ? "selected" : undefined}
              onClick={() => router.push(hrefFor(v.id))}
              className={cn("h-14 cursor-pointer", selected && "bg-brand-subtle hover:bg-brand-subtle")}
            >
              <TableCell className="pl-5 font-semibold">
                <Link
                  href={hrefFor(v.id)}
                  aria-current={selected ? "true" : undefined}
                  onClick={(e) => e.stopPropagation()}
                  className={cn("rounded-sm hover:underline", selected && "text-brand")}
                >
                  {v.registrationNumber ?? v.name ?? "Unnamed vehicle"}
                </Link>
              </TableCell>
              <TableCell>{v.vehicleType ?? <span className="text-muted-foreground">—</span>}</TableCell>
              <TableCell className="tabular-nums">{capacityLabel(v)}</TableCell>
              <TableCell className="tabular-nums">
                {clock(v.shiftStartS)}–{clock(v.shiftEndS)}
              </TableCell>
              <TableCell>
                {v.defaultDriver ? (
                  <PersonChip name={v.defaultDriver.name} />
                ) : (
                  <span className="text-muted-foreground">—</span>
                )}
              </TableCell>
              <TableCell className="pr-5">
                <ActiveBadge active={v.isActive} />
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
