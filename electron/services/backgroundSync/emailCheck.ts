/**
 * BACKLOG-4274 P4: the email check (port `EmailCheck`, ports.ts).
 *
 * Called only by the background sync scheduler, inside its held run, behind
 * its gate (Keepr Cloud on, on this Mac, for the signed-in user). One call =
 * one precache of the signed-in user's connected mailboxes:
 *   - full: true  → the normal precache (backfill, repair pass, network
 *                   preference read) as a scheduled run: it never rejects and
 *                   writes no outcome row; at most 3 gap rounds; 10 min budget;
 *   - full: false → a background run (fetch + store only); no gap rounds; 120 s.
 *
 * What it owns between runs: the per-mailbox back-off, forgotten with the
 * service's carry on sign-out or a different user. The coverage mark, the
 * carry and the gap walk live in `emailSyncService` (plan R2.0).
 *
 * Rules (plan R2.5, E7, E10, E11; ruling after run A; scheduler review):
 *   - never rejects: every path returns an `EmailCheckResult`;
 *   - offline → `skipped: "offline"`, decided here, before any work;
 *   - the 5-minute floor, counted from the user's last precache START (any
 *     caller, manual syncs included). Inside it a full call returns `busy` (the
 *     scheduler keeps the full walk due and calls again next tick), and a fast
 *     call returns `skipped: null` without fetching — unless that last start
 *     was this check's own run that returned `skipped: null` (a cancelled or
 *     refused run is not): the scheduler already spaced the fast call 5
 *     minutes from tick start, and the precache start sits later in its tick
 *     (after the texts step), so re-measuring from it would refuse due runs;
 *   - another precache running → `busy`;
 *   - three abort sources, kept apart:
 *       the scheduler's signal (a click, sign-out, quit) → `cancelled`;
 *       the Settings Cancel button (the service's own controller) → `cancelled`;
 *       this check's own deadline → `skipped: null`: the run used its budget,
 *       its stored rows are reported exactly, the service's carry holds the
 *       rest. Reported as `cancelled` it would keep the full walk due and a
 *       full link owed on every tick for a mailbox that always runs long;
 *   - on any abort the check WAITS for the precache to end (MF5): it never
 *     returns while a provider call of its run is still running, so "the run
 *     ended" means the service's run flag is clear;
 *   - rows stored before an abort or a failure are reported (`storedRows`).
 */
import { onSessionChanged } from "../authEvents";
import { NO_ROWS, type CheckRunOptions, type EmailCheck, type EmailCheckResult } from "./ports";
import type { MailboxRunReport, PrecacheRunOptions, PrecacheRunResult } from "../emailSyncService";

export const UNAVAILABLE_EMAIL_RESULT: EmailCheckResult = Object.freeze({
  available: false,
  skipped: null,
  stored: 0,
  storedRows: NO_ROWS,
  full: false,
});

const MINUTE = 60_000;
/** No provider fetch within 5 minutes of the user's last precache start (plan B3, E11). */
export const EMAIL_FLOOR_MS = 5 * MINUTE;
/** A background run's budget (plan E8). */
export const BACKGROUND_DEADLINE_MS = 120_000;
/** A full run's budget (plan should-fix 2). */
export const FULL_DEADLINE_MS = 10 * MINUTE;
/** Gap rounds per run (ruling after run A): full 3, background 0. */
export const FULL_GAP_ROUNDS = 3;
export const BACKGROUND_GAP_ROUNDS = 0;
/** Back-off after an API failure, or a network failure while online: 5, 10, 20, 40, then 60 min. */
export const BACKOFF_STEPS_MS = [5, 10, 20, 40, 60].map((m) => m * MINUTE);
/** An expired or revoked token is not tried again for an hour, unless the mailbox is reconnected. */
export const TOKEN_PAUSE_MS = 60 * MINUTE;

type MailboxProvider = "microsoft" | "google";

/** What identifies a connected mailbox's token row (a reconnect changes one of them). */
export interface TokenStamp {
  id: string;
  grantedAt: string | null;
}

