// Query params of the Vehicles and Drivers pages, and how they map to the API's filters.

export type ListParams = {
  q?: string;
  type?: string;
  /** "active" | "inactive" */
  status?: string;
  depot?: string;
  /** Selected row. */
  id?: string;
  /** Present when adding a new row. */
  new?: string;
  /** Drivers: show the edit form instead of the details. */
  edit?: string;
};

/** "?q=..&active=true&depot=.." for the API. */
export function listQuery(
  sp: ListParams,
  opts: { type?: boolean; depotOnly?: boolean } = {},
): string {
  const p = new URLSearchParams();
  if (sp.depot) p.set("depot", sp.depot);
  if (!opts.depotOnly) {
    if (sp.q?.trim()) p.set("q", sp.q.trim());
    if (sp.status === "active") p.set("active", "true");
    if (sp.status === "inactive") p.set("active", "false");
    if (opts.type && sp.type) p.set("type", sp.type);
  }
  const qs = p.toString();
  return qs ? `?${qs}` : "";
}

/** This page's href with some params changed (null removes one). For server components. */
export function pageHref(
  path: string,
  sp: ListParams,
  changes: Partial<Record<keyof ListParams, string | null>>,
): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(sp)) if (typeof v === "string" && v) p.set(k, v);
  for (const [k, v] of Object.entries(changes)) {
    if (v === null || v === undefined) p.delete(k);
    else p.set(k, v);
  }
  const qs = p.toString();
  return qs ? `${path}?${qs}` : path;
}
