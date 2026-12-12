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
  /** The git commit the API process was started from ("unknown" when it can't tell). */
  commit: string;
  /** When that commit was made (ISO 8601), or null. The driver app warns in dev when it's older. */
  commitTime?: string | null;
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
    /** Validation errors (422) and field conflicts (409): one entry per field, loc ["body", field]. */
    details?: ApiErrorDetail[];
  };
};

// --- Auth (#8) -------------------------------------------------------------

export type Role = "org_admin" | "dispatcher" | "driver";

/** POST /v1/auth/login */
export type LoginRequest = { email: string; password: string };

/** POST /v1/auth/otp/request. Any common format; India (+91) is the default country. */
export type OtpRequest = { phone: string };

/** 202 from /v1/auth/otp/request: the same whether or not the phone belongs to a driver. */
export type OtpRequestResponse = { expiresInS: number; retryAfterS: number };

/** POST /v1/auth/otp/verify */
export type OtpVerifyRequest = { phone: string; code: string };

/** POST /v1/auth/refresh and /v1/auth/logout */
export type RefreshRequest = { refreshToken: string };

export type User = {
  id: string;
  orgId: string;
  name: string;
  role: Role;
  email: string | null;
  /** E.164, e.g. "+919000000001" */
  phone: string | null;
};

/** Login, OTP verify and refresh. Every refresh returns a new refreshToken: store it. */
export type AuthResponse = {
  accessToken: string;
  refreshToken: string;
  tokenType: "bearer";
  /** Seconds until accessToken expires; refresh before then (401 "token_expired" after). */
  expiresIn: number;
  user: User;
};

export type Org = {
  id: string;
  name: string;
  slug: string;
  timezone: string;
  /** The public demo's org (#120). */
  isDemo: boolean;
};

/** GET /v1/me */
export type MeResponse = { user: User; org: Org };

/** GET /v1/users (Org Admin) */
export type UserListItem = User & { isActive: boolean; lastLoginAt: string | null };

/** GET /v1/driver/me (Driver) */
export type DriverMeResponse = {
  id: string;
  name: string;
  phone: string | null;
  defaultVehicle: { id: string; name: string | null; registrationNumber: string | null } | null;
};

/** not_attempted (#60): the route ended before the driver got to it. */
export type RouteStopStatus = "pending" | "arrived" | "delivered" | "failed" | "skipped" | "not_attempted";

/**
 * One stop as the driver needs it. Never carries the customer's delivery code (#16). Once the
 * route has ended (#60), the customer's details (name, phone, address, landmark, pincode,
 * location, notes) are null: statuses and amounts stay, for the end-of-day summary.
 */
export type DriverStop = {
  /** The route stop's id. */
  id: string;
  sequence: number;
  status: RouteStopStatus;
  orderId: string;
  externalRef: string;
  customerName: string | null;
  /** E.164 */
  customerPhone: string | null;
  /** null only once the route has ended. */
  address: string | null;
  landmark: string | null;
  pincode: string | null;
  /** null: no pin; navigate by address. */
  location: LatLng | null;
  /** Seconds since midnight. */
  timeWindowStartS: number | null;
  timeWindowEndS: number | null;
  /** The ETA: when service starts, seconds since midnight. */
  plannedArrivalS: number | null;
  plannedDepartureS: number | null;
  demand: number;
  /** Cash to collect; 0 when prepaid. */
  codAmountPaise: Paise;
  notes: string | null;
  completedAt: string | null;
  /**
   * A delivery code reached the customer (#16): ask for it. Never the code itself. False for a
   * route started before codes existed, or a customer with no phone.
   */
  codeSent: boolean;
  /** Cash the driver recorded on a delivery (#60: cash to hand in). */
  codCollectedPaise?: Paise | null;
  /** A visitor's demo route only (#146): the code to show, labelled as a demo. Never set for a
   * real customer. */
  demoCode?: string | null;
};

