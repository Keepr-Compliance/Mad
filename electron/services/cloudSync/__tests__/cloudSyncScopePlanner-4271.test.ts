/**
 * @jest-environment node
 *
 * BACKLOG-4271 S3-D-1 — the "all" level's pure rules (no database, no server). The server answers are transcribed from
 * PR #3714 at c25f7a8a1 (cloud_upsert_scope_messages :200-227, cloud_tombstone :257-280, cloud_list_install_rows
 * :347-369) and the merged state answer (20261209100000 :246-266). Ids are all-zero-style; no real content.
 *
 *   C-STATE-1  a state answer without the scope keys parses to today's values; message_scope defaults to 'deal'
 *   C-PURGE-1  purge_pending parsed; the refusal code is a known envelope code
 *   C-GATE-D1c the send gate is the allow-list 'all' (+ messages_upload + message_scope_available)
 *   C-WIN-1 / C-RETRY-1 / C-HOLD-kind  the reason table
 *   C-ANS-1 / C-ANS-2   answers keyed by (kind, local id); contract guard + the real XX000 path
 *   C-TOMB-3   removed only from a done answer; missing id and ok:false keep the record live
 *   C-FUT-1    future_date with a server clock 10 min behind: refused once, held, never a continuation meanwhile
 *   C-BUD-3    budgetExhausted only on the step's own budget with sendable rows left
 *   C-TO-1     57014 halves within the pass, keeps the size, doubles after a success, floor 25
 *   C-REC-1/2  generation gap by "differs"; the reconcile is not due every tick ('held' waits for the guard)
 *   C-REC-3    a stale listed copy whose row is gone is tombstoned (lower, delete, raise)
 *   C-REC-4    the delete cap (n = 9, 10, 11), due_more, the restore guard and its 24 h bound (D-1)
 *   C-D2       no send while a delete waits; restore-guard-held orphans do not block sends (D-1 × D-2)
 *   C-LVL-2    lowering: ≤ 1,000 ids per call, ≤ 4 calls per pass
 *   C-LVL-4    a lower between the state read and the upsert: nothing recorded, no continuation
 *   C-CLAMP-1  onlineWindowDays
 *   C-CONTRACT boundaries: the window edge ± 1 s per channel, the future-skew edge
 *   C-LOG-1    no log call site in the new modules; summaries carry no content
 *   C-NOCALLER no production file outside the new modules imports them (scan with its own positive control)
 */
import fs from "fs";
import path from "path";
import { parseState, type ServerState } from "../stateReader";
import { KNOWN_ENVELOPE_ERRORS, type CallResult } from "../cloudClient";
import {
  DAY_MS,
  SCOPE_FUTURE_SKEW_MS,
  scopeInWindow,
  scopeIsFuture,
  scopeReasonKind,
  scopeRowRefusal,
} from "../scopeContract";
import {
  FutureHolds,
  SCOPE_MIN_BATCH_ROWS,
  ScopeBatchSizer,
  planScopeReconcile,
  planScopeSends,
  planScopeStep,
  planScopeTombstones,
  readScopeTombstoneAnswer,
  readScopeUpsertAnswer,
  scopeAnswerWrites,
  scopeGenerationGap,
  scopeKey,
  scopeMoreToSend,
  scopeOrphanDeletesAllowed,
  scopeReconcileDue,
  scopeReconcileOutcome,
  scopeSendGate,
  scopeTransition,
  scopeVerdict,
  summarizeScopeReading,
  agedRecords,
  type ListedScopeRow,
  type LocalScopeFact,
  type ScopeRecord,
  type ScopeRow,
  type ScopeWindow,
} from "../scopeMessages";
import { onlineWindowDays } from "../../../utils/lookbackWindow";

const NOW = Date.parse("2026-12-09T12:00:00.000Z");
const fz = (n: number) => `00000000-0000-0000-4271-${String(n).padStart(12, "0")}`;
const UID = fz(0);

/** The merged state answer (20261209100000 :246-266), keys as the server builds them. */
function stateBody(settings: Record<string, unknown>, switches: Record<string, unknown> = { one_computer: true, messages_upload: true }): CallResult {
  return {
    kind: "ok",
    body: {
      schema_version: 1,
      user_id: UID,
      licensed: true,
      entitled: true,
      path: "individual",
      organization_id: null,
      reason: null,
      settings: { enabled: true, notice_version: 3, accepted_at: "2026-11-01T00:00:00.000Z", ...settings },
      current_notice_version: 3,
      active_install_id: fz(1),
      switches,
      storage: { used_bytes: 0, quota_bytes: null },
    },
  };
}

const ALL = { message_scope: "all", scope_text_days: 46, scope_email_days: 46, scope_generation: 4, message_scope_available: true, scope_notice_version: 1, purge_pending: false };

function state(settings: Record<string, unknown> = ALL, switches?: Record<string, unknown>): ServerState {
  const r = parseState(stateBody(settings, switches));
  if (r.kind !== "state") throw new Error("state did not parse");
  return r.state;
}

const W: ScopeWindow = { nowMs: NOW, textDays: 46, emailDays: 30 };

