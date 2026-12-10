/**
 * @jest-environment node
 *
 * BACKLOG-4274: release gate for desktop wording the owner has not written yet.
 *
 * The desktop's user-visible placeholders are quoted string literals of the form `"[<ID> <note>]"` (for example
 * `"[P5a-T1 tooltip]"`, `"[LOCK-S1 lock screen heading]"`, `"[P3-S2 busy-email]"`). This suite:
 *   1. scans every non-test file under electron/ and src/ for such literals (the inventory);
 *   2. ALWAYS asserts the inventory equals KNOWN_PLACEHOLDERS below, so a new placeholder cannot be added unnoticed,
 *      and a placeholder replaced by approved wording must remove its entry here on purpose;
 *   3. THE GATE: on a pull request into develop or main, fails while any placeholder remains, naming the ids.
 *      The base is read exactly as broker-portal/__tests__/mcp/pending-wording-4272.test.ts reads it:
 *      GITHUB_EVENT_NAME === "pull_request" and GITHUB_BASE_REF is "develop" or "main". GitHub Actions sets both in
 *      every step of every job (ci.yml passes no env: for them in the portal job either), so the desktop jest shards
 *      see them too. Pull requests into an integration branch, pushes and local runs stay green.
 *
 * The scan reads each file as bytes (latin1, one character per byte) so a stray NUL byte cannot make a file read as
 * binary and be skipped silently (the repo once had such a source file; grep skipped it).
 *
 * A placeholder literal needs a space after the id, which is what separates it from log tags such as "[DIAG-1270]",
 * "[PRE-AUTH]" or "[PRECACHE-TIMING]" (the id is followed directly by "]" there).
 */
import fs from "node:fs";
import path from "node:path";
import { MENU_BAR_TEXT } from "../bootstrap/menuBarText";
import { LOCK_SCREEN_TEXT } from "../../src/components/lockScreen/lockScreenText";

const ROOT = path.resolve(__dirname, "../..");

/** The placeholders that exist today, as "<file> <id>". Remove an entry when its approved wording replaces it. */
const KNOWN_PLACEHOLDERS = [
  // menu-bar icon and the open-at-login question (BACKLOG-4274 P5a, L3): 17
  "electron/bootstrap/menuBarText.ts LOCK-S6",
  "electron/bootstrap/menuBarText.ts P5a-A1",
  "electron/bootstrap/menuBarText.ts P5a-A2",
  "electron/bootstrap/menuBarText.ts P5a-A3",
  "electron/bootstrap/menuBarText.ts P5a-A4",
  "electron/bootstrap/menuBarText.ts P5a-A5",
  "electron/bootstrap/menuBarText.ts P5a-Q1",
  "electron/bootstrap/menuBarText.ts P5a-Q2",
  "electron/bootstrap/menuBarText.ts P5a-Q3",
  "electron/bootstrap/menuBarText.ts P5a-Q4",
  "electron/bootstrap/menuBarText.ts P5a-S1",
  "electron/bootstrap/menuBarText.ts P5a-S2",
  "electron/bootstrap/menuBarText.ts P5a-S3",
  "electron/bootstrap/menuBarText.ts P5a-S4",
  "electron/bootstrap/menuBarText.ts P5a-S5",
  "electron/bootstrap/menuBarText.ts P5a-S6",
  "electron/bootstrap/menuBarText.ts P5a-T1",
  // errors shown after a click that waited for the background check (BACKLOG-4274 P3): 4
  "electron/handlers/emailSyncHandlers.ts P3-S2",
  "electron/handlers/messageImportHandlers.ts P3-S1",
  "electron/handlers/transactionCrudHandlers.ts P3-S3",
  "electron/handlers/transactionCrudHandlers.ts P3-S5",
  // lock screen (BACKLOG-4274 L3, L3b): 7
  "src/components/lockScreen/lockScreenText.ts LOCK-S1",
  "src/components/lockScreen/lockScreenText.ts LOCK-S2",
  "src/components/lockScreen/lockScreenText.ts LOCK-S3",
  "src/components/lockScreen/lockScreenText.ts LOCK-S4",
  "src/components/lockScreen/lockScreenText.ts LOCK-S7",
  "src/components/lockScreen/lockScreenText.ts LOCK-S8",
  "src/components/lockScreen/lockScreenText.ts LOCK-S9",
];

export interface Placeholder {
  file: string;
  line: number;
  id: string;
}

