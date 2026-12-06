/**
 * @jest-environment node
 *
 * BACKLOG-4274 P4: the background email check.
 *
 * Part 1 drives `createEmailCheck` with fake dependencies. The precache results
 * are shaped from the service's own types (`PrecacheRunResult`,
 * `MailboxRunReport`, emailSyncService.ts) — the fields the check reads are
 * `alreadyInProgress`, `cancelled`, `runFailed`, `mailboxes[].{accountId,
 * attempted, errorClass}` and the ids passed to `onStored`.
 *
 * Part 2 runs the check under the REAL merged scheduler and import lock
 * (`backgroundSyncScheduler.ts`, `importLock.ts`), with fake texts, linker and
 * upload ports, as the scheduler suite does.
 *
 * No mail provider, account or token is touched: the precache is a fake.
 */
import {
  createEmailCheck,
  EMAIL_FLOOR_MS,
  BACKGROUND_DEADLINE_MS,
  FULL_DEADLINE_MS,
  TOKEN_PAUSE_MS,
  type EmailCheckDeps,
  type TokenStamp,
} from "../emailCheck";
import { BackgroundSyncScheduler, FULL_WALK_EVERY_MS } from "../backgroundSyncScheduler";
import { ImportLock } from "../importLock";
import type { EmailCheckResult, TextsCheckResult } from "../ports";
import type { MailboxRunReport, PrecacheRunOptions, PrecacheRunResult } from "../../emailSyncService";
import type { AutoLinkNewMessagesResult } from "../../autoLinkService";

const A = "user-a-4274-email";
const B = "user-b-4274-email";
const OUT = "acct-outlook-a";
const GML = "acct-gmail-a";
const OUT_B = "acct-outlook-b";
const MIN = 60_000;

beforeEach(() => {
  jest.useFakeTimers();
  jest.setSystemTime(new Date("2026-12-01T09:00:00.000Z"));
});
afterEach(() => jest.useRealTimers());

function mailbox(provider: "outlook" | "gmail", accountId: string, errorClass: MailboxRunReport["errorClass"], over: Partial<MailboxRunReport> = {}): MailboxRunReport {
  return {
    provider,
    accountId,
    attempted: true,
    complete: errorClass === null,
    truncated: false,
    carry: { mark: null, gap: null, pendingMark: null },
    stored: 0,
    gapRounds: 0,
    failedRowsHeld: 0,
    errorClass,
    ...over,
  };
}

type Impl = (userId: string, o: PrecacheRunOptions) => Promise<PrecacheRunResult>;

/** Fake dependencies. `lastStart` is per user and set by every precache call, as the service does. */
function fakes() {
  const state = {
    online: true,
    lastStart: new Map<string, number>(),
    months: 3 as number | undefined,
    stamps: new Map<string, TokenStamp | null>([
      [`${A}:microsoft`, { id: OUT, grantedAt: "2026-11-01T00:00:00.000Z" }],
      [`${A}:google`, { id: GML, grantedAt: "2026-11-01T00:00:00.000Z" }],
      [`${B}:microsoft`, { id: OUT_B, grantedAt: "2026-11-01T00:00:00.000Z" }],
    ]),
    impl: (async () => ({ fetched: 0, stored: 0, mailboxes: [] })) as Impl,
    calls: [] as Array<{ userId: string; o: PrecacheRunOptions; at: number }>,
    forgets: [] as Array<string | undefined>,
    warns: [] as string[],
  };
  const deps: EmailCheckDeps = {
    precache: jest.fn(async (userId: string, o: PrecacheRunOptions) => {
      state.calls.push({ userId, o, at: Date.now() });
      state.lastStart.set(userId, Date.now());
      return state.impl(userId, o);
    }),
    lastPrecacheStartedAt: (userId) => state.lastStart.get(userId) ?? null,
    forgetCarry: (userId) => {
      state.forgets.push(userId);
    },
    isOnline: () => state.online,
    readWindowMonths: async () => state.months,
    readTokenStamp: async (userId, provider) => state.stamps.get(`${userId}:${provider}`) ?? null,
    now: () => Date.now(),
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    log: { debug: () => undefined, warn: (m) => state.warns.push(m) },
  };
  return { state, deps, check: createEmailCheck(deps) };
}

const signal = () => new AbortController().signal;
const isTyped = (r: EmailCheckResult) =>
  r.available === true && ["offline", "busy", "cancelled", null].includes(r.skipped) && Array.isArray(r.storedRows.emailIds);

/** Settle the fake clock and microtasks. */
const flush = async () => {
  for (let i = 0; i < 5; i++) await jest.advanceTimersByTimeAsync(0);
};

