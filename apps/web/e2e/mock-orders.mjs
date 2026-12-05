// Imports and orders for the mock API (#11). The mock doesn't parse files: any upload becomes
// a scripted job shaped like the Delhi NCR sample (api/tests/fixtures/orders_delhi_ncr.csv),
// with the same row-numbered problems. Real parsing is covered by the API tests and the
// real-API Playwright test.
import { randomUUID } from "node:crypto";

const FIELDS = [
  ["externalRef", "Order ref", false, "ORD-24811"],
  ["customerName", "Customer name", false, "Neha Gupta"],
  ["customerPhone", "Phone", false, "90000 00003"],
  ["address", "Address", true, "A-12, Block C, Saket"],
  ["address2", "Address line 2", false, "Near PVR"],
  ["landmark", "Landmark", false, "Opp. Select City"],
  ["pincode", "Pincode", false, "110017"],
  ["demand", "Units", false, "2"],
  ["codAmount", "COD (₹)", false, "1250"],
  ["timeWindow", "Time window", false, "10am-12pm"],
  ["timeWindowStart", "Window start", false, "10:00"],
  ["timeWindowEnd", "Window end", false, "12:00"],
  ["deliveryDate", "Delivery date", false, "18/11/2026"],
  ["notes", "Notes", false, "Call before delivery"],
].map(([key, label, required, example]) => ({ key, label, required, example }));

const HEADERS = ["AWB No.", "Consignee", "Mobile No.", "Full Address", "Landmark", "PIN", "Qty",
  "Amount to Collect (Rs)", "Slot", "Delivery Date", "Remarks"];
const MAPPING = { externalRef: 0, customerName: 1, customerPhone: 2, address: 3, landmark: 4,
  pincode: 5, demand: 6, codAmount: 7, timeWindow: 8, deliveryDate: 9, notes: 10 };
const SAMPLE = [["AWB1000", "Neha Gupta", "+91-9000071033", "A-232, Block C, Saket", "Near PVR Anupam",
  "110017", "", "Rs.1,250/-", "10am-12pm", "", "Call before delivery"]];

const ISSUES = () => [
  { row: 9, field: "pincode", level: "error", message: "Pincode '11001' must be 6 digits", value: "11001" },
  { row: 14, field: "timeWindow", level: "error", message: "Delivery window ends before it starts", value: "3pm-1pm" },
  { row: 21, field: "address", level: "error", message: "Customer address field is empty", value: "" },
  { row: 27, field: "customerPhone", level: "error", message: "'98765' is not a valid 10-digit number", value: "98765" },
  { row: 33, field: "externalRef", level: "error", message: "Order ref AWB1002 is also on row 4", value: "AWB1002" },
  { row: 38, field: "address", level: "warning", message: "Same address as row 5", value: "Plot 229, Safdarjung Enclave" },
  { row: 44, field: "pincode", level: "warning", message: "No pincode: the pin may be less accurate", value: "" },
];

const jobs = new Map(); // id -> job
const orders = []; // created by imports

const AREAS = ["Block C, Saket", "Lajpat Nagar-IV", "Sector 18, Noida", "DLF Ph 3, Gurgaon",
  "Safdarjung Enclave", "Kalkaji Ext.", "Sector 12, Dwarka", "Greater Kailash Part-1"];
const PINS = ["110017", "110024", "201301", "122002", "110029", "110019", "110075", "110048"];
const NAMES = ["Neha Gupta", "Rohit Malhotra", "Farhan Ali", "Priya Nair", "Gurpreet Kaur", "Anil Bansal"];

function issueCounts(job) {
  const rows = (level) => new Set(job.issues.filter((i) => i.level === level).map((i) => i.row)).size;
  const errors = rows("error");
  const warnings = rows("warning");
  job.errorRows = errors;
  job.warningRows = warnings;
  job.validRows = job.totalRows - errors - warnings - job.skippedRows;
}

