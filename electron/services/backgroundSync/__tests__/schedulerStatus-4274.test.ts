/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a: the scheduler's status for the menu-bar icon — checkNow(), getStatus(), onStatusChanged().
 */
import { schedulerWorld, USER_A, USER_B } from "./helpers/schedulerWorld";

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

async function running(checkMinutes = 5) {
  const h = schedulerWorld();
  await h.scheduler.start();
  await h.onSettings(checkMinutes);
  await h.settle();
  return h;
}

describe("getStatus", () => {
  it("reports the gate, the resolved settings and the time the last tick finished", async () => {
    jest.setSystemTime(new Date("2026-12-08T12:00:00.000Z"));
    const h = await running(5);
    const s = h.scheduler.getStatus();
    expect(s.gate).toEqual({ sOn: true, sRun: true, reason: "running" });
    expect(s.settings).toEqual({ checkMinutes: 5, uploadMinutes: 1 });
    expect(s.lastCheckedAt).toBe(Date.parse("2026-12-08T12:00:00.000Z"));
    expect(s.lastOutcome).toBeNull();
  });

  it("before any tick: no last check time", async () => {
    const h = schedulerWorld();
    await h.scheduler.start();
    expect(h.scheduler.getStatus()).toEqual({
      gate: { sOn: true, sRun: false, reason: "waiting_for_settings" },
      settings: null,
      lastCheckedAt: null,
      lastOutcome: null,
    });
  });

  it("records the last pass outcome", async () => {
    const h = await running();
    await h.outcome("other_computer");
    expect(h.scheduler.getStatus().lastOutcome).toBe("other_computer");
    expect(h.scheduler.getStatus().gate.reason).toBe("paused_refused");
    await h.outcome("thrown");
    expect(h.scheduler.getStatus().lastOutcome).toBe("thrown");
  });

  it("values recorded for one user are not returned for another", async () => {
    const h = await running();
    await h.outcome("offline");
    expect(h.scheduler.getStatus().lastOutcome).toBe("offline");
    h.world.session = { userId: USER_B };
    h.world.auth = USER_B;
    await h.scheduler.onSessionChanged({ kind: "saved", userId: USER_B });
    await h.settle();
    const s = h.scheduler.getStatus();
    expect(s.lastOutcome).toBeNull();
    expect(s.lastCheckedAt).toBeNull();
    expect(s.settings).toBeNull();
    expect(USER_A).not.toBe(USER_B);
  });
});

describe("checkNow", () => {
  it("runs one tick now when running, without waiting for the interval", async () => {
    const h = await running(15);
    // 10 minutes into the 15-minute wait: the pending tick is replaced, not added to.
    await jest.advanceTimersByTimeAsync(10 * 60_000);
    await h.settle();
    const before = h.texts.run.mock.calls.length;
    expect(h.scheduler.checkNow()).toEqual({ started: true });
    await h.settle();
    expect(h.texts.run.mock.calls.length).toBe(before + 1);
    // The next regular tick is still the full interval away: nothing more within 14 minutes.
    await jest.advanceTimersByTimeAsync(14 * 60_000);
    await h.settle();
    expect(h.texts.run.mock.calls.length).toBe(before + 1);
  });

  it("does not kick the upload when the check stored nothing", async () => {
    const h = await running();
    const kicks = h.upload.kick.mock.calls.length;
    h.scheduler.checkNow();
    await h.settle();
    expect(h.upload.kick.mock.calls.length).toBe(kicks);
  });

  it("refuses when the check is not running", async () => {
    const h = schedulerWorld();
    await h.scheduler.start();
    expect(h.scheduler.checkNow()).toEqual({ started: false, reason: "not_running" });
    expect(h.texts.run).not.toHaveBeenCalled();
  });

  it("refuses while a tick runs", async () => {
    const h = await running();
    let release: () => void = () => undefined;
    h.texts.run.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          release = () =>
            resolve({
              available: true,
              skipped: null,
              stored: 0,
              storedRows: { messageIds: [], emailIds: [] },
              ranFullWalk: false,
              cancelled: false,
              batchFilled: false,
              heldEscalation: false,
            });
        }),
    );
    expect(h.scheduler.checkNow()).toEqual({ started: true });
    await h.settle();
    expect(h.scheduler.checkNow()).toEqual({ started: false, reason: "busy" });
    release();
    await h.settle();
  });

  it("refuses after stop and while quitting", async () => {
    const h = await running();
    h.world.quitting = true;
    expect(h.scheduler.checkNow()).toEqual({ started: false, reason: "stopped" });
    h.world.quitting = false;
    h.scheduler.stop();
    expect(h.scheduler.checkNow()).toEqual({ started: false, reason: "stopped" });
  });
});

describe("onStatusChanged", () => {
  it("fires at the end of a tick; a throwing listener does not stop the others", async () => {
    const h = await running();
    const seen: number[] = [];
    h.scheduler.onStatusChanged(() => {
      throw new Error("listener");
    });
    const off = h.scheduler.onStatusChanged(() => seen.push(1));
    h.scheduler.checkNow();
    await h.settle();
    expect(seen).toEqual([1]);
    off();
    h.scheduler.checkNow();
    await h.settle();
    expect(seen).toEqual([1]);
  });
});
