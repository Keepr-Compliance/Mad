/**
 * @jest-environment node
 */
/**
 * At-rest durability guard + sister reader guard (BACKLOG-3816 S0).
 *
 * WRITER GUARD. Every call in `electron/` to a file-writing API is counted, per
 * file, by walking the TypeScript AST (never shell grep: one raw NUL byte makes a
 * file invisible to grep — BACKLOG-2637). Each file that writes must appear in
 * WRITER_ALLOWLIST with its EXACT count and a reason. So:
 *
 *   - a new writer in an unlisted file             -> red ("not in the allowlist")
 *   - one more writer in a listed file             -> red ("count went up")
 *   - a writer removed or converted to atRest/*    -> red ("count went down") —
 *                                                     lower the entry, so the list
 *                                                     never carries a stale allowance
 *
 * `electron/services/atRest/**` is exempt: that is where encrypted writes live.
 * Converting a writer means routing it through `getAtRestFiles()` and lowering or
 * deleting its entry here.
 *
 * READER GUARD. Every file that names `storage_path` / `storagePath` and also calls
 * a raw read API (or builds a `file://` URL) is counted the same way against
 * READER_ALLOWLIST. Once attachments are encrypted (S1/S3), those raw reads hand
 * ciphertext to whoever consumes them; S2 converts them to openDecryptStream /
 * readAllDecrypted / decryptToFile and lowers the entries.
 *
 * ## What this does NOT see (measured limits, not assumptions)
 *
 *   - Low-level writes: `fs.write`, `fs.writeSync`, `fileHandle.write`, `writev`,
 *     `fs.open(..., "w")`. They are not in the API set. `handle.writeFile` IS seen.
 *   - Custom wrappers whose method name is not in the set (e.g. `fs.copyDir` in
 *     rcsExtensionDelivery) — only the wrapper's own body is counted.
 *   - Writers outside `electron/` and child processes (idevicebackup2, shell-outs).
 *   - Readers that receive a stored path under another name: the reader guard only
 *     sees files that name `storage_path`/`storagePath` themselves. It is a
 *     tripwire, not a proof of coverage; S2's own reader tests are the proof.
 *   - The renderer (`src/`) — file:// use there is S2's scope.
 */
import fs from "fs";
import path from "path";
import ts from "typescript";

const REPO = path.resolve(__dirname, "..", "..");
const SCAN_ROOT = path.join(REPO, "electron");
const EXEMPT_PREFIX = "electron/services/atRest/";

const WRITE_APIS = new Set([
  "writeFile",
  "writeFileSync",
  "appendFile",
  "appendFileSync",
  "copyFile",
  "copyFileSync",
  "createWriteStream",
  "cp",
  "cpSync",
  "rename",
  "renameSync",
]);

const READ_APIS = new Set([
  "readFile",
  "readFileSync",
  "createReadStream",
  "copyFile",
  "copyFileSync",
  "cp",
  "cpSync",
  "openPath",
  "pathToFileURL",
]);

type Entry = { count: number; reason: string };

const EXPORT = "user-initiated export to a destination the user chose; plaintext by intent";
const SEALED = "content is already sealed (SecretStore / AES-GCM) before it is written";
const META = "small cache/state file with no customer content";
const SQLCIPHER = "copies/moves the SQLCipher-encrypted database file (ciphertext)";

/**
 * Raw writers that are allowed today. Count = number of write calls in the file.
 * Measured at int-portal/release-2.40 @ 0d1dcf87c.
 */
