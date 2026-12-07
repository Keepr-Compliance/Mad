/**
 * @jest-environment node
 *
 * BACKLOG-4274 R1 (MF-3, C-R1-PREREAD): an abort that lands while the email
 * check is still reading its settings (before it listens for the abort) is
 * honoured in milliseconds, not at the 120 s background deadline.
 *
 * From the SR review's race probe (zzSrProbeAbortRace-4274). The precache is a
 * fake shaped from the service's own `PrecacheRunResult`; it resolves as soon as
 * the signal it is handed fires, as the real run does once its in-flight call
 * has settled.
 */
import { createEmailCheck, BACKGROUND_DEADLINE_MS, type EmailCheckDeps } from "../emailCheck";
import type { PrecacheRunOptions, PrecacheRunResult } from "../../emailSyncService";

beforeEach(() => {
  jest.useFakeTimers();
  jest.setSystemTime(new Date("2026-12-01T09:00:00.000Z"));
});
afterEach(() => jest.useRealTimers());

function make(holdWindowRead: boolean) {
  let releaseWindow: (v: number | undefined) => void = () => undefined;
  const seen: { abortedAtCall: boolean | null } = { abortedAtCall: null };
  const precache = jest.fn(async (_u: string, o: PrecacheRunOptions): Promise<PrecacheRunResult> => {
    seen.abortedAtCall = o.signal!.aborted;
    await new Promise<void>((resolve) => {
      if (o.signal!.aborted) return resolve();
      o.signal!.addEventListener("abort", () => resolve(), { once: true });
      setTimeout(resolve, 600_000);
    });
    return { fetched: 0, stored: 0, mailboxes: [], cancelled: o.signal!.aborted } as PrecacheRunResult;
  });
  const deps: EmailCheckDeps = {
    precache,
    lastPrecacheStartedAt: () => null,
    forgetCarry: () => undefined,
    isOnline: () => true,
    readWindowMonths: holdWindowRead
      ? () =>
          new Promise((r) => {
            releaseWindow = r;
          })
      : async () => 3,
    readTokenStamp: async () => null,
    now: () => Date.now(),
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    log: { debug: () => undefined, warn: () => undefined },
  };
  return { deps, precache, seen, release: (v: number | undefined) => releaseWindow(v) };
}

async function runUntilSettled(p: Promise<unknown>, settled: () => boolean): Promise<void> {
  for (let i = 0; i < 700 && !settled(); i += 1) await jest.advanceTimersByTimeAsync(1_000);
  await p;
}

describe("BACKLOG-4274 R1 — an abort during the email check's pre-run reads", () => {
  it("C-R1-PREREAD: a click while the window setting is being read ends the run in under 1 s, not at the deadline", async () => {
    const m = make(true);
    const check = createEmailCheck(m.deps);
    const ac = new AbortController();
    const t0 = Date.now();
    let settledAt: number | null = null;
    const p = check.run("u-4274-pre", { full: false, signal: ac.signal }).then((r) => {
      settledAt = Date.now() - t0;
      return r;
    });
    await jest.advanceTimersByTimeAsync(0);
    ac.abort(); // lands while readWindowMonths is pending
    m.release(3);
    await runUntilSettled(p, () => settledAt !== null);
    const r = await p;
    expect(r.skipped).toBe("cancelled");
    // Either the run is never started, or it is handed an already-aborted signal.
    expect(m.precache.mock.calls.length === 0 || m.seen.abortedAtCall === true).toBe(true);
    expect(settledAt).not.toBeNull();
    expect(settledAt as unknown as number).toBeLessThan(1_000);
    expect(settledAt as unknown as number).toBeLessThan(BACKGROUND_DEADLINE_MS);
  });

  it("control: a click during the run itself still ends it at once", async () => {
    const m = make(false);
    const check = createEmailCheck(m.deps);
    const ac = new AbortController();
    const t0 = Date.now();
    let settledAt: number | null = null;
    const p = check.run("u-4274-pre", { full: false, signal: ac.signal }).then((r) => {
      settledAt = Date.now() - t0;
      return r;
    });
    await jest.advanceTimersByTimeAsync(10);
    ac.abort();
    await runUntilSettled(p, () => settledAt !== null);
    const r = await p;
    expect(r.skipped).toBe("cancelled");
    expect(m.precache).toHaveBeenCalledTimes(1);
    expect(settledAt as unknown as number).toBeLessThan(1_000);
  });
});
