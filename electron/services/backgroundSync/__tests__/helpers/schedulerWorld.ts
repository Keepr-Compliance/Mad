/**
 * BACKLOG-4274 P5a: a real BackgroundSyncScheduler with fake ports, for the
 * menu-bar suites. Use with jest's fake clock.
 */
import { BackgroundSyncScheduler } from "../../backgroundSyncScheduler";
import { ImportLock } from "../../importLock";
import type { EmailCheckResult, ObservedOutcome, TextsCheckResult } from "../../ports";

export const USER_A = "user-a-4274";
export const USER_B = "user-b-4274";

export interface SchedulerWorld {
  platform: string;
  dbReady: boolean;
  session: { userId: string } | null;
  auth: string | null;
  row: { enabled: number; local_confirmed_at: string | null } | null;
  quitting: boolean;
}

const textsResult = (): TextsCheckResult => ({
  available: true,
  skipped: null,
  stored: 0,
  storedRows: { messageIds: [], emailIds: [] },
  ranFullWalk: false,
  cancelled: false,
  batchFilled: false,
  heldEscalation: false,
});
const emailResult = (): EmailCheckResult => ({
  available: true,
  skipped: null,
  stored: 0,
  storedRows: { messageIds: [], emailIds: [] },
  full: false,
});

export function schedulerWorld(over: Partial<SchedulerWorld> = {}) {
  const world: SchedulerWorld = {
    platform: "darwin",
    dbReady: true,
    session: { userId: USER_A },
    auth: USER_A,
    row: { enabled: 1, local_confirmed_at: "2026-11-01T00:00:00.000Z" },
    quitting: false,
    ...over,
  };
  const lock = new ImportLock({ setTimeout: (fn, ms) => setTimeout(fn, ms), clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout) });
  const texts = { run: jest.fn(async () => textsResult()) };
  const email = { run: jest.fn(async () => emailResult()) };
  const linker = {
    scoped: jest.fn(async () => ({
      pairsSelected: 0,
      pairsProcessed: 0,
      pairsNotReached: 0,
      pairsAborted: 0,
      aborted: false,
      emailsLinked: 0,
      messagesLinked: 0,
      alreadyLinked: 0,
      errors: 0,
      durationMs: 1,
    })),
    full: jest.fn(async () => ({
      pairsProcessed: 0,
      totalEmailsLinked: 0,
      totalMessagesLinked: 0,
      totalAlreadyLinked: 0,
      totalErrors: 0,
      durationMs: 1,
      aborted: false,
      pairsNotReached: 0,
      pairsAborted: 0,
      failed: false,
    })),
  };
  const upload = { kick: jest.fn(async () => null), setPassIntervalMs: jest.fn() };
  const scheduler = new BackgroundSyncScheduler({
    platform: world.platform,
    dbReady: () => world.dbReady,
    projectRef: "test-project.supabase.co",
    currentSession: () => Promise.resolve(world.session),
    getAuthUserId: () => world.auth,
    readRow: () => world.row,
    readSettingsCopy: async () => null,
    texts,
    email,
    linker,
    upload,
    lock,
    isQuitting: () => world.quitting,
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    now: () => Date.now(),
  });
  const settle = async () => {
    for (let i = 0; i < 5; i++) await jest.advanceTimersByTimeAsync(0);
  };
  const onSettings = async (checkMinutes: number, userId = USER_A) => {
    await scheduler.handOffSettings({ userId, bag: { backgroundSync: { checkMinutes, uploadMinutes: 1 } }, source: "cloud" });
    await settle();
  };
  const outcome = async (o: ObservedOutcome | "thrown") => {
    scheduler.onPassOutcome(o === "thrown" ? { kind: "thrown" } : { kind: "summary", outcome: o });
    await settle();
  };
  /** A session event that re-reads the world (sign-out, another user, Keepr Cloud turned off here). */
  const reevaluate = async () => {
    await scheduler.onSessionChanged({ kind: "saved", userId: world.session?.userId ?? null });
    await settle();
  };
  return { world, scheduler, lock, texts, email, upload, settle, onSettings, outcome, reevaluate };
}
