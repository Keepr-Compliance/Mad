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

const live = (e: Engine) => e.timers.filter((t) => !t.cleared);
const period = (e: Engine) => {
  const l = live(e);
  return l.length === 1 ? l[0].ms : `${l.length} live timers`;
};
const flush = () => new Promise<void>((r) => setTimeout(r, 0));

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
});
