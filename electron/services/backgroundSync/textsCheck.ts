/**
 * BACKLOG-4274: the texts check (port `TextsCheck`, ports.ts).
 *
 * STUB created by P1 so that, after P1 alone, a check tick stores nothing and the
 * integration branch never runs a background walk of the Messages database.
 * Ownership passes to P2 on P1's merge (fast path, full walk, watermark).
 */
import { NO_ROWS, type TextsCheck, type TextsCheckResult } from "./ports";

export const UNAVAILABLE_TEXTS_RESULT: TextsCheckResult = Object.freeze({
  available: false,
  skipped: null,
  stored: 0,
  storedRows: NO_ROWS,
  ranFullWalk: false,
  cancelled: false,
  batchFilled: false,
  heldEscalation: false,
});

export const textsCheck: TextsCheck = {
  async run() {
    return UNAVAILABLE_TEXTS_RESULT;
  },
};