export type DriverRoute = {
  id: string;
  planId: string;
  status: RouteStatus;
  startedAt: string | null;
  completedAt: string | null;
  vehicle: { id: string; registrationNumber: string | null; vehicleType: string | null };
  depot: { id: string; name: string; address: string | null; location: LatLng | null };
  plannedStartS: number | null;
  plannedEndS: number | null;
  plannedDistanceM: number;
  plannedDurationS: number;
  stops: DriverStop[];
  /** A demo org's route (#146): never share location. */
  demo?: boolean;
  /** A visitor's route ("Try the driver app"): demo codes; the photo stays on the phone. */
  visitor?: boolean;
};

/**
 * GET /v1/driver/today (Driver). `route` is null when none is assigned; the app shows a route
 * it had cached for the same `date` as withdrawn. Send the last ETag as If-None-Match: an
 * unchanged route gets an empty 304.
 */
export type DriverToday = {
  /** Today in the org's timezone, YYYY-MM-DD. */
  date: string;
  /** IANA name, e.g. "Asia/Kolkata". */
  timezone: string;
  serverTime: string;
  route: DriverRoute | null;
};

/** PATCH /v1/users/{id} (Org Admin). Deactivating signs the user out (refresh tokens revoked). */
export type UserUpdate = { isActive: boolean };

// --------------------------------------------------------------------------- fleet (#10)
// Clock times are seconds since midnight. `capacity` is load units (what the solver uses);
// `capacityKg` is informational for now.

export type DepotRef = { id: string; name: string };

/** GET /v1/depots */
export type Depot = DepotRef & {
  address: string | null;
  pincode: string | null;
  location: LatLng;
};

/** POST /v1/depots (Org Admin) */
export type DepotCreate = {
  name: string;
  address?: string | null;
  pincode?: string | null;
  location: LatLng;
};

export type DriverRef = { id: string; name: string };

/** GET /v1/vehicles, /v1/vehicles/{id} */
export type Vehicle = {
  id: string;
  /** Normalized, e.g. "DL-1LA-1120". */
  registrationNumber: string | null;
  /** The registration doesn't match a known Indian format (it was accepted anyway). */
  registrationUnusual: boolean;
  name: string | null;
  vehicleType: string | null;
  capacity: number;
  capacityKg: number | null;
  depot: DepotRef | null;
  shiftStartS: number;
  shiftEndS: number;
  defaultDriver: DriverRef | null;
  isActive: boolean;
  createdAt: string;
  updatedAt: string;
};

/** POST /v1/vehicles. PATCH takes any subset (null clears an optional field). */
export type VehicleCreate = {
  registrationNumber: string;
  vehicleType?: string | null;
  capacity: number;
  capacityKg?: number | null;
  depotId?: string | null;
  shiftStartS?: number;
  shiftEndS?: number;
  /** Makes this driver the vehicle's only default driver (moved off any other vehicle). */
  defaultDriverId?: string | null;
  isActive?: boolean;
};
export type VehicleUpdate = Partial<VehicleCreate>;

export type VehicleSummary = {
  id: string;
  registrationNumber: string | null;
  vehicleType: string | null;
};

/** GET /v1/drivers, /v1/drivers/{id} */
export type Driver = {
  id: string;
  userId: string | null;
  name: string;
  /** E.164, e.g. "+919000000002" */
  phone: string | null;
  licenceNumber: string | null;
  defaultVehicle: VehicleSummary | null;
  /** The default vehicle's depot. */
  depot: DepotRef | null;
  isActive: boolean;
  createdAt: string;
  updatedAt: string;
};

/** POST /v1/drivers (creates the driver's OTP login too). PATCH takes any subset; changing the
 * phone or deactivating signs the driver out. */
export type DriverCreate = {
  name: string;
  /** Any common format; +91 is the default. */
  phone: string;
  licenceNumber?: string | null;
  defaultVehicleId?: string | null;
  isActive?: boolean;
};
export type DriverUpdate = Partial<DriverCreate>;

// --------------------------------------------------------------------------- orders (#11)

export type GeocodeStatus =
  | "pending"
  | "ok"
  | "low_confidence"
  | "pincode_fallback"
  | "failed"
  | "manual";

