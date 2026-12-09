/**
 * BACKLOG-4274 P5a PR B: WHO is asked "may Keepr open at login?" — the one place the owner's answer changes.
 *
 * Owner row 684f143e: Keepr asks when Keepr Cloud is turned on here, explains why, and turns it on only on yes.
 * Two points are NOT decided by him yet and are marked [AWAITS OWNER] below; each is one constant.
 */
import type { LoginItemStatus } from "../services/backgroundSync/loginItem";

export type RecordedAnswer = "yes" | "no" | null;

/**
 * [AWAITS OWNER] After "yes": when Keepr itself later removes the item because Keepr Cloud was turned off here, the
 * recorded answer is cleared, so the next turn-on asks again. (A removal the person makes in System Settings never
 * clears it: that is their choice, and Keepr does not ask again.)
 */
export const ASK_AGAIN_AFTER_KEEPR_REMOVED_IT = true;

/**
 * [AWAITS OWNER] After "not now": the answer stays recorded and Keepr does not ask again; the menu item (and later
 * the settings switch) is the way to turn it on.
 */
export const ASK_AGAIN_AFTER_NOT_NOW = false;

export interface AskInputs {
  platform: string;
  /** This run can register the real item (or is a dev run with its own profile). A refused packaged copy: false. */
  available: boolean;
  /** Keepr Cloud is on here for the signed-in person (gate S-ON, or the turn-on event itself). */
  cloudOnHere: boolean;
  locked: boolean;
  /** A question box is already open. */
  inFlight: boolean;
  answer: RecordedAnswer;
  /** What the system reports now. */
  status: LoginItemStatus | "unavailable";
  /**
   * A Keepr window is shown. The seam for PR C (hidden start): a question is never shown with no visible window; it
   * waits until a window is shown.
   */
  windowVisible: boolean;
}

export type AskDecision = "ask" | "wait_for_unlock" | "wait_for_window" | "no";

/**
 * Asked when a run that can register the item sees Keepr Cloud on here with no recorded answer. Never on Windows,
 * never while locked (it waits for the unlock), one box at a time, and not when the system already reports it
 * enabled (it already opens at login). requires-approval, not-registered and not-found ask.
 */
export function askDecision(i: AskInputs): AskDecision {
  if (i.platform !== "darwin") return "no";
  if (!i.available || i.status === "unavailable" || i.status === "unknown") return "no";
  if (!i.cloudOnHere) return "no";
  if (i.answer === "yes") return "no";
  if (i.answer === "no" && !ASK_AGAIN_AFTER_NOT_NOW) return "no";
  if (i.status === "enabled") return "no";
  if (i.inFlight) return "no";
  if (i.locked) return "wait_for_unlock";
  if (!i.windowVisible) return "wait_for_window";
  return "ask";
}

/** The recorded answer after Keepr removed (or did not remove) the item on a Keepr Cloud turn-off. */
export function answerAfterTurnOffRemoval(answer: RecordedAnswer, keeprRemovedIt: boolean): RecordedAnswer {
  if (keeprRemovedIt && answer === "yes" && ASK_AGAIN_AFTER_KEEPR_REMOVED_IT) return null;
  return answer;
}

/** The menu's tick: on only when the system reports "enabled". */
export function tickFor(status: LoginItemStatus | "unavailable"): boolean {
  return status === "enabled";
}
