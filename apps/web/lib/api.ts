// Server-side client for the RouteWise API. The browser never calls the API directly: route
// handlers and server components call it with the access token from the httpOnly cookie.
import "server-only";

import type { ApiError } from "@routewise/shared";

export function apiUrl(): string {
  return (process.env.API_URL ?? "http://localhost:8000").replace(/\/$/, "");
}

export class ApiFailure extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly retryAfter?: string | null,
  ) {
    super(message);
  }
}

type Options = {
  method?: "GET" | "POST";
  body?: unknown;
  token?: string;
  /** The browser's IP, so per-IP rate limits (#8) see the real client, not the Next server. */
  clientIp?: string | null;
};

export async function api<T>(path: string, opts: Options = {}): Promise<T> {
  const headers: Record<string, string> = { accept: "application/json" };
  if (opts.body !== undefined) headers["content-type"] = "application/json";
  if (opts.token) headers.authorization = `Bearer ${opts.token}`;
  if (opts.clientIp) headers["x-forwarded-for"] = opts.clientIp;

  const res = await fetch(`${apiUrl()}${path}`, {
    method: opts.method ?? "GET",
    headers,
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
    cache: "no-store",
  });
  if (res.status === 204) return undefined as T;
  const data = (await res.json().catch(() => null)) as unknown;
  if (!res.ok) {
    const err = (data as ApiError | null)?.error;
    throw new ApiFailure(
      res.status,
      err?.code ?? `http_${res.status}`,
      err?.message ?? res.statusText,
      res.headers.get("retry-after"),
    );
  }
  return data as T;
}

/** First address of the request's forwarding chain (set by the platform proxy, #20). */
export function clientIpOf(request: Request): string | null {
  const forwarded = request.headers.get("x-forwarded-for");
  if (forwarded) return forwarded.split(",")[0].trim() || null;
  return request.headers.get("x-real-ip");
}