/**
 * pending: on no route; planned: on a draft plan's route; assigned: on a published route;
 * carried_over (#60): its route ended without a visit, waiting for a dispatcher to replan it.
 */
export type OrderStatus =
  | "pending"
  | "planned"
  | "assigned"
  | "out_for_delivery"
  | "delivered"
  | "failed"
  | "cancelled"
  | "carried_over";

export type OrderAddress = {
  id: string;
  text: string;
  /** Short label for tables, e.g. "Block C, Saket". */
  area: string;
  pincode: string | null;
  landmark: string | null;
  location: LatLng | null;
  geocodeStatus: GeocodeStatus;
  geocodeConfidence: number | null;
  /** Why the pin needs review; null when it doesn't. */
  geocodeReason: GeocodeReason | null;
  /** Who placed the pin: a provider, "pincode" (centroid) or "manual". */
  geocodeProvider: string | null;
};

export type GeocodeReason =
  | "pincode_mismatch"
  | "far_from_pincode"
  | "low_confidence"
  | "pincode_fallback"
  | "not_found";

/** GET /v1/pincodes/{pincode}: context for the review map. */
export type PincodeInfo = {
  pincode: string;
  district: string | null;
  state: string | null;
  location: LatLng;
  /** "geonames" centroids can be kilometres off. */
  source: string;
};

/** GET /v1/orders (items), GET /v1/orders/{id} */
export type Order = {
  id: string;
  externalRef: string;
  customerName: string | null;
  /** E.164. Personal data: mask it in lists. */
  customerPhone: string | null;
  address: OrderAddress;
  /** YYYY-MM-DD */
  deliveryDate: string;
  demand: number;
  timeWindowStartS: number | null;
  timeWindowEndS: number | null;
  codPaise: Paise;
  status: OrderStatus;
  planId: string | null;
  notes: string | null;
  createdAt: string;
  /** Carried-over and failed orders only: the route that left them undelivered (#80). */
  carriedOverFrom?: CarriedOverFrom | null;
  /** The route it's on in its current plan (none: unplanned, or unserved by the plan). */
  route?: OrderRoute | null;
};

/** The route an order is on in its current plan (the Orders page's Route column). */
export type OrderRoute = {
  planId: string;
  /** YYYY-MM-DD: the plan's day */
  date: string;
  routeId: string;
  /** Registration number, or the vehicle's name */
  vehicle: string | null;
  driver: string | null;
};

/** Where a carried-over or failed order was left (#80). */
export type CarriedOverFrom = {
  /** YYYY-MM-DD: the plan's day */
  date: string;
  planId: string;
  routeId: string;
  /** Registration number, or the vehicle's name */
  vehicle: string | null;
  driver: string | null;
  stopStatus: "not_attempted" | "failed";
};

export type OrderTab =
  | "all"
  | "needs_review"
  | "unassigned"
  | "delivered"
  | "failed"
  /** Carried-over orders (#80), of any date */
  | "needs_replanning";

/** GET /v1/orders?date=&tab=&q=&fromRoute=&page=&pageSize= */
export type OrderList = {
  items: Order[];
  total: number;
  page: number;
  pageSize: number;
  counts: {
    all: number;
    needsReview: number;
    unassigned: number;
    delivered: number;
    failed: number;
    /** Every carried-over order, whatever the date */
    needsReplanning: number;
  };
};

/** POST /v1/orders/replan (#80): carried-over or failed orders to a date (today or later). */
export type OrdersReplanRequest = { orderIds: string[]; deliveryDate: string };
/** POST /v1/orders/cancel (#80) */
export type OrdersCancelRequest = { orderIds: string[] };
export type OrdersChanged = { updated: number };

export type ImportStatus =
  | "staged"
  | "validated"
  | "queued"
  | "importing"
  | "geocoding"
  | "done"
  | "failed";

export type ImportField = { key: string; label: string; required: boolean; example: string };

export type ImportIssue = {
  /** As in the spreadsheet: the header is row 1. */
  row: number;
  field: string;
  level: "error" | "warning";
  message: string;
  /** The cell as uploaded. */
  value: string | null;
};

