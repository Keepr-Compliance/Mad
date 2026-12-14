/**
 * @jest-environment node
 *
 * BACKLOG-4271 S3-D-1 — the "all" level's local database half (selection, transitions, records, sweeps, restore).
 * Texts and e-mails are written with the producers' own statements (helpers/messageFixtures.ts). Every producer of
 * sent_at / received_at writes `toISOString()` or NULL (build note: Mac import, iPhone sync, Google Messages, the removed
 * Android companion, e-mail sync); rows in any other shape are a DEFENSIVE guard (no producer; parseDbTimestamp,
 * electron/utils/dbTimestamp.ts:75, would still read them). Ids are all-zero-style; addresses use example.test.
 *
 *   C-SEL-1/2   own rows only; window edges ± 1 s per channel; producer formats + defensive shapes
 *   C-SEL-NULL  no date / an unreadable date: never selected, its mark dropped (never retried)
 *   C-PAR-1     deal path and scope path give the same content and wire id; a legacy messages row with
 *               channel='email' is channel_kind 'email' on BOTH paths (absolute)
 *   C-LVL-1     the transition to "all" marks once; again after a move here; the 10^5-row time is recorded
 *   C-GATE-D1a  the transition to "deal" empties this owner's marks
 *   C-GATE-D1b  a mark written after that, at level "deal" → no send
 *   C-MARK-1    a change during the upload keeps the mark
 *   C-HOLD-1    a refusal never hides a live copy: a later local delete still finds it for a tombstone
 *   C-SWEEP-1   owner change and a delete with the triggers dropped are found by the record-vs-row sweep (EXPLAIN)
 *   C-PLAN-2    a force re-import (same external_id, new row id) keeps the record: no tombstone
 *   C-PLAN-2e   e-mail Force Re-cache: old keys tombstoned first (D-2), new keys sent after, none left live
 *   C-LVL-3     lower then raise between passes: every in-window copy re-sent (hashes forgotten, gap → reconcile)
 *   C-RESTORE-1 the restore reset empties the scope tables and the generation and reconcile rows
 *   C-RESTORE-2 the restore reset deletes the deal message reconcile marker (SF-1)
 */
import { DRIVER, type TestDb } from "./helpers/sqlite";
import { enableUser, freshDb, insertDeal, dealId, PROJECT, USER_A, USER_B } from "./helpers/fixtures";
import { addEmail, addText, fz, linkEmail, linkText } from "./helpers/messageFixtures";
import { DEVICE_1 } from "./helpers/engine";
import { prepareEmailInsert } from "../../db/emailSyncSql";
import { prepareInsertMessage } from "../../db/messageImportForceSql";
import { selectDealMessages, writeReconcileMarker, readReconcileMarker } from "../../db/cloudSyncMessagesDb";
import { prepareRestoredFile, resetSyncStateAfterRestore, restoreTimeMs } from "../../db/cloudSyncTriggers";
import { applyMoveHere, ensureInstall } from "../../db/cloudSyncDbService";
import { SCOPE_GENERATION_ID } from "../../db/cloudSyncScopeSql";
import { UPSERT_SWITCH_VALUE_SQL } from "../../db/cloudSyncSql";
import {
  SCOPE_RECORD_VS_ROW_SQL,
  applyScopeReconcile,
  applyScopeToAll,
  applyScopeToDeal,
  applyScopeTombstoneAnswer,
  applyScopeUpsertAnswer,
  clearScopeMarks,
  readScopeGeneration,
  readScopeMarks,
  readScopeReconcileMarker,
  reresolveByWireId,
  repointScopeRecord,
  resolveScopeMarks,
  scopeAgeCandidates,
  scopeRecordsByKey,
  scopeRecordsOf,
  scopeRecordsWithoutRow,
  selectScopeRows,
  type ScopeMark,
} from "../../db/cloudSyncScopeMessagesDb";
import { projectMessageContent } from "../messageProjection";
import {
  FutureHolds,
  agedRecords,
  planScopeReconcile,
  planScopeStep,
  scopeGenerationGap,
  scopeKey,
  scopeVerdict,
  type ScopeRow,
  type ScopeWindow,
} from "../scopeMessages";
import { DAY_MS } from "../scopeContract";
import { parseState, type ServerState } from "../stateReader";

