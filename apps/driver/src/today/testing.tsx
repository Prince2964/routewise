// Test harness: the real AuthProvider and TodayProvider over a fake API.
import { render, screen, waitFor } from "@testing-library/react-native";
import type { ReactNode } from "react";
import { SafeAreaProvider } from "react-native-safe-area-context";
import type { DriverToday } from "@routewise/shared";

import { AuthProvider } from "../auth/AuthProvider";
import type { Session, TokenStore } from "../auth/tokens";
import { TodayProvider, TODAY_PATH } from "./TodayProvider";

export const SESSION: Session = {
  accessToken: "access-1",
  refreshToken: "refresh-1",
  user: {
    id: "u2",
    orgId: "o1",
    name: "Suresh Yadav",
    role: "driver",
    email: null,
    phone: "+919000021002",
  },
};

/** 9:42 AM on the phone. */
export const NOW = new Date(2026, 10, 22, 9, 42);

/** What the fake /v1/driver/today answers next: a body (200 with an ETag), 304, or a failure. */
export type Reply = DriverToday | 304 | "offline" | { status: number; code: string };

export type Call = { path: string; ifNoneMatch: string | null };

/** `delayMs`: how long the fake server takes to answer (fake timers in the test). */
export function fakeToday(replies: Reply[], delayMs = 0) {
  const calls: Call[] = [];
  let n = 0;
  const fetchImpl = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const path = String(url).replace("http://api.test", "");
    const headers = (init?.headers ?? {}) as Record<string, string>;
    calls.push({ path, ifNoneMatch: headers["If-None-Match"] ?? null });
    if (delayMs) await new Promise((r) => setTimeout(r, delayMs));
    if (path !== TODAY_PATH) return new Response(null, { status: 204 }); // logout
    const reply = replies[Math.min(n++, replies.length - 1)];
    if (reply === "offline") throw new TypeError("Network request failed");
    if (reply === 304) return new Response(null, { status: 304, headers: { ETag: `"v${n - 1}"` } });
    if ("status" in reply && typeof reply.status === "number") {
      return new Response(
        JSON.stringify({ error: { code: reply.code, message: "server english", requestId: null } }),
        { status: reply.status, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response(JSON.stringify(reply), {
      status: 200,
      headers: { "Content-Type": "application/json", ETag: `"v${n}"` },
    });
  }) as unknown as typeof fetch;
  return { calls, fetchImpl };
}

function signedIn(): TokenStore {
  let current: Session | null = SESSION;
  return {
    load: async () => current,
    save: async (s) => void (current = s),
    clear: async () => void (current = null),
  };
}

export async function renderWithToday(ui: ReactNode, replies: Reply[]) {
  const fake = fakeToday(replies);
  await render(
    <SafeAreaProvider
      initialMetrics={{
        frame: { x: 0, y: 0, width: 360, height: 760 },
        insets: { top: 0, left: 0, right: 0, bottom: 0 },
      }}
    >
      <AuthProvider tokens={signedIn()} baseUrl="http://api.test" fetchImpl={fake.fetchImpl}>
        <TodayProvider now={() => NOW}>{ui}</TodayProvider>
      </AuthProvider>
    </SafeAreaProvider>,
  );
  await waitFor(() => expect(screen.queryByTestId("today-loading")).toBeNull());
  return fake;
}
