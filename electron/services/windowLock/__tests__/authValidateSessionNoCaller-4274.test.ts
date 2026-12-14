/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2b fix-up): nothing calls `auth:validate-session`.
 *
 * The handler (`sessionHandlers.ts` `handleValidateSession`) does not know
 * about the background hold, and it records activity. Called against a
 * restored hold session before its first hold check, it would make the session
 * look freshly used and defeat the start rule. Today the channel has a preload
 * bridge method (`validateSession`) and a thin renderer wrapper
 * (`authService.validateSession`), and no caller of either.
 *
 * V1 the channel name appears in main-process code only in its registration, the
 *    preload bridge and the lock registry (no `ipcRenderer.invoke` / `webContents.send` elsewhere).
 * V2 in the renderer, `validateSession` appears only in `authService.ts`: its
 *    definition and the one bridge call inside it.
 * V3 the scanner sees a caller when one is added (a synthetic file set).
 *
 * Source text, not behaviour: a caller added later fails here and has to make
 * the handler hold-aware first.
 */
import fs from "fs";
import path from "path";

const root = path.join(__dirname, "..", "..", "..", "..");

interface SourceFile {
  rel: string;
  text: string;
}

function walk(dir: string, out: SourceFile[]): void {
  for (const entry of fs.readdirSync(path.join(root, dir), { withFileTypes: true })) {
    const rel = `${dir}/${entry.name}`;
    if (entry.isDirectory()) {
      if (entry.name === "__tests__" || entry.name === "node_modules") continue;
      walk(rel, out);
    } else if (/\.(ts|tsx|js|jsx|json)$/.test(entry.name) && !/\.(test|spec)\./.test(entry.name)) {
      out.push({ rel, text: fs.readFileSync(path.join(root, rel), "utf8") });
    }
  }
}
const files = (dir: string): SourceFile[] => {
  const out: SourceFile[] = [];
  walk(dir, out);
  return out;
};

const CHANNEL = "auth:validate-session";
const MAIN_ALLOWED = ["electron/handlers/sessionHandlers.ts", "electron/preload/authBridge.ts", "electron/services/windowLock/ipcLockRegistry.json"];
// Comments may name the channel; only a quoted string literal counts as use.
const channelLiteral = /["']auth:validate-session["']/;
const RENDERER_ALLOWED = { "src/services/authService.ts": 2 } as Record<string, number>;

/** Main-process files that use the channel name as a string, outside the allowed ones. */
function mainChannelUsers(set: SourceFile[]): string[] {
  return set.filter((f) => channelLiteral.test(f.text) && !MAIN_ALLOWED.includes(f.rel)).map((f) => f.rel);
}
/** Renderer files whose count of the identifier `validateSession` differs from the allowance (0 when not listed). */
function rendererUsers(set: SourceFile[]): Array<{ rel: string; count: number }> {
  const out: Array<{ rel: string; count: number }> = [];
  for (const f of set) {
    const count = (f.text.match(/\bvalidateSession\b/g) ?? []).length + (f.text.match(/validate-session/g) ?? []).length;
    if (count !== (RENDERER_ALLOWED[f.rel] ?? 0)) out.push({ rel: f.rel, count });
  }
  return out;
}

it("V1 main-process code names the channel only in its registration, the bridge and the lock registry", () => {
  const set = files("electron");
  // The scan reads the places that must be there (a vacuous scan would read none).
  for (const rel of MAIN_ALLOWED) expect(set.find((f) => f.rel === rel)?.text).toContain(CHANNEL);
  expect(mainChannelUsers(set)).toEqual([]);
});

it("V2 in src, `validateSession` appears only in authService.ts (its definition and the one bridge call)", () => {
  const set = files("src");
  const service = set.find((f) => f.rel === "src/services/authService.ts");
  expect(service?.text).toMatch(/async validateSession\(/);
  expect(service?.text).toContain("window.api.auth.validateSession(");
  expect(rendererUsers(set)).toEqual([]);
});

it("V3 the scan reports a caller that is added", () => {
  const base = files("src");
  const withCaller = [...base, { rel: "src/appCore/x.ts", text: 'void window.api.auth.validateSession("t");' }];
  expect(rendererUsers(withCaller)).toEqual([{ rel: "src/appCore/x.ts", count: 1 }]);
  const viaService = [...base, { rel: "src/appCore/y.ts", text: "const r = await authService.validateSession(token);" }];
  expect(rendererUsers(viaService)).toEqual([{ rel: "src/appCore/y.ts", count: 1 }]);
  const direct = [...files("electron"), { rel: "electron/main.ts.x", text: 'ipcRenderer.invoke("auth:validate-session")' }];
  expect(mainChannelUsers(direct)).toEqual(["electron/main.ts.x"]);
  const sdk = [...base, { rel: "src/appCore/z.ts", text: "fetch('validate-session')" }];
  expect(rendererUsers(sdk)).toEqual([{ rel: "src/appCore/z.ts", count: 1 }]);
});
