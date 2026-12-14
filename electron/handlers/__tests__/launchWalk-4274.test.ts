/**
 * @jest-environment node
 */
/**
 * BACKLOG-4274 PR-C — one fetch per launch (M9 adoption; M8 reuse and C-LAUNCH-1 follow in this file).
 *
 * REAL: the two handlers (`messages:import-macos`, `emails:precache`), the import lock, `interactiveWait`,
 * the background sync scheduler, `createTextsCheck` and `createEmailCheck`. FAKE: the two producers below
 * (the texts importer and the email precache), one each, shared by the person's run and the background check
 * exactly as the real services are.
 *
 * Producer shapes are transcribed, not invented:
 *  - texts walk success: macOSMessagesImportService.ts `doImport` success return (`success: true`, counts,
 *    `totalAvailable`, `wasCapped`, `seedMaxRowId` when read, `coveredCount`); the seed is read when
 *    `background` or (`readSeed` and not reprocess) — the service line this PR changes;
 *  - texts fast page: `runFastPage`'s `done(...)` (`fastPath` with `nextMark`);
 *  - concurrent refusal: `error: "Import already in progress"`, `alreadyInProgress`, `heldByBackground` when the
 *    background owns the flag;
 *  - email: `precacheEmails`' success return (`fetched`, `stored`, `providerError`, `mailboxes` on a non-force
 *    run) with each `MailboxRunReport` built as at emailSyncService.ts `mailboxReports.push({...})`; its refusal
 *    `{ error: "Precache already in progress", alreadyInProgress: true, heldByBackground? }`.
 *
 * Counting: a texts FETCH is one window walk (fast pages are counted apart); an email FETCH is one precache that
 * is not a background (fast) run — the person's own, or the check's full one.
 *
 * Fixture ids are invented.
 */

type IpcHandler = (event: unknown, ...args: unknown[]) => Promise<unknown>;
const handlers = new Map<string, IpcHandler>();

jest.mock("electron", () => ({
  ipcMain: {
    handle: (channel: string, fn: IpcHandler) => {
      handlers.set(channel, fn);
    },
    on: jest.fn(),
  },
  BrowserWindow: jest.fn(),
  app: { isPackaged: false },
}));
jest.mock("../../utils/wrapHandler", () => ({ wrapHandler: (fn: IpcHandler) => fn }));
jest.mock("../../services/sessionSecurityService", () => ({
  __esModule: true,
  default: { runBusy: (_c: string, fn: () => Promise<unknown>) => fn() },
}));
jest.mock("@sentry/electron/main", () => ({ addBreadcrumb: jest.fn(), captureException: jest.fn() }));
jest.mock("../../services/logService", () => {
  const m = { info: jest.fn(), debug: jest.fn(), warn: jest.fn(), error: jest.fn() };
  return { __esModule: true, default: m, logService: m };
});
jest.mock("../../services/databaseService", () => ({
  __esModule: true,
  default: { getUserById: async (id: string) => ({ id }), getRawDatabase: () => null },
}));

const mockPersonImport = jest.fn();
jest.mock("../../services/macOSMessagesImportService", () => ({
  __esModule: true,
  default: {
    importMessages: (...a: unknown[]) => mockPersonImport(...a),
    requestCancellation: jest.fn(),
  },
}));
jest.mock("../../services/messageRecencyRefresh", () => ({ refreshMessageRecencyAfterImport: jest.fn(async () => undefined) }));
jest.mock("../../services/autoLinkService", () => ({
  autoLinkNewMessagesForUser: jest.fn().mockResolvedValue(undefined),
  expandAttachedThreadsForUser: jest.fn().mockResolvedValue(undefined),
}));
const mockLoadFilters = jest.fn();
jest.mock("../../services/importPlanInputs", () => {
  const { resolveImportPlan } = jest.requireActual("../../services/importPlan");
  return {
    resolveImportPlanForUser: jest.fn(async (o: { mode: string }) =>
      resolveImportPlan({ mode: o.mode, storedFilters: null, auditSpans: [] }),
    ),
    resolveImportPlanFromFilters: jest.fn((o: { mode: string; storedFilters: unknown }) =>
      resolveImportPlan({ mode: o.mode, storedFilters: o.storedFilters, auditSpans: [] }),
    ),
    loadStoredImportFilters: (...a: unknown[]) => mockLoadFilters(...a),
  };
});
jest.mock("../../services/macImportMarker", () => ({ recordMacImportRun: jest.fn() }));

const mockPrecache = jest.fn();
jest.mock("../../services/emailSyncService", () => ({
  __esModule: true,
  default: {
    precacheEmails: (...a: unknown[]) => mockPrecache(...a),
    requestPrecacheCancellation: jest.fn(),
  },
  EMAIL_FETCH_SAFETY_CAP: 0,
  SENT_ITEMS_SAFETY_CAP: 0,
}));
jest.mock("../../utils/rateLimit", () => ({ rateLimiters: { precache: { canExecute: () => ({ allowed: true }) } } }));
jest.mock("../../services/transactionService", () => ({ __esModule: true, default: {} }));
jest.mock("../../services/db/contactDbService", () => ({ getEmailsByContactId: jest.fn() }));
jest.mock("../../services/transactionSyncTrigger", () => ({ triggerBatchTransactionSyncInBackground: jest.fn() }));
jest.mock("../../utils/emailDateRange", () => ({ computeEmailFetchSinceDate: jest.fn() }));
jest.mock("../../utils/validation", () => ({
  ValidationError: class ValidationError extends Error {},
  validateUserId: (id: string) => id,
  validateTransactionId: (id: string) => id,
  sanitizeObject: (o: unknown) => o,
}));

import { registerMessageImportHandlers } from "../messageImportHandlers";
import { registerEmailSyncHandlers } from "../emailSyncHandlers";
import { BackgroundSyncScheduler } from "../../services/backgroundSync/backgroundSyncScheduler";
import { ImportLock, installImportLock, installedImportLock } from "../../services/backgroundSync/importLock";
import { resetInteractiveWaitForTests } from "../../services/backgroundSync/interactiveWait";
import { installInteractiveWalkPort } from "../../services/backgroundSync/interactiveWalkPort";
import { createTextsCheck } from "../../services/backgroundSync/textsCheck";
import { createEmailCheck } from "../../services/backgroundSync/emailCheck";
import { resetSessionListenersForTests } from "../../services/authEvents";
import type { ImportRunOptions, MacOSImportResult } from "../../services/macOSMessagesImportService/types";
import type { ImportPlan } from "../../services/importPlan";
import type { MailboxRunReport, PrecacheRunOptions, PrecacheRunResult } from "../../services/emailSyncService";
import type { ScopedLinkResult } from "../../services/backgroundSync/ports";
import type { AutoLinkNewMessagesResult } from "../../services/autoLinkService";

