/**
 * @jest-environment node
 *
 * BACKLOG-4274: release gate for desktop wording the owner has not written yet.
 *
 * The desktop's user-visible placeholders have the form `[<ID> <note>]` (for example `"[P5a-T1 tooltip]"`,
 * `"[LOCK-S1 lock screen heading]"`, `"[P3-S2 busy-email]"`), in a string, a template literal or JSX text. This suite:
 *   1. scans every non-test file the desktop app ships from (electron/, src/, packages/ui, packages/design-system,
 *      packages/shared and the root index.html) for them (the inventory);
 *   2. ALWAYS asserts the inventory equals KNOWN_PLACEHOLDERS below, so a new placeholder cannot be added unnoticed,
 *      and a placeholder replaced by approved wording must remove its entry here on purpose (and the menu-bar /
 *      lock-screen cross-check below must then be narrowed to the keys still holding a placeholder, not deleted);
 *   3. THE GATE: on a pull request into develop or main, fails while any placeholder remains, naming the ids.
 *      The base is read exactly as broker-portal/__tests__/mcp/pending-wording-4272.test.ts reads it:
 *      GITHUB_EVENT_NAME === "pull_request" and GITHUB_BASE_REF is "develop" or "main". GitHub Actions sets both in
 *      every step of every job (ci.yml passes no env: for them in the portal job either), so the desktop jest shards
 *      see them too. Pull requests into an integration branch, pushes and local runs stay green.
 *
 * The scan reads each file as bytes (latin1, one character per byte) so a stray NUL byte cannot make a file read as
 * binary and be skipped silently (the repo once had such a source file; grep skipped it).
 *
 * Shape rules:
 *   - the id starts with an uppercase letter and has at least one "-" part; the "[" follows the start of a line,
 *     whitespace, a quote, a backtick, ">", "{" or "}";
 *   - with text after the id (a space, then the note), any such id counts; log tags such as "[DIAG-1270] x",
 *     "[PRE-AUTH]" or "[PRECACHE-TIMING]" have "]" right after the id and do not;
 *   - with NO text after the id ("[P5a-Q9]"), only ids whose prefix (the part before the first "-") is a prefix of a
 *     KNOWN_PLACEHOLDERS id count: a bare bracketed id cannot be told apart from a log tag by its shape alone.
 *   - comments are blanked first (JS/TS: // and block comments, including {/* … *\/} in JSX; HTML: <!-- -->;
 *     CSS: block comments), so a placeholder named in a comment does not count, while a placeholder on a code line that
 *     merely contains "*" or "//" inside a string still does.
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

const ID = "[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+";
const BEFORE = "(?:^|[\"'`>\\s{}])";
const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
/** The prefixes (before the first "-") of the known ids, derived from KNOWN_PLACEHOLDERS: the no-text form's families. */
export const KNOWN_PREFIXES = [...new Set(KNOWN_PLACEHOLDERS.map((k) => k.split(" ")[1].split("-")[0]))].sort();

export function placeholderRe(prefixes: string[]): RegExp {
  const withText = `\\[(${ID}) [^\\]\\r\\n]*\\]`;
  const noText = prefixes.length > 0 ? `|\\[((?:${prefixes.map(escapeRe).join("|")})-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\\]` : "";
  return new RegExp(`${BEFORE}(?:${withText}${noText})`, "gm");
}

const blank = (s: string) => s.replace(/[^\n]/g, " ");

/**
 * JS/TS: replaces the text of // and block comments with spaces (newlines kept, so line numbers hold). Strings and
 * template literals are skipped over so a "//" or "/*" inside them is not taken for a comment. Not a parser: a regex
 * literal holding "//" or a quote can mis-track a line, which can only add a false red, except a regex literal holding
 * "/*", which would blank up to the next "*\/" (none in the scanned trees today: the inventory below would change).
 */