// ===========================================================================
// PART 1 — the check's own rules
// ===========================================================================
describe("emailCheck — never rejects (C-EMAIL-NEVER, check half)", () => {
  const cases: Array<[string, (s: ReturnType<typeof fakes>) => void]> = [
    ["isOnline throws", (f) => (f.deps.isOnline = () => { throw new Error("x"); })],
    ["lastPrecacheStartedAt throws", (f) => (f.deps.lastPrecacheStartedAt = () => { throw new Error("x"); })],
    ["readWindowMonths rejects", (f) => (f.deps.readWindowMonths = async () => { throw new Error("x"); })],
    ["readTokenStamp rejects", (f) => (f.deps.readTokenStamp = async () => { throw new Error("x"); })],
    ["precache rejects", (f) => (f.state.impl = async () => { throw new Error("x"); })],
    ["precache throws synchronously", (f) => (f.deps.precache = () => { throw new Error("x"); })],
    ["setTimeout throws", (f) => (f.deps.setTimeout = () => { throw new Error("x"); })],
    ["forgetCarry throws (a user change)", (f) => (f.deps.forgetCarry = () => { throw new Error("x"); })],
    ["now throws", (f) => (f.deps.now = () => { throw new Error("x"); })],
  ];
  for (const [name, arrange] of cases) {
    it(`${name} → a typed result, never a rejection`, async () => {
      const f = fakes();
      // A token pause exists and a user change happens, so every dependency is reached.
      f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT_B, "token_expired")] });
      await f.check.run(B, { full: false, signal: signal() });
      jest.advanceTimersByTime(EMAIL_FLOOR_MS + MIN);
      f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [] });
      arrange(f);
      for (const full of [false, true]) {
        const r = await f.check.run(full ? B : A, { full, signal: signal() });
        expect(isTyped(r)).toBe(true);
      }
    });
  }
});

describe("emailCheck — skips decided by the check", () => {
  it("C-EMAIL-OFFLINE (check half): offline → skipped offline, nothing fetched, both modes", async () => {
    const f = fakes();
    f.state.online = false;
    expect((await f.check.run(A, { full: false, signal: signal() })).skipped).toBe("offline");
    expect((await f.check.run(A, { full: true, signal: signal() })).skipped).toBe("offline");
    expect(f.deps.precache).not.toHaveBeenCalled();
  });

  it("isOnline throwing is not read as offline: the run fetches", async () => {
    const f = fakes();
    f.deps.isOnline = () => {
      throw new Error("net unavailable");
    };
    expect((await f.check.run(A, { full: false, signal: signal() })).skipped).toBeNull();
    expect(f.deps.precache).toHaveBeenCalledTimes(1);
  });

  it("an aborted signal before the start → cancelled, nothing fetched", async () => {
    const f = fakes();
    const c = new AbortController();
    c.abort();
    expect((await f.check.run(A, { full: true, signal: c.signal })).skipped).toBe("cancelled");
    expect(f.deps.precache).not.toHaveBeenCalled();
  });

  it("C-EMAIL-FLOOR (check half): within 5 min of ANY precache start, a fast call fetches nothing (skipped null) and a full call is busy", async () => {
    const f = fakes();
    // A manual sync started 2 minutes ago (the service records every start).
    f.state.lastStart.set(A, Date.now() - 2 * MIN);

    const fast = await f.check.run(A, { full: false, signal: signal() });
    const fullCall = await f.check.run(A, { full: true, signal: signal() });

    expect(fast).toMatchObject({ skipped: null, stored: 0 });
    expect(fullCall.skipped).toBe("busy");
    expect(f.deps.precache).not.toHaveBeenCalled();

    jest.advanceTimersByTime(3 * MIN);
    expect((await f.check.run(A, { full: false, signal: signal() })).skipped).toBeNull();
    expect(f.deps.precache).toHaveBeenCalledTimes(1);
  });

  it("a check refused busy by a manual sync does not take that sync's start as its own: a fast call 2 min later fetches nothing", async () => {
    const f = fakes();
    // As the service does: a refused call is not a start (it records only runs it began).
    f.deps.precache = jest.fn(async (userId: string, o: PrecacheRunOptions): Promise<PrecacheRunResult> => {
      f.state.calls.push({ userId, o, at: Date.now() });
      return { fetched: 0, stored: 0, error: "Precache already in progress", alreadyInProgress: true };
    });
    // A manual sync starts after the floor was read, while the check reads its window.
    f.deps.readWindowMonths = async () => {
      f.state.lastStart.set(A, Date.now());
      return 3;
    };
    expect((await f.check.run(A, { full: false, signal: signal() })).skipped).toBe("busy");

    jest.advanceTimersByTime(2 * MIN);
    f.deps.readWindowMonths = async () => 3;
    f.deps.precache = jest.fn(async () => ({ fetched: 0, stored: 0, mailboxes: [] }));
    const r = await f.check.run(A, { full: false, signal: signal() });

    expect(r).toMatchObject({ skipped: null, stored: 0 });
    expect(f.deps.precache).not.toHaveBeenCalled();
  });

  it("C-EMAIL-BUSY (check half): another precache running → busy", async () => {
    const f = fakes();
    f.state.impl = async () => ({ fetched: 0, stored: 0, error: "Precache already in progress", alreadyInProgress: true });
    expect((await f.check.run(A, { full: true, signal: signal() })).skipped).toBe("busy");
  });
});

