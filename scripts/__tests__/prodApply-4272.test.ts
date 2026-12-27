/**
 * @jest-environment node
 */

/**
 * BACKLOG-4272: scripts/prod-sql/keepr-prod-apply.js and supabase/tests/backlog-4272-release/RELEASE-LIST.txt.
 * The tool is required in-process and every case passes a stub transport, a stub keychain reader, a stub git and an
 * os.tmpdir() root. Listed file bytes are read from git blobs at HEAD, so the md5s hold on a CRLF checkout too.
 * Transport answer shapes are transcribed from the hosted-test probes P1-P4 (BACKLOG-4272, 2026-12-14).
 */
import { execFileSync, spawnSync } from "child_process";
import { createHash } from "crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "fs";
import os from "os";
import path from "path";

const ROOT = path.join(__dirname, "../..");
const TOOL = path.join(ROOT, "scripts/prod-sql/keepr-prod-apply.js");
// eslint-disable-next-line @typescript-eslint/no-var-requires
const tool = require("../prod-sql/keepr-prod-apply.js");

const md5 = (b: Buffer | string) => createHash("md5").update(b).digest("hex");
// Memoized by path: HEAD does not move during a run, and the list names chunk-500-pre.sql 310 times (the marker test alone
// would otherwise spawn one `git show` per pair of listed applies).
const BLOBS = new Map<string, Buffer>();
const blob = (p: string): Buffer => {
  let b = BLOBS.get(p);
  if (b === undefined) { b = execFileSync("git", ["show", `HEAD:${p}`], { cwd: ROOT, maxBuffer: 1 << 26 }); BLOBS.set(p, b); }
  return b;
};

// ---- the transaction-control scanner (review S4): first word of each top-level statement ----
const TX_WORDS = ["BEGIN", "START", "COMMIT", "END", "ABORT", "ROLLBACK", "SAVEPOINT", "RELEASE", "PREPARE"];
function txControl(sql: string): string | null {
  let cur = "";
  const check = (): string | null => {
    const w = /^\s*([A-Za-z_]+)/.exec(cur);
    cur = "";
    return w && TX_WORDS.includes(w[1].toUpperCase()) ? `top-level ${w[1]}` : null;
  };
  let i = 0;
  while (i < sql.length) {
    const c = sql[i];
    if (sql.startsWith("--", i)) { const nl = sql.indexOf("\n", i); i = nl < 0 ? sql.length : nl; cur += " "; continue; }
    if (sql.startsWith("/*", i)) {
      let depth = 0;
      do {
        if (i >= sql.length) return "unterminated comment";
        if (sql.startsWith("/*", i)) { depth++; i += 2; } else if (sql.startsWith("*/", i)) { depth--; i += 2; } else i++;
      } while (depth > 0);
      cur += " "; continue;
    }
    if (c === "'" || c === '"') {
      const esc = c === "'" && /(^|[^A-Za-z0-9_$])[Ee]$/.test(cur);
      for (i++; ; i++) {
        if (i >= sql.length) return "unterminated quote";
        if (esc && sql[i] === "\\") { i++; continue; }
        if (sql[i] === c) { if (sql[i + 1] === c) { i++; continue; } i++; break; }
      }
      cur += ` ${c}${c}`; continue;
    }
    if (c === "$" && !/[A-Za-z0-9_$]/.test(sql[i - 1] || "")) {
      const m = /\$([A-Za-z_][A-Za-z0-9_]*)?\$/y;
      m.lastIndex = i;
      const hit = m.exec(sql);
      if (hit) {
        const end = sql.indexOf(hit[0], i + hit[0].length);
        if (end < 0) return "unterminated dollar quote";
        i = end + hit[0].length; cur += " $$"; continue;
      }
    }
    if (c === ";") { const r = check(); if (r) return r; i++; continue; }
    cur += c; i++;
  }
  return check();
}

// ---- the list ----
type Entry = { seq: number; kind: string; path: string; md5: string; bytes: number };
const LIST_TEXT = readFileSync(path.join(ROOT, tool.LIST_REL), "utf8").replace(/\r\n/g, "\n");
const LIST: Entry[] = LIST_TEXT.split("\n").filter((l) => l && !l.startsWith("#")).map((l) => {
  const [seq, kind, p, m, bytes] = l.split("|");
  return { seq: Number(seq), kind, path: p, md5: m, bytes: Number(bytes) };
});

function deriveList(): Array<[string, string]> {
  const order = blob("supabase/tests/backlog-4263-prod/apply-order.txt").toString("utf8").split("\n");
  const tree = execFileSync("git", ["ls-tree", "-r", "--name-only", "HEAD", "supabase/tests"], { cwd: ROOT, encoding: "utf8" }).split("\n");
  const out: Array<[string, string]> = [["read", "supabase/tests/backlog-4272-release/probe-session.sql"], ["read", "supabase/tests/backlog-4272-release/opening-read.sql"]];
  for (let ln = 8; ln <= 46; ln++) {
    if (ln >= 11 && ln <= 14) continue;
    const f = order[ln - 1].split("|").map((s) => s.trim());
    const wrappers = tree.filter((p) => p.endsWith(`/apply-${f[0]}.sql`));
    expect(wrappers).toHaveLength(1);
    const pc = f[4].replace(/^postcheck: /, "");
    if (f[0] === "20261210100000") out.push(["read", "supabase/tests/backlog-4272-release/preread-20261210100000.sql"]);
    out.push(["apply", wrappers[0]], ["read", pc.startsWith("../") ? `supabase/tests/${pc.slice(3)}` : `supabase/tests/backlog-4263-prod/${pc}`]);
    if (f[0] === "20261118190000") out.push(["read", "supabase/tests/backlog-4263-prod/postcheck-final.sql"]);
    if (f[0] === "20261210100000") {
      out.push(["read", "supabase/tests/backlog-4263-prod/postcheck-final-4268.sql"], ["read", "supabase/tests/backlog-4257-prod/postcheck-20261117120000.sql"]);
    }
  }
  // Entries 077-084 (BACKLOG-4284): state read, starting-state final, apply-order lines 47-48 each with its post-check,
  // the final, the state read again.
  const state = "supabase/tests/backlog-4272-release/state-read-4284.sql";
  out.push(["read", state], ["read", "supabase/tests/backlog-4263-prod/postcheck-final-4268.sql"]);
  for (const ln of [47, 48]) {
    const f = order[ln - 1].split("|").map((s) => s.trim());
    const wrappers = tree.filter((p) => p.endsWith(`/apply-${f[0]}.sql`));
    expect(wrappers).toHaveLength(1);
    out.push(["apply", wrappers[0]], ["read", `supabase/tests/backlog-4263-prod/${f[4].replace(/^postcheck: /, "")}`]);
  }
  out.push(["read", "supabase/tests/backlog-4263-prod/postcheck-final-4284w.sql"], ["read", state]);
  // Entries 085-095, sitting A (BACKLOG-4284 20261217120000, then BACKLOG-4271 20261220100000 and 20261220110000):
  // state read, starting-state final, apply-order lines 49-51 each with its post-check; final-4284c after
  // 20261217120000, final-s3b1 after 20261220100000; the state read again. The list ends here, so the sender deletes
  // the arm after 095 by itself.
  const state71 = "supabase/tests/backlog-4272-release/state-read-4271.sql";
  const d = "supabase/tests/backlog-4263-prod";
  out.push(["read", state71], ["read", `${d}/postcheck-final-4284w.sql`]);
  for (let ln = 49; ln <= 51; ln++) {
    const f = order[ln - 1].split("|").map((s) => s.trim());
    const wrappers = tree.filter((p) => p.endsWith(`/apply-${f[0]}.sql`));
    expect(wrappers).toHaveLength(1);
    out.push(["apply", wrappers[0]], ["read", `${d}/${f[4].replace(/^postcheck: /, "")}`]);
    if (f[0] === "20261217120000") out.push(["read", `${d}/postcheck-final-4284c.sql`]);
    if (f[0] === "20261220100000") out.push(["read", `${d}/postcheck-final-s3b1.sql`]);
  }
  out.push(["read", state71]);
  // Sitting B on a new arm: state read; apply-order line 52 (20261220120000) as CHUNK_ENTRIES chunk requests and the
  // final request, its post-check, a state read and final-4271sw; line 53 (20261220130000) with its post-check, the
  // ANALYZE file, the reader-plan read and final-x3; the state read again.
  out.push(["read", state71]);
  for (let ln = 52; ln <= 53; ln++) {
    const f = order[ln - 1].split("|").map((s) => s.trim());
    const pc = `${d}/${f[4].replace(/^postcheck: /, "")}`;
    if (f[0] === "20261220120000") {
      // 097: the 1,250 request already ok (097.2); then the 500 requests with a size read before every SIZE_EVERY of them
      out.push(["apply", DONE_097[0]]);
      for (let i = 0; i < CHUNK_ENTRIES; i++) {
        if (i % SIZE_EVERY === 0) out.push(["read", SIZE_READ_FILE]);
        out.push(["apply", CHUNK_FILE]);
      }
      out.push(["apply", FINAL_FILE], ["read", pc], ["read", state71], ["read", `${d}/postcheck-final-4271sw.sql`]);
      continue;
    }
    expect(f[0]).toBe("20261220130000");
    const wrappers = tree.filter((p) => p.endsWith(`/apply-${f[0]}.sql`));
    expect(wrappers).toHaveLength(1);
    out.push(["read", VACUUM_READ_FILE], ["apply", wrappers[0]], ["read", pc], ["apply", ANALYZE_FILE], ["read", READER_PLAN_FILE],
      ["read", `${d}/postcheck-final-x3.sql`]);
  }
  out.push(["read", state71]);
  // Sitting C on a new arm (BACKLOG-4276, made by gen_4276.py): state read, starting-state final (final-x3, as the last
  // final of sitting B), the pre-read; apply-order lines 54-58 each with its post-check and its final 4276t1..t5, a guard
  // read before every apply but the first; the state read again.
  out.push(["read", STATE76], ["read", `${d}/postcheck-final-x3.sql`], ["read", PREREAD76]);
  for (let ln = 54; ln <= 58; ln++) {
    const f = order[ln - 1].split("|").map((s) => s.trim());
    expect(f[0]).toBe(VERSIONS_4276[ln - 54]);
    const wrappers = tree.filter((p) => p.endsWith(`/apply-${f[0]}.sql`));
    expect(wrappers).toEqual([`supabase/tests/backlog-4276/apply-${f[0]}.sql`]);
    if (ln > 54) out.push(["read", GUARD76]);
    out.push(["apply", wrappers[0]], ["read", `${d}/${f[4].replace(/^postcheck: /, "")}`], ["read", `${d}/postcheck-final-4276t${ln - 53}.sql`]);
  }
  out.push(["read", STATE76]);
  // Entries 449-453 on a new arm (BACKLOG-4276 20261220200000, made by gen_4276tc.py): pre-read, apply (apply-order line 59),
  // the kit's post-check, the final 4276tc, the post-read.
  const tcRow = order[58].split("|").map((x) => x.trim());
  expect(tcRow[0]).toBe(TC_VERSION);
  expect(tree.filter((p) => p.endsWith(`/apply-${TC_VERSION}.sql`))).toEqual([TC_APPLY]);
  out.push(["read", TC_PREREAD], ["apply", TC_APPLY], ["read", TC_KIT_POST], ["read", TC_FINAL], ["read", TC_POSTREAD]);
  // Entries 454-465, sitting 1 on a new arm (BACKLOG-4275, made by gen_4275.py): pre-read, apply-order lines 60-62 each with its
  // post-check and its final 4275f1..f3; a mid-read before the third apply, the post-read before the last final.
  out.push(["read", CARD75.preread]);
  VERSIONS_4275.forEach((v, i) => {
    const row = order[59 + i].split("|").map((x) => x.trim());
    expect(row[0]).toBe(v);
    expect(tree.filter((p) => p.endsWith(`/apply-${v}.sql`))).toEqual([`supabase/tests/backlog-4275/apply-${v}.sql`]);
    if (i === 2) out.push(["read", CARD75.midread]);
    out.push(["apply", `supabase/tests/backlog-4275/apply-${v}.sql`], ["read", `${d}/${row[4].replace(/^postcheck: /, "")}`]);
    if (i === 2) out.push(["read", CARD75.postread]);
    out.push(["read", `${d}/postcheck-final-4275f${i + 1}.sql`]);
  });
  // Entries 466-476, sitting 2 on a new arm (BACKLOG-4292, made by gen_4292.py): pre-read, apply-order lines 63-66 each with the
  // card's own post-check, the post-read, then the cumulative post-check of entry 465 again.
  out.push(["read", CARD92.preread]);
  VERSIONS_4292.forEach((v, i) => {
    expect(order[62 + i].split("|")[0].trim()).toBe(v);
    expect(tree.filter((p) => p.endsWith(`/apply-${v}.sql`))).toEqual([`supabase/tests/backlog-4292/apply-${v}.sql`]);
    out.push(["apply", `supabase/tests/backlog-4292/apply-${v}.sql`], ["read", `supabase/tests/backlog-4272-release/postcheck-4292d${i + 1}.sql`]);
  });
  out.push(["read", CARD92.postread], ["read", `${d}/postcheck-final-4275f3.sql`]);
  // Sitting 3 on a new arm (BACKLOG-4276, made by gen_4276s3.py): pre-read, 20261229100000 and its raising check, 20261229110000 and
  // its post-check, the post-read, the final 4276t6.
  for (const v of VERSIONS_S3) {
    expect(order.filter((l) => l.startsWith(`${v} |`))).toHaveLength(1);
    expect(tree.filter((p) => p.endsWith(`/apply-${v}.sql`))).toEqual([S3_APPLY[v]]);
  }
  out.push(["read", CARD_S3.preread], ["apply", S3_APPLY[VERSIONS_S3[0]]], ["read", CARD_S3.check], ["apply", S3_APPLY[VERSIONS_S3[1]]],
    ["read", `${d}/postcheck-${VERSIONS_S3[1]}.sql`], ["read", CARD_S3.postread], ["read", `${d}/postcheck-final-4276t6.sql`]);
  // Sitting 4 on a new arm (BACKLOG-4293, 4295, 4297, made by gen_4293s4.py): pre-read and plan baseline; then per migration the
  // card's own read, the cumulative post-check, and the final where one ends there; the plan again after the second; the post-read.
  for (const v of VERSIONS_S4) {
    expect(order.filter((l) => l.startsWith(`${v} |`))).toHaveLength(1);
    expect(tree.filter((p) => p.endsWith(`/apply-${v}.sql`))).toEqual([S4_APPLY[v]]);
  }
  const s4 = (n: string): [string, string] => ["read", `supabase/tests/backlog-4272-release/${n}-4293s4.sql`];
  const cum = (n: string): [string, string] => ["read", `${d}/postcheck-${n}.sql`];
  const [g1, g2, w1, p1, g3] = VERSIONS_S4;
  out.push(s4("preread"), s4("plan-before"), ["apply", S4_APPLY[g1]], s4("check-g1"), cum(g1), ["apply", S4_APPLY[g2]], s4("check-g2"), cum(g2), s4("plan-after"),
    ["apply", S4_APPLY[w1]], s4("check-w1"), cum(w1), cum("final-4295w1"), ["apply", S4_APPLY[p1]], cum(p1), cum("final-4297p1"),
    ["apply", S4_APPLY[g3]], cum(g3), s4("postread"), cum("final-4293p2b"));
  // The seven reads before 5A, then sittings 5A and 5B, each on a new arm (BACKLOG-4275, 4297, 4294, 4305, made by gen_4297s5.py): the
  // seven reads in the form that answers a row; the pre-read; then per migration
  // the card's own check, the cumulative post-check and its final; 5B opens with the last check of 5A; the last migration has its
  // kit's own post-check and the post-read.
  for (const v of VERSIONS_S5) expect(order.filter((l) => l.startsWith(`${v} |`))).toHaveLength(1);
  const s5 = (n: string): [string, string] => ["read", `supabase/tests/backlog-4272-release/${n}-4297s5.sql`];
  for (const n of S5_READS) out.push(s5(`survey-${n}`));
  out.push(s5("preread"));
  VERSIONS_S5.forEach((v, i) => {
    if (i === 3) out.push(s5("check-c06"));
    out.push(["apply", S5_APPLY[v]], i < 5 ? s5(`check-c${v.slice(6, 8)}`) : ["read", `supabase/tests/backlog-4305/postcheck-${v}.sql`], cum(v));
    if (i === 5) out.push(s5("postread"));
    out.push(cum(`final-${S5_FINALS[i]}`));
  });
  // Sitting 6 on a new arm (BACKLOG-4306, made by gen_4306s6.py): opening read, the apply, the kit's own post-check, the cumulative one, the post-read, the final.
  expect(order.filter((l) => l.startsWith(`${CARD_S6.version} |`))).toHaveLength(1);
  out.push(["read", CARD_S6.preread], ["apply", CARD_S6.apply], ["read", CARD_S6.kitpost], cum(CARD_S6.version), ["read", CARD_S6.postread], cum("final-4306"));
  return out;
}

