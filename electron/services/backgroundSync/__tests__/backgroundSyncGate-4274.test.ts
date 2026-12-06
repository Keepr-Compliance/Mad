/**
 * BACKLOG-4274: the background sync gate (plan B1, D), C-OFF-1's gate half.
 * The row comes from the real schema and the real writers (enableForUser /
 * disableForUser), read by the gate's own reader.
 */
import { DRIVER } from "../../cloudSync/__tests__/helpers/sqlite";
import { freshDb, PROJECT, USER_A, USER_B } from "../../cloudSync/__tests__/helpers/fixtures";
import { disableForUser, enableForUser } from "../../db/cloudSyncDbService";
import { backgroundSyncGate, sessionUserRow, type GateInputs } from "../backgroundSyncGate";
import type { SettingsResolution } from "../backgroundSyncSettings";

const resolved = (userId: string, checkMinutes: 0 | 1 | 5 | 15 = 1): SettingsResolution => ({
  state: "resolved",
  userId,
  settings: { checkMinutes, uploadMinutes: 1 },
  source: "cloud",
});

function inputs(over: Partial<GateInputs> = {}): GateInputs {
  return {
    platform: "darwin",
    dbReady: true,
    projectRef: PROJECT,
    sessionUserId: USER_A,
    authUserId: USER_A,
    row: { enabled: 1, local_confirmed_at: "2026-11-01T00:00:00.000Z" },
    settings: resolved(USER_A),
    pausedByOutcome: false,
    ...over,
  };
}

describe(`background sync gate (BACKLOG-4274) [${DRIVER}]`, () => {
  it("all conditions hold → S-ON and S-RUN", () => {
    expect(backgroundSyncGate(inputs())).toEqual({ sOn: true, sRun: true, reason: "running" });
  });

  it.each<[string, Partial<GateInputs>, string]>([
    ["not a Mac (Windows)", { platform: "win32" }, "not_mac"],
    ["database not ready", { dbReady: false }, "db_not_ready"],
    ["signed out", { sessionUserId: null }, "signed_out"],
    ["the SDK disagrees with the session (acting-user test)", { authUserId: USER_B }, "signed_out"],
    ["the SDK has no user", { authUserId: null }, "signed_out"],
    ["no project", { projectRef: null }, "cloud_off_here"],
    ["no row for the session user", { row: null }, "cloud_off_here"],
    ["row enabled = 0", { row: { enabled: 0, local_confirmed_at: "x" } }, "cloud_off_here"],
    ["enabled = 1 but not confirmed here", { row: { enabled: 1, local_confirmed_at: null } }, "cloud_off_here"],
  ])("%s → S-ON false", (_n, over, reason) => {
    expect(backgroundSyncGate(inputs(over))).toEqual({ sOn: false, sRun: false, reason });
  });

  it.each<[string, Partial<GateInputs>, string]>([
    ["settings still waiting", { settings: { state: "waiting" } }, "waiting_for_settings"],
    ["settings resolved for another user", { settings: resolved(USER_B) }, "waiting_for_settings"],
    ["check Off", { settings: resolved(USER_A, 0) }, "check_off"],
    ["paused by a refusal", { pausedByOutcome: true }, "paused_refused"],
  ])("%s → S-ON true, S-RUN false", (_n, over, reason) => {
    expect(backgroundSyncGate(inputs(over))).toEqual({ sOn: true, sRun: false, reason });
  });

  describe("C-OFF-1 (gate half): the row is the session user's own, read from the real schema", () => {
    it("session user off, ANOTHER user on → S-ON false", () => {
      const db = freshDb();
      enableForUser(db, PROJECT, USER_B, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" }, new Date());
      const row = sessionUserRow(db, PROJECT, USER_A);
      expect(backgroundSyncGate(inputs({ row })).sOn).toBe(false);
    });

    it("session user turned off with the online deletion still owed → S-ON false", () => {
      const db = freshDb();
      enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" }, new Date());
      disableForUser(db, PROJECT, USER_A, true, new Date());
      expect(db.prepare("SELECT turn_off_owed_at FROM cloud_sync_settings WHERE user_id = ?").get(USER_A)).toEqual({
        turn_off_owed_at: expect.any(String),
      });
      const row = sessionUserRow(db, PROJECT, USER_A);
      expect(backgroundSyncGate(inputs({ row })).sOn).toBe(false);
    });

    it("session user enabled and confirmed by the real writer → S-ON true (positive control)", () => {
      const db = freshDb();
      enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" }, new Date());
      const row = sessionUserRow(db, PROJECT, USER_A);
      expect(row).toEqual({ enabled: 1, local_confirmed_at: expect.any(String) });
      expect(backgroundSyncGate(inputs({ row })).sOn).toBe(true);
    });

    it("a failed read is off, never a throw", () => {
      const db = freshDb();
      db.exec("DROP TABLE cloud_sync_settings");
      expect(sessionUserRow(db, PROJECT, USER_A)).toBeNull();
    });
  });
});