describe("emailCheck — what it asks the service for", () => {
  it("C-GAP-FULL / C-EMAIL-FULL: a full call is today's normal precache as a scheduled run, 3 gap rounds", async () => {
    const f = fakes();
    await f.check.run(A, { full: true, signal: signal() });
    const o = f.state.calls[0].o;
    expect(o).toMatchObject({ background: false, scheduled: true, recordOutcome: false, maxGapRounds: 3, skipAccounts: [] });
    expect(o.windowMonths).toBeUndefined();
    expect(o.signal).toBeInstanceOf(AbortSignal);
    expect(typeof o.onStored).toBe("function");
  });

  it("C-GAP-BG: a fast call is a background run, 0 gap rounds, the window from the local copy", async () => {
    const f = fakes();
    await f.check.run(A, { full: false, signal: signal() });
    expect(f.state.calls[0].o).toMatchObject({ background: true, scheduled: true, recordOutcome: false, maxGapRounds: 0, windowMonths: 3 });
  });

  it("C-EMAIL-NOSIDE (progress half): no progress callback reaches the service", async () => {
    const f = fakes();
    await f.check.run(A, { full: false, signal: signal() });
    await f.check.run(B, { full: true, signal: signal() });
    expect((f.deps.precache as jest.Mock).mock.calls.every((c) => c.length === 2)).toBe(true);
  });
});

describe("emailCheck — the three abort sources, kept apart", () => {
  /** A provider call that IGNORES the signal: it ends `settleMs` after the run started. */
  const ignoresSignal = (f: ReturnType<typeof fakes>, settleMs: number, ids: string[]) => {
    f.state.impl = (_u, o) =>
      new Promise((res) =>
        setTimeout(() => {
          o.onStored?.(ids);
          res({ fetched: ids.length, stored: ids.length, cancelled: o.signal?.aborted ? true : undefined, mailboxes: [] });
        }, settleMs),
      );
  };

  it("C-EMAIL-DEADLINE (MF5): at 120 s the run is aborted, and the check returns only when the fetch has ended (200 s)", async () => {
    const f = fakes();
    ignoresSignal(f, 200_000, ["e1"]);
    let settledAt = -1;
    const started = Date.now();
    const p = f.check.run(A, { full: false, signal: signal() }).then((r) => {
      settledAt = Date.now() - started;
      return r;
    });
    await jest.advanceTimersByTimeAsync(BACKGROUND_DEADLINE_MS);
    expect((f.deps.precache as jest.Mock).mock.calls[0][1].signal.aborted).toBe(true);
    expect(settledAt).toBe(-1);
    await jest.advanceTimersByTimeAsync(200_000 - BACKGROUND_DEADLINE_MS);
    const r = await p;
    expect(settledAt).toBeGreaterThanOrEqual(200_000);
    // Its own deadline is not a cancel: rows reported exactly, the walk counted.
    expect(r).toMatchObject({ skipped: null, stored: 1, storedRows: { emailIds: ["e1"] } });
  });

  it("the background deadline is 120 s and the full deadline 10 min", async () => {
    const f = fakes();
    const abortedAt: number[] = [];
    f.state.impl = (_u, o) =>
      new Promise((res) => {
        const t0 = Date.now();
        o.signal?.addEventListener("abort", () => {
          abortedAt.push(Date.now() - t0);
          res({ fetched: 0, stored: 0, cancelled: true, mailboxes: [] });
        });
      });
    const p1 = f.check.run(A, { full: false, signal: signal() });
    await jest.advanceTimersByTimeAsync(FULL_DEADLINE_MS);
    await p1;
    const p2 = f.check.run(B, { full: true, signal: signal() });
    await jest.advanceTimersByTimeAsync(FULL_DEADLINE_MS);
    await p2;
    expect(abortedAt).toEqual([BACKGROUND_DEADLINE_MS, FULL_DEADLINE_MS]);
  });

  it("C-EMAIL-CANCEL (check half): the scheduler's signal aborts the run at once → cancelled, with the rows it did store", async () => {
    const f = fakes();
    f.state.impl = (_u, o) =>
      new Promise((res) => {
        o.onStored?.(["e1", "e2"]);
        o.signal?.addEventListener("abort", () => res({ fetched: 2, stored: 2, cancelled: true, mailboxes: [] }));
      });
    const click = new AbortController();
    const p = f.check.run(A, { full: true, signal: click.signal });
    await jest.advanceTimersByTimeAsync(10_000);
    click.abort();
    await flush();
    const r = await p;
    expect(Date.now() - f.state.calls[0].at).toBeLessThan(BACKGROUND_DEADLINE_MS);
    expect(r).toMatchObject({ skipped: "cancelled", stored: 2, storedRows: { messageIds: [], emailIds: ["e1", "e2"] } });
  });

  it("the Settings Cancel button (the service's own controller) → cancelled, with the rows it did store", async () => {
    const f = fakes();
    f.state.impl = async (_u, o) => {
      o.onStored?.(["e9"]);
      return { fetched: 1, stored: 1, cancelled: true, mailboxes: [] };
    };
    expect(await f.check.run(A, { full: true, signal: signal() })).toMatchObject({ skipped: "cancelled", storedRows: { emailIds: ["e9"] } });
  });

  it("C-EMAIL-ROWS: a run whose second mailbox failed still reports every committed id, once", async () => {
    const f = fakes();
    f.state.impl = async (_u, o) => {
      o.onStored?.(["e1", "e2"]);
      o.onStored?.(["e2", "e3"]);
      return { fetched: 3, stored: 3, mailboxes: [mailbox("gmail", GML, null), mailbox("outlook", OUT, "other")] };
    };
    expect(await f.check.run(A, { full: false, signal: signal() })).toMatchObject({ skipped: null, stored: 3, storedRows: { emailIds: ["e1", "e2", "e3"] } });
  });
});

