/**
 * @jest-environment node
 *
 * BACKLOG-4273 F3 — opening a deal asks for ONE Keepr Cloud pass now (`cloud-sync:pull-now` -> requestPull()).
 * Driven through the real service, the real runner and (R4) the real background scheduler against the fake server,
 * as cloudSyncTodoActivity-4273.test.ts and cloudSyncInterval-4274.test.ts do.
 *
 *   R1  a requested pass is the ordinary pass: the AI app's note lands here, and the existing per-deal and
 *       deal-less signals fire (the open deal re-reads on them)
 *   R2  a pass already running: skipped, and no second pass runs after it (not queued)
 *   R3  at most one requested pass per 15 s app-wide, measured from the start of the last pass of any kind
 *   R4  a backed-off upload: skipped, and the back-off is left exactly as it was
 *   R5  Keepr Cloud off: skipped, no pass, no server call
 *
 * Wrong implementations these catch (controls run, pm_comments on BACKLOG-4273): the handler calling the pass
 * beside the running guard (R2); no app-wide limit, only the deal screen's once-per-open ref, which is per deal
 * (R3); the request resetting the back-off (R4); no cloud-on check on the request path (R5).
 */
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { dealId, enableUser, freshDb, insertDeal, PROJECT, USER_A, USER_B } from "./helpers/fixtures";
import { makeEngine, pass, startAndPass, type Engine } from "./helpers/engine";
import { type FakeTodo } from "./helpers/fakeServer";
import { enableForUser } from "../../db/cloudSyncDbService";
import { MY_ITEMS_TEMPLATE_ID } from "../../db/checklistPrivacy";
import { INSERT_CHECKLIST_ITEM_SQL, INSERT_PRIVATE_CHECKLIST_SQL } from "../../db/checklistSql";
import { PULL_REQUEST_MIN_GAP_MS } from "../cloudSyncService";
import type { PassSummary } from "../runner";
import { BackgroundSyncScheduler } from "../../backgroundSync/backgroundSyncScheduler";
import { sessionUserRow } from "../../backgroundSync/backgroundSyncGate";
import { ImportLock } from "../../backgroundSync/importLock";
import { textsCheck } from "../../backgroundSync/textsCheck";
import { emailCheck } from "../../backgroundSync/emailCheck";

type Row = Record<string, unknown>;
const fid = (kind: number, n: number) => `00000000-0000-0000-${String(kind).padStart(4, "0")}-${String(n).padStart(12, "0")}`;
const INSTALL = fid(98, 4274);
const MYA = fid(3, 2);
const IA2 = fid(4, 2);

const flush = () => new Promise<void>((r) => setTimeout(r, 0));
const settle = async () => {
  for (let i = 0; i < 6; i++) await flush();
};
const item = (db: TestDb, id: string) => db.prepare("SELECT * FROM transaction_checklist_items WHERE id = ?").get(id) as Row | undefined;
const onlineItem = (e: Engine, local: string) => e.server.todos.find((t) => t.entity === "item" && t.localId === local) as FakeTodo;

type RunnerPrivate = { passOnce: () => Promise<PassSummary> };
/** Counts every pass iteration (a queued re-run included) from here on. */
const countPasses = (e: Engine) => jest.spyOn(e.service.runner! as unknown as RunnerPrivate, "passOnce");

/** One deal with a "Call lender" My item, Keepr Cloud on for USER_A, synced; the clock is `t.ms` from here on. */
async function synced(): Promise<{ db: TestDb; A: string; e: Engine; t: { ms: number } }> {
  const db = freshDb();
  db.prepare("INSERT INTO cloud_sync_install (project_ref, install_id, machine_hash, created_at) VALUES (?, ?, NULL, '2026-11-01T00:00:00.000Z')").run(PROJECT, INSTALL);
  const A = dealId();
  insertDeal(db, A, USER_A);
  db.prepare(INSERT_PRIVATE_CHECKLIST_SQL).run(MYA, A, MY_ITEMS_TEMPLATE_ID, "My items", 1);
  db.prepare(INSERT_CHECKLIST_ITEM_SQL).run(IA2, MYA, "Call lender", null, 1, null, 0);
  enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" }, new Date());
  const e = makeEngine(db);
  const t = { ms: Date.now() };
  Object.defineProperty(e.clock, "now", { get: () => new Date(t.ms), set: () => undefined, configurable: true });
  e.server.serverNow = () => t.ms;
  await startAndPass(e);
  t.ms += 1_000;
  await pass(e);
  e.todoDeals.length = 0;
  e.todosChanged.count = 0;
  return { db, A, e, t };
}

