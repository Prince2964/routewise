import type { AuthResponse, User } from "@routewise/shared";

import { secureTokenStore, type Session, type TokenStore } from "../auth/tokens";
import { ApiRequestError, createApiClient } from "./client";

const USER: User = {
  id: "u1",
  orgId: "o1",
  name: "Ravi Kumar",
  role: "driver",
  email: null,
  phone: "+919000021001",
};

function memoryStore(initial: Session | null = null): TokenStore & { current: Session | null } {
  const s = {
    current: initial,
    load: async () => s.current,
    save: async (next: Session) => void (s.current = next),
    clear: async () => void (s.current = null),
  };
  return s;
}

const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });

const apiError = (status: number, code: string, headers: Record<string, string> = {}) =>
  json(status, { error: { code, message: "server english", requestId: "req-1" } }, headers);

function auth(n: number): AuthResponse {
  return {
    accessToken: `access-${n}`,
    refreshToken: `refresh-${n}`,
    tokenType: "bearer",
    expiresIn: 900,
    user: USER,
  };
}

/**
 * A fake API: `access-N` is valid while N is the latest issued; refreshing with the latest
 * `refresh-N` issues N+1. Reusing an older refresh token is refused (like the real API's
 * reuse detection), so a client that refreshes twice in parallel fails the test.
 */
function fakeApi() {
  const state = { issued: 1, refreshCalls: 0, refuseRefresh: false, calls: [] as string[] };
  const fetchImpl = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const path = String(url).replace("http://api.test", "");
    const headers = (init?.headers ?? {}) as Record<string, string>;
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    state.calls.push(`${init?.method ?? "GET"} ${path}`);

    if (path === "/v1/auth/refresh") {
      state.refreshCalls += 1;
      await new Promise((r) => setTimeout(r, 5)); // let parallel callers pile up
      if (state.refuseRefresh || body.refreshToken !== `refresh-${state.issued}`) {
        return apiError(401, "invalid_refresh_token");
      }
      state.issued += 1;
      return json(200, auth(state.issued));
    }
    if (path === "/v1/auth/logout") return new Response(null, { status: 204 });
    if (path === "/v1/auth/otp/request") return json(202, { expiresInS: 300, retryAfterS: 30 });
    if (path === "/v1/auth/otp/verify") {
      return body.code === "123456" ? json(200, auth(state.issued)) : apiError(401, "invalid_code");
    }
    if (headers.Authorization !== `Bearer access-${state.issued}`) {
      return apiError(401, "token_expired");
    }
    return json(200, { ok: true, path });
  });
  return { state, fetch: fetchImpl as unknown as typeof fetch };
}

function setup(initial: Session | null = { accessToken: "access-1", refreshToken: "refresh-1", user: USER }) {
  const api = fakeApi();
  const tokens = memoryStore(initial);
  const onSignedOut = jest.fn();
  const onSession = jest.fn();
  const client = createApiClient({
    baseUrl: "http://api.test/",
    tokens,
    fetch: api.fetch,
    onSignedOut,
    onSession,
  });
  return { api, tokens, client, onSignedOut, onSession };
}

test("sends the access token", async () => {
  const { client, api } = setup();
  await expect(client.request("/v1/driver/today")).resolves.toEqual({
    ok: true,
    path: "/v1/driver/today",
  });
  expect(api.state.refreshCalls).toBe(0);
});

test("on a 401 it refreshes, saves the new pair and retries", async () => {
  const { client, api, tokens, onSession } = setup();
  api.state.issued = 1;
  await client.request("/v1/driver/today"); // fine
  // The server moves on (the access token expired): simulate by bumping the valid token.
  tokens.current = { ...tokens.current!, accessToken: "access-0" };

  await expect(client.request("/v1/driver/today")).resolves.toMatchObject({ ok: true });
  expect(api.state.refreshCalls).toBe(1);
  expect(tokens.current).toMatchObject({ accessToken: "access-2", refreshToken: "refresh-2" });
  expect(onSession).toHaveBeenCalledWith(expect.objectContaining({ accessToken: "access-2" }));
});