export interface EmailCheckDeps {
  precache(userId: string, options: PrecacheRunOptions): Promise<PrecacheRunResult>;
  /** When this user's last precache started (any caller), epoch ms, or null. */
  lastPrecacheStartedAt(userId: string): number | null;
  /** Drop the service's in-memory carry for one user, or for everyone. */
  forgetCarry(userId?: string): void;
  isOnline(): boolean;
  /** The cache window from the local preferences copy, or undefined when there is none. */
  readWindowMonths(userId: string): Promise<number | undefined>;
  readTokenStamp(userId: string, provider: MailboxProvider): Promise<TokenStamp | null>;
  now(): number;
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
  log?: {
    debug(message: string, meta?: Record<string, unknown>): void;
    warn(message: string, meta?: Record<string, unknown>): void;
  };
}

interface BackoffEntry {
  accountId: string;
  provider: MailboxProvider;
  kind: "token" | "error";
  /** Consecutive failures (kind "error"); kept after `until` passes, so the next failure waits longer. */
  failures: number;
  until: number;
  /** Kind "token": the token row when it failed. Another id or grant (a reconnect) ends the pause. */
  stamp: TokenStamp | null;
}

const LOG = "[BackgroundSync] email";

const providerOf = (m: MailboxRunReport): MailboxProvider => (m.provider === "outlook" ? "microsoft" : "google");

export interface EmailCheckInstance extends EmailCheck {
  /** Session change (authEvents): sign-out forgets everything; another user forgets the previous one. */
  onSessionChanged(change: { kind: "saved" | "cleared"; userId: string | null }): void;
  /** The accounts in back-off for this user right now. */
  backoffAccounts(userId: string): string[];
}

