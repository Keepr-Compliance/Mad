/**
 * BACKLOG-4274 P5a: the menu-bar icon's text. Placeholders until the owner
 * gives the wording; pinned by `menuBarText-4274.test.ts`. A change here is a
 * wording change.
 *
 * `{n}` is the check interval in minutes; `{time}` is a clock time.
 */
export const MENU_BAR_TEXT = {
  tooltip: "[P5a-T1 tooltip]",
  checking: "[P5a-S1 checking this Mac every {n} min]",
  pausedOtherComputer: "[P5a-S2 paused — another computer is saving]",
  pausedOffline: "[P5a-S3 paused — offline]",
  checkOff: "[P5a-S4 check is off]",
  problem: "[P5a-S5 problem — open Keepr]",
  lastChecked: "[P5a-S6 last checked {time}]",
  locked: "[LOCK-S6 menu-bar status line while locked]",
  checkNow: "[P5a-A1 check now]",
  open: "[P5a-A2 open Keepr]",
  quit: "[P5a-A3 quit Keepr]",
  restartToUpdate: "[P5a-A4 restart to update]",
} as const;
