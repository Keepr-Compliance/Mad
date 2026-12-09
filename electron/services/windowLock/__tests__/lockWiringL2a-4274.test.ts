/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2a): where the lock is wired. main.ts has no unit harness, so
 * its part is pinned from source (as `unlockWiring-4274` does).
 *
 * P1  main.ts has no lock code at all (no setter, no hold rule, no session
 *     field, no start rule, no wake listener); the start rule and the wake
 *     check are installed with the idle check (sessionIdleEnforcer.ts).
 * P2  auth:get-current-user asks lockIfHoldDue BEFORE it can delete the session
 *     (validateSession, checkSessionValidity, clearSession).
 * P3  the idle check runs the hold check before today's sign-out.
 * P4  lockWindow.ts only ever SETS the lock (setWindowLocked(true)).
 * P5  the cloud engine installs the Keepr-Cloud-on-here reader, built on the
 *     gate's own row test.
 * N1  while locked the main window cannot navigate; unlocked it can.
 */
import fs from "fs";
import path from "path";
import { attachLockedNavigationGuard } from "../mainWindowGuards";

const ELECTRON = path.resolve(__dirname, "../../..");
const read = (rel: string) => fs.readFileSync(path.join(ELECTRON, rel), "utf8").replace(/\r\n/g, "\n");
function once(text: string, needle: string): number {
  const i = text.indexOf(needle);
  expect({ needle, found: i >= 0 }).toEqual({ needle, found: true });
  expect(text.indexOf(needle, i + 1)).toBe(-1);
  return i;
}
function body(text: string, decl: string): string {
  const start = text.indexOf(decl);
  expect(start).toBeGreaterThanOrEqual(0);
  return text.slice(start, text.indexOf("\n}\n", start));
}

describe("P1 main.ts carries no lock code", () => {
  const main = read("main.ts");
  it("no lock decision, trigger or start rule in main.ts", () => {
    for (const token of [
      "setWindowLocked",
      "lockWindow(",
      "holdTriggers",
      "holdRules",
      "applyStartWindowLock",
      "enforceHold",
      "lockIfHoldDue",
      "startLockReason",
      "isHoldSession",
      "dayLockDue",
      "cloudOnHere",
      "backgroundHold",
      "lockedAt",
      "lastInputAt",
      "windowAuthorizedAt",
      "holdIdleExceeded",
      '"resume"',
      '"unlock-screen"',
    ]) {
      expect({ token, found: main.includes(token) }).toEqual({ token, found: false });
    }
  });
  it("the start rule and the wake check are installed with the idle check", () => {
    const start = body(read("services/sessionIdleEnforcer.ts"), "export function startSessionIdleEnforcement(");
    once(start, "installHoldWakeCheck(");
    once(start, "installStartLockAtDbReady();");
  });
});

it("P2 get-current-user locks a due hold session before anything can delete it", () => {
  const fn = body(read("handlers/sessionHandlers.ts"), "async function handleGetCurrentUser(");
  const lock = once(fn, "await lockIfHoldDue(session,");
  expect(lock).toBeLessThan(once(fn, "databaseService.validateSession("));
  expect(lock).toBeLessThan(fn.indexOf("sessionService.clearSession()"));
  expect(lock).toBeLessThan(once(fn, "sessionSecurityService.checkSessionValidity("));
  expect(lock).toBeGreaterThan(once(fn, "const session = await sessionService.loadSession();"));
});

it("P3 the idle check runs the hold check before today's sign-out", () => {
  const fn = body(read("services/sessionIdleEnforcer.ts"), "export async function enforceSessionIdle(");
  expect(once(fn, "await enforceHold(")).toBeLessThan(once(fn, "await signOutLocalSession("));
  expect(once(fn, "if (isWindowLocked()) return \"locked\";")).toBeLessThan(fn.indexOf("await enforceHold("));
});