/** POST /v1/imports, GET /v1/imports/{id} and the other import steps. */
export type OrderImport = {
  id: string;
  filename: string;
  fileKind: "csv" | "xlsx";
  status: ImportStatus;
  headers: string[];
  sampleRows: string[][];
  /** field key -> column index */
  mapping: Record<string, number>;
  mappingSource: "auto" | "saved" | "user" | null;
  fields: ImportField[];
  deliveryDate: string | null;
  onDuplicate: "skip" | "update";
  totalRows: number;
  validRows: number;
  warningRows: number;
  errorRows: number;
  skippedRows: number;
  existingRefs: number;
  createdOrders: number;
  updatedOrders: number;
  unchangedOrders: number;
  geocode: {
    total: number;
    done: number;
    /** Already located in the org's address book: no lookup. */
    cached: number;
    /** Located now (including low-confidence pins). */
    new: number;
    /** Located now with low confidence: needs review. */
    low: number;
    /** Pinned at the pincode centroid: needs review. */
    approx: number;
    failed: number;
  };
  issues: ImportIssue[];
  error: string | null;
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
};

// ---------------------------------------------------------------- plans (#12, #13)
// Mirrors PlanSummary / PlanDetail / JobOut in api/app/schemas.py.

export type PlanStatus = "draft" | "optimizing" | "ready" | "published" | "failed";
export type JobStatus = "queued" | "running" | "done" | "failed";
/** "removed": a dispatcher took it off its route (#14). */
export type UnservedReason =
  | "no_location"
  | "too_large"
  | "outside_shifts"
  | "no_room"
  | "removed";

export type PlanWarning = { code: string; level: "high" | "info"; message: string };

export type Job = {
  id: string;
  kind: "optimize_plan";
  planId: string | null;
  status: JobStatus;
  /** "matrix", "solving", "checking", "paths", "saving" */
  stage: string | null;
  /** 0..1 */
  progress: number;
  result: Record<string, unknown> | null;
  error: string | null;
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
};

/** Optimized vs the nearest-neighbour baseline. Only present when the optimized plan served
 * at least as many stops as the baseline (fewer km for less work wouldn't be a saving). */
export type PlanSavings = {
  baselineDistanceM: number;
  /** Baseline minus optimized (negative if the baseline was shorter). */
  distanceM: number;
  percent: number;
  /** Km saved x cost per km, plus vans saved x cost per van-day. */
  rupeesPaise: Paise;
  /** Stops served beyond the baseline (>= 0). */
  extraStops: number;
  /** Baseline vans minus the plan's (negative if the plan used more). */
  vansSaved: number;
};

export type PlanSummary = {
  id: string;
  /** YYYY-MM-DD */
  date: string;
  depot: DepotRef;
  depotLocation: LatLng | null;
  name: string | null;
  status: PlanStatus;
  error: string | null;
  orders: number;
  routes: number;
  /** Stops on routes. */
  served: number;
  unserved: number;
  totalDistanceM: number | null;
  totalDurationS: number | null;
  matrixSource: "osrm" | "haversine" | null;
  warnings: PlanWarning[];
  optimizedAt: string | null;
  createdAt: string;
  baselineDistanceM: number | null;
  baselineServed: number | null;
  baselineVehicles: number | null;
  savings: PlanSavings | null;
  costPerKmPaise: Paise;
  /** What a van costs per day it's used: the solver's van cost, and "1 van fewer" in ₹. */
  costPerVehicleDayPaise: Paise;
  /** Optimistic locking (#14): send it with every change; a stale one gets 409 plan_changed. */
  version: number;
  /** Total km when the last optimize finished. */
  optimizedDistanceM: number | null;
  /** What manual edits cost: total minus optimized (null until optimized). */
  manualEditsDistanceM: number | null;
  /** Lateness up to this is a soft note ("+3 min"); beyond it, a warning. */
  lateGraceMinutes: number;
  publishedAt: string | null;
  publishedBy: UserRef | null;
  /**
   * Demo orgs (#20): "live" (the simulator drives it), "practice" (changed and published
   * freely, never reaches drivers), else null.
   */
  demoKind: DemoPlanKind | null;
  /** This user may look at the plan but not change it (a live demo plan, for a visitor). */
  viewOnly: boolean;
};

