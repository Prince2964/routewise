"use client";

import type { ImportIssue, OrderImport } from "@routewise/shared";
import {
  CircleCheck,
  FileSpreadsheet,
  Loader2,
  RotateCcw,
  TriangleAlert,
  Upload,
  X,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import {
  commitImport,
  confirmMapping,
  discardImport,
  fixRow,
  getImport,
  refreshOrders,
} from "@/app/(app)/(content)/orders/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { ActionResult } from "@/lib/action-result";
import { readCookie } from "@/lib/client-api";
import { CSRF_COOKIE, CSRF_HEADER } from "@/lib/auth/cookies";
import { plural } from "@/lib/format";
import { runAction } from "@/lib/run-action";
import { useHrefWith } from "@/lib/use-href";
import { cn } from "@/lib/utils";

const NONE = "none";
const RUNNING = new Set(["queued", "importing", "geocoding"]);

export type UploadActions = {
  getImport: typeof getImport;
  confirmMapping: typeof confirmMapping;
  fixRow: typeof fixRow;
  commitImport: typeof commitImport;
  discardImport: typeof discardImport;
  refreshOrders: typeof refreshOrders;
};

const SERVER_ACTIONS: UploadActions = {
  getImport,
  confirmMapping,
  fixRow,
  commitImport,
  discardImport,
  refreshOrders,
};

/** Upload an orders file to our route handler (multipart, CSRF header), refreshing the
 * session once if it expired. */
export async function uploadFile(file: File): Promise<ActionResult<OrderImport>> {
  const send = () => {
    const body = new FormData();
    body.set("file", file);
    return fetch("/api/imports", {
      method: "POST",
      body,
      headers: { [CSRF_HEADER]: readCookie(CSRF_COOKIE) ?? "" },
      credentials: "same-origin",
    });
  };
  return runAction(async () => {
    let res: Response;
    try {
      res = await send();
    } catch {
      return { ok: false, code: "network", message: "Upload failed. Check your connection.", fieldErrors: {} };
    }
    const data = await res.json().catch(() => null);
    if (res.ok) return { ok: true, data: data as OrderImport };
    return {
      ok: false,
      code: data?.error?.code ?? `http_${res.status}`,
      message: data?.error?.message ?? "Upload failed.",
      fieldErrors: {},
    };
  });
}

/**
 * The upload card beside the orders table: file -> column mapping -> row issues (fix or skip)
 * -> import with progress -> done. The import id lives in the URL (?upload=<id>), so a reload
 * comes back to the same step.
 */
export function UploadPanel({
  initial,
  defaultDate,
  actions = SERVER_ACTIONS,
  pollMs = 1000,
}: {
  initial: OrderImport | null;
  defaultDate: string;
  actions?: UploadActions;
  pollMs?: number;
}) {
  const router = useRouter();
  const hrefWith = useHrefWith();
  const [job, setJob] = useState<OrderImport | null>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Poll while the import runs in the background.
  const status = job?.status;
  useEffect(() => {
    if (!job || !status || !RUNNING.has(status)) return;
    const t = setTimeout(async () => {
      const r = await runAction(() => actions.getImport(job.id));
      if (r.ok) {
        setJob(r.data);
        if (r.data.status === "done" || r.data.status === "failed") {
          await actions.refreshOrders();
          router.refresh();
        }
      }
    }, pollMs);
    return () => clearTimeout(t);
  }, [job, status, actions, pollMs, router]);

  async function step(fn: () => Promise<ActionResult<OrderImport>>) {
    setBusy(true);
    setError(null);
    try {
      const r = await runAction(fn);
      if (r.ok) {
        setJob(r.data);
        if (r.data.id !== job?.id) router.replace(hrefWith({ upload: r.data.id }));
      } else {
        setError(r.message);
      }
    } finally {
      setBusy(false);
    }
  }

  async function startOver() {
    if (job && (job.status === "staged" || job.status === "validated")) {
      await runAction(() => actions.discardImport(job.id));
    }
    setJob(null);
    setError(null);
    router.replace(hrefWith({ upload: "new" }));
  }

  return (
    <div className="flex flex-col gap-4">
      {error ? (
        <p role="alert" className="rounded-lg bg-status-failed-bg px-3 py-2 text-sm text-status-failed">
          {error}
        </p>
      ) : null}
      {!job ? (
        <FileStep busy={busy} onFile={(f) => step(() => uploadFile(f))} />
      ) : (
        <>
          <FileCard job={job} onRemove={RUNNING.has(job.status) ? undefined : startOver} />
          {job.status === "staged" ? (
            <MappingStep
              job={job}
              busy={busy}
              defaultDate={job.deliveryDate ?? defaultDate}
              onConfirm={(mapping, date) => step(() => actions.confirmMapping(job.id, mapping, date))}
            />
          ) : job.status === "validated" ? (
            <ReviewStep
              job={job}
              busy={busy}
              onFix={(row, values) => step(() => actions.fixRow(job.id, row, { values }))}
              onSkip={(row, skip) => step(() => actions.fixRow(job.id, row, { skip }))}
              onRemap={() => setJob({ ...job, status: "staged" })}
              onImport={(dup) => step(() => actions.commitImport(job.id, dup))}
              onStartOver={startOver}
            />
          ) : (
            <ProgressStep job={job} onAnother={startOver} />
          )}
        </>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- steps

function FileStep({ busy, onFile }: { busy: boolean; onFile: (f: File) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        const f = e.dataTransfer.files[0];
        if (f) onFile(f);
      }}
      className={cn(
        "flex flex-col items-center rounded-xl border-2 border-dashed border-border px-6 py-8 text-center",
        over && "border-brand bg-brand-subtle",
      )}
    >
      <FileSpreadsheet aria-hidden className="size-8 text-muted-foreground" />
      <p className="mt-3 text-sm font-medium">Drop a CSV or Excel file here</p>
      <p className="mt-1 text-xs text-muted-foreground">Up to 5,000 orders (5 MB). Your own column names are fine.</p>
      <input
        ref={input}
        type="file"
        accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        className="sr-only"
        aria-label="Orders file"
        data-testid="orders-file"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
          e.target.value = "";
        }}
      />
      <Button className="mt-4" disabled={busy} onClick={() => input.current?.click()}>
        {busy ? <Loader2 aria-hidden className="animate-spin" /> : <Upload aria-hidden />}
        Choose file
      </Button>
    </div>
  );
}

function FileCard({ job, onRemove }: { job: OrderImport; onRemove?: () => void }) {
  return (
    <div className="flex items-center gap-3 rounded-lg border border-border px-3 py-2.5">
      <span className="flex size-9 items-center justify-center rounded-lg bg-brand-subtle">
        <FileSpreadsheet aria-hidden className="size-4 text-brand" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-semibold">{job.filename}</p>
        <p className="text-xs text-muted-foreground">{plural(job.totalRows, "row")}</p>
      </div>
      {onRemove ? (
        <Button variant="ghost" size="icon" aria-label="Remove file" onClick={onRemove}>
          <X aria-hidden />
        </Button>
      ) : null}
    </div>
  );
}

function MappingStep({
  job,
  busy,
  defaultDate,
  onConfirm,
}: {
  job: OrderImport;
  busy: boolean;
  defaultDate: string;
  onConfirm: (mapping: Record<string, number | null>, date: string) => void;
}) {
  const [mapping, setMapping] = useState<Record<string, number | null>>(() =>
    Object.fromEntries(job.fields.map((f) => [f.key, job.mapping[f.key] ?? null])),
  );
  const [date, setDate] = useState(defaultDate);
  const sample = job.sampleRows[0] ?? [];
  const usedBy = (col: number) => Object.entries(mapping).find(([, c]) => c === col)?.[0];
  const missingAddress = mapping.address === null;

  return (
    <section aria-labelledby="mapping-title" className="flex flex-col gap-3">
      <div>
        <h3 id="mapping-title" className="text-sm font-semibold">
          Match your columns
        </h3>
        <p className="text-xs text-muted-foreground">
          {job.mappingSource === "saved"
            ? "We used the columns you confirmed for this layout last time."
            : "We matched what we could. Check each field; leave out what your file doesn't have."}
        </p>
      </div>
      <ul className="flex flex-col gap-2">
        {job.fields.map((f) => {
          const col = mapping[f.key];
          return (
            <li key={f.key} className="grid grid-cols-[120px_1fr] items-center gap-2">
              <div className="flex items-center gap-1">
                <Label htmlFor={`map-${f.key}`} className="text-sm">
                  {f.label}
                </Label>
                {f.required ? (
                  <span aria-hidden className="text-sm text-status-failed">
                    *
                  </span>
                ) : null}
              </div>
              <div className="min-w-0">
                <Select
                  value={col === null ? NONE : String(col)}
                  onValueChange={(v) =>
                    setMapping((m) => {
                      const next = { ...m };
                      const c = v === NONE ? null : Number(v);
                      // A column belongs to one field: take it from wherever it was.
                      for (const k of Object.keys(next)) if (c !== null && next[k] === c) next[k] = null;
                      next[f.key] = c;
                      return next;
                    })
                  }
                >
                  <SelectTrigger
                    id={`map-${f.key}`}
                    aria-required={f.required || undefined}
                    className="h-9 w-full"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent position="popper" className="max-h-72">
                    <SelectItem value={NONE}>Not in my file</SelectItem>
                    {job.headers.map((h, i) => (
                      <SelectItem key={i} value={String(i)}>
                        {h || `Column ${i + 1}`}
                        {usedBy(i) && usedBy(i) !== f.key ? " (in use)" : ""}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {col !== null && sample[col] ? (
                  <p className="mt-0.5 truncate text-xs text-muted-foreground">e.g. {sample[col]}</p>
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
      <div className="grid grid-cols-[120px_1fr] items-center gap-2">
        <Label htmlFor="import-date" className="text-sm">
          Delivery date
        </Label>
        <Input id="import-date" type="date" value={date} onChange={(e) => setDate(e.target.value)} className="h-9" />
      </div>
      <p className="text-xs text-muted-foreground">Used for rows without their own delivery date.</p>
      <Button disabled={busy || missingAddress || !date} onClick={() => onConfirm(mapping, date)}>
        {busy ? <Loader2 aria-hidden className="animate-spin" /> : null}
        Check rows
      </Button>
      {missingAddress ? <p className="text-xs text-status-failed">Choose the Address column.</p> : null}
    </section>
  );
}

function ReviewStep({
  job,
  busy,
  onFix,
  onSkip,
  onRemap,
  onImport,
  onStartOver,
}: {
  job: OrderImport;
  busy: boolean;
  onFix: (row: number, values: Record<string, string>) => void;
  onSkip: (row: number, skip: boolean) => void;
  onRemap: () => void;
  onImport: (dup: "skip" | "update") => void;
  onStartOver: () => void;
}) {
  const [dup, setDup] = useState<"skip" | "update">(job.onDuplicate);
  const ready = job.validRows + job.warningRows;
  const errors = job.issues.filter((i) => i.level === "error");
  const warnings = job.issues.filter((i) => i.level === "warning");

  return (
    <section aria-label="Check rows" className="flex flex-col gap-4">
      <div className="grid grid-cols-2 gap-3">
        <div className="flex items-center gap-3 rounded-lg border border-status-on-time/30 bg-status-on-time-bg px-3 py-2.5">
          <CircleCheck aria-hidden className="size-5 text-status-on-time" />
          <div>
            <p className="text-sm font-semibold text-status-on-time" data-testid="valid-count">
              {ready} valid
            </p>
            <p className="text-xs text-status-on-time">Ready to import</p>
          </div>
        </div>
        <div
          className={cn(
            "flex items-center gap-3 rounded-lg border px-3 py-2.5",
            job.errorRows
              ? "border-status-failed/30 bg-status-failed-bg text-status-failed"
              : "border-border text-muted-foreground",
          )}
        >
          <TriangleAlert aria-hidden className="size-5" />
          <div>
            <p className="text-sm font-semibold" data-testid="error-count">
              {plural(job.errorRows, "error")}
            </p>
            <p className="text-xs">{job.errorRows ? "Fix or skip these rows" : "Nothing to fix"}</p>
          </div>
        </div>
      </div>
      {job.skippedRows ? (
        <p className="text-xs text-muted-foreground">{plural(job.skippedRows, "row")} skipped.</p>
      ) : null}

      {errors.length ? (
        <div>
          <h3 className="mb-2 text-sm font-semibold">Rows to fix</h3>
          <ul className="flex flex-col gap-2" aria-label="Rows to fix">
            {groupByRow(errors).map(([row, issues]) => (
              <IssueRow key={row} row={row} issues={issues} busy={busy} onFix={onFix} onSkip={onSkip} />
            ))}
          </ul>
        </div>
      ) : null}
      {warnings.length ? (
        <details className="text-sm">
          <summary className="cursor-pointer font-semibold">{plural(warnings.length, "warning")}</summary>
          <ul className="mt-2 flex flex-col gap-1.5">
            {warnings.map((w) => (
              <li key={`${w.row}-${w.field}-${w.message}`} className="flex gap-2 text-xs">
                <RowChip row={w.row} tone="warning" />
                <span>{w.message}</span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      {job.existingRefs ? (
        <fieldset className="rounded-lg border border-border p-3">
          <legend className="px-1 text-sm font-semibold">
            {plural(job.existingRefs, "order")} already in RouteWise
          </legend>
          <div className="mt-1 flex flex-col gap-1.5 text-sm">
            {(["skip", "update"] as const).map((v) => (
              <label key={v} className="flex items-center gap-2">
                <input type="radio" name="dup" value={v} checked={dup === v} onChange={() => setDup(v)} />
                {v === "skip" ? "Keep them as they are" : "Update them from this file (unplanned orders only)"}
              </label>
            ))}
          </div>
        </fieldset>
      ) : null}

      <Button className="h-11" disabled={busy || ready === 0} onClick={() => onImport(dup)}>
        {busy ? <Loader2 aria-hidden className="animate-spin" /> : <CircleCheck aria-hidden />}
        Import {plural(ready, "valid row")}
      </Button>
      <div className="grid grid-cols-2 gap-2">
        <Button variant="outline" onClick={onRemap} disabled={busy}>
          Change columns
        </Button>
        <Button variant="outline" onClick={onStartOver} disabled={busy}>
          <RotateCcw aria-hidden />
          Fix and re-upload
        </Button>
      </div>
    </section>
  );
}

function groupByRow(issues: ImportIssue[]): [number, ImportIssue[]][] {
  const by = new Map<number, ImportIssue[]>();
  for (const i of issues) by.set(i.row, [...(by.get(i.row) ?? []), i]);
  return [...by.entries()];
}

function RowChip({ row, tone }: { row: number; tone: "error" | "warning" }) {
  return (
    <span
      className={cn(
        "h-fit shrink-0 rounded px-1.5 py-0.5 font-mono text-xs font-semibold",
        tone === "error" ? "bg-status-failed-bg text-status-failed" : "bg-status-delayed-bg text-status-delayed",
      )}
    >
      Row {row}
    </span>
  );
}

const FIX_LABEL: Record<string, string> = {
  pincode: "Pincode",
  customerPhone: "Phone",
  address: "Address",
  codAmount: "COD",
  timeWindow: "Time window",
  deliveryDate: "Delivery date",
  demand: "Units",
  externalRef: "Order ref",
};

function IssueRow({
  row,
  issues,
  busy,
  onFix,
  onSkip,
}: {
  row: number;
  issues: ImportIssue[];
  busy: boolean;
  onFix: (row: number, values: Record<string, string>) => void;
  onSkip: (row: number, skip: boolean) => void;
}) {
  // Fields that can be fixed in place (a single cell); the rest: skip or re-upload.
  const fixable = issues.filter((i) => i.value !== null && FIX_LABEL[i.field]);
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(fixable.map((i) => [i.field, i.value ?? ""])),
  );
  return (
    <li className="rounded-lg border border-status-failed/20 bg-card p-2.5" data-testid={`issue-row-${row}`}>
      <div className="flex gap-2">
        <RowChip row={row} tone="error" />
        <div className="flex min-w-0 flex-col gap-0.5 text-sm">
          {issues.map((i) => (
            <span key={i.field + i.message}>{i.message}</span>
          ))}
        </div>
      </div>
      <form
        className="mt-2 flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          onFix(row, values);
        }}
      >
        {fixable.map((i) => (
          <div key={i.field} className="min-w-28 flex-1">
            <Label htmlFor={`fix-${row}-${i.field}`} className="text-xs text-muted-foreground">
              {FIX_LABEL[i.field]}
            </Label>
            <Input
              id={`fix-${row}-${i.field}`}
              value={values[i.field] ?? ""}
              onChange={(e) => setValues((v) => ({ ...v, [i.field]: e.target.value }))}
              className="h-8"
            />
          </div>
        ))}
        {fixable.length ? (
          <Button type="submit" size="sm" disabled={busy}>
            Save
          </Button>
        ) : null}
        <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => onSkip(row, true)}>
          Skip row
        </Button>
      </form>
    </li>
  );
}

function ProgressStep({ job, onAnother }: { job: OrderImport; onAnother: () => void }) {
  const hrefWith = useHrefWith();
  const g = job.geocode;
  const running = RUNNING.has(job.status);
  const pct = g.total ? Math.round((g.done / g.total) * 100) : job.status === "done" ? 100 : 0;
  const review = g.low + g.approx + g.failed;
  return (
    <section aria-label="Import progress" aria-live="polite" className="flex flex-col gap-4">
      {job.status === "failed" ? (
        <p role="alert" className="rounded-lg bg-status-failed-bg px-3 py-2 text-sm text-status-failed">
          {job.error ?? "The import failed."}
        </p>
      ) : null}
      <div className="rounded-lg border border-border p-3">
        <div className="flex items-center justify-between text-sm">
          <span className="flex items-center gap-2 font-semibold">
            {running ? <Loader2 aria-hidden className="size-4 animate-spin text-brand" /> : null}
            {job.status === "importing" || job.status === "queued" ? "Importing orders" : "Placing pins"}
          </span>
          <span className="tabular-nums" data-testid="geocode-progress">
            {g.done} / {g.total} <span className="text-muted-foreground">({pct}%)</span>
          </span>
        </div>
        <div
          role="progressbar"
          aria-label="Placing pins"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
          className="mt-2 h-2 overflow-hidden rounded-full bg-muted"
        >
          <div className="h-full rounded-full bg-brand transition-[width]" style={{ width: `${pct}%` }} />
        </div>
        <dl className="mt-2 flex justify-between text-xs text-muted-foreground">
          <div>
            <dt className="inline">Known addresses: </dt>
            <dd className="inline tabular-nums">{g.cached}</dd>
          </div>
          <div>
            <dt className="inline">New: </dt>
            <dd className="inline tabular-nums">{g.new + g.approx + g.failed}</dd>
          </div>
          <div>
            <dt className="inline">To review: </dt>
            <dd className="inline tabular-nums">{review}</dd>
          </div>
        </dl>
      </div>

      {job.status === "done" ? (
        <div className="flex flex-col gap-3" data-testid="import-done">
          <p className="flex items-center gap-2 text-sm font-semibold text-status-on-time">
            <CircleCheck aria-hidden className="size-5" />
            {plural(job.createdOrders, "order")} added
            {job.updatedOrders ? `, ${job.updatedOrders} updated` : ""}
            {job.unchangedOrders ? `, ${job.unchangedOrders} unchanged` : ""}
          </p>
          {review ? (
            <Button asChild variant="outline">
              <Link href={hrefWith({ tab: "needs_review", upload: null, page: null })}>
                Review {plural(review, "pin")}
              </Link>
            </Button>
          ) : null}
          <Button variant="ghost" onClick={onAnother}>
            Upload another file
          </Button>
        </div>
      ) : null}
      <p className="text-xs text-muted-foreground italic">
        Approximate pins (pincode centre) are flagged under Needs review.
      </p>
    </section>
  );
}
