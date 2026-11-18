import type { Order } from "@routewise/shared";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { parseLatLng } from "@/lib/latlng";

import { PinReview } from "./pin-review";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/orders",
  useSearchParams: () => new URLSearchParams("tab=needs_review&review=o-1"),
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
// No WebGL in jsdom: a stand-in map that can "drag" the pin.
vi.mock("./pin-map", () => ({
  PinMap: ({ onMove, attribution }: { onMove: (p: { lat: number; lng: number }) => void; attribution?: string }) => (
    <button type="button" onClick={() => onMove({ lat: 28.53, lng: 77.22 })}>
      fake map ({attribution})
    </button>
  ),
}));

beforeEach(() => {
  router.push.mockReset();
});

const order: Order = {
  id: "o-1",
  externalRef: "AWB1048",
  customerName: "Meena Iyer",
  customerPhone: "+919000012345",
  address: {
    id: "a-1",
    text: "Flat 12, Block C, Saket",
    area: "Block C, Saket",
    pincode: "110017",
    landmark: "Near PVR",
    location: { lat: 28.5286, lng: 77.2193 },
    geocodeStatus: "low_confidence",
    geocodeConfidence: 0.3,
    geocodeReason: "pincode_mismatch",
    geocodeProvider: "mappls",
  },
  deliveryDate: "2026-11-19",
  demand: 1,
  timeWindowStartS: null,
  timeWindowEndS: null,
  codPaise: 0,
  status: "pending",
  planId: null,
  notes: null,
  createdAt: "2026-11-19T04:00:00Z",
};

describe("parseLatLng", () => {
  it.each([
    ["28.5291, 77.2190", { lat: 28.5291, lng: 77.219 }],
    ["28.5291 77.219", { lat: 28.5291, lng: 77.219 }],
    ["https://www.openstreetmap.org/#map=18/28.5/77.2 @28.5291,77.2190,17z", { lat: 28.5291, lng: 77.219 }],
    ["https://maps.example/?q=28.5291,77.2190", { lat: 28.5291, lng: 77.219 }],
  ])("%s", (text, expected) => {
    expect(parseLatLng(text)).toEqual(expected);
  });

  it("rejects text and points outside India (swapped order)", () => {
    expect(parseLatLng("Saket")).toEqual({ error: expect.stringContaining("latitude, longitude") });
    expect(parseLatLng("77.219, 28.5291")).toEqual({ error: expect.stringContaining("outside India") });
  });
});

describe("PinReview", () => {
  it("explains why the pin needs review and credits the provider", () => {
    render(<PinReview order={order} pincode={null} nextHref={null} save={vi.fn()} />);
    expect(screen.getByTestId("review-reason")).toHaveTextContent("a different pincode");
    expect(screen.getByText("fake map (Geocoding: Mappls)")).toBeInTheDocument();
    expect(screen.getByLabelText("Coordinates")).toHaveValue("28.528600, 77.219300");
  });

  it("saves a dragged pin and moves on to the next flagged order", async () => {
    const save = vi.fn().mockResolvedValue({ ok: true, data: order.address });
    render(<PinReview order={order} pincode={null} nextHref="/orders?review=o-2" save={save} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /fake map/ }));
    expect(screen.getByLabelText("Coordinates")).toHaveValue("28.530000, 77.220000");
    await user.click(screen.getByRole("button", { name: "Save pin" }));
    expect(save).toHaveBeenCalledWith("a-1", { lat: 28.53, lng: 77.22 });
    expect(router.push).toHaveBeenCalledWith("/orders?review=o-2");
  });

  it("validates typed coordinates and shows server errors", async () => {
    const save = vi.fn().mockResolvedValue({
      ok: false,
      code: "validation_error",
      message: "request is invalid",
      fieldErrors: { location: "That point is outside India: check latitude and longitude" },
    });
    render(<PinReview order={order} pincode={null} nextHref={null} save={save} />);
    const user = userEvent.setup();
    const field = screen.getByLabelText("Coordinates");
    await user.clear(field);
    await user.type(field, "somewhere");
    await user.click(screen.getByRole("button", { name: "Save pin" }));
    expect(screen.getByRole("alert")).toHaveTextContent("latitude, longitude");
    expect(save).not.toHaveBeenCalled();

    await user.clear(field);
    await user.type(field, "28.6, 77.2");
    await user.click(screen.getByRole("button", { name: "Save pin" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("outside India");
  });
});
