/**
 * @jest-environment node
 *
 * BACKLOG-4274 — "Sync now" (`cloud-sync:sync-now` -> syncNow()) and the last synced time (`cloud-sync:sync-status`
 * -> syncStatus()), through the real service and runner against the fake server.
 *
 *   J  a click joins a running pass: one pass, its result, nothing queued after it
 *   R  a click with nothing running runs exactly one pass, whatever the timer's back-off or the 15 s limit say
 *   L  the time moves on success only, never on a failed pass; what it reads after a restart
 *   N  every state in which no pass can run: its reason, and no pass starts
 */
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { dealId, enableUser, freshDb, insertDeal, PROJECT, USER_A, USER_B } from "./helpers/fixtures";
import { makeEngine, startAndPass, type Engine } from "./helpers/engine";
import * as store from "../../db/cloudSyncDbService";
import { recordInstallRemoved } from "../../db/cloudSyncTodoDbService";
import { syncNowAnswer } from "../cloudSyncService";
import { passSucceeded, type PassOutcome, type PassSummary } from "../runner";
import type { CloudSyncNowResult } from "../../../types/ipc/window-api-cloud-sync";

type RunnerPrivate = { passOnce: () => Promise<PassSummary> };
const countPasses = (e: Engine) => jest.spyOn(e.service.runner! as unknown as RunnerPrivate, "passOnce");
const settle = async () => {
  for (let i = 0; i < 8; i++) await new Promise<void>((r) => setTimeout(r, 0));
};
const fid = (kind: number, n: number) => `00000000-0000-0000-${String(kind).padStart(4, "0")}-${String(n).padStart(12, "0")}`;
const START = "2026-11-14T12:00:00.000Z";
const at = (ms: number) => new Date(Date.parse(START) + ms);
const DOWN = { data: null, error: { code: "PGRST000" }, status: 503 };

/** Keepr Cloud on for USER_A with one deal, synced at START. */
async function synced(): Promise<{ db: TestDb; e: Engine; deal: string }> {
  const db = freshDb();
  const deal = dealId();
  insertDeal(db, deal, USER_A);
  store.enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" }, at(-60_000));
  const e = makeEngine(db);
  expect((await startAndPass(e))?.outcome).toBe("done");
  return { db, e, deal };
}

