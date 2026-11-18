// The selected depot lives in the URL (?depot=<id>), so a filtered page can be shared. Links
// between sections carry it along.
export const DEPOT_PARAM = "depot";

export function withDepot(href: string, depot: string | null | undefined): string {
  if (!depot) return href;
  const [path, query = ""] = href.split("?");
  const params = new URLSearchParams(query);
  params.set(DEPOT_PARAM, depot);
  return `${path}?${params.toString()}`;
}
