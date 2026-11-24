import { route } from "../today/fixtures";
import type { OutboxAction } from "./outbox";
import { overlay, reflected } from "./overlay";

function action(over: Partial<OutboxAction>): OutboxAction {
  return {
    id: "a1",
    seq: 1,
    userId: "u2",
    kind: "complete_stop",
    routeId: "route-1",
    stopId: null,
    body: { clientActionId: "a1" },
    photo: null,
    status: "queued",
    attempts: 0,
    nextAttemptAt: 0,
    error: null,
    serverStatus: null,
    createdAt: 0,
    ...over,
  };
}

test("an End not sent yet: the route shows ended and its open stops not attempted (#60)", () => {
  const r = route({ status: "in_progress", startedAt: "2026-11-22T03:00:00Z" }, 3);
  r.stops[0] = { ...r.stops[0], status: "delivered" };
  const end = action({
    kind: "complete_route",
    body: { clientActionId: "a1", completedAt: "2026-11-22T12:00:00Z" },
  });
  const view = overlay(r, [end], []);
  expect(view.endWaiting).toBe(true);
  expect(view.route?.status).toBe("completed");
  expect(view.route?.completedAt).toBe("2026-11-22T12:00:00Z");
  expect(view.route?.stops.map((s) => s.status)).toEqual(["delivered", "not_attempted", "not_attempted"]);
});

test("a delivery not sent yet carries the cash entered, for the summary", () => {
  const r = route({ status: "in_progress" }, 2);
  const deliver = action({
    stopId: "stop-1",
    body: { clientActionId: "a1", outcome: "delivered", codCollectedPaise: 45000 },
  });
  const view = overlay(r, [deliver], []);
  expect(view.route?.stops[0]).toMatchObject({ status: "delivered", codCollectedPaise: 45000 });
  const sent = overlay(r, [], [{ kind: "complete_stop", outcome: "delivered", codCollectedPaise: 100, routeId: "route-1", stopId: "stop-1" }]);
  expect(sent.route?.stops[0].codCollectedPaise).toBe(100);
});

test("a sent End is forgotten once the server's route shows it ended", () => {
  const c = { kind: "complete_route" as const, routeId: "route-1", stopId: null };
  expect(reflected(route({ status: "in_progress" }), c)).toBe(false);
  expect(reflected(route({ status: "completed" }), c)).toBe(true);
});
