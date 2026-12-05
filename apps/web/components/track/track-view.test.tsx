import type { TrackView } from "@routewise/shared";
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TrackViewPage } from "./track-view";

vi.mock("@/lib/maplibre", () => ({ loadMapLibre: () => Promise.reject(new Error("no WebGL in tests")) }));

const TOKEN = "AbCdEfGhIjKlMnOpQrSt_-";
const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());

function view(over: Partial<TrackView> = {}): TrackView {
  return {
    orgName: "Demo Logistics", orderRef: "ORD-1042", date: today, timezone: "Asia/Kolkata",
    status: "on_the_way", stopsBefore: 3, etaS: 45_000, timeWindow: { startS: 36_000, endS: 46_800 },
    completedAt: null, destination: { lat: 28.5, lng: 77.2 }, van: null, expiresAt: "2099-01-01T00:00:00Z",
    ...over,
  };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("TrackViewPage", () => {
  it("says when the order arrives and how many stops come first", async () => {
    render(<TrackViewPage token={TOKEN} initial={view()} />);
    expect(screen.getByRole("heading", { name: "Your order is on its way" })).toBeInTheDocument();
    expect(screen.getByText("Arriving around 12:30 · 3 stops before yours")).toBeInTheDocument();
    expect(screen.getByText("Delivery window 10:00–13:00")).toBeInTheDocument();
    expect(screen.getByText("Demo Logistics")).toBeInTheDocument();
  });

  it("refreshes every 30 s until it's delivered, then stops", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(Response.json(view({ status: "next", stopsBefore: 0 })))
      .mockResolvedValueOnce(Response.json(view({ status: "delivered", completedAt: "2026-12-05T08:35:00Z", etaS: null })));
    vi.stubGlobal("fetch", fetchMock);
    render(<TrackViewPage token={TOKEN} initial={view()} />);
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(fetchMock).toHaveBeenCalledWith(`/api/track/${TOKEN}`, { cache: "no-store" });
    expect(screen.getByRole("heading", { name: "You're next!" })).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(screen.getByRole("heading", { name: "Delivered" })).toBeInTheDocument();
    expect(screen.getByText(/^at 14:05 on/)).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: /Map/ })).toBeNull();
    await act(async () => vi.advanceTimersByTimeAsync(120_000));
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("says when the link has expired", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 410 })));
    render(<TrackViewPage token={TOKEN} initial={view()} />);
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(screen.getByText("This link has expired.")).toBeInTheDocument();
  });

  it("explains a failed delivery", () => {
    render(<TrackViewPage token={TOKEN} initial={view({ status: "failed", etaS: null })} />);
    expect(screen.getByRole("heading", { name: "We couldn't deliver your order" })).toBeInTheDocument();
    expect(screen.getByText(/contact you/)).toBeInTheDocument();
  });
});
