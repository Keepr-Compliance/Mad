/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L3): where the sign-in path calls the lock checks.
 *
 * main.ts has no unit harness (it is only ever mocked; see
 * signInSessionWrite-source-3555, deepLinkProvisioning-source-3322), so the
 * positions of the checks in `handleDeepLinkCallback` are pinned from source.
 * What each check DOES is driven in `unlockSignIn-4274.test.ts`; check 4 runs
 * for real in `systemHandlers.lockedPendingUser-4274.test.ts`.
 *
 * Pinned here:
 *   L   the legacy (token-in-URL) branch refuses while locked, before it reads a token;
 *   C1  the account check runs before noteSignIn() and setSession();
 *   C2  the first statement of the database-open branch is the account check,
 *       before provisioning and saveSignInSession;
 *   C3  the database-closed branch checks (databaseOpen: false) before setPendingDeepLinkUser;
 *   F   a sign-in while locked ends at finishLockedSignIn, before the success push;
 *   K   the save passes keepPreviousFileOnFailure from the lock state;
 *   P   auth:open-in-browser adds purpose=unlock from the main-side lock state only;
 *   W   clearWindowLock is the only lock write outside lockState.ts and tests,
 *       and only unlockSignIn.ts calls it.
 * Each check's refusal returns (the block ends in `return;`).
 *
 * BACKLOG-4274 (L3b): the checks are methods of the object
 * `beginSignInCallback()` returns (the lock read once per callback); the
 * pinned strings name those calls.
 */
import fs from "fs";
import path from "path";
import ts from "typescript";

const ELECTRON = path.resolve(__dirname, "../../..");
const REPO = path.resolve(ELECTRON, "..");

function read(rel: string): string {
  return fs.readFileSync(path.join(ELECTRON, rel), "utf8").replace(/\r\n/g, "\n");
}

/** From a top-level declaration to the first line that is exactly "}". */
function functionBody(text: string, declaration: string): string {
  const start = text.indexOf(declaration);
  expect(start).toBeGreaterThanOrEqual(0);
  const end = text.indexOf("\n}\n", start);
  expect(end).toBeGreaterThan(start);
  return text.slice(start, end);
}

function at(body: string, needle: string): number {
  const i = body.indexOf(needle);
  expect({ needle, found: i >= 0 }).toEqual({ needle, found: true });
  expect(body.indexOf(needle, i + 1)).toBe(-1); // exactly once
  return i;
}

/** The `if (...) { ... }` block that starts at `from`: its text up to the matching close brace. */
function ifBlockAt(body: string, from: number): string {
  const open = body.indexOf("{", from);
  let depth = 0;
  for (let i = open; i < body.length; i++) {
    if (body[i] === "{") depth++;
    if (body[i] === "}") {
      depth--;
      if (depth === 0) return body.slice(from, i + 1);
    }
  }
  throw new Error("unbalanced");
}

const main = functionBody(read("main.ts"), "async function handleDeepLinkCallback(");