const A = "user-a-pc-4274";
const B = "user-b-pc-4274";
const MIN = 60_000;

// ------------------------------------------------------------------ the texts producer (one chat.db)

interface TextsWorld {
  max: number;
  walks: Array<{ by: "person" | "background"; cancelled: boolean; seed: number | undefined; mode: string }>;
  fastPages: Array<{ afterRowId: number }>;
  running: "person" | "background" | null;
  /** While set, a window walk waits here (abortable by its signal) — "tick mid-run". */
  hold: Promise<void> | null;
  personResult: Partial<MacOSImportResult>;
  /** Called at the moment the person's walk returns, BEFORE the handler sees it. */
  onPersonWalkReturned: (() => void) | null;
}

const T: TextsWorld = { max: 50, walks: [], fastPages: [], running: null, hold: null, personResult: {}, onPersonWalkReturned: null };

const okImport = (over: Partial<MacOSImportResult> = {}): MacOSImportResult => ({
  success: true,
  messagesImported: 0,
  messagesSkipped: 0,
  attachmentsImported: 0,
  attachmentsUpdated: 0,
  attachmentsSkipped: 0,
  duration: 1,
  ...over,
});

/** `runFastPage`'s outcome for a quiet chat.db: nothing new above the mark. */
function fastPathOf(mark: number) {
  return {
    mark,
    maxRowId: T.max,
    nextMark: Math.max(mark, T.max),
    rowsRead: 0,
    stored: 0,
    present: 0,
    skipped: 0,
    held: 0,
    failed: 0,
    blockedRowIds: [] as number[],
    batchFilled: false,
    shrunk: false,
  };
}

function abortable(p: Promise<void>, signal?: AbortSignal): Promise<void> {
  if (!signal) return p;
  return new Promise<void>((resolve) => {
    if (signal.aborted) return resolve();
    signal.addEventListener("abort", () => resolve(), { once: true });
    void p.then(resolve);
  });
}

async function textsProducer(by: "person" | "background", plan: ImportPlan, o: ImportRunOptions | undefined): Promise<MacOSImportResult> {
  if (T.running) {
    return okImport({
      success: false,
      error: "Import already in progress",
      alreadyInProgress: true,
      ...(T.running === "background" ? { heldByBackground: true as const } : {}),
    });
  }
  T.running = by;
  try {
    if (o?.fast) {
      T.fastPages.push({ afterRowId: o.fast.afterRowId });
      return okImport({ fastPath: fastPathOf(o.fast.afterRowId) });
    }
    // The service line this PR changes: the seed is read FIRST, before the walk.
    const readSeed = o?.background === true || (o?.readSeed === true && plan.mode !== "reprocess");
    const seed = readSeed ? T.max : undefined;
    if (T.hold) await abortable(T.hold, o?.signal);
    const cancelled = o?.signal?.aborted === true;
    const extra = by === "person" ? T.personResult : {};
    const r = okImport({
      messagesImported: 3,
      totalAvailable: 40,
      wasCapped: false,
      coveredCount: 40,
      ...(seed !== undefined ? { seedMaxRowId: seed } : {}),
      ...(cancelled ? { cancelled: true } : {}),
      ...extra,
    });
    T.walks.push({ by, cancelled: r.cancelled === true || !r.success, seed, mode: plan.mode });
    if (by === "person") T.onPersonWalkReturned?.();
    return r;
  } finally {
    T.running = null;
  }
}

// ------------------------------------------------------------------ the email producer (one service)

interface MailWorld {
  fetches: Array<{ by: "person" | "background"; full: boolean }>;
  fastRuns: number;
  running: "scheduled" | "interactive" | null;
  lastStart: Map<string, number>;
  hold: Promise<void> | null;
  /** Override the person's / the check's result. */
  personResult: Partial<PrecacheRunResult> | null;
  checkResult: Partial<PrecacheRunResult> | null;
  onPersonPrecacheReturned: (() => void) | null;
}
const M: MailWorld = {
  fetches: [],
  fastRuns: 0,
  running: null,
  lastStart: new Map(),
  hold: null,
  personResult: null,
  checkResult: null,
  onPersonPrecacheReturned: null,
};

/** One mailbox report, as `mailboxReports.push({...})` builds it for a complete round. */
const mailbox = (over: Partial<MailboxRunReport> = {}): MailboxRunReport => ({
  provider: "outlook",
  accountId: "acct-pc-1",
  attempted: true,
  complete: true,
  truncated: false,
  carry: { mark: "2026-12-07T20:00:00.000Z", gap: null, pendingMark: null },
  stored: 2,
  gapRounds: 0,
  failedRowsHeld: 0,
  errorClass: null,
  ...over,
});

async function precacheProducer(userId: string, options: PrecacheRunOptions | undefined): Promise<PrecacheRunResult> {
  if (M.running) {
    return {
      fetched: 0,
      stored: 0,
      error: "Precache already in progress",
      alreadyInProgress: true,
      ...(M.running === "scheduled" ? { heldByBackground: true as const } : {}),
    };
  }
  M.running = options?.scheduled === true ? "scheduled" : "interactive";
  M.lastStart.set(userId, Date.now());
  try {
    const person = options?.scheduled !== true;
    if (options?.background) M.fastRuns++;
    else M.fetches.push({ by: person ? "person" : "background", full: !person });
    if (M.hold) await abortable(M.hold, options?.signal);
    if (options?.signal?.aborted) return { fetched: 1, stored: 1, cancelled: true, mailboxes: [mailbox()] };
    const over = person ? M.personResult : M.checkResult;
    const r: PrecacheRunResult = { fetched: 4, stored: 2, providerError: undefined, mailboxes: [mailbox()], ...(over ?? {}) };
    if (person) M.onPersonPrecacheReturned?.();
    return r;
  } finally {
    M.running = null;
  }
}

// ------------------------------------------------------------------ the world

const fullLinkOk = (): AutoLinkNewMessagesResult => ({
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
});
const scopedOk = (): ScopedLinkResult => ({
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
});

