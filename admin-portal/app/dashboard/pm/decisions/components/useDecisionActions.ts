'use client';

/**
 * Answer and comment actions for one decision (BACKLOG-4292), shared by the detail
 * page and (next) the expanded card on the list page.
 *
 * No optimistic updates: after every write the caller refetches, so what is shown
 * (who answered, who commented) is what the database recorded.
 *
 * An answer carries the content revision that was on screen when the owner picked
 * (from DecisionOptions). If the database refuses it as stale, the decision is
 * refetched, the pending pick is cleared (resetToken) and a notice is shown. The
 * answer is never resubmitted automatically. Errors are shown with the database's
 * own text, except the two access refusals, which get a plain sentence (the database's
 * text stays in errorDetail / disabledDetail): supabase-js returns errors as plain
 * objects, so code and message are read from the object, never through `instanceof Error`.
 *
 * A saved answer hands the decision the database returned to `onAnswered`, so the
 * caller can show it even if the refetch that follows fails.
 */

import { useCallback, useState } from 'react';
import { addDecisionComment, answerDecision } from '@/lib/pm-queries';
import {
  errorInfo,
  errorMessage,
  failureText,
  isNotOwnerRefusal,
  type Failure,
  type FailureText,
} from '@/lib/pm-decision-display';
import { hasRevision, isStaleRevisionRefusal, type DecisionRevision } from '@/lib/pm-decision-revision';
import type { PmDecision } from '@/lib/pm-types';

/** Fired after any decision write, so counters elsewhere on the page (the sidebar) can refetch. */
import { DECISIONS_CHANGED_EVENT } from '@/lib/pm-decisions/use-decisions-waiting-count';
export { DECISIONS_CHANGED_EVENT };

// Once the database says this account is not on the owner list, keep the answer
// controls disabled for the rest of the session.
let notOwnerRefusal: FailureText | null = null;

/** Test hook: forget the session's not-owner refusal. */
export function resetDecisionSessionState(): void {
  notOwnerRefusal = null;
}

function announceChange() {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event(DECISIONS_CHANGED_EVENT));
  }
}

export function useDecisionActions(
  decisionId: string,
  onChanged: () => void | Promise<void>,
  onAnswered?: (decision: PmDecision) => void
) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<FailureText | null>(null);
  const [disabled, setDisabled] = useState<FailureText | null>(notOwnerRefusal);
  /** Shown after a stale-revision refusal. */
  const [notice, setNotice] = useState<string | null>(null);
  /** Bumped to clear the pending pick (part of the DecisionOptions key). */
  const [resetToken, setResetToken] = useState(0);

  /** The refetch after a write. Its failure is the caller's to show; it never fails the write. */
  const refetch = useCallback(async () => {
    try {
      await onChanged();
    } catch {
      /* shown by the caller */
    }
  }, [onChanged]);

  const answer = useCallback(
    async (choice: string, otherText: string | null, displayedRevision: DecisionRevision): Promise<boolean> => {
      setBusy(true);
      setError(null);
      let saved: PmDecision;
      try {
        saved = await answerDecision(decisionId, choice, otherText, displayedRevision);
      } catch (err) {
        const failure: Failure = errorInfo(err);
        if (isStaleRevisionRefusal(failure)) {
          setNotice(failure.message);
          setResetToken((n) => n + 1);
        } else {
          const shown = failureText(failure);
          setError(shown);
          if (isNotOwnerRefusal(failure)) {
            notOwnerRefusal = shown;
            setDisabled(shown);
          }
        }
        await refetch();
        setBusy(false);
        return false;
      }
      setNotice(null);
      announceChange();
      if (hasRevision(saved) && saved.id === decisionId) onAnswered?.(saved);
      await refetch();
      setBusy(false);
      return true;
    },
    [decisionId, onAnswered, refetch]
  );

  /** For TaskCommentComposer's onSubmit: rethrows an Error carrying the database's text. */
  const comment = useCallback(
    async (body: string): Promise<void> => {
      try {
        await addDecisionComment(decisionId, body);
      } catch (err) {
        throw new Error(errorMessage(err, 'Failed to add comment'));
      }
      announceChange();
      await onChanged();
    },
    [decisionId, onChanged]
  );

  return {
    answer,
    comment,
    busy,
    error: error?.text ?? null,
    errorDetail: error?.raw ?? null,
    disabledReason: disabled?.text ?? null,
    disabledDetail: disabled?.raw ?? null,
    notice,
    resetToken,
  };
}
