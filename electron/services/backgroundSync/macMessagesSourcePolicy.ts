/**
 * BACKLOG-4274 P2 (MF1): does THIS Mac import its Messages — the main-process
 * copy of the renderer rule `macMessagesSyncOn` (`src/services/importSourcePolicy.ts`).
 *
 * `electron/` cannot import `src/` (rootDir), so the rule is copied here and
 * the two are held together by
 * `__tests__/macMessagesSourcePolicy.parity-4274.test.ts`, whose corpus covers
 * every known value, the unset cases, case and whitespace variants, near-misses
 * and non-strings. Change one side and that test goes red.
 *
 * The rule (BACKLOG-3749, BACKLOG-1467):
 * - "macos-native" → on.
 * - A KNOWN other source ("iphone-sync", "android-companion",
 *   "android-messages-web") → off: the person chose another source.
 * - No value, or a value this build does not know → on. BACKLOG-3749: "a value
 *   this build does not know is read as the platform's default — it never
 *   switches anything off". An unknown value arises when a newer build adds a
 *   source; failing it closed here alone would differ from every other path
 *   that imports Mac texts.
 *
 * Not decided here: an UNREADABLE preferences bag (no cloud read and no local
 * copy). That is not a value of the setting; the caller holds (imports nothing)
 * when it has no bag at all (textsImportPrefs.ts).
 */

/** The same four values as `KNOWN_IMPORT_SOURCES` in `src/services/importSourcePolicy.ts`. */
export const KNOWN_IMPORT_SOURCES_MAIN: readonly string[] = [
  "macos-native",
  "iphone-sync",
  "android-companion",
  "android-messages-web",
];

export function isKnownImportSourceMain(value: unknown): value is string {
  return typeof value === "string" && KNOWN_IMPORT_SOURCES_MAIN.includes(value);
}

/**
 * Yes for "macos-native", for no value and for a value this build does not
 * know (the Mac default, BACKLOG-3749); no for an explicit known other source.
 * `stored` is `preferences.messages.source` as read, unvalidated.
 */
export function macMessagesSyncOnMain(stored: unknown): boolean {
  const effective = isKnownImportSourceMain(stored) ? stored : "macos-native";
  return effective === "macos-native";
}