const NOW = new Date("2026-12-09T12:00:00.000Z");
const W: ScopeWindow = { nowMs: NOW.getTime(), textDays: 46, emailDays: 30 };
const iso = (ms: number) => new Date(ms).toISOString();
const T = (n: number) => fz(4271, n);
const E = (n: number) => fz(4272, n);
const C = (n: number) => fz(4273, n);

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const raw = (db: TestDb) => db as any;

/** The e-mail sync insert with every field the caller controls (emailSyncSql.ts:98-124). */
function emailRow(db: TestDb, id: string, o: { user?: string; ext?: string; sentAt?: string | null; receivedAt?: string | null } = {}): void {
  prepareEmailInsert(raw(db), { mode: "live" }).run(
    id, o.user ?? USER_A, o.ext ?? `ext-${id}`, "gmail", "acct-1", "inbound", "Inspection report", "The report is attached.", null,
    "agent@example.test", "buyer@example.test", null, null, `gth-${id}`, null, null,
    o.sentAt === undefined ? iso(NOW.getTime() - DAY_MS) : o.sentAt, o.receivedAt === undefined ? null : o.receivedAt,
    0, 0, null, null, null, null, "filter", null, 1,
  );
}

/** A messages row written with the importer's statement (messageImportForceSql.ts:198-206), any channel. */
function messageRow(db: TestDb, id: string, o: { user?: string; channel?: string; ext?: string | null; sentAt?: string | null; thread?: string | null } = {}): void {
  prepareInsertMessage(raw(db), { mode: "delta" }).run(
    id, o.user ?? USER_A, o.channel ?? "imessage", o.ext === undefined ? `guid-${id}` : o.ext, "inbound", "See you at the closing",
    JSON.stringify({ from: "+15555550101", to: ["me"] }), "15555550101", o.thread === undefined ? "macos-chat-1" : o.thread,
    o.sentAt === undefined ? iso(NOW.getTime() - DAY_MS) : o.sentAt, 0, "text", JSON.stringify({ source: "macos_messages" }), null, null,
  );
}

function allState(o: Record<string, unknown> = {}): ServerState {
  const r = parseState({
    kind: "ok",
    body: {
      schema_version: 1, user_id: USER_A, licensed: true, entitled: true, reason: null,
      settings: { enabled: true, notice_version: 1, accepted_at: "2026-11-01T00:00:00.000Z", message_scope: "all", scope_text_days: 46, scope_email_days: 30, scope_generation: 2, message_scope_available: true, purge_pending: false, ...o },
      current_notice_version: 1, active_install_id: null, switches: { one_computer: false, messages_upload: true },
    },
  });
  if (r.kind !== "state") throw new Error("state");
  return r.state;
}

const marks = (db: TestDb, owner = USER_A) =>
  (db.prepare("SELECT source_table, local_row_id, generation FROM cloud_sync_scope_dirty WHERE owner_user_id = ? ORDER BY source_table, local_row_id").all(owner) as Array<{ source_table: string; local_row_id: string; generation: number }>);

/** Records the answers to `rows` as the writer would accept them (applied, cloud id per row). */
function accept(db: TestDb, rows: ScopeRow[], gens: Map<string, number> = new Map(), owner = USER_A): void {
  applyScopeUpsertAnswer(db, PROJECT, owner, { accepted: rows.map((r, i) => ({ row: r, cloudId: C(1000 + i + Math.floor(Math.random() * 1e6)), markGeneration: gens.get(r.key) ?? null })), dropMark: [] }, NOW);
}

function setup(): TestDb {
  const db = freshDb();
  ensureInstall(db, PROJECT, DEVICE_1, NOW);
  enableUser(db, USER_A);
  enableUser(db, USER_B);
  return db;
}

