/**
 * BACKLOG-4274 P5a PR B: who is asked "may Keepr open at login?" — the policy's truth table, branch by branch.
 * Two constants await the owner (marked in loginItemAskPolicy.ts); their current values are pinned here.
 */
import {
  ASK_AGAIN_AFTER_KEEPR_REMOVED_IT,
  ASK_AGAIN_AFTER_NOT_NOW,
  answerAfterTurnOffRemoval,
  askDecision,
  tickFor,
  type AskInputs,
} from "../loginItemAskPolicy";

const BASE: AskInputs = {
  platform: "darwin",
  available: true,
  cloudOnHere: true,
  locked: false,
  inFlight: false,
  answer: null,
  status: "not-registered",
  windowVisible: true,
};

describe("askDecision", () => {
  const ROWS: Array<[string, Partial<AskInputs>, ReturnType<typeof askDecision>]> = [
    ["a copy that can register, Keepr Cloud on, no answer", {}, "ask"],
    ["Windows", { platform: "win32" }, "no"],
    ["a copy that cannot register (refused packaged copy)", { available: false }, "no"],
    ["status unavailable", { status: "unavailable" }, "no"],
    ["Keepr Cloud not on here", { cloudOnHere: false }, "no"],
    ["answered yes", { answer: "yes" }, "no"],
    ["answered not now", { answer: "no" }, "no"],
    ["already enabled (added by hand)", { status: "enabled" }, "no"],
    ["requires-approval", { status: "requires-approval" }, "ask"],
    ["not-found", { status: "not-found" }, "ask"],
    ["a box already open", { inFlight: true }, "no"],
    ["locked", { locked: true }, "wait_for_unlock"],
    ["locked and answered", { locked: true, answer: "no" }, "no"],
    ["locked, a copy that cannot register", { locked: true, available: false }, "no"],
    ["status unknown (an unrecognised value)", { status: "unknown" }, "no"],
    ["status unknown and locked", { status: "unknown", locked: true }, "no"],
    ["no visible window (PR C hidden start)", { windowVisible: false }, "wait_for_window"],
    ["no visible window, already answered", { windowVisible: false, answer: "no" }, "no"],
  ];
  it.each(ROWS)("%s → %s", (_l, over, expected) => {
    expect(askDecision({ ...BASE, ...over })).toBe(expected);
  });
});

describe("the recorded answer after a Keepr Cloud turn-off", () => {
  it.each<[string, "yes" | "no" | null, boolean, "yes" | "no" | null]>([
    ["yes, Keepr removed the item → cleared (asked again at the next turn-on)", "yes", true, null],
    ["yes, nothing removed (the person had removed it in System Settings) → kept", "yes", false, "yes"],
    ["not now, Keepr removed nothing → kept", "no", false, "no"],
    ["not now, an item removed (switched on later from the menu) → kept", "no", true, "no"],
    ["no answer → none", null, true, null],
  ])("%s", (_l, before, removed, after) => {
    expect(answerAfterTurnOffRemoval(before, removed)).toBe(after);
  });
});

describe("the tick", () => {
  it.each<[string, boolean]>([
    ["enabled", true],
    ["requires-approval", false],
    ["not-registered", false],
    ["not-found", false],
    ["unavailable", false],
    ["unknown", false],
  ])("%s → %s", (status, on) => {
    expect(tickFor(status as Parameters<typeof tickFor>[0])).toBe(on);
  });
});

describe("the two points that await the owner (current values)", () => {
  it("after yes, a removal Keepr made itself clears the answer; after not now, never asked again", () => {
    expect(ASK_AGAIN_AFTER_KEEPR_REMOVED_IT).toBe(true);
    expect(ASK_AGAIN_AFTER_NOT_NOW).toBe(false);
  });
});
