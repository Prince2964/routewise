// Domain types shared by apps/web and apps/driver.
// Keep these in sync with the Pydantic schemas in api/app/schemas.py.

export type LatLng = {
  lat: number;
  lng: number;
};

export type Stop = {
  id: string;
  label: string;
  location: LatLng;
  /** Units of load delivered at this stop. */
  demand: number;
  /** Optional time window, seconds since start of day. */
  timeWindow?: [start: number, end: number];
  serviceTimeSeconds?: number;
};

export type Vehicle = {
  id: string;
  name: string;
  capacity: number;
  depot: LatLng;
};

export type RouteStatus = "planned" | "in_progress" | "completed";

export type Route = {
  id: string;
  vehicleId: string;
  stopIds: string[];
  distanceMeters: number;
  durationSeconds: number;
  status: RouteStatus;
};

export type HealthResponse = {
  status: "ok";
  version: string;
};
