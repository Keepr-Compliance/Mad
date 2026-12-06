/**
 * BACKLOG-4274 P2 (MF1, C-SRC-4): the main-process copy of "does this Mac import
 * its Messages" must agree with the renderer's rule on every input.
 *
 * Corpus: every known value; the unset shapes (undefined, null, ""); case and
 * whitespace variants (neither side normalises); near-misses; non-strings.
 * Plus: the two known-value lists are equal as sets.
 */
import {
  KNOWN_IMPORT_SOURCES_MAIN,
  isKnownImportSourceMain,
  macMessagesSyncOnMain,
} from "../macMessagesSourcePolicy";
import {
  KNOWN_IMPORT_SOURCES,
  isKnownImportSource,
  macMessagesSyncOn,
} from "../../../../src/services/importSourcePolicy";

const CORPUS: ReadonlyArray<[string, unknown]> = [
  ["macos-native", "macos-native"],
  ["iphone-sync", "iphone-sync"],
  ["android-companion", "android-companion"],
  ["android-messages-web", "android-messages-web"],
  ["undefined", undefined],
  ["null", null],
  ["empty string", ""],
  ["upper case", "MACOS-NATIVE"],
  ["upper case known other", "IPHONE-SYNC"],
  ["leading space", " macos-native"],
  ["trailing space known other", "iphone-sync "],
  ["near-miss android-messages", "android-messages"],
  ["unknown google-messages", "google-messages"],
  ["unknown future value", "some-future-source"],
  ["number 0", 0],
  ["number 1", 1],
  ["true", true],
  ["false", false],
  ["empty object", {}],
  ["object with source", { source: "iphone-sync" }],
  ["array of a known value", ["iphone-sync"]],
  ["array of macos-native", ["macos-native"]],
];

describe("C-SRC-4: macMessagesSyncOnMain = macMessagesSyncOn on every input", () => {
  it.each(CORPUS)("%s", (_label, value) => {
    expect(macMessagesSyncOnMain(value)).toBe(macMessagesSyncOn(value));
    expect(isKnownImportSourceMain(value)).toBe(isKnownImportSource(value));
  });

  it("the known-value lists are equal as sets", () => {
    expect([...KNOWN_IMPORT_SOURCES_MAIN].sort()).toEqual([...KNOWN_IMPORT_SOURCES].sort());
    expect(new Set(KNOWN_IMPORT_SOURCES_MAIN).size).toBe(KNOWN_IMPORT_SOURCES_MAIN.length);
  });

  it("every known value is in the corpus, and the corpus has an on and an off case", () => {
    for (const known of KNOWN_IMPORT_SOURCES) {
      expect(CORPUS.some(([, v]) => v === known)).toBe(true);
    }
    // A corpus whose answers are all the same could not see a drift in one direction.
    const answers = new Set(CORPUS.map(([, v]) => macMessagesSyncOn(v)));
    expect(answers).toEqual(new Set([true, false]));
  });
});

describe("the rule's answers, stated (BACKLOG-3749 / BACKLOG-1467)", () => {
  it.each([
    ["macos-native", true],
    ["iphone-sync", false],
    ["android-companion", false],
    ["android-messages-web", false],
  ])("known %s → %s", (value, on) => {
    expect(macMessagesSyncOnMain(value)).toBe(on);
  });

  it.each([
    ["undefined", undefined],
    ["null", null],
    ["empty string", ""],
    ["unknown string", "some-future-source"],
    ["upper case", "IPHONE-SYNC"],
  ])("unset or unknown (%s) → on: the Mac default", (_label, value) => {
    expect(macMessagesSyncOnMain(value)).toBe(true);
  });
});
