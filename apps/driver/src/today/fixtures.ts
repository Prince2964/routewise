// Test data for today's route (invented, like the demo org's).
import type { DriverRoute, DriverStop, DriverToday } from "@routewise/shared";

export function stop(n: number, over: Partial<DriverStop> = {}): DriverStop {
  return {
    id: `stop-${n}`,
    sequence: n,
    status: "pending",
    orderId: `order-${n}`,
    externalRef: `DEMO-S${String(n).padStart(3, "0")}`,
    customerName: `Customer ${n}`,
    customerPhone: `+9190000300${String(n).padStart(2, "0")}`,
    address: `House ${n}, Saket, Delhi NCR`,
    landmark: n === 1 ? "Near the metro station" : null,
    pincode: "110017",
    location: { lat: 28.52 + n / 1000, lng: 77.21 },
    timeWindowStartS: 10 * 3600,
    timeWindowEndS: 13 * 3600,
    plannedArrivalS: 9 * 3600 + n * 20 * 60,
    plannedDepartureS: 9 * 3600 + n * 20 * 60 + 300,
    demand: 2,
    codAmountPaise: n === 1 ? 49900 : 0,
    notes: n === 1 ? "Ring twice" : null,
    completedAt: null,
    codeSent: true,
    ...over,
  };
}

export function route(over: Partial<DriverRoute> = {}, stops = 3): DriverRoute {
  return {
    id: "route-1",
    planId: "plan-1",
    status: "planned",
    startedAt: null,
    completedAt: null,
    vehicle: { id: "van-2", registrationNumber: "DL-1DM-1002", vehicleType: "Mahindra Supro" },
    depot: { id: "depot-1", name: "Okhla Hub", address: "Okhla Phase III", location: null },
    plannedStartS: 9 * 3600,
    plannedEndS: 13 * 3600,
    plannedDistanceM: 18500,
    plannedDurationS: 4 * 3600,
    stops: Array.from({ length: stops }, (_, i) => stop(i + 1)),
    ...over,
  };
}

export function today(r: DriverRoute | null, date = "2026-11-22"): DriverToday {
  return { date, timezone: "Asia/Kolkata", serverTime: `${date}T04:00:00Z`, route: r };
}
