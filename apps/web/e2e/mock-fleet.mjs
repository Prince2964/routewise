// In-memory vehicles, drivers and depots for the mock API (#10). Shared by every test in a run,
// so tests create rows with unique registration numbers and phones and look only at their own.
import { randomUUID } from "node:crypto";

const now = () => new Date().toISOString();

export const DEPOTS = [
  {
    id: "00000000-0000-4000-8000-0000000000d1",
    name: "Okhla Hub",
    address: "Okhla Phase II",
    pincode: "110020",
    location: { lat: 28.5355, lng: 77.291 },
  },
  {
    id: "00000000-0000-4000-8000-0000000000d2",
    name: "Noida Hub",
    address: "Sector 63",
    pincode: "201301",
    location: { lat: 28.6271, lng: 77.3727 },
  },
];

const vehicles = new Map();
const drivers = new Map();

/** Drivers the mock plans put on routes (mock-plans.mjs), so the route driver picker lists them. */
export function seedDrivers(list) {
  list.forEach(({ id, name, isActive = true }, i) => {
    drivers.set(id, {
      id, userId: randomUUID(), name, phone: `+9160000100${String(i).padStart(2, "0")}`, licenceNumber: null,
      defaultVehicleId: null, isActive, createdAt: now(), updatedAt: now(),
    });
  });
}

function detail(field, message, code = "conflict") {
  return { loc: ["body", field], message, type: code };
}

class Fail extends Error {
  constructor(status, code, message, details) {
    super(message);
    Object.assign(this, { status, code, details });
  }
}

const compact = (s) => String(s ?? "").toUpperCase().replace(/[^A-Z0-9]/g, "");
const depotRef = (id) => {
  const d = DEPOTS.find((x) => x.id === id);
  return d ? { id: d.id, name: d.name } : null;
};

function normalizePhone(raw) {
  const digits = String(raw ?? "").replace(/[\s\-().]/g, "");
  const m = /^(?:\+91|0091|91|0)?([6-9]\d{9})$/.exec(digits);
  if (!m) throw new Fail(422, "validation_error", "request is invalid", [detail("phone", "not a valid phone number", "value_error")]);
  return `+91${m[1]}`;
}

function vehicleOut(v) {
  const driver = [...drivers.values()].find((d) => d.defaultVehicleId === v.id);
  return {
    ...v,
    registrationUnusual: !/^[A-Z]{2}-\d{1,2}[A-Z]{0,3}-\d{1,4}$/.test(v.registrationNumber),
    depot: depotRef(v.depotId),
    defaultDriver: driver ? { id: driver.id, name: driver.name } : null,
    depotId: undefined,
  };
}

function driverOut(d) {
  const v = d.defaultVehicleId ? vehicles.get(d.defaultVehicleId) : null;
  return {
    ...d,
    defaultVehicle: v ? { id: v.id, registrationNumber: v.registrationNumber, vehicleType: v.vehicleType } : null,
    depot: v ? depotRef(v.depotId) : null,
    defaultVehicleId: undefined,
  };
}

function setDefault(driverId, vehicleId) {
  for (const d of drivers.values()) {
    if (vehicleId && d.defaultVehicleId === vehicleId && d.id !== driverId) d.defaultVehicleId = null;
  }
  if (driverId) drivers.get(driverId).defaultVehicleId = vehicleId;
}

function applyVehicle(v, body) {
  const fields = ["vehicleType", "capacity", "capacityKg", "depotId", "shiftStartS", "shiftEndS", "isActive"];
  if ("registrationNumber" in body) {
    const reg = String(body.registrationNumber).trim().toUpperCase().replace(/\s+/g, "-");
    const clash = [...vehicles.values()].find((x) => x.id !== v.id && compact(x.registrationNumber) === compact(reg));
    if (clash) {
      throw new Fail(409, "conflict", "duplicate", [detail("registrationNumber", "A vehicle with this registration number already exists")]);
    }
    v.registrationNumber = reg;
  }
  for (const f of fields) if (f in body) v[f] = body[f];
}

function applyDriver(d, body) {
  if ("phone" in body) d.phone = normalizePhone(body.phone);
  for (const f of ["name", "licenceNumber", "isActive"]) if (f in body) d[f] = body[f];
  if (d.isActive) {
    const clash = [...drivers.values()].find((x) => x.id !== d.id && x.isActive && x.phone === d.phone);
    if (clash) throw new Fail(409, "conflict", "duplicate", [detail("phone", "This phone number is already registered")]);
  }
}

function matchesDepot(depot, depotId) {
  return !depot || depotId === depot;
}

