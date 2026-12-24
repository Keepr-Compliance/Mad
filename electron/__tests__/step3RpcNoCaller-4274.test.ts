/**
 * @jest-environment node
 *
 * BACKLOG-4274 / BACKLOG-4271: release gate. Step 3 (the "all" message upload level) is a LATER release, but its SQL
 * functions are already defined by two migrations on this branch. This suite fails when shipped code, a script, a
 * workflow or a later migration names one of them, so a call (or a cron schedule) cannot ship before step 3 is
 * released.
 *
 *   1. The step-3 function list is DERIVED at test time from the two step-3 migrations (every
 *      `CREATE [OR REPLACE] FUNCTION public.<name>(`). Functions those migrations only REPLACE (already defined by an
 *      earlier migration, and called by step 1 today) are subtracted; that set is derived too, and must equal the
 *      explicit, commented ALREADY_DEFINED list below.
 *   2. Every non-test file under src/, electron/, broker-portal/, admin-portal/, packages/, scripts/, .github/ and
 *      supabase/ (Edge Functions, config, contracts, and EVERY migration other than the two step-3 files) is searched
 *      for each new name as a whole word, case-insensitive. A line naming one fails unless
 *        - its exact trimmed text, with its file, is listed in ALLOWED_LINES (a comment, a constant, a grant, a catalog
 *          read). Pins are by TEXT, not line number: an edit elsewhere in the file does not matter, and a pinned line
 *          that is changed (a call appended, the line replaced) no longer matches. The set of allowed lines seen must
 *          equal ALLOWED_LINES exactly, so a stale pin fails too. A pinned line that CALLS a step-3 function
 *          (`public.<name>(` or `<name>(` outside a quoted catalog literal and outside `FUNCTION public.<name>(`)
 *          passes only when every step-3 name on that line is in READ_ONLY_PREDICATES: pure read predicates (STABLE or
 *          IMMUTABLE SQL, no write, no call out except to another predicate) that a later migration may call to gate
 *          its own work, because calling one ships no step-3 work. Their definitions are read and checked below; or
 *        - it is a `CREATE [OR REPLACE] FUNCTION public.<name>(` definition line in supabase/migrations/ that names
 *          only the function it defines, once.
 *      So a call from app code, an Edge Function, a script, a workflow, a later migration's body, `EXECUTE`,
 *      `PERFORM`, `cron.schedule(…)` or `net.http_post(…)` naming a step-3 function goes red.
 *   3. `cloud_account_notice_claim` / `_done` are named only by the unused ACCOUNT_NOTICE_CONFIG in
 *      broker-portal/lib/aiApps/cloudNotices.ts: that file's three identifiers are pinned to their lines by text.
 *
 * Files are read as raw bytes and searched with Buffer.indexOf: a file holding a stray NUL byte (the repo once had a
 * source file that grep silently skipped as binary) is searched like any other. Nothing is skipped as binary.
 *
 * Not seen: a name built by string concatenation at run time; the two step-3 migrations themselves (not scanned).
 */
import fs from "node:fs";
import path from "node:path";

const ROOT = path.resolve(__dirname, "../..");
const MIGRATIONS = "supabase/migrations";
const STEP3_VERSIONS = ["20261209100000", "20261209110000"];

/**
 * Defined by an earlier migration and only REPLACED by the step-3 migrations. Step 1 calls the first four today
 * (electron/services/cloudSync/cloudClient.ts: `bare("get_my_cloud_autosave_state")`, `call("set_my_cloud_autosave")`,
 * `call("cloud_tombstone")`, `call("cloud_list_install_rows")`); the fifth is a trigger function first defined by
 * 20261203100000 and fired by that migration's trigger, never called by name.
 */
const ALREADY_DEFINED = [
  "_cloud_message_scope_gate",
  "cloud_list_install_rows",
  "cloud_tombstone",
  "get_my_cloud_autosave_state",
  "set_my_cloud_autosave",
];
const CALLED_BY_STEP_1 = ["get_my_cloud_autosave_state", "set_my_cloud_autosave", "cloud_tombstone", "cloud_list_install_rows"];