// Sitting B (BACKLOG-4271, rulings cd235973 and a5cd8ac1, written by supabase/tests/backlog-4272-release/gen_4271b.py):
// 096 and 097 are already ok (097 = the 1,250 request the sender logged ok as 097.2, at that path and md5, so `next` skips
// it); then 20261220120000 is sent as CHUNK_ENTRIES identical 500-link requests with the count before t0, a size read
// before the first and after every SIZE_EVERY of them, then FINAL_FILE (the migration's pre-check and post-check and its
// ledger row). Arm only if chunk-read-4271-500.sql's chunks_needed_500 <= CHUNK_ENTRIES - 2 (README).
const SW = "supabase/tests/backlog-4271-sw";
const CHUNK_SIZE = 500;
const CHUNK_ENTRIES = 310;
const SIZE_EVERY = 50;
const SIZE_READS = Math.ceil(CHUNK_ENTRIES / SIZE_EVERY);
const CHUNK_FILE = `${SW}/chunk-${CHUNK_SIZE}-pre.sql`;
const DONE_097: [string, string, number] = [`${SW}/chunk-1250.sql`, "cd94e595b51088a8c6830fe75527423d", 3450];
const SIZE_READ_FILE = "supabase/tests/backlog-4272-release/size-read-4271.sql";
const FINAL_SEQ = 98 + CHUNK_ENTRIES + SIZE_READS;
const FINAL_FILE = `${SW}/final-20261220120000.sql`;
const READER_PLAN_FILE = `${SW}/reader-plan-read-4271.sql`;
const ANALYZE_FILE = "supabase/tests/backlog-4272-release/analyze-after-20261220130000.sql";
const VACUUM_READ_FILE = "supabase/tests/backlog-4272-release/vacuum-read-4271.sql";
// Apply entries that are not migration wrappers: [path, the file's only statement, or null when it has several].
const NON_WRAPPER_APPLIES: Array<[string, string | null]> = [[DONE_097[0], null], [CHUNK_FILE, null], [FINAL_FILE, null],
  [ANALYZE_FILE, "ANALYZE public.cloud_message_links;"]];
// Non-wrapper applies that write a migration's ledger row: they count as that version in the order and finals tests.
const LEDGER_APPLIES: Record<string, string> = { [FINAL_FILE]: "20261220120000" };
// The chunk statement ruled for production (247 8f61800e item 4): probe kit commit 7b972ffed,
// supabase/tests/backlog-4271-idx/probe-idx-c5-chunks-b2500-90k.sql lines 171-175, copy table names swapped.
const PROBE_COMMIT = "7b972ffed477d6298c50b7b407bfd2b50ed4e544";
const PROBE_FILE = "supabase/tests/backlog-4271-idx/probe-idx-c5-chunks-b2500-90k.sql";
const RULED_UPDATE = "UPDATE public.cloud_message_links l SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)\n"
  + "  FROM public.cloud_messages m\n"
  + " WHERE m.id = l.cloud_message_id\n"
  + "   AND l.id IN (SELECT id FROM public.cloud_message_links WHERE sort_at IS NULL LIMIT 2500)\n"
  + "   AND l.sort_at IS NULL;\n";
const RULED_UPDATE_MD5 = "39d825b988943fd2ff59ffcbdb42001a";
const MIGRATION_120000 = "supabase/migrations/20261220120000_backlog_4271_link_sort_key_backfill.sql";
// Sitting C (BACKLOG-4276): files written by supabase/tests/backlog-4272-release/gen_4276.py.
const VERSIONS_4276 = ["20261220150000", "20261220160000", "20261220170000", "20261220180000", "20261220190000"];
const STATE76 = "supabase/tests/backlog-4272-release/state-read-4276.sql";
const PREREAD76 = "supabase/tests/backlog-4272-release/preread-4276.sql";
const GUARD76 = "supabase/tests/backlog-4272-release/guard-read-4276.sql";
const SITTING_C_FIRST = FINAL_SEQ + 11;
// BACKLOG-4276 20261220200000: files written by supabase/tests/backlog-4272-release/gen_4276tc.py and by the kit.
const TC_VERSION = "20261220200000";
const TC_FIRST = SITTING_C_FIRST + 23;
const TC_KIT = "supabase/tests/backlog-4276-tc";
const TC_PREREAD = "supabase/tests/backlog-4272-release/preread-4276tc.sql";
const TC_POSTREAD = "supabase/tests/backlog-4272-release/postread-4276tc.sql";
const TC_RB_PREREAD = "supabase/tests/backlog-4272-release/rollback-preread-4276tc.sql";
const TC_APPLY = `${TC_KIT}/apply-${TC_VERSION}.sql`;
const TC_KIT_POST = `${TC_KIT}/postcheck-${TC_VERSION}.sql`;
const TC_ROLLBACK = `${TC_KIT}/rollback-${TC_VERSION}.sql`;
const TC_DRAFT = `${TC_KIT}/DRAFT-ROLLBACK-LIST-200000.txt`;
const TC_FINAL = "supabase/tests/backlog-4263-prod/postcheck-final-4276tc.sql";
// BACKLOG-4275: files written by supabase/tests/backlog-4272-release/gen_4275.py and by the kit's generators.
const VERSIONS_4275 = ["20261221100000", "20261221110000", "20261221115000"];
const CARD75 = { first: TC_FIRST + 5, preread: "supabase/tests/backlog-4272-release/preread-4275.sql",
  midread: "supabase/tests/backlog-4272-release/midread-4275.sql", postread: "supabase/tests/backlog-4272-release/postread-4275.sql" };
// BACKLOG-4292: files written by supabase/tests/backlog-4272-release/gen_4292.py and by the kit's generators.
const VERSIONS_4292 = ["20261222100000", "20261222110000", "20261222120000", "20261222130000"];
const CARD92 = { first: CARD75.first + 12, last: CARD75.first + 22, preread: "supabase/tests/backlog-4272-release/preread-4292.sql",
  postread: "supabase/tests/backlog-4272-release/postread-4292.sql" };
// BACKLOG-4276 20261229100000 and 20261229110000: files written by supabase/tests/backlog-4272-release/gen_4276s3.py and by the kits.
const VERSIONS_S3 = ["20261229100000", "20261229110000"];
const S3_APPLY: Record<string, string> = { "20261229100000": "supabase/tests/backlog-4276-q30/apply-20261229100000.sql",
  "20261229110000": "supabase/tests/backlog-4276/apply-20261229110000.sql" };
const CARD_S3 = { first: 477, preread: "supabase/tests/backlog-4272-release/preread-4276s3.sql",
  check: "supabase/tests/backlog-4272-release/postcheck-q30-4276s3.sql", postread: "supabase/tests/backlog-4272-release/postread-4276s3.sql" };
// Sitting 4: files written by supabase/tests/backlog-4272-release/gen_4293s4.py and by the kits' generators.
const VERSIONS_S4 = ["20261230100000", "20261230110000", "20261231100000", "20270101100000", "20270102100000"];
const S4_APPLY: Record<string, string> = { "20261230100000": "supabase/tests/backlog-4293/apply-20261230100000.sql",
  "20261230110000": "supabase/tests/backlog-4293/apply-20261230110000.sql", "20261231100000": "supabase/tests/backlog-4295/apply-20261231100000.sql",
  "20270101100000": "supabase/tests/backlog-4297/apply-20270101100000.sql", "20270102100000": "supabase/tests/backlog-4293-p2b/apply-20270102100000.sql" };
const CARD_S4 = { first: 484, marker: "supabase/tests/backlog-4272-release/marker-read-4293s4.sql" };
// The seven reads (504-510), sittings 5A (511-523) and 5B (524-537): files written by supabase/tests/backlog-4272-release/gen_4297s5.py and by the kits' generators.
const VERSIONS_S5 = ["20270103100000", "20270105100000", "20270106100000", "20270108100000", "20270109100000", "20270110100000"];
const S5_KITS = ["backlog-4275-trim", "backlog-4297-p2", "backlog-4294", "backlog-4294-p2", "backlog-4297-notices", "backlog-4305"];
const S5_FINALS = ["4275trim", "4297p2", "4294p1", "4294p2", "4297n", "4305"];
const S5_APPLY: Record<string, string> = Object.fromEntries(VERSIONS_S5.map((v, i) => [v, `supabase/tests/${S5_KITS[i]}/apply-${v}.sql`]));
// the rollbacks of these two go in one call with the read that refuses (row 166afcd2 on BACKLOG-4297)
const S5_GUARDED = ["20270103100000", "20270106100000"];
const CARD_S5 = { first: 504, marker: "supabase/tests/backlog-4272-release/marker-read-4297s5.sql", applyAt: [8, 12, 16, 21, 25, 29], finalAt: [11, 15, 19, 24, 28, 33], entries: 34 };
// Sitting 6 (538-543): files written by supabase/tests/backlog-4272-release/gen_4306s6.py and by the kit's generator.
const CARD_S6 = { first: 538, last: 543, version: "20270111100000", marker: "supabase/tests/backlog-4272-release/marker-read-4306s6.sql",
  preread: "supabase/tests/backlog-4272-release/preread-4306s6.sql", postread: "supabase/tests/backlog-4272-release/postread-4306s6.sql",
  apply: "supabase/tests/backlog-4306/apply-20270111100000.sql", kitpost: "supabase/tests/backlog-4306/postcheck-20270111100000.sql" };
const S5_READS = ["preread", "check-c03", "check-c05", "check-c06", "check-c08", "check-c09", "postread"];
// Migrations held out of the list: none on this branch now (20261217120000 is listed from 085). The mechanism stays:
// a version named here must have files in the tree, and no entry may name it by path or carry one of its files' bytes.
const HELD_VERSIONS: string[] = [];
// Versions not yet listable (order of ruling 706c8fe7: after 20261229110000 come these, in version order). Their files can be on
// other int branches, so the rule is by path everywhere, and by bytes wherever the files exist in the tree.
const NOT_YET_VERSIONS: string[] = [];
const LAST_LISTED_VERSION = "20270111100000";
const NEVER_LISTED = [/\/backlog-4293\/(?!apply-202612301[01]0000\.sql$)/, /\/backlog-4293-(?!p2b\/apply-20270102100000\.sql$)/,
  /\/backlog-4295\/(?!apply-20261231100000\.sql$)/, /\/backlog-4297\/(?!apply-20270101100000\.sql$)/,
  /\/backlog-4297-(?!(p2\/apply-20270105100000|notices\/apply-20270109100000)\.sql$)/, /\/backlog-4294\/(?!apply-20270106100000\.sql$)/,
  /\/backlog-4294-(?!p2\/apply-20270108100000\.sql$)/, /\/backlog-4305\/(?!(apply|postcheck)-20270110100000\.sql$)/, /\/backlog-4306\/(?!(apply|postcheck)-20270111100000\.sql$)/, /\/readback-4297s5\.sql$/,
  /harness-4284-g2-cold\.sql$/, /\/rollback-[^/]*\.sql$/, /\/readback-after-rollback-[^/]*\.sql$/,
  /\/harness[-_][^/]*$/, /\/two-session\//, /\/quiet-read-[^/]*\.sql$/, /\/backlog-4275([-/])(?!apply-20261221(100000|110000|115000)\.sql$|trim\/apply-20270103100000\.sql$)/, /\/backlog-4292\/(?!apply-202612221[0-3]0000\.sql$)/, /\/backlog-4276\/(?!apply-(202612201[5-9]0000|20261229110000)\.sql$)/, /\/backlog-4276-q30\/(?!apply-20261229100000\.sql$)/,
  /\/rollback-preread-4276s3-[^/]*$/,
  /\/chunk-read-[^/]*\.sql$/, /\/rehearsal\//, /\/backlog-4271-sw\/apply-20261220120000\.sql$/, /\/marker-read-[^/]*\.sql$/,
  /\/DRAFT-ROLLBACK-LIST-[^/]*$/];
const wrapperVersion = (p: string) => /\/apply-(\d{14})\.sql$/.exec(p)?.[1];
const versionOf = (e: Entry) => (e.kind === "apply" ? wrapperVersion(e.path) ?? LEDGER_APPLIES[e.path] : undefined);
// Entries 001-084 were sent before the line-1 marker rule and stay byte for byte as sent.
const FIRST_UNSENT_SEQ = 85;
const MARKER_MAX_OFFSET = 900;
const lineOneMarker = (p: string) => /(?:^|\s)marker: ([a-z0-9]+)$/.exec(blob(p).toString("utf8").split("\n")[0])?.[1];
// The never-listed reads that look for a running entry by its marker. Each pattern is written as concatenated literals
// ('pre' || '4284c', or '%' || 'chunk' || '4271b' || '%'), so the read never contains it whole.
const MARKER_READS = ["supabase/tests/backlog-4272-release/marker-read-4271.sql", "supabase/tests/backlog-4272-release/chunk-read-4271.sql",
  "supabase/tests/backlog-4272-release/marker-read-4276.sql", "supabase/tests/backlog-4272-release/chunk-read-4271-500.sql",
  "supabase/tests/backlog-4272-release/marker-read-4276tc.sql", "supabase/tests/backlog-4272-release/marker-read-4275.sql",
  "supabase/tests/backlog-4272-release/marker-read-4292.sql", "supabase/tests/backlog-4272-release/marker-read-4276s3.sql",
  "supabase/tests/backlog-4272-release/marker-read-4293s4.sql", "supabase/tests/backlog-4272-release/marker-read-4297s5.sql",
  "supabase/tests/backlog-4272-release/marker-read-4306s6.sql"];
function markerPatterns(p: string): string[] {
  const t = blob(p).toString("utf8").split("\n").filter((l) => !l.startsWith("--")).join("\n");
  return [...t.matchAll(/'([a-z0-9]+)' \|\| '([a-z0-9]+)'/g)].map((m) => m[1] + m[2]);
}

describe("transaction-control scanner", () => {
  const W = blob(LIST[2].path).toString("utf8");
  test("every listed file and both prefixes pass", () => {
    expect(LIST.length).toBeGreaterThan(70);
    for (const e of LIST) expect([e.path, txControl(blob(e.path).toString("utf8"))]).toEqual([e.path, null]);
    expect(txControl(tool.APPLY_PREFIX)).toBeNull();
    expect(txControl(tool.READ_PREFIX)).toBeNull();
  });
  test("mutants of a real wrapper are refused", () => {
    const mutants: string[] = [];
    // Spelled out from review S4, not taken from TX_WORDS, so a word dropped from the scanner still has its mutants.
    for (const kw of ["BEGIN", "START", "COMMIT", "END", "ABORT", "ROLLBACK", "SAVEPOINT", "RELEASE", "PREPARE"]) {
      const mixed = kw[0] + kw.slice(1).toLowerCase();
      for (const k of [kw, kw.toLowerCase(), mixed]) mutants.push(`${W}\n${k} x;`);
      mutants.push(`${W}\n-- note\n${kw.toLowerCase()};`, `${W}\nSELECT 1; ${mixed};`, `${kw};\n${W}`);
    }
    mutants.push(`${W}\nSELECT '$$';\nROLLBACK;`, `${W}\n-- $$\nSAVEPOINT s;`, `${W}\n/* /* */ */ COMMIT;`,
      `${W}\nSELECT $x$ abc;`, `${W}\nSELECT 'abc;`, `${W}\n/* abc`);
    for (const m of mutants) expect([m.slice(-40), txControl(m)]).not.toEqual([m.slice(-40), null]);
  });
  test("keywords inside quotes, bodies and comments pass", () => {
    for (const d of ["SELECT $$ COMMIT; END; $$;", "SELECT $tag$ BEGIN; ROLLBACK; $tag$;", "SELECT $a$ $b$ END; $b$ COMMIT; $a$;",
      "SELECT 'COMMIT; END;';", "SELECT E'it\\'s; END;';", 'SELECT "END" FROM t;', "-- COMMIT;\nSELECT 1;", "/* END; */ SELECT 1;",
      "SELECT CASE WHEN true THEN 1 ELSE 0 END;", "SELECT a$b$ FROM t;"]) expect([d, txControl(d)]).toEqual([d, null]);
  });
});

