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
 * answer is never resubmitted automatically. Errors are shown with
 * the database's own text: supabase-js returns them as plain objects, so the message
 * is read from `.message`, never through `instanceof Error`.
 */

import { useCallback, useState } from 'react';
import { addDecisionComment, answerDecision } from '@/lib/pm-queries';
import { errorMessage, isNotOwnerRefusal } from '@/lib/pm-decision-display';
import {
  CONTENT_CHANGED_NOTICE,
  isStaleRevisionRefusal,
  type DecisionRevision,
} from '@/lib/pm-decision-revision';

/** Fired after any decision write, so counters elsewhere on the page can refetch. */
export const DECISIONS_CHANGED_EVENT = 'pm-decisions-changed';

// Once the database says this account is not on the owner list, keep the answer
// controls disabled for the rest of the session.
let notOwnerMessage: string | null = null;

/** Test hook: forget the session's not-owner refusal. */
export function resetDecisionSessionState(): void {
  notOwnerMessage = null;
}

function announceChange() {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event(DECISIONS_CHANGED_EVENT));
  }
}

export function useDecisionActions(decisionId: string, onChanged: () => void | Promise<void>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [disabledReason, setDisabledReason] = useState<string | null>(notOwnerMessage);
  /** Shown when the content changed under a pending pick. */
  const [notice, setNotice] = useState<string | null>(null);
  /** Bumped to clear the pending pick (part of DecisionOptions' key). */
  const [resetToken, setResetToken] = useState(0);

  /**
   * The page saw different content on a refetch: show the notice. The pick itself
   * is cleared by DecisionOptions' key, which includes the content.
   */
  const flagContentChanged = useCallback(() => {
    setNotice(CONTENT_CHANGED_NOTICE);
    setError(null);
  }, []);

  const answer = useCallback(
    async (choice: string, otherText: string | null, displayedRevision: DecisionRevision): Promise<boolean> => {
      setBusy(true);
      setError(null);
      try {
        await answerDecision(decisionId, choice, otherText, displayedRevision);
        setNotice(null);
        announceChange();
        await onChanged();
        return true;
      } catch (err) {
        const message = errorMessage(err);
        if (isStaleRevisionRefusal(message)) {
          setNotice(message);
          setResetToken((n) => n + 1);
          await onChanged();
          return false;
        }
        setError(message);
        if (isNotOwnerRefusal(message)) {
          notOwnerMessage = message;
          setDisabledReason(message);
        }
        await onChanged();
        return false;
      } finally {
        setBusy(false);
      }
    },
    [decisionId, onChanged]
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

  return { answer, comment, busy, error, disabledReason, notice, resetToken, flagContentChanged };
}
