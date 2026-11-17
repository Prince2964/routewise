// Domain types shared by apps/web and apps/driver.
// Keep these in sync with the Pydantic schemas in api/app/schemas.py.

/**
 * Money in integer paise (₹1 = 100 paise). All amounts are whole paise, never rupees or
 * floats; convert to rupees only for display. Fields are named `*Paise`.
 */
export type Paise = number;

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

export type CheckResult = {
  status: "ok" | "error";
  durationMs: number;
  /** Exception type or "timeout"; never connection details. */
  error?: string;
};

/** GET /ready: 200 when every check passes, 503 otherwise. */
export type ReadyResponse = {
  status: "ok" | "unavailable";
  checks: Record<string, CheckResult>;
};

export type ApiErrorDetail = {
  /** Where the problem is, e.g. ["body", "stops", "0", "lat"]. */
  loc: string[];
  message: string;
  type: string;
};

/** The body of every error response from the API. */
export type ApiError = {
  error: {
    /** Stable, machine-readable, e.g. "not_found", "validation_error". */
    code: string;
    message: string;
    /** Same as the X-Request-ID response header; quote it when reporting a problem. */
    requestId: string | null;
    /** Only for validation errors: one entry per invalid field. */
    details?: ApiErrorDetail[];
  };
};