describe("emailCheck — per-mailbox back-off (C-EMAIL-BACKOFF)", () => {
  const nextRun = async (f: ReturnType<typeof fakes>, afterMs: number, user = A) => {
    jest.advanceTimersByTime(afterMs);
    await f.check.run(user, { full: false, signal: signal() });
    return f.state.calls[f.state.calls.length - 1].o.skipAccounts;
  };

  it("a revoked token pauses that mailbox for an hour, the other mailbox keeps running; one success clears it", async () => {
    const f = fakes();
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, "token_expired"), mailbox("gmail", GML, null)] });
    await f.check.run(A, { full: false, signal: signal() });
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("gmail", GML, null)] });

    expect(await nextRun(f, 6 * MIN)).toEqual([OUT]);
    expect(await nextRun(f, 30 * MIN)).toEqual([OUT]);
    // 61 min after the failure: tried again.
    expect(await nextRun(f, TOKEN_PAUSE_MS - 36 * MIN + MIN)).toEqual([]);
    expect(f.check.backoffAccounts(A)).toEqual([]);
  });

  it("a reconnect (the token row's grant changes) ends the pause at once", async () => {
    const f = fakes();
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, "token_expired")] });
    await f.check.run(A, { full: false, signal: signal() });
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [] });
    f.state.stamps.set(`${A}:microsoft`, { id: OUT, grantedAt: "2026-12-01T09:03:00.000Z" });
    expect(await nextRun(f, 6 * MIN)).toEqual([]);
  });

  it("a token-paused mailbox whose token row is then removed (disconnected): the pause is dropped and the next run fetches", async () => {
    const f = fakes();
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, "token_expired"), mailbox("gmail", GML, null)] });
    await f.check.run(A, { full: false, signal: signal() });
    expect(f.check.backoffAccounts(A)).toEqual([OUT]);
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("gmail", GML, null)] });
    f.state.stamps.set(`${A}:microsoft`, null);

    expect(await nextRun(f, 6 * MIN)).toEqual([]);
    expect(f.state.calls).toHaveLength(2);
    expect(f.check.backoffAccounts(A)).toEqual([]);
    expect(f.state.warns).toEqual([]);
  });

  it("API errors back off 5, 10, 20, 40, then 60 min; a success resets the steps", async () => {
    const f = fakes();
    // As the service reports it: a mailbox in skipAccounts is not attempted.
    const fail: Impl = async (_u, o) => ({
      fetched: 0,
      stored: 0,
      mailboxes: [
        o.skipAccounts?.includes(OUT)
          ? mailbox("outlook", OUT, null, { attempted: false, skippedReason: "skip_account", complete: false })
          : mailbox("outlook", OUT, "other"),
      ],
    });
    f.state.impl = fail;
    await f.check.run(A, { full: false, signal: signal() }); // failure 1 → 5 min
    const waits: number[] = [];
    for (let i = 0; i < 5; i++) {
      // Find, minute by minute, when the mailbox is tried again.
      let waited = 0;
      for (;;) {
        if (waited > 200 * MIN) throw new Error("loop bound: the mailbox was never tried again");
        waited += MIN;
        jest.advanceTimersByTime(MIN);
        await f.check.run(A, { full: false, signal: signal() });
        const last = f.state.calls[f.state.calls.length - 1];
        if (Date.now() - last.at === 0 && !last.o.skipAccounts?.includes(OUT)) break;
      }
      waits.push(waited / MIN);
    }
    expect(waits).toEqual([5, 10, 20, 40, 60]);
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, null)] });
    jest.advanceTimersByTime(61 * MIN);
    await f.check.run(A, { full: false, signal: signal() });
    f.state.impl = fail;
    jest.advanceTimersByTime(6 * MIN);
    await f.check.run(A, { full: false, signal: signal() }); // failure 1 again → 5 min, not 60
    expect(await nextRun(f, 6 * MIN)).toEqual([]);
  });

  it("a network failure while this Mac went offline does not grow the back-off", async () => {
    const f = fakes();
    f.state.impl = async () => {
      f.state.online = false;
      return { fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, "network")] };
    };
    await f.check.run(A, { full: false, signal: signal() });
    expect(f.check.backoffAccounts(A)).toEqual([]);
  });

  it("an aborted run (a click, the deadline, the Settings Cancel) does not grow the back-off", async () => {
    const f = fakes();
    f.state.impl = async () => ({ fetched: 0, stored: 0, cancelled: true, mailboxes: [mailbox("outlook", OUT, "other")] });
    await f.check.run(A, { full: false, signal: signal() });
    expect(f.check.backoffAccounts(A)).toEqual([]);
  });

  it("a run that ended at its deadline, even one the service did not report as cancelled, does not grow the back-off", async () => {
    const f = fakes();
    f.state.impl = () =>
      new Promise((res) =>
        setTimeout(() => res({ fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, "other")] }), BACKGROUND_DEADLINE_MS + 10_000),
      );
    const pending = f.check.run(A, { full: false, signal: signal() });
    await jest.advanceTimersByTimeAsync(BACKGROUND_DEADLINE_MS + 20_000);
    expect((await pending).skipped).toBeNull();
    expect(f.check.backoffAccounts(A)).toEqual([]);
  });

  it("a sign-out during the run: the run's failures do not re-create the forgotten user's back-off", async () => {
    const f = fakes();
    f.state.impl = async () => {
      f.check.onSessionChanged({ kind: "cleared", userId: null });
      return { fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, "other")] };
    };
    await f.check.run(A, { full: false, signal: signal() });
    expect(f.check.backoffAccounts(A)).toEqual([]);
  });

  it("a token pause stays while the token row cannot be read", async () => {
    const f = fakes();
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, "token_expired")] });
    await f.check.run(A, { full: false, signal: signal() });
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [] });
    f.deps.readTokenStamp = async () => {
      throw new Error("token store unreadable");
    };
    expect(await nextRun(f, 6 * MIN)).toEqual([OUT]);
  });

  it("C-EMAIL-ISO: one mailbox's failure never blocks or hides the other's rows", async () => {
    const f = fakes();
    f.state.impl = async (_u, o) => {
      o.onStored?.(["g1"]);
      return { fetched: 1, stored: 1, mailboxes: [mailbox("outlook", OUT, "other"), mailbox("gmail", GML, null, { stored: 1 })] };
    };
    const r = await f.check.run(A, { full: false, signal: signal() });
    expect(r).toMatchObject({ skipped: null, storedRows: { emailIds: ["g1"] } });
    expect(f.check.backoffAccounts(A)).toEqual([OUT]);
  });
});

