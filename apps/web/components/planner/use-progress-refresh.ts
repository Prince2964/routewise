"use client";

import { useEffect, useRef } from "react";

export const PROGRESS_REFRESH_MS = 60_000;

/**
 * Driver progress on a published plan (#71): refresh the page data every 60 s, only while the
 * tab is visible. Hidden: no timer at all. Back after 60 s or more: one refresh straight away,
 * then every 60 s again.
 *
 * `refresh` is read through a ref: a new function on every render must not restart the timer
 * (a timer that restarts on each render can turn into a request loop; see #66 in the driver app).
 */
export function useProgressRefresh(active: boolean, refresh: () => void, docOverride?: Document) {
  const latest = useRef(refresh);
  latest.current = refresh;

  useEffect(() => {
    if (!active) return;
    // Only here, in the browser: the page also renders on the server, where there's no document.
    const doc = docOverride ?? document;
    let last = Date.now();
    let timer: ReturnType<typeof setInterval> | null = null;
    const visible = () => doc.visibilityState === "visible";
    const tick = () => {
      if (!visible()) return;
      last = Date.now();
      latest.current();
    };
    const start = () => {
      timer ??= setInterval(tick, PROGRESS_REFRESH_MS);
    };
    const stop = () => {
      if (timer) clearInterval(timer);
      timer = null;
    };
    const onVisibility = () => {
      if (!visible()) return stop();
      if (Date.now() - last >= PROGRESS_REFRESH_MS) tick();
      start();
    };
    if (visible()) start();
    doc.addEventListener("visibilitychange", onVisibility);
    return () => {
      stop();
      doc.removeEventListener("visibilitychange", onVisibility);
    };
  }, [active, docOverride]);
}