describe(`Keepr Cloud "all" level, local half (BACKLOG-4271 S3-D-1) [${DRIVER}]`, () => {
  it("C-SEL-1: only the owner's own texts and e-mails; the window edges ± 1 s on each channel", () => {
    const db = setup();
    const textStart = NOW.getTime() - W.textDays * DAY_MS;
    const emailStart = NOW.getTime() - W.emailDays * DAY_MS;
    messageRow(db, T(1), { sentAt: iso(textStart - 1000) });
    messageRow(db, T(2), { sentAt: iso(textStart) });
    messageRow(db, T(3), { sentAt: iso(textStart + 1000) });
    emailRow(db, E(1), { sentAt: iso(emailStart - 1000) });
    emailRow(db, E(2), { sentAt: iso(emailStart) });
    emailRow(db, E(3), { sentAt: iso(emailStart + 1000) });
    messageRow(db, T(9), { user: USER_B });
    emailRow(db, E(9), { user: USER_B });
    const got = selectScopeRows(db, USER_A, W).map((r) => r.localRowId).sort();
    expect(got).toEqual([E(2), E(3), T(2), T(3)].sort());
    expect(selectScopeRows(db, USER_B, W).map((r) => r.localRowId).sort()).toEqual([E(9), T(9)].sort());
  });

  it("C-SEL-2: producer format (toISOString), received_at when sent_at is absent, the extended-year shape, and defensive non-ISO shapes", () => {
    const db = setup();
    const inside = NOW.getTime() - 5 * DAY_MS;
    messageRow(db, T(11), { sentAt: iso(inside) }); // every producer
    emailRow(db, E(11), { sentAt: null, receivedAt: iso(inside) }); // e-mail with only a receive time
    messageRow(db, T(12), { sentAt: "+010000-01-01T00:00:00.000Z" }); // toISOString of a year past 9999: no date
    // DEFENSIVE (no producer writes these; parseDbTimestamp reads them):
    messageRow(db, T(13), { sentAt: " " + iso(inside) }); // leading space: sorts below every ISO string
    messageRow(db, T(14), { sentAt: "2026-12-04 12:00:00" }); // SQLite CURRENT_TIMESTAMP shape (UTC)
    messageRow(db, T(15), { sentAt: "Fri, 04 Dec 2026 12:00:00 GMT" });
    messageRow(db, T(16), { sentAt: " 2020-01-01T00:00:00.000Z" }); // defensive, but outside the window
    const got = selectScopeRows(db, USER_A, W);
    expect(got.map((r) => r.localRowId).sort()).toEqual([E(11), T(11), T(13), T(14), T(15)].sort());
    const t14 = got.find((r) => r.localRowId === T(14)) as ScopeRow;
    expect(t14.content.sent_at).toBe("2026-12-04T12:00:00.000Z");
  });

  it("C-SEL-NULL: no date or an unreadable date is never selected, and a mark on it is dropped, not retried", () => {
    const db = setup();
    messageRow(db, T(21), { sentAt: null });
    messageRow(db, T(22), { sentAt: "not a date" });
    expect(selectScopeRows(db, USER_A, W)).toEqual([]);
    applyScopeToAll(db, PROJECT, USER_A, W, NOW);
    const m = readScopeMarks(db, USER_A, 100);
    const resolved = resolveScopeMarks(db, USER_A, m);
    const noDate = resolved.rows.filter((x) => x.row && scopeVerdict(x.row, W) === "no_date").map((x) => x.mark);
    expect(noDate.map((x) => x.localRowId).sort()).toEqual([T(22)]); // T(21) (NULL) is not even marked
    clearScopeMarks(db, USER_A, noDate);
    expect(marks(db)).toEqual([]);
  });

  it("C-PAR-1: the deal path and the scope path send the same content and wire id; a legacy messages row with channel='email' is an e-mail on both", () => {
    const db = setup();
    const deal = dealId(4271);
    insertDeal(db, deal);
    addText(db, T(31), { externalId: "guid-par-1", sentAt: iso(NOW.getTime() - DAY_MS) });
    addEmail(db, E(31), { sentAt: iso(NOW.getTime() - DAY_MS) });
    // The v76-era row shape (migrationV76Sql.ts:19-24): a `messages` row with channel 'email', written by the
    // importer's statement (the column list every messages writer shares).
    messageRow(db, T(32), { channel: "email", ext: "legacy-email-1", thread: null });
    linkText(db, C(1), deal, T(31));
    linkEmail(db, C(2), deal, E(31));
    linkText(db, C(3), deal, T(32));
    const dealSide = selectDealMessages(db, deal);
    const scopeSide = selectScopeRows(db, USER_A, W);
    expect(dealSide).toHaveLength(3);
    for (const d of dealSide) {
      const s = scopeSide.find((x) => x.wireId === d.wireId && x.channelKind === d.channelKind);
      expect(s).toBeDefined();
      expect((s as ScopeRow).content).toEqual(projectMessageContent(d));
    }
    const legacyDeal = dealSide.find((d) => d.row.message_row_id === T(32));
    const legacyScope = scopeSide.find((s) => s.localRowId === T(32));
    expect(legacyDeal?.channelKind).toBe("email");
    expect(legacyScope?.channelKind).toBe("email");
    expect(legacyScope?.content.channel).toBe("email");
  });

  it("C-LVL-1: the transition to 'all' marks every in-window row once; a repeat marks nothing; after a move here it marks again; 10^5 rows timed", () => {
    const db = setup();
    messageRow(db, T(41));
    emailRow(db, E(41));
    messageRow(db, T(42), { sentAt: iso(NOW.getTime() - 400 * DAY_MS) }); // far outside: the pre-filter skips it
    expect(applyScopeToAll(db, PROJECT, USER_A, W, NOW)).toBe(2);
    expect(marks(db).map((m) => [m.local_row_id, m.generation])).toEqual([[E(41), 1], [T(41), 1]]);
    expect(applyScopeToAll(db, PROJECT, USER_A, W, NOW)).toBe(0);
    expect(marks(db).map((m) => m.generation)).toEqual([1, 1]);
    clearScopeMarks(db, USER_A, marks(db).map((m) => ({ sourceTable: m.source_table as "messages", localRowId: m.local_row_id, generation: m.generation })));
    applyMoveHere(db, PROJECT, USER_A, NOW);
    expect(applyScopeToAll(db, PROJECT, USER_A, W, NOW)).toBe(2);

    const big = setup();
    const ins = prepareInsertMessage(raw(big), { mode: "delta" });
    big.transaction(() => {
      for (let i = 0; i < 100_000; i++) {
        ins.run(`m-${i}`, USER_A, "sms", `g-${i}`, "inbound", "x", "{}", "1", "t", iso(NOW.getTime() - (i % 40) * DAY_MS), 0, "text", "{}", null, null);
      }
    })();
    const t0 = Date.now();
    const n = applyScopeToAll(big, PROJECT, USER_A, W, NOW);
    const ms = Date.now() - t0;
    process.stderr.write(`[C-LVL-1] transition mark of ${n} rows took ${ms} ms on ${DRIVER}\n`); // recorded, not asserted (SF-5)
    expect(n).toBe(100_000);
  });

  it("C-GATE-D1a/b: the transition to 'deal' empties this owner's marks only; a mark written afterwards at 'deal' is never sent", () => {
    const db = setup();
    messageRow(db, T(51));
    messageRow(db, T(52), { user: USER_B });
    applyScopeToAll(db, PROJECT, USER_A, W, NOW);
    applyScopeToAll(db, PROJECT, USER_B, W, NOW);
    expect(marks(db, USER_A)).toHaveLength(1);
    expect(applyScopeToDeal(db, PROJECT, USER_A)).toBe(true);
    expect(marks(db, USER_A)).toEqual([]);
    expect(marks(db, USER_B)).toHaveLength(1);
    // A mark that appears after the transition (any writer) at level 'deal':
    db.prepare("INSERT INTO cloud_sync_scope_dirty (owner_user_id, source_table, local_row_id, generation, marked_at) VALUES (?, 'messages', ?, 1, ?)").run(USER_A, T(51), iso(NOW.getTime()));
    const resolved = resolveScopeMarks(db, USER_A, readScopeMarks(db, USER_A, 100));
    const marked = resolved.rows.filter((x) => x.row).map((x) => ({ row: x.row as ScopeRow, record: null, markGeneration: x.mark.generation }));
    expect(marked).toHaveLength(1);
    const plan = planScopeStep({ state: allState({ message_scope: "deal", scope_text_days: null, scope_email_days: null }), nowMs: W.nowMs, marked, deletes: [], holds: new FutureHolds(), batchRows: 500, backoffBlocked: false });
    expect(plan.sends).toBeNull();
    // The gate itself refused (a real answer at 'deal' also has no window days, a second, separate guard).
    expect(plan.why).toBe("gate");
  });

  it("C-MARK-1: a change during the upload (re-mark between read and answer) keeps the mark; an unchanged one is cleared", () => {
    const db = setup();
    messageRow(db, T(61));
    messageRow(db, T(62));
    applyScopeToAll(db, PROJECT, USER_A, W, NOW);
    const read = readScopeMarks(db, USER_A, 100);
    const rows = resolveScopeMarks(db, USER_A, read).rows.map((x) => x.row as ScopeRow);
    db.prepare("UPDATE messages SET body_text = 'Changed' WHERE id = ?").run(T(61)); // the trigger re-marks (generation 2)
    accept(db, rows, new Map(read.map((m) => [rows.find((r) => r.localRowId === m.localRowId)?.key as string, m.generation])));
    expect(marks(db).map((m) => [m.local_row_id, m.generation])).toEqual([[T(61), 2]]);
    expect(scopeRecordsOf(db, PROJECT, USER_A)).toHaveLength(2);
  });

  it("C-HOLD-1: a refusal never hides a live copy — the record keeps its cloud id, and a later delete still finds it", () => {
    const db = setup();
    messageRow(db, T(71));
    const [r] = selectScopeRows(db, USER_A, W);
    accept(db, [r]);
    const cloudId = scopeRecordsOf(db, PROJECT, USER_A)[0].cloudId;
    applyScopeUpsertAnswer(db, PROJECT, USER_A, { accepted: [], dropMark: [{ row: r, reason: "invalid_value", markGeneration: null }] }, NOW);
    const after = scopeRecordsOf(db, PROJECT, USER_A)[0];
    expect([after.removed, after.cloudId]).toEqual([false, cloudId]);
    db.prepare("DELETE FROM messages WHERE id = ?").run(T(71));
    expect(scopeRecordsWithoutRow(db, PROJECT, USER_A).map((x) => x.cloudId)).toEqual([cloudId]);
  });

  it("C-SWEEP-1: an owner change and a delete with the triggers dropped are found by the record-vs-row sweep; EXPLAIN at 40,000 records", () => {
    const db = setup();
    messageRow(db, T(81));
    emailRow(db, E(81));
    messageRow(db, T(82));
    accept(db, selectScopeRows(db, USER_A, W));
    db.prepare("UPDATE messages SET user_id = ? WHERE id = ?").run(USER_B, T(81));
    db.exec("DROP TRIGGER IF EXISTS trg_cloud_sync_scope_email_delete");
    db.prepare("DELETE FROM emails WHERE id = ?").run(E(81));
    expect(scopeRecordsWithoutRow(db, PROJECT, USER_A).map((r) => r.localRowId).sort()).toEqual([E(81), T(81)].sort());

    const big = setup();
    const ins = big.prepare(
      `INSERT INTO cloud_sync_scope_state (project_ref, owner_user_id, channel_kind, wire_id, local_row_id, cloud_id, content_hash, hash_version, msg_at, removed, last_status, updated_at)
       VALUES (?, ?, 'text', ?, ?, ?, NULL, 1, ?, 0, 'saved', ?)`,
    );
    const ms = big.prepare("INSERT INTO messages (id, user_id, channel, sent_at) VALUES (?, ?, 'sms', ?)");
    big.transaction(() => {
      for (let i = 0; i < 40_000; i++) {
        ins.run(PROJECT, USER_A, `w-${i}`, `m-${i}`, `c-${i}`, iso(NOW.getTime()), iso(NOW.getTime()));
        if (i % 100 !== 0) ms.run(`m-${i}`, USER_A, iso(NOW.getTime()));
      }
    })();
    const plan = big.prepare(`EXPLAIN QUERY PLAN ${SCOPE_RECORD_VS_ROW_SQL}`).all(PROJECT, USER_A) as Array<{ detail: string }>;
    const t0 = Date.now();
    const found = scopeRecordsWithoutRow(big, PROJECT, USER_A).length;
    process.stderr.write(`[C-SWEEP-1] ${DRIVER}: ${found} of 40000 in ${Date.now() - t0} ms; plan: ${plan.map((p) => p.detail).join(" | ")}\n`);
    expect(found).toBe(400);
    expect(plan.map((p) => p.detail).join(" ")).not.toMatch(/SCAN m\b|SCAN messages\b|SCAN e\b|SCAN emails\b/);
  });

  it("C-PLAN-2: a force re-import (delete + insert with the same external_id and a new row id) keeps the record: re-resolved, no tombstone, nothing to send", () => {
    const db = setup();
    messageRow(db, T(91), { ext: "guid-force-1" });
    applyScopeToAll(db, PROJECT, USER_A, W, NOW);
    const first = resolveScopeMarks(db, USER_A, readScopeMarks(db, USER_A, 100));
    accept(db, first.rows.map((x) => x.row as ScopeRow), new Map(first.rows.map((x) => [(x.row as ScopeRow).key, x.mark.generation])));
    db.prepare("DELETE FROM messages WHERE id = ?").run(T(91));
    messageRow(db, T(92), { ext: "guid-force-1" });
    const res = resolveScopeMarks(db, USER_A, readScopeMarks(db, USER_A, 100));
    expect(res.gone.map((g) => g.localRowId)).toEqual([T(91)]);
    const orphanRecs = scopeRecordsWithoutRow(db, PROJECT, USER_A);
    expect(orphanRecs).toHaveLength(1);
    const to = reresolveByWireId(db, USER_A, orphanRecs[0]);
    expect(to).toEqual({ sourceTable: "messages", localRowId: T(92) });
    repointScopeRecord(db, PROJECT, USER_A, orphanRecs[0], to as { sourceTable: "messages"; localRowId: string }, NOW);
    clearScopeMarks(db, USER_A, res.gone);
    expect(scopeRecordsWithoutRow(db, PROJECT, USER_A)).toEqual([]);
    const again = resolveScopeMarks(db, USER_A, readScopeMarks(db, USER_A, 100)).rows.filter((x) => x.row?.localRowId === T(92));
    const recs = scopeRecordsByKey(db, PROJECT, USER_A, again.map((x) => ({ channelKind: (x.row as ScopeRow).channelKind, wireId: (x.row as ScopeRow).wireId })));
    const plan = planScopeStep({
      state: allState(), nowMs: W.nowMs, holds: new FutureHolds(), batchRows: 500, backoffBlocked: false, deletes: [],
      marked: again.map((x) => ({ row: x.row as ScopeRow, record: recs.get((x.row as ScopeRow).key) ?? null, markGeneration: x.mark.generation })),
    });
    expect(plan.sends?.batches.flat()).toEqual([]);
  });

  it("C-PLAN-2e: e-mail Force Re-cache of 3 deal-less e-mails → 3 tombstones of the old keys first, the 3 new keys sent only after; the deal e-mail keeps its id", () => {
    const db = setup();
    const deal = dealId(4272);
    insertDeal(db, deal);
    for (const n of [1, 2, 3]) emailRow(db, E(100 + n), { ext: `provider-${n}` });
    emailRow(db, E(104), { ext: "provider-4" });
    linkEmail(db, C(4), deal, E(104));
    applyScopeToAll(db, PROJECT, USER_A, W, NOW);
    const first = resolveScopeMarks(db, USER_A, readScopeMarks(db, USER_A, 100));
    accept(db, first.rows.map((x) => x.row as ScopeRow), new Map(first.rows.map((x) => [(x.row as ScopeRow).key, x.mark.generation])));
    const oldIds = new Map(scopeRecordsOf(db, PROJECT, USER_A).map((r) => [r.localRowId, r.cloudId as string]));
    // Re-cache: every unprotected (deal-less) e-mail deleted, re-inserted with a NEW emails.id, same provider id.
    for (const n of [1, 2, 3]) db.prepare("DELETE FROM emails WHERE id = ?").run(E(100 + n));
    for (const n of [1, 2, 3]) emailRow(db, E(200 + n), { ext: `provider-${n}` });
    const res = resolveScopeMarks(db, USER_A, readScopeMarks(db, USER_A, 100));
    const deletes: string[] = [];
    for (const rec of scopeRecordsWithoutRow(db, PROJECT, USER_A)) {
      expect(reresolveByWireId(db, USER_A, rec)).toBeNull(); // the e-mail wire id is emails.id: never re-resolved
      deletes.push(rec.cloudId as string);
    }
    expect(deletes.sort()).toEqual([1, 2, 3].map((n) => oldIds.get(E(100 + n)) as string).sort());
    const marked = res.rows.map((x) => ({ row: x.row as ScopeRow, record: null, markGeneration: x.mark.generation }));
    const before = planScopeStep({ state: allState(), nowMs: W.nowMs, marked, deletes, holds: new FutureHolds(), batchRows: 500, backoffBlocked: false });
    expect(before.tombstones.calls.flat().sort()).toEqual([...deletes].sort());
    expect(before.sends).toBeNull(); // D-2: never the new copy while the old one is still online
    applyScopeTombstoneAnswer(db, PROJECT, USER_A, deletes.map((id) => ({ cloudId: id, mark: null })), NOW);
    const after = planScopeStep({ state: allState(), nowMs: W.nowMs, marked, deletes: [], holds: new FutureHolds(), batchRows: 500, backoffBlocked: false });
    const sent = after.sends?.batches.flat() ?? [];
    expect(sent.map((r) => r.localRowId).sort()).toEqual([E(201), E(202), E(203)]);
    accept(db, sent);
    const live = scopeRecordsOf(db, PROJECT, USER_A).filter((r) => !r.removed).map((r) => r.localRowId).sort();
    expect(live).toEqual([E(104), E(201), E(202), E(203)]);
    expect(scopeRecordsOf(db, PROJECT, USER_A).find((r) => r.localRowId === E(104))?.cloudId).toBe(oldIds.get(E(104)));
  });

  it("C-LVL-3: lower then raise (generation +2) between two passes: hashes forgotten, the gap reconciles, every stale in-window copy is marked to re-send", () => {
    const db = setup();
    messageRow(db, T(121));
    emailRow(db, E(121));
    applyScopeToAll(db, PROJECT, USER_A, W, NOW);
    const first = resolveScopeMarks(db, USER_A, readScopeMarks(db, USER_A, 100));
    accept(db, first.rows.map((x) => x.row as ScopeRow), new Map(first.rows.map((x) => [(x.row as ScopeRow).key, x.mark.generation])));
    expect(applyScopeReconcile(db, PROJECT, USER_A, { generation: null, marker: null }, { adopt: [], forgetHash: [], mark: [], removedLocally: [], generation: 2, marker: "ok" }, NOW)).toBe(true);
    applyScopeToDeal(db, PROJECT, USER_A); // pass 1 sees 'deal'
    expect(applyScopeToAll(db, PROJECT, USER_A, W, NOW)).toBe(2); // pass 2 sees 'all' again (generation 4)
    expect(scopeRecordsOf(db, PROJECT, USER_A).every((r) => r.contentHash === null && !r.removed)).toBe(true);
    expect(readScopeGeneration(db, PROJECT, USER_A)).toBe(2); // not written by the transition
    expect(scopeGenerationGap(readScopeGeneration(db, PROJECT, USER_A), 4)).toBe(true);
    // The server lists both copies as stale (written before the latest raise).
    const recs = scopeRecordsOf(db, PROJECT, USER_A);
    const rows = selectScopeRows(db, USER_A, W);
    const local = new Map(rows.map((r) => [r.key, { sourceTable: r.sourceTable, localRowId: r.localRowId, selected: true, msgAt: iso(r.msgAtMs as number) }]));
    const listed = recs.map((r) => ({ cloudId: r.cloudId as string, channelKind: r.channelKind, localId: r.wireId, contentHash: "c".repeat(64), removed: true }));
    const p = planScopeReconcile(listed, recs, local, { orphanDeletesAllowed: true });
    expect(p.mark.map((m) => m.localRowId).sort()).toEqual([E(121), T(121)].sort());
    expect(p.orphanTombstones).toEqual([]);
  });

  it("ageing: live records past each channel's window are the sweep's candidates (index superset, contract decides)", () => {
    const db = setup();
    const at = (n: number, kind: "text" | "email", msAgo: number) =>
      db
        .prepare(
          `INSERT INTO cloud_sync_scope_state (project_ref, owner_user_id, channel_kind, wire_id, local_row_id, cloud_id, content_hash, hash_version, msg_at, removed, last_status, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, 'h', 1, ?, 0, 'saved', ?)`,
        )
        .run(PROJECT, USER_A, kind, `w-${n}`, `r-${n}`, `c-${n}`, iso(NOW.getTime() - msAgo), iso(NOW.getTime()));
    at(1, "text", W.textDays * DAY_MS + 1000);
    at(2, "text", W.textDays * DAY_MS - 1000);
    at(3, "email", W.emailDays * DAY_MS + 1000);
    at(4, "email", W.emailDays * DAY_MS - 1000);
    at(5, "text", W.emailDays * DAY_MS + 1000); // a text inside its own (longer) window
    const aged = agedRecords(
      scopeAgeCandidates(db, PROJECT, USER_A, W).map((r) => ({ ...r, channel_kind: r.channelKind, msg_at: r.msgAt })),
      W,
    ).map((r) => r.wireId);
    expect(aged.sort()).toEqual(["w-1", "w-3"]);
  });

  it("C-RESTORE-1 / C-RESTORE-2: the restore reset empties the scope tables, the generation and scope reconcile rows, and deletes the deal message reconcile marker", () => {
    const db = setup();
    messageRow(db, T(131));
    applyScopeToAll(db, PROJECT, USER_A, W, NOW);
    accept(db, selectScopeRows(db, USER_A, W));
    applyScopeReconcile(db, PROJECT, USER_A, { generation: null, marker: null }, { adopt: [], forgetHash: [], mark: [], removedLocally: [], generation: 3, marker: "ok" }, NOW);
    writeReconcileMarker(db, PROJECT, USER_A, { status: "ok", failures: 0, at: iso(NOW.getTime()) });
    expect([readScopeGeneration(db, PROJECT, USER_A), readScopeReconcileMarker(db, PROJECT, USER_A)?.status, readReconcileMarker(db, PROJECT, USER_A)?.status]).toEqual([3, "ok", "ok"]);
    expect(resetSyncStateAfterRestore(db, NOW)).toBe(true);
    for (const t of ["cloud_sync_scope_dirty", "cloud_sync_scope_state", "cloud_sync_scope_seen"]) {
      expect([t, (db.prepare(`SELECT COUNT(*) AS n FROM ${t}`).get() as { n: number }).n]).toEqual([t, 0]);
    }
    expect(readScopeGeneration(db, PROJECT, USER_A)).toBeNull();
    expect(readScopeReconcileMarker(db, PROJECT, USER_A)).toBeNull();
    expect(readReconcileMarker(db, PROJECT, USER_A)).toBeNull(); // C-RESTORE-2 (SF-1): reads as due …
    // … and the row itself is gone (the reset's hash/status clear alone would also make it read as due; this pins
    // the delete line the review found uncontrolled, O2).
    expect((db.prepare("SELECT COUNT(*) AS n FROM cloud_sync_state WHERE entity = 'switch' AND local_id = 'message_reconcile'").get() as { n: number }).n).toBe(0);
    // The next pass at 'all' marks the window again (no marker any more).
    expect(applyScopeToAll(db, PROJECT, USER_A, W, NOW)).toBe(1);
  });

  it("C-RESTORE-3 (review O12): a restore records its time in memory, which the restore guard reads", () => {
    const db = setup();
    const at = new Date("2026-12-09T13:14:15.000Z");
    expect(prepareRestoredFile(db, undefined, at)).toBe(true);
    expect(restoreTimeMs()).toBe(at.getTime());
  });

  it("the reconcile writes are compare-and-set on the generation row: a concurrent change writes nothing", () => {
    const db = setup();
    db.prepare(UPSERT_SWITCH_VALUE_SQL).run(PROJECT, USER_A, SCOPE_GENERATION_ID, null, 5, iso(NOW.getTime()));
    expect(applyScopeReconcile(db, PROJECT, USER_A, { generation: 4, marker: null }, { adopt: [], forgetHash: [], mark: [], removedLocally: [], generation: 6, marker: "ok" }, NOW)).toBe(false);
    expect(readScopeGeneration(db, PROJECT, USER_A)).toBe(5);
    db.prepare("UPDATE cloud_sync_settings SET enabled = 0 WHERE project_ref = ? AND user_id = ?").run(PROJECT, USER_A);
    expect(applyScopeReconcile(db, PROJECT, USER_A, { generation: 5, marker: null }, { adopt: [], forgetHash: [], mark: [], removedLocally: [], generation: 6, marker: "ok" }, NOW)).toBe(false);
  });

  it("tombstone answers: a done id records removed and clears its row's mark at the generation read", () => {
    const db = setup();
    messageRow(db, T(141));
    applyScopeToAll(db, PROJECT, USER_A, W, NOW);
    const [m] = readScopeMarks(db, USER_A, 10) as ScopeMark[];
    accept(db, selectScopeRows(db, USER_A, W));
    const cloudId = scopeRecordsOf(db, PROJECT, USER_A)[0].cloudId as string;
    expect(applyScopeTombstoneAnswer(db, PROJECT, USER_A, [{ cloudId, mark: m }], NOW)).toBe(1);
    expect(scopeRecordsOf(db, PROJECT, USER_A)[0].removed).toBe(true);
    expect(marks(db)).toEqual([]);
    expect(scopeKey("text", "x")).toBe("text|x");
  });
});
