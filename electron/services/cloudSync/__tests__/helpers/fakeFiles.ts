/**
 * BACKLOG-4275: the attachment functions, the file list, the storage limit's trim and the storage bucket, faked for the
 * desktop uploader's tests. Transcribed from the latest definition of each:
 *   cloud_register_blob :190-222, cloud_upsert_files :227-344, the state answer's storage keys :495-496, :517-520
 *                                                        supabase/migrations/20261221110000_backlog_4275_file_writes.sql
 *   _cloud_files_gate :100-129, _cloud_files_quota :132-153, cloud_confirm_blob :156-186
 *                                                        20261221115000_backlog_4275_files_off.sql
 *   cloud_list_install_rows, kind file :336-401          20261209110000_backlog_4271_message_scope_storage.sql
 *   _cloud_file_stored_bytes :145-152, _cloud_files_trim :174-292   20270103100000_backlog_4275_quota_trim.sql
 * Marker comments name the migration's own markers; the parity test (cloudSyncFiles-4275.test.ts) checks those markers
 * and literals still exist.
 * Hooked in through FakeServer.override; every other function falls through to the FakeServer.
 */
import { createHash, randomUUID } from "crypto";
import type { JsonValue } from "../../jcs";
import type { FileIo, OpenedFile } from "../../files";
import type { FakeServer } from "./fakeServer";

export interface FakeBlob {
  id: string;
  owner: string;
  sha256: string;
  size: number;
  path: string;
  uploaded: boolean;
  fenced: boolean;
}

export interface FakeFileRow {
  id: string;
  owner: string;
  messageKey: string;
  localId: string;
  hash: string;
  version: number;
  blobId: string | null;
  removed: boolean;
  row: Record<string, JsonValue>;
}

const ROW_FIELDS_OK = /^[0-9a-f]{64}$/;

export class FakeFiles {
  /** cloud_release_switches.files_upload (marker FGATE:files_upload). */
  filesUpload = true;
  /** _mcp_impersonating(person) (marker FGATE:support). */
  impersonating = false;
  /** _cloud_erase_job_live() (marker FGATE:erase_live). */
  eraseLive = true;
  /** cloud_autosave_settings.files_enabled (marker FGATE:files_enabled). */
  filesEnabled = true;
  /** _cloud_file_quota_mb(person) * 1048576 (marker QUOTA:bytes). */
  quotaBytes = 5 * 1024 * 1048576;
  /** cloud_autosave_settings.files_over_since, files_over_limit_mb (bytes here), files_over_seen_at. */
  over: { since: number; limit: number; seen: number } | null = null;
  blobs: FakeBlob[] = [];
  rows: FakeFileRow[] = [];
  /** Storage objects by path, with their byte length. */
  objects = new Map<string, number>();
  uploads: Array<{ path: string; size: number; contentType: string }> = [];
  /** Next upload answers (consumed in order); default "ok". */
  uploadAnswers: Array<"ok" | "exists" | { failed: string }> = [];
  /** Optional per-call answer replacing the transcribed one (a lost answer, a transport failure). */
  intercept: ((fn: string, args: Record<string, JsonValue>) => unknown) | null = null;

  constructor(readonly server: FakeServer) {
    const prev = server.override;
    server.override = (fn, args) => {
      if (fn === "cloud_register_blob" || fn === "cloud_confirm_blob" || fn === "cloud_upsert_files") {
        const i = this.intercept?.(fn, args);
        if (i instanceof Error) return i;
        if (i !== undefined) return i as never;
        return { data: this.handle(fn, args), error: null, status: 200 };
      }
      if (fn === "cloud_list_install_rows" && args.p_kind === "file") {
        const i = this.intercept?.(fn, args);
        if (i !== undefined) return i as never;
        return { data: this.listFiles(args), error: null, status: 200 };
      }
      if (fn === "get_my_cloud_autosave_state") {
        const data = this.server.respond(fn, args);
        if (!data || typeof data !== "object") return prev?.(fn, args);
        return { data: { ...data, storage: this.storage((this.server as unknown as { tokenUser: string }).tokenUser) }, error: null, status: 200 };
      }
      if (fn === "cloud_desktop_state" && this.server.desktop.serverStep >= 1) {
        // the desktop's state hands the same answer on under "state" (BACKLOG-4294)
        const data = this.server.respond(fn, args) as { state?: object };
        if (!data.state) return prev?.(fn, args);
        return { data: { ...data, state: { ...data.state, storage: this.storage((this.server as unknown as { tokenUser: string }).tokenUser) } } as never, error: null, status: 200 };
      }
      if (fn === "cloud_tombstone" && args.p_kind === "message") {
        // The message tombstone, then _cloud_message_orphans for messages no live link holds (20261221110000:466-467
        // -> 20261203100000:325-334): their file rows are removed (blob_id NULL) and the blobs no row holds are fenced.
        const data = this.server.respond(fn, args);
        this.orphanFiles();
        return { data, error: null, status: 200 };
      }
      return prev?.(fn, args);
    };
  }

