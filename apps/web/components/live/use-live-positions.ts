"use client";

import { useEffect, useState } from "react";

import { postJson } from "@/lib/client-api";
import {
  CLOSE_SESSION_OVER,
  applyMessage,
  parseMessage,
  reconnectDelayMs,
  type Positions,
} from "@/lib/live";

/** "live": the snapshot is in and positions are streaming. */
export type LiveStatus = "connecting" | "live" | "reconnecting";

export type TicketResult = { ticket: string; url: string } | "signed_out" | null;

/**
 * A ticket for the socket (ADR 0003), from our own route handler. An expired session is
 * refreshed once, as forms do (`runAction`); refused again means signed out.
 */
export async function fetchTicket(post: typeof postJson = postJson): Promise<TicketResult> {
  for (let i = 0; i < 2; i++) {
    const res = await post("/api/live/ticket", {}).catch(() => null);
    if (!res) return null;
    if (res.ok) return (await res.json().catch(() => null)) as TicketResult;
    if (res.status !== 401 || i > 0) return res.status === 401 ? "signed_out" : null;
    const refreshed = await post("/api/auth/refresh", {}).catch(() => null);
    if (!refreshed?.ok) return "signed_out";
  }
  return null;
}

export type LiveDeps = {
  getTicket?: () => Promise<TicketResult>;
  WebSocketImpl?: typeof WebSocket;
  onSignedOut?: () => void;
};

function goToLogin() {
  const next = window.location.pathname + window.location.search;
  window.location.assign(`/login?next=${encodeURIComponent(next)}`);
}

/**
 * The org's van positions over the live WebSocket (#17). Connects with a fresh single-use ticket
 * every time: on mount, when the API ends the session (close 4000, straight away), and after
 * anything else goes wrong (1, 2, 4 ... 30 s). Positions already shown stay while reconnecting.
 */
export function useLivePositions({ getTicket = fetchTicket, WebSocketImpl, onSignedOut = goToLogin }: LiveDeps = {}) {
  const [positions, setPositions] = useState<Positions>({});
  const [status, setStatus] = useState<LiveStatus>("connecting");

  useEffect(() => {
    // Browser only (the page also renders on the server).
    const WS = WebSocketImpl ?? WebSocket;
    let disposed = false;
    let socket: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let attempt = 0;

    const retry = (now = false) => {
      if (disposed) return;
      setStatus("reconnecting");
      const delay = now ? 0 : reconnectDelayMs(attempt++);
      timer = setTimeout(() => void connect(), delay);
    };

    const connect = async () => {
      timer = null;
      const t = await getTicket();
      if (disposed) return;
      if (t === "signed_out") return onSignedOut();
      if (!t) return retry();
      let ws: WebSocket;
      try {
        ws = new WS(`${t.url}?ticket=${encodeURIComponent(t.ticket)}`);
      } catch {
        return retry();
      }
      socket = ws;
      ws.onmessage = (e) => {
        const msg = parseMessage(e.data);
        if (!msg) return;
        if (msg.type === "snapshot") {
          attempt = 0;
          setStatus("live");
        }
        setPositions((p) => applyMessage(p, msg));
      };
      ws.onclose = (e) => {
        if (socket !== ws) return;
        socket = null;
        retry(e.code === CLOSE_SESSION_OVER);
      };
    };

    void connect();
    return () => {
      disposed = true;
      if (timer) clearTimeout(timer);
      const ws = socket;
      socket = null;
      ws?.close(1000);
    };
    // Connect once per mount; the deps are fixed for the page's life.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return { positions, status };
}
