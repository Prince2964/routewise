"use client";

import { usePathname, useSearchParams } from "next/navigation";
import { useCallback } from "react";

/** Builds hrefs for this page with some query params changed (null removes one). */
export function useHrefWith(): (changes: Record<string, string | null>) => string {
  const pathname = usePathname();
  const params = useSearchParams();
  return useCallback(
    (changes) => {
      const p = new URLSearchParams(params.toString());
      for (const [k, v] of Object.entries(changes)) {
        if (v === null || v === "") p.delete(k);
        else p.set(k, v);
      }
      const qs = p.toString();
      return qs ? `${pathname}?${qs}` : pathname;
    },
    [pathname, params],
  );
}