describe("emailCheck — per user (C-EMAIL-USER)", () => {
  it("two people on one Mac: B never receives A's back-off; A's carry and back-off are forgotten when B runs", async () => {
    const f = fakes();
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, "token_expired")] });
    await f.check.run(A, { full: false, signal: signal() });
    expect(f.check.backoffAccounts(A)).toEqual([OUT]);
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [] });

    await f.check.run(B, { full: true, signal: signal() });

    expect(f.state.calls[1]).toMatchObject({ userId: B, o: { skipAccounts: [] } });
    expect(f.state.forgets).toEqual([A]);
    expect(f.check.backoffAccounts(A)).toEqual([]);
    jest.advanceTimersByTime(EMAIL_FLOOR_MS + MIN);
    await f.check.run(A, { full: false, signal: signal() });
    expect(f.state.calls[2]).toMatchObject({ userId: A, o: { skipAccounts: [] } });
  });

  it("sign-out forgets every user's back-off and the service's carry", async () => {
    const f = fakes();
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, "other")] });
    await f.check.run(A, { full: false, signal: signal() });
    expect(f.check.backoffAccounts(A)).toEqual([OUT]);

    f.check.onSessionChanged({ kind: "cleared", userId: null });

    expect(f.state.forgets).toEqual([undefined]);
    expect(f.check.backoffAccounts(A)).toEqual([]);
  });

  it("a session saved for a different user forgets the previous one at once", async () => {
    const f = fakes();
    f.state.impl = async () => ({ fetched: 0, stored: 0, mailboxes: [mailbox("outlook", OUT, "other")] });
    await f.check.run(A, { full: false, signal: signal() });
    f.check.onSessionChanged({ kind: "saved", userId: A });
    expect(f.state.forgets).toEqual([]);
    f.check.onSessionChanged({ kind: "saved", userId: B });
    expect(f.state.forgets).toEqual([A]);
    expect(f.check.backoffAccounts(A)).toEqual([]);
  });
});

