/**
 * BACKLOG-4274 P5a: the menu-bar icon's text is the owner's; until he gives it,
 * these placeholders. A change here is a wording change.
 */
import { MENU_BAR_TEXT } from "../menuBarText";

it("placeholders", () => {
  expect(MENU_BAR_TEXT).toEqual({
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
