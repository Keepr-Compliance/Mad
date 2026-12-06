/**
 * @jest-environment node
 *
 * BACKLOG-4271 S3-C — the "all" upload level, local side: the six scope triggers and the three clears.
 *
 * Texts and emails are written with the producers' own statements (helpers/messageFixtures.ts: the email sync insert,
 * the macOS importer's insert and its in-place retag). Ids are all-zero-style; addresses use example.test.
 *
 *   C-OFF-1   Cloud off (the marker row present): no write of a text or email marks anything
 *   C-OFF-1b  Cloud on, no "level all" marker: no write marks anything (an install at the deal level is unchanged)
 *   C-OWN-1   two users on one profile: marks carry the right owner; B (on, no marker) never marks, under A or B
 *   C-MARK    insert, update of a watched column, delete each mark once; an unchanged update marks nothing
 *   C-TX-1    a rolled-back import batch leaves no mark (the mark is in the statement's transaction)
 *   C-LIFE    the triggers follow the Keepr Cloud trigger lifecycle (created at turn-on, dropped at turn-off, repaired)
 *   C-NOCHG-1 the 31 deal-path triggers are byte-for-byte those of c67c4664d
 *   C-OFF-3   each clear site removes exactly its rows of the three tables, and (E4) the cloud_sync_dirty rows
 *   C-DISTRUST each of the four places that throw away a user's deal upload records also clears that user's scope rows
 */
import crypto from "crypto";
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { dealId, enableUser, freshDb, insertDeal, OTHER_PROJECT, PROJECT, USER_A, USER_B } from "./helpers/fixtures";
import { addEmail, addText, fz, retag } from "./helpers/messageFixtures";
import { DEVICE_1, DEVICE_2 } from "./helpers/engine";
import { CLOUD_SYNC_TRIGGERS, SCOPE_TRIGGERS } from "../../db/cloudSyncSql";
import { applyCloudSyncTriggerRule, ensureCloudSyncTriggers, repairCloudSyncTriggersIfMissing } from "../../db/cloudSyncTriggers";
import {
  applyAcceptedAt,
  applyMoveHere,
  clearUserSyncState,
  disableForUser,
  enableForUser,
  ensureInstall,
  forgetOtherProjects,
  reclaimInstallForUser,
} from "../../db/cloudSyncDbService";

interface Mark {
  owner_user_id: string;
  source_table: string;
  local_row_id: string;
  generation: number;
}

const marks = (db: TestDb): Mark[] =>
  db
    .prepare("SELECT owner_user_id, source_table, local_row_id, generation FROM cloud_sync_scope_dirty ORDER BY owner_user_id, source_table, local_row_id")
    .all() as Mark[];

const scopeTriggerNames = (db: TestDb): string[] =>
  (db.prepare("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'trg_cloud_sync_scope_%' ORDER BY name").all() as Array<{ name: string }>).map(
    (r) => r.name,
  );

/** S3-D's "level all" transition writes this row (contract); here the test plants it. */
const seen = (db: TestDb, user: string, project = PROJECT) =>
  db.prepare("INSERT INTO cloud_sync_scope_seen (project_ref, owner_user_id, seen_at) VALUES (?, ?, '2026-12-06T00:00:00.000Z')").run(project, user);

const disable = (db: TestDb, user: string, project = PROJECT) =>
  db.prepare("UPDATE cloud_sync_settings SET enabled = 0 WHERE project_ref = ? AND user_id = ?").run(project, user);

const T = (n: number) => fz(4271, n);
const E = (n: number) => fz(4272, n);

/** One text and one email each, written by the producers' statements, then each updated and deleted. */
function writeAll(db: TestDb, user: string, n: number): void {
  addText(db, T(n), { user, externalId: `guid-4271-${user}-${n}` });
  addEmail(db, E(n), { user });
}

const ALL_SCOPE = [
  "trg_cloud_sync_scope_email_delete",
  "trg_cloud_sync_scope_email_insert",
  "trg_cloud_sync_scope_email_update",
  "trg_cloud_sync_scope_msg_delete",
  "trg_cloud_sync_scope_msg_insert",
  "trg_cloud_sync_scope_msg_update",
];

