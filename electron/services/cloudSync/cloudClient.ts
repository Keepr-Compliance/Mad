/**
 * Keepr Cloud RPC client — BACKLOG-4243 PR-2.
 *
 * Every call is one RPC as the signed-in user (migration 20261112190000).
 * Every write carries `p_expected_user_id` FIRST; the caller passes the id the
 * pass was pinned to, never a value read from the live session (R1).
 *
 * Results are classified, never thrown:
 * - `ok`        the envelope said ok/success true (rows still need checking, R2);
 * - `refused`   the envelope said false with a code (known or not, contract
 *               `tolerance`); an unknown code is non-retryable for that call;
 * - `transport` no envelope: network error, timeout, HTTP/PostgREST error.
 *               Retryable with back-off (R6, R7); the outcome is unknown.
 * Only codes are kept: never an error message, detail or hint (R7).
 */
import type { JsonValue } from "./jcs";
import { PROTOCOL } from "./protocol";

/**
 * Client timeout for one RPC. Must be longer than the server's statement
 * timeout for the `authenticated` role so a timed-out call is already dead on
 * the server before any retry (R6). The server value is UNTRACED in this repo
 * (no `statement_timeout` in supabase/); this constant is the one place to
 * change if a measured value is larger.
 */
export const CLIENT_RPC_TIMEOUT_MS = 30_000;

export const KNOWN_ENVELOPE_ERRORS = [
  "not_authorized",
  "not_entitled",
  "wrong_account",
  "invalid_input",
  "batch_too_large",
  "invalid_organization",
  "not_found",
  "not_licensed",
  "notice_outdated",
  "turn_off_failed",
  "delete_failed",
  "too_large",
  "object_missing",
  "size_mismatch",
  "install_removed",
  "busy",
  "horizon_required",
  // BACKLOG-4263 P2 (migration 20261123100000): the writers' gate /*GATE:active:*/, the claim's refusal
  // /*CLAIM:refuse*/ :851 and the turn-off's /*SET:active:other*/ :726; the turn-off's /*SET:active:required*/ :722.
  "computer_not_active",
  "install_required",
  // BACKLOG-4263 P5 (migration 20261123130000): the content paths while cloud_release_switches.messages_upload is
  // false, /*GATE:upload:messages*/ :78-80.
  "feature_off",
  // BACKLOG-4271 S3-D-1 (migration 20261209100000): turn-on while a batched turn-off delete runs, /*SET:purge_pending*/.
  "purge_pending",
  // BACKLOG-4294 (wire contract part 3 section 1): the calls for desktop apps.
  "update_required",
  "not_registered",
  "notice_pending",
  "notice_failed",
  "too_many_computers",
] as const;

export type CallResult =
  | { kind: "ok"; body: Record<string, unknown> }
  /** `index`: the row or operation the server named (detail.index), when it named one. */
  | { kind: "refused"; code: string; known: boolean; index?: number }
  | { kind: "transport"; code: string };

export interface RpcResponse {
  data: unknown;
  error: { code?: unknown; status?: unknown } | null;
  status?: number;
}

/** The transport: one RPC by name. Injected; the default wraps supabase-js. */
export type RpcTransport = (fn: string, args: Record<string, JsonValue>, signal: AbortSignal) => Promise<RpcResponse>;

function codeOf(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value.slice(0, 64) : null;
}

export function classifyResponse(res: RpcResponse): CallResult {
  if (res.error) {
    const code = codeOf(res.error.code) ?? (typeof res.status === "number" ? `http_${res.status}` : "http_error");
    return { kind: "transport", code };
  }
  const body = res.data;
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return { kind: "transport", code: "no_envelope" };
  }
  const env = body as Record<string, unknown>;
  const flag = "ok" in env ? env.ok : "success" in env ? env.success : undefined;
  if (flag === true) return { kind: "ok", body: env };
  if (flag === false) {
    const code = codeOf(env.error) ?? "no_code";
    const index = (env.detail as { index?: unknown } | null | undefined)?.index;
    return {
      kind: "refused",
      code,
      known: (KNOWN_ENVELOPE_ERRORS as readonly string[]).includes(code),
      ...(typeof index === "number" ? { index } : {}),
    };
  }
  return { kind: "transport", code: "no_envelope" };
}

export class CloudClient {
  constructor(
    private readonly transport: RpcTransport,
    private readonly timeoutMs: number = CLIENT_RPC_TIMEOUT_MS,
  ) {}

  /**
   * BACKLOG-4294 (wire contract part 2 section 1): true while a pass runs whose state answer carried `desktop`. Every
   * row of deals, emails, texts and files then carries this build's number, whatever else the server takes. It is in no
   * content hash. Set by the runner; false between passes.
   * People rows get the key with the first build that sends operations on persons.
   */
  rowsCarryProtocol = false;

