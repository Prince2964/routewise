// /v1/org/settings (#88) for the Playwright suite. Kept in memory for the mock server's life.
let settings = { gpsRetentionDays: 90, podPhotoRetentionDays: 90 };

export function orgApi(method, url, body, role) {
  if (url.pathname !== "/v1/org/settings") return null;
  if (!role) return [401, { error: { code: "unauthorized", message: "Sign in", requestId: "mock" } }];
  if (role === "driver") return [403, { error: { code: "forbidden", message: "Console only", requestId: "mock" } }];
  if (method === "GET") return [200, settings];
  if (method !== "PATCH") return null;
  if (role !== "org_admin") return [403, { error: { code: "forbidden", message: "Org admins only", requestId: "mock" } }];
  settings = { ...settings, ...body };
  return [200, settings];
}