export type DemoPlanKind = "live" | "practice" | "visitor";

/** How late a stop is: within the org's grace minutes, or beyond them. */
export type Lateness = "grace" | "late";

export type PlanEventKind =
  | "edit"
  | "undo"
  | "optimize"
  | "publish"
  | "unpublish"
  | "driver_change";

export type UserRef = { id: string; name: string };

/** The latest change to a plan ("Edited by Amit Sharma · 14:32"); by is null for the system. */
export type PlanChange = { kind: PlanEventKind; by: UserRef | null; at: string };

/** Whether the current user can undo now; if not, why (the button's tooltip). */
export type PlanUndo = { possible: boolean; message: string | null };

export type PlanViolations = {
  /** Late beyond the grace minutes. */
  lateStops: number;
  /** Late, but within the grace minutes. */
  graceStops: number;
  overCapacityRoutes: number;
  overShiftRoutes: number;
};

/** POST /v1/plans/{id}/edits: move one order. toRouteId null takes it off its route. */
export type PlanEditInput = {
  version: number;
  orderId: string;
  toRouteId: string | null;
  /** 0-based position on the target route (clamped to its length). */
  toIndex: number;
};

/** POST /v1/plans/{id}/optimize */
export type OptimizeInput = {
  timeLimitS?: number;
  /** After manual edits: keep edited (locked) routes and orders taken off routes. */
  keepEdits?: boolean;
  /** The version the dispatcher saw; a stale one gets 409 plan_changed. */
  version?: number;
};

/**
 * POST /v1/plans/{id}/publish. 409 cannot_publish (details: past_date, no_driver,
 * driver_twice, inactive_driver) or has_violations (late, over_capacity, over_shift: resend
 * with acceptViolations).
 */
export type PublishInput = { version: number; acceptViolations?: boolean };

/** PUT /v1/plans/{id}/routes/{routeId}/driver. Published routes: until the route starts. */
export type RouteDriverInput = { version: number; driverId: string | null };

export type PlanEvent = {
  id: string;
  kind: PlanEventKind;
  version: number;
  by: UserRef | null;
  at: string;
  undone: boolean;
  detail: Record<string, unknown>;
};

export type RouteStop = {
  id: string;
  sequence: number;
  orderId: string;
  externalRef: string;
  customerName: string | null;
  area: string;
  location: LatLng | null;
  /** Seconds since midnight: when service starts. */
  plannedArrivalS: number | null;
  plannedDepartureS: number | null;
  timeWindowStartS: number | null;
  timeWindowEndS: number | null;
  demand: number;
  /** Seconds after the window closed (0 = on time). */
  lateS: number;
  lateness: Lateness | null;
  /** What the driver did (#71), once the plan is published. */
  status: RouteStopStatus;
  /** The driver marked arriving (on time counts from here, else from completedAt). */
  arrivedAt: string | null;
  completedAt: string | null;
  failureReason: FailureReason | null;
  /** The phone sent it over an hour after it happened. */
  syncedLate: boolean;
  /** A delivery photo (#16): the console opens it through /api/pod-photo/{stopId}. */
  hasPhoto: boolean;
  /** The customer's delivery code (#16), on deliveries only. */
  codeStatus: CodeStatus | null;
  /** The photo was deleted after the org's retention period (90 days by default). */
  photoDeleted: boolean;
  /** Cash to collect, and what the driver recorded on delivery. */
  codAmountPaise: Paise;
  codCollectedPaise: Paise | null;
  /** The driver's note on a failed delivery. */
  note: string | null;
};

