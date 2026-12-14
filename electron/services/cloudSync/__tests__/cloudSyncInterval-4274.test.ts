/**
 * BACKLOG-4274: the upload interval and the background sync hooks on the REAL CloudSyncService
 * (real schema, real runner, fake server). C-UPLOAD-INT and the service half of MF3.
 *
 * `e.timers` records every pass `setInterval` the service creates, with its period; the current upload timer is
 * the one not cleared.
 */
import { DRIVER } from "./helpers/sqlite";
import { enableUser, freshDb, USER_A, USER_B } from "./helpers/fixtures";
import { makeEngine, startAndPass, type Engine } from "./helpers/engine";
import { PASS_INTERVAL_MS } from "../cloudSyncService";
import type { CloudSyncLocalOffEvent, PassOutcomeEvent } from "../../backgroundSync/ports";
import { BackgroundSyncScheduler } from "../../backgroundSync/backgroundSyncScheduler";
import { sessionUserRow } from "../../backgroundSync/backgroundSyncGate";
import { ImportLock } from "../../backgroundSync/importLock";
import { textsCheck } from "../../backgroundSync/textsCheck";
import { emailCheck } from "../../backgroundSync/emailCheck";
import { disableForUser } from "../../db/cloudSyncDbService";
import { PROJECT } from "./helpers/fixtures";
import type { TestDb } from "./helpers/sqlite";

const live = (e: Engine) => e.timers.filter((t) => !t.cleared);
const period = (e: Engine) => {
  const l = live(e);
  return l.length === 1 ? l[0].ms : `${l.length} live timers`;
};
const flush = () => new Promise<void>((r) => setTimeout(r, 0));
const settle = async () => {
  for (let i = 0; i < 6; i++) await flush();
};

/** The real scheduler wired to the real service the way installCloudSync wires it (timers recorded, never run). */
function withScheduler(db: TestDb, e: Engine) {
  const checkTimers: Array<{ fn: () => void; ms: number }> = [];
  const logs: string[] = [];
  const linker = { scoped: jest.fn(), full: jest.fn() };
  const scheduler = new BackgroundSyncScheduler({
    platform: "darwin",
    dbReady: () => true,
    projectRef: PROJECT,
    currentSession: () => e.identity.current(),
    getAuthUserId: () => e.authUser.id,
    readRow: (u) => sessionUserRow(db, PROJECT, u),
    readSettingsCopy: async () => null,
    texts: textsCheck,
    email: emailCheck,
    linker,
    upload: e.service,
    lock: new ImportLock({ setTimeout: (fn, ms) => setTimeout(fn, ms), clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout) }),
    isQuitting: () => false,
    setTimeout: (fn, ms) => {
      checkTimers.push({ fn, ms });
      return checkTimers.length;
    },
    clearTimeout: () => undefined,
    now: () => Date.now(),
    log: { info: (m) => logs.push(m), warn: (m) => logs.push(m) },
  });
  e.service.onPassOutcome((o) => scheduler.onPassOutcome(o));
  e.service.onCloudSyncLocalOff((o) => scheduler.onCloudSyncLocalOff(o));
  e.service.onBackOffReset(() => scheduler.onBackOffReset());
  const settings = async (uploadMinutes: number, checkMinutes = 1) => {
    await scheduler.handOffSettings({ userId: USER_A, bag: { backgroundSync: { checkMinutes, uploadMinutes } }, source: "cloud" });
    await settle();
  };
  return { scheduler, checkTimers, logs, linker, settings };
}

/** A pass that returns this outcome (the runner's own state is not changed). */
function nextPassReturns(e: Engine, outcome: string) {
  jest.spyOn(e.service.runner!, "runPass").mockResolvedValueOnce({ outcome, failed: 0 } as never);
}