interface World {
  scheduler: BackgroundSyncScheduler;
  lock: ImportLock;
  textsCheck: ReturnType<typeof createTextsCheck>;
  session: { userId: string };
  enabled: { value: boolean };
  textsFull: () => boolean[];
  emailFull: () => boolean[];
  linkFull: jest.Mock;
  start: (checkMinutes?: number) => Promise<void>;
  /** The gate evaluated and the first tick scheduled, NOT run (no timer advanced). */
  startNoTick: (checkMinutes?: number) => Promise<void>;
  setCheckMinutes: (m: number) => Promise<void>;
  settle: () => Promise<void>;
  advance: (ms: number) => Promise<void>;
}

function world(opts: { backgroundImport?: (plan: ImportPlan, o: ImportRunOptions) => Promise<MacOSImportResult> } = {}): World {
  const session = { userId: A };
  const enabled = { value: true };
  const lock = new ImportLock({
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    log: { warn: () => undefined },
  });
  const prefs = { filters: { lookbackMonths: 3 }, source: "macos-native", origin: "cloud" as const };
  const textsCheck = createTextsCheck({
    platform: "darwin",
    importMessages: (_u, plan, o) => (opts.backgroundImport ? opts.backgroundImport(plan, o) : textsProducer("background", plan, o)),
    isSyncInFlight: () => false,
    getPrefs: () => prefs,
    readPrefsForWalk: async () => prefs,
    resolvePlan: (_u, filters) =>
      jest.requireActual("../../services/importPlan").resolveImportPlan({ mode: "delta", storedFilters: filters, auditSpans: [] }),
    recordMacImportRun: jest.fn(),
    recordImport: jest.fn(),
    refreshRecency: jest.fn(async () => undefined),
    expandThreads: jest.fn(async () => undefined),
    recordExpansionRun: jest.fn(),
    onPrefsCleared: () => () => undefined,
    now: () => Date.now(),
    log: { debug: jest.fn(), warn: jest.fn() },
  });
  const emailCheck = createEmailCheck({
    precache: (userId, options) => precacheProducer(userId, options),
    lastPrecacheStartedAt: (userId) => M.lastStart.get(userId) ?? null,
    forgetCarry: () => undefined,
    isOnline: () => true,
    readWindowMonths: async () => 3,
    readTokenStamp: async () => ({ id: "tok-pc-1", grantedAt: null }),
    now: () => Date.now(),
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
  });
  const textsRuns: boolean[] = [];
  const emailRuns: boolean[] = [];
  const linkFull = jest.fn(async () => fullLinkOk());
  const scheduler = new BackgroundSyncScheduler({
    platform: "darwin",
    dbReady: () => true,
    projectRef: "test-project.supabase.co",
    currentSession: async () => session,
    getAuthUserId: () => session.userId,
    readRow: () => (enabled.value ? { enabled: 1, local_confirmed_at: "2026-11-01T00:00:00.000Z" } : null),
    readSettingsCopy: async () => null,
    texts: {
      run: (u, o) => {
        textsRuns.push(o.full);
        return textsCheck.run(u, o);
      },
      adoptWalk: (u, seed) => textsCheck.adoptWalk(u, seed),
    },
    email: {
      run: (u, o) => {
        emailRuns.push(o.full);
        return emailCheck.run(u, o);
      },
    },
    linker: { scoped: jest.fn(async () => scopedOk()), full: linkFull },
    upload: { kick: jest.fn(async () => null), setPassIntervalMs: jest.fn() },
    lock,
    isQuitting: () => false,
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    now: () => Date.now(),
  });
  installImportLock(lock);
  installInteractiveWalkPort(scheduler);
  const settle = async () => {
    for (let i = 0; i < 12; i++) await jest.advanceTimersByTimeAsync(0);
  };
  const setCheckMinutes = async (m: number) => {
    await scheduler.handOffSettings({ userId: session.userId, bag: { backgroundSync: { checkMinutes: m, uploadMinutes: 1 } }, source: "write" });
    await settle();
  };
  return {
    scheduler,
    lock,
    textsCheck,
    session,
    enabled,
    textsFull: () => textsRuns,
    emailFull: () => emailRuns,
    linkFull,
    start: async (checkMinutes = 1) => {
      await scheduler.start();
      await scheduler.handOffSettings({
        userId: session.userId,
        bag: { backgroundSync: { checkMinutes, uploadMinutes: 1 } },
        source: "cloud",
      });
      await settle();
    },
    startNoTick: async (checkMinutes = 1) => {
      await scheduler.start();
      await scheduler.handOffSettings({
        userId: session.userId,
        bag: { backgroundSync: { checkMinutes, uploadMinutes: 1 } },
        source: "cloud",
      });
    },
    setCheckMinutes,
    settle,
    advance: async (ms: number) => {
      await jest.advanceTimersByTimeAsync(ms);
      await settle();
    },
  };
}

// ------------------------------------------------------------------ the two clicks

let textsHandler: IpcHandler;
let emailHandler: IpcHandler;

interface TextsReply extends Partial<MacOSImportResult> {
  success: boolean;
}
interface EmailReply {
  success: boolean;
  emailsFetched?: number;
  emailsStored?: number;
  error?: string;
  providerError?: unknown;
  busyBackground?: boolean;
}

const textsClick = (userId = A, force = false) => textsHandler({}, userId, force) as Promise<TextsReply>;
const emailClick = (userId = A, force = false) => emailHandler({}, userId, force) as Promise<EmailReply>;


beforeAll(() => {
  registerMessageImportHandlers();
  registerEmailSyncHandlers();
  textsHandler = handlers.get("messages:import-macos")!;
  emailHandler = handlers.get("emails:precache")!;
});

let w: World;

function resetProducers(): void {
  T.max = 50;
  T.walks = [];
  T.fastPages = [];
  T.running = null;
  T.hold = null;
  T.personResult = {};
  T.onPersonWalkReturned = null;
  M.fetches = [];
  M.fastRuns = 0;
  M.running = null;
  M.lastStart = new Map();
  M.hold = null;
  M.personResult = null;
  M.checkResult = null;
  M.onPersonPrecacheReturned = null;
  mockPersonImport.mockReset();
  mockPersonImport.mockImplementation((_u: string, _p: unknown, plan: ImportPlan, o?: ImportRunOptions) =>
    textsProducer("person", plan, o),
  );
  mockPrecache.mockReset();
  mockPrecache.mockImplementation((u: string, _p: unknown, o?: PrecacheRunOptions) => precacheProducer(u, o));
  mockLoadFilters.mockReset();
  mockLoadFilters.mockResolvedValue({ lookbackMonths: 3 });
  resetInteractiveWaitForTests();
  resetSessionListenersForTests();
}

