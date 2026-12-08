// #17: Live Ops. The live socket (a ticket each time, reconnecting) and the screen: each route's
// van where its driver last was, "last seen", and today's progress.
import type { LivePosition, PlanDetail, PlanRoute, RouteStop } from "@routewise/shared";
import { routeStyle } from "@routewise/shared";
import { act, cleanup, render, renderHook, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { VanMarker } from "@/components/planner/planner-map";

import { LiveOps } from "./live-ops";
import { fetchTicket, type TicketResult, useLivePositions } from "./use-live-positions";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn(), replace: vi.fn(), push: vi.fn() }) }));

// The map needs WebGL: stand in for it and keep what it was asked to draw.
type Focus = { points: { lat: number; lng: number }[] } | null;
const drawn = vi.hoisted(() => ({ vans: [] as VanMarker[], focus: null as Focus }));
vi.mock("@/components/planner/planner-map", () => ({
  PlannerMap: ({ vans, focus }: { vans?: VanMarker[]; focus?: Focus }) => {
    drawn.vans = vans ?? [];
    drawn.focus = focus ?? null;
    return <div data-testid="planner-map" />;
  },
}));

class FakeSocket {
  static all: FakeSocket[] = [];
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  closed: number | null = null;
  constructor(public url: string) {
    FakeSocket.all.push(this);
  }
  send(msg: object) {
    act(() => this.onmessage?.({ data: JSON.stringify(msg) }));
  }
  drop(code: number) {
    act(() => this.onclose?.({ code }));
  }
  close(code: number) {
    this.closed = code;
  }
}
const lastSocket = () => FakeSocket.all[FakeSocket.all.length - 1];

const NOW = Date.parse("2026-12-05T10:00:00Z");

function pos(driverId: string, over: Partial<LivePosition> = {}): LivePosition {
  return {
    driverId,
    routeId: null,
    vehicleId: null,
    time: new Date(NOW - 20_000).toISOString(),
    location: { lat: 28.53, lng: 77.21 },
    accuracyM: 15,
    speedMps: 0,
    headingDeg: 0,
    batteryPct: 70,
    ...over,
  };
}

function tickets() {
  let n = 0;
  return vi.fn(async (): Promise<TicketResult> => ({ ticket: `t${++n}`, url: "ws://api.test/v1/live" }));
}

async function flush() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

beforeEach(() => {
  FakeSocket.all = [];
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  vi.setSystemTime(NOW);
});
afterEach(() => {
  vi.useRealTimers();
});

