/**
 * @jest-environment node
 *
 * BACKLOG-4274 P3 — `waitForBackground`, the one wait every interactive caller uses.
 *
 * Real `ImportLock` (installed the way cloudSyncHandlers installs it), real session-event
 * registry. The "background run" is `lock.runBackground(kind, fn)` with a held promise, the
 * same call the scheduler makes (backgroundSyncScheduler.ts runs each tick through it).
 */
import { ImportLock, INTERACTIVE_WAIT_MS, installImportLock, LEASE_MAX_MS } from "../importLock";
import {
  cancelInteractiveWaiters,
  interactiveWaiterCount,
  resetInteractiveWaitForTests,
  waitForBackground,
} from "../interactiveWait";
import { emitSessionChanged, resetSessionListenersForTests } from "../../authEvents";
import * as authEvents from "../../authEvents";

const USER = "user-p3-wait";

function deferred<T = void>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

function makeLock(): ImportLock {
  const lock = new ImportLock({
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    log: { warn: () => undefined },
  });
  installImportLock(lock);
  return lock;
}

/** A background run of `kind` that ends when `end` is called (never, if it is not). */
function holdBackground(lock: ImportLock, kind: "fast" | "full" | "email") {
  const end = deferred();
  let signal: AbortSignal | null = null;
  const run = lock.runBackground(kind, async (s) => {
    signal = s;
    await end.promise;
  });
  return { end: () => end.resolve(), run, signal: () => signal! };
}

beforeEach(() => {
  jest.useFakeTimers();
  resetInteractiveWaitForTests();
  resetSessionListenersForTests();
});
afterEach(() => {
  installImportLock(null);
  jest.useRealTimers();
});