beforeEach(() => {
  jest.useFakeTimers({ now: new Date("2026-12-07T21:00:00.000Z") });
  resetProducers();
  w = world();
});

afterEach(() => {
  w.scheduler.stop();
  installImportLock(null);
  installInteractiveWalkPort(null);
  jest.useRealTimers();
});

const microtasks = async () => {
  for (let i = 0; i < 30; i++) await Promise.resolve();
};

/**
 * "Sync first": the gate is S-RUN and the first tick is scheduled (a 0 ms timer) but has not run when the
 * person's lease is taken. The tick then fires while the person's walk is in progress and is refused.
 */
async function syncFirstTexts(checkMinutes = 1): Promise<TextsReply> {
  await w.startNoTick(checkMinutes);
  let releaseWalk!: () => void;
  T.hold = new Promise<void>((r) => (releaseWalk = r));
  const click = textsClick();
  await microtasks();
  expect(w.lock.isBusy()).toBe(true); // the lease is held before the tick
  await w.settle(); // the first tick fires: refused (interactive_held)
  releaseWalk();
  T.hold = null;
  const r = await click;
  await w.settle();
  return r;
}

// ================================================================== M9 — adoption

describe("M9: a person's completed walk counts as the scheduler's walk (texts)", () => {
  it("control: sync first → the tick is refused while the person walks; afterwards fast ticks only (texts 1 walk)", async () => {
    const r = await syncFirstTexts();
    expect(r.success).toBe(true);
    await w.advance(5 * MIN);
    expect(T.walks.map((x) => x.by)).toEqual(["person"]);
    expect(w.textsFull().every((full) => full === false)).toBe(true);
    expect(w.textsFull().length).toBeGreaterThanOrEqual(4);
  });

  it("C-ADOPT-SEED: the seed read BEFORE the person's walk is the mark the next fast tick reads from", async () => {
    T.max = 70;
    T.onPersonWalkReturned = () => {
      T.max = 75; // texts that arrived during the walk: above the seed
    };
    await syncFirstTexts();
    expect(w.textsCheck.markFor(A)).toBe(70);
    await w.advance(MIN);
    expect(T.fastPages[0]).toEqual({ afterRowId: 70 });
  });

  it("the seed is passed ONLY under the gate: Keepr Cloud off → the importer gets today's three arguments", async () => {
    w.enabled.value = false;
    await w.start();
    const r = await textsClick();
    expect(r.success).toBe(true);
    expect(mockPersonImport).toHaveBeenCalledTimes(1);
    expect(mockPersonImport.mock.calls[0]).toHaveLength(3);
    expect(T.walks[0].seed).toBeUndefined();
    expect(mockLoadFilters).not.toHaveBeenCalled();
  });

  it("under the gate the importer is asked for the seed, and the filters come from one read that must succeed", async () => {
    await w.start();
    await w.advance(MIN); // the first tick's walk completes
    await textsClick();
    const call = mockPersonImport.mock.calls[0];
    expect(call[3]).toEqual({ readSeed: true });
    expect(mockLoadFilters).toHaveBeenCalledTimes(1);
    expect(mockLoadFilters).toHaveBeenCalledWith(A, { failOnError: true });
  });

  it.each([
    ["cancelled", { cancelled: true }],
    ["failed", { success: false, error: "Import failed: disk" }],
  ])("a %s person walk is NOT adopted: the next tick walks", async (_n, over) => {
    T.personResult = over as Partial<MacOSImportResult>;
    await syncFirstTexts();
    await w.advance(MIN);
    expect(w.textsFull()).toContain(true);
    expect(T.walks.filter((x) => x.by === "background")).toHaveLength(1);
  });

  it("a Force re-import (reprocess) is NOT adopted and reads no seed", async () => {
    let releaseWalk!: () => void;
    T.hold = new Promise<void>((r) => (releaseWalk = r));
    await w.startNoTick();
    const click = textsClick(A, true);
    await microtasks();
    await w.settle();
    releaseWalk();
    T.hold = null;
    await click;
    await w.settle();
    expect(T.walks[0]).toMatchObject({ by: "person", mode: "reprocess", seed: undefined });
    expect(mockPersonImport.mock.calls[0]).toHaveLength(3); // `readSeed` is never asked for a reprocess
    await w.advance(MIN);
    expect(T.walks.filter((x) => x.by === "background")).toHaveLength(1);
  });

  it("wrong build — filters from a FAILED read (defaults): the import runs as today, NOT adopted, no seed read", async () => {
    mockLoadFilters.mockRejectedValue(new Error("network down"));
    const r = await syncFirstTexts();
    expect(r.success).toBe(true);
    expect(T.walks[0]).toMatchObject({ by: "person", seed: undefined });
    await w.advance(MIN);
    expect(T.walks.filter((x) => x.by === "background")).toHaveLength(1);
  });

  it("wrong build — wrong user after a sign-in switch: B's walk is not adopted for A, and A's state is not touched", async () => {
    await w.start();
    await w.advance(MIN); // A's first walk
    expect(w.textsCheck.markFor(A)).toBe(50);
    w.session.userId = B;
    await w.scheduler.onSessionChanged({ kind: "saved", userId: B });
    await w.scheduler.handOffSettings({ userId: B, bag: { backgroundSync: { checkMinutes: 1, uploadMinutes: 1 } }, source: "cloud" });
    await w.settle();
    expect(w.scheduler.getGate().sRun).toBe(true); // S-RUN — for B
    // A click for A arrives after B signed in (the renderer had A's id): the gate runs for B, not A.
    T.max = 90;
    await textsClick(A);
    expect(mockPersonImport.mock.calls[0]).toHaveLength(3);
    expect(w.textsCheck.markFor(A)).toBe(50);
    expect(w.scheduler.noteInteractiveWalk(A, "texts", Date.now(), { seed: 90, stored: 1 })).toBe(false);
  });

  it("S5 kept: adoption drops released rows — after a restore lowered MAX, a reused ROWID above the seed is not skipped", async () => {
    // Fast pages as the service's fast run reports them (fastPathMark: the mark stops before the first held row,
    // and passes a held row only when it is released): row 80 has no chat link yet, so it is held.
    w.scheduler.stop();
    w = world({
      backgroundImport: async (plan, o) => {
        if (o.fast) {
          T.fastPages.push({ afterRowId: o.fast.afterRowId });
          const released = o.fast.releasedRowIds?.has(80) === true;
          return okImport({
            fastPath: {
              ...fastPathOf(o.fast.afterRowId),
              maxRowId: 81,
              nextMark: released ? 81 : 79,
              blockedRowIds: [80],
              held: released ? 0 : 1,
            },
          });
        }
        return textsProducer("background", plan, o);
      },
    });
    await w.start(1); // the walk seeds mark 50
    await w.advance(5 * MIN); // five fast ticks hold row 80 (mark 79); the fifth asks once and releases it
    expect(w.textsCheck.markFor(A)).toBe(79);
    // Before the moved-up walk runs, a Messages restore has lowered MAX to 61 and the person's walk is adopted
    // with seed 61 (it replaces the moved-up walk). A new text then reuses ROWID 80, again with no chat link.
    T.max = 61;
    await textsClick();
    expect(w.textsCheck.markFor(A)).toBe(61);
    await w.advance(MIN);
    // The old release is gone: row 80 holds the mark (79) instead of being skipped by rule (the mark would be 81).
    expect(w.textsFull()).toEqual([true, false, false, false, false, false, false]);
    expect(w.textsCheck.markFor(A)).toBe(79);
  });

  it("no seed, no adoption: noteInteractiveWalk refuses a texts walk whose seed was not read", async () => {
    await w.start();
    expect(w.scheduler.noteInteractiveWalk(A, "texts", Date.now(), { stored: 1 })).toBe(false);
    expect(w.scheduler.noteInteractiveWalk(A, "texts", Date.now(), { seed: null, stored: 1 })).toBe(true); // an empty chat.db: MAX = null → 0
  });

  it("should-fix 2: a person's walk that stored 0 owes the full link; one that stored rows does not", async () => {
    T.personResult = { messagesImported: 0 };
    await syncFirstTexts();
    expect(w.scheduler.owedUsers()).toEqual([A]);
    T.personResult = { messagesImported: 5 };
    w.scheduler.stop();
    w = world();
    await syncFirstTexts();
    expect(w.scheduler.owedUsers()).toEqual([]);
  });

  it("should-fix 3: adoption clears a stale failed walk, so a filled fast page moves the walk up at once", async () => {
    let failWalks = true;
    let fill = false;
    w.scheduler.stop();
    w = world({
      backgroundImport: async (plan, o) => {
        if (!o.fast && failWalks) {
          T.walks.push({ by: "background", cancelled: true, seed: undefined, mode: plan.mode });
          return okImport({ success: false, error: "Failed to open chat.db" });
        }
        if (o.fast && fill) {
          T.fastPages.push({ afterRowId: o.fast.afterRowId });
          return okImport({ fastPath: { ...fastPathOf(o.fast.afterRowId), maxRowId: 2050, nextMark: 2050, rowsRead: 2000, present: 2000, batchFilled: true } });
        }
        return textsProducer("background", plan, o);
      },
    });
    await w.start(); // tick 1: the walk fails → failedWalkAt set, no walk for 60 min
    failWalks = false;
    await textsClick(); // adopted: failedWalkAt cleared
    fill = true;
    await w.advance(MIN); // a fast tick fills its page → the walk moves up
    fill = false;
    await w.advance(MIN);
    expect(w.textsFull()).toEqual([true, false, true]);
  });
});

