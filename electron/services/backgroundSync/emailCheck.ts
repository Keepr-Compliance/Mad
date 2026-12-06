/**
 * BACKLOG-4274: the email check (port `EmailCheck`, ports.ts).
 *
 * STUB created by P1: stores nothing and makes no network call. Ownership passes
 * to P4 on P1's merge (background precache, per-mailbox mark).
 */
import { NO_ROWS, type EmailCheck, type EmailCheckResult } from "./ports";

export const UNAVAILABLE_EMAIL_RESULT: EmailCheckResult = Object.freeze({
  available: false,
  skipped: null,
  stored: 0,
  storedRows: NO_ROWS,
  full: false,
});

export const emailCheck: EmailCheck = {
  async run() {
    return UNAVAILABLE_EMAIL_RESULT;
  },
};
