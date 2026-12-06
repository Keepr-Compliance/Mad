/**
 * @jest-environment node
 *
 * BACKLOG-4274: BackgroundSyncScheduler with fake ports and jest's fake clock.
 * Controls: C-OFF-1/2 (scheduler half), C-BACKOFF-1, C-ORDER-1, C-PREF-1 (scheduler half), C-LINK-3 (all owed
 * cases), C-LINK-4, MF4 (link inside the lock), C-WAKE-1, the quit skip, the stub check (should-fix 4).
 */
import { BackgroundSyncScheduler, outcomeEffect, uploadIntervalMs, FULL_WALK_EVERY_MS } from "../backgroundSyncScheduler";
import { ImportLock } from "../importLock";
import { UNAVAILABLE_TEXTS_RESULT } from "../textsCheck";
import { emailCheck } from "../emailCheck";
import type {
  EmailCheckResult,
  ObservedOutcome,
  PassOutcomeEvent,
  ScopedLinkResult,
  StoredRows,
  TextsCheckResult,
} from "../ports";
import type { AutoLinkNewMessagesResult } from "../../autoLinkService";

const U = "user-a-4274";
const OTHER = "user-b-4274";
const MIN = 60_000;

const textsResult = (over: Partial<TextsCheckResult> = {}): TextsCheckResult => ({
  available: true,
  skipped: null,
  stored: 0,
  storedRows: { messageIds: [], emailIds: [] },
  ranFullWalk: false,
  cancelled: false,
  batchFilled: false,
  heldEscalation: false,
  ...over,
});
const emailResult = (over: Partial<EmailCheckResult> = {}): EmailCheckResult => ({
  available: true,
  skipped: null,
  stored: 0,
  storedRows: { messageIds: [], emailIds: [] },
  full: false,
  ...over,
});
const scopedOk = (over: Partial<ScopedLinkResult> = {}): ScopedLinkResult => ({
  pairsSelected: 1,
  pairsProcessed: 1,
  pairsNotReached: 0,
  pairsAborted: 0,
  aborted: false,
  emailsLinked: 1,
  messagesLinked: 0,
  alreadyLinked: 0,
  errors: 0,
  durationMs: 1,
  ...over,
});
const fullOk = (over: Partial<AutoLinkNewMessagesResult> = {}): AutoLinkNewMessagesResult => ({
  pairsProcessed: 3,
  totalEmailsLinked: 0,
  totalMessagesLinked: 0,
  totalAlreadyLinked: 0,
  totalErrors: 0,
  durationMs: 1,
  aborted: false,
  pairsNotReached: 0,
  pairsAborted: 0,
  failed: false,
  ...over,
});

interface World {
  platform: string;
  dbReady: boolean;
  session: { userId: string } | null;
  auth: string | null;
  row: { enabled: number; local_confirmed_at: string | null } | null;
  copy: unknown | null | Promise<unknown | null>;
  quitting: boolean;
  /** When set, replaces the session read (a slow read). */
  currentSession?: () => Promise<{ userId: string } | null>;
  /** When true, reading the settings row throws (the database closed under the read). */
  rowThrows?: boolean;
}

function harness(over: Partial<World> = {}) {
  const world: World = {
    platform: "darwin",
    dbReady: true,
    session: { userId: U },
    auth: U,
    row: { enabled: 1, local_confirmed_at: "2026-11-01T00:00:00.000Z" },
    copy: null,
    quitting: false,
    ...over,
  };
  const order: string[] = [];
  const logs: string[] = [];
  const intervals: number[] = [];
  let setTimeouts = 0;
  const lock = new ImportLock({ setTimeout: (fn, ms) => setTimeout(fn, ms), clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout) });
  const texts = { run: jest.fn(async (_u: string, o: { full: boolean; signal: AbortSignal }) => {
    order.push(o.full ? "texts:full" : "texts:fast");
    return textsResult();
  }) };
  const email = { run: jest.fn(async () => {
    order.push("email");
    return emailResult();
  }) };
  const linker = {
    scoped: jest.fn(async (_u: string, _rows: StoredRows, _s: AbortSignal) => {
      order.push("link:scoped");
      return scopedOk();
    }),
    full: jest.fn(async (_u: string, _s: AbortSignal) => {
      order.push("link:full");
      return fullOk();
    }),
  };
  const upload = {
    kick: jest.fn(async () => {
      order.push(`kick:${lock.isBusy() ? "inside-lock" : "after-lock"}`);
      return null;
    }),
    setPassIntervalMs: jest.fn((ms: number) => {
      intervals.push(ms);
    }),
  };
  const scheduler = new BackgroundSyncScheduler({
    platform: world.platform,
    dbReady: () => world.dbReady,
    projectRef: "test-project.supabase.co",
    currentSession: () => (world.currentSession ? world.currentSession() : Promise.resolve(world.session)),
    getAuthUserId: () => world.auth,
    readRow: () => {
      if (world.rowThrows) throw new Error("database closed");
      return world.row;
    },
    readSettingsCopy: async () => world.copy,
    texts,
    email,
    linker,
    upload,
    lock,
    isQuitting: () => world.quitting,
    setTimeout: (fn, ms) => {
      setTimeouts++;
      return setTimeout(fn, ms);
    },
    clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
    now: () => Date.now(),
    log: {
      info: (m) => logs.push(m),
      warn: (m) => logs.push(m),
    },
  });
  const settle = async () => {
    for (let i = 0; i < 5; i++) await jest.advanceTimersByTimeAsync(0);
  };
  const onSettings = async (checkMinutes: number, uploadMinutes = 1, userId = U) => {
    await scheduler.handOffSettings({ userId, bag: { backgroundSync: { checkMinutes, uploadMinutes } }, source: "cloud" });
    await settle();
  };
  const outcome = async (o: ObservedOutcome | "thrown") => {
    scheduler.onPassOutcome(o === "thrown" ? { kind: "thrown" } : { kind: "summary", outcome: o });
    await settle();
  };
  return {
    world,
    scheduler,
    lock,
    texts,
    email,
    linker,
    upload,
    order,
    logs,
    intervals,
    setTimeouts: () => setTimeouts,
    settle,
    onSettings,
    outcome,
    advance: async (ms: number) => {
      await jest.advanceTimersByTimeAsync(ms);
      await settle();
    },
    portCalls: () => texts.run.mock.calls.length + email.run.mock.calls.length + linker.scoped.mock.calls.length + linker.full.mock.calls.length,
  };
}

