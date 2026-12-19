import { useSyncExternalStore } from "react";
import type { Config, Snapshot } from "../types";

export type Tab = "plan" | "units" | "hospitals" | "activity";

interface State {
  snap: Snapshot | null;
  config: Config | null;
  connected: boolean;
  selectedId: string | null;
  tab: Tab;
  toast: { id: number; text: string; tone: "info" | "error" } | null;
}

let state: State = { snap: null, config: null, connected: false, selectedId: null, tab: "plan", toast: null };
const listeners = new Set<() => void>();

export function setState(patch: Partial<State>): void {
  state = { ...state, ...patch };
  listeners.forEach((l) => l());
}

export function getState(): State {
  return state;
}

export function useStore<T>(selector: (s: State) => T): T {
  return useSyncExternalStore(
    (cb) => { listeners.add(cb); return () => listeners.delete(cb); },
    () => selector(state),
  );
}

let toastId = 0;
export function toast(text: string, tone: "info" | "error" = "info"): void {
  const id = ++toastId;
  setState({ toast: { id, text, tone } });
  setTimeout(() => { if (state.toast?.id === id) setState({ toast: null }); }, 4500);
}

// --------------------------------------------------------------------- API
export async function api<T = unknown>(path: string, method: "GET" | "POST" = "GET", body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const j = await res.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch { /* keep default */ }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

/** POST and show the server's reason if it refuses (e.g. a unit was taken). */
export async function act<T = unknown>(path: string, body?: unknown): Promise<T | undefined> {
  try {
    return await api<T>(path, "POST", body ?? {});
  } catch (e) {
    toast((e as Error).message, "error");
    return undefined;
  }
}

// ------------------------------------------------------------- live updates
let started = false;

export function startLive(): void {
  if (started) return;
  started = true;
  api<Config>("/api/config").then((config) => setState({ config })).catch(() => {});
  let retry = 500;
  let poll: number | undefined;

  const connect = () => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => {
      retry = 500;
      if (poll) { clearInterval(poll); poll = undefined; }
      setState({ connected: true });
    };
    ws.onmessage = (ev) => setState({ snap: JSON.parse(ev.data) as Snapshot });
    ws.onclose = () => {
      setState({ connected: false });
      // Keep the screen alive over plain HTTP while the socket reconnects.
      if (!poll) {
        poll = window.setInterval(() => {
          api<Snapshot>("/api/state").then((snap) => setState({ snap })).catch(() => {});
        }, 1500);
      }
      setTimeout(connect, retry);
      retry = Math.min(retry * 2, 8000);
    };
  };
  connect();
}