/**
 * Lines that name a step-3 function without calling it: [file, exact trimmed line text]. A repeated entry means the
 * same line appears that many times. Today: four comments in the desktop cloud-sync modules, the unused account-notice
 * configuration's two constants and its doc comment, and in 20261210100000 (which re-defines the claim) its header,
 * its body-hash pin list, the REVOKE/GRANT lines and its post-check catalog reads; the pre-check pins of 20261220100000
 * and 20261220110000 (body or presence checks, not calls).
 */
const ALLOWED_LINES: Array<[string, string]> = [
  ["electron/services/cloudSync/stateReader.ts", "/** `messages_all` on AND the erase job live (server `_cloud_scope_ready`). */"], // :50
  ["electron/services/cloudSync/scopeContract.ts", "// ---------------------------------------------------------------- per-row reasons (cloud_upsert_scope_messages :130-146, :195)"], // :16
  ["electron/services/cloudSync/scopeContract.ts", "// ---------------------------------------------------------------- time rules (_cloud_scope_future_skew :66-72, _cloud_scope_arm :75-87)"], // :56
  ["electron/services/cloudSync/scopeMessages.ts", "* Reads one `cloud_upsert_scope_messages` answer. Answers are keyed by (channel_kind, local_id) \u2014 a text and an"], // :553
  ["broker-portal/lib/aiApps/cloudNotices.ts", "export const ACCOUNT_CLAIM_FN = 'cloud_account_notice_claim';"], // :92
  ["broker-portal/lib/aiApps/cloudNotices.ts", "export const ACCOUNT_DONE_FN = 'cloud_account_notice_done';"], // :93
  ["broker-portal/lib/aiApps/cloudNotices.ts", "* One element of cloud_account_notice_claim's answer: migration 20261210100000:233-234 (KEYS:claim, unchanged from"], // :97
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "-- Replaced: ai_app_notice_claim, cloud_computer_move_notice_claim, cloud_account_notice_claim. Each: no age cut-off; no cap on claims; the next try is set"], // :8
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "('public.cloud_account_notice_claim(integer)', '33a50469afc6e47d787b85e172db87aa'),"], // :27
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "('public.cloud_account_notice_done(uuid,integer,text,text)', '926c4e6f0307e4d8e2f9f1dfee5b489e')"], // :30
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "REVOKE ALL ON FUNCTION public.cloud_account_notice_claim(integer) FROM PUBLIC, anon, authenticated, service_role;"], // :240
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "GRANT EXECUTE ON FUNCTION public.cloud_account_notice_claim(integer) TO service_role;"], // :241
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "('cloud_account_notice_claim body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.cloud_account_notice_claim(integer)')) IS NOT DISTINCT FROM '84f066c4b50182107da2be45fa052c02'),"], // :361
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "('cloud_account_notice_claim definer owner config', (SELECT p.prosecdef = true AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.cloud_account_notice_claim(integer)')) IS TRUE),"], // :362
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "('cloud_account_notice_claim execute public', has_function_privilege('public', pg_catalog.to_regprocedure('public.cloud_account_notice_claim(integer)'), 'EXECUTE') = false),"], // :363
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "('cloud_account_notice_claim execute anon', has_function_privilege('anon', pg_catalog.to_regprocedure('public.cloud_account_notice_claim(integer)'), 'EXECUTE') = false),"], // :364
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "('cloud_account_notice_claim execute authenticated', has_function_privilege('authenticated', pg_catalog.to_regprocedure('public.cloud_account_notice_claim(integer)'), 'EXECUTE') = false),"], // :365
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "('cloud_account_notice_claim execute service_role', has_function_privilege('service_role', pg_catalog.to_regprocedure('public.cloud_account_notice_claim(integer)'), 'EXECUTE') = true),"], // :366
  ["supabase/migrations/20261210100000_backlog_4268_notice_retry.sql", "('cloud_account_notice_done unchanged', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.cloud_account_notice_done(uuid,integer,text,text)')) IS NOT DISTINCT FROM '926c4e6f0307e4d8e2f9f1dfee5b489e')) c(k, ok)"], // :402
  // 4271 consent migration: precondition catalog reads (does 20261209110000's object exist), not calls.
  ["supabase/migrations/20261220100000_backlog_4271_message_consent.sql", "OR pg_catalog.to_regprocedure('public._cloud_scope_arm(text,integer,integer,timestamp with time zone,text,timestamp with time zone,timestamp with time zone)') IS NULL"], // :40
  ["supabase/migrations/20261220100000_backlog_4271_message_consent.sql", "OR pg_catalog.to_regprocedure('public._cloud_scope_ready()') IS NULL THEN"], // :41
  ["supabase/migrations/20261220110000_backlog_4271_upload_single_write.sql", "('public.cloud_upsert_scope_messages(uuid,uuid,jsonb)', 'eeb22d43966200e9f1ede4d5cf909f91')) x(fn, want)"], // :48
  // BACKLOG-4275 PR-2a: CALLS of read-only predicates only (READ_ONLY_PREDICATES). The attachments write gate reads the
  // erase job's live indicator; the re-created get_my_cloud_autosave_state keeps today's two calls (20261209100000 body).
  ["supabase/migrations/20261221110000_backlog_4275_file_writes.sql", "IF public._cloud_erase_job_live() IS NOT TRUE THEN                                                 /*FGATE:erase_live*/"], // :119
  ["supabase/migrations/20261221110000_backlog_4275_file_writes.sql", "'message_scope_available', public._cloud_scope_ready(),"], // :509
  ["supabase/migrations/20261221110000_backlog_4275_file_writes.sql", "'scope_notice_version', public._cloud_scope_notice_current(),"], // :510
  // BACKLOG-4275 PR-2b: the erase job's purge after a turn-off is replaced (its body, pre-check pins, REVOKE/GRANT and
  // post-check catalog reads name it; none calls it). Copied bodies CALL read-only predicates only: the erase job's
  // live indicator and the two turn-off threshold constants (READ_ONLY_PREDICATES).
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "f := (SELECT jsonb_build_object('md5', md5(p.prosrc), 'owner', pg_catalog.pg_get_userbyid(p.proowner), 'secdef', p.prosecdef, 'vol', p.provolatile::text, 'config', to_jsonb(p.proconfig), 'acl', to_jsonb(p.proacl::text[])) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.cloud_off_purge(uuid,boolean,integer)'));"], // :74
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "bad := bad || ('public.cloud_off_purge(uuid,boolean,integer) is ' || coalesce(f::text, 'missing') || ', expected body a2779a66749fe4f60398d5ac1a09d311, owner postgres');"], // :77
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "IF public._cloud_erase_job_live() IS NOT TRUE THEN                                                 /*FGATE:erase_live*/"], // :116
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())"], // :280
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "AND public._cloud_erase_job_live();                                                /*FILES:batched*/"], // :281
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "-- in batches (cloud_off_purge). Either way the readers stop at once (enabled = false)."], // :352
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())"], // :360
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "AND public._cloud_erase_job_live();                                               /*SET:batched*/"], // :361
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "DECLARE v_mode text; v_ended timestamptz; v_owner uuid; v_cap bigint := public._cloud_off_inline_max_bytes();"], // :411
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "RAISE EXCEPTION 'cloud_off_purge: no finished run of this mode' USING ERRCODE = '22023';"], // :421
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "REVOKE ALL ON FUNCTION public.cloud_off_purge(uuid, boolean, integer) FROM PUBLIC, anon, authenticated, service_role;"], // :487
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "GRANT EXECUTE ON FUNCTION public.cloud_off_purge(uuid, boolean, integer) TO service_role;"], // :488
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "('purge body, owner, mode, config, ACL as before', (SELECT f ->> 'md5' = 'f828b460421a4b723333076aeea2b345' AND (f - 'md5') = (pre -> 'purge') - 'md5' FROM (SELECT (SELECT jsonb_build_object('md5', md5(p.prosrc), 'owner', pg_catalog.pg_get_userbyid(p.proowner), 'secdef', p.prosecdef, 'vol', p.provolatile::text, 'config', to_jsonb(p.proconfig), 'acl', to_jsonb(p.proacl::text[])) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.cloud_off_purge(uuid,boolean,integer)')) AS f) x) IS TRUE),"], // :520
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "('public.cloud_off_purge(uuid,boolean,integer) execute public', has_function_privilege('public', pg_catalog.to_regprocedure('public.cloud_off_purge(uuid,boolean,integer)'), 'EXECUTE') = false),"], // :521
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "('public.cloud_off_purge(uuid,boolean,integer) execute anon', has_function_privilege('anon', pg_catalog.to_regprocedure('public.cloud_off_purge(uuid,boolean,integer)'), 'EXECUTE') = false),"], // :522
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "('public.cloud_off_purge(uuid,boolean,integer) execute authenticated', has_function_privilege('authenticated', pg_catalog.to_regprocedure('public.cloud_off_purge(uuid,boolean,integer)'), 'EXECUTE') = false),"], // :523
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "('public.cloud_off_purge(uuid,boolean,integer) execute service_role', has_function_privilege('service_role', pg_catalog.to_regprocedure('public.cloud_off_purge(uuid,boolean,integer)'), 'EXECUTE') = true),"], // :524
  ["supabase/migrations/20261221115000_backlog_4275_files_off.sql", "('public.cloud_off_purge(uuid,boolean,integer) execute mcp_reader', has_function_privilege('mcp_reader', pg_catalog.to_regprocedure('public.cloud_off_purge(uuid,boolean,integer)'), 'EXECUTE') = false),"], // :525
];