export type PlanRoute = {
  id: string;
  vehicle: VehicleSummary;
  capacity: number;
  driver: DriverRef | null;
  /** Encoded polyline (precision 6), depot -> stops -> depot. */
  path: string | null;
  /** "straight": road data was unavailable; draw dashed, marked approximate. */
  pathSource: "osrm" | "straight" | null;
  plannedDistanceM: number;
  plannedDurationS: number;
  plannedStartS: number | null;
  plannedEndS: number | null;
  load: number;
  stops: RouteStop[];
  /** Seconds since midnight. */
  shiftEndS: number;
  /** Load beyond capacity (0 = fits). */
  overCapacity: number;
  /** Back this long after the shift ends (0 = in time). */
  overShiftS: number;
  /** Edited by hand: "keep my changes" re-optimizes around it. */
  locked: boolean;
  status: RouteStatus;
  startedAt: string | null;
  /** The driver ended it (#60). */
  completedAt: string | null;
  /** Stops delivered, failed or skipped. */
  done: number;
  /** The route ended before the driver got to these (#60): their orders need replanning. */
  notAttempted: number;
};

/** What the driver did at a stop: the progress fields of `RouteStop` (#17). */
export type StopProgress = Pick<
  RouteStop,
  | "id"
  | "status"
  | "arrivedAt"
  | "completedAt"
  | "failureReason"
  | "syncedLate"
  | "hasPhoto"
  | "codeStatus"
  | "photoDeleted"
  | "codCollectedPaise"
  | "note"
>;

export type RouteProgress = Pick<PlanRoute, "id" | "status" | "startedAt" | "completedAt" | "done" | "notAttempted"> & {
  stops: StopProgress[];
};

/**
 * GET /v1/plans/{id}/progress (#17): only what changes while drivers work, with an ETag. The
 * planner polls it instead of reloading the plan; a different `version` means the plan itself
 * changed (reload it).
 */
export type PlanProgress = {
  planId: string;
  version: number;
  status: PlanStatus;
  started: boolean;
  routes: RouteProgress[];
};

export type UnservedOrder = {
  orderId: string;
  externalRef: string;
  reason: UnservedReason;
  customerName: string | null;
  area: string;
  location: LatLng | null;
};

export type PlanDetail = PlanSummary & {
  routesDetail: PlanRoute[];
  unservedOrders: UnservedOrder[];
  latestJob: Job | null;
  violations: PlanViolations;
  lastChange: PlanChange | null;
  undo: PlanUndo;
  /** A driver has started (a route in progress or a stop visited): unpublish is refused. */
  started: boolean;
};

export * from "./design";
export * from "./registration";

// --- Driver actions (#16): the app's outbox ------------------------------------------------

/** Why a delivery failed. Codes on the wire; the app shows translated labels. */
export type FailureReason = "customer_not_available" | "address_not_found" | "refused" | "other";
export const FAILURE_REASONS: readonly FailureReason[] = [
  "customer_not_available",
  "address_not_found",
  "refused",
  "other",
];

export type StopOutcome = "delivered" | "failed";

/** POST /v1/driver/routes/{id}/start. A resend with the same clientActionId gets the first answer. */
export type StartRouteRequest = {
  clientActionId: string;
  /** When the driver tapped Start (phone clock), ISO 8601. Clamped to the route's day and now. */
  startedAt?: string | null;
  location?: LatLng | null;
};

export type RouteStarted = {
  routeId: string;
  status: RouteStatus;
  startedAt: string | null;
  /** Reached the server over an hour after it happened. */
  syncedLate: boolean;
};

/**
 * POST /v1/driver/stops/{id}/complete.
 * - "failed": `failureReason`; "other" needs a note (max 500 characters).
 * - "delivered": `photoKey` from this stop's `PhotoUpload`, `codCollectedPaise` when the
 *   order has cash to collect (a different amount is recorded and flagged, not refused), and
 *   `customerCode` (4 digits) if the customer gave one (wrong or missing: recorded as unverified,
 *   not refused).
 * 409 `route_not_started`, `stop_already_completed` (first outcome wins), `photo_missing`
 * (upload the photo again); 503 `storage_unavailable` (retry).
 */
