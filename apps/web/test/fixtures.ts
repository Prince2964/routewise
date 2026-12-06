import type { AuthResponse, MeResponse, Role, User } from "@routewise/shared";
import { vi } from "vitest";

export function user(role: Role = "org_admin"): User {
  return {
    id: "u-1",
    orgId: "org-1",
    name: "Priya Sharma",
    role,
    email: "priya@sharmalogistics.test",
    phone: null,
  };
}

export function me(role: Role = "org_admin"): MeResponse {
  return {
    user: user(role),
    org: { id: "org-1", name: "Sharma Logistics", slug: "sharma", timezone: "Asia/Kolkata", isDemo: false },
  };
}

export function auth(role: Role = "org_admin", n = 1): AuthResponse {
  return {
    accessToken: `access-${n}`,
    refreshToken: `refresh-${n}`,
    tokenType: "bearer",
    expiresIn: 900,
    user: user(role),
  };
}

export function json(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(body === null ? null : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

type Handler = (body: unknown, init: RequestInit) => Response | Promise<Response>;

/** Stubs global fetch with one handler per API path; records every call. */
export function fakeApi(routes: Record<string, Handler>) {
  const calls: { path: string; body: unknown; headers: Record<string, string> }[] = [];
  const fetchMock = vi.fn(async (input: string | URL | Request, init: RequestInit = {}) => {
    const url = new URL(typeof input === "string" ? input : input.toString());
    const body = init.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ path: url.pathname, body, headers: (init.headers ?? {}) as Record<string, string> });
    const handler = routes[url.pathname];
    if (!handler) throw new Error(`unexpected API call ${url.pathname}`);
    return handler(body, init);
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}