let rowSeq = 0;
function row(o: { kind?: "text" | "email"; wire?: string; msgAtMs?: number | null; hash?: string; body?: string } = {}): ScopeRow {
  const kind = o.kind ?? "text";
  const wire = o.wire ?? fz(++rowSeq);
  const msgAtMs = o.msgAtMs === undefined ? NOW - DAY_MS : o.msgAtMs;
  const iso = msgAtMs === null ? null : new Date(msgAtMs).toISOString();
  const content = {
    local_id: wire,
    channel_kind: kind,
    channel: kind === "email" ? "email" : "imessage",
    direction: "inbound",
    subject: null,
    body_text: o.body ?? "See you at the closing",
    participants: { from: "+15555550101", to: ["me"], cc: [] },
    thread_key: kind === "text" ? "macos-chat-1" : null,
    sent_at: iso,
    received_at: null,
  };
  const hash = o.hash ?? `${"a".repeat(56)}${String(rowSeq).padStart(8, "0")}`;
  return {
    key: scopeKey(kind, wire),
    channelKind: kind,
    wireId: wire,
    sourceTable: "messages",
    localRowId: `row-${wire}`,
    content: content as ScopeRow["content"],
    hash,
    msgAtMs,
    payload: { ...content, content_hash: hash },
  };
}

/** One applied answer row as the writer builds it (:207-208). */
const applied = (r: ScopeRow, cloudId: string, extra: Record<string, unknown> = {}) => ({
  local_id: r.wireId,
  channel_kind: r.channelKind,
  cloud_id: cloudId,
  version: 1,
  content_hash: r.hash,
  status: "applied",
  body_truncated: false,
  ...extra,
});
const rejected = (r: ScopeRow, reason: string) => ({ local_id: r.wireId, channel_kind: r.channelKind, status: "rejected", reason });
const ok = (results: unknown[]): CallResult => ({ kind: "ok", body: { ok: true, results } });

// ---------------------------------------------------------------------------------------------------------------

describe("S3-D-1 state answer (C-STATE-1, C-PURGE-1)", () => {
  it("C-STATE-1: an answer without the scope keys parses to exactly today's fields, scope reading as today's behaviour", () => {
    const old = parseState(stateBody({}));
    if (old.kind !== "state") throw new Error("no state");
    expect(old.state.scope).toEqual({ level: "deal", textDays: null, emailDays: null, generation: null, available: false, purgePending: false });
    const { scope: _s, ...rest } = old.state;
    void _s;
    expect(rest).toEqual({
      userId: UID,
      licensed: true,
      entitled: true,
      reason: null,
      reasonClass: "entitled",
      acceptedAt: "2026-11-01T00:00:00.000Z",
      currentNoticeVersion: 3,
      activeInstallId: fz(1),
      switches: { oneComputer: true, messagesUpload: true },
    });
    expect(scopeSendGate(old.state)).toBe(false);
    expect(scopeTransition(old.state.scope.level, true)).toBe("to_deal");
    expect(scopeGenerationGap(7, old.state.scope.generation)).toBe(false);
  });

  it("C-STATE-1b: the V_3a keys parse; malformed days or generation read as absent", () => {
    expect(state().scope).toEqual({ level: "all", textDays: 46, emailDays: 46, generation: 4, available: true, purgePending: false });
    expect(state({ ...ALL, scope_text_days: 0, scope_email_days: "46", scope_generation: -1 }).scope).toMatchObject({ textDays: null, emailDays: null, generation: null });
  });

  it("C-PURGE-1: purge_pending true is parsed, and the turn-on refusal is a known envelope code", () => {
    expect(state({ ...ALL, purge_pending: true }).scope.purgePending).toBe(true);
    expect(state({ message_scope: "deal" }).scope.purgePending).toBe(false);
    expect((KNOWN_ENVELOPE_ERRORS as readonly string[]).includes("purge_pending")).toBe(true);
  });
});

describe("S3-D-1 send gate and transitions (C-GATE-D1c)", () => {
  it("C-GATE-D1c: absent, 'people' and 'deal' never send; 'all' sends only with messages_upload and message_scope_available", () => {
    for (const level of [undefined, "people", "deal", "ALL", ""]) {
      const s = state(level === undefined ? { ...ALL, message_scope: undefined } : { ...ALL, message_scope: level });
      expect(scopeSendGate(s)).toBe(false);
      const plan = planScopeStep({ state: s, nowMs: NOW, marked: [{ row: row(), record: null, markGeneration: 1 }], deletes: [], holds: new FutureHolds(), batchRows: 500, backoffBlocked: false });
      expect(plan.sends).toBeNull();
    }
    expect(scopeSendGate(state())).toBe(true);
    expect(scopeSendGate(state(ALL, { one_computer: true, messages_upload: false }))).toBe(false);
    expect(scopeSendGate(state({ ...ALL, message_scope_available: false }))).toBe(false);
  });

  it("transition: 'all' without the marker → to_all; exactly 'deal' with it → to_deal; an unknown level changes nothing", () => {
    expect(scopeTransition("all", false)).toBe("to_all");
    expect(scopeTransition("all", true)).toBe("none");
    expect(scopeTransition("deal", true)).toBe("to_deal");
    expect(scopeTransition("deal", false)).toBe("none");
    expect(scopeTransition("people", true)).toBe("none");
  });
});