export function createEmailCheck(deps: EmailCheckDeps): EmailCheckInstance {
  /** Keyed `${userId}:${accountId}`: one user never reads another's entries. */
  const backoff = new Map<string, BackoffEntry>();
  const keyOf = (userId: string, accountId: string): string => `${userId}:${accountId}`;
  let lastUser: string | null = null;
  /** Per user: the service's start time of this check's own last precache. */
  const ownStarts = new Map<string, number>();

  const entriesOf = (userId: string): BackoffEntry[] =>
    [...backoff.entries()].filter(([key]) => key.startsWith(`${userId}:`)).map(([, e]) => e);

  const forgetUser = (userId: string): void => {
    for (const key of [...backoff.keys()]) if (key.startsWith(`${userId}:`)) backoff.delete(key);
    ownStarts.delete(userId);
    deps.forgetCarry(userId);
  };
  const forgetAll = (): void => {
    backoff.clear();
    ownStarts.clear();
    deps.forgetCarry();
    lastUser = null;
  };
  const switchTo = (userId: string): void => {
    if (lastUser !== null && lastUser !== userId) forgetUser(lastUser);
    lastUser = userId;
  };

  const safeOnline = (): boolean => {
    try {
      return deps.isOnline();
    } catch {
      return true; // unknown: let the request decide, as attachmentHandlers.ts does
    }
  };

  const readStamp = async (userId: string, provider: MailboxProvider): Promise<TokenStamp | null | "unreadable"> => {
    try {
      return await deps.readTokenStamp(userId, provider);
    } catch {
      return "unreadable";
    }
  };

  /** The accounts to skip this run. A token pause ends early when the mailbox was reconnected or removed. */
  const activeSkips = async (userId: string, now: number): Promise<string[]> => {
    const skips: string[] = [];
    for (const entry of entriesOf(userId)) {
      if (entry.kind === "token") {
        const stamp = await readStamp(userId, entry.provider);
        const changed =
          stamp !== "unreadable" &&
          (!stamp || !entry.stamp || stamp.id !== entry.stamp.id || stamp.grantedAt !== entry.stamp.grantedAt);
        if (changed) {
          backoff.delete(keyOf(userId, entry.accountId));
          continue;
        }
      }
      if (now < entry.until) skips.push(entry.accountId);
    }
    return skips;
  };

  const recordOutcomes = async (userId: string, mailboxes: readonly MailboxRunReport[], now: number): Promise<void> => {
    for (const m of mailboxes) {
      if (!m.accountId || !m.attempted) continue;
      const key = keyOf(userId, m.accountId);
      if (m.errorClass === null) {
        backoff.delete(key);
        continue;
      }
      if (m.errorClass === "token_expired") {
        const stamp = await readStamp(userId, providerOf(m));
        backoff.set(key, {
          accountId: m.accountId,
          provider: providerOf(m),
          kind: "token",
          failures: 0,
          until: now + TOKEN_PAUSE_MS,
          stamp: stamp === "unreadable" ? null : stamp,
        });
        continue;
      }
      // A network failure while this Mac is offline is not the mailbox's: no growth.
      if (m.errorClass === "network" && !safeOnline()) continue;
      const prior = backoff.get(key);
      const failures = (prior?.kind === "error" ? prior.failures : 0) + 1;
      backoff.set(key, {
        accountId: m.accountId,
        provider: providerOf(m),
        kind: "error",
        failures,
        until: now + BACKOFF_STEPS_MS[Math.min(failures, BACKOFF_STEPS_MS.length) - 1],
        stamp: null,
      });
    }
  };

  const run = async (userId: string, o: CheckRunOptions): Promise<EmailCheckResult> => {
    const full = o.full;
    const ids = new Set<string>();
    const result = (skipped: EmailCheckResult["skipped"]): EmailCheckResult => ({
      available: true,
      skipped,
      stored: ids.size,
      storedRows: { messageIds: [], emailIds: [...ids] },
      full,
    });
    try {
      if (o.signal.aborted) return result("cancelled");
      switchTo(userId);
      if (!safeOnline()) return result("offline");

      const now = deps.now();
      const lastStart = deps.lastPrecacheStartedAt(userId);
      if (lastStart !== null && now - lastStart < EMAIL_FLOOR_MS) {
        if (full) return result("busy");
        if (ownStarts.get(userId) !== lastStart) return result(null);
      }

      const skipAccounts = await activeSkips(userId, now);
      let windowMonths: number | undefined;
      if (!full) {
        try {
          windowMonths = await deps.readWindowMonths(userId);
        } catch {
          windowMonths = undefined;
        }
      }

      const controller = new AbortController();
      let deadlineHit = false;
      const onSchedulerAbort = (): void => controller.abort();
      o.signal.addEventListener("abort", onSchedulerAbort, { once: true });
      // BACKLOG-4274 R1 (MF-3): an abort that landed during the reads above
      // fired before this listener existed; a listener added to an aborted
      // signal never runs. Carry it over now.
      if (o.signal.aborted) controller.abort();
      const timer = deps.setTimeout(
        () => {
          deadlineHit = true;
          controller.abort();
        },
        full ? FULL_DEADLINE_MS : BACKGROUND_DEADLINE_MS,
      );
      let r: PrecacheRunResult;
      try {
        // AWAITED to its end even after an abort (MF5): the service resolves only
        // once its in-flight provider call has settled and its run flag is clear.
        r = await deps.precache(userId, {
          background: !full,
          scheduled: true,
          signal: controller.signal,
          windowMonths,
          skipAccounts,
          onStored: (emailIds) => {
            for (const id of emailIds) ids.add(id);
          },
          recordOutcome: false,
          maxGapRounds: full ? FULL_GAP_ROUNDS : BACKGROUND_GAP_ROUNDS,
        });
      } finally {
        deps.clearTimeout(timer);
        o.signal.removeEventListener("abort", onSchedulerAbort);
      }
      if (r.alreadyInProgress) return result("busy");
      const aborted = o.signal.aborted || deadlineHit || r.cancelled === true;
      // A session change during the run already forgot this user: do not re-create their entries.
      if (!aborted && lastUser === userId) await recordOutcomes(userId, r.mailboxes ?? [], deps.now());
      if (o.signal.aborted) return result("cancelled");
      if (r.cancelled && !deadlineHit) return result("cancelled"); // the Settings Cancel button
      if (deadlineHit || r.runFailed) {
        deps.log?.debug(`${LOG} check ended early`, {
          full,
          deadline: deadlineHit,
          runFailed: r.runFailed ?? null,
          stored: ids.size,
        });
      }
      // Only a run that returns `skipped: null` (complete, deadline, runFailed)
      // counts as this check's own for the floor: a cancelled or refused run's
      // start still holds the next fast call to 5 minutes after it.
      const startedAt = deps.lastPrecacheStartedAt(userId);
      if (startedAt !== null) ownStarts.set(userId, startedAt);
      if (!full) return result(null);
      // BACKLOG-4274 PR-C (M8): whether this full run may stand in for the person's own precache at launch.
      // Not when it used its deadline or failed, skipped a mailbox for back-off (the person's run would have
      // fetched it), had a mailbox error, or left a mailbox in a token pause (the reconnect prompt needs a
      // person-started run: "dead token, 2 by design").
      const at = deps.now();
      const tokenPaused = entriesOf(userId).some((e) => e.kind === "token" && at < e.until);
      const mailboxes = r.mailboxes;
      const reusable =
        !deadlineHit &&
        !r.runFailed &&
        r.cancelled !== true &&
        !r.error &&
        skipAccounts.length === 0 &&
        !tokenPaused &&
        Array.isArray(mailboxes) &&
        mailboxes.every((m) => m.attempted && m.errorClass === null);
      return { ...result(null), walkSummary: { reusable, fetched: r.fetched, stored: r.stored } };
    } catch (error) {
      deps.log?.warn(`${LOG} check failed`, { code: error instanceof Error ? error.name : "unknown" });
      return result(null);
    }
  };

  return {
    run,
    onSessionChanged(change) {
      if (change.kind === "cleared") {
        forgetAll();
        return;
      }
      if (change.userId && lastUser !== null && change.userId !== lastUser) forgetUser(lastUser);
      if (change.userId) lastUser = change.userId;
    },
    backoffAccounts(userId) {
      const now = deps.now();
      return entriesOf(userId)
        .filter((e) => now < e.until)
        .map((e) => e.accountId);
    },
  };
}