/** Handles /v1/vehicles, /v1/drivers, /v1/depots. Returns [status, body] or null if not ours. */
export function fleet(method, url, body, role) {
  const parts = url.pathname.split("/").filter(Boolean); // ["v1", "vehicles", id?]
  if (parts[0] !== "v1" || !["vehicles", "drivers", "depots"].includes(parts[1])) return null;
  if (!role) return [401, { error: { code: "unauthorized", message: "Sign in", requestId: "mock" } }];
  if (role === "driver") return [403, { error: { code: "forbidden", message: "your role can't do this", requestId: "mock" } }];
  const [, kind, id] = parts;
  const q = url.searchParams;
  try {
    if (kind === "depots" && method === "GET") return [200, DEPOTS];

    if (kind === "vehicles") {
      if (method === "GET" && !id) {
        const term = compact(q.get("q"));
        const list = [...vehicles.values()]
          .filter((v) => matchesDepot(q.get("depot"), v.depotId))
          .filter((v) => !q.get("type") || v.vehicleType === q.get("type"))
          .filter((v) => !q.has("active") || String(v.isActive) === q.get("active"))
          .map(vehicleOut)
          .filter((v) => !term || compact(v.registrationNumber).includes(term) || compact(v.defaultDriver?.name).includes(term))
          .sort((a, b) => a.registrationNumber.localeCompare(b.registrationNumber));
        return [200, list];
      }
      if (method === "POST") {
        const v = { id: randomUUID(), name: null, vehicleType: null, capacityKg: null, depotId: null, shiftStartS: 28800, shiftEndS: 72000, isActive: true, createdAt: now(), updatedAt: now() };
        applyVehicle(v, body);
        vehicles.set(v.id, v);
        if ("defaultDriverId" in body) setDefault(body.defaultDriverId, v.id);
        return [201, vehicleOut(v)];
      }
      const v = vehicles.get(id);
      if (!v) throw new Fail(404, "not_found", "vehicle not found");
      if (method === "GET") return [200, vehicleOut(v)];
      if (method === "PATCH") {
        applyVehicle(v, body);
        if ("defaultDriverId" in body) {
          for (const d of drivers.values()) if (d.defaultVehicleId === v.id) d.defaultVehicleId = null;
          if (body.defaultDriverId) setDefault(body.defaultDriverId, v.id);
        }
        v.updatedAt = now();
        return [200, vehicleOut(v)];
      }
      if (method === "DELETE") {
        if (role !== "org_admin") throw new Fail(403, "forbidden", "your role can't do this");
        vehicles.delete(id);
        for (const d of drivers.values()) if (d.defaultVehicleId === id) d.defaultVehicleId = null;
        return [204, null];
      }
    }

    if (kind === "drivers") {
      if (method === "GET" && !id) {
        const term = String(q.get("q") ?? "").toLowerCase();
        const list = [...drivers.values()]
          .map(driverOut)
          .filter((d) => matchesDepot(q.get("depot"), d.depot?.id ?? null))
          .filter((d) => !q.has("active") || String(d.isActive) === q.get("active"))
          .filter((d) => !term || d.name.toLowerCase().includes(term) || (term.replace(/\D/g, "") && d.phone.includes(term.replace(/\D/g, ""))))
          .sort((a, b) => a.name.localeCompare(b.name));
        return [200, list];
      }
      if (method === "POST") {
        const d = { id: randomUUID(), userId: randomUUID(), licenceNumber: null, defaultVehicleId: null, isActive: true, createdAt: now(), updatedAt: now() };
        applyDriver(d, body);
        drivers.set(d.id, d);
        if (body.defaultVehicleId) setDefault(d.id, body.defaultVehicleId);
        return [201, driverOut(d)];
      }
      const d = drivers.get(id);
      if (!d) throw new Fail(404, "not_found", "driver not found");
      if (method === "GET") return [200, driverOut(d)];
      if (method === "PATCH") {
        const before = { ...d };
        try {
          applyDriver(d, body);
        } catch (e) {
          Object.assign(d, before);
          throw e;
        }
        if ("defaultVehicleId" in body) setDefault(d.id, body.defaultVehicleId);
        d.updatedAt = now();
        return [200, driverOut(d)];
      }
      if (method === "DELETE") {
        if (role !== "org_admin") throw new Fail(403, "forbidden", "your role can't do this");
        drivers.delete(id);
        return [204, null];
      }
    }
  } catch (e) {
    if (e instanceof Fail) {
      return [e.status, { error: { code: e.code, message: e.message, requestId: "mock", ...(e.details ? { details: e.details } : {}) } }];
    }
    throw e;
  }
  return [404, { error: { code: "not_found", message: "no such route", requestId: "mock" } }];
}