describe("M9: adoption happens while the lease is held, and never for a lease-less run (texts)", () => {
  it("binding 3: adopted BEFORE the lease release — a tick started at that moment is refused interactive_held", async () => {
    await w.start();
    const probes: Array<Promise<string>> = [];
    const real = w.scheduler.noteInteractiveWalk.bind(w.scheduler);
    jest.spyOn(w.scheduler, "noteInteractiveWalk").mockImplementation((...a) => {
      probes.push(w.lock.runBackground("fast", async () => undefined).then((r) => (r.ran ? "ran" : r.reason)));
      return real(...a);
    });
    await textsClick();
    expect(probes).toHaveLength(1);
    expect(await probes[0]).toBe("interactive_held");
    expect(w.lock.isBusy()).toBe(false);
  });

  it("binding 1 (texts): a click whose wait timed out runs WITHOUT a lease and is not adopted (no seed asked)", async () => {
    await w.startNoTick();
    let end!: () => void;
    void w.lock.runBackground("full", () => new Promise<void>((r) => (end = r))); // a run that ignores its abort
    const note = jest.spyOn(w.scheduler, "noteInteractiveWalk");
    const click = textsClick();
    await jest.advanceTimersByTimeAsync(65_001);
    const r = await click;
    expect(r.success).toBe(true);
    expect(mockPersonImport.mock.calls[0]).toHaveLength(3);
    expect(note).not.toHaveBeenCalled();
    end();
  });

  it("a throwing gate read never fails the person's import: it runs as before PR-C (no seed, no adoption)", async () => {
    await w.start();
    jest.spyOn(w.scheduler, "runsFor").mockImplementation(() => {
      throw new Error("gate read failed");
    });
    const note = jest.spyOn(w.scheduler, "noteInteractiveWalk");
    const r = await textsClick();
    expect(r.success).toBe(true);
    expect(mockPersonImport.mock.calls[0]).toHaveLength(3);
    expect(note).not.toHaveBeenCalled();
    expect(w.lock.isBusy()).toBe(false);
  });

  it("binding 2: a throw on the adoptable planning path (after the one read, inside the plan's try) releases the lease", async () => {
    await w.start();
    const { resolveImportPlanFromFilters } = jest.requireMock("../../services/importPlanInputs") as { resolveImportPlanFromFilters: jest.Mock };
    resolveImportPlanFromFilters.mockImplementationOnce(() => {
      throw new Error("plan failed");
    });
    await expect(textsClick()).rejects.toThrow("plan failed");
    expect(mockLoadFilters).toHaveBeenCalledWith(A, { failOnError: true });
    expect(mockPersonImport).not.toHaveBeenCalled();
    expect(w.lock.isBusy()).toBe(false);
  });
});

/** The person's email lease is taken before the scheduler's first tick. */
async function syncFirstEmail(checkMinutes = 1): Promise<EmailReply> {
  await w.startNoTick(checkMinutes);
  let release!: () => void;
  M.hold = new Promise<void>((r) => (release = r));
  const click = emailClick();
  await microtasks();
  expect(w.lock.isBusy()).toBe(true);
  await w.settle();
  release();
  M.hold = null;
  const r = await click;
  await w.settle();
  return r;
}