/** A quoted (or JSX text) literal starting "[<ID> " and closed by "]" on the same line. */
const PLACEHOLDER_RE = /["'`>]\[([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+) [^\]\r\n]*\]/g;

export function placeholdersIn(file: string, buf: Buffer): Placeholder[] {
  const text = buf.toString("latin1");
  const out: Placeholder[] = [];
  for (const m of text.matchAll(PLACEHOLDER_RE)) {
    const line = text.slice(0, m.index).split("\n").length;
    out.push({ file, line, id: m[1] });
  }
  return out;
}

const isTestPath = (rel: string) => /(^|\/)(__tests__|__mocks__)\//.test(rel) || /\.(test|spec)\.[a-z]+$/.test(rel);

function desktopFiles(): Array<{ file: string; buf: Buffer }> {
  const out: Array<{ file: string; buf: Buffer }> = [];
  const walk = (rel: string) => {
    for (const e of fs.readdirSync(path.join(ROOT, rel), { withFileTypes: true })) {
      const child = `${rel}/${e.name}`;
      if (e.isDirectory()) {
        if (e.name === "node_modules" || e.name === "__tests__" || e.name === "__mocks__") continue;
        walk(child);
      } else if (e.isFile() && !isTestPath(child)) {
        out.push({ file: child, buf: fs.readFileSync(path.join(ROOT, child)) });
      }
    }
  };
  walk("electron");
  walk("src");
  return out;
}

/** The gate. Placeholders that block this run: only on a pull request into develop or main. */
export function blockingPlaceholders(env: Record<string, string | undefined>, found: Placeholder[]): string[] {
  const release = env.GITHUB_EVENT_NAME === "pull_request" && (env.GITHUB_BASE_REF === "develop" || env.GITHUB_BASE_REF === "main");
  if (!release) return [];
  return found.map((p) => `${p.id} (${p.file}:${p.line})`);
}

const FILES = desktopFiles();
const FOUND = FILES.flatMap((f) => placeholdersIn(f.file, f.buf));
const inventory = (found: Placeholder[]) => found.map((p) => `${p.file} ${p.id}`).sort();

describe("the desktop placeholder scan", () => {
  it("reads the desktop source tree", () => {
    expect(FILES.filter((f) => f.file.startsWith("electron/")).length).toBeGreaterThan(700);
    expect(FILES.filter((f) => f.file.startsWith("src/")).length).toBeGreaterThan(450);
  });

  it("positive control: finds a placeholder in a buffer holding a NUL byte, and ignores log tags and comments", () => {
    const buf = Buffer.concat([
      Buffer.from("const a = 1;\n"),
      Buffer.from([0]),
      Buffer.from('\nexport const X = "[ZZ-9 a planted placeholder]";\n'),
      Buffer.from('log.warn("[DIAG-1270] x"); log.info(`[PRE-AUTH] y`);\n// see [LOCK-S5 …] later\n'),
      Buffer.from("const jsx = <p>[ZZ-10 planted jsx text]</p>;\n"),
    ]);
    expect(placeholdersIn("electron/planted.ts", buf)).toEqual([
      { file: "electron/planted.ts", line: 3, id: "ZZ-9" },
      { file: "electron/planted.ts", line: 6, id: "ZZ-10" },
    ]);
  });

  it("every menu-bar and lock-screen text is a placeholder the scan sees", () => {
    const seen = new Set(inventory(FOUND));
    const check = (file: string, texts: Record<string, string>) => {
      for (const [key, text] of Object.entries(texts)) {
        const m = /^\[([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+) /.exec(text);
        expect([key, m?.[1] ?? null]).toEqual([key, expect.any(String)]);
        expect([key, seen.has(`${file} ${m?.[1]}`)]).toEqual([key, true]);
      }
    };
    check("electron/bootstrap/menuBarText.ts", MENU_BAR_TEXT);
    check("src/components/lockScreen/lockScreenText.ts", LOCK_SCREEN_TEXT);
  });

  it("the inventory is exactly the known list (28: 17 menu bar, 4 P3 errors, 7 lock screen)", () => {
    expect(KNOWN_PLACEHOLDERS).toHaveLength(28);
    expect(inventory(FOUND)).toEqual([...KNOWN_PLACEHOLDERS].sort());
  });
});

describe("the release gate (GITHUB_EVENT_NAME, GITHUB_BASE_REF)", () => {
  const one: Placeholder[] = [{ file: "electron/x.ts", line: 3, id: "ZZ-9" }];

  it.each([
    ["pull request into develop", { GITHUB_EVENT_NAME: "pull_request", GITHUB_BASE_REF: "develop" }, ["ZZ-9 (electron/x.ts:3)"]],
    ["pull request into main", { GITHUB_EVENT_NAME: "pull_request", GITHUB_BASE_REF: "main" }, ["ZZ-9 (electron/x.ts:3)"]],
    ["pull request into an integration branch", { GITHUB_EVENT_NAME: "pull_request", GITHUB_BASE_REF: "int-portal/cloud-messages-1" }, []],
    ["pull request into an int/ branch", { GITHUB_EVENT_NAME: "pull_request", GITHUB_BASE_REF: "int/release-2.49" }, []],
    ["push to develop (no base)", { GITHUB_EVENT_NAME: "push", GITHUB_BASE_REF: "" }, []],
    ["push with a base set", { GITHUB_EVENT_NAME: "push", GITHUB_BASE_REF: "develop" }, []],
    ["a local run (neither set)", {}, []],
  ])("%s", (_l, env, expected) => {
    expect(blockingPlaceholders(env, one)).toEqual(expected);
    expect(blockingPlaceholders(env, [])).toEqual([]);
  });

  it("this run: no desktop placeholder on a pull request into develop or main", () => {
    const blocking = blockingPlaceholders(process.env, FOUND);
    if (blocking.length > 0) {
      throw new Error(
        `Desktop wording not approved by the owner yet: ${blocking.length} placeholder(s) remain: ${blocking.join("; ")}. ` +
          "Each must be replaced by the owner's approved wording (and its KNOWN_PLACEHOLDERS entry removed) before merging into develop or main."
      );
    }
    expect(blocking).toEqual([]);
  });
});
