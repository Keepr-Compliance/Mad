/**
 * Keepr Cloud "all" upload level: the desktop's pure rules — BACKLOG-4271 step 3, piece S3-D-1.
 *
 * Every own text and e-mail inside the window goes up at level "all", deal or no deal. This module decides WHAT the
 * pass step does; it makes no server call and writes nothing. The pass step that calls it is S3-D-2's (no caller yet).
 * Every rule that depends on the server (PR #3714) comes from scopeContract.ts.
 *
 * Order inside one pass's scope step (plan R1 §2.3, rev 2 §3, review delta D-2):
 *   1. transitions (to "all": mark the window; to "deal": stop marking) — local, before anything is sent;
 *   2. tombstones (deleted, aged, not selected, lowered, reconcile orphans within the cap and the restore guard);
 *   3. sends — only while NO delete is waiting (D-2), newest message first, within the scope budget.
 * A record changes only from a server answer; a refusal never overwrites one.
 *
 * Logging: nothing here logs. Summaries returned for the step's log carry codes and counts only, never a wire id,
 * subject, body, participant or thread key (C-LOG-1).
 */
import { contentHash, type JsonValue } from "./jcs";
import { projectMessageContent, type MessageContent } from "./messageProjection";
import type { ServerState } from "./stateReader";
import type { CallResult } from "./cloudClient";
import type { SelectedMessage } from "../db/cloudSyncMessagesDb";
import {
  DAY_MS,
  SCOPE_SERVER_MAX_ROWS_PER_CALL,
  SCOPE_TOMBSTONE_DONE_STATUSES,
  SCOPE_TOMBSTONE_IDS_PER_CALL,
  listedCopyReadable,
  scopeDaysFor,
  scopeInWindow,
  scopeIsFuture,
  scopeReasonKind,
  type ScopeReasonKind,
} from "./scopeContract";

/** Bumped when a rule of the scope projection changes; stored on each scope record. Independent of the deal hashes. */
export const SCOPE_HASH_VERSION = 1;

/** Per pass (plan R1 §2.3): 4 upsert calls, 2,000 rows, 32 MB; 4 tombstone calls of at most 1,000 ids. */
export const SCOPE_CALLS_PER_PASS = 4;
export const SCOPE_ROWS_PER_PASS = 2_000;
export const SCOPE_BYTES_PER_PASS = 32 * 1024 * 1024;
/** Desktop bytes per call: well under the server's 16 MB (as the deal path, children.ts). */
export const SCOPE_BYTES_PER_CALL = 8 * 1024 * 1024;
export const SCOPE_TOMBSTONE_CALLS_PER_PASS = 4;
/** MF-9: a statement timeout halves the batch, never below this. */
export const SCOPE_MIN_BATCH_ROWS = 25;
/** MF-5: a row refused future_date waits until desktop now >= its time − 1 day + this. */
export const SCOPE_FUTURE_HOLD_MARGIN_MS = 60 * 60 * 1000;
/** Rev 2 §2: the reconcile's delete cap (the deal reconcile's: RECONCILE_MIN_DELETE_CAP, reconcileDeals.ts). */
export const SCOPE_RECONCILE_MIN_DELETE_CAP = 10;
export const SCOPE_RECONCILE_DELETE_SHARE = 0.1;
/** Review delta D-1: in a restore launch, orphan deletes wait this long after the restore. */
export const SCOPE_RESTORE_DELETE_WAIT_MS = DAY_MS;
export const SCOPE_RECONCILE_INTERVAL_MS = DAY_MS;
export const SCOPE_RECONCILE_BACKOFF_MS = 15 * 60 * 1000;
export const SCOPE_BACKOFF_MAX_MS = 15 * 60 * 1000;

// ---------------------------------------------------------------- the level (rev 2 §3, MF-4, SF-3)

/**
 * Sends run only when THIS pass's state answer says all three. The level is an allow-list (`=== 'all'`): an absent,
 * 'deal' or unknown level sends nothing. Tombstones are not gated by this.
 */