// ===========================================================================
// PART 2 — against the REAL scheduler and lock (merged at 20226bfba)
// ===========================================================================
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

async function withScheduler(f: ReturnType<typeof fakes>, textsMs: (full: boolean) => number = () => 0) {
  const logs: string[] = [];
  const lock = new ImportLock({ setTimeout: (fn, ms) => setTimeout(fn, ms), clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout) });
  const email = { run: jest.fn((u: string, o: { full: boolean; signal: AbortSignal }) => f.check.run(u, o)) };
  const linker = {
    scoped: jest.fn(async () => ({
      pairsSelected: 0, pairsProcessed: 0, pairsNotReached: 0, pairsAborted: 0, aborted: false,
      emailsLinked: 0, messagesLinked: 0, alreadyLinked: 0, errors: 0, durationMs: 1,
    })),
    full: jest.fn(async () => fullLinkOk()),
  };
  const scheduler = new BackgroundSyncScheduler({
    platform: "darwin",
    dbReady: () => true,
    projectRef: "test-project.supabase.co",
    currentSession: async () => ({ userId: A }),
    getAuthUserId: () => A,
    readRow: () => ({ enabled: 1, local_confirmed_at: "2026-11-01T00:00:00.000Z" }),
    readSettingsCopy: async () => null,
    texts: {
      run: jest.fn(async (_u: string, o: { full: boolean; signal: AbortSignal }) => {
        const ms = textsMs(o.full);
        if (ms > 0) await new Promise((r) => setTimeout(r, ms));
        return textsResult();
      }),
    },
    email,
    linker,
    upload: { kick: jest.fn(async () => null), setPassIntervalMs: jest.fn() },
    lock,
    isQuitting: () => false,
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    now: () => Date.now(),
    log: { info: (m) => logs.push(m), warn: (m) => logs.push(m) },
  });
  await scheduler.start();
  await scheduler.handOffSettings({ userId: A, bag: { backgroundSync: { checkMinutes: 1, uploadMinutes: 1 } }, source: "cloud" });
  await flush();
  return {
    scheduler,
    email,
    linker,
    logs,
    lock,
    advance: async (ms: number) => {
      await jest.advanceTimersByTimeAsync(ms);
      await flush();
    },
    stop: () => scheduler.stop(),
  };
}

const fullModes = (email: jest.Mock) => email.mock.calls.map((c) => (c[1] as { full: boolean }).full);
const precacheModes = (f: ReturnType<typeof fakes>) => f.state.calls.map((c) => (c.o.background ? "bg" : "full"));

