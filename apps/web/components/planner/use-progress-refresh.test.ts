import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PROGRESS_REFRESH_MS, useProgressRefresh } from "./use-progress-refresh";

let visibility: DocumentVisibilityState = "visible";

function setVisibility(v: DocumentVisibilityState) {
  visibility = v;
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers();
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("useProgressRefresh", () => {
  it("refreshes exactly once per 60 s while the tab is visible", () => {
    const refresh = vi.fn();
    renderHook(() => useProgressRefresh(true, refresh));
    vi.advanceTimersByTime(PROGRESS_REFRESH_MS - 1);
    expect(refresh).not.toHaveBeenCalled(); // nothing on open: the page just loaded
    vi.advanceTimersByTime(1);
    expect(refresh).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(4 * PROGRESS_REFRESH_MS);
    expect(refresh).toHaveBeenCalledTimes(5);
  });

  it("does nothing at all while the tab is hidden", () => {
    const refresh = vi.fn();
    renderHook(() => useProgressRefresh(true, refresh));
    setVisibility("hidden");
    vi.advanceTimersByTime(10 * PROGRESS_REFRESH_MS);
    expect(refresh).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0); // no timer ticking in the background
  });

  it("back after a minute or more: one refresh at once, then every 60 s", () => {
    const refresh = vi.fn();
    renderHook(() => useProgressRefresh(true, refresh));
    setVisibility("hidden");
    vi.advanceTimersByTime(5 * PROGRESS_REFRESH_MS);
    setVisibility("visible");
    expect(refresh).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(PROGRESS_REFRESH_MS);
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it("back within a minute: no extra refresh", () => {
    const refresh = vi.fn();
    renderHook(() => useProgressRefresh(true, refresh));
    vi.advanceTimersByTime(20_000);
    setVisibility("hidden");
    vi.advanceTimersByTime(10_000);
    setVisibility("visible");
    expect(refresh).not.toHaveBeenCalled();
  });

  it("not published: never", () => {
    const refresh = vi.fn();
    renderHook(() => useProgressRefresh(false, refresh));
    vi.advanceTimersByTime(10 * PROGRESS_REFRESH_MS);
    expect(refresh).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("re-renders with a new refresh function don't add requests (no loop)", () => {
    const calls: number[] = [];
    const { rerender } = renderHook(({ n }) => useProgressRefresh(true, () => calls.push(n)), {
      initialProps: { n: 0 },
    });
    for (let n = 1; n <= 50; n++) rerender({ n }); // as each refresh re-renders the page
    vi.advanceTimersByTime(PROGRESS_REFRESH_MS);
    expect(calls).toEqual([50]); // one request, with the latest function
    vi.advanceTimersByTime(PROGRESS_REFRESH_MS - 1);
    expect(calls).toHaveLength(1);
  });

  it("stops when the plan is unpublished or the page closes", () => {
    const refresh = vi.fn();
    const { rerender, unmount } = renderHook(({ on }) => useProgressRefresh(on, refresh), {
      initialProps: { on: true },
    });
    rerender({ on: false });
    vi.advanceTimersByTime(3 * PROGRESS_REFRESH_MS);
    expect(refresh).not.toHaveBeenCalled();
    rerender({ on: true });
    unmount();
    vi.advanceTimersByTime(3 * PROGRESS_REFRESH_MS);
    expect(refresh).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });
});
