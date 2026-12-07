/**
 * BACKLOG-4274 P3 (PR-B) — `emails:precache` waits for a background email check.
 *
 * Harness copied from emailSyncHandlers.precache.test.ts (service mocked). The import lock
 * and `interactiveWait` are REAL; the background run is `lock.runBackground("email", ...)`,
 * the call the scheduler makes for the email step.
 */

type IpcHandler = (event: unknown, ...args: unknown[]) => Promise<unknown>;
const handlers = new Map<string, IpcHandler>();

jest.mock("electron", () => ({
  ipcMain: {
    handle: (channel: string, fn: IpcHandler) => {
      handlers.set(channel, fn);
    },
  },
}));

jest.mock("../../utils/wrapHandler", () => ({
  wrapHandler: (fn: IpcHandler) => fn,
}));

const mockPrecacheEmails = jest.fn();
const mockRequestPrecacheCancellation = jest.fn();
jest.mock("../../services/emailSyncService", () => ({
  __esModule: true,
  default: {
    precacheEmails: (...a: unknown[]) => mockPrecacheEmails(...a),
    requestPrecacheCancellation: (...a: unknown[]) => mockRequestPrecacheCancellation(...a),
  },
  EMAIL_FETCH_SAFETY_CAP: 0,
  SENT_ITEMS_SAFETY_CAP: 0,
}));

const mockCanExecute = jest.fn();
jest.mock("../../utils/rateLimit", () => ({
  rateLimiters: { precache: { canExecute: (...a: unknown[]) => mockCanExecute(...a) } },
}));

jest.mock("../../services/logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn() },
}));

jest.mock("@sentry/electron/main", () => ({ captureException: jest.fn() }));

jest.mock("../../services/transactionService", () => ({ __esModule: true, default: {} }));
jest.mock("../../services/db/contactDbService", () => ({ getEmailsByContactId: jest.fn() }));
jest.mock("../../services/transactionSyncTrigger", () => ({
  triggerBatchTransactionSyncInBackground: jest.fn(),
}));
jest.mock("../../utils/emailDateRange", () => ({ computeEmailFetchSinceDate: jest.fn() }));
jest.mock("../../utils/validation", () => ({
  ValidationError: class ValidationError extends Error {},
  validateUserId: (id: string) => id,
  validateTransactionId: (id: string) => id,
  sanitizeObject: (o: unknown) => o,
}));

import { registerEmailSyncHandlers, BUSY_EMAIL_MESSAGE } from "../emailSyncHandlers";
import { ImportLock, INTERACTIVE_WAIT_MS, installImportLock } from "../../services/backgroundSync/importLock";
import { resetInteractiveWaitForTests } from "../../services/backgroundSync/interactiveWait";
import { emitSessionChanged, resetSessionListenersForTests } from "../../services/authEvents";

interface PrecacheReply {
  success: boolean;
  error?: string;
  cancelled?: boolean;
  busyBackground?: boolean;
  alreadyInProgress?: boolean;
  emailsFetched?: number;
}

let lock: ImportLock;

function holdBackground() {
  let end!: () => void;
  const ended = new Promise<void>((r) => (end = r));
  let signal: AbortSignal | null = null;
  const run = lock.runBackground("email", async (s) => {
    signal = s;
    await ended;
  });
  return { end: () => end(), run, signal: () => signal! };
}

const settle = () => jest.advanceTimersByTimeAsync(0);

