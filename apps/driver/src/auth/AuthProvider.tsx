/**
 * Who is signed in. Loads the saved login from secure storage on start; the API client
 * signs the driver out when a refresh is refused.
 */
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { OtpRequestResponse } from "@routewise/shared";

import { createApiClient, type ApiClient } from "../api/client";
import { deviceTodayCache } from "../today/deviceCache";
import { secureTokenStore, type Session, type TokenStore } from "./tokens";

export type AuthState =
  | { status: "loading" }
  | { status: "signedOut"; expired?: boolean }
  | { status: "signedIn"; session: Session };

export type Auth = {
  state: AuthState;
  api: ApiClient;
  requestOtp(phone: string): Promise<OtpRequestResponse>;
  verifyOtp(phone: string, code: string): Promise<void>;
  /** "Try the driver app" (#146): offered only by the public demo's API. */
  demoDriverAvailable(): Promise<boolean>;
  startDemoDriver(): Promise<void>;
  logout(): Promise<void>;
};

export const AuthContext = createContext<Auth | null>(null);

function forgetDeviceData(): Promise<void> {
  return deviceTodayCache.clear();
}

export function apiUrl(): string {
  return process.env.EXPO_PUBLIC_API_URL ?? "http://localhost:8000";
}

export function AuthProvider({
  children,
  tokens = secureTokenStore,
  baseUrl = apiUrl(),
  fetchImpl,
  forgetLocalData = forgetDeviceData,
}: {
  children: ReactNode;
  tokens?: TokenStore;
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  /** Sign-out (or an expired login): delete what the phone kept (today's route). */
  forgetLocalData?: () => Promise<void>;
}) {
  const [state, setState] = useState<AuthState>({ status: "loading" });

  const api = useMemo(
    () =>
      createApiClient({
        baseUrl,
        tokens,
        fetch: fetchImpl,
        onSignedOut: () => {
          void forgetLocalData();
          setState({ status: "signedOut", expired: true });
        },
        onSession: (session) => setState({ status: "signedIn", session }),
      }),
    [baseUrl, tokens, fetchImpl, forgetLocalData],
  );

  useEffect(() => {
    let live = true;
    tokens
      .load()
      .catch(() => null)
      .then((session) => {
        if (live) setState(session ? { status: "signedIn", session } : { status: "signedOut" });
      });
    return () => {
      live = false;
    };
  }, [tokens]);

  const value = useMemo<Auth>(
    () => ({
      state,
      api,
      requestOtp: (phone) => api.requestOtp(phone),
      async verifyOtp(phone, code) {
        const session = await api.verifyOtp(phone, code);
        setState({ status: "signedIn", session });
      },
      demoDriverAvailable: () => api.demoDriverAvailable(),
      async startDemoDriver() {
        const session = await api.startDemoDriver();
        setState({ status: "signedIn", session });
      },
      async logout() {
        await api.logout();
        await forgetLocalData();
        setState({ status: "signedOut" });
      },
    }),
    [state, api, forgetLocalData],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth must be used inside <AuthProvider>");
  return auth;
}