describe("handleDeepLinkCallback calls the lock checks in the right places", () => {
  it("L: the legacy branch refuses while locked before reading any token", () => {
    const legacy = at(main, "// Legacy flow: tokens embedded directly in URL (deprecated)");
    const refusal = at(main, "if (signInLock.refusesLegacyFormat())");
    const claimElse = main.lastIndexOf("} else {", legacy);
    expect(refusal).toBeGreaterThan(claimElse);
    expect(refusal).toBeLessThan(legacy);
    expect(refusal).toBeLessThan(at(main, 'accessToken = parsed.searchParams.get("access_token")'));
    expect(ifBlockAt(main, refusal)).toMatch(/return;\s*}$/);
  });

  it("C1: the account check precedes noteSignIn and setSession, and returns on refusal", () => {
    const check = at(main, "const lockedRefusal = await signInLock.refuse(accountFromAccessToken(accessToken));");
    expect(check).toBeLessThan(at(main, "noteSignIn();"));
    expect(check).toBeLessThan(at(main, ".auth.setSession({"));
    expect(ifBlockAt(main, at(main, "if (lockedRefusal)"))).toMatch(/return;\s*}$/);
  });

  it("C2: the database-open branch starts with the account check, before provisioning and the save", () => {
    const branch = at(main, "if (databaseService.isInitialized()) {");
    const check = at(main, "const refusedBeforeSave = await signInLock.refuse({ id: user.id });");
    const between = main.slice(branch + "if (databaseService.isInitialized()) {".length, check);
    expect(between.replace(/\/\/[^\n]*/g, "").trim()).toBe("");
    expect(check).toBeLessThan(at(main, "provisioned = await provisionDeepLinkSignIn(deepLinkUserData);"));
    expect(check).toBeLessThan(at(main, "const saved = await saveSignInSession({"));
    const block = ifBlockAt(main, at(main, "if (refusedBeforeSave)"));
    expect(block).toContain("restoreLockedSdkSession(lockedSdkSnapshot)");
    expect(block).toMatch(/return;\s*}$/);
  });

  it("C3: the database-closed branch checks with databaseOpen: false before setPendingDeepLinkUser", () => {
    const check = at(
      main,
      "const refusedBeforeDefer = await signInLock.refuse({ id: user.id }, { databaseOpen: false });",
    );
    expect(check).toBeGreaterThan(at(main, "if (databaseService.isInitialized()) {"));
    expect(check).toBeLessThan(at(main, "setPendingDeepLinkUser(deepLinkUserData);"));
    const block = ifBlockAt(main, at(main, "if (refusedBeforeDefer)"));
    expect(block).toContain("restoreLockedSdkSession(lockedSdkSnapshot)");
    expect(block).toMatch(/return;\s*}$/);
  });

  it("F: a sign-in while locked ends at finishLockedSignIn, after both branches and before the success push", () => {
    const finish = at(main, "if (signInLock.locked) {\n        finishLockedSignIn(lockedSignInSaved, sendToRenderer);\n        return;\n      }");
    expect(finish).toBeGreaterThan(at(main, "setPendingDeepLinkUser(deepLinkUserData);"));
    expect(finish).toBeLessThan(at(main, '"auth:deep-link-callback",'));
    expect(finish).toBeLessThan(at(main, "focusMainWindow();\n\n      // BACKLOG-2149"));
    // lockedSignInSaved is only ever the save's own answer.
    expect(main.match(/lockedSignInSaved = [^;]*;/g)).toEqual(["lockedSignInSaved = false;", "lockedSignInSaved = saved;"]);
  });

  it("K: the save keeps the stored session readable on failure exactly when locked", () => {
    expect(at(main, "}, { keepPreviousFileOnFailure: signInLock.keepPreviousFileOnFailure() });")).toBeGreaterThan(
      at(main, "const saved = await saveSignInSession({"),
    );
  });
});

describe("auth:open-in-browser", () => {
  it("P: purpose=unlock comes from the main-side lock state; the handler takes no argument", () => {
    const body = functionBody(read("handlers/sessionHandlers.ts"), "async function handleOpenAuthInBrowser(");
    expect(body).toContain("async function handleOpenAuthInBrowser(): Promise<");
    expect(body).toContain('`${brokerPortalUrl}/auth/desktop?from=desktop${isWindowLocked() ? "&purpose=unlock" : ""}`');
  });
});

describe("W: who writes the lock", () => {
  function sourceFiles(dir: string): string[] {
    const out: string[] = [];
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      if (e.name === "node_modules" || e.name === "__tests__" || e.name.startsWith(".")) continue;
      const p = path.join(dir, e.name);
      if (e.isDirectory()) out.push(...sourceFiles(p));
      else if (/\.(ts|tsx)$/.test(e.name) && !/\.(test|spec)\.(ts|tsx)$/.test(e.name) && !e.name.endsWith(".d.ts")) out.push(p);
    }
    return out;
  }

  it("clearWindowLock only clears, and only unlockSignIn.ts calls it", () => {
    const lockState = read("services/windowLock/lockState.ts");
    const clear = functionBody(lockState, "export function clearWindowLock(");
    expect(clear.replace(/\/\/[^\n]*/g, "")).toMatch(/\{\s*setWindowLocked\(false\);\s*$/);

    const files = [...sourceFiles(ELECTRON), ...sourceFiles(path.join(REPO, "src"))];
    expect(files.length).toBeGreaterThan(500);
    const callers: string[] = [];
    for (const file of files) {
      if (file.endsWith(path.join("windowLock", "lockState.ts"))) continue;
      const text = fs.readFileSync(file, "utf8");
      if (!text.includes("clearWindowLock")) continue;
      const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
      const visit = (node: ts.Node): void => {
        if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === "clearWindowLock") {
          callers.push(path.relative(REPO, file));
        }
        ts.forEachChild(node, visit);
      };
      visit(sf);
    }
    expect(callers).toEqual([path.join("electron", "services", "windowLock", "unlockSignIn.ts")]);
  });
});