export type CompleteStopRequest = {
  clientActionId: string;
  outcome: StopOutcome;
  failureReason?: FailureReason | null;
  note?: string | null;
  photoKey?: string | null;
  codCollectedPaise?: Paise | null;
  customerCode?: string | null;
  arrivedAt?: string | null;
  capturedAt?: string | null;
  location?: LatLng | null;
};

/**
 * The customer's delivery code on a delivery: matched; sent but not matched (wrong, not entered,
 * or too many wrong tries); or never sent (no phone, or the text failed).
 */
export type CodeStatus = "verified" | "unverified" | "not_sent";

/** POST /v1/driver/stops/{id}/check-code: does the code the customer gave match? */
export type CodeCheckRequest = { code: string };

/**
 * `matched`; `wrong` (`attemptsLeft` more tries); `locked` (too many wrong tries: deliver without
 * it, recorded as unverified); `not_sent` (the customer has no code).
 */
export type CodeCheck = {
  result: "matched" | "wrong" | "locked" | "not_sent";
  attemptsLeft: number;
};

/**
 * POST /v1/driver/stops/{id}/customer-code: a new code was texted to the customer. 429
 * `code_sent_recently` (wait a minute) or `too_many_codes`; 409 `no_customer_phone`; 503
 * `sms_unavailable`.
 */
export type CodeSent = { sentAt: string; sendsLeft: number };

/** GET /v1/stops/{id}/photo (console): the delivery photo, viewable at `url` until `expiresAt`. */
export type PodPhotoLink = { url: string; expiresAt: string };

/**
 * POST /v1/driver/stops/{id}/photo-upload: a multipart/form-data POST to `url` with `fields`,
 * then the JPEG as `file` (at most `maxBytes`, before `expiresAt`). Then complete the stop with
 * `photoKey: key`.
 */
export type PhotoUpload = {
  key: string;
  url: string;
  fields: Record<string, string>;
  expiresAt: string;
  maxBytes: number;
};

/**
 * POST /v1/driver/routes/{id}/complete (#60): end my route. Stops not visited become
 * `not_attempted` and their orders `carried_over` (the dispatcher replans them). Ending an ended
 * route answers the same summary. 409 `route_not_started`.
 */
export type CompleteRouteRequest = {
  clientActionId: string;
  /** When the driver tapped End route (phone clock). Clamped to the route's start and now. */
  completedAt?: string | null;
  location?: LatLng | null;
};

export type RouteCompleted = {
  routeId: string;
  status: RouteStatus;
  completedAt: string | null;
  delivered: number;
  failed: number;
  notAttempted: number;
  /** The cash recorded on deliveries: what the driver hands in. */
  cashCollectedPaise: Paise;
  syncedLate: boolean;
};

export type StopCompleted = {
  stopId: string;
  status: RouteStopStatus;
  completedAt: string | null;
  failureReason: FailureReason | null;
  syncedLate: boolean;
};

// ---------------------------------------------------------------- tracking (#17)

/** At most this many pings in one POST /v1/tracking/pings. */
export const MAX_PINGS_PER_BATCH = 500;

/** One position fix from the phone; `time` is when it was taken (ISO 8601 with an offset). */
export type PingIn = {
  time: string;
  lat: number;
  lng: number;
  accuracyM?: number | null;
  speedMps?: number | null;
  /** 0 <= heading < 360 */
  headingDeg?: number | null;
  /** 0 to 100 */
  batteryPct?: number | null;
};

/**
 * POST /v1/tracking/pings (driver): what the phone buffered. A resend is safe: a (device, time)
 * already stored is ignored. `routeId` is the route being driven (dropped if it isn't theirs).
 */
export type PingBatchIn = { deviceId: string; routeId?: string | null; pings: PingIn[] };

/** `duplicates` were already stored; `ignored` had a time too far ahead or behind to trust. */
/** GET /v1/auth/demo-driver (#146). */
export type DemoDriverAvailability = { available: boolean };

export type PingsAccepted = { received: number; stored: number; duplicates: number; ignored: number };

