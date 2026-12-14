/**
 * BACKLOG-4274 P5a: the menu-bar icon's text. The wording is approved; pinned by
 * `menuBarText-4274.test.ts`. A change here is a wording change.
 *
 * `{n}` is the check interval in minutes; `{time}` is a clock time.
 */
export const MENU_BAR_TEXT = {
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
  // BACKLOG-4274 P5a PR B: the "open at login" menu item and the question asked once when Keepr Cloud is turned on
  // here. The wording is approved.
  openAtLogin: "Open Keepr at login",
  askMessage: "Open Keepr when you log in to this Mac?",
  askDetail: "Keepr Cloud saves new emails and texts only while Keepr is running.",
  askYes: "Open at login",
  askNo: "Not now",
} as const;