describe(`BACKLOG-4273 F3: a pass requested on deal open [${DRIVER}]`, () => {
  it("R1: a requested pass pulls the AI app's note and sends the open deal's existing signals", async () => {
    const { db, A, e, t } = await synced();
    e.server.aiSet(onlineItem(e, IA2), "note", "lender called back");
    t.ms += PULL_REQUEST_MIN_GAP_MS;
    const passes = countPasses(e);
    expect(e.service.requestPull()).toEqual({ accepted: true });
    await e.service.runner!.whenIdle();
    expect(passes).toHaveBeenCalledTimes(1);
    expect(item(db, IA2)!.note).toBe("lender called back");
    expect(e.todoDeals).toEqual([[A]]);
    expect(e.todosChanged.count).toBe(1);
  });

  it("R2: a pass already running -> skipped; after it, no second pass runs (dropped, not queued)", async () => {
    const { e, t } = await synced();
    t.ms += PULL_REQUEST_MIN_GAP_MS * 2;
    const passes = countPasses(e);
    const scheduled = e.service.kick();
    expect(e.service.runner!.isRunning()).toBe(true);
    // Past the 15 s limit while the pass is still running, so only the running guard can hold the request.
    t.ms += PULL_REQUEST_MIN_GAP_MS * 2;
    expect(e.service.requestPull()).toEqual({ accepted: false, reason: "running" });
    await scheduled;
    await e.service.runner!.whenIdle();
    await settle();
    expect(passes).toHaveBeenCalledTimes(1);
  });

  it("R3: the limit is app-wide from the start of the last pass of any kind: 14 999 ms skipped, 15 000 ms runs", async () => {
    const { e, t } = await synced();
    t.ms += 60_000;
    const passes = countPasses(e);
    await e.service.kick(); // the timer's pass
    const started = e.service.runner!.lastPassStartedAtMs()!;
    expect(started).toBe(t.ms);
    t.ms = started + PULL_REQUEST_MIN_GAP_MS - 1;
    expect(e.service.requestPull()).toEqual({ accepted: false, reason: "recent" });
    t.ms = started + PULL_REQUEST_MIN_GAP_MS;
    expect(e.service.requestPull()).toEqual({ accepted: true });
    await e.service.runner!.whenIdle();
    expect(passes).toHaveBeenCalledTimes(2);
  });

  it("R3b: clicking through five deals inside 15 s (each pass finished) runs one pass", async () => {
    const { e, t } = await synced();
    t.ms += 60_000;
    const passes = countPasses(e);
    const answers: unknown[] = [];
    for (let deal = 0; deal < 5; deal++) {
      answers.push(e.service.requestPull());
      await e.service.runner!.whenIdle();
      await settle();
      t.ms += 3_000;
    }
    expect(answers[0]).toEqual({ accepted: true });
    expect(answers.slice(1)).toEqual(Array(4).fill({ accepted: false, reason: "recent" }));
    expect(passes).toHaveBeenCalledTimes(1);
  });

  it("R3c: the request does not touch the pass timer (the scheduled cadence is unchanged)", async () => {
    const { e, t } = await synced();
    t.ms += 60_000;
    const before = e.timers.map((x) => ({ ...x }));
    expect(e.service.requestPull()).toEqual({ accepted: true });
    await e.service.runner!.whenIdle();
    expect(e.timers).toEqual(before);
  });

  it("R4: a backed-off upload -> skipped, no pass, and the back-off is left as it was", async () => {
    const db = freshDb();
    enableUser(db);
    const e = makeEngine(db);
    const t = { ms: Date.now() };
    Object.defineProperty(e.clock, "now", { get: () => new Date(t.ms), set: () => undefined, configurable: true });
    await startAndPass(e);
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
      linker: { scoped: jest.fn(), full: jest.fn() },
      upload: e.service,
      lock: new ImportLock({ setTimeout: (fn, ms) => setTimeout(fn, ms), clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout) }),
      isQuitting: () => false,
      setTimeout: () => 1,
      clearTimeout: () => undefined,
      now: () => t.ms,
      log: { info: () => undefined, warn: () => undefined },
    });
    // Wired as cloudSyncHandlers.createBackgroundSync wires it.
    e.service.onPassOutcome((o) => scheduler.onPassOutcome(o));
    e.service.onBackOffReset(() => scheduler.onBackOffReset());
    e.service.setBackOffReader(() => scheduler.uploadBackedOff());
    await scheduler.start();
    await scheduler.handOffSettings({ userId: USER_A, bag: { backgroundSync: { checkMinutes: 1, uploadMinutes: 1 } }, source: "cloud" });
    await settle();
    e.server.reason = "zz_future_reason";
    expect((await e.service.kick())!.outcome).toBe("paused");
    await settle();
    const live = () => e.timers.filter((x) => !x.cleared).map((x) => x.ms);
    expect(live()).toEqual([120_000]);
    expect(scheduler.getGate().reason).toBe("paused_refused");
    expect(scheduler.uploadBackedOff()).toBe(true);
    e.server.reason = undefined;
    t.ms += 60_000;
    const passes = countPasses(e);
    expect(e.service.requestPull()).toEqual({ accepted: false, reason: "backoff" });
    await settle();
    expect(passes).not.toHaveBeenCalled();
    expect(scheduler.uploadBackedOff()).toBe(true);
    expect(scheduler.getGate().reason).toBe("paused_refused");
    expect(live()).toEqual([120_000]);
  });

  it("R5: Keepr Cloud never turned on here -> skipped, no pass, no server call", async () => {
    const db = freshDb();
    const e = makeEngine(db);
    e.service.refreshSchedule();
    const runPass = jest.spyOn(e.service.runner!, "runPass");
    const calls = e.server.calls.length;
    expect(e.service.requestPull()).toEqual({ accepted: false, reason: "off" });
    await settle();
    expect(runPass).not.toHaveBeenCalled();
    expect(e.server.calls.length).toBe(calls);
  });

  it("R5b: on for another user here but not for the signed-in one -> the pass ends idle before any server call", async () => {
    const db = freshDb();
    enableForUser(db, PROJECT, USER_B, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" }, new Date());
    const e = makeEngine(db);
    e.service.refreshSchedule();
    await e.service.runner!.whenIdle();
    const calls = e.server.calls.length;
    e.clock.now = new Date(e.clock.now.getTime() + 60_000);
    e.service.requestPull();
    await e.service.runner!.whenIdle();
    expect(e.service.runner!.lastSummary!.outcome).toBe("idle");
    expect(e.server.calls.length).toBe(calls);
  });
});