export function blankJsComments(text: string): string {
  let out = "";
  let i = 0;
  let quote: string | null = null;
  while (i < text.length) {
    const c = text[i];
    const n = text[i + 1];
    if (quote) {
      if (c === "\\") {
        out += text.slice(i, i + 2);
        i += 2;
        continue;
      }
      if (c === quote || (c === "\n" && quote !== "`")) quote = null;
      out += c;
      i++;
    } else if (c === "/" && n === "/") {
      let end = text.indexOf("\n", i);
      if (end === -1) end = text.length;
      out += blank(text.slice(i, end));
      i = end;
    } else if (c === "/" && n === "*") {
      let end = text.indexOf("*/", i + 2);
      end = end === -1 ? text.length : end + 2;
      out += blank(text.slice(i, end));
      i = end;
    } else {
      if (c === '"' || c === "'" || c === "`") quote = c;
      out += c;
      i++;
    }
  }
  return out;
}

function withoutComments(file: string, text: string): string {
  if (/\.(ts|tsx|js|jsx|mjs|cjs)$/.test(file)) return blankJsComments(text);
  if (/\.html?$/.test(file)) return text.replace(/<!--[\s\S]*?-->/g, blank);
  if (/\.(css|scss)$/.test(file)) return text.replace(/\/\*[\s\S]*?\*\//g, blank);
  return text;
}

export function placeholdersIn(file: string, buf: Buffer, prefixes: string[] = KNOWN_PREFIXES): Placeholder[] {
  const text = withoutComments(file, buf.toString("latin1"));
  const out: Placeholder[] = [];
  for (const m of text.matchAll(placeholderRe(prefixes))) {
    const at = m.index + m[0].indexOf("[");
    out.push({ file, line: text.slice(0, at).split("\n").length, id: m[1] ?? m[2] });
  }
  return out;
}

const isTestPath = (rel: string) =>
  /(^|\/)(__tests__|__mocks__)\//.test(rel) || /\.(test|spec|stories)\.[a-z]+$/.test(rel);
const SKIP_DIRS = new Set(["node_modules", "__tests__", "__mocks__", "dist", "coverage"]);

/** What the desktop app ships from. packages/ui and packages/design-system are bundled into the renderer (vite.config.js
 * aliases @keepr/ui and @keepr/design-system); src/ imports @keepr/shared type-only today, scanned so a value import is
 * covered when it comes. */
export const DESKTOP_ROOTS = ["electron", "src", "packages/ui", "packages/design-system", "packages/shared", "index.html"];

function desktopFiles(): Array<{ file: string; buf: Buffer }> {
  const out: Array<{ file: string; buf: Buffer }> = [];
  const walk = (rel: string) => {
    if (fs.statSync(path.join(ROOT, rel)).isFile()) {
      out.push({ file: rel, buf: fs.readFileSync(path.join(ROOT, rel)) });
      return;
    }
    for (const e of fs.readdirSync(path.join(ROOT, rel), { withFileTypes: true })) {
      const child = `${rel}/${e.name}`;
      if (e.isDirectory()) {
        if (SKIP_DIRS.has(e.name)) continue;
        walk(child);
      } else if (e.isFile() && !isTestPath(child)) {
        out.push({ file: child, buf: fs.readFileSync(path.join(ROOT, child)) });
      }
    }
  };
  for (const r of DESKTOP_ROOTS) walk(r);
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
  it("reads every root the desktop app ships from", () => {
    const count = (p: string) => FILES.filter((f) => f.file === p || f.file.startsWith(`${p}/`)).length;
    expect(count("electron")).toBeGreaterThan(700);
    expect(count("src")).toBeGreaterThan(450);
    expect(count("packages/ui")).toBeGreaterThan(60);
    expect(count("packages/design-system")).toBeGreaterThan(15);
    expect(count("packages/shared")).toBeGreaterThan(5);
    expect(count("index.html")).toBe(1);
  });

  it("the no-text families are derived from the known list", () => {
    expect(KNOWN_PREFIXES).toEqual(["LOCK", "P3", "P5a"]);
  });

  it("positive control: finds a placeholder in a buffer holding a NUL byte, and ignores log tags and comments", () => {
    const buf = Buffer.concat([
      Buffer.from("const a = 1;\n"),
      Buffer.from([0]),
      Buffer.from('\nexport const X = "[ZZ-9 a planted placeholder]";\n'),
      Buffer.from('log.warn("[DIAG-1270] x"); log.info(`[PRE-AUTH] y`); log.info("[DIAG-9999]");\n// see [LOCK-S5 …] later\n'),
      Buffer.from("const jsx = <p>[ZZ-10 planted jsx text]</p>;\n"),
    ]);
    expect(placeholdersIn("electron/planted.ts", buf)).toEqual([
      { file: "electron/planted.ts", line: 3, id: "ZZ-9" },
      { file: "electron/planted.ts", line: 6, id: "ZZ-10" },
    ]);
  });

  it.each([
    ["JSX text on its own line", "const a = (\n  <p>\n    [P9-J2 planted on its own line]\n  </p>\n);\n", 3, "P9-J2"],
    ["JSX text after other text", "const a = <p>Status: [P9-J3 planted after text]</p>;\n", 1, "P9-J3"],
    ["JSX text after an apostrophe", "const a = <p>Don't [P9-J4 planted after an apostrophe]</p>;\n", 1, "P9-J4"],
    ["a template literal with text before it", "const s = `${n} [P9-T1 planted mid template]`;\n", 1, "P9-T1"],
    ["a template literal starting with it", "const s = `[P9-T2 planted ${n} start]`;\n", 1, "P9-T2"],
    ["a JSX expression", "const a = <p>{n}[P9-J5 planted after an expression]</p>;\n", 1, "P9-J5"],
    ["a line that also holds * and //", 'const n = 2 * 3; const u = "https://x"; const s = "[P9-S1 after a star]";\n', 1, "P9-S1"],
    ["a known family with no text", 'const s = "[P5a-Q9]";\n', 1, "P5a-Q9"],
  ])("positive control: %s is found", (_l, src, line, id) => {
    expect(placeholdersIn("src/planted.tsx", Buffer.from(`const z = 0;\n${src}`))).toEqual([{ file: "src/planted.tsx", line: line + 1, id }]);
  });

  it.each([
    ["a // comment line", "// see [LOCK-S5 the later notice]\n"],
    ["a trailing // comment after code", "foo(); // see [LOCK-S5 the later notice]\n"],
    ["a JSX comment", "const a = <p>{/* [LOCK-S5 the later notice] */}ok</p>;\n"],
    ["a block comment", "/**\n * Not here: [LOCK-S5 …] (later)\n */\n"],
    ["a new log tag", 'log.info("[DIAG-9999]"); log.info("[BACKLOG-2791] x");\n'],
    ["an unknown family with no text", 'const s = "[ZZ-1]";\n'],
    ["a lowercase tag", 'log.info(" [default-path fallback]");\n'],
  ])("negative control: %s is not a placeholder", (_l, src) => {
    expect(placeholdersIn("src/planted.tsx", Buffer.from(src))).toEqual([]);
  });

  it("HTML comments do not count; HTML text does", () => {
    const html = Buffer.from("<!-- [LOCK-S5 later] -->\n<title>[P9-H1 planted title]</title>\n");
    expect(placeholdersIn("index.html", html)).toEqual([{ file: "index.html", line: 2, id: "P9-H1" }]);
  });

  it("every menu-bar and lock-screen text is a placeholder the scan sees", () => {
    const seen = new Set(inventory(FOUND));
    const check = (file: string, texts: Record<string, string>) => {
      for (const [key, text] of Object.entries(texts)) {
        const m = /^\[([A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+) /.exec(text);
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
