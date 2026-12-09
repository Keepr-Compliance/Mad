/**
 * BACKLOG-4274 P5a: the menu-bar icon's text is the owner's; until he gives it,
 * these placeholders. A change here is a wording change.
 */
import { MENU_BAR_TEXT } from "../menuBarText";

it("placeholders", () => {
  expect(MENU_BAR_TEXT).toEqual({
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
    openAtLogin: "[P5a-A5 open Keepr at login]",
    askMessage: "[P5a-Q1 ask: open Keepr when you log in to this Mac?]",
    askDetail: "[P5a-Q2 why: needed for Keepr Cloud sync to work properly]",
    askYes: "[P5a-Q3 yes, open at login]",
    askNo: "[P5a-Q4 not now]",
  });
});