  private orphanFiles(): void {
    const freed: string[] = [];
    for (const row of this.rows) {
      if (row.removed) continue;
      const live = this.server.messages.some((m) => `${m.channelKind}|${m.localId}` === row.messageKey && !m.removed);
      if (live) continue;
      row.removed = true;
      row.version += 1;
      if (row.blobId) freed.push(row.blobId);
      row.blobId = null;
    }
    this.fenceUnreferenced(freed);
  }

  private fenceUnreferenced(ids: string[]): void {
    for (const id of ids) {
      if (!this.rows.some((x) => x.blobId === id)) {
        const b = this.blobs.find((x) => x.id === id);
        if (b) b.fenced = true;
      }
    }
  }

  private gate(uid: string, install: unknown): string | null {
    const s = this.server as unknown as { entitled(): boolean; removedInstalls: Set<string> };
    if (!s.entitled()) return "not_entitled"; // FGATE:entitled
    if (this.impersonating) return "impersonating"; // FGATE:support
    if (s.removedInstalls.has(`${uid}|${install}`)) return "install_removed"; // FGATE:install
    if (this.server.installInactive(install)) return "computer_not_active"; // FGATE:active
    if (!this.server.messagesUpload) return "feature_off"; // FGATE:messages_upload
    if (!this.filesUpload) return "feature_off"; // FGATE:files_upload
    if (!this.eraseLive) return "feature_off"; // FGATE:erase_live
    if (!this.filesEnabled) return "files_off"; // FGATE:files_enabled
    return null;
  }

  private quota(uid: string, sha: string | null, size: number): { reason: string | null; pending: number } {
    const all = this.blobs.filter((b) => b.owner === uid); // QUOTA:counted: fenced ones too, until they are erased
    const counted = this.countedBytes(uid);
    const pending = all.filter((b) => !b.uploaded).length;
    const adds = sha !== null && all.some((b) => b.sha256 === sha && !b.fenced) ? 0 : Math.max(size, 0); // QUOTA:same_content
    const reason = adds === 0 ? null : pending >= 40 ? "too_many_pending" : counted + adds <= this.quotaBytes ? null : "quota_exceeded"; // QUOTA:pending_cap, QUOTA:total
    return { reason, pending };
  }

  countedBytes(uid: string): number {
    return this.blobs.filter((b) => b.owner === uid).reduce((n, b) => n + b.size, 0);
  }

  /** The state answer's storage object (STATE:quota). */
  storage(uid: string): Record<string, JsonValue> {
    const counted = this.countedBytes(uid);
    const used = this.blobs.filter((b) => b.owner === uid && b.uploaded && !b.fenced).reduce((n, b) => n + b.size, 0);
    return { used_bytes: used, quota_bytes: this.quotaBytes, counted_bytes: counted, over_quota: counted > this.quotaBytes };
  }

  /** cloud_list_install_rows, kind file (LIST:file): a row's deal is its message's first live link. */
  private listFiles(a: Record<string, JsonValue>): unknown {
    const uid = (this.server as unknown as { tokenUser: string }).tokenUser;
    if (a.p_expected_user_id !== uid) return { ok: false, error: "wrong_account" };
    const limit = Math.min(Math.max(typeof a.p_limit === "number" ? a.p_limit : 1000, 1), 1000); // CAP:list_rows
    const deal = (id: string) => {
      const live = this.server.deals.find((d) => d.id === id);
      const d = live ?? this.server.softRemovedDeals.find((x) => x.id === id);
      return d && d.owner === uid && d.install === a.p_source_install_id ? { removed: !live } : null; // INSTALL:list_rows
    };
    const all: Array<{ cloud_id: string; cloud_deal_id: string; local_id: string; content_hash: string; removed: boolean }> = [];
    for (const row of this.rows.filter((x) => x.owner === uid)) {
      const link = this.server.messages
        .filter((m) => `${m.channelKind}|${m.localId}` === row.messageKey && !m.removed)
        .sort((x, y) => (x.id < y.id ? -1 : 1))[0];
      const d = link ? deal(link.dealId) : null;
      if (d) all.push({ cloud_id: row.id, cloud_deal_id: link.dealId, local_id: row.localId, content_hash: row.hash, removed: row.removed || d.removed });
    }
    all.sort((x, y) => (x.cloud_id < y.cloud_id ? -1 : 1));
    const after = typeof a.p_after === "string" ? a.p_after : null;
    const page = all.filter((x) => after === null || x.cloud_id > after).slice(0, limit);
    return { ok: true, rows: page, next_after: page.length === limit ? page[page.length - 1].cloud_id : null };
  }

