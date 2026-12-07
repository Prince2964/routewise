"use client";

import { useEffect } from "react";

/**
 * Page headers keep clear of the top-right cluster by `--cluster-space` (#120): its real width
 * plus a gap, measured here (the org's and user's names, the depot and the demo state all change
 * it), on the root element. Until it has run, `globals.css` has a default per breakpoint.
 */
export const CLUSTER_GAP_PX = 16;

export function ClusterSpace({ target }: { target: string }) {
  useEffect(() => {
    const el = document.querySelector<HTMLElement>(`[data-testid="${target}"]`);
    if (!el) return;
    const root = document.documentElement;
    const update = () => {
      const w = el.getBoundingClientRect().width;
      if (w > 0) root.style.setProperty("--cluster-space", `${Math.ceil(w) + CLUSTER_GAP_PX}px`);
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--cluster-space");
    };
  }, [target]);
  return null;
}
