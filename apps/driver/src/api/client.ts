/**
 * The driver app's API client.
 *
 * - Adds the access token to every call.
 * - On a 401 it refreshes once and retries. Only one refresh runs at a time: refresh tokens
 *   rotate, and reusing an old one revokes the whole login, so parallel calls wait for the
 *   same refresh instead of each starting their own.
 * - When the refresh itself is refused, the session is cleared and `onSignedOut` runs.
 * - Errors are `ApiRequestError` with the API's stable `code` (or "network"), which the screens
 *   translate. The server's English `message` is never shown.
 */
import type {
  ApiError,
  ApiErrorDetail,
  AuthResponse,
  DemoDriverAvailability,
  OtpRequestResponse,
} from "@routewise/shared";

import { sessionOf, type Session, type TokenStore } from "../auth/tokens";

export class ApiRequestError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    /** From Retry-After on 429s. */
    readonly retryAfterS: number | null = null,
    readonly requestId: string | null = null,
    /** Per-field problems (422), or extra facts (409 `stop_already_completed`: its status). */
    readonly details: (ApiErrorDetail & Record<string, unknown>)[] = [],
  ) {
    super(message);
    this.name = "ApiRequestError";
  }
}

export type ClientOptions = {
  baseUrl: string;
  tokens: TokenStore;
  fetch?: typeof fetch;
  /** Called when the login can't be renewed (refresh refused). */
  onSignedOut?: () => void;
  /** Called after every successful refresh with the new session. */
  onSession?: (s: Session) => void;
  timeoutMs?: number;
};

type Init = {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  auth?: boolean;
};

export function createApiClient(opts: ClientOptions) {
  const doFetch = opts.fetch ?? fetch;
  const base = opts.baseUrl.replace(/\/+$/, "");
  let refreshing: Promise<Session | null> | null = null;

  async function send(path: string, init: Init, accessToken?: string): Promise<Response> {
    const headers: Record<string, string> = { Accept: "application/json", ...init.headers };
    if (init.body !== undefined) headers["Content-Type"] = "application/json";
    if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), opts.timeoutMs ?? 20_000);
    try {
      return await doFetch(`${base}${path}`, {
        method: init.method ?? "GET",
        headers,
        body: init.body === undefined ? undefined : JSON.stringify(init.body),
        signal: controller.signal,
      });
    } catch (e) {
      throw new ApiRequestError(0, "network", e instanceof Error ? e.message : String(e));
    } finally {
      clearTimeout(timer);
    }
  }

  async function errorOf(res: Response): Promise<ApiRequestError> {
    let body: Partial<ApiError> | null = null;
    try {
      body = (await res.json()) as ApiError;
    } catch {
      // not JSON (a proxy's error page, say)
    }
    const retry = Number(res.headers.get("retry-after"));
    return new ApiRequestError(
      res.status,
      body?.error?.code ?? "unknown",
      body?.error?.message ?? `HTTP ${res.status}`,
      Number.isFinite(retry) && retry > 0 ? retry : null,
      body?.error?.requestId ?? null,
      (body?.error?.details ?? []) as (ApiErrorDetail & Record<string, unknown>)[],
    );
  }

  async function parse<T>(res: Response): Promise<T> {
    if (!res.ok) throw await errorOf(res);
    if (res.status === 204 || res.status === 304) return undefined as T;
    return (await res.json()) as T;
  }

  /** One refresh for everyone waiting. Resolves null when the login is over. */
  function refresh(): Promise<Session | null> {
    refreshing ??= (async () => {
      try {
        const current = await opts.tokens.load();
        if (!current) return null;
        const res = await send("/v1/auth/refresh", {
          method: "POST",
          body: { refreshToken: current.refreshToken },
        });
        if (res.status === 401 || res.status === 403) {
          await opts.tokens.clear();
          opts.onSignedOut?.();
          return null;
        }
        const next = sessionOf(await parse<AuthResponse>(res));
        await opts.tokens.save(next);
        opts.onSession?.(next);
        return next;
      } finally {
        refreshing = null;
      }
    })();
    return refreshing;
  }

  /** Authenticated call: refresh once on 401, then retry. Returns the raw response. */
  async function authed(path: string, init: Init = {}): Promise<Response> {
    const session = await opts.tokens.load();
    if (!session) throw new ApiRequestError(401, "session_expired", "not signed in");
    let res = await send(path, init, session.accessToken);
    if (res.status !== 401) return res;

    // Another call may have refreshed while this one was in flight: use its token first.
    const latest = await opts.tokens.load();
    const next =
      latest && latest.accessToken !== session.accessToken ? latest : await refresh();
    if (!next) throw new ApiRequestError(401, "session_expired", "signed out");
    res = await send(path, init, next.accessToken);
    if (res.status === 401) {
      await opts.tokens.clear();
      opts.onSignedOut?.();
      throw new ApiRequestError(401, "session_expired", "signed out");
    }
    return res;
  }

  return {
    /** Authenticated JSON request. */
    async request<T>(path: string, init: Init = {}): Promise<T> {
      return parse<T>(await authed(path, init));
    },
    /** Authenticated request, raw response. */
    raw: authed,

    /**
     * Authenticated GET with If-None-Match: `notModified` when the server answers 304 (the
     * last body is still current), else the new body and its ETag.
     */
    async getConditional<T>(
      path: string,
      etag: string | null,
    ): Promise<{ notModified: true } | { notModified: false; body: T; etag: string | null }> {
      const res = await authed(path, { headers: etag ? { "If-None-Match": etag } : {} });
      if (res.status === 304) return { notModified: true };
      return { notModified: false, body: await parse<T>(res), etag: res.headers.get("etag") };
    },

    async requestOtp(phone: string): Promise<OtpRequestResponse> {
      return parse(await send("/v1/auth/otp/request", { method: "POST", body: { phone } }));
    },

    async verifyOtp(phone: string, code: string): Promise<Session> {
      const res = await parse<AuthResponse>(
        await send("/v1/auth/otp/verify", { method: "POST", body: { phone, code } }),
      );
      const session = sessionOf(res);
      await opts.tokens.save(session);
      return session;
    },

    /** Whether this API offers "Try the driver app" (#146: the public demo only). */
    async demoDriverAvailable(): Promise<boolean> {
      try {
        const res = await parse<DemoDriverAvailability>(
          await send("/v1/auth/demo-driver", { method: "GET" }),
        );
        return res.available === true;
      } catch {
        return false; // offline or an older API: just don't offer it
      }
    },

    /** Start a visitor's demo route and sign in as its driver (#146). */
    async startDemoDriver(): Promise<Session> {
      const res = await parse<AuthResponse>(await send("/v1/auth/demo-driver", { method: "POST" }));
      const session = sessionOf(res);
      await opts.tokens.save(session);
      return session;
    },

    /** Revokes the login on the server (best effort: offline still signs out locally). */
    async logout(): Promise<void> {
      const session = await opts.tokens.load();
      await opts.tokens.clear();
      if (!session) return;
      try {
        await send("/v1/auth/logout", { method: "POST", body: { refreshToken: session.refreshToken } });
      } catch {
        // offline: the refresh token expires on its own
      }
    },
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;