describe(`Keepr Cloud upload interval and hooks (BACKLOG-4274) [${DRIVER}]`, () => {
  describe("C-UPLOAD-INT (service half)", () => {
    it("on: the default period is 60 000; 5 minutes swaps the one timer to 300 000 and kick() still runs a pass", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      await startAndPass(e);
      expect(PASS_INTERVAL_MS).toBe(60_000);
      expect(period(e)).toBe(60_000);
      e.service.setPassIntervalMs(300_000);
      expect(period(e)).toBe(300_000);
      expect(e.timers).toHaveLength(2);
      const s = await e.service.kick();
      expect(s).not.toBeNull();
      expect(s!.outcome).toBe("done");
      // the new timer's callback runs a pass (it reaches the server)
      const before = e.server.calls.length;
      e.timers[1].fn();
      await e.service.runner!.whenIdle();
      expect(e.server.calls.length).toBeGreaterThan(before);
    });

    it("the same value again creates no timer", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      await startAndPass(e);
      e.service.setPassIntervalMs(60_000);
      expect(e.timers).toHaveLength(1);
    });

    it("MF3: on a service with NO timer (Keepr Cloud off here, nobody on) it creates no timer, and kick() still returns null", async () => {
      const db = freshDb();
      const e = makeEngine(db);
      e.service.refreshSchedule();
      expect(e.timers).toHaveLength(0);
      e.service.setPassIntervalMs(300_000);
      expect(e.timers).toHaveLength(0);
      expect(await e.service.kick()).toBeNull();
      expect(e.server.calls).toHaveLength(0);
    });

    it("MF3: a recorded value is used by the next timer the existing schedule creates", async () => {
      const db = freshDb();
      const e = makeEngine(db);
      e.service.setPassIntervalMs(300_000);
      enableUser(db);
      e.service.refreshSchedule();
      expect(period(e)).toBe(300_000);
      e.service.setPassIntervalMs(PASS_INTERVAL_MS);
      expect(period(e)).toBe(60_000);
    });

    it("invalid values are ignored", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      await startAndPass(e);
      for (const v of [0, -1, NaN, Infinity]) e.service.setPassIntervalMs(v);
      expect(period(e)).toBe(60_000);
      expect(e.timers).toHaveLength(1);
    });
  });

  describe("C-OFF-2 (service half): not_enabled from the server clears the upload timer (M2, cloudSyncService refresh after not_enabled)", () => {
    it("turned off elsewhere → outcome not_enabled → no live upload timer; the outcome is raised to listeners", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      const seen: PassOutcomeEvent[] = [];
      e.service.onPassOutcome((o) => seen.push(o));
      await startAndPass(e);
      e.service.setPassIntervalMs(300_000);
      e.server.enabled = false;
      const s = await e.service.kick();
      expect(s!.outcome).toBe("not_enabled");
      expect(live(e)).toHaveLength(0);
      expect(seen.map((o) => (o.kind === "summary" ? o.outcome : o.kind))).toEqual(["done", "not_enabled"]);
      expect(await e.service.kick()).toBeNull();
    });
  });

  describe("onPassOutcome", () => {
    it("a thrown pass is raised as 'thrown'; a throwing listener does not fail the pass", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      const seen: PassOutcomeEvent[] = [];
      e.service.onPassOutcome(() => {
        throw new Error("listener");
      });
      e.service.onPassOutcome((o) => seen.push(o));
      await startAndPass(e);
      const runner = e.service.runner!;
      jest.spyOn(runner, "runPass").mockRejectedValueOnce(new Error("boom"));
      expect(await e.service.kick()).toBeNull();
      expect(seen.at(-1)).toEqual({ kind: "thrown" });
    });

    it("a 'queued' summary (a kick during a pass) is not raised", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      await startAndPass(e);
      const seen: PassOutcomeEvent[] = [];
      e.service.onPassOutcome((o) => seen.push(o));
      jest.spyOn(e.service.runner!, "runPass").mockResolvedValueOnce({ outcome: "queued", failed: 0 } as never);
      await e.service.kick();
      expect(seen).toEqual([]);
    });
  });

  describe("onCloudSyncLocalOff", () => {
    it("turnOff raises {scope:'user'} for the acting user, deferred (never inside the turn-off's own call stack)", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      await startAndPass(e);
      const seen: CloudSyncLocalOffEvent[] = [];
      e.service.onCloudSyncLocalOff((o) => seen.push(o));
      const r = await e.service.turnOff();
      expect(r.success).toBe(true);
      await flush();
      expect(seen).toEqual([{ scope: "user", userId: USER_A, cause: "turn_off" }]);
    });

    it("an ensureInstall rebind (the database moved to another computer) raises {scope:'all'}; a throwing listener is contained", async () => {
      const db = freshDb();
      enableUser(db);
      enableUser(db, USER_B);
      const e = makeEngine(db);
      await startAndPass(e);
      const seen: CloudSyncLocalOffEvent[] = [];
      e.service.onCloudSyncLocalOff(() => {
        throw new Error("listener");
      });
      e.service.onCloudSyncLocalOff((o) => seen.push(o));
      // a different machine: the next ensureInstallId rebinds
      e.device.id = "device-three-4274";
      (e.service as unknown as { installId: string | null }).installId = null;
      await e.service.kick();
      await flush();
      expect(seen).toEqual([{ scope: "all", cause: "install_rebound" }]);
      expect(db.prepare("SELECT COUNT(*) AS n FROM cloud_sync_settings WHERE enabled = 1").get()).toEqual({ n: 0 });
    });

    it("no rebind (same computer): nothing raised", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      const seen: CloudSyncLocalOffEvent[] = [];
      e.service.onCloudSyncLocalOff((o) => seen.push(o));
      await startAndPass(e);
      await e.service.kick();
      await flush();
      expect(seen).toEqual([]);
    });
  });

  describe("onBackOffReset (should-fix 6)", () => {
    it("forgetOtherProject and retry each raise one reset", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      await startAndPass(e);
      let n = 0;
      e.service.onBackOffReset(() => n++);
      expect((await e.service.forgetOtherProject()).success).toBe(true);
      await flush();
      expect(n).toBe(1);
      expect((await e.service.retry()).success).toBe(true);
      await flush();
      expect(n).toBe(2);
    });
  });

  describe("with the real scheduler (C-UPLOAD-INT, C-OFF-1, C-BACKOFF-1, MF3: the service's own upload timer)", () => {
    it.each<[string, (db: TestDb) => void]>([
      ["(a) session user off, ANOTHER user on", (db) => enableUser(db, USER_B)],
      [
        "(b) session user off, turn-off owed",
        (db) => {
          enableUser(db);
          disableForUser(db, PROJECT, USER_A, true, new Date());
        },
      ],
    ])("C-OFF-1 %s: the existing upload timer stays at 60 000 through a 5-minute setting and refusals; P1 creates no timer and calls nothing", async (_n, setup) => {
      const db = freshDb();
      setup(db);
      const e = makeEngine(db);
      // offline: the owed deletion stays owed (an online pass would settle it and drop the timer)
      e.online.value = false;
      e.service.refreshSchedule();
      await e.service.runner!.whenIdle();
      expect(period(e)).toBe(60_000);
      const w = withScheduler(db, e);
      await w.scheduler.start();
      await w.settings(5);
      for (const o of ["other_computer", "paused", "blocked"]) {
        nextPassReturns(e, o);
        await e.service.kick();
        await settle();
      }
      expect(w.scheduler.getGate().sOn).toBe(false);
      expect(period(e)).toBe(60_000);
      expect(e.timers).toHaveLength(1);
      expect(e.service.getPassIntervalMs()).toBe(60_000);
      expect(w.checkTimers).toHaveLength(0);
      expect(w.linker.scoped).not.toHaveBeenCalled();
      expect(w.linker.full).not.toHaveBeenCalled();
      expect(w.logs).toEqual([]);
    });

    it("C-UPLOAD-INT: Keepr Cloud on, upload every 5 minutes → the one live timer is 300 000 and kick() still runs a pass", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      await startAndPass(e);
      const w = withScheduler(db, e);
      await w.scheduler.start();
      await w.settings(5);
      expect(w.scheduler.getGate()).toEqual({ sOn: true, sRun: true, reason: "running" });
      expect(period(e)).toBe(300_000);
      expect(await e.service.kick()).not.toBeNull();
    });

    it("MF3 rule 3: on at 5 minutes, then turned off in Settings → the interval is back to 60 000 (no timer left, none created)", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      await startAndPass(e);
      const w = withScheduler(db, e);
      await w.scheduler.start();
      await w.settings(5);
      expect(period(e)).toBe(300_000);
      expect((await e.service.turnOff()).success).toBe(true);
      await settle();
      expect(w.scheduler.getGate().sOn).toBe(false);
      expect(e.service.getPassIntervalMs()).toBe(60_000);
      expect(live(e)).toHaveLength(0);
    });

    it("C-BACKOFF-1 (service): a refused pass doubles the live upload period, kick() still runs; a done pass restores it", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      await startAndPass(e);
      const w = withScheduler(db, e);
      await w.scheduler.start();
      await w.settings(1);
      e.server.reason = "zz_future_reason";
      expect((await e.service.kick())!.outcome).toBe("paused");
      await settle();
      expect(period(e)).toBe(120_000);
      expect(w.scheduler.getGate().reason).toBe("paused_refused");
      expect((await e.service.kick())!.outcome).toBe("paused");
      await settle();
      expect(period(e)).toBe(240_000);
      e.server.reason = undefined;
      const s = await e.service.kick();
      expect(["done", "idle"]).toContain(s!.outcome);
      await settle();
      expect(period(e)).toBe(60_000);
      expect(w.scheduler.getGate().reason).toBe("running");
    });

    it("C-OFF-2 (real service): turned off elsewhere → not_enabled → the check gate and the upload timer both stop", async () => {
      const db = freshDb();
      enableUser(db);
      const e = makeEngine(db);
      await startAndPass(e);
      const w = withScheduler(db, e);
      await w.scheduler.start();
      await w.settings(5);
      e.server.enabled = false;
      expect((await e.service.kick())!.outcome).toBe("not_enabled");
      await settle();
      expect(w.scheduler.getGate().sOn).toBe(false);
      expect(live(e)).toHaveLength(0);
      expect(e.service.getPassIntervalMs()).toBe(60_000);
    });
  });
});