describe("S3-D-1 contract boundaries (C-CONTRACT, swept)", () => {
  it("window edge ± 1 s on both channels: the start itself is inside (strict < at the server)", () => {
    for (const [kind, days] of [["text", W.textDays], ["email", W.emailDays]] as const) {
      const start = NOW - days * DAY_MS;
      expect(scopeVerdict({ channelKind: kind, msgAtMs: start - 1000 }, W)).toBe("outside_window");
      expect(scopeVerdict({ channelKind: kind, msgAtMs: start - 1 }, W)).toBe("outside_window");
      expect(scopeVerdict({ channelKind: kind, msgAtMs: start }, W)).toBe("selected");
      expect(scopeVerdict({ channelKind: kind, msgAtMs: start + 1000 }, W)).toBe("selected");
      expect(scopeInWindow(start, NOW, days)).toBe(true);
      // The ageing sweep uses the same function: a record 1 s past the start ages, 1 s inside stays.
      const recs = [
        { channel_kind: kind, msg_at: new Date(start - 1000).toISOString() },
        { channel_kind: kind, msg_at: new Date(start).toISOString() },
        { channel_kind: kind, msg_at: new Date(start + 1000).toISOString() },
      ];
      expect(agedRecords(recs, W).map((r) => r.msg_at)).toEqual([recs[0].msg_at]);
    }
  });

  it("the windows are per channel: a text 40 days old is in (46), an e-mail 40 days old is out (30)", () => {
    const t = NOW - 40 * DAY_MS;
    expect(scopeVerdict({ channelKind: "text", msgAtMs: t }, W)).toBe("selected");
    expect(scopeVerdict({ channelKind: "email", msgAtMs: t }, W)).toBe("outside_window");
  });

  it("future skew edge: now + 1 day is sendable, + 1 day + 1 ms is not; no date is no_date", () => {
    expect(scopeIsFuture(NOW + SCOPE_FUTURE_SKEW_MS, NOW)).toBe(false);
    expect(scopeIsFuture(NOW + SCOPE_FUTURE_SKEW_MS + 1, NOW)).toBe(true);
    expect(scopeVerdict({ channelKind: "text", msgAtMs: NOW + DAY_MS }, W)).toBe("selected");
    expect(scopeVerdict({ channelKind: "text", msgAtMs: NOW + DAY_MS + 1000 }, W)).toBe("future");
    expect(scopeVerdict({ channelKind: "text", msgAtMs: null }, W)).toBe("no_date");
  });

  it("field rules: channel, thread key for texts, local id 1..200 code points, no date", () => {
    const base = { local_id: "x", channel_kind: "text", channel: "sms", thread_key: "t", sent_at: "2026-12-01T00:00:00.000Z", received_at: null };
    expect(scopeRowRefusal(base)).toBeNull();
    expect(scopeRowRefusal({ ...base, channel: "rcs" })).toBe("invalid_value");
    expect(scopeRowRefusal({ ...base, thread_key: null })).toBe("thread_key_required");
    expect(scopeRowRefusal({ ...base, channel_kind: "email", channel: "email", thread_key: null })).toBeNull();
    expect(scopeRowRefusal({ ...base, local_id: "" })).toBe("invalid_input");
    expect(scopeRowRefusal({ ...base, local_id: "😀".repeat(200) })).toBeNull();
    expect(scopeRowRefusal({ ...base, local_id: "😀".repeat(201) })).toBe("invalid_input");
    expect(scopeRowRefusal({ ...base, sent_at: null })).toBe("no_date");
  });
});

describe("S3-D-1 the reason table (C-WIN-1, C-RETRY-1)", () => {
  it("outside_window and no_date drop the mark; invalid_value and thread_key_required drop it until a change; future_date holds; retry keeps the mark for the next pass", () => {
    expect(scopeReasonKind("outside_window")).toBe("final");
    expect(scopeReasonKind("no_date")).toBe("final");
    expect(scopeReasonKind("invalid_value")).toBe("until_change");
    expect(scopeReasonKind("thread_key_required")).toBe("until_change");
    expect(scopeReasonKind("future_date")).toBe("held");
    expect(scopeReasonKind("retry")).toBe("next_pass");
    expect(scopeReasonKind("something_new")).toBe("next_pass");
  });

  it("C-WIN-1 / C-RETRY-1: an answer with each reason → which marks are dropped, which are held, which stay", () => {
    const [a, b, c, d] = [row(), row(), row(), row({ msgAtMs: NOW + DAY_MS - 5 * 60_000 })];
    const reading = readScopeUpsertAnswer([a, b, c, d], ok([rejected(a, "outside_window"), rejected(b, "retry"), rejected(c, "invalid_value"), rejected(d, "future_date")]));
    const holds = new FutureHolds();
    const w = scopeAnswerWrites(reading, new Map([[a.key, 3], [b.key, 1], [c.key, 2], [d.key, 1]]), holds);
    expect(w.accepted).toEqual([]);
    expect(w.dropMark.map((x) => [x.row.key, x.reason, x.markGeneration])).toEqual([
      [a.key, "outside_window", 3],
      [c.key, "invalid_value", 2],
    ]);
    expect(holds.isHeld(b.key, NOW)).toBe(false);
    expect(holds.isHeld(d.key, NOW)).toBe(true);
    // retry: still a send candidate on the next pass (the mark stays, no record changed).
    const next = planScopeStep({ state: state(), nowMs: NOW + 60_000, marked: [{ row: b, record: null, markGeneration: 1 }], deletes: [], holds, batchRows: 500, backoffBlocked: false });
    expect(next.sends?.batches.flat().map((r) => r.key)).toEqual([b.key]);
  });
});