describe(`Keepr Cloud "all" level: scope triggers (BACKLOG-4271 S3-C) [${DRIVER}]`, () => {
  it("six scope triggers, every name under the lifecycle's prefix trg_cloud_sync_ (edit E1), all created by ensure on this schema", () => {
    expect(SCOPE_TRIGGERS.map((t) => t.name).sort()).toEqual(ALL_SCOPE);
    for (const t of SCOPE_TRIGGERS) expect(t.name.startsWith("trg_cloud_sync_")).toBe(true);
    for (const t of SCOPE_TRIGGERS) expect(CLOUD_SYNC_TRIGGERS).toContain(t);
    const db = freshDb({ triggers: false });
    const r = ensureCloudSyncTriggers(db);
    expect(r).toMatchObject({ ok: true, skipped: [] });
    expect(scopeTriggerNames(db)).toEqual(ALL_SCOPE);
    db.close();
  });

  it("C-OFF-1 Cloud off (the owner's marker row present, settings row enabled = 0): inserts, updates and deletes of texts and emails mark nothing", () => {
    const db = freshDb();
    enableUser(db, USER_A);
    seen(db, USER_A);
    disable(db, USER_A);
    writeAll(db, USER_A, 1);
    expect(retag(db, `guid-4271-${USER_A}-1`, 2000, "p:0/guid-x")).toBe(1);
    db.prepare("UPDATE emails SET subject = 'Changed' WHERE id = ?").run(E(1));
    db.prepare("DELETE FROM messages WHERE id = ?").run(T(1));
    db.prepare("DELETE FROM emails WHERE id = ?").run(E(1));
    expect(marks(db)).toEqual([]);
    db.close();
  });

  it("C-OFF-1b Cloud on, no \"level all\" marker for anyone: no insert, update or delete of a text or email marks anything", () => {
    const db = freshDb();
    enableUser(db, USER_A);
    enableUser(db, USER_B);
    writeAll(db, USER_A, 1);
    writeAll(db, USER_B, 2);
    expect(retag(db, `guid-4271-${USER_A}-1`, 2000, "p:0/guid-x")).toBe(1);
    db.prepare("UPDATE emails SET subject = 'Changed' WHERE id = ?").run(E(2));
    db.prepare("DELETE FROM messages WHERE id = ?").run(T(2));
    db.prepare("DELETE FROM emails WHERE id = ?").run(E(1));
    expect(marks(db)).toEqual([]);
    db.close();
  });

  it("C-OWN-1 two users on one profile: A (on, marker) marks under A only; B (on, no marker) marks nothing, under A or under B", () => {
    const db = freshDb();
    enableUser(db, USER_A);
    enableUser(db, USER_B);
    seen(db, USER_A);
    writeAll(db, USER_A, 1);
    writeAll(db, USER_B, 2);
    expect(marks(db)).toEqual([
      { owner_user_id: USER_A, source_table: "emails", local_row_id: E(1), generation: 1 },
      { owner_user_id: USER_A, source_table: "messages", local_row_id: T(1), generation: 1 },
    ]);
    // B's update and delete still mark nothing.
    db.prepare("UPDATE emails SET subject = 'Changed' WHERE id = ?").run(E(2));
    db.prepare("DELETE FROM messages WHERE id = ?").run(T(2));
    expect(marks(db).filter((m) => m.owner_user_id !== USER_A || ![E(1), T(1)].includes(m.local_row_id))).toEqual([]);
    // B reaches the "all" level too: B's next writes mark under B, never under A.
    seen(db, USER_B);
    writeAll(db, USER_B, 3);
    expect(marks(db).filter((m) => [E(3), T(3)].includes(m.local_row_id))).toEqual([
      { owner_user_id: USER_B, source_table: "emails", local_row_id: E(3), generation: 1 },
      { owner_user_id: USER_B, source_table: "messages", local_row_id: T(3), generation: 1 },
    ]);
    expect(marks(db).filter((m) => m.owner_user_id === USER_A).map((m) => m.local_row_id).sort()).toEqual([E(1), T(1)].sort());
    db.close();
  });

  it("C-OWN-2 two users on one profile: B has a marker but B's Keepr Cloud is off while A's is on; B's writes mark nothing", () => {
    const db = freshDb();
    enableUser(db, USER_A);
    enableUser(db, USER_B);
    seen(db, USER_B);
    disable(db, USER_B);
    writeAll(db, USER_B, 2);
    db.prepare("UPDATE emails SET subject = 'Changed' WHERE id = ?").run(E(2));
    db.prepare("DELETE FROM messages WHERE id = ?").run(T(2));
    expect(marks(db)).toEqual([]);
    db.close();
  });

  it("C-MARK insert, a watched-column update and a delete each mark once (generation 1, 2, 3); an update of an unwatched column or to the same value marks nothing", () => {
    const db = freshDb();
    enableUser(db, USER_A);
    seen(db, USER_A);
    writeAll(db, USER_A, 1);
    const gen = (source: string, id: string) => marks(db).find((m) => m.source_table === source && m.local_row_id === id)?.generation;
    expect([gen("messages", T(1)), gen("emails", E(1))]).toEqual([1, 1]);
    // the importer's in-place retag of a reaction (a watched column)
    expect(retag(db, `guid-4271-${USER_A}-1`, 2000, "p:0/guid-x")).toBe(1);
    db.prepare("UPDATE emails SET body_plain = 'New body' WHERE id = ?").run(E(1));
    expect([gen("messages", T(1)), gen("emails", E(1))]).toEqual([2, 2]);
    // same value / a column the projection does not read
    db.prepare("UPDATE emails SET body_plain = 'New body' WHERE id = ?").run(E(1));
    db.prepare("UPDATE emails SET bcc = 'audit@example.test' WHERE id = ?").run(E(1));
    expect([gen("messages", T(1)), gen("emails", E(1))]).toEqual([2, 2]);
    db.prepare("DELETE FROM messages WHERE id = ?").run(T(1));
    db.prepare("DELETE FROM emails WHERE id = ?").run(E(1));
    expect([gen("messages", T(1)), gen("emails", E(1))]).toEqual([3, 3]);
    expect(marks(db)).toHaveLength(2);
    db.close();
  });

  it("C-TX-1 a rolled-back import batch leaves no mark; the same batch committed leaves one mark per row", () => {
    const db = freshDb();
    enableUser(db, USER_A);
    seen(db, USER_A);
    const batch = (fail: boolean) =>
      db.transaction(() => {
        for (let i = 1; i <= 5; i++) writeAll(db, USER_A, i);
        if (fail) throw new Error("import interrupted");
      })();
    expect(() => batch(true)).toThrow("import interrupted");
    expect(marks(db)).toEqual([]);
    expect(db.prepare("SELECT COUNT(*) AS n FROM messages").get()).toEqual({ n: 0 });
    batch(false);
    expect(marks(db)).toHaveLength(10);
    db.close();
  });

  it("C-LIFE the scope triggers are created at turn-on, dropped when the last user turns off, and recreated by the pass self-check", () => {
    const db = freshDb({ triggers: false });
    applyCloudSyncTriggerRule(db);
    expect(scopeTriggerNames(db)).toEqual([]);
    enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-11-01T00:00:00.000Z" });
    expect(scopeTriggerNames(db)).toEqual(ALL_SCOPE);
    db.exec("DROP TRIGGER trg_cloud_sync_scope_email_insert");
    expect(repairCloudSyncTriggersIfMissing(db)).toBe(1);
    expect(scopeTriggerNames(db)).toEqual(ALL_SCOPE);
    disableForUser(db, PROJECT, USER_A, false);
    expect(scopeTriggerNames(db)).toEqual([]);
    db.close();
  });

  it("C-NOCHG-1 the 31 deal-path triggers are byte-for-byte those of c67c4664d (names and SQL)", () => {
    const deal = CLOUD_SYNC_TRIGGERS.filter((t) => !SCOPE_TRIGGERS.includes(t));
    expect(deal).toHaveLength(31);
    const digest = crypto
      .createHash("sha256")
      .update(deal.map((t) => `${t.name}\n${t.table}\n${t.sql}`).join("\n--\n"))
      .digest("hex");
    // computed from CLOUD_SYNC_TRIGGERS at c67c4664d (the base of this branch), same expression
    expect(digest).toBe(BASE_DEAL_TRIGGERS_SHA256);
  });
});