/** A driver's latest position, as the live map receives it. */
export type LivePosition = {
  driverId: string;
  routeId: string | null;
  vehicleId: string | null;
  time: string;
  location: LatLng;
  accuracyM: number | null;
  speedMps: number | null;
  headingDeg: number | null;
  batteryPct: number | null;
  /** Since when the van has been within 100 m of here (#87, "long idle"). */
  stillSince?: string | null;
};

/**
 * POST /v1/live/tickets (console): open the live map's WebSocket (`/v1/live?ticket=`) with it,
 * once, before `expiresAt` (ADR 0003). The console's route handler adds `url`.
 */
export type LiveTicket = { ticket: string; expiresAt: string };

/** What the live WebSocket sends: every driver's last position, then each new one. */
export type LiveMessage =
  | { type: "snapshot"; positions: LivePosition[] }
  | { type: "position"; position: LivePosition };

// --------------------------------------------------------------------------- analytics (#19)

/** Totals over routes of published plans (rules in api/app/analytics.py). */
export type AnalyticsCounts = {
  routes: number;
  plannedDistanceM: number;
  /** Routes with GPS pings. */
  trackedRoutes: number;
  /** Planned km of the tracked routes: what `actualDistanceM` compares with. */
  trackedPlannedDistanceM: number;
  /** From GPS, over the tracked routes only. */
  actualDistanceM: number;
  stops: number;
  delivered: number;
  failed: number;
  notAttempted: number;
  /** Delivered stops with a time window. */
  onTimeEligible: number;
  onTime: number;
};

/** Km saved vs the nearest-neighbour baseline, over the plans that count. */
export type AnalyticsSavings = {
  plans: number;
  baselineDistanceM: number;
  /** Baseline minus planned (negative if the baseline was shorter). */
  distanceM: number;
  rupeesPaise: Paise;
  /** Plans that served more stops than the baseline: left out of the km, counted here. */
  extraPlans: number;
  extraStops: number;
};

export type AnalyticsDay = AnalyticsCounts & {
  date: string;
  /** null when filtering by driver or vehicle (km saved is per plan). */
  savings: AnalyticsSavings | null;
};

export type AnalyticsDriver = AnalyticsCounts & {
  /** null: routes whose driver was deleted. */
  driver: DriverRef | null;
};

/** GET /v1/analytics?start=&end=[&depotId=&driverId=&vehicleId=] (console). */
export type Analytics = {
  start: string;
  end: string;
  timezone: string;
  totals: AnalyticsCounts;
  savings: AnalyticsSavings | null;
  /** Every day of the range, oldest first. */
  daily: AnalyticsDay[];
  /** Most planned km first. */
  drivers: AnalyticsDriver[];
  failureReasons: { reason: FailureReason; count: number }[];
};

// --------------------------------------------------------------------------- tracking link (#18)

export type TrackStatus = "scheduled" | "on_the_way" | "next" | "delivered" | "failed" | "not_delivered";

/**
 * GET /v1/track/{token} (public, no login): one customer's delivery. Clock times are seconds
 * since midnight of `date` in `timezone`. 404 unknown link, 410 `link_expired`.
 */
export type TrackView = {
  orgName: string;
  orderRef: string;
  date: string;
  timezone: string;
  status: TrackStatus;
  /** Open stops ahead of this one, while it's still to come. */
  stopsBefore: number | null;
  etaS: number | null;
  timeWindow: { startS: number; endS: number } | null;
  /** When it was delivered or failed. */
  completedAt: string | null;
  /** The customer's own pin. */
  destination: LatLng | null;
  /** Only while this stop is next, and only a recent position. */
  van: { location: LatLng; time: string } | null;
  expiresAt: string;
};

// --------------------------------------------------------------------------- org settings (#88)

/** GET /v1/org/settings (console); PATCH (org admin) takes any subset, 1 to 3650 days. */
export type OrgSettings = {
  /** Phone GPS history is deleted this many days after it was recorded. */
  gpsRetentionDays: number;
  /** Delivery photos are deleted this many days after the delivery. */
  podPhotoRetentionDays: number;
};