  // ---------------------------------------------------------------- the trim and the erase run

  /** _cloud_file_stored_bytes: uploaded, unfenced blobs that a live file row holds (STORED:unfenced). */
  storedBytes(uid: string): number {
    return this.held(uid).reduce((n, b) => n + b.size, 0);
  }

  private held(uid: string): FakeBlob[] {
    return this.blobs.filter((b) => b.owner === uid && b.uploaded && !b.fenced && this.rows.some((x) => x.blobId === b.id && !x.removed));
  }

  private detach(uid: string, blobId: string): void {
    for (const row of this.rows) {
      if (row.owner !== uid || row.blobId !== blobId || row.removed) continue;
      row.hash = createHash("sha256").update(`trim:${row.version}:${row.hash}`, "utf8").digest("hex"); // TRIM:hash
      row.version += 1;
      row.blobId = null;
      row.row = { ...row.row, not_saved_reason: "quota_exceeded", blob_sha256: null }; // TRIM:detach
    }
    this.fenceUnreferenced([blobId]); // TRIM:fence
  }

  /** Takes one attachment's online bytes away as the trim does, whatever the limit and the clock say. */
  trimFile(localId: string): void {
    const row = this.rows.find((x) => x.localId === localId && x.blobId !== null);
    if (!row) throw new Error("no online bytes");
    this.detach(row.owner, row.blobId!);
  }

  /** _cloud_files_trim for one person; returns the number of blobs taken. */
  trimRun(uid: string, now: number): number {
    const limit = this.quotaBytes;
    let stored = this.storedBytes(uid);
    if (stored <= limit) {
      this.over = null; // TRIM:edge, TRIM:clear
      return 0;
    }
    const was = this.over;
    if (!was || was.limit !== limit || was.seen < now - 3 * 3_600_000) {
      this.over = { since: now, limit, seen: now }; // TRIM:restart, TRIM:gap, TRIM:start
      return 0;
    }
    was.seen = now; // TRIM:seen
    if (was.since > now - 24 * 3_600_000) return 0; // TRIM:wait
    const age = (b: FakeBlob) =>
      this.rows
        .filter((x) => x.blobId === b.id && !x.removed)
        .map((x) => {
          const m = this.server.messages.find((y) => `${y.channelKind}|${y.localId}` === x.messageKey);
          return String(m?.row.sent_at ?? m?.row.received_at ?? "");
        })
        .sort()
        .pop() ?? ""; // TRIM:age
    const byAge = this.held(uid).map((b) => ({ b, age: age(b) }));
    byAge.sort((x, y) => (x.age !== y.age ? (x.age < y.age ? -1 : 1) : x.b.id < y.b.id ? -1 : 1));
    let taken = 0;
    for (const { b } of byAge) {
      if (stored <= limit) break; // TRIM:until_fits
      stored -= b.size;
      this.detach(uid, b.id);
      taken++;
    }
    this.over = null; // TRIM:done
    return taken;
  }

  /** Deletes the fenced blobs nothing refers to, with their objects: only now do they leave the counted total. */
  eraseFenced(): number {
    const gone = this.blobs.filter((b) => b.fenced && !this.rows.some((x) => x.blobId === b.id));
    this.blobs = this.blobs.filter((b) => !gone.includes(b));
    for (const b of gone) this.objects.delete(b.path);
    return gone.length;
  }

  /** One live erase run (cloud_blob_erase_claim: the trim first, then the fenced blobs). */
  eraseRun(uid: string, now: number): { trimmed: number; erased: number } {
    return { trimmed: this.trimRun(uid, now), erased: this.eraseFenced() };
  }