export function scopeSendGate(state: ServerState): boolean {
  return state.scope.level === "all" && state.switches?.messagesUpload === true && state.scope.available === true;
}

export type ScopeTransition = "to_all" | "to_deal" | "none";

/**
 * "To all" = the answer says 'all' AND this owner has no "level all" marker (covers a first raise, a move back and a
 * reclaim: every clear deletes the marker). "To deal" = exactly 'deal' with the marker present. An unknown level
 * changes nothing.
 */
export function scopeTransition(level: string, seenPresent: boolean): ScopeTransition {
  if (level === "all" && !seenPresent) return "to_all";
  if (level === "deal" && seenPresent) return "to_deal";
  return "none";
}

/** Compared by "differs", never "greater" (MF-5 of the S3-A review). No stored value is a gap; no answer is none. */
export function scopeGenerationGap(stored: number | null, answer: number | null): boolean {
  if (answer === null) return false;
  return stored === null || stored !== answer;
}

// ---------------------------------------------------------------- the scope projection and selection (R1 §2.2)

export interface ScopeRow {
  /** `<channel_kind>|<wire id>`: the record key within one owner and project. */
  key: string;
  channelKind: "text" | "email";
  wireId: string;
  sourceTable: "messages" | "emails";
  localRowId: string;
  content: MessageContent;
  hash: string;
  /** The projected message time (what the server compares): sent_at, else received_at, as epoch ms; null = none. */
  msgAtMs: number | null;
  payload: { [key: string]: JsonValue };
}

export function scopeKey(channelKind: string, wireId: string): string {
  return `${channelKind}|${wireId}`;
}

/** The time the writer compares (`coalesce(sent_at, received_at)` of the SENT values, PR #3714 :141). */
export function projectedTimeMs(c: { sent_at: string | null; received_at: string | null }): number | null {
  const v = c.sent_at ?? c.received_at;
  if (v === null) return null;
  const t = Date.parse(v);
  return Number.isFinite(t) ? t : null;
}

/** One selected local row → the scope row: content only (no link facts), its own hash version. */
export function projectScopeRow(m: SelectedMessage): ScopeRow {
  const content = projectMessageContent(m);
  const hash = contentHash({ ...content, hash_version: SCOPE_HASH_VERSION } as unknown as JsonValue);
  const sourceTable = m.row.message_row_id !== null ? "messages" : "emails";
  return {
    key: scopeKey(m.channelKind, m.wireId),
    channelKind: m.channelKind,
    wireId: m.wireId,
    sourceTable,
    localRowId: sourceTable === "messages" ? (m.row.message_row_id as string) : (m.row.email_row_id as string),
    content,
    hash,
    msgAtMs: projectedTimeMs(content),
    payload: { ...(content as unknown as { [key: string]: JsonValue }), content_hash: hash },
  };
}

export interface ScopeWindow {
  nowMs: number;
  textDays: number;
  emailDays: number;
}

export type ScopeVerdict = "selected" | "no_date" | "future" | "outside_window";

/** Whether a projected row is sent now. Uses the contract's window and skew (the same functions as the ageing sweep). */
export function scopeVerdict(row: Pick<ScopeRow, "channelKind" | "msgAtMs">, w: ScopeWindow): ScopeVerdict {
  if (row.msgAtMs === null) return "no_date";
  if (scopeIsFuture(row.msgAtMs, w.nowMs)) return "future";
  if (!scopeInWindow(row.msgAtMs, w.nowMs, scopeDaysFor(row.channelKind, w.textDays, w.emailDays))) return "outside_window";
  return "selected";
}

/** The window of this pass's state answer, or null when the answer gives none (then nothing is sent). */
export function scopeWindowOf(state: ServerState, nowMs: number): ScopeWindow | null {
  if (state.scope.textDays === null || state.scope.emailDays === null) return null;
  return { nowMs, textDays: state.scope.textDays, emailDays: state.scope.emailDays };
}

