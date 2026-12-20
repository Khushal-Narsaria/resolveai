import type { Session } from "../types";

/** Base URL of the API. Empty in development (Vite proxies /api), set at build time for Docker. */
export const API_URL = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, "") ?? "";
const CSRF_KEY = "resolveai.csrf";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;
  readonly requestId?: string;

  constructor(status: number, code: string, message: string, details?: unknown, requestId?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

/** Turn the API error envelope (or anything else) into an ApiError. */
export async function toApiError(res: Response): Promise<ApiError> {
  try {
    const body = await res.json();
    const e = body?.error;
    if (e) return new ApiError(res.status, e.code ?? "ERROR", e.message ?? res.statusText, e.details, e.request_id);
  } catch {
    // non-JSON body
  }
  return new ApiError(res.status, "HTTP_" + res.status, res.statusText || "Request failed");
}

type SessionListener = (session: Session | null) => void;
let accessToken: string | null = null;
let refreshing: Promise<Session | null> | null = null;
let onSession: SessionListener = () => {};

export function setSessionListener(fn: SessionListener) {
  onSession = fn;
}

export function getAccessToken() {
  return accessToken;
}

function applySession(session: Session | null) {
  accessToken = session?.access_token ?? null;
  if (session) localStorage.setItem(CSRF_KEY, session.csrf_token);
  else localStorage.removeItem(CSRF_KEY);
  onSession(session);
}

export async function login(email: string, password: string): Promise<Session> {
  const res = await fetch(`${API_URL}/api/v1/auth/login`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) throw await toApiError(res);
  const session = (await res.json()) as Session;
  applySession(session);
  return session;
}

async function rotate(): Promise<Session | null> {
  // Read the CSRF token inside the lock: another tab may have just rotated the session.
  const csrf = localStorage.getItem(CSRF_KEY);
  if (!csrf) return null;
  try {
    const res = await fetch(`${API_URL}/api/v1/auth/refresh`, { method: "POST", credentials: "include", headers: { "X-CSRF-Token": csrf } });
    if (!res.ok) {
      applySession(null);
      return null;
    }
    const session = (await res.json()) as Session;
    applySession(session);
    return session;
  } catch {
    return null;
  }
}

/**
 * Rotate the refresh cookie. Refresh tokens are single-use and a replayed one revokes the session, so callers in
 * this tab share one request and tabs take turns through a Web Lock (each tab then sends the latest cookie).
 */
export function refreshSession(): Promise<Session | null> {
  if (!refreshing) {
    const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
    // The lock's callback result is itself a promise in the DOM typings; .then() flattens it.
    const run: Promise<Session | null> = locks ? locks.request("resolveai-refresh", rotate).then((result) => result) : rotate();
    refreshing = run.finally(() => {
      refreshing = null;
    });
  }
  return refreshing;
}

export async function register(email: string, password: string, displayName: string): Promise<Session> {
  const res = await fetch(`${API_URL}/api/v1/auth/register`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password, display_name: displayName }),
  });
  if (!res.ok) throw await toApiError(res);
  const session = (await res.json()) as Session;
  applySession(session);
  return session;
}

/** Multipart upload (attachments). */
export async function upload<T>(path: string, file: File): Promise<T> {
  const send = () => {
    const form = new FormData();
    form.append("file", file);
    return fetch(`${API_URL}/api/v1${path}`, {
      method: "POST",
      credentials: "include",
      headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
      body: form,
    });
  };
  let res = await send();
  if (res.status === 401 && (await refreshSession())) res = await send();
  if (!res.ok) throw await toApiError(res);
  return (await res.json()) as T;
}

export async function logout(): Promise<void> {
  const csrf = localStorage.getItem(CSRF_KEY) ?? "";
  try {
    await fetch(`${API_URL}/api/v1/auth/logout`, { method: "POST", credentials: "include", headers: { "X-CSRF-Token": csrf } });
  } finally {
    applySession(null);
  }
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  query?: Record<string, string | number | boolean | string[] | undefined | null>;
  headers?: Record<string, string>;
}

export function buildQuery(query?: RequestOptions["query"]): string {
  if (!query) return "";
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) value.forEach((v) => params.append(key, v));
    else params.set(key, String(value));
  }
  const s = params.toString();
  return s ? `?${s}` : "";
}

/** Authenticated JSON request. A 401 triggers one refresh + retry; a second 401 ends the session. */
export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const send = () =>
    fetch(`${API_URL}/api/v1${path}${buildQuery(options.query)}`, {
      method: options.method ?? "GET",
      credentials: "include",
      headers: {
        ...(options.body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
        ...options.headers,
      },
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
  let res = await send();
  if (res.status === 401 && (await refreshSession())) res = await send();
  if (res.status === 401) applySession(null);
  if (!res.ok) throw await toApiError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Download a protected file (the bearer token cannot be put in a plain link). */
export async function download(path: string, filename: string): Promise<void> {
  let res = await fetch(`${API_URL}${path}`, { credentials: "include", headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {} });
  if (res.status === 401 && (await refreshSession())) {
    res = await fetch(`${API_URL}${path}`, { credentials: "include", headers: { Authorization: `Bearer ${accessToken}` } });
  }
  if (!res.ok) throw await toApiError(res);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function websocketUrl(): string {
  const base = API_URL || window.location.origin;
  return base.replace(/^http/, "ws") + "/api/v1/events";
}