test("parallel 401s share one refresh (refresh tokens rotate)", async () => {
  const { client, api, tokens, onSignedOut } = setup({
    accessToken: "stale",
    refreshToken: "refresh-1",
    user: USER,
  });
  const results = await Promise.all(
    [1, 2, 3, 4].map((i) => client.request<{ path: string }>(`/v1/thing/${i}`)),
  );
  expect(results.map((r) => r.path)).toEqual([1, 2, 3, 4].map((i) => `/v1/thing/${i}`));
  expect(api.state.refreshCalls).toBe(1);
  expect(tokens.current?.refreshToken).toBe("refresh-2");
  expect(onSignedOut).not.toHaveBeenCalled();
});

test("a refused refresh clears the login and signs out", async () => {
  const { client, api, tokens, onSignedOut } = setup({
    accessToken: "stale",
    refreshToken: "refresh-1",
    user: USER,
  });
  api.state.refuseRefresh = true;
  await expect(client.request("/v1/driver/today")).rejects.toMatchObject({
    status: 401,
    code: "session_expired",
  });
  expect(tokens.current).toBeNull();
  expect(onSignedOut).toHaveBeenCalledTimes(1);
});

test("not signed in: no request is sent", async () => {
  const { client, api } = setup(null);
  await expect(client.request("/v1/driver/today")).rejects.toMatchObject({
    code: "session_expired",
  });
  expect(api.state.calls).toEqual([]);
});

test("errors carry the API code, Retry-After and request ID", async () => {
  const fetchImpl = jest.fn(async () =>
    apiError(429, "too_many_requests", { "Retry-After": "27" }),
  ) as unknown as typeof fetch;
  const client = createApiClient({ baseUrl: "http://api.test", tokens: memoryStore(), fetch: fetchImpl });
  const err = await client.requestOtp("+919000021001").catch((e: unknown) => e);
  expect(err).toBeInstanceOf(ApiRequestError);
  expect(err).toMatchObject({
    status: 429,
    code: "too_many_requests",
    retryAfterS: 27,
    requestId: "req-1",
  });
});

test("a body that isn't JSON still gives a code", async () => {
  const fetchImpl = jest.fn(
    async () => new Response("<html>Bad gateway</html>", { status: 502 }),
  ) as unknown as typeof fetch;
  const client = createApiClient({ baseUrl: "http://api.test", tokens: memoryStore(), fetch: fetchImpl });
  await expect(client.requestOtp("+919000021001")).rejects.toMatchObject({
    status: 502,
    code: "unknown",
  });
});

test("no network gives code 'network'", async () => {
  const fetchImpl = jest.fn(async () => {
    throw new TypeError("Network request failed");
  }) as unknown as typeof fetch;
  const client = createApiClient({ baseUrl: "http://api.test", tokens: memoryStore(), fetch: fetchImpl });
  await expect(client.requestOtp("+919000021001")).rejects.toMatchObject({
    status: 0,
    code: "network",
  });
});

test("verifyOtp saves the login; a wrong code saves nothing", async () => {
  const { client, tokens } = setup(null);
  await expect(client.verifyOtp("+919000021001", "000000")).rejects.toMatchObject({
    code: "invalid_code",
  });
  expect(tokens.current).toBeNull();
  await client.verifyOtp("+919000021001", "123456");
  expect(tokens.current).toMatchObject({ accessToken: "access-1", user: { name: "Ravi Kumar" } });
});

test("logout revokes on the server and clears locally, even offline", async () => {
  const { client, api, tokens } = setup();
  await client.logout();
  expect(api.state.calls).toEqual(["POST /v1/auth/logout"]);
  expect(tokens.current).toBeNull();

  const offline = createApiClient({
    baseUrl: "http://api.test",
    tokens: memoryStore({ accessToken: "a", refreshToken: "r", user: USER }),
    fetch: jest.fn(async () => {
      throw new TypeError("Network request failed");
    }) as unknown as typeof fetch,
  });
  await expect(offline.logout()).resolves.toBeUndefined();
});

test("the secure token store round-trips and ignores corrupt data", async () => {
  const SecureStore = jest.requireMock("expo-secure-store");
  const session = { accessToken: "a", refreshToken: "r", user: USER };
  await secureTokenStore.save(session);
  await expect(secureTokenStore.load()).resolves.toEqual(session);
  await SecureStore.setItemAsync("rw.session", "{not json");
  await expect(secureTokenStore.load()).resolves.toBeNull();
  await secureTokenStore.clear();
  await expect(secureTokenStore.load()).resolves.toBeNull();
});