/**
 * Step-3 functions a later migration may CALL from a pinned line (see the header): pure read predicates, defined once
 * (20261209100000), each a single SQL expression with no write.
 *   _cloud_erase_job_live        STABLE: EXISTS over cloud_blob_erase_runs (a recent live run)
 *   _cloud_scope_ready           STABLE: the messages_all switch AND _cloud_erase_job_live()
 *   _cloud_scope_notice_current  IMMUTABLE: SELECT 1
 *   _cloud_off_inline_max_bytes  IMMUTABLE: SELECT 204864000::bigint (the turn-off's in-call byte threshold)
 *   _cloud_off_inline_max_rows   IMMUTABLE: SELECT 48685::bigint (the turn-off's in-call row threshold)
 * BACKLOG-4275 PR-2a's write gate reads the first (fail closed: no attachment bytes where removed bytes are not erased)
 * and its copy of get_my_cloud_autosave_state keeps today's calls of the other two. BACKLOG-4275 PR-2b's copies of the
 * turn-off and the purge keep today's calls of the two thresholds (not inlined: one definition of each threshold), and
 * turning attachments off measures against the same two.
 */
export const READ_ONLY_PREDICATES = [
  "_cloud_erase_job_live",
  "_cloud_off_inline_max_bytes",
  "_cloud_off_inline_max_rows",
  "_cloud_scope_notice_current",
  "_cloud_scope_ready",
];