describe("M9 email — choice 'gap round owed → the walk stays due'", () => {
  it("control: sync first, the next tick 15 min later (past the 5-min floor) → no second full email fetch (email 1)", async () => {
    const r = await syncFirstEmail(15);
    expect(r.success).toBe(true);
    await w.advance(15 * MIN);
    expect(w.emailFull()).not.toContain(true);
    expect(M.fetches).toEqual([{ by: "person", full: false }]);
  });

  it("a person's run that left a GAP open (a gap round owed) is not adopted: the check's full walk stays due and walks it", async () => {
    M.personResult = {
      mailboxes: [
        // A gap opened by an earlier truncated round; this run's top round completed and its 2 gap rounds did not
        // close it (`complete` covers the top round only, emailSyncService.ts mailboxReports.push).
        mailbox({
          complete: true,
          truncated: false,
          gapRounds: 2,
          carry: {
            mark: null,
            gap: { after: "2026-11-01T00:00:00.000Z", before: "2026-11-20T00:00:00.000Z" },
            pendingMark: "2026-12-07T20:00:00.000Z",
          },
        }),
      ],
    };
    await syncFirstEmail(15);
    await w.advance(15 * MIN);
    expect(M.fetches.map((f) => f.by)).toEqual(["person", "background"]);
  });

  it.each([
    ["a mailbox error", { mailboxes: [mailbox({ errorClass: "network" as const, complete: false })] }],
    // SF1: a mailbox whose top round did not complete, with no error and no gap, is still not adopted.
    ["a mailbox that did not complete (no error, no gap)", { mailboxes: [mailbox({ complete: false })] }],
    ["an expired token (providerError)", { providerError: { provider: "microsoft" as const, message: "expired", tokenExpired: true } }],
    ["a cancel", { cancelled: true }],
    ["no mailbox reports (a force run's shape)", { mailboxes: undefined }],
  ])("not adopted after %s: the check's full walk stays due", async (_n, over) => {
    M.personResult = over as Partial<PrecacheRunResult>;
    await syncFirstEmail(15);
    await w.advance(15 * MIN);
    expect(M.fetches.map((f) => f.by)).toEqual(["person", "background"]);
  });

  it("a Force re-cache is never adopted", async () => {
    await w.startNoTick(15);
    const note = jest.spyOn(w.scheduler, "noteInteractiveWalk");
    await emailClick(A, true);
    expect(note).not.toHaveBeenCalled();
  });

  it("binding 3 (email): adopted BEFORE the lease release — a tick started at that moment is refused interactive_held", async () => {
    await w.start();
    await w.advance(6 * MIN); // past the first walk and the floor
    const probes: Array<Promise<string>> = [];
    const real = w.scheduler.noteInteractiveWalk.bind(w.scheduler);
    jest.spyOn(w.scheduler, "noteInteractiveWalk").mockImplementation((...a) => {
      probes.push(w.lock.runBackground("fast", async () => undefined).then((r) => (r.ran ? "ran" : r.reason)));
      return real(...a);
    });
    await emailClick();
    expect(probes).toHaveLength(1);
    expect(await probes[0]).toBe("interactive_held");
  });

  it("binding 1 + 4 (email): a click whose wait timed out runs without a lease (the lock still busy with the hung run) and is NOT adopted", async () => {
    await w.startNoTick(15);
    let end!: () => void;
    void w.lock.runBackground("full", () => new Promise<void>((r) => (end = r)));
    const note = jest.spyOn(w.scheduler, "noteInteractiveWalk");
    const click = emailClick();
    await jest.advanceTimersByTimeAsync(65_001);
    const r = await click;
    expect(r.success).toBe(true);
    // The lock says "busy" here (the hung run) — a build that reads the lease or the owner from the lock adopts.
    expect(installedImportLock()?.isBusy()).toBe(true);
    expect(note).not.toHaveBeenCalled();
    end();
  });

  it("binding 4: the run's owner comes from the service — a refusal by another holder's flag (owner scheduled) is never adopted", async () => {
    await w.startNoTick(15);
    M.running = "scheduled"; // the service flag is held by a background check (owner field `scheduled`)
    const note = jest.spyOn(w.scheduler, "noteInteractiveWalk");
    const r = await emailClick();
    expect(r.success).toBe(false);
    expect(note).not.toHaveBeenCalled();
    M.running = null;
  });
});

// ================================================================== M8 — reuse, and C-LAUNCH-1

const autoTexts = (userId = A) => textsHandler({}, userId, false, "auto") as Promise<TextsReply>;
const autoEmail = (userId = A) => emailHandler({}, userId, false, "auto") as Promise<EmailReply>;
/** The dashboard's automatic sync: the emails leg, then the messages leg (SyncOrchestratorService order). */
async function launchSync(): Promise<{ email: EmailReply; texts: TextsReply }> {
  const email = await autoEmail();
  await w.settle();
  const texts = await autoTexts();
  await w.settle();
  return { email, texts };
}
/** Completed fetches only; aborted parts are listed apart. */
const completed = () => ({
  texts: T.walks.filter((x) => !x.cancelled).length,
  email: M.fetches.length,
});
const abortedTextsParts = () => T.walks.filter((x) => x.cancelled).length;

/** The texts walk summary as `textsCheck` stores it (the producer's walk result, minus `success`). */
const WALK_SUMMARY = {
  messagesImported: 3,
  messagesSkipped: 0,
  attachmentsImported: 0,
  attachmentsUpdated: 0,
  attachmentsSkipped: 0,
  duration: 1,
  totalAvailable: 40,
  wasCapped: false,
  coveredCount: 40,
};