/** Records that have aged out: the contract's window, per channel (R1 §2.6). */
export function agedRecords<T extends { channel_kind: string; msg_at: string }>(records: T[], w: ScopeWindow): T[] {
  return records.filter((r) => {
    const t = Date.parse(r.msg_at);
    if (!Number.isFinite(t)) return true;
    const kind = r.channel_kind === "text" ? "text" : "email";
    return !scopeInWindow(t, w.nowMs, scopeDaysFor(kind, w.textDays, w.emailDays));
  });
}

// ---------------------------------------------------------------- the restore guard (rev 2 §2, review delta D-1)

export interface ScopeLaunchFacts {
  installCreatedThisLaunch: boolean;
  restoredThisLaunch: boolean;
  /** When the latest restore of this launch ran (cloudSyncTriggers.restoreTimeMs), or null. */
  restoredAtMs: number | null;
}

/**
 * Whether the reconcile may tombstone online copies that no local row maps to ("orphans").
 * - Never in the launch that created this install (as the deal reconcile: deleteAllowed in reconcile, reconcileDeals.ts).
 * - In a restore launch: once 24 h have passed since the restore AND the re-send after it has drained (no mark that
 *   could be sent now is left). Keepr runs for days from login, so "the next launch" alone could keep copies of
 *   messages the restored file lacks readable for that long (D-1).
 * - Otherwise: yes.
 */
export function scopeOrphanDeletesAllowed(facts: ScopeLaunchFacts, nowMs: number, sendableMarks: number): boolean {
  if (facts.installCreatedThisLaunch) return false;
  if (!facts.restoredThisLaunch) return true;
  if (facts.restoredAtMs === null) return false;
  return nowMs - facts.restoredAtMs >= SCOPE_RESTORE_DELETE_WAIT_MS && sendableMarks === 0;
}

export function scopeReconcileDeleteCap(listed: number): number {
  return Math.max(SCOPE_RECONCILE_MIN_DELETE_CAP, Math.ceil(listed * SCOPE_RECONCILE_DELETE_SHARE));
}

// ---------------------------------------------------------------- the reconcile marker (rev 2 §2, MF-2)

/**
 * - `ok`: due after 24 h.
 * - `failed`: due after its back-off (15 min doubling, at most 24 h).
 * - `due_more`: the cap held deletes back: due at once (the next pass).
 * - `held`: the restore guard held deletes back: due only when the guard lifts — NOT every pass (that would list the
 *   server every pass for a day, C-REC-2's wrong build).
 * Absent or malformed: due. A generation gap makes it due whatever the marker says.
 */
export interface ScopeReconcileMarker {
  status: "ok" | "failed" | "due_more" | "held";
  failures: number;
  at: string;
}

export function scopeReconcileDue(
  marker: ScopeReconcileMarker | null,
  nowMs: number,
  generationGap: boolean,
  orphanDeletesAllowed: boolean,
): boolean {
  if (generationGap || marker === null) return true;
  const at = Date.parse(marker.at);
  if (!Number.isFinite(at)) return true;
  const age = nowMs - at;
  switch (marker.status) {
    case "ok":
      return age >= SCOPE_RECONCILE_INTERVAL_MS;
    case "failed":
      return age >= Math.min(SCOPE_RECONCILE_BACKOFF_MS * 2 ** Math.max(0, Math.min(marker.failures, 20) - 1), SCOPE_RECONCILE_INTERVAL_MS);
    case "due_more":
      return true;
    case "held":
      return orphanDeletesAllowed || age >= SCOPE_RECONCILE_INTERVAL_MS;
  }
  return true;
}

// ---------------------------------------------------------------- the reconcile against the server list (rev 2 §1, MF-1)

export interface ListedScopeRow {
  cloudId: string;
  channelKind: string;
  localId: string;
  contentHash: string | null;
  removed: boolean;
}

/** A listed row parsed from `cloud_list_install_rows(…,'scope_message')` (:347-369); null when malformed. */
export function parseListedScopeRow(v: unknown): ListedScopeRow | null {
  if (!v || typeof v !== "object") return null;
  const o = v as Record<string, unknown>;
  if (typeof o.cloud_id !== "string" || typeof o.local_id !== "string") return null;
  if (o.channel_kind !== "text" && o.channel_kind !== "email") return null;
  return {
    cloudId: o.cloud_id,
    channelKind: o.channel_kind,
    localId: o.local_id,
    contentHash: typeof o.content_hash === "string" ? o.content_hash : null,
    removed: !listedCopyReadable(o.removed),
  };
}