function newJob(filename) {
  const job = {
    id: randomUUID(), filename, fileKind: filename.toLowerCase().endsWith(".xlsx") ? "xlsx" : "csv",
    status: "staged", headers: HEADERS, sampleRows: SAMPLE, mapping: { ...MAPPING },
    mappingSource: "auto", fields: FIELDS, deliveryDate: null, onDuplicate: "skip", totalRows: 60,
    validRows: 0, warningRows: 0, errorRows: 0, skippedRows: 0, existingRefs: 0,
    createdOrders: 0, updatedOrders: 0, unchangedOrders: 0,
    geocode: { total: 0, done: 0, cached: 0, new: 0, low: 0, approx: 0, failed: 0 },
    issues: [], error: null, createdAt: new Date().toISOString(), startedAt: null, finishedAt: null,
    _polls: 0, _issues: ISSUES(),
  };
  jobs.set(job.id, job);
  return job;
}

function out(job) {
  const { _polls, _issues, ...rest } = job;
  return { ...rest, issues: job.status === "validated" ? job.issues : [] };
}

function finish(job) {
  const n = job.validRows + job.warningRows;
  const date = job.deliveryDate;
  for (let i = 0; i < n; i++) {
    const k = i % AREAS.length;
    const status = i === 3 ? "low_confidence" : i === 7 ? "pincode_fallback" : "ok";
    const reason = i === 3 ? "pincode_mismatch" : i === 7 ? "pincode_fallback" : null;
    orders.push({
      id: randomUUID(), externalRef: `${job.id.slice(0, 4).toUpperCase()}-${1000 + i}`,
      customerName: NAMES[i % NAMES.length], customerPhone: `+9190000${String(10000 + i).slice(-5)}`,
      address: { id: randomUUID(), text: `${i + 1}, ${AREAS[k]}`, area: AREAS[k], pincode: PINS[k],
        landmark: null, location: { lat: 28.55, lng: 77.2 }, geocodeStatus: status, geocodeConfidence: 0.9,
        geocodeReason: reason, geocodeProvider: i === 7 ? "pincode" : "fake" },
      deliveryDate: date, demand: 1 + (i % 4), timeWindowStartS: 36000 + (i % 3) * 3600,
      timeWindowEndS: 43200 + (i % 3) * 3600, codPaise: i % 3 === 0 ? 0 : 125000, status: "pending",
      planId: null, notes: null, createdAt: new Date().toISOString(),
    });
  }
  job.createdOrders = n;
  job.geocode = { total: n, done: n, cached: 0, new: n - 1, low: 1, approx: 1, failed: 0 };
  job.status = "done";
  job.finishedAt = new Date().toISOString();
}

const fail = (status, code, message, details) => [status, { error: { code, message, requestId: "mock", ...(details ? { details } : {}) } }];

