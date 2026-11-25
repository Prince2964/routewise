import "server-only";

import { apiUrl } from "@/lib/api";

/**
 * Where browsers reach the API's live WebSocket (#17): API_PUBLIC_URL, or API_URL when the
 * browser can reach that too (dev), as ws:// or wss://.
 */
export function liveUrl(): string {
  const base = (process.env.API_PUBLIC_URL || apiUrl()).replace(/\/$/, "");
  return `${base.replace(/^http/, "ws")}/v1/live`;
}
