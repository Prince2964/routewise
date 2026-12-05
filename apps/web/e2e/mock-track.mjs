// GET /v1/track/{token} (#18) for the Playwright suite: public, one token per state.
export const TRACK_TOKENS = {
  next: "NextNextNextNextNext01",
  delivered: "DeliveredDeliveredDel1",
  expired: "ExpiredExpiredExpired1",
};

function today() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
}

export function trackApi(method, url) {
  const m = /^\/v1\/track\/([A-Za-z0-9_-]+)$/.exec(url.pathname);
  if (method !== "GET" || !m) return null;
  const base = {
    orgName: "Sharma Logistics", orderRef: "ORD-1042", date: today(), timezone: "Asia/Kolkata",
    timeWindow: { startS: 36_000, endS: 46_800 }, destination: { lat: 28.5355, lng: 77.391 },
    expiresAt: "2099-01-01T00:00:00Z", completedAt: null,
  };
  if (m[1] === TRACK_TOKENS.next) {
    return [200, { ...base, status: "next", stopsBefore: 0, etaS: 45_000,
      van: { location: { lat: 28.54, lng: 77.385 }, time: new Date().toISOString() } }];
  }
  if (m[1] === TRACK_TOKENS.delivered) {
    return [200, { ...base, status: "delivered", stopsBefore: null, etaS: null, van: null,
      completedAt: new Date().toISOString() }];
  }
  if (m[1] === TRACK_TOKENS.expired) {
    return [410, { error: { code: "link_expired", message: "This tracking link has expired", requestId: "mock" } }];
  }
  return [404, { error: { code: "not_found", message: "No such tracking link", requestId: "mock" } }];
}