export interface ScopeRecord {
  channelKind: "text" | "email";
  wireId: string;
  localRowId: string;
  cloudId: string | null;
  contentHash: string | null;
  msgAt: string;
  removed: boolean;
}

/** What the local database says about one wire key at reconcile time. */
export interface LocalScopeFact {
  sourceTable: "messages" | "emails";
  localRowId: string;
  /** Selected now (in window, dated, not future, own). */
  selected: boolean;
  msgAt: string | null;
}

export interface ScopeReconcilePlan {
  /** Copies no local row maps to (capped, restore-guarded): cloud ids. */
  orphanTombstones: string[];
  /** Copies whose local row exists but is not selected (not capped). */
  unselectedTombstones: string[];
  /** Orphans the cap held back (due on the next pass) and the restore guard held back (due when it lifts). */
  capHeld: number;
  guardHeld: number;
  /** Records to adopt (listed copy, local row, no record): cloud id kept, hash null, row marked. */
  adopt: Array<{ channelKind: "text" | "email"; wireId: string; localRowId: string; cloudId: string; msgAt: string }>;
  /** Record keys whose hash is forgotten (re-sent if their row is marked). */
  forgetHash: string[];
  /** Local rows to mark. */
  mark: Array<{ sourceTable: "messages" | "emails"; localRowId: string }>;
  /** Records whose online copy is absent and whose row is gone or not selected: removed locally (nothing online). */
  removedLocally: string[];
}

/**
 * Records vs the server list, one owner, this computer (rev 2 §1). Pure. `listed` holds only rows the server still
 * lists (scope_reason 'all'); `removed` = removed OR stale. A record is marked removed only from a tombstone answer,
 * except a record whose copy the list no longer holds and whose row cannot be sent (nothing online to remove).
 */
export function planScopeReconcile(
  listed: ListedScopeRow[],
  records: ScopeRecord[],
  local: ReadonlyMap<string, LocalScopeFact>,
  opts: { orphanDeletesAllowed: boolean },
): ScopeReconcilePlan {
  const plan: ScopeReconcilePlan = {
    orphanTombstones: [],
    unselectedTombstones: [],
    capHeld: 0,
    guardHeld: 0,
    adopt: [],
    forgetHash: [],
    mark: [],
    removedLocally: [],
  };
  const recByKey = new Map(records.map((r) => [scopeKey(r.channelKind, r.wireId), r]));
  const listedKeys = new Set<string>();
  const orphans: string[] = [];
  for (const on of listed) {
    const key = scopeKey(on.channelKind, on.localId);
    listedKeys.add(key);
    const rec = recByKey.get(key);
    const fact = local.get(key);
    if (!fact) {
      orphans.push(on.cloudId);
      continue;
    }
    if (!fact.selected) {
      plan.unselectedTombstones.push(on.cloudId);
      continue;
    }
    if (!rec) {
      if (fact.msgAt !== null) {
        plan.adopt.push({ channelKind: on.channelKind as "text" | "email", wireId: on.localId, localRowId: fact.localRowId, cloudId: on.cloudId, msgAt: fact.msgAt });
      }
      plan.mark.push({ sourceTable: fact.sourceTable, localRowId: fact.localRowId });
      continue;
    }
    if (on.removed || rec.removed || rec.cloudId !== on.cloudId || rec.contentHash !== on.contentHash) {
      plan.forgetHash.push(key);
      plan.mark.push({ sourceTable: fact.sourceTable, localRowId: fact.localRowId });
    }
  }
  for (const rec of records) {
    if (rec.removed) continue;
    const key = scopeKey(rec.channelKind, rec.wireId);
    if (listedKeys.has(key)) continue;
    const fact = local.get(key);
    plan.forgetHash.push(key);
    if (fact && fact.selected) plan.mark.push({ sourceTable: fact.sourceTable, localRowId: fact.localRowId });
    else plan.removedLocally.push(key);
  }
  const cap = scopeReconcileDeleteCap(listed.length);
  if (!opts.orphanDeletesAllowed) {
    plan.guardHeld = orphans.length;
  } else {
    plan.orphanTombstones = orphans.slice(0, cap);
    plan.capHeld = orphans.length - plan.orphanTombstones.length;
  }
  return plan;
}