describe("emailCheck × the real scheduler", () => {
  it("C-EMAIL-FULL: first tick runs the full precache; then background every 5 min; full again after 60 min", async () => {
    const f = fakes();
    const h = await withScheduler(f);
    await h.advance(FULL_WALK_EVERY_MS + 30_000);
    const modes = precacheModes(f);
    expect(modes[0]).toBe("full");
    expect(modes.filter((m) => m === "full")).toHaveLength(2);
    expect(modes.filter((m) => m === "bg").length).toBeGreaterThanOrEqual(10);
    const gaps = f.state.calls.slice(1).map((c, i) => c.at - f.state.calls[i].at);
    expect(Math.min(...gaps)).toBeGreaterThanOrEqual(EMAIL_FLOOR_MS);
    h.stop();
  });

  it("C-EMAIL-OFFLINE (scheduler half): offline keeps the full walk due and is asked again every tick; online → one full run", async () => {
    const f = fakes();
    f.state.online = false;
    const h = await withScheduler(f);
    await h.advance(3 * MIN);
    expect(fullModes(h.email.run)).toEqual([true, true, true, true]);
    expect(f.deps.precache).not.toHaveBeenCalled();
    f.state.online = true;
    await h.advance(MIN);
    expect(precacheModes(f)).toEqual(["full"]);
    // The full walk is recorded: the next email call is a background one, on email's 5-minute cadence.
    await h.advance(5 * MIN);
    expect(fullModes(h.email.run).slice(-1)).toEqual([false]);
    expect(precacheModes(f)).toEqual(["full", "bg"]);
    h.stop();
  });

  it("C-EMAIL-NEVER (scheduler half): every dependency failing for 2 h → no rejection reaches the scheduler; full runs stay hourly", async () => {
    const f = fakes();
    f.state.impl = async () => {
      throw new Error("provider down");
    };
    f.deps.readWindowMonths = async () => {
      throw new Error("x");
    };
    f.deps.readTokenStamp = async () => {
      throw new Error("x");
    };
    const h = await withScheduler(f);
    await h.advance(120 * MIN);
    expect(h.logs.filter((l) => l.includes("check step failed"))).toEqual([]);
    expect(precacheModes(f).filter((m) => m === "full").length).toBeLessThanOrEqual(3);
    h.stop();
  });

  it("C-EMAIL-FLOOR5: a manual sync 1 min before the first tick → no fetch until 5 min after it; the full walk waits, then runs once", async () => {
    const f = fakes();
    f.state.lastStart.set(A, Date.now() - MIN);
    const h = await withScheduler(f);
    await h.advance(3 * MIN);
    expect(f.deps.precache).not.toHaveBeenCalled();
    expect(fullModes(h.email.run).every(Boolean)).toBe(true); // busy keeps the full walk due
    await h.advance(2 * MIN);
    expect(precacheModes(f)).toEqual(["full"]);
    expect(f.state.calls[0].at - (Date.now() - 5 * MIN - MIN)).toBeGreaterThanOrEqual(EMAIL_FLOOR_MS);
    h.stop();
  });

  it("C-EMAIL-CANCEL (full-due half): the Settings Cancel during the full run → full still due, stored rows owed a full link, no scoped link", async () => {
    const f = fakes();
    let first = true;
    f.state.impl = async (_u, o) => {
      if (first) {
        first = false;
        o.onStored?.(["e1"]);
        return { fetched: 1, stored: 1, cancelled: true, mailboxes: [] };
      }
      return { fetched: 0, stored: 0, mailboxes: [] };
    };
    const h = await withScheduler(f);
    expect(h.linker.scoped).not.toHaveBeenCalled();
    expect(h.scheduler.owedUsers()).toEqual([A]);
    // The next tick: the email full walk is still due (after the floor), and the owed full link runs.
    await h.advance(MIN);
    expect(fullModes(h.email.run).slice(0, 2)).toEqual([true, true]);
    expect(h.linker.full).toHaveBeenCalled();
    h.stop();
  });

  it("a mailbox that always runs past the deadline: 2 h of ticks → at most 3 full runs, and no full link owed tick after tick", async () => {
    const f = fakes();
    // The provider ignores the signal and ends 30 s after the deadline, every run.
    f.state.impl = (_u, o) =>
      new Promise((res) => {
        o.signal?.addEventListener("abort", () =>
          setTimeout(() => {
            o.onStored?.([`e-${Date.now()}`]);
            res({ fetched: 1, stored: 1, cancelled: true, mailboxes: [] });
          }, 30_000),
        );
      });
    const h = await withScheduler(f);
    await h.advance(120 * MIN);
    const fulls = precacheModes(f).filter((m) => m === "full").length;
    expect(fulls).toBeGreaterThanOrEqual(2);
    expect(fulls).toBeLessThanOrEqual(3);
    expect(h.linker.full.mock.calls.length).toBeLessThanOrEqual(3);
    h.stop();
  });

  // Only a run that returns `skipped: null` is the check's own for the floor: a cancelled run's start
  // still holds the next fast call to 5 minutes after it.
  for (const [name, cancelledWhen] of [
    ["every background run cancelled (the Settings Cancel), full runs complete", (o: PrecacheRunOptions) => o.background === true],
    ["every run cancelled (the Settings Cancel)", () => true],
  ] as const) {
    it(`C-EMAIL-CANCEL-CADENCE: ${name} → over 2 h at most 25 fetches, no two within 5 min`, async () => {
      const f = fakes();
      f.state.impl = async (_u, o) => {
        await new Promise((r) => setTimeout(r, 5_000));
        return { fetched: 0, stored: 0, cancelled: cancelledWhen(o) ? true : undefined, mailboxes: [] };
      };
      const h = await withScheduler(f);
      await h.advance(120 * MIN);
      const starts = f.state.calls.map((c) => c.at);
      const gaps = starts.slice(1).map((t, i) => t - starts[i]);
      expect(starts.length).toBeGreaterThanOrEqual(20);
      expect(starts.length).toBeLessThanOrEqual(25);
      expect(Math.min(...gaps)).toBeGreaterThanOrEqual(EMAIL_FLOOR_MS);
      h.stop();
    });
  }

  // A run ended by the SCHEDULER's signal (here the lock's interactive wait, as a click does: it aborts the held
  // run) is not the check's own either: the next fast call is held to 5 minutes after its start.
  it("C-EMAIL-SCHEDULER-CANCEL-CADENCE: every background run aborted by the scheduler's signal → over 2 h no two fetches within 5 min", async () => {
    const f = fakes();
    let lock: ImportLock | null = null;
    const runSignals: AbortSignal[] = [];
    f.state.impl = (_u, o) =>
      new Promise((res) => {
        if (!o.background) {
          setTimeout(() => res({ fetched: 0, stored: 0, mailboxes: [] }), 5_000);
          return;
        }
        runSignals.push(o.signal as AbortSignal);
        // The service settles 1 s after its signal aborts, reporting the run as cancelled.
        o.signal?.addEventListener("abort", () => setTimeout(() => res({ fetched: 0, stored: 0, cancelled: true, mailboxes: [] }), 1_000), { once: true });
        // A click 5 s into the run: the lock aborts the held run, waits for it, then the click's lease ends.
        setTimeout(() => {
          void lock?.beforeInteractive().then((r) => {
            if (r.result === "ok") r.lease.release();
          });
        }, 5_000);
      });
    const h = await withScheduler(f);
    lock = h.lock;
    await h.advance(120 * MIN);
    const checks = await Promise.all(
      h.email.run.mock.calls.map(async (c, i) => ({
        full: c[1].full,
        schedulerAborted: c[1].signal.aborted,
        skipped: ((await h.email.run.mock.results[i].value) as EmailCheckResult).skipped,
      })),
    );
    const backgroundFetches = f.state.calls.filter((c) => c.o.background).length;
    // Every background fetch was ended by the scheduler's signal and the check returned cancelled for it.
    expect(backgroundFetches).toBeGreaterThan(0);
    expect(runSignals.every((sig) => sig.aborted)).toBe(true);
    const cancelled = checks.filter((x) => x.skipped === "cancelled");
    expect(cancelled.length).toBe(backgroundFetches);
    expect(cancelled.every((x) => !x.full && x.schedulerAborted)).toBe(true);
    const starts = f.state.calls.map((c) => c.at);
    const gaps = starts.slice(1).map((t, i) => t - starts[i]);
    expect(Math.min(...gaps)).toBeGreaterThanOrEqual(EMAIL_FLOOR_MS);
    expect(starts.length).toBeGreaterThanOrEqual(15);
    expect(starts.length).toBeLessThanOrEqual(25);
    h.stop();
  });

  // The scheduler counts email's 5 minutes from TICK START; the next tick is set checkMinutes after the tick ENDS.
  // The first tick here takes 54 s (a 46 s texts full walk + an 8 s full fetch), so with 2 s fast ticks a later
  // tick starts exactly 5:00 after it. The service's last precache start is 46 s after that first tick started,
  // so a floor counted from it would refuse that tick's fetch, and email would wait 10 min.
  it("C-EMAIL-CADENCE: with real durations (a 46 s texts full walk, 2 s fast checks, 8 s fetches) email still runs every 5–6 min, not every 10", async () => {
    const f = fakes();
    f.state.impl = async () => {
      await new Promise((r) => setTimeout(r, 8_000));
      return { fetched: 0, stored: 0, mailboxes: [] };
    };
    const h = await withScheduler(f, (full) => (full ? 46_000 : 2_000));
    await h.advance(FULL_WALK_EVERY_MS - 2 * MIN);
    const starts = f.state.calls.map((c) => c.at);
    const gaps = starts.slice(1).map((t, i) => t - starts[i]);
    expect(starts.length).toBeGreaterThanOrEqual(10);
    expect(Math.max(...gaps)).toBeLessThan(7 * MIN);
    h.stop();
  });
});