describe(`BACKLOG-4274: Sync now [${DRIVER}]`, () => {
  describe("J: joining", () => {
    it("J1: a click during a pass waits for that pass; no second pass runs with it or after it", async () => {
      const { e } = await synced();
      const passes = countPasses(e);
      let active = 0;
      let most = 0;
      passes.mockImplementation(async () => {
        most = Math.max(most, ++active);
        await settle();
        active--;
        return { outcome: "done", done: 0, failed: 0 };
      });
      const timer = e.service.kick();
      let answered = false;
      const click = e.service.syncNow().then((r) => ((answered = true), r));
      await Promise.resolve();
      expect(e.service.runner!.isRunning()).toBe(true);
      expect(answered).toBe(false);
      expect(await click).toEqual({ state: "synced" });
      await timer;
      await settle();
      expect(passes).toHaveBeenCalledTimes(1);
      expect(most).toBe(1);
    });

    it("J2: two clicks at once run one pass, and both get its result", async () => {
      const { e } = await synced();
      const passes = countPasses(e);
      expect(await Promise.all([e.service.syncNow(), e.service.syncNow()])).toEqual([{ state: "synced" }, { state: "synced" }]);
      await settle();
      expect(passes).toHaveBeenCalledTimes(1);
    });

    it("J3: the timer's pass starts while the click is still checking: joined, one pass", async () => {
      const { e } = await synced();
      const passes = countPasses(e);
      const click = e.service.syncNow();
      expect(e.service.runner!.isRunning()).toBe(false);
      const timer = e.service.kick();
      expect(await click).toEqual({ state: "synced" });
      await timer;
      await settle();
      expect(passes).toHaveBeenCalledTimes(1);
    });

    it("J4: an action holding the pass lock is waited for, not read as a finished pass", async () => {
      const { e } = await synced();
      const passes = countPasses(e);
      let release: () => void = () => undefined;
      e.server.override = (fn) => (fn === "cloud_list_install_rows" ? (new Promise((r) => (release = () => r(DOWN))) as never) : undefined);
      const action = e.service.deleteOnlineNotHere();
      while (!e.server.callsTo("cloud_list_install_rows").length || !e.service.runner!.isRunning()) await settle();
      await settle();
      let answer: CloudSyncNowResult | null = null;
      const click = e.service.syncNow().then((r) => (answer = r));
      await settle();
      expect(answer).toBeNull();
      expect(passes).toHaveBeenCalledTimes(0);
      e.server.override = null as never;
      release();
      await action;
      await click;
      expect(answer).toEqual({ state: "synced" });
      expect(passes).toHaveBeenCalledTimes(1);
    });

    it("J5: joining a pass that throws answers failed", async () => {
      const { e } = await synced();
      countPasses(e).mockImplementation(async () => {
        await settle();
        throw new Error("boom");
      });
      const timer = e.service.kick();
      expect(await e.service.syncNow()).toEqual({ state: "failed" });
      await timer;
    });
  });

  describe("R: running", () => {
    it("R1: right after a pass and while backed off a click still runs one pass; the click itself moves no timer and asks for no back-off reset", async () => {
      const { e } = await synced();
      const reset = jest.fn();
      e.service.onBackOffReset(reset);
      e.service.setBackOffReader(() => true);
      const before = e.timers.map((t) => ({ ...t }));
      const passes = countPasses(e);
      expect(await e.service.syncNow()).toEqual({ state: "synced" });
      await settle();
      expect(passes).toHaveBeenCalledTimes(1);
      expect(e.timers).toEqual(before);
      expect(reset).not.toHaveBeenCalled();
    });

    it("R2: a click sends a changed deal once; a second click sends it no more", async () => {
      const { db, e, deal } = await synced();
      db.prepare("UPDATE transactions SET property_address = ? WHERE id = ?").run("2 New St", deal);
      const before = e.server.writeCalls().filter((c) => c.fn === "cloud_upsert_deal").length;
      const sent = () => e.server.writeCalls().filter((c) => c.fn === "cloud_upsert_deal").length - before;
      await e.service.syncNow();
      const once = sent();
      expect(once).toBe(1);
      await e.service.syncNow();
      expect(sent()).toBe(1);
    });
  });

  describe("L: last synced", () => {
    it("L1: a successful pass with nothing to send moves it (last saved does not)", async () => {
      const { e } = await synced();
      expect(await e.service.syncStatus()).toEqual({ lastSyncedAt: START });
      e.clock.now = at(300_000);
      expect(await e.service.syncNow()).toEqual({ state: "synced" });
      expect(await e.service.syncStatus()).toEqual({ lastSyncedAt: at(300_000).toISOString() });
      expect((await e.service.getView()).lastSavedAt).toBe(START);
    });

    it("L2: a deal that fails, a todo pull that fails, and a thrown pass: failed, and the time stays", async () => {
      const { db, e, deal } = await synced();
      e.clock.now = at(300_000);
      e.server.override = (fn) => (fn === "cloud_todo_pull" ? (DOWN as never) : undefined);
      expect(await e.service.syncNow()).toEqual({ state: "failed" });
      expect(e.service.runner!.lastSummary).toMatchObject({ outcome: "done", failed: 0, pull: { outcome: "failed" } });
      db.prepare("UPDATE transactions SET property_address = ? WHERE id = ?").run("3 New St", deal);
      e.server.override = (fn) => (fn === "cloud_upsert_deal" ? (DOWN as never) : undefined);
      expect(await e.service.syncNow()).toEqual({ state: "failed" });
      expect(e.service.runner!.lastSummary).toMatchObject({ outcome: "done", failed: 1 });
      e.server.override = null as never;
      // The deal waits for its retry time: the next pass skips it, so it is not a success either.
      expect(await e.service.syncNow()).toEqual({ state: "failed" });
      expect(e.service.runner!.lastSummary).toMatchObject({ outcome: "done", failed: 0, retryWaiting: 1 });
      countPasses(e).mockRejectedValueOnce(new Error("boom"));
      expect(await e.service.syncNow()).toEqual({ state: "failed" });
      expect(await e.service.syncStatus()).toEqual({ lastSyncedAt: START });
      e.clock.now = at(600_000);
      expect(await e.service.syncNow()).toEqual({ state: "synced" });
      expect(await e.service.syncStatus()).toEqual({ lastSyncedAt: at(600_000).toISOString() });
    });

    it("L2b: a failed count of waiting deals never fails the pass; it only is not a success", async () => {
      const { e } = await synced();
      e.clock.now = at(300_000);
      const count = jest.spyOn(store, "countDealsWaitingToRetry").mockImplementation(() => {
        throw new Error("read failed");
      });
      const outcomes: unknown[] = [];
      e.service.onPassOutcome((o) => outcomes.push(o));
      expect(await e.service.syncNow()).toEqual({ state: "failed" });
      count.mockRestore();
      expect(outcomes).toEqual([{ kind: "summary", outcome: "done" }]);
      expect(await e.service.syncStatus()).toEqual({ lastSyncedAt: START });
    });

    it("L3: the time read makes no server call", async () => {
      const { e } = await synced();
      const calls = e.server.calls.length;
      await e.service.syncStatus();
      expect(e.server.calls).toHaveLength(calls);
    });

    it("L4: after a restart it reads the last clean pass that saved something; not one from before Keepr Cloud was turned on here", async () => {
      const { db } = await synced();
      const again = makeEngine(db);
      expect(await again.service.syncStatus()).toEqual({ lastSyncedAt: START });
      db.prepare("UPDATE cloud_sync_settings SET local_confirmed_at = ?").run(at(1).toISOString());
      expect(await again.service.syncStatus()).toEqual({ lastSyncedAt: null });
    });

    it("L5: off here, signed out, or another user: no time", async () => {
      const { db, e } = await synced();
      e.session.userId = USER_B;
      e.authUser.id = USER_B;
      e.emit("saved", USER_B);
      expect(await e.service.syncStatus()).toEqual({ lastSyncedAt: null });
      e.session.userId = null;
      e.emit("cleared", null);
      expect(await e.service.syncStatus()).toEqual({ lastSyncedAt: null });
      e.session.userId = USER_A;
      e.emit("saved", USER_A);
      expect(await e.service.syncStatus()).toEqual({ lastSyncedAt: START });
      db.prepare("UPDATE cloud_sync_settings SET enabled = 0").run();
      expect(await e.service.syncStatus()).toEqual({ lastSyncedAt: null });
    });
  });

  describe("N: no pass can run", () => {
    const CASES: Array<[string, (c: { db: TestDb; e: Engine }) => void, CloudSyncNowResult]> = [
      ["signed out", ({ e }) => ((e.session.userId = null), e.emit("cleared", null)), { state: "cannot_run", reason: "signed_out" }],
      ["another account in the cloud session", ({ e }) => (e.authUser.id = USER_B), { state: "cannot_run", reason: "signed_out" }],
      ["offline", ({ e }) => (e.online.value = false), { state: "cannot_run", reason: "offline" }],
      [
        "another computer is active",
        ({ e }) => ((e.server.oneComputer = true), (e.server.activeInstall = fid(98, 1))),
        { state: "cannot_run", reason: "other_computer" },
      ],
      ["licence not active", ({ e }) => (e.server.licensed = false), { state: "cannot_run", reason: "paused" }],
      ["turned off for the account", ({ e }) => (e.server.enabled = false), { state: "cannot_run", reason: "off" }],
      ["a build that must not upload", ({ e }) => (e.blocked.reason = "dev"), { state: "cannot_run", reason: "paused" }],
      [
        "turn-off still owed",
        ({ db }) => db.prepare("UPDATE cloud_sync_settings SET enabled = 0, turn_off_owed_at = ?").run(START),
        { state: "cannot_run", reason: "turning_off" },
      ],
      ["this computer's copy removed", ({ db }) => recordInstallRemoved(db, PROJECT, USER_A, at(0)), { state: "cannot_run", reason: "install_removed" }],
      ["off here, on for the account", ({ db }) => db.prepare("UPDATE cloud_sync_settings SET enabled = 0").run(), { state: "cannot_run", reason: "needs_confirmation" }],
      [
        "another Keepr Cloud in use",
        ({ db }) => enableUser(db, USER_A, "other-project"),
        { state: "cannot_run", reason: "other_project" },
      ],
      ["the notice is newer than this build", ({ e }) => (e.server.currentNoticeVersion = 99), { state: "cannot_run", reason: "update_needed" }],
      ["the server cannot be read", ({ e }) => (e.server.override = () => DOWN as never), { state: "failed" }],
    ];
    it.each(CASES)("%s: names it, starts no pass, writes nothing online", async (_name, arrange, want) => {
      const c = await synced();
      arrange(c);
      const passes = countPasses(c.e);
      const writes = c.e.server.writeCalls().length;
      expect(await c.e.service.syncNow()).toEqual(want);
      await settle();
      expect(passes).not.toHaveBeenCalled();
      expect(c.e.server.writeCalls()).toHaveLength(writes);
    });

    it("never turned on: off, no pass", async () => {
      const db = freshDb();
      const e = makeEngine(db);
      e.server.enabled = false;
      const passes = countPasses(e);
      expect(await e.service.syncNow()).toEqual({ state: "cannot_run", reason: "off" });
      expect(passes).not.toHaveBeenCalled();
    });
  });

  it("every way a pass can end has its answer (a joined pass can end in any of them)", () => {
    const WANT: Record<PassOutcome, string> = {
      done: "synced", queued: "failed", unknown_state: "failed", stopped: "stopped",
      idle: "off", not_enabled: "off", signed_out: "signed_out", identity_mismatch: "signed_out", wrong_account: "signed_out",
      paused: "paused", blocked: "paused", needs_confirmation: "needs_confirmation", offline: "offline",
      other_project: "other_project", install_removed: "install_removed", other_computer: "other_computer",
    };
    for (const [outcome, want] of Object.entries(WANT)) {
      const a = syncNowAnswer({ outcome: outcome as PassOutcome, done: 0, failed: 0 });
      expect([outcome, a.state === "cannot_run" ? a.reason : a.state]).toEqual([outcome, want]);
    }
  });

  it("the attachments step: a failure is not a success; switched off, full or nothing stopped is", () => {
    const files = (stopped: string | null) =>
      passSucceeded({ outcome: "done", done: 0, failed: 0, files: { considered: 0, recorded: 0, uploadedBytes: 0, stopped, budgetExhausted: false } });
    expect([null, "feature_off", "files_off", "too_many_pending"].map(files)).toEqual([true, true, true, true]);
    expect(["step_error", "network"].map(files)).toEqual([false, false]);
  });
});