describe("S3-D-1 answers (C-ANS-1, C-ANS-2)", () => {
  it("C-ANS-1: a text and an e-mail with the same local id, answered in swapped order, each record their own cloud id", () => {
    const t = row({ kind: "text", wire: "same-local-id" });
    const e = row({ kind: "email", wire: "same-local-id" });
    const r = readScopeUpsertAnswer([t, e], ok([applied(e, fz(902)), applied(t, fz(901))]));
    expect(r.accepted.map((x) => [x.row.key, x.cloudId])).toEqual([
      ["text|same-local-id", fz(901)],
      ["email|same-local-id", fz(902)],
    ]);
  });

  it("C-ANS-2 (contract guard: the server raises instead): applied without cloud_id, or with a non-number version, or another hash → not recorded, mark kept", () => {
    const [a, b, c, d] = [row(), row(), row(), row()];
    const r = readScopeUpsertAnswer(
      [a, b, c, d],
      ok([applied(a, fz(1), { cloud_id: undefined }), applied(b, fz(2), { version: "1" }), applied(c, fz(3), { content_hash: "f".repeat(64) }), applied(d, fz(4))]),
    );
    expect(r.accepted.map((x) => x.row.key)).toEqual([d.key]);
    expect(r.unanswered.map((x) => x.key)).toEqual([a.key, b.key, c.key]);
    const w = scopeAnswerWrites(r, new Map(), new FutureHolds());
    expect(w.accepted.map((x) => x.row.key)).toEqual([d.key]);
    expect(w.dropMark).toEqual([]);
  });

  it("C-ANS-2 (real path): the call raises XX000 → transport → nothing recorded, marks kept, the step stops without a continuation", () => {
    const [a, b] = [row(), row()];
    const r = readScopeUpsertAnswer([a, b], { kind: "transport", code: "XX000" });
    expect(r.callFailure).toEqual({ kind: "transport", code: "XX000" });
    expect(r.accepted).toEqual([]);
    const w = scopeAnswerWrites(r, new Map([[a.key, 1]]), new FutureHolds());
    expect(w.accepted).toEqual([]);
    expect(w.dropMark).toEqual([]);
    expect(scopeMoreToSend("transport", 2)).toBe(false);
  });
});

describe("S3-D-1 tombstone answers (C-TOMB-3)", () => {
  const ids = [fz(11), fz(12), fz(13), fz(14), fz(15)];
  it("removed / unchanged / not_found are done; computer_not_active and a missing id keep the record live", () => {
    const r = readScopeTombstoneAnswer(
      ids,
      ok([
        { cloud_id: ids[0], status: "removed" },
        { cloud_id: ids[1], status: "unchanged" },
        { cloud_id: ids[2], status: "not_found" },
        { cloud_id: ids[3], status: "computer_not_active" },
      ]),
    );
    expect(r.done).toEqual([ids[0], ids[1], ids[2]]);
    expect(r.notDone).toEqual([ids[3], ids[4]]);
  });

  it("an ok:false answer (refused) and a transport failure leave every record live", () => {
    expect(readScopeTombstoneAnswer(ids, { kind: "refused", code: "computer_not_active", known: true }).done).toEqual([]);
    expect(readScopeTombstoneAnswer(ids, { kind: "transport", code: "network" }).done).toEqual([]);
  });
});

describe("S3-D-1 future_date with clock skew (C-FUT-1)", () => {
  it("server 10 min behind, row at desktop now + 1 day − 5 min: refused once, held, no continuation meanwhile, sent when the hold ends", () => {
    const serverSkewMs = -10 * 60_000;
    const r = row({ msgAtMs: NOW + DAY_MS - 5 * 60_000 });
    const holds = new FutureHolds();
    /** The writer's own check (:143-144) on its own clock. */
    const server = (nowMs: number, rows: ScopeRow[]): CallResult =>
      ok(rows.map((x) => ((x.msgAtMs as number) > nowMs + serverSkewMs + DAY_MS ? rejected(x, "future_date") : applied(x, fz(77)))));
    let calls = 0;
    const pass = (nowMs: number) => {
      const plan = planScopeStep({ state: state(), nowMs, marked: [{ row: r, record: null, markGeneration: 1 }], deletes: [], holds, batchRows: 500, backoffBlocked: false });
      const sent = plan.sends?.batches.flat() ?? [];
      if (sent.length === 0) return { sent: 0, more: scopeMoreToSend("done", plan.sends?.sendableLeft ?? 0), accepted: 0 };
      calls++;
      const reading = readScopeUpsertAnswer(sent, server(nowMs, sent));
      const w = scopeAnswerWrites(reading, new Map([[r.key, 1]]), holds);
      return { sent: sent.length, more: scopeMoreToSend("budget", plan.sends?.sendableLeft ?? 0), accepted: w.accepted.length };
    };
    expect(pass(NOW)).toEqual({ sent: 1, more: false, accepted: 0 }); // refused future_date by the server's clock
    for (let t = NOW + 10_000; t < NOW + 55 * 60_000; t += 10 * 60_000) expect(pass(t)).toEqual({ sent: 0, more: false, accepted: 0 });
    expect(calls).toBe(1);
    expect(pass(NOW + 55 * 60_000)).toEqual({ sent: 1, more: false, accepted: 1 });
  });
});