/** Handles /v1/imports* and /v1/orders*. Returns [status, body | Buffer, headers?] or null. */
export function ordersApi(method, url, body, role) {
  const parts = url.pathname.split("/").filter(Boolean);
  if (parts[0] !== "v1" || !["imports", "orders", "addresses", "pincodes"].includes(parts[1])) return null;
  if (!role) return fail(401, "unauthorized", "Sign in");
  if (role === "driver") return fail(403, "forbidden", "your role can't do this");

  if (parts[1] === "pincodes") {
    return [200, { pincode: parts[2], district: "South Delhi", state: "Delhi",
      location: { lat: 28.5245, lng: 77.2066 }, source: "geonames" }];
  }
  if (parts[1] === "addresses" && method === "PATCH") {
    const { lat, lng } = body.location ?? {};
    if (!(lat >= 6 && lat <= 37.5 && lng >= 68 && lng <= 98)) {
      return fail(422, "validation_error", "That point is outside India: check latitude and longitude",
        [{ loc: ["body", "location"], message: "That point is outside India: check latitude and longitude", type: "validation_error" }]);
    }
    const order = orders.find((o) => o.address.id === parts[2]);
    if (!order) return fail(404, "not_found", "address not found");
    for (const o of orders) {
      if (o.address.id === parts[2]) {
        Object.assign(o.address, { location: { lat, lng }, geocodeStatus: "manual", geocodeReason: null,
          geocodeConfidence: 1, geocodeProvider: "manual" });
      }
    }
    return [200, order.address];
  }
  if (parts[1] === "orders" && parts[2] && parts[2] !== "template") {
    const order = orders.find((o) => o.id === parts[2]);
    return order ? [200, order] : fail(404, "not_found", "order not found");
  }
  if (parts[1] === "orders") {
    if (parts[2] === "template") {
      const csv = "﻿Order ref,Customer name,Phone,Address,Landmark,Pincode,Units,COD (₹),Time window,Delivery date,Notes\n";
      return [200, Buffer.from(csv), { "content-type": "text/csv; charset=utf-8",
        "content-disposition": 'attachment; filename="routewise-orders.csv"' }];
    }
    const q = url.searchParams;
    const date = q.get("date");
    const term = (q.get("q") ?? "").toLowerCase();
    const base = orders
      .filter((o) => !date || o.deliveryDate === date)
      .filter((o) => !term || o.externalRef.toLowerCase().includes(term) || o.customerName.toLowerCase().includes(term));
    const review = (o) => ["low_confidence", "pincode_fallback", "failed"].includes(o.address.geocodeStatus);
    const counts = { all: base.length, needsReview: base.filter(review).length, unassigned: base.length, delivered: 0, failed: 0, needsReplanning: 0 };
    const tab = q.get("tab") ?? "all";
    const list = tab === "needs_review" ? base.filter(review) : tab === "delivered" || tab === "failed" || tab === "needs_replanning" ? [] : base;
    const page = Number(q.get("page") ?? 1);
    const size = Number(q.get("pageSize") ?? 25);
    return [200, { items: list.slice((page - 1) * size, page * size), total: list.length, page, pageSize: size, counts }];
  }

  // imports
  const [, , id, sub, row] = parts;
  if (method === "POST" && !id) {
    const name = /filename="([^"]+)"/.exec(body?.raw ?? "")?.[1] ?? "orders.csv";
    return [201, out(newJob(name))];
  }
  const job = jobs.get(id);
  if (!job) return fail(404, "not_found", "import not found");
  if (method === "GET") {
    if (["queued", "importing", "geocoding"].includes(job.status)) {
      job._polls += 1;
      if (job._polls === 1) {
        job.status = "geocoding";
        const n = job.validRows + job.warningRows;
        job.createdOrders = n;
        job.geocode = { total: n, done: Math.floor(n / 2), cached: 0, new: Math.floor(n / 2), low: 0, approx: 0, failed: 0 };
      } else finish(job);
    }
    return [200, out(job)];
  }
  if (method === "DELETE") {
    jobs.delete(id);
    return [204, null];
  }
  if (method === "PUT" && sub === "mapping") {
    if (body.mapping?.address == null) return fail(422, "validation_error", "Map the Address column");
    job.mapping = Object.fromEntries(Object.entries(body.mapping).filter(([, v]) => v !== null));
    job.deliveryDate = body.deliveryDate;
    job.issues = job._issues;
    job.status = "validated";
    issueCounts(job);
    return [200, out(job)];
  }
  if (method === "PATCH" && sub === "rows") {
    const n = Number(row);
    if (body.skip) {
      job.issues = job.issues.filter((i) => i.row !== n);
      job.skippedRows += 1;
    } else if (body.values) {
      const fixed = n === 9 && /^\d{6}$/.test((body.values.pincode ?? "").replace(/\s/g, ""));
      if (fixed) job.issues = job.issues.filter((i) => i.row !== n);
    }
    job._issues = job.issues;
    issueCounts(job);
    return [200, out(job)];
  }
  if (method === "POST" && sub === "commit") {
    job.status = "queued";
    job.onDuplicate = body.onDuplicate ?? "skip";
    job.startedAt = new Date().toISOString();
    return [202, out(job)];
  }
  return fail(404, "not_found", "no such route");
}
