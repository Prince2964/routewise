// A tiny stand-in for the RouteWise API (#8 auth endpoints + /v1/me) for the Playwright suite.
// Tokens are readable strings ("access:<email>:<n>") so the server can be stateless.
import http from "node:http";

import { analyticsApi } from "./mock-analytics.mjs";
import { fleet } from "./mock-fleet.mjs";
import { ordersApi } from "./mock-orders.mjs";
import { orgApi } from "./mock-org.mjs";
import { plansApi } from "./mock-plans.mjs";
import { trackApi } from "./mock-track.mjs";

const PORT = Number(process.env.MOCK_API_PORT ?? 4010);
const ORG = { id: "org-1", name: "Sharma Logistics", slug: "sharma", timezone: "Asia/Kolkata", isDemo: false };
// A demo org's admin (#120): the same data, with the demo banner and a longer org name.
const DEMO_EMAIL = "demo-admin@demo-logistics.test";
const DEMO_ORG = { ...ORG, name: "Demo Logistics", slug: "demo-logistics", isDemo: true };
const USERS = {
  "admin@sharma.test": { name: "Priya Sharma", role: "org_admin" },
  "dispatch@sharma.test": { name: "Rahul Verma", role: "dispatcher" },
  "driver@sharma.test": { name: "Suresh Kumar", role: "driver" },
  [DEMO_EMAIL]: { name: "Demo Dispatcher", role: "org_admin" },
};
const PASSWORD = "correct-horse";

function userOf(email) {
  const u = USERS[email];
  return u && { id: `u-${email}`, orgId: ORG.id, name: u.name, role: u.role, email, phone: null };
}

function tokens(email, n) {
  return {
    accessToken: `access:${email}:${n}`,
    refreshToken: `refresh:${email}:${n}`,
    tokenType: "bearer",
    expiresIn: 900,
    user: userOf(email),
  };
}

function send(res, status, body, headers = {}) {
  res.writeHead(status, { "content-type": "application/json", ...headers });
  res.end(body === undefined ? undefined : JSON.stringify(body));
}

function error(res, status, code, message, headers) {
  send(res, status, { error: { code, message, requestId: "mock" } }, headers);
}

function readBody(req) {
  return new Promise((resolve) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      const data = Buffer.concat(chunks).toString("latin1");
      if ((req.headers["content-type"] ?? "").startsWith("multipart/")) return resolve({ raw: data });
      try {
        resolve(data ? JSON.parse(Buffer.concat(chunks).toString("utf8")) : {});
      } catch {
        resolve({});
      }
    });
  });
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://localhost:${PORT}`);
  const body = ["POST", "PATCH", "PUT"].includes(req.method) ? await readBody(req) : {};

  if (url.pathname === "/health") return send(res, 200, { status: "ok", version: "0.1.0", commit: "mock" });

  if (req.method === "POST" && url.pathname === "/v1/auth/login") {
    if (body.email === "limited@sharma.test") {
      return error(res, 429, "too_many_requests", "Too many attempts", { "retry-after": "120" });
    }
    if (!userOf(body.email) || body.password !== PASSWORD) {
      return error(res, 401, "invalid_credentials", "Wrong email or password");
    }
    return send(res, 200, tokens(body.email, 1));
  }

  if (req.method === "POST" && url.pathname === "/v1/auth/refresh") {
    const [kind, email, n] = String(body.refreshToken ?? "").split(":");
    if (kind !== "refresh" || !userOf(email)) {
      return error(res, 401, "invalid_refresh_token", "Sign in again");
    }
    return send(res, 200, tokens(email, Number(n) + 1));
  }

  if (req.method === "POST" && url.pathname === "/v1/auth/logout") {
    res.writeHead(204).end();
    return;
  }

  if (req.method === "GET" && url.pathname === "/v1/me") {
    const [kind, email] = (req.headers.authorization ?? "").replace(/^Bearer /, "").split(":");
    if (kind !== "access" || !userOf(email)) return error(res, 401, "unauthorized", "Sign in");
    return send(res, 200, { user: userOf(email), org: email === DEMO_EMAIL ? DEMO_ORG : ORG });
  }

  const tracked = trackApi(req.method, url); // public: no token
  if (tracked) return send(res, tracked[0], tracked[1]);

  const [kind, email] = (req.headers.authorization ?? "").replace(/^Bearer /, "").split(":");
  const role = kind === "access" ? userOf(email)?.role : undefined;
  const ordersHandled = ordersApi(req.method, url, body, role);
  if (ordersHandled) {
    const [status, out, headers] = ordersHandled;
    if (status === 204) return void res.writeHead(204).end();
    if (Buffer.isBuffer(out)) return void res.writeHead(status, headers).end(out);
    return send(res, status, out);
  }
  const analysed = analyticsApi(req.method, url, role);
  if (analysed) return send(res, analysed[0], analysed[1]);
  const org = orgApi(req.method, url, body, role);
  if (org) return send(res, org[0], org[1]);
  const planned = plansApi(req.method, url, body, role, role ? userOf(email) : null);
  if (planned) return send(res, planned[0], planned[1]);
  const handled = fleet(req.method, url, body, role);
  if (handled) {
    const [status, out] = handled;
    if (status === 204) return void res.writeHead(204).end();
    return send(res, status, out);
  }

  error(res, 404, "not_found", `No mock for ${req.method} ${url.pathname}`);
});

server.listen(PORT, () => console.log(`mock API on http://localhost:${PORT}`));