describe("RELEASE-LIST.txt", () => {
  test("is the re-derived order: probe, opening read, 35 applies each with its post-check, the notice read and finals at their positions, the 4284 entries, sitting A (4284 120000, 4271 100000 and 110000), then sitting B (4271 120000 as chunks and a final request, 130000, the ANALYZE, the reader-plan read), sitting C, the five entries of 20261220200000, the twelve of BACKLOG-4275, the eleven of BACKLOG-4292, then the seven of 20261229100000 and 20261229110000, then the twenty of sitting 4", () => {
    expect(LIST.map((e) => [e.kind, e.path])).toEqual(deriveList());
    expect(LIST.map((e) => e.seq)).toEqual(LIST.map((_, i) => i + 1));
    expect(LIST.filter((e) => e.kind === "apply")).toHaveLength(42 + 1 + CHUNK_ENTRIES + 1 + VERSIONS_4276.length + 1 + VERSIONS_4275.length + VERSIONS_4292.length + VERSIONS_S3.length + VERSIONS_S4.length + VERSIONS_S5.length + 1);
    expect(LIST.filter((e) => e.seq >= SITTING_C_FIRST && e.seq < TC_FIRST && e.kind === "apply").map((e) => wrapperVersion(e.path))).toEqual(VERSIONS_4276);
    expect(LIST.filter((e) => e.path === CHUNK_FILE).map((e) => e.seq)).toEqual([...Array(CHUNK_ENTRIES).keys()].map((i) => 99 + i + Math.floor(i / SIZE_EVERY)));
    expect(LIST[FINAL_SEQ - 1].path).toBe(FINAL_FILE);
  });
  // ruling a5cd8ac1: a size read before the first chunk sent and after every 50 chunk entries, and nowhere else
  test("sitting B: a size read before the first 500 chunk and after every 50 chunk entries, nowhere else; 097 is the logged-ok 1,250 request", () => {
    const chunks = LIST.filter((e) => e.path === CHUNK_FILE).map((e) => e.seq);
    const sizes = LIST.filter((e) => e.path === SIZE_READ_FILE);
    expect(sizes.every((e) => e.kind === "read")).toBe(true);
    expect(sizes.map((e) => e.seq)).toEqual(chunks.filter((_, i) => i % SIZE_EVERY === 0).map((s) => s - 1));
    expect(sizes.map((e) => e.seq)).toEqual([98, 149, 200, 251, 302, 353, 404]);
    for (let i = 1; i < chunks.length; i++) {
      const between = LIST.slice(chunks[i - 1], chunks[i] - 1).map((e) => e.path);
      expect([chunks[i], between]).toEqual([chunks[i], i % SIZE_EVERY === 0 ? [SIZE_READ_FILE] : []]);
    }
    expect([LIST[96].seq, LIST[96].kind, LIST[96].path, LIST[96].md5, LIST[96].bytes]).toEqual([97, "apply", ...DONE_097]);
    expect(LIST.filter((e) => e.path === DONE_097[0]).map((e) => e.seq)).toEqual([97]);
    // the arm rule: 152,277 NULL keys at 500 a request need 305 chunk entries; the list carries at least 2 more
    expect(Math.ceil(152277 / CHUNK_SIZE) <= CHUNK_ENTRIES - 2).toBe(true);
    const cr = blob("supabase/tests/backlog-4272-release/chunk-read-4271-500.sql").toString("utf8");
    expect(cr).toContain(`AS chunks_needed_500`);
    expect(cr).toContain(`chunks_needed_500 <= ${CHUNK_ENTRIES - 2}`);
    // rulings b301a27c, 41fea2a0 (bytes = disk guard): the size read raises on exactly two terms and reports every value in the error; nothing else raises
    const sr = blob(SIZE_READ_FILE).toString("utf8").split("\n").filter((l) => !l.trimStart().startsWith("--")).join("\n");
    expect(sr).toContain("  IF x_db > 1500000000 OR coalesce(x_dead, 0) > 61500 THEN\n");
    expect(sr).toContain("pg_database_size(current_database()) > 1500000000 AS over_stop_line");
    const raises = sr.match(/\bRAISE\b[^;]*;/gi) || [];
    expect([raises.length, raises[0] && raises[0].endsWith(": %', x_v::text;")]).toEqual([1, true]);
    const reported = sr.slice(0, sr.indexOf("INTO x_v, x_dead"));
    for (const k of ["db_bytes", "n_live_tup", "n_dead_tup", "heap_bytes", "index_bytes", "last_autovacuum", "last_autoanalyze"]) expect([k, reported.includes(`'${k}', `)]).toEqual([k, true]);
    expect(sr).toContain("'n_dead_tup_null', x_dead IS NULL");
    expect(sr.trimEnd().endsWith("WHERE s.relid = pg_catalog.to_regclass('public.cloud_message_links');")).toBe(true);
    const twin = blob("supabase/tests/backlog-4272-release/chunk-read-4271-size.sql").toString("utf8").split("\n").filter((l) => !l.startsWith("--")).join("\n");
    expect([/\bRAISE\b/i.test(twin), twin.includes("AS over_dead_line"), twin.includes("pg_database_size(current_database()) > 1500000000 AS over_stop_line")]).toEqual([false, true, true]);
    const readme = blob("supabase/tests/backlog-4272-release/README.md").toString("utf8");
    expect(readme).toContain("`chunks_needed_500` <= 308");
    expect(readme).toContain("**A size read that raises: stop and report.**");
    expect([readme.includes("more than 1,500,000,000 bytes (the disk guard)"), readme.includes("460,000,000"), readme.includes("under the plan limit")]).toEqual([true, false, false]);
  });
  test("no entry sends a held migration, a rollback or a never-listed file, by path or by bytes", () => {
    const tree = execFileSync("git", ["ls-tree", "-r", "--name-only", "HEAD", "supabase"], { cwd: ROOT, encoding: "utf8" }).split("\n");
    for (const v of HELD_VERSIONS) {
      const held = tree.filter((p) => p.includes(v));
      expect(held.length).toBeGreaterThan(0);
      const heldMd5 = new Set(held.map((p) => md5(blob(p))));
      for (const e of LIST) expect([e.path, e.path.includes(v) || heldMd5.has(e.md5)]).toEqual([e.path, false]);
    }
    for (const e of LIST) expect([e.path, NEVER_LISTED.some((r) => r.test(e.path))]).toEqual([e.path, false]);
  });
  test("no entry names a version that is not yet listable (after 20261229110000), by path or by bytes", () => {
    const tree = execFileSync("git", ["ls-tree", "-r", "--name-only", "HEAD", "supabase"], { cwd: ROOT, encoding: "utf8" }).split("\n");
    for (const v of NOT_YET_VERSIONS) {
      expect(v > LAST_LISTED_VERSION).toBe(true);
      const files = new Set(tree.filter((p) => p.includes(v)).map((p) => md5(blob(p))));
      for (const e of LIST) expect([e.path, v, e.path.includes(v) || files.has(e.md5)]).toEqual([e.path, v, false]);
    }
  });
  test("every apply is a migration wrapper of an apply-order version up to the last listable one, or a named non-wrapper file", () => {
    const order = new Set(blob("supabase/tests/backlog-4263-prod/apply-order.txt").toString("utf8").split("\n")
      .filter((l) => /^\d{14} \|/.test(l)).map((l) => l.slice(0, 14)));
    for (const e of LIST.filter((x) => x.kind === "apply")) {
      const v = wrapperVersion(e.path);
      if (v) { expect([e.path, order.has(v), v <= LAST_LISTED_VERSION]).toEqual([e.path, true, true]); continue; }
      const named = NON_WRAPPER_APPLIES.find(([p]) => p === e.path);
      expect([e.seq, e.path, named && named[0]]).toEqual([e.seq, e.path, e.path]);
      if (named && named[1] !== null) {
        const sql = blob(e.path).toString("utf8").split("\n").filter((l) => !l.startsWith("--") && l.trim()).join("\n");
        expect(sql).toBe(named[1]);
      }
    }
    expect([...new Set(LIST.filter((x) => x.kind === "apply" && !wrapperVersion(x.path)).map((x) => x.path))].sort())
      .toEqual(NON_WRAPPER_APPLIES.map(([p]) => p).sort());
  });
  test("migration applies run in version order, so 20261217120000 precedes every 4271 version from 20261220100000", () => {
    const versions = LIST.map(versionOf).filter((v): v is string => !!v);
    expect(versions).toEqual([...versions].sort());
    expect(new Set(versions).size).toBe(versions.length);
    const at = (v: string) => versions.indexOf(v);
    expect(versions.filter((x) => x >= "20261220100000").length).toBeGreaterThan(0);
    for (const v of versions.filter((x) => x >= "20261220100000")) {
      expect([v, at("20261217120000") >= 0 && at("20261217120000") < at(v)]).toEqual([v, true]);
    }
  });
  test("each final from entry 085 sits after every apply whose ledger row it requires and before any later version", () => {
    const finals = LIST.filter((e) => e.seq >= 85 && /\/postcheck-final[^/]*\.sql$/.test(e.path));
    expect(finals.map((e) => e.seq)).toEqual([86, 89, 92, FINAL_SEQ + 3, FINAL_SEQ + 9,
      ...[1, 5, 9, 13, 17, 21].map((i) => SITTING_C_FIRST + i), TC_FIRST + 3, ...[3, 6, 11].map((i) => CARD75.first + i), CARD92.last, CARD_S3.first + 6, ...[12, 15, 19].map((i) => CARD_S4.first + i),
      ...CARD_S5.finalAt.map((i) => CARD_S5.first + i), CARD_S6.last]);
    // entry 476 is entry 465's file again, closing a sitting whose objects it does not cover
    const again = finals.splice(finals.findIndex((e) => e.seq === CARD92.last), 1)[0];
    expect([again.path, again.md5, LIST.filter((e) => e.path === again.path).map((e) => e.seq)]).toEqual([LIST[464].path, LIST[464].md5, [465, CARD92.last]]);
    expect(blob(again.path).includes("pm_decision")).toBe(false);
    for (const f of finals) {
      const text = blob(f.path).toString("utf8");
      const through = /^-- State after every lane migration through (\d{14}) /m.exec(text)?.[1];
      const required = [...text.matchAll(/^\s*\('(\d{14})'\)/gm)].map((m) => m[1]);
      const before = LIST.slice(0, f.seq - 1).map(versionOf).filter((v): v is string => !!v);
      expect(required.length).toBeGreaterThan(0);
      expect([f.seq, required.filter((v) => !before.includes(v))]).toEqual([f.seq, []]);
      expect([f.seq, before[before.length - 1]]).toEqual([f.seq, through]);
    }
  });
  // Sitting C (BACKLOG-4276): one block, five applies, each apply file = the file sent on the test database (T1-T5) with
  // " marker: pre4276tN" at the end of line 1; every pin of the five pre-checks is read by the pre-read or named in its header as written earlier in
  // the sitting; the rollbacks are not listed and the README gives them newest first at their blob md5s.
  test("sitting C: the five 4276 applies in one block, apply bytes without the line-1 marker as sent on the test database, every pre-check pin covered, rollbacks newest first", () => {
    const c = LIST.filter((e) => e.seq >= SITTING_C_FIRST && e.seq < TC_FIRST);
    expect(c.map((e) => e.seq)).toEqual([...Array(23).keys()].map((i) => SITTING_C_FIRST + i));
    expect([c[0].path, c[c.length - 1].path, c[2].path]).toEqual([STATE76, STATE76, PREREAD76]);
    const SENT_4276: Record<string, [string, string]> = {
      "20261220150000": ["7cbaab3b5ffdce189691f3f8675e6ee8", "eda816d7f1a43cf6b9b3e1659348d154"],
      "20261220160000": ["46ab1ed5507aba707adb9fd581919ff5", "ae1370112b2b87a4adebadd0f87bcdcb"],
      "20261220170000": ["926613447dec46d13a5a63bc32395bd6", "738b4ec0ce734df37f80196af2ec6c96"],
      "20261220180000": ["e4b279dd2ac34fc71fb3e93d465210d0", "e0b52c216bd3b5af412805fb78d9ce61"],
      "20261220190000": ["a14d268a6cc986d58b8834300cab1e2c", "c5373aee87bf0672ba2b4bc1eab8c3d1"],
    };
    const pre = blob(PREREAD76).toString("utf8");
    const readme = blob("supabase/tests/backlog-4272-release/README.md").toString("utf8");
    const rb = [...readme.matchAll(/^\d+\. `(supabase\/tests\/backlog-4276\/rollback-(\d{14})\.sql)` \(md5 `([0-9a-f]{32})`\)$/gm)];
    expect(rb.map((m) => m[2])).toEqual([...VERSIONS_4276].reverse());
    for (const m of rb) expect([m[1], md5(blob(m[1]))]).toEqual([m[1], m[3]]);
    VERSIONS_4276.forEach((v, i) => {
      const e = c.filter((x) => x.kind === "apply")[i];
      expect(e.path).toBe(`supabase/tests/backlog-4276/apply-${v}.sql`);
      const b = blob(e.path);
      const nl = b.indexOf(10);
      const line1 = b.subarray(0, nl).toString("utf8");
      const suffix = ` marker: pre4276t${i + 1}`;
      const tested = Buffer.concat([Buffer.from(line1.slice(0, line1.length - suffix.length), "utf8"), b.subarray(nl)]);
      expect([v, line1.startsWith(`-- apply-${v}.sql (generated by `), line1.endsWith(suffix), md5(b), md5(tested)]).toEqual([v, true, true, ...SENT_4276[v]]);
      if (i > 0) expect([v, LIST[e.seq - 2].path]).toEqual([v, GUARD76]);
      expect([v, LIST[e.seq].path, LIST[e.seq + 1].path]).toEqual([v, `supabase/tests/backlog-4263-prod/postcheck-${v}.sql`, `supabase/tests/backlog-4263-prod/postcheck-final-4276t${i + 1}.sql`]);
      const mig = execFileSync("git", ["ls-tree", "-r", "--name-only", "HEAD", "supabase/migrations"], { cwd: ROOT, encoding: "utf8" }).split("\n").find((p) => p.includes(`/${v}_`)) as string;
      const t = blob(mig).toString("utf8");
      const a = t.indexOf(`DO $pre4276t${i + 1}$\n`);
      const block = t.slice(a, t.indexOf(`\n$pre4276t${i + 1}$;\n`, a));
      const pins = [...block.matchAll(/\('(public\.[a-z0-9_]+\([^']*\))', '([0-9a-f]{32})'\)/g), ...block.matchAll(/to_regprocedure\('(public\.[a-z0-9_]+\([^']*\))'\)\) IS NOT DISTINCT FROM '([0-9a-f]{32})'/g)];
      expect([v, pins.length > 0]).toEqual([v, true]);
      for (const m of pins) {
        const covered = pre.includes(`('${m[1]}', '${m[2]}', `) || pre.includes(`-- ${"  "}${v} pins ${m[1]} = ${m[2]}: the body `);
        expect([v, m[1], m[2], covered]).toEqual([v, m[1], m[2], true]);
      }
    });
    expect(pre).toContain("IS NOT DISTINCT FROM '20261220130000'");
    expect(pre).toContain("::integer::text END AS preread");
  });
  test("entries 001-448 are byte for byte the list armed on 2026-12-24; 449-453 are the 20261220200000 entries, at the ruled md5s", () => {
    const at = LIST_TEXT.indexOf("\n# Entries 449-453 (BACKLOG-4276 20261220200000)");
    expect(at > 0 && md5(LIST_TEXT.slice(0, at + 1))).toBe("199e89ae4f6968222023584963d270c7");
    expect(TC_FIRST).toBe(449);
    const tc = LIST.slice(448, 453);
    expect(tc.map((e) => [e.seq, e.kind, e.path])).toEqual([[449, "read", TC_PREREAD], [450, "apply", TC_APPLY], [451, "read", TC_KIT_POST],
      [452, "read", TC_FINAL], [453, "read", TC_POSTREAD]]);
    for (const e of tc) { const b = blob(e.path); expect([e.path, e.md5, e.bytes]).toEqual([e.path, md5(b), b.length]); }
    expect([tc[1].md5, tc[2].md5, tc[3].md5]).toEqual(["1a9077982198eae7b19410900438fe08", "a4bbe1822c44c00bb4b7bdc2494d2b91", "6bc4cdb0f60960467ca39383967b2781"]);
    expect(LIST.filter((e) => e.seq > 448 && e.kind === "apply" && e.path === TC_APPLY)).toHaveLength(1);
  });
  // These are text rules: no PostgreSQL runs here. gen_4276tc.py selftest runs the guards on planted rows in a SQLite model.
  test("the 20261220200000 reads: the pre-read guards every condition of the migration's pre-check, the post-read the xmin equality; each raises through a cast and carries its values", () => {
    const apply = blob(TC_APPLY).toString("utf8");
    const pre = blob(TC_PREREAD).toString("utf8");
    const post = blob(TC_POSTREAD).toString("utf8");
    const a = apply.indexOf("DO $pre4276tc$\n");
    const block = apply.slice(a, apply.indexOf("\n$pre4276tc$;\n", a));
    const pins = [...block.matchAll(/\('(public\.[a-z0-9_]+\([^']*\))', '([0-9a-f]{32})'\)/g)];
    expect(pins).toHaveLength(18);
    for (const m of pins) expect([m[1], pre.includes(`\n    ('${m[1]}', '${m[2]}')`)]).toEqual([m[1], true]);
    const terms = (text: string) => text.slice(text.indexOf("term(k, ok) AS (VALUES\n"), text.indexOf("\nbad(d) AS (")).split("\n").slice(1)
      .map((l, i, all) => (/^ {4}\('[^']*', (.*)\),$/.exec(i === all.length - 1 ? l.replace(/\)\),$/, "),") : l) as RegExpExecArray)[1]);
    const term = (text: string, expr: string) => terms(text).some((x) => x.includes(expr));
    expect([terms(pre).length, terms(post).length]).toEqual([10, 5]);
    // whole terms, so nothing can be added to one that makes it always hold
    const max = "(SELECT max(m.version) FROM supabase_migrations.schema_migrations m) IS NOT DISTINCT FROM ";
    const rows = "(SELECT count(*) FROM supabase_migrations.schema_migrations m) = ";
    expect(terms(pre).slice(0, 2)).toEqual([`${max}'20261220190000'`, `${rows}374`]);
    for (const x of ["m.version = '20261220200000')", "a.attname = 'team_access'",
      "a.attname = 'access_shown'", "a.attname = 'personal'", "t.tgname = 'mcp_connections_scope_fixed'", "public._mcp_team_min_notice()"]) {
      expect([x, term(pre, x)]).toEqual([x, true]);
    }
    const xmin = "(SELECT m.xmin FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220200000') = "
      + "(SELECT p.xmin FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._mcp_connect_offer(text)'))";
    expect(terms(post)).toEqual([`${max}'20261220200000'`, `${rows}375`,
      "NOT EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.scope = 'mcp:team' AND c.team_access IS NOT TRUE)",
      "NOT EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.scope <> 'mcp:team' AND c.team_access IS NOT FALSE AND pg_catalog.age(c.xmin) >= "
        + "(SELECT pg_catalog.age(m.xmin) FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220200000'))", xmin]);
    expect(terms(blob(TC_RB_PREREAD).toString("utf8"))[1]).toBe(xmin);
    for (const [t, label] of [[pre, "PREREAD 4276TC"], [post, "POSTREAD 4276TC"]]) {
      expect(t).toContain("  SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n");
      expect(t).toContain("SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n");
      expect(t).toMatch(new RegExp(`ELSE \\('${label} REFUSED: ' \\|\\| .* \\|\\| ' \\|\\| VALUES: ' \\|\\| .*\\)::integer::text END AS `));
    }
  });
  test("the draft rollback list: entries 001-450 unchanged, then its pre-read, the ruled rollback as an apply, the pre-read again; never listed", () => {
    const rows = blob(TC_DRAFT).toString("utf8").split("\n").filter((l) => l && !l.startsWith("#"));
    const listed = LIST_TEXT.split("\n").filter((l) => l && !l.startsWith("#"));
    const row = (seq: number, kind: string, p: string) => `${seq}|${kind}|${p}|${md5(blob(p))}|${blob(p).length}`;
    expect(rows).toEqual([...listed.slice(0, 450), row(451, "read", TC_RB_PREREAD), row(452, "apply", TC_ROLLBACK), row(453, "read", TC_PREREAD)]);
    expect(md5(blob(TC_ROLLBACK))).toBe("2981c9bb7b790eb88ad406770e450846");
    expect([TC_ROLLBACK, TC_RB_PREREAD, TC_DRAFT, MARKER_READS[4]].filter((p) => LIST_TEXT.includes(p))).toEqual([]);
  });
  // BACKLOG-4275: gen_4275.py check pins these files too; here its md5s are read against the rulings and the tracker.
  test("entries 454-465: the three applies are the files sent on the test database plus the line-1 marker, around the migrations as applied there; entries 001-453 are develop's", () => {
    const at = LIST_TEXT.indexOf("\n# Entries 454-465 (BACKLOG-4275 ");
    expect(at > 0 && md5(LIST_TEXT.slice(0, at + 1))).toBe("dc9ee4cdc55c33af992d9da14d5a416a");
    expect(CARD75.first).toBe(454);
    const sent = ["cb7781c63fae7f9ae04466a5b439fa1c", "87f582e34c058e61db6034e616d36236", "deb0410d21314ae161d20a0c00393681"];
    const applied = ["f23f96514b2b81acc6c0d947363b4730", "13ddd1f415b67a842933665d6a8d09e3", "51980008237076732ff5d391eebe99b3"];
    const applies = LIST.filter((e) => e.seq >= 454 && e.seq <= 465 && e.kind === "apply");
    expect(applies.map((e) => [e.seq, wrapperVersion(e.path)])).toEqual([[455, VERSIONS_4275[0]], [458, VERSIONS_4275[1]], [462, VERSIONS_4275[2]]]);
    applies.forEach((e, i) => {
      const b = blob(e.path).toString("utf8");
      const line1 = b.split("\n")[0];
      expect(line1.endsWith(` marker: pre4275f${i + 1}`)).toBe(true);
      expect(md5(b.replace(` marker: pre4275f${i + 1}\n`, "\n"))).toBe(sent[i]);
      const mig = execFileSync("git", ["ls-tree", "-r", "--name-only", "HEAD", "supabase/migrations"], { cwd: ROOT, encoding: "utf8" }).split("\n").find((p) => p.includes(`/${VERSIONS_4275[i]}_`)) as string;
      expect([md5(blob(mig)), b.includes(blob(mig).toString("utf8"))]).toEqual([applied[i], true]);
    });
  });
  test("the 20261221100000 rollback refuses while a web message wrapper exists, before it changes anything", () => {
    const head = blob("supabase/tests/backlog-4275/rollback-20261221100000.sql").toString("utf8").split("SET ROLE mcp_reader;")[0];
    expect(head).toMatch(/IF EXISTS \(SELECT 1 FROM pg_catalog\.pg_proc p WHERE p\.pronamespace = 'public'::regnamespace\s+AND p\.proname IN \('web_list_deal_messages', 'web_get_message'\)\) THEN[^\n]*\n\s+bad := bad \|\| /);
    expect(head.indexOf("/*RB:web*/")).toBeLessThan(head.indexOf("RAISE EXCEPTION 'ROLLBACK 20261221100000 REFUSED"));
  });
  test("the 4275 draft rollback lists: the entries up to the stop point unchanged, then each rollback after its read, newest first, then the pre-read; never listed", () => {
    const listed = LIST_TEXT.split("\n").filter((l) => l && !l.startsWith("#"));
    VERSIONS_4275.forEach((v, i) => {
      const rows = blob(`supabase/tests/backlog-4275/DRAFT-ROLLBACK-LIST-${v.slice(8)}.txt`).toString("utf8").split("\n").filter((l) => l && !l.startsWith("#"));
      const stop = [455, 458, 462][i];
      const undo = VERSIONS_4275.slice(0, i + 1).reverse().flatMap((x) => [["read", `supabase/tests/backlog-4272-release/rollback-preread-4275f${VERSIONS_4275.indexOf(x) + 1}.sql`],
        ["apply", `supabase/tests/backlog-4275/rollback-${x}.sql`]]);
      const want = [...undo, ["read", CARD75.preread]].map(([kind, p], k) => `${stop + 1 + k}|${kind}|${p}|${md5(blob(p))}|${blob(p).length}`);
      expect(rows).toEqual([...listed.slice(0, stop), ...want]);
    });
  });
  // BACKLOG-4292: gen_4292.py check pins these files too; here its md5s are read against the tracker.
  test("entries 466-476: the four applies are the files sent on the test database plus the line-1 marker, around the migrations as applied there; entries 001-465 are the BACKLOG-4275 list", () => {
    const at = LIST_TEXT.indexOf("\n# Entries 466-476 (BACKLOG-4292 ");
    expect(at > 0 && md5(LIST_TEXT.slice(0, at + 1))).toBe("e218af07d852ec86544cc8f72d061140");
    expect([CARD92.first, CARD92.last, LIST.length >= 476]).toEqual([466, 476, true]);
    const sent = ["60933fba097e96009426740a155b983f", "05b9fb1581241137a39fe4031f87ed02", "2004ef968f37ffbf6d5c075a69797af5", "800358251a3a793ddba4bea543bd0d89"];
    const applied = ["cb03f00a28321c1c57c6c600e07b01b8", "0d7462786912a55fb17329964e83dada", "594bab2b628650c92268f2374ab1836e", "a569ae86f9191b3a86ea3ff5bec43db8"];
    const applies = LIST.filter((e) => e.seq >= 466 && e.seq <= 476 && e.kind === "apply");
    expect(applies.map((e) => [e.seq, wrapperVersion(e.path)])).toEqual(VERSIONS_4292.map((v, i) => [467 + 2 * i, v]));
    applies.forEach((e, i) => {
      const b = blob(e.path).toString("utf8");
      expect(b.split("\n")[0].endsWith(` marker: pre4292d${i + 1}`)).toBe(true);
      expect(md5(b.replace(` marker: pre4292d${i + 1}\n`, "\n"))).toBe(sent[i]);
      const mig = execFileSync("git", ["ls-tree", "-r", "--name-only", "HEAD", "supabase/migrations"], { cwd: ROOT, encoding: "utf8" }).split("\n").find((p) => p.includes(`/${VERSIONS_4292[i]}_`)) as string;
      expect([md5(blob(mig)), b.includes(blob(mig).toString("utf8"))]).toEqual([applied[i], true]);
    });
  });
  // A read that returned its findings as a row would be logged ok, so every read of the card has to raise.
  test("every read of the 4292 card raises when it finds something: the finding is cast to integer, and nothing else decides the answer", () => {
    const own = LIST.filter((e) => e.seq >= 466 && e.seq < 476 && e.kind === "read").map((e) => e.path);
    expect(own).toHaveLength(6);
    for (const p of [...own, ...[1, 2, 3, 4].map((n) => `supabase/tests/backlog-4272-release/rollback-preread-4292d${n}.sql`)]) {
      const t = blob(p).toString("utf8");
      expect([p, /\nSELECT CASE WHEN NOT EXISTS \(SELECT 1 FROM bad\) THEN 'ok'\n {12}ELSE \('[A-Z0-9 ]+ REFUSED: ' \|\| .*\)::integer::text END AS answer,\n[^\n]*;\n$/.test(t)]).toEqual([p, true]);
      expect([p, t.includes("\n  SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n")]).toEqual([p, true]);
    }
    const pre = blob(CARD92.preread).toString("utf8");
    expect(pre).toContain(" = '2/2/1/2/0')");
    expect(pre).toContain("IS NOT DISTINCT FROM '20261221115000'");
  });
  test("the 4292 draft rollback lists: the entries up to the stop point unchanged, then each rollback after its read, newest first, then the pre-read; never listed", () => {
    const listed = LIST_TEXT.split("\n").filter((l) => l && !l.startsWith("#"));
    VERSIONS_4292.forEach((v, i) => {
      const rows = blob(`supabase/tests/backlog-4292/DRAFT-ROLLBACK-LIST-${v.slice(8)}.txt`).toString("utf8").split("\n").filter((l) => l && !l.startsWith("#"));
      const stop = 467 + 2 * i;
      const undo = VERSIONS_4292.slice(0, i + 1).reverse().flatMap((x) => [["read", `supabase/tests/backlog-4272-release/rollback-preread-4292d${VERSIONS_4292.indexOf(x) + 1}.sql`],
        ["apply", `supabase/tests/backlog-4292/rollback-${x}.sql`]]);
      const want = [...undo, ["read", CARD92.preread]].map(([kind, p], k) => `${stop + 1 + k}|${kind}|${p}|${md5(blob(p))}|${blob(p).length}`);
      expect(rows).toEqual([...listed.slice(0, stop), ...want]);
    });
  });
  test("sitting 3: both applies are the files sent on the test database, around the migrations as applied there; the entries before are pinned", () => {
    const at = LIST_TEXT.indexOf(`\n# Entries ${CARD_S3.first}-`);
    expect(at > 0 && md5(LIST_TEXT.slice(0, at + 1))).toBe("9b7a67537c86d35f98e3c32bdc201e49");
    const block = LIST.filter((e) => e.seq >= CARD_S3.first && e.seq < CARD_S3.first + 7);
    expect(block.map((e) => e.path)[0]).toBe(CARD_S3.preread);
    expect(block.filter((e) => e.kind === "apply").map((e) => [e.path, e.md5])).toEqual([[S3_APPLY[VERSIONS_S3[0]], "4396d3dee24b64e0c26aad5e3dfefded"],
      [S3_APPLY[VERSIONS_S3[1]], "ecfd61c361211ae70bd1cb1423c7c86b"]]);
    const applied = ["6c2c8c082d581f3f38e26198a564ac03", "b9fa105ba63b4e3c5ebdcc651a06cc62"];
    const migs = execFileSync("git", ["ls-tree", "-r", "--name-only", "HEAD", "supabase/migrations"], { cwd: ROOT, encoding: "utf8" }).split("\n");
    VERSIONS_S3.forEach((v, i) => {
      const mig = migs.find((p) => p.includes(`/${v}_`)) as string;
      expect([md5(blob(mig)), blob(S3_APPLY[v]).includes(blob(mig))]).toEqual([applied[i], true]);
    });
  });
  test("sitting 3: its own three reads raise on a red term", () => {
    for (const p of [CARD_S3.preread, CARD_S3.check, CARD_S3.postread]) {
      expect([p, blob(p).toString("utf8").includes("FROM rep r))::integer::text END AS answer")]).toEqual([p, true]);
    }
  });
  test("sitting 3: the draft rollback lists keep the entries up to the stop point, then send each rollback after its read, newest first, then the pre-read; never listed", () => {
    const listed = LIST_TEXT.split("\n").filter((l) => l && !l.startsWith("#"));
    const down: Record<string, [string, string][]> = {
      "20261229110000": [["read", "supabase/tests/backlog-4272-release/rollback-preread-4276s3-q27.sql"], ["apply", "supabase/tests/backlog-4276/rollback-20261229110000.sql"]],
      "20261229100000": [["read", "supabase/tests/backlog-4272-release/rollback-preread-4276s3-q30.sql"], ["apply", "supabase/tests/backlog-4276-q30/rollback-20261229100000.sql"]] };
    const cases: [string, number, string[]][] = [["supabase/tests/backlog-4276-q30/DRAFT-ROLLBACK-LIST-20261229100000.txt", CARD_S3.first + 1, ["20261229100000"]],
      ["supabase/tests/backlog-4276/DRAFT-ROLLBACK-LIST-20261229110000.txt", CARD_S3.first + 3, ["20261229110000", "20261229100000"]]];
    for (const [file, stop, undo] of cases) {
      const rows = blob(file).toString("utf8").split("\n").filter((l) => l && !l.startsWith("#"));
      const want = [...undo.flatMap((v) => down[v]), ["read", CARD_S3.preread]].map(([kind, p], k) => `${stop + 1 + k}|${kind}|${p}|${md5(blob(p))}|${blob(p).length}`);
      expect(rows).toEqual([...listed.slice(0, stop), ...want]);
      expect(LIST_TEXT.includes(file)).toBe(false);
    }
  });
  test("sitting 4: the five applies are the files sent on the test database plus the line-1 marker, around the migrations as applied there; the entries before are pinned", () => {
    const at = LIST_TEXT.indexOf(`\n# Entries ${CARD_S4.first}-`);
    expect(at > 0 && md5(LIST_TEXT.slice(0, at + 1))).toBe("a3b7f214ef20267aff2905c5aeebba02");
    const markers = ["pre4293g1", "pre4293g2", "pre4295w1", "pre4297p1", "pre4293g3"];
    const sent = ["869c43a18c426a744c41946b5836bae9", "3d7ffb2afa6eb664c0958ca47e1be50d", "1126a2af14a4c53aa88054bb0437cb05", "918379bd3cf52a664b1cadba952943b7", "1dd3ce3b895a0ed807d2192e82680c41"];
    const applied = ["8346b93290d0f8e0a7e05dd117980f0b", "4e79edda9fb45a768c56247d8a8a974d", "5eb1b40c0d3b9d4a8ad7bde0153bfb14", "6773ac7fc7e00cc8fa8b0daff880c300", "51c91656acbee8f614c2ec64ff17c1ff"];
    const applies = LIST.filter((e) => e.seq >= CARD_S4.first && e.seq < CARD_S4.first + 20 && e.kind === "apply");
    expect(applies.map((e) => [e.seq - CARD_S4.first, wrapperVersion(e.path)])).toEqual([2, 5, 9, 13, 16].map((n, i) => [n, VERSIONS_S4[i]]));
    const migs = execFileSync("git", ["ls-tree", "-r", "--name-only", "HEAD", "supabase/migrations"], { cwd: ROOT, encoding: "utf8" }).split("\n");
    applies.forEach((e, i) => {
      const b = blob(e.path).toString("utf8");
      expect(b.split("\n")[0].endsWith(` marker: ${markers[i]}`)).toBe(true);
      expect(md5(b.replace(` marker: ${markers[i]}\n`, "\n"))).toBe(sent[i]);
      const mig = migs.find((p) => p.includes(`/${VERSIONS_S4[i]}_`)) as string;
      expect([md5(blob(mig)), b.includes(blob(mig).toString("utf8"))]).toEqual([applied[i], true]);
    });
  });
  test("sitting 4: its own reads raise on a red term, and the plan reads return a verdict and figures only", () => {
    const own = LIST.filter((e) => e.seq >= CARD_S4.first && e.path.endsWith("-4293s4.sql")).map((e) => e.path);
    expect(own).toHaveLength(7);
    for (const p of own) {
      const t = blob(p).toString("utf8");
      if (/\/plan-/.test(p)) {
        expect([p, t.endsWith("\nSELECT 'ok' AS answer, pg_catalog.current_setting('keepr4293.plan')::jsonb AS reported;\n")]).toEqual([p, true]);
        expect([p, [...t.matchAll(/x_out := x_out \|\| jsonb_build_object\(([\s\S]*?)\);\n/g)].map((m) => /x_org|x_uid|x_sql|x_json|x_plan/.test(m[1]))]).toEqual([p, [false, false]]);
      } else expect([p, t.includes("FROM rep r))::integer::text END AS answer")]).toEqual([p, true]);
    }
  });
  test("sitting 4: the reads before the groups rollbacks refuse on groups; the draft rollback lists send read, rollback, read, newest first; never listed", () => {
    const rel = "supabase/tests/backlog-4272-release", tag = ["g1", "g2", "w1", "p1", "g3"], d = "supabase/tests/backlog-4263-prod/postcheck";
    const before = (i: number) => `${rel}/rollback-preread-4293s4-${tag[i]}.sql`;
    for (const i of [1, 4]) expect(blob(before(i)).toString("utf8")).toContain("NOT EXISTS (SELECT 1 FROM public.organization_groups g WHERE g.archived_at IS NULL)");
    for (const t of ["organization_groups", "organization_group_members"]) expect(blob(before(0)).toString("utf8")).toContain(`(SELECT count(*) FROM public.${t}) = 0)`);
    const after = [`${rel}/preread-4293s4.sql`, `${d}-20261230100000.sql`, `${d}-20261230110000.sql`, `${d}-final-4295w1.sql`, `${d}-final-4297p1.sql`];
    const listed = LIST_TEXT.split("\n").filter((l) => l && !l.startsWith("#"));
    VERSIONS_S4.forEach((v, i) => {
      const dir = S4_APPLY[v].slice(0, S4_APPLY[v].lastIndexOf("/"));
      const file = `${dir}/DRAFT-ROLLBACK-LIST-${v}.txt`;
      const got = blob(file).toString("utf8").split("\n").filter((l) => l && !l.startsWith("#"));
      const stop = CARD_S4.first + [2, 5, 9, 13, 16][i];
      const undo = [...Array(i + 1).keys()].reverse().flatMap((k) => [["read", before(k)], ["apply", S4_APPLY[VERSIONS_S4[k]].replace("/apply-", "/rollback-")], ["read", after[k]]]);
      expect(got).toEqual([...listed.slice(0, stop), ...undo.map(([kind, p], k) => `${stop + 1 + k}|${kind}|${p}|${md5(blob(p))}|${blob(p).length}`)]);
      expect(LIST_TEXT.includes(file)).toBe(false);
    });
  });
  test("the seven reads, sittings 5A and 5B: 7, 13 and 14 sends; the applies are the files of the test database, plus the line-1 marker for three; the last one opens with its statement limit; the entries before are pinned", () => {
    const at = LIST_TEXT.indexOf(`\n# Entries ${CARD_S5.first}-`);
    expect(at > 0 && md5(LIST_TEXT.slice(0, at + 1))).toBe("ceb72412671072befbca1eb8c2fc4373");
    expect(LIST.filter((e) => e.seq >= CARD_S5.first && e.seq < CARD_S5.first + CARD_S5.entries).map((e) => e.kind === "apply")).toEqual([...Array(CARD_S5.entries).keys()].map((i) => CARD_S5.applyAt.includes(i)));
    const cut = LIST.filter((e) => e.path.endsWith("/check-c06-4297s5.sql")).map((e) => e.seq);
    expect(cut).toEqual([CARD_S5.first + 17, CARD_S5.first + 20]);
    const sent = ["439710066f5198f28eb0971cc530067b", "5818845d986597511868c16136e0cc77", "d0bc46cbe9c71100d7b8ac8eea93db02", "4ac0ce3125c799ee4a4ce529e0a80a8c", "e9f79c88214ac7eb96ec54c4776c7c32", "656c04662d69d8d310cdd69134f85708"];
    const applied = ["afd84818ba93c9fec65aa8091e658f3f", "7b99b03b69e96571c0739455a01f51a4", "5e61c14004f18e3808b4b19a33ed813f", "480d00dc0b1474153d6ae469cbc210ad", "0f002e586d006fbb4fe4d364c293ea5d", "e25456683d8ea9dc4aec769d00737b81"];
    const added = [" marker: pre4275trim", "", " marker: pre4294p1", " marker: pre4294p2", "", ""];
    const migs = execFileSync("git", ["ls-tree", "-r", "--name-only", "HEAD", "supabase/migrations"], { cwd: ROOT, encoding: "utf8" }).split("\n");
    VERSIONS_S5.forEach((v, i) => {
      const b = blob(S5_APPLY[v]).toString("utf8");
      expect(LIST.find((e) => e.seq === CARD_S5.first + CARD_S5.applyAt[i])?.path).toBe(S5_APPLY[v]);
      if (i === 5) expect(b.split("\n").filter((l) => l && !l.startsWith("--"))[0]).toBe("SET LOCAL statement_timeout = '10s';");
      if (added[i]) expect(b.split("\n")[0].endsWith(added[i])).toBe(true);
      expect(md5(added[i] ? b.replace(`${added[i]}\n`, "\n") : b)).toBe(sent[i]);
      const mig = migs.find((p) => p.includes(`/${v}_`)) as string;
      expect([md5(blob(mig)), b.includes(blob(mig).toString("utf8"))]).toEqual([applied[i], true]);
    });
  });
  test("sittings 5A and 5B: every own read raises on a red term and holds the card's conditions; the first per-version check of 20270109100000 is nowhere", () => {
    const own = [...new Set(LIST.filter((e) => e.seq >= CARD_S5.first && e.path.endsWith("-4297s5.sql") && !e.path.includes("/survey-")).map((e) => e.path))];
    expect(own).toHaveLength(7);
    // the seven reads before 5A: the same text from WITH to the last statement, read-only first, a row and no raise, no COMMIT anywhere
    const rel5 = "supabase/tests/backlog-4272-release", cutOf = (x: string) => x.slice(x.indexOf("\nWITH\n"), x.indexOf("\nSELECT ", x.indexOf("\nrep(v) AS")));
    S5_READS.forEach((n, i) => {
      const x = blob(`${rel5}/survey-${n}-4297s5.sql`).toString("utf8");
      expect(LIST.find((e) => e.seq === CARD_S5.first + i)?.path).toBe(`${rel5}/survey-${n}-4297s5.sql`);
      expect([n, x.split("\n").filter((l) => !l.startsWith("--"))[0], /commit/i.test(x), x.includes("::integer::text END AS answer")]).toEqual([n, "SET TRANSACTION READ ONLY;", false, false]);
      expect([n, cutOf(x) === cutOf(blob(`${rel5}/${n}-4297s5.sql`).toString("utf8"))]).toEqual([n, true]);
    });
    for (const p of own) {
      const x = blob(p).toString("utf8");
      expect([p, x.includes("FROM rep r))::integer::text END AS answer")]).toEqual([p, true]);
      for (const want of ["r.mode IS DISTINCT FROM 'dry_run')", "current_setting('transaction_read_only') = 'on')", "interval '3 hours'", "fd.key = 'ai_connections_switch' AND pf.enabled) = 0)", "op.feature_overrides ? 'ai_connections_switch') = 0)", "s.connections_enabled IS FALSE) = 0)"]) expect([p, want, x.includes(want)]).toEqual([p, want, true]);
      expect([p, x.includes("(to_jsonb(w) ->> 'deal_history') = 'false'")]).toEqual([p, /check-c0[689]|postread/.test(p)]);
    }
    expect(LIST_TEXT.includes("9a034b3775756426281b7e6b96ff9610")).toBe(false);
    expect(LIST.filter((e) => e.md5 === "9f313b6e4e98e42bbf98ca7783b6d938").map((e) => e.path)).toEqual(["supabase/tests/backlog-4263-prod/postcheck-20270109100000.sql"]);
  });
  test("sittings 5A and 5B: the draft rollback lists send read, rollback, read, newest first; never listed", () => {
    const rel = "supabase/tests/backlog-4272-release", d = "supabase/tests/backlog-4263-prod/postcheck-final";
    const listed = LIST_TEXT.split("\n").filter((l) => l && !l.startsWith("#"));
    VERSIONS_S5.forEach((v, i) => {
      const file = `supabase/tests/${S5_KITS[i]}/DRAFT-ROLLBACK-LIST-${v}.txt`;
      const got = blob(file).toString("utf8").split("\n").filter((l) => l && !l.startsWith("#"));
      const stop = CARD_S5.first + CARD_S5.applyAt[i];
      const undo = [...Array(i + 1).keys()].reverse().flatMap((k) => [...(S5_GUARDED.includes(VERSIONS_S5[k]) ? [["apply", `${rel}/rollback-guarded-${VERSIONS_S5[k]}.sql`]]
        : [["read", `${rel}/rollback-preread-4297s5-c${VERSIONS_S5[k].slice(6, 8)}.sql`], ["apply", `supabase/tests/${S5_KITS[k]}/rollback-${VERSIONS_S5[k]}.sql`]]), ["read", k > 0 ? `${d}-${S5_FINALS[k - 1]}.sql` : `${rel}/preread-4297s5.sql`]]);
      expect(got).toEqual([...listed.slice(0, stop), ...undo.map(([kind, p], k) => `${stop + 1 + k}|${kind}|${p}|${md5(blob(p))}|${blob(p).length}`)]);
      expect(LIST_TEXT.includes(file)).toBe(false);
    });
    for (const v of S5_GUARDED) {
      const g = blob(`${rel}/rollback-guarded-${v}.sql`).toString("utf8"), rb = blob(`supabase/tests/${S5_KITS[VERSIONS_S5.indexOf(v)]}/rollback-${v}.sql`).toString("utf8");
      const head = g.slice(0, g.length - rb.length);
      expect([v, g.endsWith(rb), head.includes("FROM rep r))::integer::text END AS answer"), head.includes(`FROM supabase_migrations.schema_migrations m) IS NOT DISTINCT FROM '${v}')`)]).toEqual([v, true, true, true]);
    }
  });
  test("sitting 6: six entries; the apply holds the pinned migration text once and opens with its statement limit; the entries before are pinned", () => {
    const at = LIST_TEXT.indexOf(`\n# Entries ${CARD_S6.first}-${CARD_S6.last} (BACKLOG-4306: `);
    expect(at > 0 && md5(LIST_TEXT.slice(0, at + 1))).toBe("f90a5a516f234d84152e596c0fab1c7c");
    const block = LIST.filter((e) => e.seq >= CARD_S6.first && e.seq <= CARD_S6.last);
    expect(block.map((e) => e.kind)).toEqual(["read", "apply", "read", "read", "read", "read"]);
    expect(block[1].md5).toBe("eb6b4749474436bbc45826054086bfde");
    const mig = blob("supabase/migrations/20270111100000_backlog_4306_member_left_ends_ai_apps.sql").toString("utf8"), b = blob(CARD_S6.apply).toString("utf8");
    expect([md5(mig), b.split(mig).length]).toEqual(["70d86f9328b8234fe4bc2bb254c70fe4", 2]);
    expect(b.split("\n").filter((l) => l && !l.startsWith("--"))[0]).toBe("SET LOCAL statement_timeout = '10s';");
  });
  test("sitting 6: both own reads raise on a red term, name the database and report the same two counts", () => {
    for (const p of [CARD_S6.preread, CARD_S6.postread]) {
      const x = blob(p).toString("utf8");
      expect([p, x.includes("FROM rep r))::integer::text END AS answer"), x.includes("\n  SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n")]).toEqual([p, true, true]);
      for (const want of ["END) = 'not the hosted test database')", "    'mcp_connections', (SELECT count(*) FROM public.mcp_connections),", "    'org_ai_disconnect_events', (SELECT count(*) FROM public.org_ai_disconnect_events),"]) expect([p, want, x.includes(want)]).toEqual([p, want, true]);
    }
    expect(blob(CARD_S6.preread).toString("utf8")).toContain("IS NOT DISTINCT FROM '20270110100000')");
    expect(blob(CARD_S6.postread).toString("utf8")).toContain("IS NOT DISTINCT FROM '20270111100000')");
  });
  test("every apply from entry 085 names a marker on line 1, within the first 900 bytes sent, found in no other listed apply", () => {
    const applies = LIST.filter((e) => e.kind === "apply");
    const unsent = applies.filter((e) => e.seq >= FIRST_UNSENT_SEQ);
    expect(unsent.length).toBeGreaterThan(0);
    for (const e of unsent) {
      const file = blob(e.path);
      const token = /(?:^|\s)marker: ([a-z0-9]+)$/.exec(file.toString("utf8").split("\n")[0])?.[1];
      expect([e.seq, e.path, token !== undefined]).toEqual([e.seq, e.path, true]);
      const sent = Buffer.concat([Buffer.from(tool.APPLY_PREFIX, "utf8"), file]);
      const at = sent.indexOf(token as string);
      expect([e.seq, token, at >= 0 && at < MARKER_MAX_OFFSET]).toEqual([e.seq, token, true]);
      const others = applies.filter((o) => o.path !== e.path && blob(o.path).includes(token as string)).map((o) => o.seq);
      expect([e.seq, token, others]).toEqual([e.seq, token, []]);
    }
  });
  // T1: the ruled chunk statement, byte for byte, as its own top-level statement of each chunk file.
  test("each chunk file carries the ruled UPDATE (probe kit bytes) once, as its own statement; 1,250 differs only in the LIMIT", () => {
    expect(md5(RULED_UPDATE)).toBe(RULED_UPDATE_MD5);
    let probe: string | null = null;
    try { probe = execFileSync("git", ["show", `${PROBE_COMMIT}:${PROBE_FILE}`], { cwd: ROOT, encoding: "utf8", maxBuffer: 1 << 26, stdio: ["ignore", "pipe", "ignore"] }); } catch { probe = null; }
    if (probe !== null) { // the probe kit commit is present in this clone: compare with its bytes directly
      const kit = probe.split("\n").slice(170, 175).join("\n") + "\n";
      expect(kit.slice(kit.indexOf("$c5b$") + 5).replace(/idxprobe4271_links/g, "cloud_message_links").replace(/idxprobe4271_msgs/g, "cloud_messages"))
        .toBe(RULED_UPDATE);
    }
    for (const n of [2500, 1250]) {
      const text = blob(`${SW}/chunk-${n}.sql`).toString("utf8");
      const ruled = RULED_UPDATE.replace("LIMIT 2500)", `LIMIT ${n})`);
      expect([n, text.split(`\n\n${ruled}\n`).length]).toEqual([n, 2]);
      expect([n, (text.match(/^\s*UPDATE\b/gim) || []).length, text.split("UPDATE public.").length]).toEqual([n, 1, 2]);
      expect([n, /ORDER BY/i.test(text)]).toEqual([n, false]);
    }
    const a = blob(`${SW}/chunk-2500.sql`).toString("utf8");
    expect(blob(`${SW}/chunk-1250.sql`).toString("utf8")).toBe(a.replace(/2500/g, "1250"));
  });
  // T5: the stop rule inside the request (247 b6e87d25, e9d87891 D1) and the answer row.
  test("each chunk file raises after its UPDATE when the request ran over 3000 ms in the database or updated short with NULLs left", () => {
    for (const n of [2500, 1250]) {
      const text = blob(`${SW}/chunk-${n}.sql`).toString("utf8");
      const ruled = RULED_UPDATE.replace("LIMIT 2500)", `LIMIT ${n})`);
      // the start mark is the statement right before the UPDATE (247 b53bf343 ruling 2)
      const t0 = `DO $chunk4271b${n}t0$\nBEGIN\n  PERFORM pg_catalog.set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true);\nEND\n$chunk4271b${n}t0$;\n\n`;
      expect([n, text.split(t0 + ruled).length]).toEqual([n, 2]);
      const upd = text.indexOf("UPDATE public.cloud_message_links");
      const guard = text.indexOf(`  IF ms_upd > 3000 OR (n_upd < ${n} AND n_null > 0) THEN\n    RAISE EXCEPTION 'CHUNK 20261220120000 STOPPED`);
      expect([n, upd > 0, guard > upd]).toEqual([n, true, true]);
      // the raise uses the time since just before the UPDATE; the answer also reports the time since the request started
      expect(text).toContain("  ms_upd := round((extract(epoch FROM (pg_catalog.clock_timestamp() - pg_catalog.current_setting('keepr4271.chunk_t0')::timestamptz)) * 1000)::numeric, 1);");
      expect(text).toContain("  ms_req := round((extract(epoch FROM (pg_catalog.clock_timestamp() - pg_catalog.now())) * 1000)::numeric, 1);");
      expect(text).toContain("'update_ms', ms_upd, 'in_db_ms', ms_req");
      expect(text).toContain("n_upd bigint := pg_catalog.pg_stat_get_xact_tuples_updated('public.cloud_message_links'::regclass);");
      expect(text.trimEnd().split("\n").pop()).toBe("SELECT pg_catalog.current_setting('keepr4271.chunk')::jsonb AS chunk;");
      expect(text).toContain("RAISE EXCEPTION 'CHUNK 20261220120000 REFUSED, nothing changed: %', bad;");
    }
  });
  // R3: the chunk's pre-check is the migration's 20261220110000 check, and it refuses.
  test("each chunk file carries the migration's 20261220110000 pre-check text and refuses on it before its UPDATE", () => {
    const mig = blob(MIGRATION_120000).toString("utf8");
    const a = "  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a";
    const i = mig.indexOf(a);
    const check = mig.slice(i, mig.indexOf("  END IF;\n", i) + "  END IF;\n".length);
    expect(i > 0 && check.includes("IS DISTINCT FROM '9112f6b4865360cc19fd6c2f988839fc' THEN")).toBe(true);
    for (const n of [2500, 1250]) {
      const text = blob(`${SW}/chunk-${n}.sql`).toString("utf8");
      const refuse = `${check}  IF cardinality(bad) > 0 THEN\n    RAISE EXCEPTION 'CHUNK 20261220120000 REFUSED, nothing changed: %', bad;\n  END IF;\n`;
      const at = text.indexOf(refuse);
      expect([n, at > 0, at < text.indexOf("UPDATE public.cloud_message_links")]).toEqual([n, true, true]);
    }
  });
  // ruling cd235973 (2): the 500 request counts the NULL keys before t0 and before its UPDATE (no row locks yet); the UPDATE
  // is the ruled statement with only the LIMIT changed; the bound and its timing, the refusal and the answer row stay.
  test("chunk-500-pre: the ruled UPDATE at LIMIT 500 once as its own statement, the count before t0 and the UPDATE and none after, the 3000 ms bound on null_before - updated", () => {
    const text = blob(CHUNK_FILE).toString("utf8");
    const ruled = RULED_UPDATE.replace("LIMIT 2500)", `LIMIT ${CHUNK_SIZE})`);
    expect(text.split(`\n\n${ruled}\n`).length).toBe(2);
    expect([(text.match(/^\s*UPDATE\b/gim) || []).length, text.split("UPDATE public.").length, /ORDER BY/i.test(text)]).toEqual([1, 2, false]);
    const cnt = "  SELECT count(*) INTO n_before FROM public.cloud_message_links l WHERE l.sort_at IS NULL;\n";
    const t0 = "  PERFORM pg_catalog.set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true);\n";
    const upd = text.indexOf(ruled);
    expect([text.split(cnt).length, text.indexOf(cnt) < text.indexOf(t0), text.indexOf(t0) < upd]).toEqual([2, true, true]);
    expect(text.slice(text.indexOf(t0) + t0.length, upd)).toBe(`END\n$chunk4271bpre${CHUNK_SIZE}t0$;\n\n`);
    expect(/count\(\*\)/.test(text.slice(upd))).toBe(false);
    expect(text).toContain("  n_null := n_before - n_upd;\n");
    const guard = text.indexOf(`  IF ms_upd > 3000 OR (n_upd < ${CHUNK_SIZE} AND n_null > 0) THEN\n    RAISE EXCEPTION 'CHUNK 20261220120000 STOPPED`);
    expect(guard > upd).toBe(true);
    expect(text).toContain("  ms_upd := round((extract(epoch FROM (pg_catalog.clock_timestamp() - pg_catalog.current_setting('keepr4271.chunk_t0')::timestamptz)) * 1000)::numeric, 1);");
    expect(text).toContain("'null_before', n_before, 'null_after', n_null, 'update_ms', ms_upd, 'in_db_ms', ms_req");
    expect(text.trimEnd().split("\n").pop()).toBe("SELECT pg_catalog.current_setting('keepr4271.chunk')::jsonb AS chunk;");
    const mig = blob(MIGRATION_120000).toString("utf8");
    const i = mig.indexOf("  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a");
    const check = mig.slice(i, mig.indexOf("  END IF;\n", i) + "  END IF;\n".length);
    const at = text.indexOf(`${check}  IF cardinality(bad) > 0 THEN\n    RAISE EXCEPTION 'CHUNK 20261220120000 REFUSED, nothing changed: %', bad;\n  END IF;\n`);
    expect([at > 0, at < upd]).toEqual([true, true]);
    expect(lineOneMarker(CHUNK_FILE)).toBe(`chunk4271bpre${CHUNK_SIZE}`);
  });
  test("the rehearsal bodies are the sender's prefix plus their source, and the ones that write refuse off the test database", () => {
    const R = `${SW}/rehearsal`;
    const body = (f: string) => blob(`${R}/${f}`).toString("utf8");
    const guard = "the 4271 rehearsal refuses to run: TEST DATABASE ONLY";
    expect(body("send-1-chunk-2500-noop.sql")).toBe(tool.APPLY_PREFIX + blob(`${SW}/chunk-2500.sql`).toString("utf8"));
    expect(body("send-4-stop0.sql")).toBe(tool.APPLY_PREFIX + body("chunk-2500-stop0.sql"));
    expect(body("send-5-final-envelope.sql")).toBe(tool.APPLY_PREFIX + body("final-20261220120000-envelope.sql"));
    for (const f of ["send-4-stop0.sql", "send-5-final-envelope.sql"]) expect([f, body(f).includes(guard)]).toEqual([f, true]);
    expect(body("send-4-stop0.sql")).toContain("  IF ms_upd > 0 OR (n_upd < 2500 AND n_null > 0) THEN");
    expect(body("send-5-final-envelope.sql").trimEnd().endsWith("END\n$reh4271end$;")).toBe(true);
    for (const f of ["send-0-pre-read.sql", "send-2b-marker-read.sql"]) expect([f, body(f).startsWith(tool.READ_PREFIX)]).toEqual([f, true]);
    for (const f of ["send-2a-marked-sleep.sql", "send-3-one-transaction.sql"]) expect([f, body(f).startsWith(tool.APPLY_PREFIX)]).toEqual([f, true]);
    expect(body("send-2a-marked-sleep.sql").split("\n")[1]).toBe("-- marker: rehmark4271vis");
    const mr = body("send-2b-marker-read.sql");
    expect([mr.includes("rehmark4271vis"), mr.includes("'rehmark' || '4271vis'"), mr.includes("pid <> pg_backend_pid()")]).toEqual([false, true, true]);
    expect(body("send-3-one-transaction.sql")).toContain("pg_catalog.statement_timestamp() - pg_catalog.now()");
    const b3 = body("send-3b-one-transaction.sql");
    expect(b3.startsWith(tool.APPLY_PREFIX + "SELECT pg_catalog.pg_sleep(0.2);\n")).toBe(true);
    expect([b3.includes("pg_catalog.clock_timestamp() - pg_catalog.now()"), b3.includes("statement_timestamp"), b3.includes("pg_catalog.current_setting('lock_timeout') AS lt")]).toEqual([true, false, true]);
    expect(/\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|TRUNCATE|COPY)\b/i.test(b3.slice(tool.APPLY_PREFIX.length))).toBe(false);
    expect(b3.split(";\n").length - 1).toBe(3);
  });
  // T3: the final request is the migration's pre-check and post-check, without its UPDATE, then its ledger row.
  test("the final request carries the migration's pre-check and post-check text and its ledger INSERT, and no UPDATE", () => {
    const mig = blob(MIGRATION_120000).toString("utf8");
    const fin = blob(FINAL_FILE).toString("utf8");
    const cut = (t: string, a: string, b: string) => { const i = t.indexOf(a); expect([a.slice(0, 40), i >= 0]).toEqual([a.slice(0, 40), true]); return t.slice(i, t.indexOf(b, i) + b.length); };
    for (const [a, b] of [["  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220120000') THEN", "  END IF;\n"],
      ["  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a", "  END IF;\n"], ["  IF cardinality(bad) > 0 THEN\n", "  END IF;\n"],
      ["  SELECT count(*), count(*) FILTER (WHERE l.sort_at IS NULL) INTO n_rows", ";\n"],
      ["  SELECT count(*) FILTER (WHERE l.sort_at IS NULL),\n", ";\n"]]) {
      const part = cut(mig, a, b);
      expect([a.slice(0, 40), fin.split(part).length]).toEqual([a.slice(0, 40), 2]);
    }
    expect(fin).toContain("  IF n_null_after <> 0 OR n_mismatch <> 0 OR n_null_before <> 0 THEN\n    RAISE EXCEPTION 'POST-CHECK 20261220120000 FAILED:");
    const wrapper = blob(`${SW}/apply-20261220120000.sql`).toString("utf8");
    const ledger = wrapper.slice(wrapper.lastIndexOf("\nINSERT INTO supabase_migrations.schema_migrations"));
    expect(ledger).toMatch(/^\nINSERT INTO supabase_migrations\.schema_migrations \(version, name, statements\)\nVALUES \('20261220120000', /);
    expect(fin.split(ledger).length).toBe(2);
    expect(/\bUPDATE\b/.test(fin.split("\n").filter((l) => !l.startsWith("--")).join("\n"))).toBe(false);
    expect(fin.trimEnd().split("\n").pop()).toBe("SELECT pg_catalog.current_setting('keepr4271.final')::jsonb AS final;");
  });
  test("the reader-plan read raises unless the plan uses the sort index and the index is valid", () => {
    const t = blob(READER_PLAN_FILE).toString("utf8");
    expect(t).toContain(`jsonb_path_exists(x_plan, '$.**."Index Name" ? (@ == "cloud_message_links_deal_sort_idx")')`);
    expect(t).toContain("IF (x_out ->> 'uses_sort_index')::boolean IS NOT TRUE OR (x_out ->> 'index_valid')::boolean IS NOT TRUE THEN\n    RAISE EXCEPTION 'READER PLAN 4271 FAILED");
    expect(LIST.find((e) => e.path === READER_PLAN_FILE)?.kind).toBe("read");
    const at = (p: string) => LIST.findIndex((e) => e.path === p);
    expect(at(READER_PLAN_FILE)).toBe(at(ANALYZE_FILE) + 1);
  });
  test("every marker search pattern names a listed file's line-1 marker, every unsent apply's marker is searched, no read matches itself", () => {
    const applies = LIST.filter((e) => e.kind === "apply" && e.seq >= FIRST_UNSENT_SEQ);
    const markers = [...new Set(applies.map((e) => lineOneMarker(e.path) as string))];
    expect(markers.every((m) => !!m)).toBe(true);
    const tree = execFileSync("git", ["ls-tree", "-r", "--name-only", "HEAD", "supabase/tests/backlog-4272-release"], { cwd: ROOT, encoding: "utf8" }).split("\n");
    const reads = MARKER_READS.filter((p) => tree.includes(p));
    expect(reads).toContain(MARKER_READS[0]);
    for (const r of reads) {
      const pats = markerPatterns(r);
      expect([r, pats.length > 0]).toEqual([r, true]);
      for (const pat of pats) expect([r, pat, markers.filter((m) => m.includes(pat)).length > 0]).toEqual([r, pat, true]);
      const text = blob(r).toString("utf8");
      for (const pat of pats) expect([r, pat, text.includes(pat)]).toEqual([r, pat, false]);
      expect(text).toContain("pid <> pg_backend_pid()");
    }
    // the general reads: marker-read-4271.sql for sittings A and B, marker-read-4276.sql for sitting C, marker-read-4276tc.sql for 450, marker-read-4275.sql for 455-462, marker-read-4292.sql for 467-473, marker-read-4276s3.sql for 478 and 480
    const general = [...markerPatterns(CARD_S6.marker), ...markerPatterns(CARD_S5.marker), ...markerPatterns(CARD_S4.marker), ...markerPatterns(MARKER_READS[0]), ...markerPatterns(MARKER_READS[2]), ...markerPatterns(MARKER_READS[4]), ...markerPatterns(MARKER_READS[5]), ...markerPatterns(MARKER_READS[6]), ...markerPatterns(MARKER_READS[7])];
    expect(reads).toContain(MARKER_READS[4]);
    expect(reads).toContain(MARKER_READS[2]);
    for (const m of markers) expect([m, general.some((pat) => m.includes(pat))]).toEqual([m, true]);
    for (const v of VERSIONS_4276) {
      const m = lineOneMarker(`supabase/tests/backlog-4276/apply-${v}.sql`) as string;
      expect([v, m, markerPatterns(MARKER_READS[2]).includes(m)]).toEqual([v, `pre4276t${VERSIONS_4276.indexOf(v) + 1}`, true]);
    }
  });
  test("every md5 and size is the git blob's", () => {
    for (const e of LIST) { const b = blob(e.path); expect([e.path, md5(b), b.length]).toEqual([e.path, e.md5, e.bytes]); }
  });
});

// ---- the tool against stubs ----
const COMMIT = "c".repeat(40);
const SENTINEL = "sbp_SENTINEL_4272_never_logged";
const ans = (s: string) => Buffer.from(s, "utf8");
const OK = { status: 200, body: ans('[{"probe":"ok"}]') };
const pgError = (code: string, text: string) => ({ status: 400, body: ans(JSON.stringify({ message: `Failed to run sql query: ERROR:  ${code}: ${text}\n` })) });
const ERR_22012 = pgError("22012", "division by zero");
const ERR_55P03 = pgError("55P03", "canceling statement due to lock timeout");
type Reply = { status: number; body: Buffer } | Error;
type Call = { host: string; path: string; token: string; query: string; intentSeen: boolean; timeoutMs: number };

const homes: string[] = [];
afterAll(() => homes.forEach((d) => rmSync(d, { recursive: true, force: true })));

// probe (read), one apply, its post-check, the next apply: the opening read and the notice read are exercised by the list tests.
const BASE = [LIST[0], LIST[2], LIST[3], LIST[4]];
function sitting(entries: Entry[] = BASE) {
  const tmp = mkdtempSync(path.join(os.tmpdir(), "keepr-4272-"));
  homes.push(tmp);
  const repo = path.join(tmp, "repo");
  const root = path.join(tmp, "home");
  for (const e of entries) { mkdirSync(path.dirname(path.join(repo, e.path)), { recursive: true }); writeFileSync(path.join(repo, e.path), blob(e.path)); }
  const list = `# test list\n${entries.map((e, i) => `${String(i + 1).padStart(3, "0")}|${e.kind}|${e.path}|${e.md5}|${e.bytes}`).join("\n")}\n`;
  mkdirSync(path.dirname(path.join(repo, tool.LIST_REL)), { recursive: true });
  writeFileSync(path.join(repo, tool.LIST_REL), list);
  const s = { repo, root, listMd5: md5(list), out: [] as string[], calls: [] as Call[], replies: [] as Array<Reply | (() => Promise<Reply>)>, t: 0,
    head: COMMIT, porcelain: "", readToken: (() => SENTINEL) as () => string,
    logDir: path.join(root, tool.LOG_REL), armFile: path.join(root, tool.ARM_REL) };
  const post = async (r: { host: string; path: string; token: string; body: string; timeoutMs: number }) => {
    const query = JSON.parse(r.body).query as string;
    const intentSeen = existsSync(s.logDir) && readdirSync(s.logDir).some((f) => f.endsWith(".intent")
      && JSON.parse(readFileSync(path.join(s.logDir, f), "utf8")).sent_md5 === md5(Buffer.from(query, "utf8")));
    s.calls.push({ host: r.host, path: r.path, token: r.token, query, intentSeen, timeoutMs: r.timeoutMs });
    const next = s.replies.shift();
    if (!next) throw new Error("no reply queued");
    const got = typeof next === "function" ? await next() : next;
    if (got instanceof Error) throw got;
    return got;
  };
  const go = (...argv: string[]) => tool.run({ argv, env: {}, post, readToken: () => s.readToken(), root, repo, now: () => 1.8e12 + ++s.t * 1000,
    git: (a: string[], cwd: string) => (a[0] === "status" ? s.porcelain : a[1] === "HEAD" ? `${s.head}\n` : `${cwd}\n`), print: (x: string) => s.out.push(x) });
  return Object.assign(s, { go, arm: () => go("arm", s.listMd5, COMMIT, "abcdef12") });
}
const lastSentMd5 = (out: string[]) => /sent-md5 ([0-9a-f]{32})/.exec(out.filter((l) => l.includes("sent-md5")).pop() || "")?.[1];

describe("keepr-prod-apply.js", () => {
  beforeAll(() => { expect(existsSync(path.join(os.homedir(), tool.ARM_REL))).toBe(false); }); // S8.2

  test("run() without a transport, or any other wired input, throws (S8.3)", async () => {
    const s = sitting();
    const base = { argv: ["next"], env: {}, post: async () => OK, readToken: () => SENTINEL, root: s.root, repo: s.repo, now: () => 1, git: () => "" };
    for (const k of Object.keys(base)) {
      const o: Record<string, unknown> = { ...base };
      delete o[k];
      await expect(tool.run(o)).rejects.toThrow(`${k} is required`);
    }
  });

  test("static: one project ref, fixed host and path, no env names read, clean test file (S8.5, req 1)", () => {
    const src = readFileSync(TOOL, "utf8");
    expect(tool.PROD_REF).toMatch(/^[a-z]{20}$/);
    expect(src.split(tool.PROD_REF)).toHaveLength(2);
    expect(tool.QUERY_PATH).toBe(`/v1/projects/${tool.PROD_REF}/database/query`);
    expect(src.match(/process\.env/g)).toHaveLength(1);
    expect(src).not.toMatch(/process\.env\s*[.[]/);
    const me = readFileSync(__filename, "utf8");
    for (const bad of [tool.PROD_REF, "/Us" + "ers/", "keepr-prod-apply/" + "arm", "Application " + "Support"]) expect(me).not.toContain(bad);
    expect(me.split("spawnSync" + "(")).toHaveLength(2);
  });

  test("no arm: refused before the keychain or the transport (K6, req 9)", async () => {
    const s = sitting();
    s.readToken = () => { throw new Error("keychain read"); };
    expect(await s.go("next")).toBe(1);
    expect(s.out).toEqual(["refused: no arm"]);
    expect(s.calls).toHaveLength(0);
  });

  test("arm: bad arguments, an expired arm and a moved checkout are refused", async () => {
    const s = sitting();
    expect(await s.go("arm", "f".repeat(32), COMMIT, "abcdef12")).toBe(1);
    expect(await s.go("arm", s.listMd5, COMMIT, "abcdef12", "13")).toBe(1);
    expect(await s.arm()).toBe(0);
    if (process.platform !== "win32") expect(statSync(s.armFile).mode & 0o777).toBe(0o600); // Windows reports no POSIX modes
    s.head = "d".repeat(40);
    expect(await s.go("next")).toBe(1);
    s.head = COMMIT; s.porcelain = "?? x\n";
    expect(await s.go("next")).toBe(1);
    s.porcelain = ""; s.t += 9 * 3600;
    expect(await s.go("next")).toBe(1);
    expect(existsSync(s.armFile)).toBe(false);
    expect(s.calls).toHaveLength(0);
  });

  test("an environment refusal comes first", async () => {
    const s = sitting();
    await s.arm();
    const code = await tool.run({ argv: ["next"], env: { CI: "1" }, post: async () => OK, readToken: () => SENTINEL, root: s.root, repo: s.repo, now: () => 1, git: () => "", print: (x: string) => s.out.push(x) });
    expect([code, s.out.pop()]).toEqual([1, "refused: environment variable CI is set"]);
  });

  test("sends each entry whole with its prefix, intent first, one call each (K3, K13, req 1-4, 10)", async () => {
    const s = sitting();
    await s.arm();
    s.replies.push(OK, OK);
    expect(await s.go("next")).toBe(0);
    expect(await s.go("next")).toBe(0);
    const [read, apply] = s.calls;
    expect([read.host, read.path, apply.path, read.token]).toEqual(["api.supabase.com", tool.QUERY_PATH, tool.QUERY_PATH, SENTINEL]);
    expect(read.query).toBe(tool.READ_PREFIX + blob(BASE[0].path).toString("utf8"));
    expect(Buffer.from(apply.query, "utf8").equals(Buffer.concat([Buffer.from("SET LOCAL lock_timeout = '3s';\n"), blob(BASE[1].path)]))).toBe(true);
    expect(md5(Buffer.from(apply.query, "utf8"))).toBe(lastSentMd5(s.out));
    expect(s.calls.map((c) => c.intentSeen)).toEqual([true, true]);
    expect(readdirSync(s.logDir).sort()).toEqual(["001.1.answer", "001.1.intent", "001.1.result", "002.1.answer", "002.1.intent", "002.1.result"]);
  });

  test("the bytes hashed are the bytes sent, even if the file changes before the send (K2)", async () => {
    const s = sitting();
    await s.arm();
    s.replies.push(OK);
    s.readToken = () => { writeFileSync(path.join(s.repo, BASE[0].path), "SELECT 2;\n"); return SENTINEL; };
    expect(await s.go("next")).toBe(0);
    expect(md5(Buffer.from(s.calls[0].query, "utf8"))).toBe(lastSentMd5(s.out));
    expect(s.calls[0].query).toBe(tool.READ_PREFIX + blob(BASE[0].path).toString("utf8"));
  });

  test("a file whose bytes differ from the list is refused, nothing sent (K1, req 2)", async () => {
    const s = sitting();
    await s.arm();
    const f = path.join(s.repo, BASE[0].path);
    const b = readFileSync(f);
    b[b.length - 2] = b[b.length - 2] === 0x41 ? 0x42 : 0x41;
    writeFileSync(f, b);
    expect(await s.go("next")).toBe(1);
    expect(s.calls).toHaveLength(0);
    expect(existsSync(s.logDir) ? readdirSync(s.logDir) : []).toEqual([]);
  });

  test("a 5 MB answer is logged byte for byte before run() returns (K4, req 6)", async () => {
    const s = sitting();
    await s.arm();
    const big = Buffer.alloc(5 * 1024 * 1024 + 7, "x");
    s.replies.push({ status: 200, body: big });
    expect(await s.go("next")).toBe(0);
    expect(readFileSync(path.join(s.logDir, "001.1.answer")).equals(big)).toBe(true);
  });

  test("a refusal deletes the arm; a new arm re-sends the same entry, never the next (K5, K7)", async () => {
    const s = sitting();
    await s.arm();
    s.replies.push(OK, ERR_22012, OK);
    await s.go("next");
    expect(await s.go("next")).toBe(2);
    expect(existsSync(s.armFile)).toBe(false);
    expect(await s.go("next")).toBe(1);
    await s.arm();
    expect(await s.go("next")).toBe(0);
    expect(s.calls.map((c) => c.query.slice(0, 30))).toEqual([0, 1, 1].map((i) => ((BASE[i].kind === "apply" ? tool.APPLY_PREFIX : tool.READ_PREFIX) + blob(BASE[i].path).toString("utf8")).slice(0, 30)));
    expect(readdirSync(s.logDir).filter((f) => f.endsWith(".intent"))).toEqual(["001.1.intent", "002.1.intent", "002.2.intent"]);
  });

  test("an unknown blocks the entry until a later state read is cited (K5, K14, req 7)", async () => {
    const s = sitting();
    await s.arm();
    s.replies.push(OK, { status: 400, body: ans('{"message":"bad request"}') });
    await s.go("next");
    expect(await s.go("next")).toBe(3);
    expect(existsSync(s.armFile)).toBe(false);
    await s.arm();
    expect(await s.go("next")).toBe(1);
    expect(s.out.pop()).toMatch(/no known result/);
    s.replies.push(OK);
    expect(await s.go("state")).toBe(0);
    const stateAnswer = readdirSync(s.logDir).find((f) => /^state-\d+\.answer$/.test(f)) as string;
    expect(await s.go("resolve", "2", "applied", "--read", path.join(s.logDir, "001.1.answer"))).toBe(1);
    expect(await s.go("resolve", "2", "not-applied", "--read", path.join(s.logDir, stateAnswer))).toBe(0);
    s.replies.push(OK);
    expect(await s.go("next")).toBe(0);
    expect(s.calls).toHaveLength(4);
    expect(s.calls[3].query.startsWith(tool.APPLY_PREFIX)).toBe(true);
  });

  test("answers are classified: 2xx ok, 400 with a Postgres error refused, everything else unknown (K14)", () => {
    expect(tool.classify(200, OK.body)).toEqual({ cls: "ok" });
    expect(tool.classify(400, ERR_22012.body)).toEqual({ cls: "refused", sqlstate: "22012" });
    expect(tool.classify(400, pgError("25006", "cannot execute lo_create() in a read-only transaction").body)).toEqual({ cls: "refused", sqlstate: "25006" });
    for (const [st, b] of [[400, '{"message":"bad request"}'], [400, "not json"], [401, ERR_22012.body.toString()], [413, ""], [502, ""]] as Array<[number, string]>) {
      expect(tool.classify(st, ans(b))).toEqual({ cls: "unknown" });
    }
  });

  test("a received 55P03 keeps the arm for exactly one re-send after a state read", async () => {
    const s = sitting();
    await s.arm();
    s.replies.push(OK, ERR_55P03);
    await s.go("next");
    expect(await s.go("next")).toBe(2);
    expect(existsSync(s.armFile)).toBe(true);
    expect(await s.go("next")).toBe(1);
    s.replies.push(OK);
    await s.go("state");
    const stateAnswer = readdirSync(s.logDir).find((f) => /^state-\d+\.answer$/.test(f)) as string;
    expect(await s.go("resolve", "2", "--read", path.join(s.logDir, stateAnswer))).toBe(0);
    s.replies.push(ERR_55P03);
    expect(await s.go("next")).toBe(2);
    expect(existsSync(s.armFile)).toBe(false);
  });

  test("the client waits past 160 s and gives up at 170 s as unknown (K9, req 8)", async () => {
    jest.useFakeTimers();
    try {
      const s = sitting();
      await s.arm();
      s.replies.push(() => new Promise((r) => setTimeout(() => r(OK), 160000)));
      const p = s.go("next");
      await jest.advanceTimersByTimeAsync(160000);
      expect(await p).toBe(0);
      s.replies.push(() => new Promise(() => undefined));
      const q = s.go("next");
      await jest.advanceTimersByTimeAsync(169000);
      expect(s.calls).toHaveLength(2);
      await jest.advanceTimersByTimeAsync(1000);
      expect(await q).toBe(3);
      expect(s.calls[1].timeoutMs).toBeGreaterThanOrEqual(150000);
    } finally { jest.useRealTimers(); }
  });

  test("the list completing deletes the arm", async () => {
    const s = sitting(BASE.slice(0, 2));
    await s.arm();
    s.replies.push(OK, OK);
    await s.go("next");
    expect(existsSync(s.armFile)).toBe(true);
    await s.go("next");
    expect(existsSync(s.armFile)).toBe(false);
  });

  test("the token is never written to a log or printed (K12)", async () => {
    const s = sitting();
    await s.arm();
    s.replies.push(OK, ERR_22012);
    await s.go("next");
    await s.go("next");
    await s.arm();
    s.replies.push(Object.assign(new Error("socket hang up"), { code: "ECONNRESET" }));
    await s.go("next");
    const files: string[] = [];
    const walk = (d: string) => readdirSync(d).forEach((f) => (statSync(path.join(d, f)).isDirectory() ? walk(path.join(d, f)) : files.push(path.join(d, f))));
    walk(s.root);
    expect(files.length).toBeGreaterThan(8);
    for (const f of files) expect([f, readFileSync(f, "utf8").includes(SENTINEL)]).toEqual([f, false]);
    expect(s.out.join("\n")).not.toContain(SENTINEL);
  });

  test("a run stopped after the intent and before the result: next refuses, sends nothing, deletes the arm (S5b)", async () => {
    const s = sitting();
    await s.arm();
    s.replies.push(OK, Object.assign(new Error("socket hang up"), { code: "ECONNRESET" }));
    await s.go("next");
    expect(await s.go("next")).toBe(3);
    // The files a killed run leaves: the intent of attempt 1 of entry 2, no answer, no result.
    rmSync(path.join(s.logDir, "002.1.answer"));
    rmSync(path.join(s.logDir, "002.1.result"));
    expect(readdirSync(s.logDir).filter((f) => f.startsWith("002"))).toEqual(["002.1.intent"]);
    await s.arm();
    expect(existsSync(s.armFile)).toBe(true);
    expect(await s.go("next")).toBe(1);
    expect(s.out.pop()).toMatch(/entry 002 has no known result/);
    expect(s.calls).toHaveLength(2);
    expect(existsSync(s.armFile)).toBe(false);
    expect(readdirSync(s.logDir).filter((f) => f.startsWith("002"))).toEqual(["002.1.intent"]);
  });

  test("resolve refuses a state read that is not later than the attempt (M2)", async () => {
    const s = sitting();
    await s.arm();
    s.replies.push(OK, OK, Object.assign(new Error("socket hang up"), { code: "ECONNRESET" }));
    await s.go("next");
    await s.go("state");
    await s.go("next");
    const early = readdirSync(s.logDir).find((f) => /^state-\d+\.answer$/.test(f)) as string;
    const attempt = JSON.parse(readFileSync(path.join(s.logDir, "002.1.result"), "utf8"));
    expect(JSON.parse(readFileSync(path.join(s.logDir, early.replace(".answer", ".result")), "utf8")).time).toBeLessThan(attempt.time);
    expect(await s.go("resolve", "2", "not-applied", "--read", path.join(s.logDir, early))).toBe(1);
    expect(s.out.pop()).toMatch(/ok and logged after the attempt/);
    // Boundary: a state read at the very time of the attempt is still refused, one millisecond later is accepted.
    const stateResult = path.join(s.logDir, early.replace(".answer", ".result"));
    const rec = JSON.parse(readFileSync(stateResult, "utf8"));
    writeFileSync(stateResult, JSON.stringify({ ...rec, time: attempt.time }));
    expect(await s.go("resolve", "2", "not-applied", "--read", path.join(s.logDir, early))).toBe(1);
    writeFileSync(stateResult, JSON.stringify({ ...rec, time: attempt.time + 1 }));
    expect(await s.go("resolve", "2", "not-applied", "--read", path.join(s.logDir, early))).toBe(0);
    expect(readdirSync(s.logDir).filter((f) => f.endsWith(".resolved"))).toEqual(["002.1.resolved"]);
  });

  test("resolve refuses the verdict applied for a read entry", async () => {
    const s = sitting();
    await s.arm();
    s.replies.push(Object.assign(new Error("socket hang up"), { code: "ECONNRESET" }), OK);
    expect(await s.go("next")).toBe(3);
    await s.arm();
    await s.go("state");
    const stateAnswer = path.join(s.logDir, readdirSync(s.logDir).find((f) => /^state-\d+\.answer$/.test(f)) as string);
    expect(await s.go("resolve", "1", "applied", "--read", stateAnswer)).toBe(1);
    expect(s.out.pop()).toMatch(/a read changes nothing/);
    expect(readdirSync(s.logDir).filter((f) => f.endsWith(".resolved"))).toEqual([]);
    expect(await s.go("resolve", "1", "not-applied", "--read", stateAnswer)).toBe(0);
  });

  test("a second run while the lock is held refuses at the lock and sends nothing (M4)", async () => {
    const s = sitting();
    await s.arm();
    let release: (r: Reply) => void = () => undefined;
    s.replies.push(() => new Promise<Reply>((r) => { release = r; }));
    const first = s.go("next");
    while (s.calls.length === 0) await new Promise((r) => setImmediate(r));
    expect(existsSync(path.join(s.logDir, "lock"))).toBe(true);
    expect(await s.go("next")).toBe(1);
    expect(s.out.pop()).toMatch(/another run holds the lock/);
    expect(await s.go("state")).toBe(1);
    expect(s.out.pop()).toMatch(/another run holds the lock/);
    expect(s.calls).toHaveLength(1);
    expect(existsSync(path.join(s.logDir, "lock"))).toBe(true);
    release(OK);
    expect(await first).toBe(0);
    expect(existsSync(path.join(s.logDir, "lock"))).toBe(false);
  });

  test("the intent file is created exclusively: an existing one stops the run before any send (M5)", async () => {
    const s = sitting();
    await s.arm();
    // Another process creates the same tag between the check and the write.
    s.readToken = () => { writeFileSync(path.join(s.logDir, "001.1.intent"), "{}"); return SENTINEL; };
    expect(await s.go("next")).toBe(1);
    expect(s.out.pop()).toMatch(/EEXIST/);
    expect(s.calls).toHaveLength(0);
    expect(readFileSync(path.join(s.logDir, "001.1.intent"), "utf8")).toBe("{}");
    expect(existsSync(path.join(s.logDir, "lock"))).toBe(false);
  });

  test("the real transport is seen by the net-guard (S8.4)", async () => {
    let err: { code?: string } | null = null;
    try { await tool.httpsPost({ host: "192.0.2.1", path: "/x", token: "fake", body: "{}", timeoutMs: 1000 }); } catch (e) { err = e as { code?: string }; }
    expect(err && err.code).toBe("KEEPR_NET_GUARD_BLOCKED");
    const consumed = (global as unknown as { __KEEPR_NET_CONSUME__: () => Array<{ host: string }> | null }).__KEEPR_NET_CONSUME__() || [];
    expect(consumed.map((a) => a.host)).toEqual(["192.0.2.1"]);
  });

  // T7: sitting B lists one chunk file at many seqs; each seq is sent once, and no seq counts as done by another's result.
  test("one file listed at consecutive seqs is sent once per seq; the list completing deletes the arm", async () => {
    const chunk = LIST.find((e) => e.path === CHUNK_FILE) as Entry;
    const s = sitting([LIST[0], chunk, chunk, chunk]);
    await s.arm();
    s.replies.push(OK, OK, OK, OK);
    for (let i = 0; i < 4; i++) expect(await s.go("next")).toBe(0);
    expect(s.calls).toHaveLength(4);
    expect(new Set(s.calls.slice(1).map((c) => c.query)).size).toBe(1);
    expect(readdirSync(s.logDir).filter((f) => f.endsWith(".intent")).sort()).toEqual(["001.1.intent", "002.1.intent", "003.1.intent", "004.1.intent"]);
    expect(existsSync(s.armFile)).toBe(false);
    expect(await s.go("next")).toBe(1);
  });
  // T8, sender side: the fallback list names chunk-1250.sql at the chunk seqs. Under its own arm every chunk seq is sent
  // again with the new file (an ok 2,500 attempt does not make a 1,250 entry done); the unchanged entry 001 stays done.
  test("after a stopped chunk, a list naming another chunk file at those seqs re-sends each of them under a new arm", async () => {
    const c25 = LIST.find((e) => e.path === CHUNK_FILE) as Entry;
    const s = sitting([LIST[0], c25, c25, c25]);
    await s.arm();
    s.replies.push(OK, OK, pgError("P0001", "CHUNK 20261220120000 STOPPED, rolled back: in-db 3120.4 ms, updated 2500, NULL after 9000"));
    expect(await s.go("next")).toBe(0);
    expect(await s.go("next")).toBe(0);
    expect(await s.go("next")).toBe(2);
    expect(existsSync(s.armFile)).toBe(false);
    const p12 = `${SW}/chunk-1250.sql`;
    const b12 = blob(p12);
    writeFileSync(path.join(s.repo, p12), b12);
    const c12 = { kind: "apply", path: p12, md5: md5(b12), bytes: b12.length };
    const list = `# test list\n${[LIST[0], c12, c12, c12].map((e, i) => `${String(i + 1).padStart(3, "0")}|${e.kind}|${e.path}|${e.md5}|${e.bytes}`).join("\n")}\n`;
    writeFileSync(path.join(s.repo, tool.LIST_REL), list);
    s.listMd5 = md5(list);
    expect(await s.arm()).toBe(0);
    s.replies.push(OK, OK, OK);
    for (let i = 0; i < 3; i++) expect(await s.go("next")).toBe(0);
    expect(s.calls.slice(3).map((c) => c.query.endsWith(b12.toString("utf8")))).toEqual([true, true, true]);
    expect(readdirSync(s.logDir).filter((f) => f.endsWith(".intent")).sort())
      .toEqual(["001.1.intent", "002.1.intent", "002.2.intent", "003.1.intent", "003.2.intent", "004.1.intent"]);
    expect(existsSync(s.armFile)).toBe(false);
  });
  // T9, sender side, the 500 list after the 1,250 stop (log state of 2026-12-24: 097.2 ok with chunk-1250.sql, 098.1
  // refused under the old arm): the entry already ok at the same path and md5 stays done; the refused seq now names the size
  // read and is sent as its attempt 2 under the new arm, with no resolve; the 500 chunks follow.
  test("the 500 list after a stopped 1,250 list: the ok 1,250 seq stays done, the refused seq is sent as attempt 2 with its new file", async () => {
    const c12e = LIST.find((e) => e.path === DONE_097[0]) as Entry;
    const s = sitting([LIST[0], c12e, c12e]);
    await s.arm();
    s.replies.push(OK, OK, pgError("P0001", "CHUNK 20261220120000 STOPPED, rolled back: 3025.1 ms since the UPDATE started"));
    expect(await s.go("next")).toBe(0);
    expect(await s.go("next")).toBe(0);
    expect(await s.go("next")).toBe(2);
    expect(existsSync(s.armFile)).toBe(false);
    const size = LIST.find((e) => e.path === SIZE_READ_FILE) as Entry;
    const c5 = LIST.find((e) => e.path === CHUNK_FILE) as Entry;
    for (const e of [size, c5]) { mkdirSync(path.dirname(path.join(s.repo, e.path)), { recursive: true }); writeFileSync(path.join(s.repo, e.path), blob(e.path)); }
    const list = `# test list\n${[LIST[0], c12e, size, c5, c5].map((e, i) => `${String(i + 1).padStart(3, "0")}|${e.kind}|${e.path}|${e.md5}|${e.bytes}`).join("\n")}\n`;
    writeFileSync(path.join(s.repo, tool.LIST_REL), list);
    s.listMd5 = md5(list);
    s.t += 1000;
    expect(await s.arm()).toBe(0);
    s.replies.push(OK, OK, OK);
    for (let i = 0; i < 3; i++) expect(await s.go("next")).toBe(0);
    expect(s.calls.slice(3).map((c) => [c.query.startsWith(tool.READ_PREFIX), c.query.endsWith(blob(c5.path).toString("utf8"))]))
      .toEqual([[true, false], [false, true], [false, true]]);
    expect(readdirSync(s.logDir).filter((f) => f.endsWith(".intent")).sort())
      .toEqual(["001.1.intent", "002.1.intent", "003.1.intent", "003.2.intent", "004.1.intent", "005.1.intent"]);
    expect(existsSync(s.armFile)).toBe(false);
  });
  // T10 (ruling b301a27c): a size read that raises is refused and deletes the arm; nothing later is sent under that arm;
  // a new arm on the same list sends the same entry again as its attempt 2, and the list goes on from there.
  test("a raising size read deletes the arm; a new arm on the same list re-sends that entry as attempt 2, then continues", async () => {
    const size = LIST.find((e) => e.path === SIZE_READ_FILE) as Entry;
    const c5 = LIST.find((e) => e.path === CHUNK_FILE) as Entry;
    const s = sitting([LIST[0], c5, size, c5]);
    await s.arm();
    s.replies.push(OK, OK, pgError("P0001", "SIZE READ 4271 STOP: database bytes over 1500000000 or n_dead_tup over 61500: {}"));
    expect(await s.go("next")).toBe(0);
    expect(await s.go("next")).toBe(0);
    expect(await s.go("next")).toBe(2);
    expect(existsSync(s.armFile)).toBe(false);
    expect(await s.go("next")).toBe(1);
    expect(s.calls).toHaveLength(3);
    expect(await s.arm()).toBe(0);
    s.replies.push(OK, OK);
    expect(await s.go("next")).toBe(0);
    expect(await s.go("next")).toBe(0);
    expect([s.calls[3].query.startsWith(tool.READ_PREFIX), s.calls[3].query.endsWith(blob(size.path).toString("utf8"))]).toEqual([true, true]);
    expect(readdirSync(s.logDir).filter((f) => f.endsWith(".intent")).sort())
      .toEqual(["001.1.intent", "002.1.intent", "003.1.intent", "003.2.intent", "004.1.intent"]);
    expect(existsSync(s.armFile)).toBe(false);
  });
  // BACKLOG-4276 20261220200000, sender side, with the listed files: a pre-read that raises stops before the apply; the post-check
  // of the kit is recorded ok whatever it answers, so its stop is the operator's; a post-read that raises deletes the arm.
  test("the 20261220200000 entries: a refused pre-read sends no apply; a red per-kit post-check is still ok to the sender; a refused post-read deletes the arm", async () => {
    const tc = LIST.slice(448, 453);
    const s = sitting([LIST[0], ...tc]);
    await s.arm();
    const refused = (t: string) => pgError("22P02", `invalid input syntax for type integer: \"${t} || VALUES: {}\"`);
    s.replies.push(OK, refused("PREREAD 4276TC REFUSED: ledger ends at 20261220190000"));
    expect([await s.go("next"), await s.go("next")]).toEqual([0, 2]);
    expect(existsSync(s.armFile)).toBe(false);
    expect(await s.go("next")).toBe(1);
    expect(s.calls.map((c) => c.query.includes("INSERT INTO supabase_migrations"))).toEqual([false, false]);
    expect(await s.arm()).toBe(0);
    s.replies.push(OK, OK, { status: 200, body: ans('[{"all_ok":false,"checks":91,"failed":["mcp_enter body"]}]') }, OK,
      refused("POSTREAD 4276TC REFUSED: one transaction wrote the ledger row and _mcp_connect_offer"));
    const codes: number[] = [];
    for (let i = 0; i < 5; i++) codes.push(await s.go("next"));
    expect(codes).toEqual([0, 0, 0, 0, 2]);
    expect(existsSync(s.armFile)).toBe(false);
    expect(s.calls.slice(2).map((c) => c.query)).toEqual(tc.map((e) => (e.kind === "apply" ? tool.APPLY_PREFIX : tool.READ_PREFIX) + blob(e.path).toString("utf8")));
  });
  // accept (BACKLOG-4276, ruling 413fade7). Result shape as logged for a post-check that raises through a cast:
  // {"time":…,"status":400,"cls":"refused","sqlstate":"22P02","elapsed_ms":…,"error":null}; the sender writes it here itself.
  describe("accept", () => {
    const READS = [LIST[0], LIST[1], LIST[3]];
    const ERR_22P02 = pgError("22P02", 'invalid input syntax for type integer: "POSTCHECK FAILED: one term"');
    const RESET = () => Object.assign(new Error("socket hang up"), { code: "ECONNRESET" });
    const NOTICE = "0123abcd";
    const accepted = (s: ReturnType<typeof sitting>) => (existsSync(s.logDir) ? readdirSync(s.logDir) : []).filter((f) => f.endsWith(".accepted"));
    const relist = (s: ReturnType<typeof sitting>, entries: Array<{ kind: string; path: string; bytes: Buffer }>) => {
      for (const e of entries) { mkdirSync(path.dirname(path.join(s.repo, e.path)), { recursive: true }); writeFileSync(path.join(s.repo, e.path), e.bytes); }
      const list = `# test list\n${entries.map((e, i) => `${String(i + 1).padStart(3, "0")}|${e.kind}|${e.path}|${md5(e.bytes)}|${e.bytes.length}`).join("\n")}\n`;
      writeFileSync(path.join(s.repo, tool.LIST_REL), list);
      s.listMd5 = md5(list);
    };
    const asIs = (e: Entry) => ({ kind: e.kind, path: e.path, bytes: blob(e.path) });
    // Arms, then runs `next` once per reply.
    const sendAll = async (s: ReturnType<typeof sitting>, ...replies: Reply[]) => {
      await s.arm();
      s.replies.push(...replies);
      const codes: number[] = [];
      for (let i = 0; i < replies.length; i++) codes.push(await s.go("next"));
      return codes;
    };
    const expectRefused = async (s: ReturnType<typeof sitting>, seq: string, message: RegExp) => {
      const calls = s.calls.length;
      const code = await s.go("accept", seq, "--notice", NOTICE);
      expect([code, accepted(s)]).toEqual([1, []]);
      expect(s.out.pop()).toMatch(message);
      expect(s.calls).toHaveLength(calls);
    };

    test("three reads, the second refused 22P02: accept 2, then next sends the third and the list completes", async () => {
      expect(READS.map((e) => e.kind)).toEqual(["read", "read", "read"]);
      const s = sitting(READS);
      expect(await sendAll(s, OK, ERR_22P02)).toEqual([0, 2]);
      const logged = JSON.parse(readFileSync(path.join(s.logDir, "002.1.result"), "utf8"));
      expect(logged).toEqual({ time: expect.any(Number), status: 400, cls: "refused", sqlstate: "22P02", elapsed_ms: expect.any(Number), error: null });
      expect(existsSync(s.armFile)).toBe(false);
      expect(await s.go("accept", "2", "--notice", NOTICE)).toBe(0); // no arm needed, none written
      expect(s.out.slice(-3)).toEqual([`PRODUCTION accepted entry 002 attempt 1 (refused 22P02), notice row ${NOTICE}`,
        'PRODUCTION refused answer 22P02: Failed to run sql query: ERROR:  22P02: invalid input syntax for type integer: "POSTCHECK FAILED: one term"',
        `PRODUCTION next entry 003 read ${READS[2].path}`]);
      expect(existsSync(s.armFile)).toBe(false);
      expect(s.calls).toHaveLength(2);
      expect(accepted(s)).toEqual(["002.1.accepted"]);
      expect(JSON.parse(readFileSync(path.join(s.logDir, "002.1.accepted"), "utf8"))).toEqual({ time: expect.any(Number), seq: 2, kind: "read",
        path: READS[1].path, file_md5: READS[1].md5, notice: NOTICE, attempt: 1, sqlstate: "22P02", list_md5: s.listMd5 });
      expect(await sendAll(s, OK)).toEqual([0]);
      expect(s.calls[2].query).toBe(tool.READ_PREFIX + blob(READS[2].path).toString("utf8"));
      expect(readdirSync(s.logDir).filter((f) => f.endsWith(".intent")).sort()).toEqual(["001.1.intent", "002.1.intent", "003.1.intent"]);
      expect(existsSync(s.armFile)).toBe(false);
    });

    test("state names an accepted entry as accepted, not ok, with its notice row; resolve and a second accept still refuse it", async () => {
      const s = sitting(READS);
      await sendAll(s, OK, ERR_22P02);
      const line = `PRODUCTION entry 002 accepted, not ok: attempt 1 refused 22P02, notice row ${NOTICE}`;
      await s.arm();
      s.replies.push(OK, OK);
      expect(await s.go("state")).toBe(0);
      expect(s.out).not.toContain(line);
      expect(await s.go("accept", "2", "--notice", NOTICE)).toBe(0); // an arm in place is neither needed nor used up
      expect(existsSync(s.armFile)).toBe(true);
      expect(await s.go("state")).toBe(0);
      expect(s.out.filter((l) => / accepted, not ok/.test(l))).toEqual([line]);
      const stateAnswer = path.join(s.logDir, readdirSync(s.logDir).filter((f) => /^state-\d+\.answer$/.test(f)).sort().pop() as string);
      for (const verdict of ["applied", "not-applied"]) expect(await s.go("resolve", "2", verdict, "--read", stateAnswer)).toBe(1);
      expect(s.out.pop()).toMatch(/a refusal needs the owner/);
      expect(await s.go("accept", "2", "--notice", "ffffffff")).toBe(1);
      expect(s.out.pop()).toBe("refused: 002.1.accepted already exists");
      expect(JSON.parse(readFileSync(path.join(s.logDir, "002.1.accepted"), "utf8")).notice).toBe(NOTICE);
    });

    test("accept on an apply entry is refused", async () => {
      const s = sitting();
      expect(await sendAll(s, OK, ERR_22012)).toEqual([0, 2]);
      await expectRefused(s, "2", /entry 002 is an apply; only a read can be accepted/);
    });

    test("accept on an unknown result, or on an attempt with no result file, is refused", async () => {
      const s = sitting(READS);
      expect(await sendAll(s, OK, RESET())).toEqual([0, 3]);
      await expectRefused(s, "2", /entry 002 has no known result/);
      rmSync(path.join(s.logDir, "002.1.answer")); // what a killed run leaves: the intent only
      rmSync(path.join(s.logDir, "002.1.result"));
      await expectRefused(s, "2", /entry 002 has no known result/);
    });

    test.each(["55P03", "40P01"])("accept on a lock refusal (%s) is refused", async (code) => {
      const s = sitting(READS);
      expect(await sendAll(s, OK, pgError(code, "lock"))).toEqual([0, 2]);
      await expectRefused(s, "2", /entry 002 was refused on a lock/);
    });

    test("accept on an entry with an ok result is refused", async () => {
      const s = sitting(READS);
      expect(await sendAll(s, OK)).toEqual([0]);
      await expectRefused(s, "1", /entry 001 already has an ok result/);
    });

    test("accept on an entry with no attempt is refused, with and without a log directory", async () => {
      const s = sitting(READS);
      await expectRefused(s, "2", /entry 002 has no attempt to accept/);
      expect(await sendAll(s, OK)).toEqual([0]);
      await expectRefused(s, "2", /entry 002 has no attempt to accept/);
    });

    test("a missing or malformed notice, a bad seq and extra words are refused", async () => {
      const s = sitting(READS);
      await sendAll(s, OK, ERR_22P02);
      for (const args of [[], ["2"], ["2", "--notice"], ["2", NOTICE], ["2", "--notice", ""], ["2", "--notice", "0123abc"], ["2", "--notice", "0123abcde"],
        ["2", "--notice", "0123ABCD"], ["2", "--notice", "0123abcg"], ["2", "--notice", `${NOTICE}\n`], ["2", "--notice", NOTICE, "x"],
        ["0", "--notice", NOTICE], ["4", "--notice", NOTICE], ["-1", "--notice", NOTICE], ["2.0", "--notice", NOTICE], ["x", "--notice", NOTICE]]) {
        expect([args, await s.go("accept", ...args), s.out.pop()]).toEqual([args, 1, "refused: usage accept <seq> --notice <notice-row-8hex>"]);
      }
      expect(accepted(s)).toEqual([]);
    });

    test("a refusal of another file at that seq cannot be accepted: the listed read was never sent", async () => {
      const s = sitting([LIST[0], LIST[2]]);
      expect(await sendAll(s, OK, ERR_22012)).toEqual([0, 2]);
      relist(s, [asIs(LIST[0]), asIs(LIST[3])]);
      await expectRefused(s, "2", /the last attempt of entry 002 sent another file/);
    });

    test("accept with a different md5 is ignored: a list with new bytes at the same path re-sends the entry", async () => {
      const s = sitting(READS);
      await sendAll(s, OK, ERR_22P02);
      expect(await s.go("accept", "2", "--notice", NOTICE)).toBe(0);
      const bytes = Buffer.concat([blob(READS[1].path), ans("-- changed\n")]);
      relist(s, [asIs(READS[0]), { kind: "read", path: READS[1].path, bytes }, asIs(READS[2])]);
      expect(await sendAll(s, OK)).toEqual([0]);
      expect(s.calls[2].query).toBe(tool.READ_PREFIX + bytes.toString("utf8"));
      expect(existsSync(path.join(s.logDir, "002.2.intent"))).toBe(true);
    });

    test("accept with a different path is ignored: a list with the same bytes at another path re-sends the entry", async () => {
      const s = sitting(READS);
      await sendAll(s, OK, ERR_22P02);
      expect(await s.go("accept", "2", "--notice", NOTICE)).toBe(0);
      const moved = READS[1].path.replace(/\.sql$/, "-moved.sql");
      relist(s, [asIs(READS[0]), { kind: "read", path: moved, bytes: blob(READS[1].path) }, asIs(READS[2])]);
      expect(await sendAll(s, OK)).toEqual([0]);
      expect(JSON.parse(readFileSync(path.join(s.logDir, "002.2.intent"), "utf8")).path).toBe(moved);
    });

    // Review e2496bfe, M1: the two ways a changed kind label could have passed over an apply.
    test("route A: a refused apply relabelled read cannot be accepted; with the label restored, next sends the apply", async () => {
      const entries = [LIST[0], LIST[2], LIST[4]];
      expect(entries.map((e) => e.kind)).toEqual(["read", "apply", "apply"]);
      const s = sitting(entries);
      expect(await sendAll(s, OK, ERR_22012)).toEqual([0, 2]);
      relist(s, entries.map((e, i) => ({ ...asIs(e), kind: i === 1 ? "read" : e.kind })));
      await expectRefused(s, "2", /the last attempt of entry 002 was sent as an apply/);
      relist(s, entries.map(asIs));
      expect(await sendAll(s, OK)).toEqual([0]);
      expect(s.calls[2].query).toBe(tool.APPLY_PREFIX + blob(entries[1].path).toString("utf8"));
    });

    test("route B: a writing file listed read by mistake, refused and accepted: once listed apply, next sends it", async () => {
      const entries = [LIST[0], LIST[2], LIST[4]];
      const s = sitting([entries[0], { ...entries[1], kind: "read" }, entries[2]]);
      expect(await sendAll(s, OK, pgError("25006", "cannot execute CREATE TABLE in a read-only transaction"))).toEqual([0, 2]);
      expect(await s.go("accept", "2", "--notice", NOTICE)).toBe(0);
      relist(s, entries.map(asIs));
      expect(await sendAll(s, OK)).toEqual([0]);
      expect(s.calls[2].query).toBe(tool.APPLY_PREFIX + blob(entries[1].path).toString("utf8"));
    });

    // Attempt 1 refused and accepted; the seq relisted with new bytes, refused again as attempt 2.
    const refusedTwice = async () => {
      const s = sitting(READS);
      await sendAll(s, OK, ERR_22P02);
      expect(await s.go("accept", "2", "--notice", NOTICE)).toBe(0);
      const bytes = Buffer.concat([blob(READS[1].path), ans("-- changed\n")]);
      relist(s, [asIs(READS[0]), { kind: "read", path: READS[1].path, bytes }, asIs(READS[2])]);
      expect(await sendAll(s, ERR_22P02)).toEqual([2]);
      return s;
    };

    test("an accepted entry relisted with new bytes and refused again is not done; a second accept writes a second record", async () => {
      const s = await refusedTwice();
      await s.arm();
      s.replies.push(OK);
      expect(await s.go("state")).toBe(0);
      expect(s.out.filter((l) => / accepted, not ok/.test(l))).toEqual([]);
      expect(await s.go("accept", "2", "--notice", "89abcdef")).toBe(0);
      expect(accepted(s).sort()).toEqual(["002.1.accepted", "002.2.accepted"]);
      expect(JSON.parse(readFileSync(path.join(s.logDir, "002.2.accepted"), "utf8"))).toMatchObject({ attempt: 2, notice: "89abcdef" });
      s.replies.push(OK);
      expect(await s.go("next")).toBe(0);
      expect(s.calls.pop()?.query).toBe(tool.READ_PREFIX + blob(READS[2].path).toString("utf8"));
    });

    test("only the last attempt's record counts: the first bytes listed again after a later refusal are sent again", async () => {
      const s = await refusedTwice();
      relist(s, READS.map(asIs));
      expect(await sendAll(s, OK)).toEqual([0]);
      expect(s.calls.pop()?.query).toBe(tool.READ_PREFIX + blob(READS[1].path).toString("utf8"));
      expect(existsSync(path.join(s.logDir, "002.3.intent"))).toBe(true);
    });

    test("the end-of-list message says ok or accepted only when an entry was accepted", async () => {
      const s = sitting(READS.slice(0, 2));
      await sendAll(s, OK, ERR_22P02);
      expect(await s.go("accept", "2", "--notice", NOTICE)).toBe(0);
      expect(s.out.pop()).toBe("PRODUCTION no entry left to send");
      const t = sitting(READS.slice(0, 2));
      await sendAll(t, OK, OK);
      for (const [x, message] of [[s, "refused: every entry is ok or accepted (arm deleted)"], [t, "refused: every entry has an ok result (arm deleted)"]] as const) {
        expect(await x.arm()).toBe(0);
        expect([await x.go("next"), x.out.pop(), existsSync(x.armFile)]).toEqual([1, message, false]);
        expect(x.calls).toHaveLength(2);
      }
    });

    test("an empty or cut-off record stops next and state, sends nothing and names the file", async () => {
      const s = sitting(READS);
      await sendAll(s, OK, ERR_22P02);
      expect(await s.go("accept", "2", "--notice", NOTICE)).toBe(0);
      const record = path.join(s.logDir, "002.1.accepted");
      const whole = readFileSync(record, "utf8");
      await s.arm();
      for (const text of ["", whole.slice(0, 40)]) {
        writeFileSync(record, text);
        for (const cmd of ["next", "state"]) {
          expect(await s.go(cmd)).toBe(1);
          expect(s.out.pop()).toMatch(/^refused: the record 002\.1\.accepted cannot be read/);
        }
      }
      expect(s.calls).toHaveLength(2);
      expect([existsSync(s.armFile), existsSync(path.join(s.logDir, "lock"))]).toEqual([true, false]);
    });
  });

  test("spawned under jest or CI the tool refuses and prints nothing else (S8.1, K8)", () => {
    const ciEnv: Record<string, string | undefined> = { ...process.env, CI: "1" };
    for (const k of tool.REFUSE_ENV) if (k !== "CI") delete ciEnv[k];
    const cases: Array<[Record<string, string | undefined>, string]> = [[{ ...process.env, JEST_WORKER_ID: "1" }, "JEST_WORKER_ID"], [ciEnv, "CI"]];
    for (const [env, name] of cases) {
      const r = spawnSync(process.execPath, [TOOL, "next"], { env: env as NodeJS.ProcessEnv, encoding: "utf8" });
      expect([r.status, r.stdout, r.stderr]).toEqual([1, `refused: environment variable ${name} is set\n`, ""]);
    }
  });
});