/** sha256 over name, table and SQL of the 31 CLOUD_SYNC_TRIGGERS at c67c4664d (see C-NOCHG-1). */
const BASE_DEAL_TRIGGERS_SHA256 = "23918a5c1871264e504808c0d0cd2a53c73830d51c92ffdb78f1504e6768680d";

describe(`Keepr Cloud "all" level: the three clears (BACKLOG-4271 S3-C, C-OFF-3 with edit E4) [${DRIVER}]`, () => {
  const D1 = dealId(42711);
  const D2 = dealId(42712);

  function scopeRows(db: TestDb): { state: string[]; seen: string[]; dirty: string[]; dealDirty: string[] } {
    const col = (sql: string) => (db.prepare(sql).all() as Array<{ k: string }>).map((r) => r.k);
    return {
      state: col("SELECT project_ref || '/' || owner_user_id AS k FROM cloud_sync_scope_state ORDER BY k"),
      seen: col("SELECT project_ref || '/' || owner_user_id AS k FROM cloud_sync_scope_seen ORDER BY k"),
      dirty: col("SELECT owner_user_id AS k FROM cloud_sync_scope_dirty ORDER BY k"),
      dealDirty: col("SELECT transaction_id AS k FROM cloud_sync_dirty ORDER BY k"),
    };
  }

  /** A and B under PROJECT, A under OTHER_PROJECT; one mark each for A and B; two deal marks; nobody enabled. */
  function fixture(): TestDb {
    const db = freshDb({ triggers: false });
    insertDeal(db, D1, USER_A);
    insertDeal(db, D2, USER_B);
    const state = db.prepare(
      "INSERT INTO cloud_sync_scope_state (project_ref, owner_user_id, channel_kind, wire_id, local_row_id, msg_at, updated_at) VALUES (?, ?, ?, ?, ?, '2026-10-01T09:00:00.000Z', '2026-12-06T00:00:00.000Z')",
    );
    const mark = db.prepare(
      "INSERT INTO cloud_sync_scope_dirty (owner_user_id, source_table, local_row_id, generation, marked_at) VALUES (?, 'messages', ?, 1, '2026-12-06T00:00:00.000Z')",
    );
    for (const [project, user, n] of [
      [PROJECT, USER_A, 1],
      [PROJECT, USER_B, 2],
      [OTHER_PROJECT, USER_A, 3],
    ] as const) {
      state.run(project, user, "text", `guid-${n}`, T(n));
      seen(db, user, project);
    }
    mark.run(USER_A, T(1));
    mark.run(USER_B, T(2));
    db.prepare("INSERT INTO cloud_sync_dirty (transaction_id, generation, marked_at) VALUES (?, 1, '2026-12-06T00:00:00.000Z')").run(D1);
    db.prepare("INSERT INTO cloud_sync_dirty (transaction_id, generation, marked_at) VALUES (?, 1, '2026-12-06T00:00:00.000Z')").run(D2);
    return db;
  }

  it("fixture: every table holds the rows each arm below expects to see removed or kept", () => {
    const db = fixture();
    expect(scopeRows(db)).toEqual({
      state: [`${OTHER_PROJECT}/${USER_A}`, `${PROJECT}/${USER_A}`, `${PROJECT}/${USER_B}`],
      seen: [`${OTHER_PROJECT}/${USER_A}`, `${PROJECT}/${USER_A}`, `${PROJECT}/${USER_B}`],
      dirty: [USER_A, USER_B],
      dealDirty: [D1, D2].sort(),
    });
    db.close();
  });

  it("C-OFF-3 re-bind (another machine): every row of the three tables and every cloud_sync_dirty row go", () => {
    const db = fixture();
    ensureInstall(db, PROJECT, DEVICE_1);
    expect(scopeRows(db).state).toHaveLength(3);
    expect(ensureInstall(db, PROJECT, DEVICE_2).rebound).toBe(true);
    expect(scopeRows(db)).toEqual({ state: [], seen: [], dirty: [], dealDirty: [] });
    db.close();
  });

  it("C-OFF-3 other project, nobody enabled: the other project's records and marker go, this project's stay; every mark and every cloud_sync_dirty row go", () => {
    const db = fixture();
    forgetOtherProjects(db, PROJECT);
    expect(scopeRows(db)).toEqual({
      state: [`${PROJECT}/${USER_A}`, `${PROJECT}/${USER_B}`],
      seen: [`${PROJECT}/${USER_A}`, `${PROJECT}/${USER_B}`],
      dirty: [],
      dealDirty: [],
    });
    db.close();
  });

  it("C-OFF-3 other project, a user still enabled here: the other project's records and marker go; every mark and every cloud_sync_dirty row stay", () => {
    const db = fixture();
    enableUser(db, USER_B, PROJECT);
    forgetOtherProjects(db, PROJECT);
    expect(scopeRows(db)).toEqual({
      state: [`${PROJECT}/${USER_A}`, `${PROJECT}/${USER_B}`],
      seen: [`${PROJECT}/${USER_A}`, `${PROJECT}/${USER_B}`],
      dirty: [USER_A, USER_B],
      dealDirty: [D1, D2].sort(),
    });
    db.close();
  });

  it("C-OFF-3 per user (turn-off): A's records and marker for this project and all of A's marks go; A's other project and everything of B stay", () => {
    const db = fixture();
    clearUserSyncState(db, PROJECT, USER_A);
    expect(scopeRows(db)).toEqual({
      state: [`${OTHER_PROJECT}/${USER_A}`, `${PROJECT}/${USER_B}`],
      seen: [`${OTHER_PROJECT}/${USER_A}`, `${PROJECT}/${USER_B}`],
      dirty: [USER_B],
      dealDirty: [D2],
    });
    db.close();
  });
});