/** The marker a reconcile run writes: `ok` only when no orphan was held back. */
export function scopeReconcileOutcome(plan: Pick<ScopeReconcilePlan, "capHeld" | "guardHeld">): ScopeReconcileMarker["status"] {
  if (plan.capHeld > 0) return "due_more";
  if (plan.guardHeld > 0) return "held";
  return "ok";
}

// ---------------------------------------------------------------- tombstones (R1 §2.6, rev 2 §2, D-2)

export interface ScopeTombstonePlan {
  calls: string[][];
  /** Deletes left for a later pass by the per-pass budget. */
  leftOver: number;
}

/** De-duplicated, at most 1,000 ids per call and 4 calls per pass. Orphans are already capped by the reconcile. */
export function planScopeTombstones(cloudIds: string[]): ScopeTombstonePlan {
  const ids = [...new Set(cloudIds)];
  const max = SCOPE_TOMBSTONE_IDS_PER_CALL * SCOPE_TOMBSTONE_CALLS_PER_PASS;
  const now = ids.slice(0, max);
  const calls: string[][] = [];
  for (let i = 0; i < now.length; i += SCOPE_TOMBSTONE_IDS_PER_CALL) calls.push(now.slice(i, i + SCOPE_TOMBSTONE_IDS_PER_CALL));
  return { calls, leftOver: ids.length - now.length };
}

/**
 * Review delta D-2: no scope send while a delete is WAITING — one that may be sent now or on the next pass (marks of
 * deleted rows, aged, not selected, lowered, and orphans the cap held back). Orphans held by the restore guard do not
 * count: they cannot be sent in this launch until the re-send drained, so counting them would stop both (deadlock).
 * Called after this pass's tombstone answers: `waitingDeletes` = deletes still not answered done.
 */
export function scopeSendsAllowed(waitingDeletes: number, tombstoneStepStopped: boolean): boolean {
  return waitingDeletes === 0 && !tombstoneStepStopped;
}

/** One tombstone call's answer: the ids recorded removed. `ok:false`, a transport failure or a missing id: not done. */
export function readScopeTombstoneAnswer(sent: string[], result: CallResult): { done: string[]; notDone: string[] } {
  const done = new Set<string>();
  if (result.kind === "ok" && Array.isArray(result.body.results)) {
    for (const r of result.body.results as unknown[]) {
      if (!r || typeof r !== "object") continue;
      const o = r as Record<string, unknown>;
      if (typeof o.cloud_id === "string" && (SCOPE_TOMBSTONE_DONE_STATUSES as readonly unknown[]).includes(o.status)) done.add(o.cloud_id);
    }
  }
  return { done: sent.filter((id) => done.has(id)), notDone: sent.filter((id) => !done.has(id)) };
}

// ---------------------------------------------------------------- sends (R1 §2.3, rev 2 §3 and §5)

/** MF-5: rows refused future_date in this launch, held until their time − 1 day + 1 h (desktop clock). In memory. */
export class FutureHolds {
  private until = new Map<string, number>();

  hold(key: string, msgAtMs: number): void {
    this.until.set(key, msgAtMs - DAY_MS + SCOPE_FUTURE_HOLD_MARGIN_MS);
  }

  isHeld(key: string, nowMs: number): boolean {
    const u = this.until.get(key);
    if (u === undefined) return false;
    if (nowMs >= u) {
      this.until.delete(key);
      return false;
    }
    return true;
  }
}

/** MF-9: halve on a statement timeout within the pass, keep the size across passes, double after a success. */
export class ScopeBatchSizer {
  private rows = SCOPE_SERVER_MAX_ROWS_PER_CALL;

  get size(): number {
    return this.rows;
  }