describe("S3-D-1 continuation rule (C-BUD-3)", () => {
  it("true only when the step stopped on its own budget with sendable rows left", () => {
    expect(scopeMoreToSend("budget", 1)).toBe(true);
    expect(scopeMoreToSend("budget", 0)).toBe(false);
    for (const s of ["transport", "refused", "backoff", "done"] as const) expect(scopeMoreToSend(s, 500)).toBe(false);
  });

  it("the budget: 2,500 sendable rows → 4 calls of ≤ 500 within 2,000 rows; 500 left; held / future / no-date rows never count", () => {
    const rows = Array.from({ length: 2_500 }, (_, i) => row({ msgAtMs: NOW - (i + 1) * 60_000 }));
    rows.push(row({ msgAtMs: null }), row({ msgAtMs: NOW + 3 * DAY_MS }));
    const p = planScopeSends(rows, W, new FutureHolds(), 500);
    expect(p.batches.map((b) => b.length)).toEqual([500, 500, 500, 500]);
    expect(p.sendableLeft).toBe(500);
    expect([p.noDate, p.future]).toEqual([1, 1]);
    // Newest first.
    expect(p.batches[0][0].msgAtMs).toBe(NOW - 60_000);
    const only = planScopeSends([row({ msgAtMs: null }), row({ msgAtMs: NOW + 3 * DAY_MS })], W, new FutureHolds(), 500);
    expect(scopeMoreToSend("budget", only.sendableLeft)).toBe(false);
  });

  it("dedupe by (kind, wire id) before batching", () => {
    const a = row({ wire: "dup" });
    const p = planScopeSends([a, { ...a }, row({ kind: "email", wire: "dup" })], W, new FutureHolds(), 500);
    expect(p.batches.flat().map((r) => r.key).sort()).toEqual(["email|dup", "text|dup"]);
  });
});

describe("S3-D-1 statement timeout (C-TO-1)", () => {
  it("the fake writer times out above 100 rows: the same pass retries at half size until it fits; the next pass starts there and doubles after a success", () => {
    const sizer = new ScopeBatchSizer();
    const writer = (n: number) => (n > 100 ? "57014" : "ok");
    const sizes: number[] = [];
    let size = sizer.size;
    for (let i = 0; i < 12; i++) {
      sizes.push(size);
      if (writer(size) === "ok") {
        sizer.onSuccess();
        break;
      }
      expect(sizer.onTimeout(size)).toBe("retry");
      size = sizer.size;
    }
    expect(sizes).toEqual([500, 250, 125, 62]);
    expect(sizer.size).toBe(124); // next pass: kept and doubled once, not back to 500
    expect(writer(sizer.size)).toBe("57014");
    sizer.onTimeout(sizer.size);
    expect(sizer.size).toBe(62);
  });

  it("floor 25: a timeout at the floor holds the rows", () => {
    const sizer = new ScopeBatchSizer();
    for (let i = 0; i < 10; i++) sizer.onTimeout(sizer.size);
    expect(sizer.size).toBe(SCOPE_MIN_BATCH_ROWS);
    expect(sizer.onTimeout(SCOPE_MIN_BATCH_ROWS)).toBe("hold");
  });
});

describe("S3-D-1 generation gap and reconcile due (C-REC-1, C-REC-2)", () => {
  it("C-REC-1: stored 3, answer 4 → gap; 4 again → none; no stored → gap; compared by differs (5 → 4 is a gap)", () => {
    expect(scopeGenerationGap(3, 4)).toBe(true);
    expect(scopeGenerationGap(4, 4)).toBe(false);
    expect(scopeGenerationGap(null, 0)).toBe(true);
    expect(scopeGenerationGap(5, 4)).toBe(true);
  });

  it("C-REC-2: 10 passes in 2 minutes after an ok run → never due; 'held' is not due every pass; due_more is", () => {
    const at = new Date(NOW).toISOString();
    let lists = 0;
    for (let i = 0; i < 10; i++) if (scopeReconcileDue({ status: "ok", failures: 0, at }, NOW + i * 12_000, false, true)) lists++;
    expect(lists).toBe(0);
    let held = 0;
    for (let i = 0; i < 10; i++) if (scopeReconcileDue({ status: "held", failures: 0, at }, NOW + i * 12_000, false, false)) held++;
    expect(held).toBe(0);
    expect(scopeReconcileDue({ status: "held", failures: 0, at }, NOW + 12_000, false, true)).toBe(true);
    expect(scopeReconcileDue({ status: "due_more", failures: 0, at }, NOW + 12_000, false, true)).toBe(true);
    expect(scopeReconcileDue({ status: "ok", failures: 0, at }, NOW + DAY_MS, false, true)).toBe(true);
    expect(scopeReconcileDue({ status: "ok", failures: 0, at }, NOW + 1, true, true)).toBe(true);
    expect(scopeReconcileDue(null, NOW, false, true)).toBe(true);
  });
});

const rec = (r: ScopeRow, cloudId: string, o: Partial<ScopeRecord> = {}): ScopeRecord => ({
  channelKind: r.channelKind,
  wireId: r.wireId,
  localRowId: r.localRowId,
  cloudId,
  contentHash: r.hash,
  msgAt: new Date(r.msgAtMs as number).toISOString(),
  removed: false,
  ...o,
});
const listed = (r: ScopeRow, cloudId: string, removed: boolean, hash: string | null = r.hash): ListedScopeRow => ({
  cloudId,
  channelKind: r.channelKind,
  localId: r.wireId,
  contentHash: hash,
  removed,
});
const fact = (r: ScopeRow, selected = true): LocalScopeFact => ({ sourceTable: "messages", localRowId: r.localRowId, selected, msgAt: new Date(r.msgAtMs as number).toISOString() });