describe("waitForBackground (BACKLOG-4274 P3)", () => {
  it("no lock installed: ok at once with a lease that does nothing (today's behaviour)", async () => {
    installImportLock(null);
    const r = await waitForBackground("texts", USER);
    expect(r.result).toBe("ok");
    if (r.result === "ok") r.lease.release();
    expect(jest.getTimerCount()).toBe(0);
  });

  it("C-OFF-P3 / C-WIN-1 (lock half): nothing held → ok at once, no abort, no wait timer; released → lock idle", async () => {
    const lock = makeLock();
    const r = await waitForBackground("email", USER);
    expect(r.result).toBe("ok");
    // the only timer is the lease's 10-minute expiry (importLock MF6), never a wait timer
    expect(jest.getTimerCount()).toBe(1);
    if (r.result === "ok") r.lease.release();
    expect(lock.isBusy()).toBe(false);
    expect(jest.getTimerCount()).toBe(0);
  });

  it("C-LOCK-1 (wait half): a held full run is aborted; the click gets its lease when the run ends", async () => {
    const lock = makeLock();
    const bg = holdBackground(lock, "full");
    const click = waitForBackground("texts", USER);
    expect(bg.signal().aborted).toBe(true);
    bg.end();
    await bg.run;
    const r = await click;
    expect(r.result).toBe("ok");
    if (r.result === "ok") r.lease.release();
    expect(lock.isBusy()).toBe(false);
  });

  it("M4: a run that never stops → texts lane 'timeout' at 65 s (caller goes to the service)", async () => {
    const lock = makeLock();
    holdBackground(lock, "full");
    let r: unknown = null;
    void waitForBackground("texts", USER).then((x) => (r = x));
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS - 1);
    expect(r).toBeNull();
    await jest.advanceTimersByTimeAsync(1);
    expect(r).toEqual({ result: "timeout" });
  });

  // PR-B review MF1: the email lane times out like texts; the caller goes to the precache, which
  // decides from its own run flag (the held run may be a texts stage with email idle).
  for (const kind of ["email", "full"] as const) {
    it(`M4 / MF1: a ${kind} run that never stops → email lane 'timeout' at 65 s (caller goes to the precache)`, async () => {
      const lock = makeLock();
      holdBackground(lock, kind);
      let r: unknown = null;
      void waitForBackground("email", USER).then((x) => (r = x));
      await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS - 1);
      expect(r).toBeNull();
      await jest.advanceTimersByTimeAsync(1);
      expect(r).toEqual({ result: "timeout" });
    });
  }

  // PR-B review SF2: each wait subscribes to session changes for its own life only.
  it("SF2: every settled wait (ok, timeout, cancelled) removes its session listener", async () => {
    const unsubscribed = jest.fn();
    const real = authEvents.onSessionChanged;
    const spy = jest.spyOn(authEvents, "onSessionChanged").mockImplementation((listener) => {
      const off = real(listener);
      return () => {
        unsubscribed();
        off();
      };
    });
    try {
      const lock = makeLock();
      // ok
      const r1 = await waitForBackground("texts", USER);
      if (r1.result === "ok") r1.lease.release();
      // cancelled
      const bg = holdBackground(lock, "full");
      const c = waitForBackground("texts", USER);
      cancelInteractiveWaiters("texts");
      await c;
      // timeout
      const t = waitForBackground("email", USER);
      await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS);
      expect(await t).toEqual({ result: "timeout" });
      bg.end();
      await bg.run;
      expect(spy).toHaveBeenCalledTimes(3);
      expect(unsubscribed).toHaveBeenCalledTimes(3);
    } finally {
      spy.mockRestore();
    }
  });

  it("C-CANCEL + M10: a cancelled waiter returns 'cancelled' and releases the lease that arrives later (isBusy false)", async () => {
    const lock = makeLock();
    const bg = holdBackground(lock, "full");
    const click = waitForBackground("texts", USER);
    expect(interactiveWaiterCount("texts")).toBe(1);
    expect(cancelInteractiveWaiters("texts")).toBe(1);
    expect(await click).toEqual({ result: "cancelled" });
    expect(interactiveWaiterCount()).toBe(0);
    bg.end();
    await bg.run;
    await jest.advanceTimersByTimeAsync(0);
    expect(lock.isBusy()).toBe(false);
    // and a background run can start again at once (not 10 minutes later)
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: true, value: 1 });
  });

  it("C-CANCEL: the other lane's cancel does not flip this waiter", async () => {
    const lock = makeLock();
    const bg = holdBackground(lock, "email");
    const click = waitForBackground("email", USER);
    expect(cancelInteractiveWaiters("texts")).toBe(0);
    bg.end();
    const r = await click;
    expect(r.result).toBe("ok");
    if (r.result === "ok") r.lease.release();
  });

  it("should-fix 5: a sign-out during the wait cancels it; the late lease is released", async () => {
    const lock = makeLock();
    const bg = holdBackground(lock, "full");
    const click = waitForBackground("texts", USER);
    emitSessionChanged({ kind: "cleared", userId: null });
    expect(await click).toEqual({ result: "cancelled" });
    bg.end();
    await bg.run;
    await jest.advanceTimersByTimeAsync(0);
    expect(lock.isBusy()).toBe(false);
  });

  it("should-fix 5: another user signing in during the wait cancels it", async () => {
    const lock = makeLock();
    holdBackground(lock, "full");
    const click = waitForBackground("texts", USER);
    emitSessionChanged({ kind: "saved", userId: "someone-else" });
    expect(await click).toEqual({ result: "cancelled" });
  });

  it("should-fix 5: a 'saved' event for the SAME user (token refresh, preferences-copy write) does not cancel the wait", async () => {
    const lock = makeLock();
    const bg = holdBackground(lock, "full");
    const click = waitForBackground("texts", USER);
    emitSessionChanged({ kind: "saved", userId: USER });
    bg.end();
    const r = await click;
    expect(r.result).toBe("ok");
    if (r.result === "ok") r.lease.release();
  });

  it("a cancel that lands after the lock answered but before the caller resumed still cancels, and releases the lease", async () => {
    const lock = makeLock();
    const bg = holdBackground(lock, "full");
    const click = waitForBackground("texts", USER);
    bg.end();
    // The lock's answer is queued; the cancel arrives in the same turn, before the waiter resumes.
    cancelInteractiveWaiters("texts");
    expect(await click).toEqual({ result: "cancelled" });
    await jest.advanceTimersByTimeAsync(0);
    expect(lock.isBusy()).toBe(false);
  });

  it("a cancel queued between the lock's answer and the waiter resuming still cancels it and releases the lease (the `flipped` check)", async () => {
    // A lock that answers at once. The cancel is queued as a microtask BEFORE the waiter subscribes
    // to the answer, so the race settles with the lock's "ok" first and the cancel lands right after.
    let released = 0;
    const fake = {
      beforeInteractive: () => {
        // A promise reaction, not queueMicrotask (jest's fake timers fake queueMicrotask).
        void Promise.resolve().then(() => cancelInteractiveWaiters("texts"));
        return Promise.resolve({ result: "ok" as const, lease: { release: () => void released++ } });
      },
    };
    installImportLock(fake as unknown as ImportLock);
    expect(await waitForBackground("texts", USER)).toEqual({ result: "cancelled" });
    await jest.advanceTimersByTimeAsync(0);
    expect(released).toBe(1);
  });

  it("wrong build: a second waiter does not jump the first — neither gets a lease before the held run ends, and they resolve in arrival order", async () => {
    const lock = makeLock();
    const bg = holdBackground(lock, "full");
    const order: string[] = [];
    const a = waitForBackground("texts", USER).then((r) => (order.push("a"), r));
    await jest.advanceTimersByTimeAsync(10_000);
    const b = waitForBackground("texts", USER).then((r) => (order.push("b"), r));
    await jest.advanceTimersByTimeAsync(10_000);
    expect(order).toEqual([]);
    bg.end();
    const [ra, rb] = await Promise.all([a, b]);
    expect(order).toEqual(["a", "b"]);
    expect(ra.result).toBe("ok");
    expect(rb.result).toBe("ok");
    if (ra.result === "ok") ra.lease.release();
    if (rb.result === "ok") rb.lease.release();
    expect(lock.isBusy()).toBe(false);
  });

  it("C-LEASE-1: a lease is not renewable — it expires after 10 minutes even while the caller still runs", async () => {
    const lock = makeLock();
    const r = await waitForBackground("texts", USER);
    expect(r.result).toBe("ok");
    await jest.advanceTimersByTimeAsync(LEASE_MAX_MS);
    expect(lock.isBusy()).toBe(false);
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: true, value: 1 });
    if (r.result === "ok") r.lease.release(); // a late release changes nothing
    expect(lock.isBusy()).toBe(false);
  });
});
