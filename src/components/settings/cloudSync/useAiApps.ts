/**
 * State of the AI apps block in Settings › Keepr Cloud — BACKLOG-4285.
 *
 * Main does the server work (cloudSyncService → `cloud-sync:ai-apps-*`); this hook asks and keeps the answer.
 *
 * Calls:
 * - one status call when the block mounts (only when main reports AI apps available), in every Keepr Cloud status,
 *   so a connected app can always be disconnected;
 * - while waiting for an app the user opened: ONE poller for the whole block, every 5 s and on window focus (a focus
 *   call only when the last call started 5 s or more ago), never while a call is in flight. It stops when every
 *   waited-for app is connected, 10 minutes after the last "Open", on signed_out, when the last waiting panel is
 *   closed, or on unmount;
 * - outside waiting: one call on window focus when the last call is 30 s old or more (a disconnect made on the website
 *   clears Connected).
 * BACKLOG-4297: when the brokerage has turned AI app connections off, every wait ends and every panel closes.
 * The address is read again on the first call and on the first call after each "Open"; polls reuse it.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import cloudSyncService from "@/services/cloudSyncService";
import type { AiAppId, AiAppsStatus, CloudSyncView } from "../../../../electron/types/ipc/window-api-cloud-sync";

export const AI_POLL_MS = 5_000;
export const AI_WAIT_MS = 10 * 60_000;
export const AI_FOCUS_IDLE_MS = 30_000;

/** Why every unconnected row's Connect is disabled (one line for the block), or null. */
export type AiBlockReason = "off" | "brokerage_off" | "needs_cloud" | "cloud_not_ready" | "unreachable" | null;

export type AiRowState = "checking" | "connected" | "waiting" | "blocked" | "panel_open" | "not_connected";

/**
 * Precedence (first match wins): AI apps unavailable in this build → the brokerage has turned AI app connections off
 * (turning on Keepr Cloud would not help) → Keepr Cloud off or turning off → Keepr Cloud
 * paused, not active or needing an update → the AI connection switched off on the server → could not check.
 * Connect is enabled in the four remaining statuses (on, error, needs_confirmation, other_computer): the server's
 * consent rule needs only the account's entitlement, not this computer.
 */
export function aiBlockReason(view: CloudSyncView, status: AiAppsStatus | null): AiBlockReason {
  if (!view.aiAppsAvailable) return "off";
  if (!status) return null;
  if (status.brokerageOff) return "brokerage_off";
  if (view.status === "off" || view.status === "turning_off") return "needs_cloud";
  if (view.status === "paused" || view.status === "not_active" || view.status === "update_needed") return "cloud_not_ready";
  if (status.service === "off") return "off";
  if (!status.success || status.service === "unreachable" || status.connected === null) return "unreachable";
  return null;
}

/**
 * One row. Precedence: unavailable → no answer yet (checking) → connected (stays connected, with its menu, in every
 * Keepr Cloud status) → waiting (an unknown answer keeps waiting; it never shows "not connected") → blocked →
 * panel open → not connected.
 */
export function aiRowState(
  app: AiAppId,
  view: CloudSyncView,
  status: AiAppsStatus | null,
  waiting: ReadonlySet<AiAppId>,
  panels: ReadonlySet<AiAppId>,
): AiRowState {
  if (!view.aiAppsAvailable) return "blocked";
  if (!status) return "checking";
  if (status.connected?.[app] === true) return "connected";
  if (waiting.has(app)) return "waiting";
  if (aiBlockReason(view, status) !== null) return "blocked";
  return panels.has(app) ? "panel_open" : "not_connected";
}

export interface UseAiApps {
  status: AiAppsStatus | null;
  waiting: ReadonlySet<AiAppId>;
  panels: ReadonlySet<AiAppId>;
  copied: AiAppId | null;
  disconnecting: AiAppId | null;
  message: { app: AiAppId; kind: "failed" | "support_session" } | null;
  togglePanel: (app: AiAppId) => void;
  copyAddress: (app: AiAppId) => Promise<void>;
  openApp: (app: AiAppId) => void;
  disconnect: (app: AiAppId) => Promise<void>;
}

function without<T>(set: ReadonlySet<T>, value: T): ReadonlySet<T> {
  if (!set.has(value)) return set;
  const next = new Set(set);
  next.delete(value);
  return next;
}

function withValue<T>(set: ReadonlySet<T>, value: T): ReadonlySet<T> {
  if (set.has(value)) return set;
  return new Set([...set, value]);
}

