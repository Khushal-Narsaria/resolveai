import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { getAccessToken, refreshSession, websocketUrl } from "../api/client";
import type { LiveEvent } from "../types";
import { keys } from "./queries";
import { useAuth } from "./useAuth";

export type LiveState = "connecting" | "open" | "reconnecting" | "offline" | "disabled";

/** Which cached queries an event makes stale. Events are hints carrying ids only; data is refetched through the API. */
export function staleKeys(event: Pick<LiveEvent, "type" | "ticket_id">): ReadonlyArray<readonly unknown[]> {
  const ticket = event.ticket_id ? [keys.ticket(event.ticket_id)] : [];
  switch (event.type) {
    case "ticket.created":
    case "ticket.assigned":
    case "ticket.status_changed":
    case "ticket.escalated":
    case "ticket.revised":
      return [keys.tickets, ...ticket, keys.notifications, keys.analytics];
    case "message.created":
      return [...ticket, ...(event.ticket_id ? [keys.messages(event.ticket_id)] : []), keys.notifications];
    case "ticket.analyzed":
      return [keys.tickets, ...ticket, ...(event.ticket_id ? [keys.matches(event.ticket_id)] : [])];
    case "attachment.uploaded":
      return ticket;
    case "article.published":
      return [keys.knowledge];
    case "report.ready":
      return [keys.reports, keys.notifications];
    case "sla.at_risk":
      return [keys.notifications, keys.tickets];
    default:
      return [];
  }
}

export function backoffMs(attempt: number): number {
  return Math.min(1000 * 2 ** attempt, 30_000);
}

/** One authenticated socket per session; exponential-backoff reconnect; polling remains the fallback. */
export function useLiveUpdates(): LiveState {
  const qc = useQueryClient();
  const { status } = useAuth();
  const [state, setState] = useState<LiveState>("connecting");

  useEffect(() => {
    if (status !== "signed_in") return;
    let socket: WebSocket | null = null;
    let attempt = 0;
    let stopped = false;
    let timer: number | undefined;
    let ping: number | undefined;

    const connect = async () => {
      if (stopped) return;
      setState(attempt === 0 ? "connecting" : "reconnecting");
      let token = getAccessToken();
      if (!token && attempt > 0) token = (await refreshSession())?.access_token ?? null;
      socket = new WebSocket(websocketUrl());
      socket.onopen = () => socket?.send(JSON.stringify({ token })); // first message, never in the URL
      socket.onmessage = (msg) => {
        if (msg.data === "pong") return;
        const event = JSON.parse(msg.data) as LiveEvent;
        if (event.type === "disabled") {
          stopped = true;
          setState("disabled");
          return;
        }
        if (event.type === "ready") {
          attempt = 0;
          setState("open");
          [keys.tickets, keys.notifications].forEach((k) => qc.invalidateQueries({ queryKey: k })); // catch up after a gap
          return;
        }
        staleKeys(event).forEach((k) => qc.invalidateQueries({ queryKey: k }));
      };
      socket.onclose = (ev) => {
        window.clearInterval(ping);
        if (stopped) return;
        if (ev.code === 4401) void refreshSession();
        attempt += 1;
        setState(navigator.onLine ? "reconnecting" : "offline");
        timer = window.setTimeout(connect, backoffMs(attempt));
      };
      ping = window.setInterval(() => socket?.readyState === WebSocket.OPEN && socket.send("ping"), 25_000);
    };

    void connect();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      window.clearInterval(ping);
      socket?.close();
    };
  }, [status, qc]);
  return state;
}
