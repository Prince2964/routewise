/**
 * The login, kept in the phone's secure storage (Android Keystore / iOS Keychain) and never in
 * plain storage or logs. Every refresh returns a new refresh token, so the pair is saved together.
 */
import * as SecureStore from "expo-secure-store";
import type { AuthResponse, User } from "@routewise/shared";

const KEY = "rw.session";

export type Session = { accessToken: string; refreshToken: string; user: User };

export interface TokenStore {
  load(): Promise<Session | null>;
  save(session: Session): Promise<void>;
  clear(): Promise<void>;
}

export function sessionOf(res: AuthResponse): Session {
  return { accessToken: res.accessToken, refreshToken: res.refreshToken, user: res.user };
}

export const secureTokenStore: TokenStore = {
  async load() {
    const raw = await SecureStore.getItemAsync(KEY);
    if (!raw) return null;
    try {
      const s = JSON.parse(raw) as Session;
      return s.accessToken && s.refreshToken && s.user ? s : null;
    } catch {
      return null;
    }
  },
  async save(session) {
    await SecureStore.setItemAsync(KEY, JSON.stringify(session));
  },
  async clear() {
    await SecureStore.deleteItemAsync(KEY);
  },
};