  private handle(fn: string, a: Record<string, JsonValue>): unknown {
    const uid = (this.server as unknown as { tokenUser: string }).tokenUser;
    if (a.p_expected_user_id !== uid) return { ok: false, error: "wrong_account" };
    if (fn === "cloud_register_blob") {
      if (a.p_source_install_id === null || a.p_source_install_id === undefined) return { ok: false, error: "invalid_input" };
      const g = this.gate(uid, a.p_source_install_id); // GATE:files:register
      if (g) return { ok: false, error: g };
      const sha = a.p_sha256 as string;
      const size = a.p_size_bytes as number;
      if (typeof sha !== "string" || !ROW_FIELDS_OK.test(sha) || typeof size !== "number" || size <= 0) return { ok: false, error: "invalid_input" };
      if (size > 52428800) return { ok: false, error: "too_large" }; // CAP:blob
      const q = this.quota(uid, sha, size); // QUOTA:register
      if (q.reason) return { ok: false, error: q.reason, quota_bytes: this.quotaBytes, counted_bytes: this.countedBytes(uid), pending: q.pending };
      let b = this.blobs.find((x) => x.owner === uid && x.sha256 === sha && !x.fenced);
      let state: string;
      if (!b) {
        const id = randomUUID();
        b = { id, owner: uid, sha256: sha, size, path: `${uid}/${id}`, uploaded: false, fenced: false };
        this.blobs.push(b);
        state = "new";
      } else state = b.uploaded ? "uploaded" : "pending";
      return { ok: true, blob_id: b.id, storage_path: b.path, state };
    }
    if (fn === "cloud_confirm_blob") {
      if (this.server.installInactive(a.p_source_install_id)) return { ok: false, error: "computer_not_active" }; // GATE:active:confirm
      const g = this.gate(uid, a.p_source_install_id); // GATE:files:confirm
      if (g) return { ok: false, error: g };
      const b = this.blobs.find((x) => x.id === a.p_blob_id && x.owner === uid && !x.fenced); // OWNER:confirm
      if (!b) return { ok: false, error: "not_found" };
      if (b.uploaded) return { ok: true, state: "uploaded" }; // CONFIRM:already
      const size = this.objects.get(b.path);
      if (size === undefined) return { ok: false, error: "object_missing" }; // CONFIRM:exists
      if (size !== b.size) {
        b.fenced = true; // CONFIRM:fence
        return { ok: false, error: "size_mismatch" }; // CONFIRM:size
      }
      b.uploaded = true;
      return { ok: true, state: "uploaded" };
    }
    // cloud_upsert_files
    const g = this.gate(uid, a.p_source_install_id); // GATE:files:write
    if (g) return { ok: false, error: g };
    const deal = this.server.deals.find((d) => d.id === a.p_cloud_deal_id && d.owner === uid && d.install === a.p_source_install_id); // OWNER:files, INSTALL:files
    if (!deal) return { ok: false, error: "not_found" };
    const rows = a.p_rows as Array<Record<string, JsonValue>>;
    if (!Array.isArray(rows)) return { ok: false, error: "invalid_input" };
    if (rows.length > 500) return { ok: false, error: "batch_too_large" }; // CAP:rows:files
    if (Buffer.byteLength(JSON.stringify(rows), "utf8") > 16777216) return { ok: false, error: "batch_too_large" }; // CAP:bytes:files
    for (const [i, r] of rows.entries()) {
      if (
        typeof r.local_id !== "string" || r.local_id.length < 1 || r.local_id.length > 200 ||
        typeof r.content_hash !== "string" || !ROW_FIELDS_OK.test(r.content_hash) ||
        (r.message_channel_kind !== "email" && r.message_channel_kind !== "text") ||
        typeof r.message_local_id !== "string" || r.message_local_id.length < 1 || r.message_local_id.length > 200
      ) {
        return { ok: false, error: "invalid_input", detail: { index: i } };
      }
    }
    const out: unknown[] = [];
    const oldBlobs: string[] = [];
    for (const r of rows) {
      let bad: string | null = null;
      if (typeof r.filename !== "string" || [...r.filename].length < 1 || [...r.filename].length > 1000) bad = "filename";
      if (!bad && r.mime_type !== null && r.mime_type !== undefined && (typeof r.mime_type !== "string" || r.mime_type.length > 255)) bad = "mime_type";
      if (!bad && r.not_saved_reason !== null && r.not_saved_reason !== undefined && !["too_large", "no_local_file", "quota_exceeded"].includes(r.not_saved_reason as string)) bad = "not_saved_reason";
      if (!bad && r.blob_sha256 !== null && r.blob_sha256 !== undefined && !ROW_FIELDS_OK.test(String(r.blob_sha256))) bad = "blob_sha256";
      if (!bad && r.text_content !== null && r.text_content !== undefined && (typeof r.text_content !== "string" || [...r.text_content].length > 200000)) bad = "text_content";
      if (!bad && !["none", "extracted", "empty", "not_extracted"].includes((r.text_state as string) ?? "none")) bad = "text_state";
      if (bad) {
        out.push({ local_id: r.local_id, status: "rejected", reason: "invalid_value", field: bad });
        continue;
      }
      const msg = this.server.messages.find(
        (m) => m.owner === uid && m.channelKind === r.message_channel_kind && m.localId === r.message_local_id && !m.removed && m.dealId === deal.id,
      ); // OWNER:filemessage, FILE:livelink
      if (!msg) {
        out.push({ local_id: r.local_id, status: "rejected", reason: "parent_missing" });
        continue;
      }
      let blobId: string | null = null;
      if (r.blob_sha256 !== null && r.blob_sha256 !== undefined) {
        const b = this.blobs.find((x) => x.owner === uid && x.sha256 === r.blob_sha256 && x.uploaded && !x.fenced); // FILE:uploaded, FILE:unfenced
        if (!b) {
          out.push({ local_id: r.local_id, status: "rejected", reason: "blob_unavailable" });
          continue;
        }
        blobId = b.id;
      }
      const key = `${msg.channelKind}|${msg.localId}`;
      let cur = this.rows.find((x) => x.messageKey === key && x.localId === r.local_id); // FILE:key
      if (!cur) {
        cur = { id: randomUUID(), owner: uid, messageKey: key, localId: r.local_id as string, hash: r.content_hash as string, version: 0, blobId: null, removed: false, row: {} };
        this.rows.push(cur);
      }
      const status = cur.version > 0 && !cur.removed && cur.hash === r.content_hash ? "unchanged" : "applied"; // FILE:status (_cloud_row_status, no base_version)
      if (status === "applied") {
        const oldBlob = cur.blobId;
        cur.hash = r.content_hash as string;
        cur.version += 1;
        cur.blobId = blobId;
        cur.row = { ...r };
        cur.removed = false;
        if (oldBlob !== null && oldBlob !== blobId) oldBlobs.push(oldBlob);
      }
      out.push({ local_id: r.local_id, cloud_id: cur.id, version: cur.version, content_hash: cur.hash, status });
    }
    // FILE:fence -> _cloud_fence_unreferenced: a replaced blob no file row references any more is fenced (the erase
    // job then deletes its bytes).
    this.fenceUnreferenced(oldBlobs);
    return { ok: true, results: out };
  }
}

