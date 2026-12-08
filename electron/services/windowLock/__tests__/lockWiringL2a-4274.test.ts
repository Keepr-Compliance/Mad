/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2a): where the lock is wired. main.ts has no unit harness, so
 * its part is pinned from source (as `unlockWiring-4274` does).
 *
 * P1  main.ts gains only the start rule: one import and one awaited call,
 *     immediately before the first createWindow() in whenReady. No lock
 *     decision lives in main.ts (no lock setter, no hold rule, no session field,
 *     no wake listener).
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

describe("P1 main.ts carries wiring only", () => {
  const main = read("main.ts");
  it("one import and one awaited call right before the first createWindow()", () => {
    once(main, 'import { applyStartWindowLock } from "./services/windowLock/holdTriggers";');
    const call = once(main, "await applyStartWindowLock();");
    const create = main.indexOf("\n  createWindow();\n", call);
    expect(create).toBeGreaterThan(call);
    expect(main.slice(call, create)).not.toMatch(/\n\s*\S.*\n/); // nothing between but the call's own line
    expect(main.indexOf("\n  createWindow();\n")).toBe(create); // it is the first createWindow() in whenReady
  });
  it("no lock decision in main.ts", () => {
    for (const token of [
      "setWindowLocked",
      "lockWindow(",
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
    expect([...main.matchAll(/applyStartWindowLock/g)]).toHaveLength(2);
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
