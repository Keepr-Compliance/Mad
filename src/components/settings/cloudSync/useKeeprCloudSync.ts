/**
 * State of the "Sync now" row (Settings › Keepr Cloud) — BACKLOG-4274.
 *
 * Main decides everything: whether a pass can run, whether a running one is joined, and when the last successful
 * pass finished. While the row is on screen the time is read again every SYNC_STATUS_POLL_MS (a local read in main,
 * no server call), so a background pass moves the label too.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import cloudSyncService from "@/services/cloudSyncService";
import type { CloudSyncNowResult, CloudSyncStatus } from "../../../../electron/types/ipc/window-api-cloud-sync";

export const SYNC_STATUS_POLL_MS = 10_000;

export interface UseKeeprCloudSync {
  /** False until the first read answered (no label is shown before it). */
  read: boolean;
  lastSyncedAt: string | null;
  /** The time the label is worded against; moves with every read. */
  now: number;
  /** This row's own "Sync now" is running. */
  syncing: boolean;
  /** A "Sync now" ended moments ago: main runs nothing for a click yet. */
  waiting: boolean;
  /** How the last "Sync now" ended; null once a later pass succeeded or another action of the section started. */
  result: CloudSyncNowResult | null;
  syncNow: () => Promise<void>;
}

export function useKeeprCloudSync(status: CloudSyncStatus, busy: boolean, onEnded: () => Promise<void> | void): UseKeeprCloudSync {
  const [label, setLabel] = useState<{ read: boolean; lastSyncedAt: string | null; now: number }>({
    read: false,
    lastSyncedAt: null,
    now: Date.now(),
  });
  // A new object per answer, so each answer sets its own timer.
  const [wait, setWait] = useState<{ ms: number } | null>(null);
  const [syncing, setSyncing] = useState(false);
  // Kept with the "last synced" time it was given at: once that time moves, the result no longer applies.
  const [ended, setEnded] = useState<{ result: CloudSyncNowResult; lastSyncedAt: string | null } | null>(null);
  const mounted = useRef(true);
  const running = useRef(false);
  const reads = useRef(0);
  const shown = useRef<string | null>(null);

  const readStatus = useCallback(async () => {
    const mine = ++reads.current;
    const s = await cloudSyncService.syncStatus();
    // Main not reachable: the time already on screen stays, worded against the current clock.
    const at = s ? s.lastSyncedAt : shown.current;
    // An answer that a later read overtook is not shown.
    if (mounted.current && mine === reads.current) {
      shown.current = at;
      if (s) setWait(s.waitMs > 0 ? { ms: s.waitMs } : null);
      setLabel((prev) => ({ read: prev.read || s !== null, lastSyncedAt: at, now: Date.now() }));
    }
    return at;
  }, []);

  useEffect(() => {
    mounted.current = true;
    const handle = setInterval(() => void readStatus(), SYNC_STATUS_POLL_MS);
    return () => {
      mounted.current = false;
      clearInterval(handle);
    };
  }, [readStatus]);

  useEffect(() => {
    if (!wait) return;
    const handle = setTimeout(() => setWait(null), wait.ms);
    return () => clearTimeout(handle);
  }, [wait]);

  // On open, and when Keepr Cloud is turned on, off or moved here.
  useEffect(() => {
    void readStatus();
  }, [status, readStatus]);

  // Another action started (turn off, use this computer): the earlier sentence no longer applies.
  useEffect(() => {
    if (busy) setEnded(null);
  }, [busy]);

  const syncNow = useCallback(async () => {
    if (running.current) return;
    running.current = true;
    setSyncing(true);
    setEnded(null);
    const result = await cloudSyncService.syncNow();
    const lastSyncedAt = await readStatus();
    try {
      await onEnded();
    } finally {
      running.current = false;
      if (mounted.current) {
        setEnded({ result, lastSyncedAt });
        setSyncing(false);
      }
    }
  }, [readStatus, onEnded]);

  const result = ended && ended.lastSyncedAt === label.lastSyncedAt ? ended.result : null;
  return { ...label, syncing, waiting: wait !== null, result, syncNow };
}