/** Every line of a non-test file naming ACCOUNT_NOTICE_CONFIG, ACCOUNT_CLAIM_FN or ACCOUNT_DONE_FN: [file, text]. */
const ACCOUNT_CONFIG_LINES: Array<[string, string]> = [
  ["broker-portal/lib/aiApps/cloudNotices.ts", "* ACCOUNT_NOTICE_CONFIG (cloud_account_notices, migration 20261209100000) is data only: its claim, done and answer"], // :14
  ["broker-portal/lib/aiApps/cloudNotices.ts", "export const ACCOUNT_CLAIM_FN = 'cloud_account_notice_claim';"], // :92
  ["broker-portal/lib/aiApps/cloudNotices.ts", "export const ACCOUNT_DONE_FN = 'cloud_account_notice_done';"], // :93
  ["broker-portal/lib/aiApps/cloudNotices.ts", "export const ACCOUNT_NOTICE_CONFIG: NoticeConfig<ClaimedAccountNotice> = {"], // :138
  ["broker-portal/lib/aiApps/cloudNotices.ts", "claimFn: ACCOUNT_CLAIM_FN,"], // :143
  ["broker-portal/lib/aiApps/cloudNotices.ts", "doneFn: ACCOUNT_DONE_FN,"], // :144
];

const FUNCTION_DEF_RE = /CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+public\.([a-z_][a-z0-9_]*)\s*\(/gi;

export function definedFunctions(sql: string): string[] {
  return [...new Set([...sql.matchAll(FUNCTION_DEF_RE)].map((m) => m[1].toLowerCase()))].sort();
}

export interface Hit {
  file: string;
  line: number;
  name: string;
  text: string;
}

const isIdentByte = (b: number | undefined) =>
  b !== undefined && ((b >= 48 && b <= 57) || (b >= 65 && b <= 90) || (b >= 97 && b <= 122) || b === 95);

/** ASCII-lowercased copy, byte for byte (non-ASCII bytes and NUL untouched). */
function lowerBytes(buf: Buffer): Buffer {
  const out = Buffer.from(buf);
  for (let i = 0; i < out.length; i++) if (out[i] >= 65 && out[i] <= 90) out[i] += 32;
  return out;
}

/** Every whole-word, case-insensitive occurrence of each name in the bytes of one file, with its line's trimmed text. */
export function findNames(file: string, buf: Buffer, names: string[]): Hit[] {
  const low = lowerBytes(buf);
  const hits: Hit[] = [];
  for (const name of names) {
    const needle = Buffer.from(name.toLowerCase(), "latin1");
    for (let at = low.indexOf(needle); at !== -1; at = low.indexOf(needle, at + 1)) {
      if (isIdentByte(low[at - 1]) || isIdentByte(low[at + needle.length])) continue;
      const start = low.lastIndexOf(0x0a, at) + 1;
      let end = low.indexOf(0x0a, at);
      if (end === -1) end = low.length;
      let line = 1;
      for (let i = 0; i < start; i++) if (low[i] === 0x0a) line++;
      hits.push({ file, line, name, text: buf.subarray(start, end).toString("utf8").trim() });
    }
  }
  return hits;
}

const lineKey = (file: string, text: string) => `${file} | ${text}`;

/** The names a line CALLS: `<name>(` or `public.<name>(`, not inside a quoted catalog literal ('public.<name>(…)') and
 * not the function named by `FUNCTION public.<name>(` (a definition, GRANT or REVOKE). */
export function calledNames(text: string, names: string[]): string[] {
  return names.filter((n) => {
    for (const m of text.matchAll(new RegExp(`(^|[^\\w'".])(public\\.)?${n}\\s*\\(`, "gi"))) {
      if (/FUNCTION\s+$/i.test(text.slice(0, (m.index ?? 0) + m[1].length))) continue;
      return true;
    }
    return false;
  });
}

/** A migration line defining exactly one step-3 function, named once on the line, and nothing else. */
function isDefinitionLine(file: string, lineHits: Hit[]): boolean {
  if (!file.startsWith(`${MIGRATIONS}/`) || lineHits.length !== 1) return false;
  const h = lineHits[0];
  return new RegExp(`^CREATE\\s+(?:OR\\s+REPLACE\\s+)?FUNCTION\\s+public\\.${h.name}\\s*\\(`, "i").test(h.text);
}

/** Groups hits by line: the allowed lines seen (one key per line) and the offending ones. */
export function classify(hits: Hit[], allowed: Array<[string, string]> = ALLOWED_LINES): { allowedSeen: string[]; offending: string[] } {
  const allowedKeys = new Set(allowed.map(([f, t]) => lineKey(f, t)));
  const byLine = new Map<string, Hit[]>();
  for (const h of hits) {
    const k = `${h.file}:${h.line}`;
    byLine.set(k, [...(byLine.get(k) ?? []), h]);
  }
  const allowedSeen: string[] = [];
  const offending: string[] = [];
  for (const lineHits of byLine.values()) {
    const { file, line, text } = lineHits[0];
    const names = [...new Set(lineHits.map((h) => h.name))];
    const calls = calledNames(text, names);
    if (allowedKeys.has(lineKey(file, text)) && calls.length > 0 && names.some((n) => !READ_ONLY_PREDICATES.includes(n))) {
      offending.push(`${file}:${line} pinned, but calls ${calls.join(", ")} and names ${names.join(", ")}: only read-only predicates may be called: ${text.slice(0, 160)}`);
    } else if (allowedKeys.has(lineKey(file, text))) allowedSeen.push(lineKey(file, text));
    else if (!isDefinitionLine(file, lineHits)) {
      const names = [...new Set(lineHits.map((h) => h.name))].join(", ");
      offending.push(`${file}:${line} names ${names}: ${text.slice(0, 160)}`);
    }
  }
  return { allowedSeen: allowedSeen.sort(), offending: offending.sort() };
}

const isTestPath = (rel: string) =>
  /(^|\/)(__tests__|__mocks__|e2e)\//.test(rel) || /\.(test|spec)\.[a-z]+$/.test(rel) || rel.startsWith("supabase/tests/");
const SKIP_DIRS = new Set(["node_modules", ".next", "__tests__", "__mocks__", "e2e", "coverage", "dist"]);
const isStep3Migration = (rel: string) => STEP3_VERSIONS.some((v) => rel.startsWith(`${MIGRATIONS}/${v}_`));
const SCAN_ROOTS = ["src", "electron", "broker-portal", "admin-portal", "packages", "scripts", ".github", "supabase"];

function scannedFiles(): Array<{ file: string; buf: Buffer }> {
  const out: Array<{ file: string; buf: Buffer }> = [];
  const walk = (rel: string) => {
    for (const e of fs.readdirSync(path.join(ROOT, rel), { withFileTypes: true })) {
      const child = `${rel}/${e.name}`;
      if (e.isDirectory()) {
        if (SKIP_DIRS.has(e.name) || child === "supabase/tests") continue;
        walk(child);
      } else if (e.isFile() && !isTestPath(child) && !isStep3Migration(child)) {
        out.push({ file: child, buf: fs.readFileSync(path.join(ROOT, child)) });
      }
    }
  };
  for (const d of SCAN_ROOTS) walk(d);
  return out;
}

const migrationFiles = fs.readdirSync(path.join(ROOT, MIGRATIONS)).filter((f) => f.endsWith(".sql")).sort();
const step3Files = migrationFiles.filter((f) => STEP3_VERSIONS.some((v) => f.startsWith(`${v}_`)));
const earlierFiles = migrationFiles.filter((f) => f < `${STEP3_VERSIONS[0]}_`);
const read = (f: string) => fs.readFileSync(path.join(ROOT, MIGRATIONS, f), "utf8");

const STEP3_DEFINED = definedFunctions(step3Files.map(read).join("\n"));
const EARLIER_DEFINED = new Set(earlierFiles.flatMap((f) => definedFunctions(read(f))));
const REPLACED = STEP3_DEFINED.filter((n) => EARLIER_DEFINED.has(n));
const STEP3_NEW = STEP3_DEFINED.filter((n) => !EARLIER_DEFINED.has(n));

const FILES = scannedFiles();
const HITS = FILES.flatMap((f) => findNames(f.file, f.buf, STEP3_NEW));

describe("the step-3 function list (derived from the two migrations)", () => {
  it("finds both step-3 migrations and 19 function definitions in them", () => {
    expect(step3Files).toHaveLength(2);
    expect(STEP3_DEFINED).toHaveLength(19);
  });

  it("the functions they only replace are exactly ALREADY_DEFINED, and step 1 calls the four in cloudClient.ts", () => {
    expect(REPLACED).toEqual(ALREADY_DEFINED);
    const client = fs.readFileSync(path.join(ROOT, "electron/services/cloudSync/cloudClient.ts"), "utf8");
    for (const n of CALLED_BY_STEP_1) expect([n, new RegExp(`\\.(call|bare)\\("${n}"`).test(client)]).toEqual([n, true]);
  });

  it("14 functions are new in step 3", () => {
    expect(STEP3_NEW).toHaveLength(14);
    expect(STEP3_NEW).toEqual(expect.arrayContaining(["set_my_cloud_message_scope", "cloud_upsert_scope_messages", "cloud_scope_erase_owners"]));
  });
});

describe("the scanner", () => {
  it("reads every tree it should", () => {
    const count = (p: string) => FILES.filter((f) => f.file.startsWith(p)).length;
    expect(count("src/")).toBeGreaterThan(450);
    expect(count("electron/")).toBeGreaterThan(700);
    expect(count("broker-portal/")).toBeGreaterThan(400);
    expect(count("admin-portal/")).toBeGreaterThan(330);
    expect(count("packages/")).toBeGreaterThan(100);
    expect(count("scripts/")).toBeGreaterThan(110);
    expect(count(".github/")).toBeGreaterThan(12);
    expect(count("supabase/functions/")).toBeGreaterThan(24);
    expect(count(`${MIGRATIONS}/`)).toBeGreaterThan(250);
    expect(FILES.some((f) => isStep3Migration(f.file))).toBe(false);
    expect(FILES.some((f) => f.file.endsWith("step3RpcNoCaller-4274.test.ts"))).toBe(false);
  });

  it("positive control: a planted call in a buffer holding a NUL byte is found and named file:line", () => {
    const buf = Buffer.concat([
      Buffer.from("const a = 1;\n"),
      Buffer.from([0]),
      Buffer.from('\n  const r = await supabase.rpc("cloud_upsert_scope_messages", { p: 1 });\n'),
    ]);
    const { offending } = classify(findNames("electron/services/cloudSync/runner.ts", buf, STEP3_NEW));
    expect(offending).toEqual([
      'electron/services/cloudSync/runner.ts:3 names cloud_upsert_scope_messages: const r = await supabase.rpc("cloud_upsert_scope_messages", { p: 1 });',
    ]);
  });

  it("positive control: a planted cron schedule in a later migration is found; a definition line is not", () => {
    const sql = Buffer.from(
      "CREATE OR REPLACE FUNCTION public.cloud_scope_erase(p_run_id uuid) RETURNS jsonb\n" +
        "SELECT cron.schedule('scope-erase', '*/5 * * * *', $$SELECT public.CLOUD_SCOPE_ERASE_OWNERS(gen_random_uuid())$$);\n" +
        "CREATE OR REPLACE FUNCTION public.cloud_off_purge(p uuid) RETURNS void AS $$ SELECT public.cloud_scope_erase(p) $$;\n"
    );
    const hits = findNames(`${MIGRATIONS}/20270101000000_planted.sql`, sql, STEP3_NEW);
    expect(classify(hits).offending).toEqual([
      `${MIGRATIONS}/20270101000000_planted.sql:2 names cloud_scope_erase_owners: SELECT cron.schedule('scope-erase', '*/5 * * * *', $$SELECT public.CLOUD_SCOPE_ERASE_OWNERS(gen_random_uuid())$$);`,
      `${MIGRATIONS}/20270101000000_planted.sql:3 names cloud_off_purge, cloud_scope_erase: CREATE OR REPLACE FUNCTION public.cloud_off_purge(p uuid) RETURNS void AS $$ SELECT public.cloud_scope_erase(p) $$;`,
    ]);
    // whole word: cloud_scope_erase is a prefix of cloud_scope_erase_owners and is not reported inside it
    expect(hits.filter((h) => h.line < 3).map((h) => `${h.line} ${h.name}`).sort()).toEqual(["1 cloud_scope_erase", "2 cloud_scope_erase_owners"]);
  });

  it("positive control: a pinned line with a call appended no longer matches its pin", () => {
    const [file, text] = ALLOWED_LINES.find(([, t]) => t.startsWith("GRANT EXECUTE"))!;
    const buf = Buffer.from(`${text} SELECT public.cloud_account_notice_claim(10);\n`);
    expect(classify(findNames(file, buf, STEP3_NEW)).offending).toHaveLength(1);
    expect(classify(findNames(file, Buffer.from(`\n\n${text}\n`), STEP3_NEW)).offending).toEqual([]);
  });
});

describe("READ_ONLY_PREDICATES (step-3 functions a pinned line may call)", () => {
  it("are step-3 functions, each defined once, in a step-3 migration, as one STABLE or IMMUTABLE SQL expression with no write", () => {
    for (const n of READ_ONLY_PREDICATES) {
      expect([n, STEP3_NEW.includes(n)]).toEqual([n, true]);
      const defs = migrationFiles.flatMap((f) => [...read(f).matchAll(new RegExp(`CREATE OR REPLACE FUNCTION public\\.${n}\\(\\)[^$]*\\$f\\$([\\s\\S]*?)\\$f\\$`, "g"))].map((m) => ({ f, head: m[0].slice(0, m[0].indexOf("$f$")), body: m[1] })));
      expect([n, defs.length, defs[0]?.f]).toEqual([n, 1, step3Files[0]]);
      expect([n, /LANGUAGE sql (STABLE|IMMUTABLE) SECURITY INVOKER/.test(defs[0].head)]).toEqual([n, true]);
      const code = defs[0].body.replace(/--[^\n]*/g, "");
      expect([n, /\b(INSERT|UPDATE|DELETE|TRUNCATE|PERFORM|EXECUTE|COPY|NOTIFY|nextval|set_config)\b/i.test(code)]).toEqual([n, false]);
      const callsOut = [...code.matchAll(/public\.([a-z_][a-z0-9_]*)\s*\(/gi)].map((m) => m[1].toLowerCase());
      expect([n, callsOut.filter((c) => !READ_ONLY_PREDICATES.includes(c))]).toEqual([n, []]);
    }
  });

  it("positive control: a pinned line calling a step-3 function that is not a predicate goes red; a predicate call passes only when pinned", () => {
    const file = `${MIGRATIONS}/20270101000000_planted.sql`;
    const bad = "IF public.cloud_scope_erase_owners(gen_random_uuid()) IS NOT NULL THEN";
    const mixed = "IF public._cloud_erase_job_live() AND public.cloud_scope_erase_owners(NULL) IS NULL THEN";
    const ok = "IF public._cloud_erase_job_live() IS NOT TRUE THEN";
    const pins: Array<[string, string]> = [[file, bad], [file, mixed], [file, ok]];
    const run = (t: string, allowed: Array<[string, string]>) => classify(findNames(file, Buffer.from(`${t}\n`), STEP3_NEW), allowed);
    expect(run(bad, pins).offending).toHaveLength(1);
    expect(run(mixed, pins).offending).toHaveLength(1);
    expect(run(ok, pins)).toEqual({ allowedSeen: [lineKey(file, ok)], offending: [] });
    expect(run(ok, []).offending).toHaveLength(1);
    // a catalog read or a GRANT naming a non-predicate is not a call
    expect(calledNames("REVOKE ALL ON FUNCTION public.cloud_scope_erase_owners(uuid) FROM PUBLIC;", STEP3_NEW)).toEqual([]);
    expect(calledNames("OR pg_catalog.to_regprocedure('public._cloud_scope_ready()') IS NULL THEN", STEP3_NEW)).toEqual([]);
  });
});

describe("no shipped code, script, workflow or later migration names a step-3 function", () => {
  it("no call, schedule or other mention outside the pinned lines and definitions", () => {
    const { offending } = classify(HITS);
    if (offending.length > 0) {
      throw new Error(
        `step 3 is not released: this call must wait for the step-3 release or be gated.\n${offending.join("\n")}`
      );
    }
    expect(offending).toEqual([]);
  });

  it("the pinned lines seen are exactly ALLOWED_LINES (a stale or duplicated pin fails here)", () => {
    expect(classify(HITS).allowedSeen).toEqual(ALLOWED_LINES.map(([f, t]) => lineKey(f, t)).sort());
  });

  it("ACCOUNT_NOTICE_CONFIG and its two function-name constants have no user outside their definitions", () => {
    const ids = ["ACCOUNT_NOTICE_CONFIG", "ACCOUNT_CLAIM_FN", "ACCOUNT_DONE_FN"];
    const lines = new Map<string, string>();
    for (const h of FILES.flatMap((f) => findNames(f.file, f.buf, ids))) lines.set(`${h.file}:${h.line}`, lineKey(h.file, h.text));
    expect([...lines.values()].sort()).toEqual(ACCOUNT_CONFIG_LINES.map(([f, t]) => lineKey(f, t)).sort());
  });
});