describe("useLivePositions", () => {
  const WebSocketImpl = FakeSocket as unknown as typeof WebSocket;

  it("connects with a ticket, goes live on the snapshot, and keeps the newest position", async () => {
    const getTicket = tickets();
    const { result } = renderHook(() => useLivePositions({ getTicket, WebSocketImpl }));
    expect(result.current.status).toBe("connecting");
    await flush();
    expect(lastSocket().url).toBe("ws://api.test/v1/live?ticket=t1");

    lastSocket().send({ type: "snapshot", positions: [pos("d-1")] });
    expect(result.current.status).toBe("live");
    expect(result.current.positions["d-1"].location.lat).toBe(28.53);

    lastSocket().send({ type: "position", position: pos("d-1", { time: new Date(NOW).toISOString(), location: { lat: 28.6, lng: 77.3 } }) });
    expect(result.current.positions["d-1"].location).toEqual({ lat: 28.6, lng: 77.3 });
    lastSocket().send({ type: "nonsense" });
    expect(Object.keys(result.current.positions)).toEqual(["d-1"]);
  });

  it("the session's time is up (4000): a new ticket straight away, positions kept", async () => {
    const getTicket = tickets();
    const { result } = renderHook(() => useLivePositions({ getTicket, WebSocketImpl }));
    await flush();
    lastSocket().send({ type: "snapshot", positions: [pos("d-1")] });
    lastSocket().drop(4000);
    expect(result.current.status).toBe("reconnecting");
    expect(result.current.positions["d-1"]).toBeDefined();
    await act(async () => vi.advanceTimersByTime(0));
    await flush();
    expect(FakeSocket.all).toHaveLength(2);
    expect(lastSocket().url).toContain("ticket=t2");
  });

  it("anything else: waits 1 s, then 2 s, ... and a snapshot resets the wait", async () => {
    const getTicket = tickets();
    renderHook(() => useLivePositions({ getTicket, WebSocketImpl }));
    await flush();
    lastSocket().drop(1006);
    await act(async () => vi.advanceTimersByTime(999));
    expect(FakeSocket.all).toHaveLength(1);
    await act(async () => vi.advanceTimersByTime(1));
    await flush();
    expect(FakeSocket.all).toHaveLength(2);

    lastSocket().drop(1011);
    await act(async () => vi.advanceTimersByTime(1999));
    expect(FakeSocket.all).toHaveLength(2);
    await act(async () => vi.advanceTimersByTime(1));
    await flush();
    expect(FakeSocket.all).toHaveLength(3);

    lastSocket().send({ type: "snapshot", positions: [] });
    lastSocket().drop(1006);
    await act(async () => vi.advanceTimersByTime(1000));
    await flush();
    expect(FakeSocket.all).toHaveLength(4);
  });

  it("no ticket (API down): retries; signed out: goes to sign-in, no socket", async () => {
    const getTicket = vi.fn<() => Promise<TicketResult>>().mockResolvedValueOnce(null).mockResolvedValue("signed_out");
    const onSignedOut = vi.fn();
    renderHook(() => useLivePositions({ getTicket, WebSocketImpl, onSignedOut }));
    await flush();
    expect(FakeSocket.all).toHaveLength(0);
    await act(async () => vi.advanceTimersByTime(1000));
    await flush();
    expect(onSignedOut).toHaveBeenCalledOnce();
    expect(FakeSocket.all).toHaveLength(0);
  });

  it("leaving the page closes the socket and stops reconnecting", async () => {
    const getTicket = tickets();
    const { unmount } = renderHook(() => useLivePositions({ getTicket, WebSocketImpl }));
    await flush();
    const ws = lastSocket();
    unmount();
    expect(ws.closed).toBe(1000);
    ws.drop(1000);
    await act(async () => vi.advanceTimersByTime(60_000));
    expect(FakeSocket.all).toHaveLength(1);
  });
});

describe("fetchTicket", () => {
  const ok = (body: object) => new Response(JSON.stringify(body), { status: 200 });
  const status = (s: number) => new Response("{}", { status: s });

  it("returns the ticket and the socket's URL", async () => {
    const post = vi.fn(async () => ok({ ticket: "t", url: "ws://x/v1/live", expiresAt: "" }));
    expect(await fetchTicket(post)).toMatchObject({ ticket: "t", url: "ws://x/v1/live" });
    expect(post).toHaveBeenCalledWith("/api/live/ticket", {});
  });

  it("an expired session is refreshed once, then the ticket asked for again", async () => {
    const post = vi
      .fn()
      .mockResolvedValueOnce(status(401))
      .mockResolvedValueOnce(status(200))
      .mockResolvedValueOnce(ok({ ticket: "t", url: "ws://x" }));
    expect(await fetchTicket(post)).toMatchObject({ ticket: "t" });
    expect(post.mock.calls.map((c) => c[0])).toEqual(["/api/live/ticket", "/api/auth/refresh", "/api/live/ticket"]);
  });

  it("signed out when the refresh is refused or the ticket still is; null for anything else", async () => {
    expect(await fetchTicket(vi.fn().mockResolvedValueOnce(status(401)).mockResolvedValueOnce(status(401)))).toBe("signed_out");
    expect(
      await fetchTicket(vi.fn().mockResolvedValueOnce(status(401)).mockResolvedValueOnce(status(200)).mockResolvedValueOnce(status(401))),
    ).toBe("signed_out");
    expect(await fetchTicket(vi.fn().mockResolvedValueOnce(status(503)))).toBeNull();
    expect(await fetchTicket(vi.fn().mockRejectedValueOnce(new TypeError("offline")))).toBeNull();
  });
});