describe("S3-D-1 reconcile against the server list (C-REC-3, rev 2 §1)", () => {
  it("C-REC-3: lower → local delete → raise; the stale listed copy (removed=true) whose row is gone is TOMBSTONED, not marked removed locally", () => {
    const gone = row();
    const p = planScopeReconcile([listed(gone, fz(31), true)], [rec(gone, fz(31))], new Map(), { orphanDeletesAllowed: true });
    expect(p.orphanTombstones).toEqual([fz(31)]);
    expect(p.removedLocally).toEqual([]);
  });

  it("each row of the §1 table", () => {
    const [stale, same, changed, unsel, absentSel, absentGone, adopt] = Array.from({ length: 7 }, () => row());
    const local = new Map<string, LocalScopeFact>([
      [stale.key, fact(stale)],
      [same.key, fact(same)],
      [changed.key, fact(changed)],
      [unsel.key, fact(unsel, false)],
      [absentSel.key, fact(absentSel)],
      [adopt.key, fact(adopt)],
    ]);
    const p = planScopeReconcile(
      [listed(stale, fz(41), true), listed(same, fz(42), false), listed(changed, fz(43), false, "b".repeat(64)), listed(unsel, fz(44), false), listed(adopt, fz(47), false)],
      [rec(stale, fz(41)), rec(same, fz(42)), rec(changed, fz(43)), rec(unsel, fz(44)), rec(absentSel, fz(45)), rec(absentGone, fz(46))],
      local,
      { orphanDeletesAllowed: true },
    );
    expect(p.forgetHash.sort()).toEqual([stale.key, changed.key, absentSel.key, absentGone.key].sort());
    expect(p.mark.map((m) => m.localRowId).sort()).toEqual([stale.localRowId, changed.localRowId, absentSel.localRowId, adopt.localRowId].sort());
    expect(p.unselectedTombstones).toEqual([fz(44)]);
    expect(p.removedLocally).toEqual([absentGone.key]);
    expect(p.adopt.map((a) => a.cloudId)).toEqual([fz(47)]);
    expect(p.orphanTombstones).toEqual([]);
  });
});

describe("S3-D-1 delete cap and the restore guard (C-REC-4, D-1)", () => {
  const orphans = (n: number) => Array.from({ length: n }, (_, i) => listed(row(), fz(5000 + i), false));
  it("the cap at 9, 10, 11 orphans (listed ≤ 100: cap 10) and at 101 listed (cap 11)", () => {
    for (const [n, sent, held] of [[9, 9, 0], [10, 10, 0], [11, 10, 1]] as const) {
      const p = planScopeReconcile(orphans(n), [], new Map(), { orphanDeletesAllowed: true });
      expect([p.orphanTombstones.length, p.capHeld]).toEqual([sent, held]);
      expect(scopeReconcileOutcome(p)).toBe(held > 0 ? "due_more" : "ok");
    }
    expect(planScopeReconcile(orphans(101), [], new Map(), { orphanDeletesAllowed: true }).orphanTombstones.length).toBe(11);
  });

  // Rev 2 §2's rule as written: each run re-lists and caps at 10 % of what it lists, so the cap shrinks with the list.
  // 1,000 orphans of 1,000 listed take 32 runs (not rev 2's "~10"); 20,000 of 40,000 take 7 (hand-over table).
  it("1,000 orphans (cap 100 at the first run) → all tombstoned in 32 consecutive runs, due_more until the last, ok then", () => {
    let online = orphans(1000);
    const outcomes: string[] = [];
    for (let run = 0; run < 100 && online.length > 0; run++) {
      const p = planScopeReconcile(online, [], new Map(), { orphanDeletesAllowed: true });
      // the 10 % share of what is listed in this run, at least 10
      expect(p.orphanTombstones.length).toBe(Math.min(online.length, Math.max(10, Math.ceil(online.length * 0.1))));
      const gone = new Set(p.orphanTombstones);
      online = online.filter((o) => !gone.has(o.cloudId));
      outcomes.push(scopeReconcileOutcome(p));
      expect(scopeReconcileDue({ status: scopeReconcileOutcome(p), failures: 0, at: new Date(NOW).toISOString() }, NOW + 10_000, false, true)).toBe(online.length > 0);
    }
    expect(online.length).toBe(0);
    expect(outcomes.length).toBe(32);
    expect(outcomes[outcomes.length - 1]).toBe("ok");
    expect(outcomes.slice(0, -1).every((o) => o === "due_more")).toBe(true);
  });

  it("restore case of the worst-case table: 20,000 orphans among 40,000 listed → 7 runs, each within the 4,000-id pass budget", () => {
    const kept = Array.from({ length: 20_000 }, (_, i) => {
      const r = row();
      return { r, l: listed(r, fz(900_000 + i), false) };
    });
    const local = new Map(kept.map((k) => [k.r.key, fact(k.r)]));
    const records = kept.map((k) => rec(k.r, k.l.cloudId));
    let online = [...kept.map((k) => k.l), ...Array.from({ length: 20_000 }, (_, i) => listed(row(), fz(800_000 + i), false))];
    let runs = 0;
    for (; runs < 50; runs++) {
      const p = planScopeReconcile(online, records, local, { orphanDeletesAllowed: true });
      if (p.orphanTombstones.length === 0) break;
      expect(p.orphanTombstones.length).toBeLessThanOrEqual(4_000);
      const gone = new Set(p.orphanTombstones);
      online = online.filter((o) => !gone.has(o.cloudId));
    }
    expect(runs).toBe(7);
    expect(online.length).toBe(20_000);
  });

  it("a restore launch: no orphan tombstone (marker 'held'); 24 h after the restore with the re-send drained → allowed; the threshold swept ± 1 s", () => {
    const restoredAt = NOW;
    const facts = { installCreatedThisLaunch: false, restoredThisLaunch: true, restoredAtMs: restoredAt };
    const held = planScopeReconcile(orphans(50), [], new Map(), { orphanDeletesAllowed: scopeOrphanDeletesAllowed(facts, NOW + 60_000, 0) });
    expect([held.orphanTombstones.length, held.guardHeld]).toEqual([0, 50]);
    expect(scopeReconcileOutcome(held)).toBe("held");
    expect(scopeOrphanDeletesAllowed(facts, restoredAt + DAY_MS - 1000, 0)).toBe(false);
    expect(scopeOrphanDeletesAllowed(facts, restoredAt + DAY_MS, 0)).toBe(true);
    expect(scopeOrphanDeletesAllowed(facts, restoredAt + DAY_MS + 1000, 0)).toBe(true);
    expect(scopeOrphanDeletesAllowed(facts, restoredAt + 3 * DAY_MS, 1)).toBe(false); // re-send not drained
    expect(scopeOrphanDeletesAllowed({ ...facts, restoredAtMs: null }, restoredAt + 3 * DAY_MS, 0)).toBe(false);
    // The next launch (no restore in it): allowed at once.
    expect(scopeOrphanDeletesAllowed({ installCreatedThisLaunch: false, restoredThisLaunch: false, restoredAtMs: null }, NOW, 5)).toBe(true);
    // The launch that created this install: never.
    expect(scopeOrphanDeletesAllowed({ installCreatedThisLaunch: true, restoredThisLaunch: false, restoredAtMs: null }, NOW, 0)).toBe(false);
    const after = planScopeReconcile(orphans(50), [], new Map(), { orphanDeletesAllowed: scopeOrphanDeletesAllowed(facts, restoredAt + DAY_MS, 0) });
    expect(after.orphanTombstones.length).toBe(10);
  });
});

