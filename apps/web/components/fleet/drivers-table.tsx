"use client";

import type { Driver } from "@routewise/shared";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { ActiveBadge } from "@/components/fleet/active-badge";
import { PersonChip } from "@/components/fleet/person-chip";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatPhone } from "@/lib/format";
import { useHrefWith } from "@/lib/use-href";
import { cn } from "@/lib/utils";

export function DriversTable({ drivers, selectedId }: { drivers: Driver[]; selectedId: string | null }) {
  const router = useRouter();
  const hrefWith = useHrefWith();
  const hrefFor = (id: string) => hrefWith({ id, new: null, edit: null });

  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead className="pl-5">Driver</TableHead>
          <TableHead>Phone</TableHead>
          <TableHead>Default vehicle</TableHead>
          <TableHead className="pr-5">Status</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {drivers.map((d) => {
          const selected = d.id === selectedId;
          return (
            <TableRow
              key={d.id}
              data-state={selected ? "selected" : undefined}
              onClick={() => router.push(hrefFor(d.id))}
              className={cn(
                "h-14 cursor-pointer",
                selected && "bg-brand-subtle shadow-[inset_3px_0_0_var(--brand)] hover:bg-brand-subtle",
              )}
            >
              <TableCell className="pl-5 font-medium">
                <Link
                  href={hrefFor(d.id)}
                  aria-current={selected ? "true" : undefined}
                  onClick={(e) => e.stopPropagation()}
                  className="rounded-sm hover:underline"
                >
                  <PersonChip name={d.name} />
                </Link>
              </TableCell>
              <TableCell className="font-mono text-[13px] tabular-nums">{formatPhone(d.phone)}</TableCell>
              <TableCell className="font-mono text-[13px]">
                {d.defaultVehicle?.registrationNumber ?? <span className="font-sans text-muted-foreground">—</span>}
              </TableCell>
              <TableCell className="pr-5">
                <ActiveBadge active={d.isActive} />
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