function stop(i: number, over: Partial<RouteStop> = {}): RouteStop {
  return {
    id: `s-${i}`,
    sequence: i,
    location: { lat: 28.5 + i / 1000, lng: 77.2 },
    status: "pending",
    ...over,
  } as RouteStop;
}

function route(id: string, over: Partial<PlanRoute> = {}): PlanRoute {
  return {
    id,
    vehicle: { id: `v-${id}`, registrationNumber: `DL-1DM-${id}`, vehicleType: "Tata Ace" },
    driver: { id: `d-${id}`, name: `Driver ${id}` },
    path: null,
    pathSource: "osrm",
    stops: Array.from({ length: 4 }, (_, i) => stop(i + 1)),
    status: "planned",
    done: 0,
    notAttempted: 0,
    ...over,
  } as PlanRoute;
}

function plan(routes: PlanRoute[]): PlanDetail {
  return { id: "p-1", date: "2026-12-05", status: "published", version: 2, routesDetail: routes, unservedOrders: [] } as unknown as PlanDetail;
}

const DEPOT = { id: "dep-1", name: "Okhla Hub", location: { lat: 28.53, lng: 77.27 } };

async function showLive(p: PlanDetail | null, practiceHref: string | null = null) {
  const getTicket = tickets();
  render(
    <LiveOps
      date="2026-12-05"
      depot={DEPOT}
      plan={p}
      practiceHref={practiceHref}
      live={{ getTicket, WebSocketImpl: FakeSocket as unknown as typeof WebSocket }}
    />,
  );
  await flush();
  return lastSocket();
}