  private keyed(rows: JsonValue[]): JsonValue[] {
    return this.rowsCarryProtocol ? rows.map((r) => ({ ...(r as { [key: string]: JsonValue }), protocol: PROTOCOL })) : rows;
  }

  /** `timeoutMs`: a shorter limit for this one call; the request is aborted when it passes. */
  async call(fn: string, args: Record<string, JsonValue>, timeoutMs: number = this.timeoutMs): Promise<CallResult> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const res = await this.transport(fn, args, controller.signal);
      return classifyResponse(res);
    } catch {
      return { kind: "transport", code: controller.signal.aborted ? "timeout" : "network" };
    } finally {
      clearTimeout(timer);
    }
  }

  /** The state read. Not a write: no expected-user argument. */
  async getState(): Promise<CallResult> {
    return this.bare("get_my_cloud_autosave_state", {});
  }

  /** A read that returns a bare object (no ok flag). */
  private async bare(fn: string, args: Record<string, JsonValue>): Promise<CallResult> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    try {
      const res = await this.transport(fn, args, controller.signal);
      if (res.error) return classifyResponse(res);
      // These functions return a bare object (no ok flag).
      const body = res.data;
      if (body && typeof body === "object" && !Array.isArray(body)) {
        return { kind: "ok", body: body as Record<string, unknown> };
      }
      return { kind: "transport", code: "no_envelope" };
    } catch {
      return { kind: "transport", code: controller.signal.aborted ? "timeout" : "network" };
    } finally {
      clearTimeout(timer);
    }
  }

  /**
   * set_my_cloud_autosave. BACKLOG-4263 P2: a turn-off passes this computer's install id (migration 20261123100000
   * :691-692, `p_source_install_id`); without it a turn-off is refused install_required while the rule is on and a
   * computer is active (:721-723). `installId` undefined sends the 3-argument call, for a server without that
   * migration (its state answer has no `switches`).
   */
  setAutosave(expectedUserId: string, enabled: boolean, noticeVersion: number | null, installId?: string): Promise<CallResult> {
    return this.call("set_my_cloud_autosave", {
      p_expected_user_id: expectedUserId,
      p_enabled: enabled,
      p_notice_version: noticeVersion,
      ...(installId !== undefined ? { p_source_install_id: installId } : {}),
    });
  }

  /**
   * BACKLOG-4263 P2: cloud_claim_install (migration 20261123100000 :827-869). Answers {ok:true, active:true}
   * (:842 same, :847 first), {ok:true, active:true, replaced:<old id>} (:868 moved), {ok:false, error:
   * 'computer_not_active', active_since} (:851, rule on and p_replace false), {ok:false, error:'busy'} (:855, a move
   * in the last minute), not_entitled (:839), wrong_account, not_authorized, invalid_input.
   */
  claimInstall(expectedUserId: string, installId: string, replace: boolean): Promise<CallResult> {
    return this.call("cloud_claim_install", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_replace: replace,
    });
  }

  upsertDeal(expectedUserId: string, deal: { [key: string]: JsonValue }): Promise<CallResult> {
    return this.call("cloud_upsert_deal", { p_expected_user_id: expectedUserId, p_deal: this.keyed([deal])[0] });
  }

  deleteDeal(expectedUserId: string, cloudDealId: string): Promise<CallResult> {
    return this.call("cloud_delete_deal", { p_expected_user_id: expectedUserId, p_cloud_deal_id: cloudDealId });
  }

  /**
   * BACKLOG-4263 PR-4c (Q8): erase one removed deal now (migration 20261118110000 `cloud_purge_deal_now`).
   * Answers {ok:true, status:'purged'|'not_found'}; refused not_removed (the deal is live online),
   * wrong_account, not_authorized, invalid_input.
   */
  purgeDealNow(expectedUserId: string, cloudDealId: string): Promise<CallResult> {
    return this.call("cloud_purge_deal_now", { p_expected_user_id: expectedUserId, p_cloud_deal_id: cloudDealId });
  }

  /**
   * cloud_upsert_parties. Checklists and items no longer go this way (BACKLOG-4263 PR-4a): they are sent
   * as todo changes through todoPush, and migration 20261118120000 drops the two old item functions.
   */
  upsertChildren(kind: "party", expectedUserId: string, installId: string, cloudDealId: string, rows: JsonValue[]): Promise<CallResult> {
    void kind;
    return this.call("cloud_upsert_parties", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_cloud_deal_id: cloudDealId,
      p_rows: rows,
    });
  }

  /** BACKLOG-4263 P5: cloud_upsert_messages (migration 20261123130000 :60-153). */
  upsertMessages(expectedUserId: string, installId: string, cloudDealId: string, rows: JsonValue[]): Promise<CallResult> {
    return this.call("cloud_upsert_messages", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_cloud_deal_id: cloudDealId,
      p_rows: this.keyed(rows),
    });
  }

  tombstone(expectedUserId: string, installId: string, kind: string, cloudIds: string[]): Promise<CallResult> {
    return this.call("cloud_tombstone", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_kind: kind,
      p_cloud_ids: cloudIds,
    });
  }

  /** One page of this install's online rows of one kind (migration 20261114130000). */
  listInstallRows(expectedUserId: string, installId: string, kind: string, after: string | null, limit: number): Promise<CallResult> {
    return this.call("cloud_list_install_rows", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_kind: kind,
      p_after: after,
      p_limit: limit,
    });
  }

  /** The user's installs with deal counts (a read; bare object, no ok flag). */
  async listInstalls(): Promise<CallResult> {
    return this.bare("cloud_list_installs", {});
  }

  deleteInstall(expectedUserId: string, installId: string): Promise<CallResult> {
    return this.call("cloud_delete_install", { p_expected_user_id: expectedUserId, p_source_install_id: installId });
  }

  /**
   * cloud_todo_push (migration 20261118110000; contract supabase/contracts/cloud-todo-change-v1.json):
   * at most 200 ops and 1 MB; envelope {ok, results[]} or {ok:false, error}. `sentAt` is this computer's
   * wall time just before the call (the server computes each op's age as sentAt - edited_at).
   */
  todoPush(expectedUserId: string, installId: string, sentAt: string, ops: JsonValue[]): Promise<CallResult> {
    return this.call("cloud_todo_push", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_sent_at: sentAt,
      p_ops: ops,
    });
  }

  /**
   * cloud_todo_pull (migration 20261118110000; contract `pull`): one page of this install's todo changes after
   * `afterSeq`. `horizon` is the value stored with `afterSeq` (null only for a full pull from 0). Envelope
   * {ok, head, rows, next_after, horizon, install_max_edit_seq, resync_required} or {ok:false, error}.
   */
  todoPull(expectedUserId: string, installId: string, afterSeq: number, limit: number, horizon: number | null): Promise<CallResult> {
    return this.call("cloud_todo_pull", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_after_seq: afterSeq,
      p_limit: limit,
      p_horizon: horizon,
    });
  }

  /** cloud_install_status: {ok, removed} — whether this owner's register holds this install. Writes nothing. */
  installStatus(expectedUserId: string, installId: string): Promise<CallResult> {
    return this.call("cloud_install_status", { p_expected_user_id: expectedUserId, p_source_install_id: installId });
  }

  /** cloud_reclaim_install: removes this owner's register row for this install. {ok, removed_entry}. */
  reclaimInstall(expectedUserId: string, installId: string): Promise<CallResult> {
    return this.call("cloud_reclaim_install", { p_expected_user_id: expectedUserId, p_source_install_id: installId });
  }

  /**
   * BACKLOG-4263 PR-6: cloud_todo_history (migration 20261118110000 :1080): the latest rows of one deal, checklist
   * or item of this owner, newest first. {ok, purged, rows[]}. A read.
   */
  todoHistory(expectedUserId: string, entity: "deal" | "checklist" | "item", cloudId: string, limit: number): Promise<CallResult> {
    return this.call("cloud_todo_history", { p_expected_user_id: expectedUserId, p_entity: entity, p_id: cloudId, p_limit: limit });
  }

  /** BACKLOG-4263 PR-6: cloud_list_removed (:1162): this owner's removed deals, and removed checklists and items of live deals. A read. */
  listRemoved(expectedUserId: string): Promise<CallResult> {
    return this.call("cloud_list_removed", { p_expected_user_id: expectedUserId });
  }

  /**
   * BACKLOG-4263 PR-6: cloud_todo_restore (:1108) as the owner (actor cloud_user): an item or checklist through the
   * server core, or a removed deal. {ok, results:[{status, cloud_id}]}.
   */
  todoRestore(expectedUserId: string, entity: "deal" | "checklist" | "item", cloudId: string, opId: string): Promise<CallResult> {
    return this.call("cloud_todo_restore", { p_expected_user_id: expectedUserId, p_entity: entity, p_id: cloudId, p_op_id: opId });
  }

  /**
   * BACKLOG-4263 PR-6: mcp_list_my_connections (migration 20261112170000 :943; `authenticated`): this user's active
   * AI-app connections, read only to name the app behind a todo's `ai_app:<connection id>` actor.
   */
  listMyAiConnections(): Promise<CallResult> {
    return this.call("mcp_list_my_connections", {});
  }

  markDealSynced(expectedUserId: string, installId: string, cloudDealId: string): Promise<CallResult> {
    return this.call("cloud_mark_deal_synced", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_cloud_deal_id: cloudDealId,
    });
  }

  // ---- BACKLOG-4294: the calls for desktop apps (migration 20270113100000; wire contract parts 2, 3 and 5)

  /**
   * cloud_desktop_state: {ok, state: <the old state answer>, desktop: {...}}, or {ok, state} from a server that was
   * rolled back; refused not_authorized, wrong_account, invalid_input. A server without it: PGRST202.
   */
  desktopState(expectedUserId: string, installId: string): Promise<CallResult> {
    return this.call("cloud_desktop_state", { p_expected_user_id: expectedUserId, p_source_install_id: installId, p_protocol: PROTOCOL });
  }

  /** cloud_install_announce: {ok, protocol_required, update_needed, install}; own refusal too_many_computers. */
  announceInstall(expectedUserId: string, installId: string, appVersion: string, platform: string): Promise<CallResult> {
    return this.call("cloud_install_announce", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_protocol: PROTOCOL,
      p_app_version: appVersion,
      p_platform: platform,
    });
  }

  /** cloud_install_ready for the feed of deals: {ok, feed, ready, taken}; `taken` false when it was not stored. */
  installReady(expectedUserId: string, installId: string, ready: boolean, seq: number): Promise<CallResult> {
    return this.call("cloud_install_ready", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_protocol: PROTOCOL,
      p_feed: "deals",
      p_ready: ready,
      p_seq: seq,
    });
  }

  /** cloud_deal_push: {ok, results: [one per operation, never a value]}; at most 200 operations and 1 MB. */
  dealPush(expectedUserId: string, installId: string, sentAt: string, ops: JsonValue[]): Promise<CallResult> {
    return this.call("cloud_deal_push", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_protocol: PROTOCOL,
      p_sent_at: sentAt,
      p_ops: ops,
    });
  }

  /** cloud_deal_pull: {ok, head, rows, next_after, horizon, install_max_edit_seq, resync_required}. */
  dealPull(expectedUserId: string, installId: string, afterSeq: number, limit: number, horizon: number | null): Promise<CallResult> {
    return this.call("cloud_deal_pull", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_protocol: PROTOCOL,
      p_after_seq: afterSeq,
      p_limit: limit,
      p_horizon: horizon,
    });
  }

  // ==================================================================== BACKLOG-4275 PR-5: attachment files (begin)
  // The three calls of the Mac attachment uploader (files.ts). Shapes transcribed from the migration text; codes only.

  /**
   * cloud_register_blob (migration 20261221110000 :190-222): {ok, blob_id, storage_path, state new|pending|uploaded};
   * refused not_entitled, wrong_account, invalid_input, the files gate (:101-127: install_removed, computer_not_active,
   * feature_off, files_off), too_large (:209), quota_exceeded | too_many_pending (:211-213, with quota_bytes,
   * counted_bytes, pending).
   */
  registerBlob(expectedUserId: string, installId: string, sha256: string, sizeBytes: number, mimeType: string | null): Promise<CallResult> {
    return this.call("cloud_register_blob", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_sha256: sha256,
      p_size_bytes: sizeBytes,
      p_mime_type: mimeType,
    });
  }

  /**
   * cloud_confirm_blob (migration 20261123100000, the 3-argument body): {ok, state:'uploaded'}; refused not_found,
   * wrong_account, invalid_input, computer_not_active, object_missing (marker CONFIRM:exists), size_mismatch
   * (marker CONFIRM:size; the blob is fenced).
   */
  confirmBlob(expectedUserId: string, installId: string, blobId: string): Promise<CallResult> {
    return this.call("cloud_confirm_blob", { p_expected_user_id: expectedUserId, p_source_install_id: installId, p_blob_id: blobId });
  }

  /**
   * cloud_upsert_files (migration 20261221110000 :227-344), deal-keyed: {ok, results[{local_id, cloud_id, version,
   * content_hash, status}] | [{local_id, status:'rejected', reason, field?}]}; refused not_entitled, wrong_account, the
   * files gate, not_found (the deal), invalid_input, batch_too_large (500 rows / 16 MB).
   */
  upsertFiles(expectedUserId: string, installId: string, cloudDealId: string, rows: JsonValue[]): Promise<CallResult> {
    return this.call("cloud_upsert_files", {
      p_expected_user_id: expectedUserId,
      p_source_install_id: installId,
      p_cloud_deal_id: cloudDealId,
      p_rows: this.keyed(rows),
    });
  }
  // ==================================================================== BACKLOG-4275 PR-5: attachment files (end)
}
