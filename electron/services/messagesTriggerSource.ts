/**
 * BACKLOG-4274 P3 (PR-A): the deal trigger's ONE preferences read.
 *
 * `messagesSyncTrigger.runEnsure` imports this Mac's Messages only when the
 * person's chosen text source allows it (`macMessagesSyncOnMain`), and builds the
 * import plan from the SAME read's filters. One read, so the source and the
 * filters can never come from two different bags.
 *
 * Order of the read (the merged `readTextsImportPrefsForWalk`): the cloud,
 * bounded here at TRIGGER_PREFS_READ_TIMEOUT_MS; on failure or timeout the local
 * copy; then the cached entry; else nothing — never the defaults. Nothing means
 * "hold": the trigger imports nothing.
 *
 * The bound exists because an export awaits this trigger, and the cloud read has
 * no timeout of its own. A read that times out is abandoned: its late answer is
 * never recorded (the walk read only records a bag its own await returned).
 *
 * Collaborators are required on first use, so loading this module loads none of
 * them (the same pattern as `backgroundSync/textsCheck.ts` `realDeps`).
 */
import os from "os";
import {
  readTextsImportPrefsForWalk,
  type TextsImportPrefs,
  type WalkReadOutcome,
} from "./backgroundSync/textsImportPrefs";

/** The cloud read's bound on the trigger path (review M5). */
export const TRIGGER_PREFS_READ_TIMEOUT_MS = 10_000;

/** This Mac's Messages can be imported only on macOS. Off macOS the trigger reads no preferences. */
export function isMacPlatform(): boolean {
  return os.platform() === "darwin";
}

/** A promise that rejects after `ms`. The timer is cleared when `p` settles first. */
function withTimeout<T>(p: Promise<T>, ms: number): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error("preferences read timed out")), ms);
  });
  // The abandoned read may still reject later: never an unhandled rejection.
  p.catch(() => undefined);
  return Promise.race([p, timeout]).finally(() => {
    if (timer !== undefined) clearTimeout(timer);
  });
}

/* eslint-disable @typescript-eslint/no-require-imports */
/**
 * The trigger's read for `userId`. Never throws. `prefs` null = hold.
 */
export async function readTriggerTextsPrefs(
  userId: string,
  timeoutMs: number = TRIGGER_PREFS_READ_TIMEOUT_MS,
): Promise<{ prefs: TextsImportPrefs | null; outcome: WalkReadOutcome }> {
  try {
    return await readTextsImportPrefsForWalk(userId, {
      getPreferences: (u) =>
        withTimeout(
          Promise.resolve().then(() => require("./supabaseService").default.getPreferences(u)),
          timeoutMs,
        ),
      readCopy: (u) => require("./preferencesMirror").readPreferencesCopy(u),
    });
  } catch {
    return { prefs: null, outcome: "none" };
  }
}
/* eslint-enable @typescript-eslint/no-require-imports */