describe("Live Ops", () => {
  it("the public demo links to its practice plan (#20); other orgs have no link", async () => {
    await showLive(plan([route("1")]), "/route-planner?date=2026-12-05&plan=p-practice");
    expect(screen.getByRole("link", { name: "Practice planning →" })).toHaveAttribute(
      "href",
      "/route-planner?date=2026-12-05&plan=p-practice",
    );
    cleanup();
    await showLive(plan([route("1")]));
    expect(screen.queryByTestId("practice-plan-link")).toBeNull();
  });

  it("each started route's van, in its route's colour, and when its driver was last seen", async () => {
    const ws = await showLive(
      plan([
        route("1", { status: "in_progress", done: 1 }),
        route("2", { status: "in_progress" }),
        route("3"),
      ]),
    );
    expect(screen.getByTestId("live-status")).toHaveTextContent("Connecting");
    ws.send({ type: "snapshot", positions: [pos("d-1", { routeId: "1" })] });
    expect(screen.getByTestId("live-status")).toHaveTextContent("Live");
    expect(screen.getByTestId("on-the-road")).toHaveTextContent("2 on the road");

    const rows = screen.getAllByTestId("live-route");
    expect(within(rows[0]).getByText("Driver 1")).toBeInTheDocument();
    expect(within(rows[0]).getByTestId("last-seen")).toHaveTextContent("Seen just now");
    expect(within(rows[0]).getByText("1/4")).toBeInTheDocument();
    expect(within(rows[1]).getByTestId("last-seen")).toHaveTextContent("No location yet");
    expect(within(rows[2]).queryByTestId("last-seen")).toBeNull(); // not started

    expect(drawn.vans).toEqual([
      expect.objectContaining({ id: "d-1", label: "R1", color: routeStyle(1).color, stale: false, location: { lat: 28.53, lng: 77.21 } }),
    ]);

    // The van moves.
    ws.send({ type: "position", position: pos("d-1", { routeId: "1", time: new Date(NOW).toISOString(), location: { lat: 28.55, lng: 77.22 } }) });
    expect(drawn.vans[0].location).toEqual({ lat: 28.55, lng: 77.22 });
  });

  it("no ping for over 5 minutes: grey van, and the row says when it was last seen", async () => {
    const ws = await showLive(plan([route("1", { status: "in_progress" })]));
    ws.send({ type: "snapshot", positions: [pos("d-1", { routeId: "1", time: new Date(NOW - 6 * 60_000).toISOString() })] });
    expect(drawn.vans[0].stale).toBe(true);
    expect(screen.getByTestId("last-seen")).toHaveTextContent("Seen 6 min ago");
  });

  it("a position from the driver's other route (not this plan's) isn't drawn on this one", async () => {
    const ws = await showLive(plan([route("1", { status: "in_progress" })]));
    ws.send({ type: "snapshot", positions: [pos("d-1", { routeId: "another" }), pos("d-stranger")] });
    expect(drawn.vans).toEqual([]);
    expect(screen.getByTestId("last-seen")).toHaveTextContent("No location yet");
  });

  it("Show all vans fits the vans on the road (not a finished route's last position)", async () => {
    const ws = await showLive(
      plan([route("1", { status: "in_progress" }), route("2", { status: "in_progress" }), route("3", { status: "completed" })]),
    );
    const button = screen.getByTestId("show-all-vans");
    expect(button).toBeDisabled(); // no positions yet
    ws.send({
      type: "snapshot",
      positions: [
        pos("d-1", { routeId: "1", location: { lat: 28.45, lng: 77.03 } }),
        pos("d-2", { routeId: "2", location: { lat: 28.6, lng: 77.2 } }),
        pos("d-3", { routeId: "3", location: { lat: 28.7, lng: 77.1 } }),
      ],
    });
    expect(button).toBeEnabled();
    await act(async () => button.click());
    expect(drawn.focus).toEqual({ points: [{ lat: 28.45, lng: 77.03 }, { lat: 28.6, lng: 77.2 }] });

    // Again: a new request, so the map fits again even if nothing moved.
    const first = drawn.focus;
    await act(async () => button.click());
    expect(drawn.focus).not.toBe(first);
  });

  it("clicking a route flies to its van; clicking it again unselects it, without flying", async () => {
    const ws = await showLive(plan([route("1", { status: "in_progress" }), route("2", { status: "in_progress" })]));
    ws.send({ type: "snapshot", positions: [pos("d-1", { routeId: "1", location: { lat: 28.45, lng: 77.03 } })] });
    const [row1, row2] = screen.getAllByTestId("live-route");

    await act(async () => row1.click());
    expect(row1).toHaveAttribute("aria-pressed", "true");
    expect(drawn.focus).toEqual({ points: [{ lat: 28.45, lng: 77.03 }] });

    const flown = drawn.focus;
    await act(async () => row1.click());
    expect(row1).toHaveAttribute("aria-pressed", "false");
    expect(drawn.focus).toBe(flown); // no new request

    // A route with no position yet: selected (its stops are fitted), nowhere to fly.
    await act(async () => row2.click());
    expect(row2).toHaveAttribute("aria-pressed", "true");
    expect(drawn.focus).toBe(flown);
  });

  it("no published plan today: says so, and still connects", async () => {
    await showLive(null);
    expect(screen.getByTestId("live-empty")).toHaveTextContent("No published plan for today");
    expect(FakeSocket.all).toHaveLength(1);
  });
});