describe("C-LAUNCH-1: every ordering of the launch (texts / email completed fetches)", () => {
  it("sync first → 1 / 1 (A)", async () => {
    await w.startNoTick(15);
    let releaseMail!: () => void;
    M.hold = new Promise<void>((r) => (releaseMail = r));
    const email = autoEmail();
    await microtasks();
    await w.settle(); // the first tick fires: refused interactive_held
    releaseMail();
    M.hold = null;
    await email;
    await autoTexts();
    await w.advance(15 * MIN); // the next tick lands past the 5-min floor
    expect(completed()).toEqual({ texts: 1, email: 1 });
    expect(w.textsFull()).not.toContain(true);
    expect(w.emailFull()).not.toContain(true);
  });

  it("tick mid-run → 1 + the aborted part / 1 (A)", async () => {
    T.hold = new Promise<void>(() => undefined); // the tick's walk is still running when the sync arrives
    await w.start(15);
    T.hold = null; // only that walk hangs (it waits on the old promise until aborted)
    await launchSync();
    await w.advance(15 * MIN);
    expect(completed()).toEqual({ texts: 1, email: 1 });
    expect(abortedTextsParts()).toBe(1);
    expect(T.walks.map((x) => `${x.by}:${x.cancelled ? "aborted" : "done"}`)).toEqual(["background:aborted", "person:done"]);
  });

  it("tick mid-run in its EMAIL stage → texts 1 (the tick's completed walk is reused) / email 1 + the aborted part", async () => {
    M.hold = new Promise<void>(() => undefined); // the tick's email check is still running when the sync arrives
    await w.start(15);
    M.hold = null; // only that precache hangs
    expect(completed()).toEqual({ texts: 1, email: 1 }); // the tick's texts walk is done; its email walk started
    const { email, texts } = await launchSync();
    expect(texts).toEqual({ success: true, ...WALK_SUMMARY }); // reused: the walk had completed before the abort
    expect(email.success).toBe(true);
    expect(M.fetches.map((f) => f.by)).toEqual(["background", "person"]); // the background one was aborted
    expect(T.walks.map((x) => x.by)).toEqual(["background"]);
    // The aborted tick skipped its link after a completed walk: the full link is owed to the next tick (C-LINK-4).
    expect(w.scheduler.owedUsers()).toEqual([A]);
    await w.advance(15 * MIN);
    expect(w.linkFull).toHaveBeenCalled();
    expect(w.scheduler.owedUsers()).toEqual([]);
    expect(completed()).toEqual({ texts: 1, email: 2 });
  });

  it("tick done within the age window → 1 / 1 (B): the legs return the walk's summary, nothing fetched", async () => {
    await w.start(1);
    expect(completed()).toEqual({ texts: 1, email: 1 });
    await w.advance(MIN);
    const { email, texts } = await launchSync();
    expect(completed()).toEqual({ texts: 1, email: 1 });
    expect(texts).toEqual({ success: true, ...WALK_SUMMARY });
    expect(email).toEqual({ success: true, emailsFetched: 4, emailsStored: 2 });
    expect(mockPersonImport).not.toHaveBeenCalled();
  });

  it("tick done but older than the window → 2 / 2 (B declines)", async () => {
    await w.start(1);
    await w.advance(6 * MIN);
    await launchSync();
    expect(completed()).toEqual({ texts: 2, email: 2 });
  });

  it("timing set Off after a walk → 2 / 2", async () => {
    await w.start(1);
    await w.setCheckMinutes(0);
    await launchSync();
    expect(completed()).toEqual({ texts: 2, email: 2 });
  });

  it("timing Off from launch → 1 / 1 (no tick; today's single interactive path)", async () => {
    await w.start(0);
    await launchSync();
    await w.advance(120 * MIN);
    expect(completed()).toEqual({ texts: 1, email: 1 });
    expect(w.textsFull()).toEqual([]);
  });

  it("both in the same second, the person's lease first → 1 / 1", async () => {
    await w.startNoTick(15);
    const sync = launchSync(); // same instant as the scheduled tick
    await sync;
    await w.advance(15 * MIN);
    expect(completed()).toEqual({ texts: 1, email: 1 });
  });

  it("both in the same second, the tick first → 1 / 1 (the tick is aborted before it stores anything)", async () => {
    T.hold = new Promise<void>(() => undefined);
    await w.startNoTick(15);
    await jest.advanceTimersByTimeAsync(0); // the tick takes the lock first
    T.hold = null;
    await launchSync();
    await w.advance(15 * MIN);
    expect(completed()).toEqual({ texts: 1, email: 1 });
  });

  it("dead token at launch → email 2 by design (the reconnect prompt needs a person-started run), texts 1", async () => {
    M.checkResult = { mailboxes: [mailbox({ errorClass: "token_expired", complete: false, stored: 0 })] };
    M.personResult = { providerError: { provider: "microsoft", message: "expired", tokenExpired: true } };
    await w.start(1);
    await w.advance(MIN);
    const { email, texts } = await launchSync();
    expect(completed()).toEqual({ texts: 1, email: 2 });
    expect(email).toMatchObject({ success: false, providerError: { tokenExpired: true } });
    expect(texts).toEqual({ success: true, ...WALK_SUMMARY });
  });

  it("C-LAUNCH-OFF: Keepr Cloud off → today's calls exactly (one import, three arguments; one precache), nothing reused", async () => {
    w.enabled.value = false;
    await w.start(1);
    await launchSync();
    expect(completed()).toEqual({ texts: 1, email: 1 });
    expect(mockPersonImport.mock.calls[0]).toHaveLength(3);
    expect(mockPrecache).toHaveBeenCalledTimes(1);
  });

  it("C-LAUNCH-OFF (after a walk): Keepr Cloud turned off after a completed walk → the walk is not reused", async () => {
    await w.start(1);
    w.enabled.value = false;
    w.scheduler.onBackOffReset(); // re-evaluates the gate: false
    await w.settle();
    expect(w.scheduler.getGate().sRun).toBe(false);
    await launchSync();
    expect(completed()).toEqual({ texts: 2, email: 2 });
  });
});