describe("S3-D-1 sends wait behind deletes (C-D2, review delta D-2)", () => {
  it("a waiting delete → no send; after the tombstones are answered → the sends go", () => {
    const fresh = row();
    const marked = [{ row: fresh, record: null, markGeneration: 1 }];
    const before = planScopeStep({ state: state(), nowMs: NOW, marked, deletes: [fz(61)], holds: new FutureHolds(), batchRows: 500, backoffBlocked: false });
    expect(before.tombstones.calls).toEqual([[fz(61)]]);
    expect(before.sends).toBeNull();
    expect(before.why).toBe("deletes_waiting");
    const after = planScopeStep({ state: state(), nowMs: NOW, marked, deletes: [], holds: new FutureHolds(), batchRows: 500, backoffBlocked: false });
    expect(after.sends?.batches.flat().map((r) => r.key)).toEqual([fresh.key]);
  });

  it("D-1 × D-2: orphans held by the restore guard are not 'waiting', so the re-send after a restore drains", () => {
    const facts = { installCreatedThisLaunch: false, restoredThisLaunch: true, restoredAtMs: NOW };
    const p = planScopeReconcile([listed(row(), fz(71), false)], [], new Map(), { orphanDeletesAllowed: scopeOrphanDeletesAllowed(facts, NOW, 3) });
    const waiting = [...p.orphanTombstones, ...p.unselectedTombstones];
    const plan = planScopeStep({ state: state(), nowMs: NOW, marked: [{ row: row(), record: null, markGeneration: 1 }], deletes: waiting, holds: new FutureHolds(), batchRows: 500, backoffBlocked: false });
    expect(plan.sends?.batches.flat().length).toBe(1);
  });

  it("back-off: no send while blocked; tombstones still planned", () => {
    const plan = planScopeStep({ state: state(), nowMs: NOW, marked: [{ row: row(), record: null, markGeneration: 1 }], deletes: [], holds: new FutureHolds(), batchRows: 500, backoffBlocked: true });
    expect(plan.sends).toBeNull();
    expect(plan.why).toBe("backoff");
  });
});