export function useAiApps(enabled: boolean): UseAiApps {
  const [status, setStatus] = useState<AiAppsStatus | null>(null);
  const [waiting, setWaiting] = useState<ReadonlySet<AiAppId>>(() => new Set());
  const [panels, setPanels] = useState<ReadonlySet<AiAppId>>(() => new Set());
  const [deadline, setDeadline] = useState<number | null>(null);
  const [copied, setCopied] = useState<AiAppId | null>(null);
  const [disconnecting, setDisconnecting] = useState<AiAppId | null>(null);
  const [message, setMessage] = useState<UseAiApps["message"]>(null);

  const mounted = useRef(true);
  const inFlight = useRef(false);
  const lastStart = useRef(0);
  const refreshNext = useRef(true);
  const rereadAfter = useRef(false);
  const waitingRef = useRef(waiting);
  waitingRef.current = waiting;
  const disconnectingRef = useRef<AiAppId | null>(null);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  /** One status call. `queue`: when a call is in flight, run one more after it (a disconnect's re-read). */
  const read = useCallback(async (queue = false): Promise<void> => {
    if (inFlight.current) {
      if (queue) rereadAfter.current = true;
      return;
    }
    inFlight.current = true;
    lastStart.current = Date.now();
    const refresh = refreshNext.current;
    refreshNext.current = false;
    let r: AiAppsStatus;
    try {
      r = await cloudSyncService.aiAppsStatus(refresh);
    } finally {
      inFlight.current = false;
    }
    if (!mounted.current) return;
    setStatus(r);
    if (r.error === "signed_out") {
      setWaiting(new Set());
    } else if (r.brokerageOff) {
      setWaiting(new Set());
      setPanels(new Set());
    } else if (r.connected) {
      const connected = r.connected;
      setWaiting((prev) => {
        let next = prev;
        for (const app of prev) if (connected[app]) next = without(next, app);
        return next;
      });
      // A connected app's panel closes (a later Disconnect shows the Connect button, not the old panel).
      setPanels((prev) => {
        let next = prev;
        for (const app of prev) if (connected[app]) next = without(next, app);
        return next;
      });
    }
    if (rereadAfter.current) {
      rereadAfter.current = false;
      void read();
    }
  }, []);

  // Settings opened: one call (only when AI apps can be available in this build).
  useEffect(() => {
    if (enabled) void read();
  }, [enabled, read]);

  const isWaiting = waiting.size > 0;

  // The one poller.
  useEffect(() => {
    if (!isWaiting) return;
    const handle = setInterval(() => void read(), AI_POLL_MS);
    return () => clearInterval(handle);
  }, [isWaiting, read]);

  // The wait ends 10 minutes after the last "Open".
  useEffect(() => {
    if (!isWaiting || deadline === null) return;
    const handle = setTimeout(() => setWaiting(new Set()), Math.max(0, deadline - Date.now()));
    return () => clearTimeout(handle);
  }, [isWaiting, deadline]);

  // Window focus.
  useEffect(() => {
    if (!enabled) return;
    const onFocus = () => {
      const age = Date.now() - lastStart.current;
      if (age >= (waitingRef.current.size > 0 ? AI_POLL_MS : AI_FOCUS_IDLE_MS)) void read();
    };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [enabled, read]);

  const togglePanel = useCallback(
    (app: AiAppId) => {
      if (panels.has(app)) {
        setPanels((prev) => without(prev, app));
        setWaiting((prev) => without(prev, app));
        setCopied((c) => (c === app ? null : c));
      } else {
        setPanels((prev) => withValue(prev, app));
      }
    },
    [panels],
  );

  const copyAddress = useCallback(
    async (app: AiAppId) => {
      const address = status?.address;
      if (!address) return;
      try {
        await navigator.clipboard.writeText(address);
        if (mounted.current) setCopied(app);
      } catch {
        /* the address stays visible and selectable */
      }
    },
    [status],
  );

  const openApp = useCallback((app: AiAppId) => {
    refreshNext.current = true;
    setWaiting((prev) => withValue(prev, app));
    setDeadline(Date.now() + AI_WAIT_MS);
    void cloudSyncService.aiAppsOpen(app);
  }, []);

  const disconnect = useCallback(
    async (app: AiAppId) => {
      if (disconnectingRef.current) return;
      disconnectingRef.current = app;
      setDisconnecting(app);
      setMessage(null);
      const r = await cloudSyncService.aiAppsDisconnect(app);
      disconnectingRef.current = null;
      if (!mounted.current) return;
      setDisconnecting(null);
      if (!r.success) setMessage({ app, kind: r.error === "impersonating" ? "support_session" : "failed" });
      await read(true);
    },
    [read],
  );

  return { status, waiting, panels, copied, disconnecting, message, togglePanel, copyAddress, openApp, disconnect };
}
