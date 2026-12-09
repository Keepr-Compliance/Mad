/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L2b): where the background hold is wired (source text; the
 * behaviour is pinned by backgroundHold-4274, lockedBackground-4274,
 * cloudSyncHold-4274, holdSignInSaveRestart-4274, lockScreenSignOutHold-4274).
 *
 * W1 the background identity counts a session main restored (isHeldByMain).
 * W2 the cloud engine gives the hold its stop/resume controls, and its pass,
 *    turned-off-here and turned-on events; the restore starts once the
 *    database is open; stop suspends the identity before stopping the pass.
 * W3 every sign-in or unlock save sets the flag (inside the save function,
 *    after the save is confirmed, awaited).
 * W4 no hold decision or wiring in main.ts.
 */
import fs from "fs";
import path from "path";

const root = path.join(__dirname, "..", "..", "..", "..");
const read = (rel: string) => fs.readFileSync(path.join(root, rel), "utf8");

it("W1 the background identity is built with the held-by-main rule", () => {
  const src = read("electron/handlers/cloudSyncHandlers.ts");
  const identity = src.slice(src.indexOf("const identity = new SessionIdentity({"), src.indexOf("const configuredUrl"));
  expect(identity).toContain("isHeldByMain: (token, userId) => isHeldByMain(token, userId)");
});

it("W2 the cloud engine wires the hold: controls, events, restore at database open", () => {
  const src = read("electron/handlers/cloudSyncHandlers.ts");
  expect(src).toContain("installWindowLockBackgroundHold(service, identity, scheduler);");
  const fn = src.slice(src.indexOf("function installWindowLockBackgroundHold("), src.indexOf("export function installCloudSync("));
  expect(fn).toContain("service.onPassFinished((e) => void onHoldPassFinished(e));");
  expect(fn).toContain("service.onCloudSyncLocalOff(() => void onHoldCloudOffHere());");
  expect(fn).toContain("service.onBackOffReset(() => void markBackgroundHoldForStoredUser());");
  expect(fn).toContain("void installBackgroundHold()");
  const stop = fn.slice(fn.indexOf("stop: async () => {"), fn.indexOf("resume:"));
  const invalidate = stop.indexOf("identity.invalidate();");
  const scheduler = stop.indexOf("void scheduler?.onSessionChanged();");
  const pass = stop.indexOf("await service.stopPassNow(HOLD_PASS_STOP_BOUND_MS);");
  expect(invalidate).toBeGreaterThan(-1);
  expect(scheduler).toBeGreaterThan(invalidate);
  expect(pass).toBeGreaterThan(scheduler);
});

it("W3 the sign-in save sets the flag after a confirmed save", () => {
  const src = read("electron/services/signInState.ts");
  const saved = src.slice(src.indexOf("    if (saved) {"), src.indexOf("      return true;", src.indexOf("    if (saved) {")));
  expect(saved.indexOf("markSignInSessionWritten();")).toBeGreaterThan(-1);
  expect(saved.indexOf("await markBackgroundHoldIfCloudOn(attemptData.user?.id, undefined, { signedInHere: true });")).toBeGreaterThan(
    saved.indexOf("markSignInSessionWritten();"),
  );
});

it("W4 main.ts holds no background-hold code", () => {
  const src = read("electron/main.ts");
  expect(src).not.toMatch(/backgroundHold|isHeldByMain|endHold|checkHeldSession/);
});