const WRITER_ALLOWLIST: Record<string, Entry> = {
  // --- plaintext customer content, converted by later slices -------------------
  "electron/handlers/rcsImportHandlers.ts": { count: 4, reason: "S1 done (media + staging write via atRest sealBufferToFile): staging move = rename, cross-volume copyFile fallback, both of KEPRENC ciphertext; plus cp/rename of the bundled extension folder (no customer content)" },
  "electron/services/backupService.ts": { count: 1, reason: "S4/BACKLOG-3816 — fs.rename of an unencrypted iPhone backup folder aside (Backups/.keepr-replaced-*) until the encrypted chain verifies; moves, never writes content" },
  "electron/services/backupSizeRecord.ts": { count: 2, reason: "BACKLOG-3816 — backup-sizes.json: one byte total per phone, keyed by a SHA-256 of the UDID (no customer content); temp write + rename" },
  "electron/services/backupDecryptionService.ts": { count: 2, reason: "S4/BACKLOG-3817 — parse copies of an encrypted iPhone backup, only under userData/at-rest-tmp/ios-<runId>, removed after persistence and swept at launch" },
  "electron/services/logScrub.ts": { count: 5, reason: "BACKLOG-3819 — REDACTED-plaintext rewrite (tmp+rename) ONLY when the data key is unavailable this run or in a dev (unpackaged) build (founder decisions: redacted plaintext rather than a logging gap; dev logs plaintext, dc27e73c); the scrub marker (no content); a rename that sets an unreadable SEALED log aside; a rename that sets a SEALED live log aside in a dev build so plaintext is never appended behind its header. Sealed rewrites go through atRest/sealedLog" },
  "electron/services/sealedLogSink.ts": { count: 3, reason: "BACKLOG-3819 — REDACTED plaintext fallback main.unsealed.log (append + crop) while the data key is not open: buffer overflow > 1 MB, exit before the key, or secure storage unavailable; sealed and deleted by the at-rest logs job at the next key-open. Plus rotation rename of a SEALED log. Sealed records are written by atRest/sealedLog" },
  "electron/handlers/diagnosticLogHandlers.ts": { count: 1, reason: `${EXPORT} — "Save diagnostic log": decrypted, redacted desktop log to a user-chosen file (BACKLOG-3819)` },
  "electron/services/logService.ts": { count: 2, reason: "PENDING S5 — app log file (redaction + retention, BACKLOG-3819)" },
  // --- exports the user asked for -----------------------------------------------
  "electron/services/folderExport/folderExportService.ts": { count: 9, reason: `${EXPORT}; 2 calls are print-to-PDF temp HTML in os.tmpdir (S6 temp sweep); attachment copies are decryptToFile since S2` },
  "electron/services/enhancedExportService.ts": { count: 5, reason: EXPORT },
  "electron/services/pdfExportService.ts": { count: 2, reason: `${EXPORT}; 1 call is print-to-PDF temp HTML in os.tmpdir (S6 temp sweep)` },
  "electron/services/ccpaExportService.ts": { count: 1, reason: `${EXPORT} (CCPA data export)` },
  // --- database file management ---------------------------------------------------
  "electron/services/databaseService.ts": {
    count: 8,
    reason:
      `${SQLCIPHER} — 3 calls (restore from backup, pre-schema-migration backup, pre-junction-backfill snapshot). ` +
      "2 renames added by BACKLOG-3975: before a restore the current SQLCipher database (and its -wal/-shm) is renamed " +
      "aside to mad-pre-restore-<time>.db, and renamed back if the copy fails — same encrypted files, same folder. " +
      "The other 3 are the one-time " +
      "plaintext→SQLCipher migration (_migrateToEncryptedDatabase): one copies the PRE-ENCRYPTION PLAINTEXT " +
      "database to `.backup`, one moves the newly built SQLCipher file into place, one restores the plaintext " +
      "`.backup` if the migration fails. Allowed as a legacy path: it runs only on a database that is still " +
      "plaintext, and the plaintext `.backup` is deleted once the migration succeeds",
  },
  "electron/services/sqliteBackupService.ts": { count: 5, reason: `${SQLCIPHER}; BACKLOG-3298 adds 1 rename: the safety copy is renamed to mad-before-restore-<time>.db on success` },
  "electron/services/databaseEncryptionService.ts": { count: 3, reason: `${SEALED} (DB key store)` },
  // --- already sealed ---------------------------------------------------------------
  "electron/services/sessionService.ts": { count: 1, reason: `${SEALED} (session file via encryptSessionData, written to a tmp file — BACKLOG-3833)` },
  "electron/services/offlinePass/offlinePassStore.ts": { count: 1, reason: SEALED },
  "electron/services/supportAccess/supportCipher.ts": { count: 2, reason: `${SEALED} (wrapped support key, tmp+rename)` },
  "electron/services/supportAccess/supportLogStore.ts": { count: 3, reason: `${SEALED} (framed sealed records + rotation rename + zero-byte current.log create in ensureCurrentFile, no content written — BACKLOG-3191)` },
  "electron/services/supportAccess/supportReportQueue.ts": { count: 3, reason: `${SEALED} (sealed payload) + meta JSON with no content` },
  "electron/services/supportAccess/supportAccessService.ts": { count: 2, reason: `${META} (support consent state, tmp+rename)` },
  "electron/services/supportAccess/supabaseSupportTransport.ts": { count: 2, reason: `${META} (ticket id map, tmp+rename)` },
  // --- metadata caches --------------------------------------------------------------
  "electron/services/checklistTemplateService.ts": { count: 1, reason: `${META} (checklist template cache)` },
  "electron/services/featureGateService.ts": { count: 1, reason: `${META} (feature flag cache)` },
  "electron/services/licenseService.ts": { count: 1, reason: `${META} (license status cache)` },
  "electron/services/crashReportingPreference.ts": { count: 1, reason: `${META} (crash reporting on/off)` },
  "electron/services/diagnosticsSharingPreference.ts": { count: 1, reason: `${META} (diagnostics sharing on/off + random diagnostics device id, BACKLOG-4181)` },
  "electron/services/deviceProfile/deviceProfileService.ts": { count: 2, reason: `${META} (device-profile change fingerprint + devices row id, tmp+rename, BACKLOG-4185)` },
  "electron/services/backgroundSync/loginItem.ts": { count: 2, reason: `${META} (open-at-login owner record and the dev/local recording file: a version, a boolean, a time; tmp+rename, BACKLOG-4274)` },
  "electron/bootstrap/installLoginItem.ts": { count: 2, reason: `${META} (open-at-login question answered: yes/no and a time; tmp+rename, BACKLOG-4274)` },
  // --- not under userData -------------------------------------------------------------
  "electron/services/appCleanupService.ts": { count: 1, reason: "uninstall helper script in the temp dir; no customer content" },
  "electron/services/appleDriverService.ts": { count: 2, reason: "Apple driver installer copy/download in the temp dir; no customer content" },
  "electron/services/rcsExtensionDelivery.ts": { count: 3, reason: "installs the bundled Chrome extension folder; no customer content" },
};


