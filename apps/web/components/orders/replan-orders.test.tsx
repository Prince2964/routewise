import type { Order } from "@routewise/shared";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OrdersTable, carriedOverText } from "./orders-table";
import { ReplanOrders } from "./replan-orders";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
const actions = vi.hoisted(() => ({ replanOrders: vi.fn(), cancelOrders: vi.fn() }));
vi.mock("@/app/(app)/(content)/orders/actions", () => actions);

beforeEach(() => {
  router.refresh.mockReset();
  actions.replanOrders.mockReset();
  actions.cancelOrders.mockReset();
});

function order(id: string, ref: string, over: Partial<Order> = {}): Order {
  return {
    id,
    externalRef: ref,
    customerName: "Meena Iyer",
    customerPhone: "+919000012345",
    address: {
      id: `a-${id}`,
      text: "Flat 12, Block C, Saket",
      area: "Block C, Saket",
      pincode: "110017",
      landmark: null,
      location: { lat: 28.5286, lng: 77.2193 },
      geocodeStatus: "ok",
      geocodeConfidence: 0.9,
      geocodeReason: null,
      geocodeProvider: "fake",
    },
    deliveryDate: "2026-12-04",
    demand: 1,
    timeWindowStartS: null,
    timeWindowEndS: null,
    codPaise: 0,
    status: "carried_over",
    planId: "p-1",
    notes: null,
    createdAt: "2026-12-04T04:00:00Z",
    carriedOverFrom: {
      date: "2026-12-04",
      planId: "p-1",
      routeId: "r-1",
      vehicle: "DL-1LA-4501",
      driver: "Suresh Yadav",
      stopStatus: "not_attempted",
    },
    ...over,
  };
}

const ORDERS = [order("o-1", "AWB1"), order("o-2", "AWB2"), order("o-3", "AWB3")];

describe("ReplanOrders (#80)", () => {
  it("shows where each order was left", () => {
    render(<ReplanOrders orders={ORDERS} today="2026-12-05" />);
    const rows = screen.getAllByTestId("carried-over-from");
    expect(rows[0]).toHaveTextContent("Not attempted on");
    expect(rows[0]).toHaveTextContent("Fri, 4 Dec · DL-1LA-4501 · Suresh Yadav");
    expect(carriedOverText({ ...ORDERS[0].carriedOverFrom!, driver: null, vehicle: null })).toBe("Fri, 4 Dec");
  });

  it("moves the ticked orders to a date, then refreshes", async () => {
    actions.replanOrders.mockResolvedValue({ ok: true, data: { updated: 2 } });
    render(<ReplanOrders orders={ORDERS} today="2026-12-05" />);
    const move = screen.getByRole("button", { name: "Move" });
    expect(move).toBeDisabled(); // nothing ticked yet
    await userEvent.click(screen.getByRole("checkbox", { name: "Select AWB1" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Select AWB3" }));
    expect(screen.getByText("2 orders selected")).toBeInTheDocument();
    const date = screen.getByLabelText("Move to");
    expect(date).toHaveAttribute("min", "2026-12-05");
    await userEvent.clear(date);
    await userEvent.type(date, "2026-12-06");
    await userEvent.click(move);
    expect(actions.replanOrders).toHaveBeenCalledWith(["o-1", "o-3"], "2026-12-06");
    expect(router.refresh).toHaveBeenCalled();
    expect(screen.getByText("Select orders to move or cancel")).toBeInTheDocument();
  });

  it("selects the whole page at once", async () => {
    render(<ReplanOrders orders={ORDERS} today="2026-12-05" />);
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all orders on this page" }));
    expect(screen.getByText("3 orders selected")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all orders on this page" }));
    expect(screen.getByText("Select orders to move or cancel")).toBeInTheDocument();
  });

  it("cancels only after confirming", async () => {
    actions.cancelOrders.mockResolvedValue({ ok: true, data: { updated: 1 } });
    render(<ReplanOrders orders={ORDERS} today="2026-12-05" />);
    await userEvent.click(screen.getByRole("checkbox", { name: "Select AWB2" }));
    await userEvent.click(screen.getByRole("button", { name: "Cancel orders" }));
    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getByText("Cancel 1 order?")).toBeInTheDocument();
    expect(actions.cancelOrders).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel 1 order" }));
    expect(actions.cancelOrders).toHaveBeenCalledWith(["o-2"]);
  });

  it("shows why the API refused", async () => {
    actions.replanOrders.mockResolvedValue({
      ok: false,
      code: "orders_changed",
      message: "1 of these orders changed since you looked. Reload and try again.",
      fieldErrors: {},
    });
    render(<ReplanOrders orders={ORDERS} today="2026-12-05" />);
    await userEvent.click(screen.getByRole("checkbox", { name: "Select AWB1" }));
    await userEvent.click(screen.getByRole("button", { name: "Move" }));
    expect(screen.getByRole("alert")).toHaveTextContent("changed since you looked");
    expect(router.refresh).not.toHaveBeenCalled();
  });
});

describe("OrdersTable's Route column", () => {
  it("names the order's route and links to it in the planner (not 'Unassigned' next to 'Assigned')", () => {
    const route = { planId: "p-9", date: "2026-12-05", routeId: "r-9", vehicle: "DL-1LA-4502", driver: "Ravi Kumar" };
    render(
      <OrdersTable
        orders={[
          order("o-1", "AWB1", { status: "assigned", carriedOverFrom: null, route }),
          order("o-2", "AWB2", { status: "pending", planId: null, carriedOverFrom: null }),
          order("o-3", "AWB3", { status: "planned", planId: "p-9", carriedOverFrom: null, route: null }),
        ]}
      />,
    );
    const link = screen.getByTestId("order-route");
    expect(link).toHaveTextContent("DL-1LA-4502 · Ravi Kumar");
    expect(link).toHaveAttribute("href", "/route-planner?date=2026-12-05&plan=p-9&route=r-9");
    const rows = screen.getAllByTestId("order-row");
    expect(rows[1]).toHaveTextContent("Unassigned");
    expect(rows[2]).toHaveTextContent("Not on a route");
  });
});
