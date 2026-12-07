/**
 * BACKLOG-4274 PR-C — one fetch per launch: what the interactive callers ask of the background
 * sync scheduler.
 *
 * The scheduler implements it (backgroundSyncScheduler.ts) and cloudSyncHandlers installs it
 * beside the import lock. Read through this registry so the handlers never load the cloud-sync
 * graph (the same reason `installedImportLock()` exists). Not installed (Keepr Cloud never
 * installed this launch): every caller behaves as before PR-C.
 *
 * - `runsFor`: the gate is S-RUN for this user (Keepr Cloud on, on this Mac, for the signed-in
 *   user). Keepr Cloud off: false, so no seed read and no adoption.
 * - `noteInteractiveWalk` (M9 A): a person's completed walk counts as the scheduler's walk for
 *   that user. Called while the caller still holds its lease. Returns whether it was adopted.
 * - `reusableWalk` (M8 B): the scheduler's walk that COMPLETED for this user within
 *   max(checkMinutes, 5) minutes, timing not Off; null otherwise. Never waits for a running tick.
 *   A walk is reused at most once.
 */
import logService from "../logService";
import type { EmailWalkSummary, TextsWalkSummary } from "./ports";

export type WalkLane = "texts" | "email";

export interface InteractiveWalkDetail {
  /** Texts: MAX(ROWID) read before the walk (`seedMaxRowId`); undefined = not read → no adoption. */
  seed?: number | null;
  /** Rows the person's run stored (texts: `messagesImported`; should-fix 2). */
  stored: number;
}

export interface InteractiveWalkPort {
  runsFor(userId: string): boolean;
  noteInteractiveWalk(userId: string, lane: WalkLane, startedAt: number, detail: InteractiveWalkDetail): boolean;
  reusableWalk(userId: string, lane: "texts"): TextsWalkSummary | null;
  reusableWalk(userId: string, lane: "email"): EmailWalkSummary | null;
}

let installed: InteractiveWalkPort | null = null;

export function installInteractiveWalkPort(port: InteractiveWalkPort | null): void {
  installed = port;
}

export function installedInteractiveWalkPort(): InteractiveWalkPort | null {
  return installed;
}

/**
 * The gate read the callers make before asking for the seed. A throw counts as "not under the gate": the person's
 * import then runs exactly as before PR-C (no seed, no adoption) and is never failed by this read.
 */
export function interactiveWalkGateRunsFor(userId: string): boolean {
  try {
    return installed?.runsFor(userId) === true;
  } catch (gateError) {
    logService.debug("[BACKLOG-4274] reading the background sync gate threw; importing as before", "InteractiveWalkPort", {
      code: gateError instanceof Error ? gateError.name : "unknown",
    });
    return false;
  }
}