describe("M8: reuse only a COMPLETED walk, for this user, within max(checkMinutes, 5) min, timing not Off", () => {
  it("M8 control: a walk that completed 3 h ago (hidden start) → the auto legs fetch", async () => {
    await w.start(1);
    w.scheduler.stop(); // no tick after the hidden start
    jest.setSystemTime(Date.now() + 3 * 60 * MIN);
    await launchSync();
    expect(completed()).toEqual({ texts: 2, email: 2 });
  });

  it("SF2: the age counts from the moment the walk FINISHED, not from the tick's start (a 3-min walk, window 15 min)", async () => {
    T.hold = new Promise<void>((r) => setTimeout(r, 3 * MIN)); // the tick's walk takes 3 min on the fake clock
    await w.start(15);
    T.hold = null; // only that walk is slow
    await w.advance(3 * MIN); // the walk finishes now
    const finishedAt = Date.now();
    w.scheduler.stop(); // no further tick
    jest.setSystemTime(finishedAt + 15 * MIN); // exactly the window after the FINISH (18 min after the start)
    await launchSync();
    expect(completed().texts).toBe(1); // reused; a record stamped at the tick's start is 18 min old and fetches
  });

  it("SF3: timing set Off makes reuse refuse at once, while the gate still reads S-RUN (the await in evaluate)", async () => {
    await w.start(1); // a completed walk is on record
    w.scheduler.stop();
    const settled = w.scheduler.handOffSettings({ userId: A, bag: { backgroundSync: { checkMinutes: 0, uploadMinutes: 1 } }, source: "write" });
    expect(w.scheduler.runsFor(A)).toBe(true); // the premise: the gate has not caught up yet
    expect(w.scheduler.reusableWalk(A, "texts")).toBeNull();
    expect(w.scheduler.reusableWalk(A, "email")).toBeNull();
    await settled;
  });

  it("SF4: a completed-walk time in the future (the clock moved back) is never reused: both legs fetch", async () => {
    await w.start(1);
    const completedAt = Date.now();
    w.scheduler.stop();
    jest.setSystemTime(completedAt - 1); // 1 ms before the walk finished: age is negative
    expect(w.scheduler.reusableWalk(A, "texts")).toBeNull();
    expect(w.scheduler.reusableWalk(A, "email")).toBeNull();
    jest.setSystemTime(completedAt - MIN);
    await launchSync();
    expect(completed()).toEqual({ texts: 2, email: 2 });
  });

  it.each([
    [1, 5],
    [15, 15],
  ])("age sweep, checkMinutes %i (window %i min, inclusive): just inside and exactly at → reused; just outside → fetched", async (check, windowMin) => {
    const W = windowMin * MIN;
    for (const [offset, reused] of [
      [-1, true],
      [0, true],
      [1, false],
    ] as Array<[number, boolean]>) {
      w.scheduler.stop();
      resetProducers();
      w = world();
      await w.start(check);
      const completedAt = Date.now(); // fake clock: the walk completed at the start instant
      w.scheduler.stop(); // no further tick: only the clock moves
      jest.setSystemTime(completedAt + W + offset);
      await launchSync();
      expect({ offset, ...completed() }).toEqual({ offset, ...(reused ? { texts: 1, email: 1 } : { texts: 2, email: 2 }) });
    }
  });

  it("reuse never waits for, nor aborts, a running check", async () => {
    await w.start(1); // walk completed (on record)
    let signal: AbortSignal | null = null;
    let end!: () => void;
    const held = w.lock.runBackground("fast", (s) => {
      signal = s;
      return new Promise<void>((r) => (end = r));
    });
    const texts = await autoTexts();
    expect(texts).toEqual({ success: true, ...WALK_SUMMARY });
    expect(signal!.aborted).toBe(false);
    end();
    await held;
  });

  it("a walk is reused at most once: a second automatic sync within the window fetches", async () => {
    await w.start(1);
    await launchSync();
    expect(completed()).toEqual({ texts: 1, email: 1 });
    await launchSync();
    expect(completed()).toEqual({ texts: 2, email: 2 });
  });

  it("wrong build — reuse for another user: A's walk is never B's", async () => {
    await w.start(1);
    w.scheduler.stop(); // no walk for B: only A's completed walk is on record
    w.session.userId = B;
    await w.scheduler.onSessionChanged({ kind: "saved", userId: B });
    await w.scheduler.handOffSettings({ userId: B, bag: { backgroundSync: { checkMinutes: 1, uploadMinutes: 1 } }, source: "cloud" });
    expect(w.scheduler.runsFor(B)).toBe(true);
    expect(w.scheduler.reusableWalk(B, "texts")).toBeNull();
    expect(w.scheduler.reusableWalk(A, "texts")).toBeNull();
  });

  it("wrong build — reuse of a FAILED walk: the launch sync imports", async () => {
    w.scheduler.stop();
    w = world({
      backgroundImport: async (plan, o) => {
        if (!o.fast) {
          T.walks.push({ by: "background", cancelled: true, seed: undefined, mode: plan.mode });
          return okImport({ success: false, error: "Failed to open chat.db" });
        }
        return textsProducer("background", plan, o);
      },
    });
    await w.start(1);
    const { texts } = await launchSync();
    expect(mockPersonImport).toHaveBeenCalledTimes(1);
    expect(texts.success).toBe(true);
  });

  it("wrong build — reuse of a CANCELLED walk: a completed walk followed by a cancelled one is not reused", async () => {
    await w.start(1); // walk 1 completes
    T.hold = new Promise<void>(() => undefined);
    await w.scheduler.wake(); // a full walk again
    await w.settle();
    T.hold = null;
    w.scheduler.stop(); // aborts it: cancelled
    await w.settle();
    expect(T.walks.map((x) => x.cancelled)).toEqual([false, true]);
    await launchSync();
    expect(mockPersonImport).toHaveBeenCalledTimes(1);
  });

  it("wrong build — origin on a click: a person's Sync (no origin) within the window still fetches", async () => {
    await w.start(1);
    await emailClick();
    await textsClick();
    expect(completed()).toEqual({ texts: 2, email: 2 });
  });

  it("a Force re-import never reuses, even with origin auto", async () => {
    await w.start(1);
    await textsHandler({}, A, true, "auto");
    expect(mockPersonImport).toHaveBeenCalledTimes(1);
  });

  it("C-LAUNCH-CAP: a capped walk's summary reaches the leg exactly as the person's own run would", async () => {
    const capped = { wasCapped: true, totalAvailable: 100, coveredCount: 40 };
    w.scheduler.stop();
    w = world({
      backgroundImport: async (plan, o) => {
        const r = await textsProducer("background", plan, o);
        return o.fast ? r : { ...r, ...capped };
      },
    });
    await w.start(1);
    const reused = await autoTexts();
    T.personResult = capped;
    const own = await textsClick();
    const pick = (r: TextsReply) => ({ wasCapped: r.wasCapped, totalAvailable: r.totalAvailable, coveredCount: r.coveredCount, messagesImported: r.messagesImported });
    expect(pick(reused)).toEqual({ wasCapped: true, totalAvailable: 100, coveredCount: 40, messagesImported: 3 });
    expect(pick(reused)).toEqual(pick(own));
  });

  it("C-LAUNCH-TOKEN: a walk that skipped a mailbox in back-off is not reused (the person's run would fetch it)", async () => {
    // Walks 1 and 2 fail on the mailbox (network): back-off 5, then 10 min. Walk 3 skips it (`skipAccounts`).
    M.checkResult = { mailboxes: [mailbox({ errorClass: "network", complete: false, stored: 0 })] };
    await w.start(15);
    await w.advance(6 * MIN);
    await w.scheduler.wake();
    await w.settle();
    M.checkResult = { mailboxes: [mailbox({ attempted: false, skippedReason: "skip_account", complete: false, stored: 0 })] };
    await w.advance(6 * MIN);
    await w.scheduler.wake();
    await w.settle();
    const email = await autoEmail();
    expect(M.fetches.map((f) => f.by)).toEqual(["background", "background", "background", "person"]);
    expect(email).toMatchObject({ success: true });
  });
});
