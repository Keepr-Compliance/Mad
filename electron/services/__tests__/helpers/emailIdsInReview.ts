/**
 * BACKLOG-4301 — test-only stand-in for the review set the submission readers
 * take. Production code gets an `EmailIdsInReview` only from
 * `reviewStateService.emailIdsInReview`.
 */
import type { EmailIdsInReview } from "../../reviewStateService";

/** A review set of exactly these email ids. */
export function emailIdsInReviewForTests(ids: Iterable<string> = []): EmailIdsInReview {
  return new Set(ids) as unknown as EmailIdsInReview;
}

/** Nothing on the deal is in Needs Review. */
export const NONE_IN_REVIEW: EmailIdsInReview = emailIdsInReviewForTests();