describe("emails:precache waits for a background email check (BACKLOG-4274 P3)", () => {
  let precache: IpcHandler;
  let cancel: IpcHandler;

  beforeAll(() => {
    registerEmailSyncHandlers();
    precache = handlers.get("emails:precache")!;
    cancel = handlers.get("emails:cancel-precache")!;
  });

  beforeEach(() => {
    jest.useFakeTimers();
    jest.clearAllMocks();
    mockCanExecute.mockReturnValue({ allowed: true });
    mockPrecacheEmails.mockResolvedValue({ fetched: 4, stored: 2 });
    mockRequestPrecacheCancellation.mockReturnValue(false);
    resetInteractiveWaitForTests();
    resetSessionListenersForTests();
    lock = new ImportLock({
      setTimeout: (fn, ms) => setTimeout(fn, ms),
      clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
      log: { warn: () => undefined },
    });
    installImportLock(lock);
  });

  afterEach(() => {
    installImportLock(null);
    jest.useRealTimers();
  });

  it("C-LOCK-1 (email): a held email run is aborted; the precache starts only after it ended; lock idle after", async () => {
    const bg = holdBackground();
    const click = precache({}, "user-1") as Promise<PrecacheReply>;
    await settle();
    expect(bg.signal().aborted).toBe(true);
    expect(mockPrecacheEmails).not.toHaveBeenCalled();
    bg.end();
    const r = await click;
    expect(r).toEqual({ success: true, emailsFetched: 4, emailsStored: 2 });
    expect(mockPrecacheEmails).toHaveBeenCalledTimes(1);
    expect(lock.isBusy()).toBe(false);
  });

  it("C-LOCK-3: a run that never stops → typed busy at 65 s with S2; never alreadyInProgress; nothing fetched", async () => {
    holdBackground();
    const click = precache({}, "user-1") as Promise<PrecacheReply>;
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS);
    const r = await click;
    expect(r).toEqual({ success: false, busyBackground: true, error: BUSY_EMAIL_MESSAGE });
    expect(BUSY_EMAIL_MESSAGE).toBe("[P3-S2 busy-email]");
    expect(mockPrecacheEmails).not.toHaveBeenCalled();
  });

  it("C-CANCEL-2 + M10: Cancel during the wait → cancelled reply, precache never called, cancel reports success, late lease released", async () => {
    const bg = holdBackground();
    const click = precache({}, "user-1") as Promise<PrecacheReply>;
    await settle();
    const cancelReply = (await cancel({})) as { success: boolean };
    expect(cancelReply.success).toBe(true);
    const r = await click;
    expect(r.cancelled).toBe(true);
    expect(r.success).toBe(false);
    bg.end();
    await bg.run;
    await settle();
    expect(mockPrecacheEmails).not.toHaveBeenCalled();
    expect(lock.isBusy()).toBe(false);
  });

  it("Cancel with no waiter and no run is unchanged: success false", async () => {
    expect(await cancel({})).toEqual({ success: false });
  });

  it("should-fix 5: a sign-out during the wait cancels the click", async () => {
    const bg = holdBackground();
    const click = precache({}, "user-1") as Promise<PrecacheReply>;
    await settle();
    emitSessionChanged({ kind: "cleared", userId: null });
    expect((await click).cancelled).toBe(true);
    bg.end();
    await bg.run;
    await settle();
    expect(mockPrecacheEmails).not.toHaveBeenCalled();
    expect(lock.isBusy()).toBe(false);
  });

  it("wrong build: a rate-limited click aborts nothing (the wait comes after the rate limit)", async () => {
    const bg = holdBackground();
    mockCanExecute.mockReturnValue({ allowed: false, remainingMs: 10_000 });
    const r = (await precache({}, "user-1")) as PrecacheReply & { rateLimited?: boolean };
    expect(r.rateLimited).toBe(true);
    expect(bg.signal().aborted).toBe(false);
    bg.end();
  });

  it("C-WIN-1 / C-OFF-P3: no background run held (Windows, or Keepr Cloud off) → precache at once, the same reply as before, no wait", async () => {
    const r = await precache({}, "user-1");
    expect(r).toEqual({ success: true, emailsFetched: 4, emailsStored: 2 });
    expect(mockPrecacheEmails).toHaveBeenCalledTimes(1);
    expect(lock.isBusy()).toBe(false);
    expect(jest.getTimerCount()).toBe(0);
  });

  it("a precache that throws still releases the lease", async () => {
    mockPrecacheEmails.mockRejectedValueOnce(new Error("boom"));
    await expect(precache({}, "user-1")).rejects.toThrow("boom");
    expect(lock.isBusy()).toBe(false);
  });
});