/** Starts a Keepr-Cloud-on, check-every-minute scheduler and lets its first (full) tick finish. */
async function running(over: Partial<World> = {}, checkMinutes = 1, uploadMinutes = 1) {
  const h = harness(over);
  await h.scheduler.start();
  await h.onSettings(checkMinutes, uploadMinutes);
  await h.settle();
  return h;
}

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

describe("BackgroundSyncScheduler (BACKLOG-4274)", () => {
  describe("C-OFF-1 (scheduler half): Keepr Cloud off for the signed-in user → nothing at all", () => {
    it.each<[string, Partial<World>]>([
      ["another user on, session user's row absent", { row: null }],
      ["session user turned off, online deletion owed (enabled 0)", { row: { enabled: 0, local_confirmed_at: null } }],
      ["enabled 1 but not confirmed here", { row: { enabled: 1, local_confirmed_at: null } }],
      ["Windows", { platform: "win32" }],
      ["signed out", { session: null, auth: null }],
    ])("%s: 2 h, resume, session change, settings and refusals → 0 scheduler timeouts, 0 port calls, 0 [BackgroundSync] lines, interval only ever 60 000", async (_n, over) => {
      const h = harness(over);
      await h.scheduler.start();
      await h.onSettings(1, 5);
      await h.scheduler.onSessionChanged();
      await h.onSettings(1, 5);
      await h.outcome("other_computer");
      await h.outcome("paused");
      await h.outcome("thrown");
      await h.scheduler.wake();
      await h.advance(2 * 60 * MIN);
      expect(h.setTimeouts()).toBe(0);
      expect(h.portCalls()).toBe(0);
      expect(h.logs.filter((l) => l.startsWith("[BackgroundSync]"))).toEqual([]);
      expect(new Set(h.intervals)).toEqual(new Set([60_000]));
      expect(h.scheduler.getGate().sOn).toBe(false);
      // C-WAKE-1: the wake still kicked the upload, exactly once
      expect(h.upload.kick).toHaveBeenCalledTimes(1);
    });
  });

  describe("should-fix 4: P1's real stubs, Keepr Cloud on, 2 h → ticks run, 0 linker calls, 0 check-driven kicks", () => {
    it("the stubs store nothing, so nothing links and nothing kicks", async () => {
      const h = harness();
      // BACKLOG-4274 P2: the texts check is no longer a stub (its controls are in textsCheck-4274.test.ts and
      // textsCheckScheduler-4274.test.ts); its production wiring reads the preferences and the session file, which
      // a unit test must not. The texts port returns the stub's value, so this test still pins "nothing stored →
      // nothing links or kicks".
      const t = jest.fn(async () => UNAVAILABLE_TEXTS_RESULT);
      const em = jest.spyOn(emailCheck, "run");
      (h.texts.run as jest.Mock).mockImplementation(t);
      (h.email.run as jest.Mock).mockImplementation((u: string, o: { full: boolean; signal: AbortSignal }) => emailCheck.run(u, o));
      await h.scheduler.start();
      await h.onSettings(1);
      await h.advance(2 * 60 * MIN);
      expect(t.mock.calls.length).toBeGreaterThanOrEqual(120);
      expect(em.mock.calls.length).toBeGreaterThanOrEqual(24);
      expect(h.linker.scoped).not.toHaveBeenCalled();
      expect(h.linker.full).not.toHaveBeenCalled();
      expect(h.upload.kick).not.toHaveBeenCalled();
      em.mockRestore();
    });
  });

  describe("cadence", () => {
    it("first tick at once as a full walk; then every checkMinutes, never two at once; full walk again after 60 min", async () => {
      const h = await running({}, 5);
      expect(h.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true]);
      await h.advance(5 * MIN);
      expect(h.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true, false]);
      await h.advance(FULL_WALK_EVERY_MS);
      const fulls = h.texts.run.mock.calls.map((c) => c[1].full);
      expect(fulls.filter(Boolean)).toHaveLength(2);
      expect(fulls).toHaveLength(14);
    });

    it("email runs on its own cadence: every 5 min at a 1-min check", async () => {
      const h = await running({}, 1);
      await h.advance(10 * MIN);
      expect(h.texts.run).toHaveBeenCalledTimes(11);
      expect(h.email.run).toHaveBeenCalledTimes(3);
    });

    it("check Off → no tick; turned back on → ticks", async () => {
      const h = await running({}, 0);
      await h.advance(30 * MIN);
      expect(h.texts.run).not.toHaveBeenCalled();
      expect(h.scheduler.getGate().reason).toBe("check_off");
      await h.onSettings(15);
      expect(h.texts.run).toHaveBeenCalledTimes(1);
    });

    it("quit skip (should-fix 3): once isQuitting() is true no check starts", async () => {
      const h = await running();
      const n = h.texts.run.mock.calls.length;
      h.world.quitting = true;
      await h.advance(10 * MIN);
      expect(h.texts.run.mock.calls.length).toBe(n);
    });

    it("stop() (will-quit): no further ticks, and a run in flight is told to stop", async () => {
      const h = await running();
      let seen: AbortSignal | null = null;
      h.texts.run.mockImplementationOnce(async (_u, o) => {
        seen = o.signal;
        await new Promise((r) => setTimeout(r, 30_000));
        return textsResult({ stored: 2, storedRows: { messageIds: ["m1", "m2"], emailIds: [] } });
      });
      await h.advance(MIN);
      expect(seen).not.toBeNull();
      h.scheduler.stop();
      expect(seen!.aborted).toBe(true);
      await h.advance(60 * MIN);
      expect(h.texts.run).toHaveBeenCalledTimes(2);
      expect(h.linker.scoped).not.toHaveBeenCalled();
      expect(h.upload.kick).not.toHaveBeenCalled();
    });
  });

  describe("C-ORDER-1: import → link → upload, and an email-only check still links", () => {
    it("0 texts / 2 emails stored → scoped link with the email ids, inside the lock; the kick after the lock", async () => {
      const h = harness();
      h.email.run.mockImplementationOnce(async () => {
        h.order.push("email");
        return emailResult({ stored: 2, storedRows: { messageIds: [], emailIds: ["e1", "e2"] } });
      });
      let busyDuringLink: boolean | null = null;
      h.linker.scoped.mockImplementationOnce(async () => {
        busyDuringLink = h.lock.isBusy();
        h.order.push("link:scoped");
        return scopedOk();
      });
      await h.scheduler.start();
      await h.onSettings(1);
      expect(h.linker.scoped).toHaveBeenCalledTimes(1);
      expect(h.linker.scoped.mock.calls[0][1]).toEqual({ messageIds: [], emailIds: ["e1", "e2"] });
      expect(busyDuringLink).toBe(true);
      expect(h.order).toEqual(["texts:full", "email", "link:scoped", "kick:after-lock"]);
    });

    it("texts and emails both stored → one scoped link with both id lists", async () => {
      const h = harness();
      h.texts.run.mockResolvedValueOnce(textsResult({ stored: 1, storedRows: { messageIds: ["m1"], emailIds: [] } }));
      h.email.run.mockResolvedValueOnce(emailResult({ stored: 1, storedRows: { messageIds: [], emailIds: ["e1"] } }));
      await h.scheduler.start();
      await h.onSettings(1);
      expect(h.linker.scoped.mock.calls[0][1]).toEqual({ messageIds: ["m1"], emailIds: ["e1"] });
      expect(h.upload.kick).toHaveBeenCalledTimes(1);
    });

    it("nothing stored and nothing linked → no link, no kick", async () => {
      const h = await running();
      await h.advance(10 * MIN);
      expect(h.linker.scoped).not.toHaveBeenCalled();
      expect(h.upload.kick).not.toHaveBeenCalled();
    });
  });

  describe("T-FILL: a filled page or a held row asks for a full walk on the next tick", () => {
    it.each<["batchFilled" | "heldEscalation"]>([["batchFilled"], ["heldEscalation"]])(
      "a fast tick returning %s → the next tick is a full walk, then fast again",
      async (flag) => {
        // The first walk COMPLETED (ranFullWalk, as the real check reports it); after a failed walk the move-up
        // waits 60 min (S2, textsCheckScheduler-4274).
        const h = harness();
        h.texts.run.mockResolvedValueOnce(textsResult({ ranFullWalk: true }));
        await h.scheduler.start();
        await h.onSettings(1);
        h.texts.run.mockResolvedValueOnce(textsResult({ [flag]: true }));
        await h.advance(MIN);
        await h.advance(MIN);
        await h.advance(MIN);
        expect(h.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true, false, true, false]);
      },
    );

    it.each<["batchFilled" | "heldEscalation"]>([["batchFilled"], ["heldEscalation"]])(
      "a FULL tick returning %s does not ask for another full walk: the next tick is fast",
      async (flag) => {
        const h = harness();
        h.texts.run.mockResolvedValueOnce(textsResult({ [flag]: true, ranFullWalk: true }));
        await h.scheduler.start();
        await h.onSettings(1);
        await h.advance(MIN);
        await h.advance(MIN);
        expect(h.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true, false, false]);
      },
    );

    it.each<[string, Partial<TextsCheckResult>]>([
      ["batchFilled + cancelled", { batchFilled: true, cancelled: true }],
      ["heldEscalation + cancelled", { heldEscalation: true, cancelled: true }],
      ["batchFilled + busy", { batchFilled: true, skipped: "busy" }],
    ])("a fast tick returning %s (stored 0) does not ask for a full walk: the next tick is fast", async (_n, result) => {
      const h = harness();
      h.texts.run.mockResolvedValueOnce(textsResult({ ranFullWalk: true }));
      await h.scheduler.start();
      await h.onSettings(1);
      h.texts.run.mockResolvedValueOnce(textsResult({ stored: 0, ...result }));
      await h.advance(MIN);
      await h.advance(MIN);
      expect(h.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true, false, false]);
    });
  });

  describe("T-CANCEL: a full walk that did not complete stays due", () => {
    it.each<[string, Partial<TextsCheckResult>]>([
      ["cancelled", { cancelled: true }],
      ["skipped busy", { skipped: "busy" }],
    ])("a full tick returning %s → the next tick is a full walk again; once it completes, fast", async (_n, result) => {
      const h = harness();
      h.texts.run.mockResolvedValueOnce(textsResult(result));
      await h.scheduler.start();
      await h.onSettings(1);
      await h.advance(MIN);
      await h.advance(MIN);
      expect(h.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true, true, false]);
    });
  });

  describe("2a: a texts check that throws on a full tick counts as a failed walk", () => {
    it("texts.run always rejects, 2 h at a 1-min check → 2 or 3 full walks (one per hour), the fast ticks keep running", async () => {
      const h = harness();
      h.texts.run.mockImplementation(async () => {
        throw new Error("texts check failed");
      });
      await h.scheduler.start();
      await h.onSettings(1);
      await h.advance(120 * MIN);
      const fulls = h.texts.run.mock.calls.filter((c) => c[1].full).length;
      expect(fulls).toBeGreaterThanOrEqual(2);
      expect(fulls).toBeLessThanOrEqual(3);
      expect(h.texts.run.mock.calls.length).toBeGreaterThanOrEqual(120);
    });

    it("a throw on a fast tick changes nothing: the next tick is fast", async () => {
      const h = await running();
      h.texts.run.mockRejectedValueOnce(new Error("texts check failed"));
      await h.advance(MIN);
      await h.advance(MIN);
      expect(h.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true, false, false]);
    });
  });

  describe("2b: email has its own 'full due'; a busy texts check keeps only the texts walk due", () => {
    const emailFulls = (h: ReturnType<typeof harness>) =>
      (h.email.run.mock.calls as unknown as Array<[string, { full: boolean }]>).filter((c) => c[1].full).length;

    it("texts busy for 10 ticks → texts.run full 10 times; email.run full exactly once, and on its own 5-min cadence", async () => {
      const h = harness();
      for (let i = 0; i < 10; i++) h.texts.run.mockResolvedValueOnce(textsResult({ skipped: "busy" }));
      await h.scheduler.start();
      await h.onSettings(1);
      for (let i = 0; i < 9; i++) await h.advance(MIN);
      expect(h.texts.run.mock.calls.map((c) => c[1].full)).toEqual(Array(10).fill(true));
      expect(emailFulls(h)).toBe(1);
      expect(h.email.run).toHaveBeenCalledTimes(2);
    });

    it("hourly: 61 min at a 1-min check → email.run full twice (start and +60 min)", async () => {
      const h = await running();
      await h.advance(61 * MIN);
      expect(emailFulls(h)).toBe(2);
    });

    it("wake makes the email check due and full at once, off its 5-min cadence", async () => {
      const h = await running();
      await h.advance(3 * MIN);
      const before = h.email.run.mock.calls.length;
      await h.scheduler.wake();
      await h.settle();
      expect(h.email.run.mock.calls.length).toBe(before + 1);
      expect((h.email.run.mock.calls.at(-1) as unknown as [string, { full: boolean }])[1].full).toBe(true);
    });

    it.each<[EmailCheckResult["skipped"]]>([["offline"], ["busy"], ["cancelled"]])(
      "an email full run that returns skipped %s stays due: the next tick runs email full again",
      async (skipped) => {
        const h = harness();
        h.email.run.mockResolvedValueOnce(emailResult({ skipped }));
        await h.scheduler.start();
        await h.onSettings(1);
        await h.advance(MIN);
        expect((h.email.run.mock.calls as unknown as Array<[string, { full: boolean }]>).map((c) => c[1].full)).toEqual([true, true]);
      },
    );

    it("email.run always rejects, 2 h at a 1-min check → 2 or 3 email full runs (one per hour)", async () => {
      const h = harness();
      h.email.run.mockImplementation(async () => {
        throw new Error("email check failed");
      });
      await h.scheduler.start();
      await h.onSettings(1);
      await h.advance(120 * MIN);
      expect(emailFulls(h)).toBeGreaterThanOrEqual(2);
      expect(emailFulls(h)).toBeLessThanOrEqual(3);
    });

    it("a click aborts a full tick during texts → email is not run that tick, and its full walk stays due", async () => {
      const h = harness();
      let clicked = false;
      h.texts.run.mockImplementationOnce(async (_u: string, o: { full: boolean; signal: AbortSignal }) => {
        // Not awaited: the click waits for this held run, so awaiting it here would deadlock.
        void h.lock.beforeInteractive().then((r) => {
          if (r.result === "ok") r.lease.release();
        });
        clicked = o.signal.aborted;
        return textsResult({ cancelled: true });
      });
      await h.scheduler.start();
      await h.onSettings(1);
      expect(clicked).toBe(true);
      expect(h.email.run).not.toHaveBeenCalled();
      await h.advance(MIN);
      expect((h.email.run.mock.calls[0] as unknown as [string, { full: boolean }])[1].full).toBe(true);
    });
  });

  describe("MS-2: an email check that returns offline or busy stays due (non-full tick)", () => {
    it.each<[EmailCheckResult["skipped"]]>([["offline"], ["busy"]])(
      "email completes at t0; the non-full email run at t0+5 returns %s → email.run again at t0+6, not full",
      async (skipped) => {
        const h = await running();
        expect(h.email.run).toHaveBeenCalledTimes(1);
        h.email.run.mockResolvedValueOnce(emailResult({ skipped }));
        await h.advance(5 * MIN);
        const calls = () => h.email.run.mock.calls as unknown as Array<[string, { full: boolean }]>;
        expect(calls().map((c) => c[1].full)).toEqual([true, false]);
        await h.advance(MIN);
        expect(calls().map((c) => c[1].full)).toEqual([true, false, false]);
      },
    );
  });

  describe("MS-3: an email check that reports cancelled (scheduler signal not aborted) owes a full link", () => {
    it("email cancelled with 2 stored ids → no scoped link this tick, the user is owed, the next tick runs linker.full", async () => {
      const h = harness();
      let signalAborted: boolean | null = null;
      h.email.run.mockImplementationOnce((async (_u: string, o: { full: boolean; signal: AbortSignal }) => {
        signalAborted = o.signal.aborted;
        return emailResult({ skipped: "cancelled", stored: 2, storedRows: { messageIds: [], emailIds: ["e1", "e2"] } });
      }) as unknown as () => Promise<EmailCheckResult>);
      await h.scheduler.start();
      await h.onSettings(1);
      expect(signalAborted).toBe(false);
      expect(h.linker.scoped).not.toHaveBeenCalled();
      expect(h.linker.full).not.toHaveBeenCalled();
      expect(h.scheduler.owedUsers()).toEqual([U]);
      await h.advance(MIN);
      expect(h.linker.full).toHaveBeenCalledTimes(1);
      expect(h.linker.scoped).not.toHaveBeenCalled();
    });
  });

  describe("Q4: the lock kind — 'full' for any full walk or owed link, 'email' for a non-full email step, else 'fast'", () => {
    it("ticks t0..t6: full (both full), full (email full only), fast ×4, email (non-full email due)", async () => {
      const h = harness();
      const kinds: string[] = [];
      const real = h.lock.runBackground.bind(h.lock);
      jest.spyOn(h.lock, "runBackground").mockImplementation((kind, fn) => {
        kinds.push(kind);
        return real(kind, fn);
      });
      h.email.run.mockResolvedValueOnce(emailResult({ skipped: "offline" }));
      await h.scheduler.start();
      await h.onSettings(1);
      for (let i = 0; i < 6; i++) await h.advance(MIN);
      expect(h.texts.run.mock.calls.map((c) => c[1].full)).toEqual([true, false, false, false, false, false, false]);
      expect((h.email.run.mock.calls as unknown as Array<[string, { full: boolean }]>).map((c) => c[1].full)).toEqual([true, true, false]);
      expect(kinds).toEqual(["full", "full", "fast", "fast", "fast", "fast", "email"]);
    });
  });

  describe("change 4: a full walk is due when the last one was another user's", () => {
    const callsFor = (m: jest.Mock, userId: string) =>
      (m.mock.calls as unknown as Array<[string, { full: boolean }]>).filter((c) => c[0] === userId).map((c) => c[1].full);

    it("A's walk completes; B signs in → B's first tick, at the regular interval, runs texts and email as full walks", async () => {
      const h = await running();
      await h.advance(2 * MIN);
      expect(callsFor(h.texts.run, U)).toEqual([true, false, false]);
      h.world.session = { userId: OTHER };
      h.world.auth = OTHER;
      await h.scheduler.onSessionChanged({ kind: "saved", userId: OTHER });
      await h.onSettings(1, 1, OTHER);
      expect(callsFor(h.texts.run, OTHER)).toEqual([]);
      await h.advance(MIN);
      expect(callsFor(h.texts.run, OTHER)).toEqual([true]);
      expect(callsFor(h.email.run, OTHER)).toEqual([true]);
      await h.advance(MIN);
      expect(callsFor(h.texts.run, OTHER)).toEqual([true, false]);
    });

    it.each<[string, (h: ReturnType<typeof harness>) => Promise<void>]>([
      ["A signs out and back in", async (h) => {
        h.world.session = null;
        h.world.auth = null;
        await h.scheduler.onSessionChanged({ kind: "cleared", userId: null });
        h.world.session = { userId: U };
        h.world.auth = U;
        await h.scheduler.onSessionChanged({ kind: "saved", userId: U });
      }],
      ["the session lookup returns null for the same user (database not ready), then A again", async (h) => {
        h.world.dbReady = false;
        await h.scheduler.onSessionChanged({ kind: "saved", userId: U });
        expect(h.scheduler.getGate().sRun).toBe(false);
        h.world.dbReady = true;
        await h.scheduler.onSessionChanged({ kind: "saved", userId: U });
      }],
    ])("%s → no extra walk: the next ticks are fast", async (_n, interrupt) => {
      const h = await running();
      await h.advance(2 * MIN);
      await interrupt(h);
      await h.onSettings(1);
      await h.advance(MIN);
      await h.advance(MIN);
      expect(callsFor(h.texts.run, U)).toEqual([true, false, false, false, false]);
    });
  });

  describe("C-LINK-4: the full link after a completed full walk is unconditional", () => {
    it("ranFullWalk, stored 0 → linker.full once, never the scoped link", async () => {
      const h = harness();
      h.texts.run.mockResolvedValueOnce(textsResult({ ranFullWalk: true, stored: 0 }));
      await h.scheduler.start();
      await h.onSettings(1);
      expect(h.linker.full).toHaveBeenCalledTimes(1);
      expect(h.linker.scoped).not.toHaveBeenCalled();
      await h.advance(5 * MIN);
      expect(h.linker.full).toHaveBeenCalledTimes(1);
    });

    it("a cancelled full walk runs no link (a click is not held) and owes a full link (case d)", async () => {
      const h = harness();
      h.texts.run.mockResolvedValueOnce(textsResult({ ranFullWalk: true, cancelled: true, stored: 2, storedRows: { messageIds: ["m1", "m2"], emailIds: [] } }));
      await h.scheduler.start();
      await h.onSettings(1);
      expect(h.linker.full).not.toHaveBeenCalled();
      expect(h.linker.scoped).not.toHaveBeenCalled();
      expect(h.scheduler.owedUsers()).toEqual([U]);
      await h.advance(MIN);
      expect(h.linker.full).toHaveBeenCalledTimes(1);
      expect(h.scheduler.owedUsers()).toEqual([]);
    });
  });

  describe("C-LINK-3 and 'full link owed' (MF4, R2-4 cases a–e)", () => {
    async function owedThenFull(setup: (h: ReturnType<typeof harness>) => void) {
      const h = harness();
      h.texts.run.mockImplementation(async (_u, o) => textsResult({ stored: 1, storedRows: { messageIds: [`m-${o.full}`], emailIds: [] } }));
      setup(h);
      await h.scheduler.start();
      await h.onSettings(1);
      return h;
    }

    it("(a) the scoped link rejects → the next tick calls linker.full once, and only once", async () => {
      const h = await owedThenFull((h) => h.linker.scoped.mockRejectedValueOnce(new Error("selection failed")));
      expect(h.linker.full).not.toHaveBeenCalled();
      expect(h.scheduler.owedUsers()).toEqual([U]);
      await h.advance(MIN);
      expect(h.linker.full).toHaveBeenCalledTimes(1);
      await h.advance(MIN);
      expect(h.linker.full).toHaveBeenCalledTimes(1);
    });

    it("(c) the scoped link stopped between pairs (pairsNotReached) → owed → next tick full", async () => {
      const h = await owedThenFull((h) => h.linker.scoped.mockResolvedValueOnce(scopedOk({ aborted: true, pairsNotReached: 2 })));
      await h.advance(MIN);
      expect(h.linker.full).toHaveBeenCalledTimes(1);
    });

    it("(e) a scoped pair whose run threw (pairsAborted) → owed → next tick full", async () => {
      const h = await owedThenFull((h) => h.linker.scoped.mockResolvedValueOnce(scopedOk({ pairsAborted: 1 })));
      await h.advance(MIN);
      expect(h.linker.full).toHaveBeenCalledTimes(1);
    });

    it("(b) the gate goes false mid-tick (sign-out): no link, no kick, owed; same user back → full link", async () => {
      const h = harness();
      h.texts.run.mockImplementationOnce(async () => {
        h.world.session = null;
        h.world.auth = null;
        await h.scheduler.onSessionChanged();
        return textsResult({ stored: 3, storedRows: { messageIds: ["m1", "m2", "m3"], emailIds: [] } });
      });
      await h.scheduler.start();
      await h.onSettings(1);
      expect(h.linker.scoped).not.toHaveBeenCalled();
      expect(h.linker.full).not.toHaveBeenCalled();
      expect(h.upload.kick).not.toHaveBeenCalled();
      expect(h.scheduler.owedUsers()).toEqual([U]);
      h.world.session = { userId: U };
      h.world.auth = U;
      await h.scheduler.onSessionChanged();
      await h.onSettings(1);
      await h.advance(MIN);
      expect(h.linker.full).toHaveBeenCalledTimes(1);
    });

    it("owed is kept by a full link that did not run to its end (aborted, even with 0 errors); cleared by one that did", async () => {
      const h = await owedThenFull((h) => {
        h.linker.scoped.mockRejectedValueOnce(new Error("x"));
        h.linker.full.mockResolvedValueOnce(fullOk({ totalErrors: 0, aborted: true, pairsNotReached: 2 }));
        h.linker.full.mockResolvedValueOnce(fullOk({ totalErrors: 0, aborted: true, pairsNotReached: 1 }));
        h.linker.full.mockResolvedValueOnce(fullOk({ pairsAborted: 1 }));
      });
      await h.advance(MIN);
      expect(h.scheduler.owedUsers()).toEqual([U]);
      await h.advance(MIN);
      expect(h.scheduler.owedUsers()).toEqual([U]);
      await h.advance(MIN);
      expect(h.scheduler.owedUsers()).toEqual([]);
      expect(h.linker.full).toHaveBeenCalledTimes(3);
    });

    describe("S1: a full link that ran to its end with failures is retried by the next full walk, not every tick", () => {
      /** Every full-walk tick reports a completed walk; the full link always returns `result`. */
      async function fullLinkAlways(result: Partial<AutoLinkNewMessagesResult>) {
        const h = harness();
        h.texts.run.mockImplementation(async (_u, o) => textsResult({ ranFullWalk: o.full }));
        h.linker.full.mockImplementation(async () => fullOk(result));
        await h.scheduler.start();
        await h.onSettings(1);
        await h.advance(120 * MIN);
        return h;
      }

      it("(i) a pair that threw on every run: 2 h at a 1-min check → at most 3 full links, owed not set, one count-only warning per link", async () => {
        const h = await fullLinkAlways({ pairsAborted: 1 });
        const calls = h.linker.full.mock.calls.length;
        expect(calls).toBeGreaterThanOrEqual(1);
        expect(calls).toBeLessThanOrEqual(3);
        expect(h.scheduler.owedUsers()).toEqual([]);
        expect(h.logs.filter((l) => l === "[BackgroundSync] full link incomplete")).toHaveLength(calls);
      });

      it("(ii) the same with failed: true", async () => {
        const h = await fullLinkAlways({ failed: true });
        const calls = h.linker.full.mock.calls.length;
        expect(calls).toBeGreaterThanOrEqual(1);
        expect(calls).toBeLessThanOrEqual(3);
        expect(h.scheduler.owedUsers()).toEqual([]);
      });

      it("(iii) an aborted owed full link stays owed: the next tick calls linker.full again", async () => {
        const h = await owedThenFull((h) => {
          h.linker.scoped.mockRejectedValueOnce(new Error("x"));
          h.linker.full.mockResolvedValueOnce(fullOk({ aborted: true, pairsNotReached: 4 }));
        });
        await h.advance(MIN);
        expect(h.linker.full).toHaveBeenCalledTimes(1);
        expect(h.scheduler.owedUsers()).toEqual([U]);
        await h.advance(MIN);
        expect(h.linker.full).toHaveBeenCalledTimes(2);
        expect(h.scheduler.owedUsers()).toEqual([]);
      });

      it("change 3: an owed full link that throws is handled as failed: owed cleared, one count-only warning, not retried next tick", async () => {
        const h = await owedThenFull((h) => {
          h.linker.scoped.mockRejectedValueOnce(new Error("x"));
          h.linker.full.mockRejectedValueOnce(new Error("y"));
        });
        expect(h.scheduler.owedUsers()).toEqual([U]);
        await h.advance(MIN);
        expect(h.linker.full).toHaveBeenCalledTimes(1);
        expect(h.scheduler.owedUsers()).toEqual([]);
        expect(h.logs.filter((l) => l === "[BackgroundSync] full link incomplete")).toHaveLength(1);
        await h.advance(MIN);
        expect(h.linker.full).toHaveBeenCalledTimes(1);
      });

      it("change 3: the full link always throws, nothing owed beforehand, 2 h at a 1-min check → 2 or 3 full links (one per full walk), owed empty, one warning per link", async () => {
        const h = harness();
        h.texts.run.mockImplementation(async (_u, o) => textsResult({ ranFullWalk: o.full }));
        h.linker.full.mockImplementation(async () => {
          throw new Error("full link failed");
        });
        await h.scheduler.start();
        await h.onSettings(1);
        await h.advance(120 * MIN);
        const calls = h.linker.full.mock.calls.length;
        expect(calls).toBeGreaterThanOrEqual(2);
        expect(calls).toBeLessThanOrEqual(3);
        expect(h.scheduler.owedUsers()).toEqual([]);
        expect(h.logs.filter((l) => l === "[BackgroundSync] full link incomplete")).toHaveLength(calls);
      });
    });

    it("owed is per user: user B's tick does not run a full link owed to user A", async () => {
      const h = await owedThenFull((h) => h.linker.scoped.mockRejectedValueOnce(new Error("x")));
      h.world.session = { userId: OTHER };
      h.world.auth = OTHER;
      await h.scheduler.onSessionChanged();
      await h.onSettings(1, 1, OTHER);
      await h.advance(MIN);
      expect(h.linker.full).not.toHaveBeenCalled();
      expect(h.scheduler.owedUsers()).toEqual([U]);
    });
  });

  describe("MF4: the link runs inside the held run and a click stops it between pairs", () => {
    it("a click during the full link aborts the link's signal; the click gets its lease after the link returns", async () => {
      const h = harness();
      h.texts.run.mockResolvedValueOnce(textsResult({ ranFullWalk: true }));
      let linkSignal: AbortSignal | null = null;
      let finishLink: () => void = () => undefined;
      h.linker.full.mockImplementationOnce(async (_u, signal) => {
        linkSignal = signal;
        await new Promise<void>((r) => {
          finishLink = r;
        });
        return fullOk({ aborted: signal.aborted, pairsNotReached: signal.aborted ? 5 : 0 });
      });
      await h.scheduler.start();
      await h.onSettings(1);
      expect(linkSignal).not.toBeNull();
      expect(h.lock.isBusy()).toBe(true);
      const click = h.lock.beforeInteractive();
      expect(linkSignal!.aborted).toBe(true);
      finishLink();
      const r = await click;
      expect(r.result).toBe("ok");
      expect(h.scheduler.owedUsers()).toEqual([U]);
      if (r.result === "ok") r.lease.release();
    });
  });

  describe("MF4: an owed full link on a regular tick is abortable too", () => {
    it("owed → the next (non-full-walk) tick holds the lock as 'full'; a click aborts the full link's signal", async () => {
      const h = harness();
      h.texts.run.mockImplementation(async () => textsResult({ stored: 1, storedRows: { messageIds: ["m1"], emailIds: [] } }));
      h.linker.scoped.mockRejectedValueOnce(new Error("selection failed"));
      await h.scheduler.start();
      await h.onSettings(1);
      expect(h.scheduler.owedUsers()).toEqual([U]);
      let linkSignal: AbortSignal | null = null;
      let finishLink: () => void = () => undefined;
      h.linker.full.mockImplementationOnce(async (_u, signal) => {
        linkSignal = signal;
        await new Promise<void>((r) => {
          finishLink = r;
        });
        return fullOk({ aborted: signal.aborted, pairsNotReached: signal.aborted ? 3 : 0 });
      });
      await h.advance(MIN);
      expect(h.texts.run.mock.calls.at(-1)![1].full).toBe(false);
      expect(linkSignal).not.toBeNull();
      const click = h.lock.beforeInteractive();
      expect(linkSignal!.aborted).toBe(true);
      finishLink();
      const r = await click;
      expect(r.result).toBe("ok");
      if (r.result === "ok") r.lease.release();
      expect(h.scheduler.owedUsers()).toEqual([U]);
    });
  });

  describe("session events", () => {
    it("a save for the SAME user (token refresh, preferences copy write) keeps the settings and the back-off", async () => {
      const h = await running({}, 1, 5);
      await h.outcome("other_computer");
      await h.scheduler.onSessionChanged({ kind: "saved", userId: U });
      await h.settle();
      expect(h.scheduler.getGate().reason).toBe("paused_refused");
      expect(h.intervals.at(-1)).toBe(600_000);
    });

    it("a superseded evaluation is dropped: an older session read that resolves last does not overwrite the newer gate", async () => {
      const h = await running();
      expect(h.scheduler.getGate().sRun).toBe(true);
      // Evaluation A reads the session slowly and will answer "signed out"; evaluation B reads at once and answers U.
      let answerA!: (v: { userId: string } | null) => void;
      h.world.currentSession = () => new Promise((resolve) => (answerA = resolve));
      const a = h.scheduler.onSessionChanged({ kind: "saved", userId: U });
      h.world.currentSession = undefined;
      const b = await h.scheduler.onSessionChanged({ kind: "saved", userId: U });
      expect(b.sRun).toBe(true);
      answerA(null);
      const aGate = await a;
      expect(aGate.sRun).toBe(true);
      expect(h.scheduler.getGate().sRun).toBe(true);
      expect(h.scheduler.getGate().reason).not.toBe("signed_out");
    });

    it("S6: the settings row cannot be read (the database closed) → the evaluation resolves to a false gate, never rejects", async () => {
      const h = await running();
      expect(h.scheduler.getGate().sRun).toBe(true);
      h.world.rowThrows = true;
      await expect(h.scheduler.onSessionChanged({ kind: "saved", userId: U })).resolves.toMatchObject({ sOn: false, sRun: false });
      expect(h.scheduler.getGate().sRun).toBe(false);
      const ticksBefore = h.texts.run.mock.calls.length;
      await h.advance(5 * MIN);
      expect(h.texts.run.mock.calls.length).toBe(ticksBefore);
    });

    it("another user or a sign-out forgets the settings (waiting) and the back-off", async () => {
      const h = await running({}, 1, 5);
      await h.outcome("other_computer");
      h.world.session = { userId: OTHER };
      h.world.auth = OTHER;
      await h.scheduler.onSessionChanged({ kind: "saved", userId: OTHER });
      await h.settle();
      expect(h.scheduler.getGate().reason).toBe("waiting_for_settings");
      expect(h.intervals.at(-1)).toBe(60_000);
    });

    it("start() is not a gate: if the database-ready wait gave up, a later session event starts the check", async () => {
      const h = harness();
      await h.scheduler.onSessionChanged({ kind: "saved", userId: U });
      await h.onSettings(1);
      expect(h.texts.run).toHaveBeenCalledTimes(1);
    });
  });

  describe("C-BACKOFF-1 and MF3 (scheduler half)", () => {
    it("refusals double the upload interval 2,4,8,15 min (then stays at 15) and pause the check; a done pass resets both", async () => {
      const h = await running();
      const ticks = () => h.texts.run.mock.calls.length;
      expect(h.intervals.at(-1)).toBe(60_000);
      for (let i = 0; i < 5; i++) await h.outcome("other_computer");
      expect(h.intervals.slice(-4)).toEqual([120_000, 240_000, 480_000, 900_000]);
      expect(h.scheduler.getGate().reason).toBe("paused_refused");
      const n = ticks();
      await h.advance(30 * MIN);
      expect(ticks()).toBe(n);
      await h.outcome("done");
      expect(h.intervals.at(-1)).toBe(60_000);
      await h.advance(MIN);
      expect(ticks()).toBe(n + 1);
    });

    it("every back-off outcome pauses; every reset outcome resets; neutral ones change nothing", async () => {
      const backoff: Array<ObservedOutcome | "thrown"> = ["other_computer", "paused", "unknown_state", "install_removed", "identity_mismatch", "blocked", "wrong_account", "needs_confirmation", "other_project", "thrown"];
      for (const o of backoff) {
        const h = await running();
        await h.outcome(o);
        expect([o, h.scheduler.getGate().reason]).toEqual([o, "paused_refused"]);
        await h.outcome("idle");
        expect([o, h.scheduler.getGate().reason]).toEqual([o, "running"]);
      }
      for (const o of ["offline", "stopped"] as ObservedOutcome[]) {
        const h = await running();
        await h.outcome("other_computer");
        await h.outcome(o);
        expect([o, h.scheduler.getGate().reason]).toEqual([o, "paused_refused"]);
      }
    });

    it("the upload setting under S-ON: 5 min → 300 000; back-off from 5 min caps at 15 min", async () => {
      const h = await running({}, 1, 5);
      expect(h.intervals.at(-1)).toBe(300_000);
      await h.outcome("blocked");
      expect(h.intervals.at(-1)).toBe(600_000);
      await h.outcome("blocked");
      expect(h.intervals.at(-1)).toBe(900_000);
    });

    it("MF3 rule 3: S-ON true at 5 min, then Keepr Cloud turned off here → back to the default 60 000 at once", async () => {
      const h = await running({}, 1, 5);
      await h.outcome("other_computer");
      expect(h.intervals.at(-1)).toBe(600_000);
      h.world.row = { enabled: 0, local_confirmed_at: null };
      h.scheduler.onCloudSyncLocalOff({ scope: "user", userId: U, cause: "turn_off" });
      await h.settle();
      expect(h.intervals.at(-1)).toBe(60_000);
      expect(h.scheduler.getGate().sOn).toBe(false);
      // refusals after that do not move it
      await h.outcome("other_computer");
      expect(h.intervals.at(-1)).toBe(60_000);
    });

    it("should-fix 6: back-off after other_project; 'forget the other project' resumes the check within one tick", async () => {
      const h = await running();
      await h.outcome("other_project");
      const n = h.texts.run.mock.calls.length;
      h.scheduler.onBackOffReset();
      await h.settle();
      await h.advance(MIN);
      expect(h.texts.run.mock.calls.length).toBeGreaterThan(n);
      expect(h.intervals.at(-1)).toBe(60_000);
    });

    it("a settings write resets the back-off (a read does not)", async () => {
      const h = await running();
      await h.outcome("paused");
      await h.onSettings(1);
      expect(h.scheduler.getGate().reason).toBe("paused_refused");
      await h.scheduler.handOffSettings({ userId: U, bag: { backgroundSync: { checkMinutes: 1 } }, source: "write" });
      await h.settle();
      expect(h.scheduler.getGate().reason).toBe("running");
    });

    it("uploadIntervalMs boundary sweep", () => {
      expect([0, 1, 2, 3, 4, 5, 9].map((n) => uploadIntervalMs(1, n) / MIN)).toEqual([1, 2, 4, 8, 15, 15, 15]);
      expect([0, 1, 2, 3].map((n) => uploadIntervalMs(5, n) / MIN)).toEqual([5, 10, 15, 15]);
    });
  });

  describe("C-OFF-2 (scheduler half): every turn-off path stops the check", () => {
    it.each<[string, (h: ReturnType<typeof harness>) => Promise<void>]>([
      ["Settings turn-off (local-off, user)", async (h) => {
        h.world.row = { enabled: 0, local_confirmed_at: null };
        h.scheduler.onCloudSyncLocalOff({ scope: "user", userId: U, cause: "turn_off" });
      }],
      ["install rebound (local-off, all)", async (h) => {
        h.world.row = { enabled: 0, local_confirmed_at: null };
        h.scheduler.onCloudSyncLocalOff({ scope: "all", cause: "install_rebound" });
      }],
      ["turned off elsewhere (not_enabled outcome)", async (h) => {
        h.world.row = { enabled: 0, local_confirmed_at: null };
        await h.outcome("not_enabled");
      }],
      ["install_removed outcome", async (h) => {
        await h.outcome("install_removed");
      }],
      ["sign-out", async (h) => {
        h.world.session = null;
        h.world.auth = null;
        await h.scheduler.onSessionChanged();
      }],
    ])("%s → no further check", async (_n, turnOff) => {
      const h = await running();
      await turnOff(h);
      await h.settle();
      const n = h.texts.run.mock.calls.length;
      await h.advance(2 * 60 * MIN);
      expect(h.texts.run.mock.calls.length).toBe(n);
      expect(h.scheduler.getGate().sRun).toBe(false);
    });
  });

  describe("C-PREF-1 (scheduler half): nothing runs before the settings resolve", () => {
    it("the local copy says Off → 0 checks in 10 min", async () => {
      const h = harness({ copy: { backgroundSync: { checkMinutes: 0 } } });
      await h.scheduler.start();
      await h.advance(10 * MIN);
      expect(h.texts.run).not.toHaveBeenCalled();
      expect(h.scheduler.getGate().reason).toBe("check_off");
    });

    it("no copy and no read → waiting: 0 checks, one 'waiting for settings' line", async () => {
      const h = harness({ copy: null });
      await h.scheduler.start();
      await h.advance(10 * MIN);
      expect(h.texts.run).not.toHaveBeenCalled();
      expect(h.scheduler.getGate().reason).toBe("waiting_for_settings");
      expect(h.logs).toEqual(["[BackgroundSync] waiting for settings"]);
    });

    it("a copy with no backgroundSync key resolves to the defaults and the check runs", async () => {
      const h = harness({ copy: { theme: "dark" } });
      await h.scheduler.start();
      await h.settle();
      expect(h.texts.run).toHaveBeenCalledTimes(1);
    });

    it("another user's bag is dropped: its Off does not stop this user's check", async () => {
      const h = await running();
      const r = h.scheduler.handOffSettings({ userId: OTHER, bag: { backgroundSync: { checkMinutes: 0 } }, source: "cloud" });
      expect(r).toBeNull();
      await h.advance(5 * MIN);
      expect(h.texts.run.mock.calls.length).toBeGreaterThanOrEqual(6);
      expect(h.scheduler.getGate().reason).toBe("running");
    });

    it("a slow start-up copy never overwrites a newer value: cloud says Off while the copy (On) is still being read", async () => {
      let release: (v: unknown) => void = () => undefined;
      const h = harness({ copy: new Promise((r) => (release = r)) });
      await h.scheduler.start();
      await h.onSettings(0);
      release({ backgroundSync: { checkMinutes: 1 } });
      await h.advance(10 * MIN);
      expect(h.texts.run).not.toHaveBeenCalled();
      expect(h.scheduler.getGate().reason).toBe("check_off");
    });
  });

  describe("C-WAKE-1 (scheduler half): wake always kicks the upload", () => {
    it.each<[string, number]>([["check Off", 0], ["check on", 1]])("%s → kick once, before anything else", async (_n, minutes) => {
      const h = await running({}, minutes);
      h.order.length = 0;
      await h.scheduler.wake();
      expect(h.upload.kick).toHaveBeenCalledTimes(1);
      expect(h.order[0]).toBe("kick:after-lock");
    });

    it("paused by a refusal → wake kicks, resets the back-off and runs one full walk", async () => {
      const h = await running();
      await h.outcome("other_computer");
      await h.scheduler.wake();
      await h.settle();
      expect(h.upload.kick).toHaveBeenCalledTimes(1);
      expect(h.texts.run.mock.calls.at(-1)![1].full).toBe(true);
    });
  });

  describe("outcome map", () => {
    it("every observed outcome and a thrown pass have an effect", () => {
      const all: Array<[PassOutcomeEvent, string]> = [
        [{ kind: "summary", outcome: "done" }, "reset"],
        [{ kind: "summary", outcome: "idle" }, "reset"],
        [{ kind: "summary", outcome: "offline" }, "neutral"],
        [{ kind: "summary", outcome: "stopped" }, "neutral"],
        [{ kind: "summary", outcome: "signed_out" }, "reevaluate"],
        [{ kind: "summary", outcome: "not_enabled" }, "reevaluate"],
        [{ kind: "thrown" }, "backoff"],
      ];
      for (const [e, eff] of all) expect(outcomeEffect(e)).toBe(eff);
    });
  });
});