/** Stored files of the fake computer: plaintext by storage path. */
export class FakeDisk implements FileIo {
  files = new Map<string, Buffer>();
  reads: string[] = [];
  opens: string[] = [];
  /** Files opened and not closed: 0 after every pass. */
  openHandles = 0;
  failRead = new Set<string>();
  /** Runs inside a read, before the bytes are returned (an IPC handler landing between two awaits). */
  onRead: ((p: string) => void) | null = null;
  /** Runs inside an upload, before it answers. */
  onUpload: ((p: string) => void) | null = null;
  /** reset() calls (sign-out), and the slot answer the step reads before register. */
  resets = 0;
  slotFree = true;
  constructor(readonly fakeFiles: FakeFiles) {}

  async open(p: string): Promise<OpenedFile | null> {
    this.opens.push(p);
    const b = this.files.get(p);
    if (!b) return null;
    this.openHandles++;
    return {
      size: b.length,
      read: async () => {
        this.reads.push(p);
        this.onRead?.(p);
        if (this.failRead.has(p)) throw new Error(`ENOENT: no such file or directory, open '${p}'`);
        return b;
      },
      close: async () => {
        this.openHandles--;
      },
    };
  }
  uploadSlotFree(): boolean {
    return this.slotFree;
  }
  reset(): void {
    this.resets++;
  }
  async upload(objectPath: string, bytes: Buffer, contentType: string) {
    this.onUpload?.(objectPath);
    const answer = this.fakeFiles.uploadAnswers.shift() ?? "ok";
    if (answer === "ok") {
      if (this.fakeFiles.objects.has(objectPath)) return "exists" as const;
      this.fakeFiles.objects.set(objectPath, bytes.length);
      this.fakeFiles.uploads.push({ path: objectPath, size: bytes.length, contentType });
    }
    return answer;
  }
}

export const sha256 = (b: Buffer) => createHash("sha256").update(b).digest("hex");