/**
 * BACKLOG-4040 S3: files written by a LIBRARY, which the AST scan above cannot
 * see. Each states exactly what it is at rest. The runtime half of this guard is
 * `services/atRest/__tests__/sentryQueue-4040.test.ts` (every file under
 * userData/sentry is KEPRENC or one of the two redacted-plaintext files, and none
 * holds a marker); the static half below pins how installSentry.ts wires it.
 */
const THIRD_PARTY_WRITERS: Record<string, { status: "sealed" | "redacted-plaintext" | "plaintext-gated" | "deleted"; reason: string }> = {
  "userData/sentry/sealed-queue/*": { status: "sealed", reason: "@sentry/core offline queue through the public createStore option -> atRest/sentrySealedQueue.ts (KEPRENC); held in memory until the data key opens" },
  "userData/sentry/queue/*": { status: "deleted", reason: "the stock @sentry/electron offline store (plaintext bodies + queue-v2.json) written by 2.41/2.42; removed by installSentry.ts before Sentry.init" },
  "userData/sentry/scope_v3.json": { status: "redacted-plaintext", reason: "@sentry/electron minidump integration, hard-coded Store (no hook): user id only, main-process breadcrumbs scrubbed (sentryBreadcrumbScrub.ts)" },
  "userData/sentry/session.json": { status: "redacted-plaintext", reason: "@sentry/electron sessions, hard-coded Store (no hook): session id, status and the user id" },
  "userData/Crashpad/*.dmp": { status: "plaintext-gated", reason: "native crash memory dumps: cannot be sealed or redacted; produced only while Send crash reports is on" },
};

/** Raw readers in files that name storage_path/storagePath. Count = read calls + file:// literals. */
const READER_ALLOWLIST: Record<string, Entry> = {
  "electron/handlers/attachmentHandlers.ts": { count: 1, reason: "shell.openPath on the DECRYPTED per-run copy in userData/at-rest-open (S2 R3; removed on quit + next launch). get-data/get-buffer read through atRest/attachmentReader" },
  "electron/services/databaseService.ts": { count: 5, reason: "DB file backup/restore copies (:853/:1049/:1178/:1209) and schema.sql read (:1108); no attachment reads (checked in S2)" },
  "electron/services/supportAccess/supabaseSupportTransport.ts": { count: 1, reason: "reads its own ticket map, not an attachment" },
};

function listSources(dir: string, out: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "__tests__" || entry.name === "node_modules") continue;
      listSources(p, out);
    } else if (/\.tsx?$/.test(entry.name) && !/\.test\.tsx?$|\.d\.ts$/.test(entry.name)) {
      out.push(p);
    }
  }
  return out;
}