  /** A 57014 on a call of `sentRows`: 'retry' at the halved size, or 'hold' at the floor. */
  onTimeout(sentRows: number): "retry" | "hold" {
    if (sentRows <= SCOPE_MIN_BATCH_ROWS) {
      this.rows = SCOPE_MIN_BATCH_ROWS;
      return "hold";
    }
    this.rows = Math.max(SCOPE_MIN_BATCH_ROWS, Math.floor(Math.min(this.rows, sentRows) / 2));
    return "retry";
  }

  onSuccess(): void {
    this.rows = Math.min(SCOPE_SERVER_MAX_ROWS_PER_CALL, this.rows * 2);
  }
}

/** The step's in-memory back-off after a whole-call failure: 1, 2, 4 … 15 min. A restart forgets it. */
export class ScopeBackoff {
  private failures = 0;
  private untilMs = 0;

  blocked(nowMs: number): boolean {
    return nowMs < this.untilMs;
  }

  fail(nowMs: number): void {
    this.failures++;
    this.untilMs = nowMs + Math.min(60_000 * 2 ** (this.failures - 1), SCOPE_BACKOFF_MAX_MS);
  }

  ok(): void {
    this.failures = 0;
    this.untilMs = 0;
  }
}

export interface ScopeSendPlan {
  batches: ScopeRow[][];
  /** Sendable rows left after this pass's budget (what may justify a continuation pass). */
  sendableLeft: number;
  /** Counted, never sent. */
  noDate: number;
  future: number;
  held: number;
  outside: number;
}

function bytesOf(r: ScopeRow): number {
  return Buffer.byteLength(JSON.stringify(r.payload), "utf8") + 1;
}

/**
 * The rows to send this pass: selected, not held, de-duplicated by (kind, wire id), newest message first, in calls of
 * at most `batchRows` rows and 8 MB, within the pass budget (4 calls, 2,000 rows, 32 MB).
 */
