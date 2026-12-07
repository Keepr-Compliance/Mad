/**
 * @jest-environment node
 *
 * BACKLOG-4274 contract C3: the import lock (C-LOCK-2 lock half, MF6 leases).
 */
import { ImportLock, LEASE_EXPIRED_LOG, LEASE_MAX_MS, INTERACTIVE_WAIT_MS } from "../importLock";

function deferred<T = void>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function makeLock() {
  const warns: string[] = [];
  const lock = new ImportLock({
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    log: { warn: (m) => warns.push(m) },
  });
  return { lock, warns };
}

describe("ImportLock (BACKLOG-4274 C3)", () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  it("C-LOCK-2: tick, wake and 'Check now' fired together run the background work once; the others are refused, not queued", async () => {
    const { lock } = makeLock();
    const gate = deferred();
    let calls = 0;
    const work = async () => {
      calls++;
      await gate.promise;
      return "x";
    };
    const a = lock.runBackground("fast", work);
    const b = lock.runBackground("full", work);
    const c = lock.runBackground("fast", work);
    expect(await b).toEqual({ ran: false, reason: "background_busy" });
    expect(await c).toEqual({ ran: false, reason: "background_busy" });
    gate.resolve();
    expect(await a).toEqual({ ran: true, value: "x" });
    expect(calls).toBe(1);
    expect(lock.isBusy()).toBe(false);
    expect(await lock.runBackground("fast", async () => 2)).toEqual({ ran: true, value: 2 });
  });

  it("a throwing background run releases the lock", async () => {
    const { lock } = makeLock();
    await expect(lock.runBackground("fast", async () => Promise.reject(new Error("boom")))).rejects.toThrow("boom");
    expect(lock.isBusy()).toBe(false);
  });

  it("a held lease refuses a background run (interactive_held)", async () => {
    const { lock } = makeLock();
    const r = await lock.beforeInteractive();
    expect(r.result).toBe("ok");
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: false, reason: "interactive_held" });
    if (r.result === "ok") r.lease.release();
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: true, value: 1 });
  });

  it("MF6(a): leases are counted — two leases, release one → still interactive_held; release both → runs", async () => {
    const { lock } = makeLock();
    const r1 = await lock.beforeInteractive();
    const r2 = await lock.beforeInteractive();
    expect(r1.result).toBe("ok");
    expect(r2.result).toBe("ok");
    if (r1.result === "ok") r1.lease.release();
    if (r1.result === "ok") r1.lease.release(); // a second release of the same lease changes nothing
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: false, reason: "interactive_held" });
    if (r2.result === "ok") r2.lease.release();
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: true, value: 1 });
  });

  it("MF6(b): a lease never released expires after 10 minutes and logs one line (no values)", async () => {
    const { lock, warns } = makeLock();
    const r = await lock.beforeInteractive();
    expect(r.result).toBe("ok");
    await jest.advanceTimersByTimeAsync(LEASE_MAX_MS - 1);
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: false, reason: "interactive_held" });
    await jest.advanceTimersByTimeAsync(1);
    expect(warns).toEqual([LEASE_EXPIRED_LOG]);
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: true, value: 1 });
    // releasing an expired lease does not under-count: a fresh lease still holds the lock
    const r2 = await lock.beforeInteractive();
    if (r.result === "ok") r.lease.release();
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: false, reason: "interactive_held" });
    if (r2.result === "ok") r2.lease.release();
  });

  it("a released lease does not expire later (no log line)", async () => {
    const { lock, warns } = makeLock();
    const r = await lock.beforeInteractive();
    if (r.result === "ok") r.lease.release();
    await jest.advanceTimersByTimeAsync(LEASE_MAX_MS * 2);
    expect(warns).toEqual([]);
  });

  it("a click during a background FULL run aborts its signal; the click gets its lease once the run ends", async () => {
    const { lock } = makeLock();
    let seen: AbortSignal | null = null;
    const ended = deferred();
    const run = lock.runBackground("full", async (signal) => {
      seen = signal;
      await ended.promise;
      return signal.aborted;
    });
    const click = lock.beforeInteractive();
    expect(seen!.aborted).toBe(true);
    ended.resolve();
    expect(await run).toEqual({ ran: true, value: true });
    const r = await click;
    expect(r.result).toBe("ok");
    if (r.result === "ok") r.lease.release();
  });

  it("Q4: a click during a background EMAIL run aborts its signal; the click gets its lease once the run ends", async () => {
    const { lock } = makeLock();
    let seen: AbortSignal | null = null;
    const run = lock.runBackground("email", (signal) => {
      seen = signal;
      // The fake email step ends only when it is told to stop.
      return new Promise<boolean>((resolve) => signal.addEventListener("abort", () => resolve(true), { once: true }));
    });
    const click = lock.beforeInteractive();
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS);
    const r = await click;
    expect(seen!.aborted).toBe(true);
    expect(r.result).toBe("ok");
    expect(await run).toEqual({ ran: true, value: true });
    if (r.result === "ok") r.lease.release();
  });

  it("BACKLOG-4274 P3 O2: a click during a FAST run aborts it too, and gets its lease once the run ends", async () => {
    const { lock } = makeLock();
    let seen: AbortSignal | null = null;
    const ended = deferred();
    void lock.runBackground("fast", async (signal) => {
      seen = signal;
      await ended.promise;
    });
    const click = lock.beforeInteractive();
    expect(seen!.aborted).toBe(true);
    ended.resolve();
    const r = await click;
    expect(r.result).toBe("ok");
    if (r.result === "ok") r.lease.release();
    expect(lock.isBusy()).toBe(false);
  });

  it("BACKLOG-4274 P3 M2: the wait bound is 65 s", () => {
    expect(INTERACTIVE_WAIT_MS).toBe(65_000);
  });

  it("the click is counted from entry: while it waits, no new background run can start", async () => {
    const { lock } = makeLock();
    const ended = deferred();
    void lock.runBackground("email", async () => {
      await ended.promise;
    });
    const click = lock.beforeInteractive();
    // the click is still waiting for the background run: it already holds the lock against new background runs
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: false, reason: "interactive_held" });
    ended.resolve();
    const r = await click;
    expect(r.result).toBe("ok");
    if (r.result === "ok") r.lease.release();
  });

  it("a background run that never ends: the click gives up after the bound with 'busy' and holds nothing", async () => {
    const { lock } = makeLock();
    void lock.runBackground("email", () => new Promise<void>(() => undefined));
    const click = lock.beforeInteractive();
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS);
    expect(await click).toEqual({ result: "busy" });
    // only the background run is held now
    expect(lock.isBusy()).toBe(true);
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: false, reason: "background_busy" });
  });

  it("M1: a run that ignored its abort is not waited on twice — a click 70 s after the first gets 'busy' in under 1 s", async () => {
    const { lock } = makeLock();
    void lock.runBackground("full", () => new Promise<void>(() => undefined));
    const t0 = Date.now();
    const first = lock.beforeInteractive();
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS);
    expect(await first).toEqual({ result: "busy" });
    expect(Date.now() - t0).toBe(INTERACTIVE_WAIT_MS);
    await jest.advanceTimersByTimeAsync(70_000 - INTERACTIVE_WAIT_MS);
    const t1 = Date.now();
    let settled: unknown = null;
    void lock.beforeInteractive().then((r) => (settled = r));
    await jest.advanceTimersByTimeAsync(0);
    expect(settled).toEqual({ result: "busy" });
    expect(Date.now() - t1).toBeLessThan(1_000);
    // the refused click holds nothing
    expect(await lock.runBackground("fast", async () => 1)).toEqual({ ran: false, reason: "background_busy" });
  });

  it("M1: a second click during the first's wait waits only until the first abort + the bound, not a new full bound", async () => {
    const { lock } = makeLock();
    void lock.runBackground("email", () => new Promise<void>(() => undefined));
    const first = lock.beforeInteractive();
    await jest.advanceTimersByTimeAsync(30_000);
    let second: unknown = null;
    void lock.beforeInteractive().then((r) => (second = r));
    await jest.advanceTimersByTimeAsync(INTERACTIVE_WAIT_MS - 30_000);
    expect(await first).toEqual({ result: "busy" });
    expect(second).toEqual({ result: "busy" });
  });
});
