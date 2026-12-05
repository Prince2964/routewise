"use client";

import type { OrgSettings } from "@routewise/shared";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { ActionResult, FieldErrors } from "@/lib/action-result";
import { runAction } from "@/lib/run-action";

const FIELDS = [
  {
    key: "gpsRetentionDays",
    label: "GPS history",
    hint: "Drivers' phone positions are deleted this many days after they were recorded.",
  },
  {
    key: "podPhotoRetentionDays",
    label: "Delivery photos",
    hint: "Photos are deleted this many days after the delivery. The rest of the proof of delivery stays.",
  },
] as const;

type Save = (body: Partial<OrgSettings>) => Promise<ActionResult<OrgSettings>>;

/** How long personal data is kept (#88). Read-only unless `canEdit` (org admins). */
export function RetentionForm({ initial, canEdit, save }: { initial: OrgSettings; canEdit: boolean; save: Save }) {
  const [values, setValues] = useState({
    gpsRetentionDays: String(initial.gpsRetentionDays),
    podPhotoRetentionDays: String(initial.podPhotoRetentionDays),
  });
  const [errors, setErrors] = useState<FieldErrors>({});
  const [saving, setSaving] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    const local: FieldErrors = {};
    const body: Partial<OrgSettings> = {};
    for (const f of FIELDS) {
      const n = Number(values[f.key]);
      if (!Number.isInteger(n) || n < 1 || n > 3650) local[f.key] = "Enter a whole number of days from 1 to 3650.";
      else body[f.key] = n;
    }
    setErrors(local);
    if (Object.keys(local).length) return;
    setSaving(true);
    const result = await runAction(() => save(body));
    setSaving(false);
    if (result.ok) toast.success("Retention saved");
    else {
      setErrors(result.fieldErrors);
      if (!Object.keys(result.fieldErrors).length) toast.error(result.message);
    }
  }

  return (
    <form onSubmit={onSubmit} className="space-y-5" noValidate>
      {FIELDS.map((f) => (
        <div key={f.key} className="grid gap-1.5">
          <Label htmlFor={f.key}>{f.label}</Label>
          <div className="flex items-center gap-2">
            <Input
              id={f.key}
              inputMode="numeric"
              className="h-10 w-28 tabular-nums"
              value={values[f.key]}
              disabled={!canEdit}
              aria-invalid={errors[f.key] ? true : undefined}
              aria-describedby={`${f.key}-hint${errors[f.key] ? ` ${f.key}-error` : ""}`}
              onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
            />
            <span className="text-sm text-muted-foreground">days</span>
          </div>
          <p id={`${f.key}-hint`} className="text-sm text-muted-foreground">
            {f.hint}
          </p>
          {errors[f.key] ? (
            <p id={`${f.key}-error`} className="text-sm text-status-failed">
              {errors[f.key]}
            </p>
          ) : null}
        </div>
      ))}
      {canEdit ? (
        <Button type="submit" disabled={saving}>
          {saving ? "Saving…" : "Save"}
        </Button>
      ) : (
        <p className="text-sm text-muted-foreground">Only an org admin can change these.</p>
      )}
    </form>
  );
}