describe("S3-D-1 lowering (C-LVL-2) and a lower the desktop has not read (C-LVL-4)", () => {
  it("C-LVL-2: at level 'deal', 2,500 live records → 3 calls (1,000/1,000/500); 5,000 → 4 calls and 1,000 left; never a send", () => {
    const ids = (n: number) => Array.from({ length: n }, (_, i) => fz(10_000 + i));
    const deal = state({ ...ALL, message_scope: "deal", scope_text_days: null, scope_email_days: null });
    const p = planScopeStep({ state: deal, nowMs: NOW, marked: [], deletes: ids(2_500), holds: new FutureHolds(), batchRows: 500, backoffBlocked: false });
    expect(p.tombstones.calls.map((c) => c.length)).toEqual([1000, 1000, 500]);
    expect(p.sends).toBeNull();
    const q = planScopeTombstones(ids(5_000));
    expect(q.calls.map((c) => c.length)).toEqual([1000, 1000, 1000, 1000]);
    expect(q.leftOver).toBe(1000);
  });

  it("C-LVL-4: the server lowered after the state read → level_not_allowed → nothing recorded, no mark dropped, no continuation", () => {
    const [a, b] = [row(), row()];
    const r = readScopeUpsertAnswer([a, b], { kind: "refused", code: "level_not_allowed", known: false });
    const w = scopeAnswerWrites(r, new Map([[a.key, 1], [b.key, 1]]), new FutureHolds());
    expect(w.accepted).toEqual([]);
    expect(w.dropMark).toEqual([]);
    expect(scopeMoreToSend("refused", 2)).toBe(false);
    expect(summarizeScopeReading(r, "refused").code).toBe("level_not_allowed");
  });
});

describe("S3-D-1 online window (C-CLAMP-1)", () => {
  it("null → 365, 18 → 365, 12 → 365, 1.5 → 46, 1 → 30; nonsense reads as a year", () => {
    expect([null, 18, 12, 1.5, 1].map((m) => onlineWindowDays(m))).toEqual([365, 365, 365, 46, 30]);
    expect([0, -1, Number.NaN, Number.POSITIVE_INFINITY].map((m) => onlineWindowDays(m))).toEqual([365, 365, 365, 365]);
  });
});

// ---------------------------------------------------------------------------------------------------------------

const ROOT = path.join(__dirname, "..", "..", "..", "..");
const NEW_MODULES = ["electron/services/cloudSync/scopeMessages.ts", "electron/services/cloudSync/scopeContract.ts", "electron/services/db/cloudSyncScopeMessagesDb.ts"];
/** A call site that could carry content out: a logger, console, Sentry, or the runner's failure report. */
const LOG_CALL = /\b(log|logger|logService|console|Sentry|reportFailure)\s*\.\s*[A-Za-z]+\s*\(|\breportFailure\s*\(/;

function logCallSites(src: string): string[] {
  return src.split("\n").filter((l) => !/^\s*(\*|\/\/)/.test(l) && LOG_CALL.test(l));
}

describe("S3-D-1 logs carry no content (C-LOG-1)", () => {
  it("positive control: the scan finds a log call", () => {
    expect(logCallSites('  log.warn("[CloudSync] x", { id });\n  console.log(body);')).toHaveLength(2);
  });

  it("the new modules have no log, console, Sentry or failure-report call site", () => {
    for (const f of NEW_MODULES) expect([f, logCallSites(fs.readFileSync(path.join(ROOT, f), "utf8"))]).toEqual([f, []]);
  });

  it("the step summary (the only thing a later log line takes from here) holds codes and counts, never a planted body, subject or wire id", () => {
    const MARK = "PLANTED-SECRET-4271";
    const a = row({ wire: `gmweb2:${MARK}:1`, body: MARK });
    const b = row({ wire: `${MARK}-2` });
    const r = readScopeUpsertAnswer([a, b], ok([rejected(a, MARK), { ...rejected(b, "invalid_value"), field: MARK }]));
    const s1 = JSON.stringify(summarizeScopeReading(r, "done"));
    const s2 = JSON.stringify(summarizeScopeReading(readScopeUpsertAnswer([a], { kind: "transport", code: `${MARK}` }), "transport"));
    expect(s1).not.toContain(MARK);
    expect(s2).not.toContain(MARK);
    expect(JSON.parse(s1).refused).toEqual({ unknown: 1, invalid_value: 1 });
  });
});

/** Production files (electron/, src/) importing a new module, other than the new modules themselves. */
function importersOf(files: Array<{ file: string; src: string }>): string[] {
  const re = /from\s+["'][^"']*\/(scopeMessages|scopeContract|cloudSyncScopeMessagesDb)["']/;
  return files.filter((f) => !NEW_MODULES.includes(f.file) && re.test(f.src)).map((f) => f.file);
}

function productionFiles(): Array<{ file: string; src: string }> {
  const out: Array<{ file: string; src: string }> = [];
  const walk = (dir: string) => {
    for (const e of fs.readdirSync(path.join(ROOT, dir), { withFileTypes: true })) {
      const rel = `${dir}/${e.name}`;
      if (e.isDirectory()) {
        if (e.name === "__tests__" || e.name === "node_modules") continue;
        walk(rel);
      } else if (/\.(ts|tsx)$/.test(e.name) && !/\.test\.tsx?$/.test(e.name)) {
        out.push({ file: rel, src: fs.readFileSync(path.join(ROOT, rel), "utf8") });
      }
    }
  };
  walk("electron");
  walk("src");
  return out;
}

describe("S3-D-1 has no caller in the pass (C-NOCALLER)", () => {
  it("positive control: the scan sees a planted import in the runner", () => {
    expect(importersOf([{ file: "electron/services/cloudSync/runner.ts", src: 'import { planScopeStep } from "./scopeMessages";' }])).toEqual([
      "electron/services/cloudSync/runner.ts",
    ]);
  });

  it("no production file imports the scope planner, the scope database module or the contract (they are S3-D-2's to wire)", () => {
    const files = productionFiles();
    expect(files.length).toBeGreaterThan(500);
    expect(importersOf(files)).toEqual([]);
  });
});