describe("Live Ops alerts (#87)", () => {
  async function axeViolations(): Promise<string[]> {
    const axe = (await import("axe-core")).default;
    vi.useRealTimers(); // axe runs on timers
    // Page-level rules (landmarks) are checked on the whole page by the shell e2e; jsdom can't
    // compute colours.
    const res = await axe.run(document.body, {
      rules: { "color-contrast": { enabled: false }, region: { enabled: false } },
    });
    return res.violations.map((v) => `${v.id}: ${v.help}`);
  }

  it("lists alerts; clicking one selects its van, × dismisses it, and they clear on their own", async () => {
    const ws = await showLive(plan([route("1", { status: "in_progress" }), route("2", { status: "in_progress" })]));
    ws.send({
      type: "snapshot",
      positions: [
        pos("d-1", { routeId: "1", time: new Date(NOW - 8 * 60_000).toISOString() }),
        pos("d-2", { routeId: "2", location: { lat: 28.7, lng: 77.0 }, stillSince: new Date(NOW - 20 * 60_000).toISOString() }),
      ],
    });
    const panel = screen.getByTestId("alerts-panel");
    const items = within(panel).getAllByTestId("alert");
    // Newest first: R1 lost its signal at 15:22, R2 stopped at 15:10.
    expect(items.map((i) => i.textContent)).toEqual([
      expect.stringContaining("No signal for 8 min"),
      expect.stringContaining("Not moving for 20 min"),
    ]);
    expect(items[0]).toHaveTextContent("R1 · DL-1DM-1 · Driver 1 · since 15:22");
    expect(screen.getByTestId("alerts-pill")).toHaveTextContent("Alerts2");

    await act(async () => within(items[1]).getByRole("button", { name: /^Long idle:/ }).click());
    expect(screen.getAllByTestId("live-route")[1]).toHaveAttribute("aria-pressed", "true");
    expect(drawn.focus).toEqual({ points: [{ lat: 28.7, lng: 77.0 }] });

    await act(async () => within(items[1]).getByRole("button", { name: /Dismiss/ }).click());
    expect(within(panel).getAllByTestId("alert")).toHaveLength(1);

    // R1's van is heard from again: its alert goes by itself.
    ws.send({ type: "position", position: pos("d-1", { routeId: "1", time: new Date(NOW).toISOString() }) });
    expect(within(panel).queryAllByTestId("alert")).toHaveLength(0);
    expect(screen.getByTestId("alerts-empty")).toBeInTheDocument();
    expect(await axeViolations()).toEqual([]);
  });

  it("the tablet pill opens the panel", async () => {
    await showLive(plan([route("1", { status: "in_progress" })]));
    const pill = screen.getByTestId("alerts-pill");
    expect(pill).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByTestId("alerts-panel").className).toMatch(/(^|\s)hidden(\s|$)/);
    await act(async () => pill.click());
    expect(pill).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("alerts-panel").className).not.toMatch(/(^|\s)hidden(\s|$)/);
    expect(await axeViolations()).toEqual([]);
  });

  it("no plan: no alerts", async () => {
    await showLive(null);
    expect(screen.queryByTestId("alerts-panel")).toBeNull();
    expect(screen.queryByTestId("alerts-pill")).toBeNull();
  });
});

describe("Live Ops KPI ribbon (#86)", () => {
  it("today's numbers from the plan, with a sparkline each; none without a plan", async () => {
    const done = (i: number, over: Partial<RouteStop>) =>
      stop(i, { status: "delivered", completedAt: new Date(NOW - 60 * 60_000).toISOString(), codCollectedPaise: 25_000, ...over });
    await showLive(
      plan([
        route("1", {
          status: "in_progress",
          startedAt: new Date(NOW - 3 * 3600_000).toISOString(),
          stops: [done(1, {}), done(2, { status: "failed", codCollectedPaise: null }), stop(3, { codAmountPaise: 10_000 }), stop(4)],
        }),
        route("2"),
      ]),
    );
    const ribbon = screen.getByTestId("kpi-ribbon");
    expect(within(ribbon).getByTestId("kpi-delivered")).toHaveTextContent("Delivered1of 8 stops");
    expect(within(ribbon).getByTestId("kpi-failed")).toHaveTextContent("Failed113% of stops");
    expect(within(ribbon).getByTestId("kpi-on-time")).toHaveTextContent("On time—no windowed stop yet");
    expect(within(ribbon).getByTestId("kpi-vans")).toHaveTextContent("Vans out1of 2 on the road");
    expect(within(ribbon).getByTestId("kpi-cash")).toHaveTextContent("Cash collected₹250of ₹100 due");
    expect(within(ribbon).getAllByTestId("sparkline")).toHaveLength(5);
    for (const c of within(ribbon).getAllByTestId("kpi-caption")) expect(c.parentElement).toHaveClass("whitespace-nowrap");
  });

  it("no plan: no ribbon", async () => {
    await showLive(null);
    expect(screen.queryByTestId("kpi-ribbon")).toBeNull();
  });
});