/** The production wiring. Each dependency is loaded on first use, so importing this file loads none of them. */
/* eslint-disable @typescript-eslint/no-require-imports */
function productionDeps(): EmailCheckDeps {
  const service = () => (require("../emailSyncService") as typeof import("../emailSyncService")).default;
  const log = () => (require("../logService") as typeof import("../logService")).default;
  return {
    precache: (userId, options) => service().precacheEmails(userId, undefined, options),
    lastPrecacheStartedAt: (userId) => service().getLastPrecacheStartedAt(userId),
    forgetCarry: (userId) => service().forgetMailboxCarry(userId),
    isOnline: () => (require("electron") as typeof import("electron")).net.isOnline(),
    readWindowMonths: async (userId) => {
      const { readPreferencesCopy } = require("../preferencesMirror") as typeof import("../preferencesMirror");
      const { resolveEmailCacheDurationMonths } =
        require("../../utils/preferenceHelper") as typeof import("../../utils/preferenceHelper");
      const copy = await readPreferencesCopy(userId);
      return copy ? resolveEmailCacheDurationMonths(copy.preferences) : undefined;
    },
    readTokenStamp: async (userId, provider) => {
      const databaseService = (require("../databaseService") as typeof import("../databaseService")).default;
      const token = await databaseService.getOAuthToken(userId, provider, "mailbox");
      return token?.id ? { id: token.id, grantedAt: token.permissions_granted_at ?? null } : null;
    },
    now: () => Date.now(),
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (handle) => clearTimeout(handle as NodeJS.Timeout),
    log: {
      debug: (message, meta) => void log().debug(message, "BackgroundSync", meta),
      warn: (message, meta) => void log().warn(message, "BackgroundSync", meta),
    },
  };
}
/* eslint-enable @typescript-eslint/no-require-imports */

const instance = createEmailCheck(productionDeps());

/** The scheduler's port. Its only caller is `cloudSyncHandlers.ts` (the scheduler wiring). */
export const emailCheck: EmailCheck = { run: (userId, o) => instance.run(userId, o) };

// Sign-out forgets every user's back-off and carry; a different user forgets the previous one's.
onSessionChanged((change) => instance.onSessionChanged(change));