export function planScopeSends(rows: ScopeRow[], w: ScopeWindow, holds: FutureHolds, batchRows: number): ScopeSendPlan {
  const plan: ScopeSendPlan = { batches: [], sendableLeft: 0, noDate: 0, future: 0, held: 0, outside: 0 };
  const seen = new Set<string>();
  const sendable: ScopeRow[] = [];
  for (const r of rows) {
    const v = scopeVerdict(r, w);
    if (v === "no_date") plan.noDate++;
    else if (v === "future") plan.future++;
    else if (v === "outside_window") plan.outside++;
    else if (holds.isHeld(r.key, w.nowMs)) plan.held++;
    else if (!seen.has(r.key)) {
      seen.add(r.key);
      sendable.push(r);
    }
  }
  sendable.sort((a, b) => (b.msgAtMs as number) - (a.msgAtMs as number) || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  const perCall = Math.max(1, Math.min(batchRows, SCOPE_SERVER_MAX_ROWS_PER_CALL));
  let i = 0;
  let passRows = 0;
  let passBytes = 0;
  while (i < sendable.length && plan.batches.length < SCOPE_CALLS_PER_PASS) {
    const cur: ScopeRow[] = [];
    let bytes = 2;
    while (i < sendable.length && cur.length < perCall && passRows < SCOPE_ROWS_PER_PASS) {
      const b = bytesOf(sendable[i]);
      if (cur.length > 0 && bytes + b > SCOPE_BYTES_PER_CALL) break;
      if (passBytes + b > SCOPE_BYTES_PER_PASS && passRows > 0) break;
      cur.push(sendable[i]);
      bytes += b;
      passBytes += b;
      passRows++;
      i++;
    }
    if (cur.length === 0) break;
    plan.batches.push(cur);
    if (passRows >= SCOPE_ROWS_PER_PASS || passBytes >= SCOPE_BYTES_PER_PASS) break;
  }
  plan.sendableLeft = sendable.length - i;
  return plan;
}

// ---------------------------------------------------------------- the upsert answer (R1 §3.2-3.4, MF-7)

export interface ScopeAccepted {
  row: ScopeRow;
  cloudId: string;
  version: number;
}

export interface ScopeUpsertReading {
  accepted: ScopeAccepted[];
  /** Refused per row, by reason kind (scopeContract). */
  refused: Array<{ row: ScopeRow; reason: string; kind: ScopeReasonKind }>;
  /** Not answered, or answered with a shape the contract forbids (no cloud id, no numeric version, other hash). */
  unanswered: ScopeRow[];
  /** The whole call failed: nothing recorded, marks kept. */
  callFailure: { kind: "transport" | "refused"; code: string } | null;
}

/**
 * Reads one `cloud_upsert_scope_messages` answer. Answers are keyed by (channel_kind, local_id) — a text and an
 * e-mail may share a local id. Contract guard: an accepted row without a string `cloud_id`, a numeric `version` or the
 * sent hash is NOT recorded (the server raises XX000 instead, :222-227; the real path arrives as `transport`).
 */
export function readScopeUpsertAnswer(sent: ScopeRow[], result: CallResult): ScopeUpsertReading {
  const out: ScopeUpsertReading = { accepted: [], refused: [], unanswered: [], callFailure: null };
  if (result.kind !== "ok") {
    out.callFailure = { kind: result.kind, code: result.code };
    out.unanswered = [...sent];
    return out;
  }
  const answers = new Map<string, Record<string, unknown>>();
  if (Array.isArray(result.body.results)) {
    for (const r of result.body.results as unknown[]) {
      if (!r || typeof r !== "object") continue;
      const o = r as Record<string, unknown>;
      if (typeof o.local_id !== "string" || typeof o.channel_kind !== "string") continue;
      answers.set(scopeKey(o.channel_kind, o.local_id), o);
    }
  }
  for (const row of sent) {
    const a = answers.get(row.key);
    if (!a) {
      out.unanswered.push(row);
      continue;
    }
    if (a.status === "rejected") {
      const reason = typeof a.reason === "string" ? a.reason : "unknown";
      out.refused.push({ row, reason, kind: scopeReasonKind(reason) });
      continue;
    }
    if (
      (a.status === "applied" || a.status === "unchanged") &&
      typeof a.cloud_id === "string" &&
      typeof a.version === "number" &&
      Number.isFinite(a.version) &&
      a.content_hash === row.hash
    ) {
      out.accepted.push({ row, cloudId: a.cloud_id, version: a.version });
    } else {
      out.unanswered.push(row);
    }
  }
  return out;
}

/** A whole-call failure: `57014` (statement timeout) is the only one the batch sizer answers; any other stops. */
export function isStatementTimeout(f: ScopeUpsertReading["callFailure"]): boolean {
  return f !== null && f.kind === "transport" && f.code === "57014";
}

// ---------------------------------------------------------------- the continuation rule (rev 2 §3, MF-5, MF-6)

export type ScopeStepStop =
  /** The step's own row, byte or call budget ran out (or D-2 deferred sends behind deletes it answered). */
  | "budget"
  | "transport"
  | "refused"
  | "backoff"
  | "done";

/**
 * The scope step's share of the pass's `budgetExhausted`: true only when it stopped on its own budget AND at least one
 * marked row is sendable now. A transport failure, a call refusal or the back-off never asks for a continuation pass
 * (the continuation runs 10 s after the previous pass start, todoOutboxWatcher.ts:141, and would bypass the back-off);
 * rows held for future_date, skipped as future or refused in this pass are not sendable.
 */
export function scopeMoreToSend(stop: ScopeStepStop, sendableLeft: number): boolean {
  return stop === "budget" && sendableLeft > 0;
}

/** A code-and-count summary for the step's log line (never content). */
export interface ScopeStepSummary {
  sent: number;
  accepted: number;
  refused: Record<string, number>;
  tombstoned: number;
  stop: ScopeStepStop;
  code: string | null;
}

export function summarizeScopeReading(r: ScopeUpsertReading, stop: ScopeStepStop): ScopeStepSummary {
  const refused: Record<string, number> = {};
  for (const x of r.refused) {
    const code = /^[a-z_]{1,40}$/.test(x.reason) ? x.reason : "unknown";
    refused[code] = (refused[code] ?? 0) + 1;
  }
  const code = r.callFailure && /^[A-Za-z0-9_]{1,40}$/.test(r.callFailure.code) ? r.callFailure.code : r.callFailure ? "unknown" : null;
  return { sent: r.accepted.length + r.refused.length + r.unanswered.length, accepted: r.accepted.length, refused, tombstoned: 0, stop, code };
}

// ---------------------------------------------------------------- one pass's plan (what S3-D-2's step calls)

/** A marked row that exists, with its live record (if any) and the generation its mark had when read. */
export interface ScopeMarkedRow {
  row: ScopeRow;
  record: ScopeRecord | null;
  markGeneration: number;
}

/** What re-sends a row (R1 §2.5): no live record, or a different hash (a forgotten hash is null: always different). */
export function needsSend(row: ScopeRow, record: ScopeRecord | null): boolean {
  return record === null || record.removed || record.contentHash !== row.hash;
}

export interface ScopeStepInput {
  state: ServerState;
  nowMs: number;
  marked: ScopeMarkedRow[];
  /** Cloud ids of copies to delete that may be sent now (deleted, aged, not selected, lowered, capped orphans). */
  deletes: string[];
  holds: FutureHolds;
  batchRows: number;
  backoffBlocked: boolean;
}

export interface ScopeStepPlan {
  tombstones: ScopeTombstonePlan;
  /** Null when no send may run this time: the gate is shut, the step is backing off, or a delete is waiting (D-2). */
  sends: ScopeSendPlan | null;
  why: "sent" | "gate" | "backoff" | "deletes_waiting" | "no_window";
}

/**
 * One planning round of the scope step. Called before the tombstones (sends wait behind any delete, D-2) and again
 * after their answers with the deletes still waiting. Tombstones are planned at every level, sends only through the
 * gate (`message_scope === 'all'`, messages_upload, message_scope_available).
 */
export function planScopeStep(input: ScopeStepInput): ScopeStepPlan {
  const tombstones = planScopeTombstones(input.deletes);
  if (!scopeSendGate(input.state)) return { tombstones, sends: null, why: "gate" };
  if (input.backoffBlocked) return { tombstones, sends: null, why: "backoff" };
  if (!scopeSendsAllowed(input.deletes.length, false)) return { tombstones, sends: null, why: "deletes_waiting" };
  const w = scopeWindowOf(input.state, input.nowMs);
  if (!w) return { tombstones, sends: null, why: "no_window" };
  const rows = input.marked.filter((m) => needsSend(m.row, m.record)).map((m) => m.row);
  return { tombstones, sends: planScopeSends(rows, w, input.holds, input.batchRows), why: "sent" };
}

/**
 * An upsert answer → the local writes and the holds (R1 §3.4): accepted rows are recorded; `final` and `until_change`
 * refusals drop the mark only; `held` (future_date) is held in memory with its mark kept; `next_pass` keeps the mark.
 * Unanswered rows keep their marks.
 */
export function scopeAnswerWrites(
  reading: ScopeUpsertReading,
  markGeneration: ReadonlyMap<string, number>,
  holds: FutureHolds,
): {
  accepted: Array<{ row: ScopeRow; cloudId: string; markGeneration: number | null }>;
  dropMark: Array<{ row: ScopeRow; reason: string; markGeneration: number | null }>;
} {
  const g = (k: string) => markGeneration.get(k) ?? null;
  const accepted = reading.accepted.map((a) => ({ row: a.row, cloudId: a.cloudId, markGeneration: g(a.row.key) }));
  const dropMark: Array<{ row: ScopeRow; reason: string; markGeneration: number | null }> = [];
  for (const r of reading.refused) {
    if (r.kind === "final" || r.kind === "until_change") dropMark.push({ row: r.row, reason: r.reason, markGeneration: g(r.row.key) });
    else if (r.kind === "held" && r.row.msgAtMs !== null) holds.hold(r.row.key, r.row.msgAtMs);
  }
  return { accepted, dropMark };
}
