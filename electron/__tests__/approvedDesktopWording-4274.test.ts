/**
 * @jest-environment node
 *
 * BACKLOG-4274: pins every owner-approved desktop sentence (29), the three Troubleshooting headers and the line added
 * to the Keepr Cloud card on a second computer; and BACKLOG-4297's line in the AI apps block (CONN-D1). The expected text is TYPED HERE, not imported, so a later edit of an
 * approved sentence must change this file too, on purpose. The four handler constants are read from source text so the
 * handler modules (and their imports) do not load.
 */
import fs from "node:fs";
import path from "node:path";
import { MENU_BAR_TEXT } from "../bootstrap/menuBarText";
import { LOCK_SCREEN_TEXT } from "../../src/components/lockScreen/lockScreenText";
import { KEEPR_CLOUD_COPY } from "../../src/components/settings/cloudSync/keeprCloudCopy";
import { LOCK_REFUSED_SAVE_TEXT } from "../services/windowLock/lockRefusalText";

const ROOT = path.resolve(__dirname, "../..");
const read = (rel: string) => fs.readFileSync(path.join(ROOT, rel), "utf8");

describe("approved desktop wording (BACKLOG-4274)", () => {
  it("menu bar and open-at-login question: 17 sentences", () => {
    expect({ ...MENU_BAR_TEXT }).toEqual({
      tooltip: "Keepr",
      checking: "Checking for new messages every {n} min",
      pausedOtherComputer: "Paused. Another computer is saving to Keepr Cloud.",
      pausedOffline: "Paused. No internet connection.",
      checkOff: "Checking is off",
      problem: "There is a problem. Open Keepr.",
      lastChecked: "Last checked {time}",
      locked: "Locked. Still saving in the background.",
      checkNow: "Check now",
      open: "Open Keepr",
      quit: "Quit Keepr",
      restartToUpdate: "Restart to update",
      openAtLogin: "Open Keepr at login",
      askMessage: "Open Keepr when you log in to this Mac?",
      askDetail: "Keepr Cloud saves new emails and texts only while Keepr is running.",
      askYes: "Open at login",
      askNo: "Not now",
    });
  });

  it("lock screen: 8 sentences", () => {
    expect({ ...LOCK_SCREEN_TEXT }).toEqual({
      heading: "Keepr is locked",
      reason: "Sign in again to see your deals. Keepr Cloud keeps saving in the background.",
      signOut: "Sign out",
      // Approved 2026-12-25 (decision F-L8, pm_comments 292a1dab).
      lockedAccount: "This Mac is locked on {account}.",
      otherAccount: "That is a different account. Sign in with the account this Mac is locked on, or sign out.",
      unlockFailed: "Sign-in did not finish. Try again.",
      signOutFailed: "Sign-out did not finish. Try again.",
      signOutOnly: "Keepr could not save your last sign-in. Sign out, then sign in again.",
    });
  });

  it.each([
    ["BUSY_TEXTS_MESSAGE", "electron/handlers/messageImportHandlers.ts", "Keepr is checking your texts in the background. Try again in a minute."],
    ["BUSY_EMAIL_MESSAGE", "electron/handlers/emailSyncHandlers.ts", "Keepr is checking your email in the background. Try again in a minute."],
    ["UPDATE_BUSY_MESSAGE", "electron/handlers/transactionCrudHandlers.ts", "A background check is still running. Try again in a minute."],
    ["UPDATE_HELD_MESSAGE", "electron/handlers/transactionCrudHandlers.ts", "Keepr could not read your text settings. Check your internet connection and try again."],
  ])("error constant %s", (name, file, text) => {
    const m = new RegExp(`export const ${name} = ("(?:[^"\\\\]|\\\\.)*");`).exec(read(file));
    expect(m).not.toBeNull();
    expect(JSON.parse(m![1])).toBe(text);
  });

  it("Settings > Troubleshooting: the three headers have no trailing ellipsis", () => {
    const src = read("src/components/settings/TroubleshootingSettings.tsx");
    const headers = [...src.matchAll(/<h4 className="[^"]*">\s*([\s\S]*?)\s*<\/h4>/g)].map((m) => m[1]);
    expect(headers).toEqual(['{savingLog ? "Saving diagnostic log…" : "Save diagnostic log"}', "Reset app data", "Uninstall Keepr"]);
  });

  it("a save refused because the window locked while the save box was open (F2)", () => {
    expect(LOCK_REFUSED_SAVE_TEXT).toBe("Not saved. Keepr locked while the save box was open.");
  });

  it("Keepr Cloud card on a second computer: the added line", () => {
    expect(KEEPR_CLOUD_COPY.otherComputerTurnOn).toBe('To turn Keepr Cloud on here, click "Use this computer instead".');
  });

  it("AI apps block while the brokerage has AI app connections off (CONN-D1, approved 2026-12-25, pm_comments 3eea3b15)", () => {
    expect(KEEPR_CLOUD_COPY.aiBrokerageOff).toBe("Your brokerage has turned off AI app connections.");
  });
});