function calleeName(expr: ts.Expression): string | null {
  if (ts.isIdentifier(expr)) return expr.text;
  if (ts.isPropertyAccessExpression(expr)) return expr.name.text;
  if (ts.isElementAccessExpression(expr) && ts.isStringLiteralLike(expr.argumentExpression)) {
    return expr.argumentExpression.text;
  }
  return null;
}

function scanSource(text: string, fileName = "x.ts") {
  const sf = ts.createSourceFile(fileName, text, ts.ScriptTarget.Latest, true);
  let writes = 0;
  let reads = 0;
  let namesStoragePath = false;
  const visit = (node: ts.Node): void => {
    if (ts.isCallExpression(node)) {
      const name = calleeName(node.expression);
      if (name && WRITE_APIS.has(name)) writes++;
      if (name && READ_APIS.has(name)) reads++;
    }
    if (ts.isIdentifier(node) && (node.text === "storage_path" || node.text === "storagePath")) {
      namesStoragePath = true;
    }
    if (
      (ts.isStringLiteralLike(node) || ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)) &&
      node.text.includes("file://")
    ) {
      reads++;
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return { writes, reads, namesStoragePath };
}

function inventory() {
  const writers: Record<string, number> = {};
  const readers: Record<string, number> = {};
  const files = listSources(SCAN_ROOT);
  for (const abs of files) {
    const rel = path.relative(REPO, abs).split(path.sep).join("/");
    if (rel.startsWith(EXEMPT_PREFIX)) continue;
    // utf8 decode never drops a file; the TS scanner treats a NUL as a character.
    const { writes, reads, namesStoragePath } = scanSource(fs.readFileSync(abs, "utf8"), abs);
    if (writes > 0) writers[rel] = writes;
    if (namesStoragePath && reads > 0) readers[rel] = reads;
  }
  return { writers, readers, scanned: files.length };
}

function diff(found: Record<string, number>, allow: Record<string, Entry>): string[] {
  const problems: string[] = [];
  for (const [file, count] of Object.entries(found)) {
    const entry = allow[file];
    if (!entry) problems.push(`${file}: ${count} raw call(s), not in the allowlist`);
    else if (count > entry.count) problems.push(`${file}: count went up ${entry.count} -> ${count}`);
    else if (count < entry.count) problems.push(`${file}: count went down ${entry.count} -> ${count} — lower the entry`);
  }
  for (const file of Object.keys(allow)) {
    if (!(file in found)) problems.push(`${file}: allowlisted but has no raw calls now — delete the entry`);
  }
  return problems;
}

const inv = inventory();

describe("at-rest durability guard (BACKLOG-3816)", () => {
  it("scans the whole main-process tree", () => {
    expect(inv.scanned).toBeGreaterThan(300);
  });

  it("every allowlist entry carries a reason", () => {
    for (const [file, entry] of [...Object.entries(WRITER_ALLOWLIST), ...Object.entries(READER_ALLOWLIST)]) {
      expect({ file, ok: entry.reason.trim().length > 10 && entry.count > 0 }).toEqual({ file, ok: true });
    }
  });

  it("no raw file writer outside atRest/ beyond the allowlist", () => {
    expect(diff(inv.writers, WRITER_ALLOWLIST)).toEqual([]);
  });

  it("no raw reader of a stored attachment path beyond the allowlist", () => {
    expect(diff(inv.readers, READER_ALLOWLIST)).toEqual([]);
  });

  describe("third-party writers (BACKLOG-4040 S3)", () => {
    const INSTALL_SENTRY = path.join(REPO, "electron", "bootstrap", "installSentry.ts");
    const sf = ts.createSourceFile(INSTALL_SENTRY, fs.readFileSync(INSTALL_SENTRY, "utf8"), ts.ScriptTarget.Latest, true);

    function findCall(name: string): ts.CallExpression[] {
      const out: ts.CallExpression[] = [];
      const visit = (n: ts.Node): void => {
        if (ts.isCallExpression(n) && n.expression.getText(sf) === name) out.push(n);
        ts.forEachChild(n, visit);
      };
      visit(sf);
      return out;
    }

    it("every entry states its status and why", () => {
      for (const [file, e] of Object.entries(THIRD_PARTY_WRITERS)) {
        expect({ file, ok: e.reason.length > 20 }).toEqual({ file, ok: true });
      }
      expect(Object.keys(THIRD_PARTY_WRITERS).filter((k) => k.startsWith("userData/sentry/")).length).toBe(4);
    });

    it("installSentry.ts passes the sealed store as transportOptions.createStore", () => {
      const [init] = findCall("Sentry.init");
      expect(init).toBeDefined();
      const opts = init.arguments[0] as ts.ObjectLiteralExpression;
      const to = opts.properties.find((p) => p.name?.getText(sf) === "transportOptions") as ts.PropertyAssignment | undefined;
      expect(to).toBeDefined();
      const obj = to!.initializer as ts.ObjectLiteralExpression;
      const cs = obj.properties.find((p) => p.name?.getText(sf) === "createStore") as ts.PropertyAssignment | undefined;
      expect(cs?.initializer.getText(sf)).toBe("createSealedOfflineStore");
    });

    it("installSentry.ts deletes the old plaintext queue before Sentry.init, unconditionally", () => {
      const [removal] = findCall("removeLegacySentryQueue");
      const [init] = findCall("Sentry.init");
      expect(removal).toBeDefined();
      expect(removal.getStart(sf)).toBeLessThan(init.getStart(sf));
      // A top-level statement: not behind an if, a DSN check or the crash-reporting choice.
      expect(ts.isSourceFile(removal.parent.parent)).toBe(true);
    });

    it("scope_v3.json redaction: every setUser call in electron/ sends an id and nothing else", () => {
      const found: string[] = [];
      for (const abs of listSources(SCAN_ROOT)) {
        const src = ts.createSourceFile(abs, fs.readFileSync(abs, "utf8"), ts.ScriptTarget.Latest, true);
        const relPath = path.relative(REPO, abs).split(path.sep).join("/");
        const visit = (n: ts.Node): void => {
          if (ts.isCallExpression(n) && calleeName(n.expression) === "setUser" && n.arguments.length === 1) {
            const a = n.arguments[0];
            const literals: ts.ObjectLiteralExpression[] = [];
            const collect = (x: ts.Node): void => {
              if (ts.isObjectLiteralExpression(x)) literals.push(x);
              ts.forEachChild(x, collect);
            };
            collect(a);
            const keys = literals.map((l) => l.properties.map((p) => p.name?.getText(src) ?? "?").join(","));
            found.push(`${relPath}: ${keys.length ? keys.join("|") : a.getText(src)}`);
          }
          ts.forEachChild(n, visit);
        };
        visit(src);
      }
      // Object literals hold only `id`; pass-throughs are typed ReportedUser (id only).
      expect(found.sort()).toEqual([
        "electron/capabilities/electron/electronErrorReporter.ts: id",
        "electron/capabilities/errorReporterProvider.ts: user",
        "electron/handlers/sessionHandlers.ts: id",
        "electron/handlers/sessionHandlers.ts: null",
        "electron/handlers/sessionSignOut.ts: null",
        "electron/main.ts: id",
        "electron/services/databaseService.ts: id",
      ]);
    });
  });

  describe("the scanner can see what it claims to (positive controls)", () => {
    it.each([
      ["fs.writeFile(p, d)", 1],
      ["fs.promises\n  .copyFile(a, b)", 1],
      ['fs["appendFileSync"](p, d)', 1],
      ["await handle.writeFile(d)", 1],
      ["// fs.writeFile(p, d)\nconst s = 'fs.writeFile(p)';", 0],
      ["interface X { writeFile(p: string): void }", 0],
      ["const x = '\\u0000'; fs.createWriteStream(p)", 1],
    ])("%s -> %i write(s)", (src, n) => {
      expect(scanSource(src as string).writes).toBe(n);
    });

    it("a NUL byte in the source does not hide a writer", () => {
      expect(scanSource(`const a = "${String.fromCharCode(0)}";\nfs.writeFileSync(p, d);`).writes).toBe(1);
    });

    it("reader detection needs a storage_path name and counts file:// literals", () => {
      expect(scanSource("fs.readFileSync(att.storage_path)")).toMatchObject({ reads: 1, namesStoragePath: true });
      expect(scanSource("const u = `file://${storagePath}`")).toMatchObject({ reads: 1, namesStoragePath: true });
      expect(scanSource("fs.readFileSync(p)").namesStoragePath).toBe(false);
    });
  });
});