it("P4 lockWindow.ts only sets the lock", () => {
  const text = read("services/windowLock/lockWindow.ts")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/\/\/[^\n]*/g, "");
  const calls = [...text.matchAll(/setWindowLocked\(([^)]*)\)/g)].map((m) => m[1]);
  expect(calls).toEqual(["true"]);
});

it("P5 the cloud engine installs the reader on the gate's row test", () => {
  const text = read("handlers/cloudSyncHandlers.ts");
  const reader = body(text, "function installWindowLockCloudReader(");
  expect(reader).toContain("installCloudOnHereReader(");
  expect(reader).toContain("cloudOnHereRow(projectRef,");
  expect(reader).toContain("if (isQuitting() || !databaseService.isInitialized()) return null;");
  const install = body(text, "function installCloudSyncUnguarded(");
  once(install, "installWindowLockCloudReader(projectRefFromUrl(configuredUrl));");
});

describe("N1 navigation while locked", () => {
  function wc() {
    let listener: ((e: { preventDefault(): void }) => void) | null = null;
    return {
      send: () => undefined,
      setWindowOpenHandler: () => undefined,
      on: (_e: "will-navigate", l: (e: { preventDefault(): void }) => void) => {
        listener = l;
      },
      navigate: () => {
        const e = { prevented: false, preventDefault() { this.prevented = true; } };
        listener?.(e);
        return e.prevented;
      },
    };
  }
  it("locked: prevented; unlocked: allowed", () => {
    let locked = true;
    const w = wc();
    attachLockedNavigationGuard(w, { isLocked: () => locked });
    expect(w.navigate()).toBe(true);
    locked = false;
    expect(w.navigate()).toBe(false);
  });
});

describe("P6/P7 the stored lock state at database open", () => {
  function productionFiles(dir: string): string[] {
    const out: string[] = [];
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      if (e.name === "node_modules" || e.name === "__tests__" || e.name.startsWith(".")) continue;
      const p = path.join(dir, e.name);
      if (e.isDirectory()) out.push(...productionFiles(p));
      else if (/\.(ts|tsx)$/.test(e.name) && !/\.(test|spec)\.(ts|tsx)$/.test(e.name) && !e.name.endsWith(".d.ts")) out.push(p);
    }
    return out;
  }
  it("P6 only holdTriggers.ts reads the session past a pending sign-in's wait", () => {
    const files = [...productionFiles(ELECTRON), ...productionFiles(path.join(ELECTRON, "..", "src"))];
    expect(files.length).toBeGreaterThan(500);
    const users = files
      .filter((f) => fs.readFileSync(f, "utf8").includes("peekPreviousSessionForLockDecision"))
      .map((f) => path.relative(ELECTRON, f).split(path.sep).join("/"))
      .sort();
    expect(users).toEqual(["services/sessionService.ts", "services/windowLock/holdTriggers.ts"]);
  });
  it("P7 the database-open handler applies the stored lock state before opening and before the drain", () => {
    const text = read("handlers/systemHandlers.ts");
    const apply = once(text, "const storedLock = await applyStoredWindowLockAtDatabaseOpen();");
    // The handler's own open is the first `await initializeDatabase();` after the stored-state call, inside the same try.
    const open = text.indexOf("        await initializeDatabase();", apply);
    expect(open).toBeGreaterThan(apply);
    expect(text.slice(apply, open)).not.toMatch(/\n\s*(async |function |ipcMain\.handle)/);
    expect(apply).toBeLessThan(once(text, "const pendingUser = getAndClearPendingDeepLinkUser();"));
  });
  it("P8 the idle check runs the unsaved-sign-in hold check when the file is waiting for its write", () => {
    const fn = body(read("services/sessionIdleEnforcer.ts"), "export async function enforceSessionIdle(");
    const unsaved = once(fn, "await enforceHoldWhileSignInUnsaved(");
    expect(once(fn, "if (isSessionFileAwaitingWrite()) {")).toBeLessThan(unsaved);
    expect(unsaved).toBeLessThan(fn.indexOf('return "unreadable";'));
  });
});
