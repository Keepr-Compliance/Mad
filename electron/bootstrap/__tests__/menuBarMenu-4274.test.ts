/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a: the menu-bar menu, item by item, for every gate reason, with and without the window lock.
 */
import { buildMenuBarItems, statusLine, type MenuBarInput, type MenuBarItem } from "../menuBarMenu";
import { MENU_BAR_TEXT } from "../menuBarText";
import type { GateReason, GateState } from "../../types/ipc/window-api-background-sync";

const TIME = (at: number) => `T${at}`;

const GATES: Record<GateReason, GateState> = {
  not_mac: { sOn: false, sRun: false, reason: "not_mac" },
  db_not_ready: { sOn: false, sRun: false, reason: "db_not_ready" },
  signed_out: { sOn: false, sRun: false, reason: "signed_out" },
  cloud_off_here: { sOn: false, sRun: false, reason: "cloud_off_here" },
  waiting_for_settings: { sOn: true, sRun: false, reason: "waiting_for_settings" },
  check_off: { sOn: true, sRun: false, reason: "check_off" },
  paused_refused: { sOn: true, sRun: false, reason: "paused_refused" },
  running: { sOn: true, sRun: true, reason: "running" },
};

function input(over: Partial<MenuBarInput> = {}): MenuBarInput {
  return { gate: GATES.running, checkMinutes: 1, lastCheckedAt: null, lastOutcome: null, locked: false, updateReady: false, ...over };
}

const labels = (items: MenuBarItem[]) => items.map((i) => (i.kind === "separator" ? "---" : i.kind === "status" ? `(${i.label})` : `${i.label}${i.enabled ? "" : " [disabled]"}`));

describe("status line per gate reason", () => {
  it.each<[string, Partial<MenuBarInput>, string | null]>([
    ["running, 1 min", { gate: GATES.running, checkMinutes: 1 }, "Checking for new messages every 1 min"],
    ["running, 15 min", { gate: GATES.running, checkMinutes: 15 }, "Checking for new messages every 15 min"],
    ["running, last pass offline", { gate: GATES.running, lastOutcome: "offline" }, "Paused. No internet connection."],
    ["check off", { gate: GATES.check_off }, "Checking is off"],
    ["paused, another computer", { gate: GATES.paused_refused, lastOutcome: "other_computer" }, "Paused. Another computer is saving to Keepr Cloud."],
    ["paused, licence", { gate: GATES.paused_refused, lastOutcome: "paused" }, "There is a problem. Open Keepr."],
    ["paused, blocked", { gate: GATES.paused_refused, lastOutcome: "blocked" }, "There is a problem. Open Keepr."],
    ["paused, thrown", { gate: GATES.paused_refused, lastOutcome: "thrown" }, "There is a problem. Open Keepr."],
    ["paused, no outcome", { gate: GATES.paused_refused, lastOutcome: null }, "There is a problem. Open Keepr."],
    ["waiting for settings", { gate: GATES.waiting_for_settings, checkMinutes: null }, null],
    ["locked, running", { locked: true }, "Locked. Still saving in the background."],
    ["locked, paused", { locked: true, gate: GATES.paused_refused, lastOutcome: "other_computer" }, "Locked. Still saving in the background."],
  ])("%s", (_name, over, expected) => {
    expect(statusLine(input(over))).toBe(expected);
  });
});

describe("whole menu", () => {
  it("running, checked, update downloaded", () => {
    expect(labels(buildMenuBarItems(input({ lastCheckedAt: 42, updateReady: true }), TIME))).toEqual([
      "(Checking for new messages every 1 min)",
      "(Last checked T42)",
      "---",
      "Check now",
      "Open Keepr",
      "Restart to update",
      "---",
      "Quit Keepr",
    ]);
  });

  it("check off: Check now is shown disabled", () => {
    expect(labels(buildMenuBarItems(input({ gate: GATES.check_off }), TIME))).toEqual([
      "(Checking is off)",
      "---",
      "Check now [disabled]",
      "Open Keepr",
      "---",
      "Quit Keepr",
    ]);
  });

  it("waiting for settings: actions only", () => {
    expect(labels(buildMenuBarItems(input({ gate: GATES.waiting_for_settings, checkMinutes: null }), TIME))).toEqual([
      "Check now [disabled]",
      "Open Keepr",
      "---",
      "Quit Keepr",
    ]);
  });

  it("locked: the locked line, Open and Quit only — whatever else is known", () => {
    expect(
      labels(
        buildMenuBarItems(input({ locked: true, lastCheckedAt: 42, updateReady: true, lastOutcome: "other_computer" }), TIME),
      ),
    ).toEqual(["(Locked. Still saving in the background.)", "---", "Open Keepr", "---", "Quit Keepr"]);
  });

  it("every action item names one of the four actions", () => {
    const actions = buildMenuBarItems(input({ updateReady: true }), TIME).flatMap((i) => (i.kind === "action" ? [i.action] : []));
    expect(actions).toEqual(["check-now", "open", "install-update", "quit"]);
  });
});

describe("labels come from a closed set", () => {
  it("every label is a fixed text with only the interval and the time filled in", () => {
    const allowed = new Set(
      Object.values(MENU_BAR_TEXT).map((t) => t.replace("{n}", "5").replace("{time}", "T7")),
    );
    const reasons = Object.keys(GATES) as GateReason[];
    const outcomes = [null, "offline", "other_computer", "paused", "thrown", "done"];
    let checked = 0;
    for (const reason of reasons) {
      for (const lastOutcome of outcomes) {
        for (const locked of [false, true]) {
          const items = buildMenuBarItems(
            input({ gate: GATES[reason], lastOutcome, locked, lastCheckedAt: 7, updateReady: true, checkMinutes: 5 }),
            TIME,
          );
          for (const item of items) {
            if (item.kind === "separator") continue;
            expect(allowed.has(item.label)).toBe(true);
            checked++;
          }
        }
      }
    }
    expect(checked).toBeGreaterThan(100);
  });
});