describe(`Keepr Cloud "all" level: the four distrust sites also clear the scope rows (BACKLOG-4271 S3-C fix-up, S1) [${DRIVER}]`, () => {
  const D1 = dealId(42711);
  const D2 = dealId(42712);
  const scope = (db: TestDb) => {
    const col = (sql: string) => (db.prepare(sql).all() as Array<{ k: string }>).map((r) => r.k);
    return {
      state: col("SELECT project_ref || '/' || owner_user_id AS k FROM cloud_sync_scope_state ORDER BY k"),
      seen: col("SELECT project_ref || '/' || owner_user_id AS k FROM cloud_sync_scope_seen ORDER BY k"),
      dirty: col("SELECT owner_user_id AS k FROM cloud_sync_scope_dirty ORDER BY k"),
    };
  };
  /** Same shape as the C-OFF-3 fixture: A and B under PROJECT, A under OTHER_PROJECT, one mark each for A and B. */
  function fixture(): TestDb {
    const db = freshDb({ triggers: false });
    insertDeal(db, D1, USER_A);
    insertDeal(db, D2, USER_B);
    const state = db.prepare(
      "INSERT INTO cloud_sync_scope_state (project_ref, owner_user_id, channel_kind, wire_id, local_row_id, msg_at, updated_at) VALUES (?, ?, ?, ?, ?, '2026-10-01T09:00:00.000Z', '2026-12-06T00:00:00.000Z')",
    );
    for (const [project, user, n] of [
      [PROJECT, USER_A, 1],
      [PROJECT, USER_B, 2],
      [OTHER_PROJECT, USER_A, 3],
    ] as const) {
      state.run(project, user, "text", `guid-${n}`, T(n));
      seen(db, user, project);
    }
    const mark = db.prepare(
      "INSERT INTO cloud_sync_scope_dirty (owner_user_id, source_table, local_row_id, generation, marked_at) VALUES (?, 'messages', ?, 1, '2026-12-06T00:00:00.000Z')",
    );
    mark.run(USER_A, T(1));
    mark.run(USER_B, T(2));
    return db;
  }
  /** What every arm expects: A's rows for PROJECT are gone; A under OTHER_PROJECT and all of B stay. */
  const AFTER_A = {
    state: [`${OTHER_PROJECT}/${USER_A}`, `${PROJECT}/${USER_B}`],
    seen: [`${OTHER_PROJECT}/${USER_A}`, `${PROJECT}/${USER_B}`],
    dirty: [USER_B],
  };
  const DEAL_STATE_SQL = "SELECT COUNT(*) AS n FROM cloud_sync_state WHERE project_ref = ? AND owner_user_id = ?";
  const dealRecord = (db: TestDb) =>
    db
      .prepare(
        "INSERT INTO cloud_sync_state (project_ref, owner_user_id, entity, local_id, transaction_id, cloud_id, content_hash, updated_at) VALUES (?, ?, 'deal', ?, ?, ?, 'h', '2026-12-06T00:00:00.000Z')",
      )
      .run(PROJECT, USER_A, D1, D1, fz(4271, 99));

  it("S1 fresh turn-on (enableForUser): A's scope rows go with A's deal records; A's other project and all of B stay", () => {
    const db = fixture();
    dealRecord(db);
    enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-12-06T00:00:00.000Z" });
    expect((db.prepare(DEAL_STATE_SQL).get(PROJECT, USER_A) as { n: number }).n).toBe(0);
    expect(scope(db)).toEqual(AFTER_A);
    db.close();
  });

  it("S1 reclaim (reclaimInstallForUser): A's scope rows go with A's deal records; A's other project and all of B stay", () => {
    const db = fixture();
    dealRecord(db);
    reclaimInstallForUser(db, PROJECT, USER_A);
    expect((db.prepare(DEAL_STATE_SQL).get(PROJECT, USER_A) as { n: number }).n).toBe(0);
    expect(scope(db)).toEqual(AFTER_A);
    db.close();
  });

  it("S1 turned off and on elsewhere (applyAcceptedAt): a changed accepted_at clears A's scope rows; an unchanged one clears nothing", () => {
    const db = fixture();
    dealRecord(db);
    db.prepare("INSERT INTO cloud_sync_settings (project_ref, user_id, enabled, accepted_at) VALUES (?, ?, 1, '2026-12-01T00:00:00.000Z')").run(PROJECT, USER_A);
    const before = scope(db);
    expect(applyAcceptedAt(db, PROJECT, USER_A, "2026-12-01T00:00:00.000Z")).toBe(false);
    expect(scope(db)).toEqual(before);
    expect(applyAcceptedAt(db, PROJECT, USER_A, "2026-12-05T00:00:00.000Z")).toBe(true);
    expect((db.prepare(DEAL_STATE_SQL).get(PROJECT, USER_A) as { n: number }).n).toBe(0);
    expect(scope(db)).toEqual(AFTER_A);
    db.close();
  });

  it("S1 account moved here (applyMoveHere, no reclaim): A's scope rows go; A's other project and all of B stay", () => {
    const db = fixture();
    db.prepare("INSERT INTO cloud_sync_state (project_ref, owner_user_id, entity, local_id, transaction_id, cloud_id, content_hash, updated_at) VALUES (?, ?, 'message', ?, ?, ?, 'h', '2026-12-06T00:00:00.000Z')").run(
      PROJECT,
      USER_A,
      T(1),
      D1,
      fz(4271, 98),
    );
    applyMoveHere(db, PROJECT, USER_A);
    expect((db.prepare(DEAL_STATE_SQL).get(PROJECT, USER_A) as { n: number }).n).toBe(0);
    expect(scope(db)).toEqual(AFTER_A);
    db.close();
  });

  // Atomicity: when the scope clear fails, the existing reset at the same site is rolled back with it. The fixture
  // plants a trigger that aborts any delete of a scope record; its name is outside the trg_cloud_sync_ prefix, so the
  // trigger rule leaves it alone.
  const SITES: Array<[string, (db: TestDb) => void, () => string]> = [
    ["enableForUser", (db) => enableForUser(db, PROJECT, USER_A, { noticeVersion: 1, acceptedAt: "2026-12-06T00:00:00.000Z" }), () => "deal"],
    ["reclaimInstallForUser", (db) => reclaimInstallForUser(db, PROJECT, USER_A), () => "deal"],
    [
      "applyAcceptedAt",
      (db) => {
        db.prepare("INSERT INTO cloud_sync_settings (project_ref, user_id, enabled, accepted_at) VALUES (?, ?, 1, '2026-12-01T00:00:00.000Z')").run(PROJECT, USER_A);
        applyAcceptedAt(db, PROJECT, USER_A, "2026-12-05T00:00:00.000Z");
      },
      () => "deal",
    ],
    ["applyMoveHere", (db) => applyMoveHere(db, PROJECT, USER_A), () => "message"],
  ];
  it.each(SITES)("S1 atomic, %s: a failing scope clear rolls back the deal-record reset and the marks of the same site", (_name, run, entity) => {
    const db = fixture();
    db.prepare(
      "INSERT INTO cloud_sync_state (project_ref, owner_user_id, entity, local_id, transaction_id, cloud_id, content_hash, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'h', '2026-12-06T00:00:00.000Z')",
    ).run(PROJECT, USER_A, entity(), entity() === "deal" ? D1 : T(1), D1, fz(4271, 97));
    db.exec("CREATE TRIGGER boom_4271 BEFORE DELETE ON cloud_sync_scope_dirty BEGIN SELECT RAISE(ABORT, 'boom-4271'); END");
    const scopeBefore = scope(db);
    const dirtyBefore = db.prepare("SELECT COUNT(*) AS n FROM cloud_sync_dirty").get() as { n: number };
    expect(() => run(db)).toThrow(/boom-4271/);
    expect((db.prepare(DEAL_STATE_SQL).get(PROJECT, USER_A) as { n: number }).n).toBe(1);
    expect(scope(db)).toEqual(scopeBefore);
    expect(db.prepare("SELECT COUNT(*) AS n FROM cloud_sync_dirty").get()).toEqual(dirtyBefore);
    db.close();
  });
});
