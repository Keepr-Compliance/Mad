'use client';

/**
 * DecisionOptions - the multiple-choice answer for one decision (BACKLOG-4292).
 *
 * The only place the answer is picked: the detail page uses it now, and the
 * expanded card on the list page will use the same component.
 *
 * - open: pick an option or Other; Other needs a text; nothing is saved until Confirm.
 * - answered: read-only, the chosen option highlighted; "Change answer" re-enables
 *   the options with the previous pick selected, and Confirm replaces the answer
 *   (the database records it as answer_changed).
 * - withdrawn: read-only, nothing to answer.
 *
 * Refusals come back from the database as text and are shown as returned.
 *
 * Confirm sends the content revision of the decision this component was rendered
 * with. The parent keys this component on the content (and a reset token), so new
 * content always starts from a cleared pick.
 */

import { useState } from 'react';
import { Check, Pencil } from 'lucide-react';
import { Button } from '@keepr/design-system';
import type { DecisionOption, PmDecision } from '@/lib/pm-types';
import { answeredByOwner, formatDecisionTimestamp } from '@/lib/pm-decision-display';
import { decisionRevision, type DecisionRevision } from '@/lib/pm-decision-revision';

const PILL = 'inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium';
const INPUT =
  'w-full border border-gray-300 rounded-md px-3 py-2 text-sm text-gray-900 bg-white focus:outline-none focus:ring-2 focus:ring-primary-500 resize-none';

export const OTHER_KEY = 'other';

interface DecisionOptionsProps {
  decision: PmDecision;
  /** Resolves true when the answer was saved. `revision` is the displayed content revision. */
  onConfirm: (choice: string, otherText: string | null, revision: DecisionRevision) => Promise<boolean>;
  busy: boolean;
  /** The database's refusal or error text for the last attempt, as returned. */
  error: string | null;
  /** When set, the controls stay disabled and this reason is shown. */
  disabledReason: string | null;
  /** The content changed since it was displayed (shown above the options). */
  notice?: string | null;
}

interface OptionButtonProps {
  chip: string;
  label: string;
  detail?: string | null;
  recommended?: boolean;
  selected: boolean;
  readOnly: boolean;
  dim: boolean;
  onPick?: () => void;
}

function OptionButton({ chip, label, detail, recommended, selected, readOnly, dim, onPick }: OptionButtonProps) {
  return (
    <button
      type="button"
      disabled={readOnly}
      onClick={readOnly ? undefined : onPick}
      aria-pressed={selected}
      className={`w-full flex items-start gap-3 text-left rounded-md border px-3 py-2.5 min-h-[44px] transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500 ${
        selected ? 'border-primary-300 bg-primary-50' : 'border-gray-300 bg-white'
      }${readOnly ? ' cursor-default' : ' hover:bg-gray-50'}${dim ? ' opacity-60' : ''}`}
    >
      <span
        className={`mt-0.5 inline-flex h-6 min-w-[1.5rem] px-1 shrink-0 items-center justify-center rounded text-xs font-semibold ${
          selected ? 'bg-primary-600 text-white' : 'bg-gray-100 text-gray-700'
        }`}
      >
        {chip}
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="text-sm font-medium text-gray-900">{label}</span>
          {recommended && <span className={`${PILL} bg-primary-100 text-primary-800`}>Recommended</span>}
        </span>
        {detail ? <span className="block text-xs text-gray-500 mt-0.5">{detail}</span> : null}
      </span>
      {selected && (
        <span className="text-primary-600 mt-0.5 shrink-0">
          <Check className="h-4 w-4" />
        </span>
      )}
    </button>
  );
}

/** True when the draft may be confirmed: an option key, or Other with a non-blank text. */
export function canConfirm(choice: string | null, otherText: string): boolean {
  if (!choice) return false;
  if (choice === OTHER_KEY) return otherText.trim().length > 0;
  return true;
}

export function DecisionOptions({ decision, onConfirm, busy, error, disabledReason, notice = null }: DecisionOptionsProps) {
  const displayedRevision = decisionRevision(decision);
  const answered = decision.status === 'answered';
  const [editing, setEditing] = useState(false);
  const [choice, setChoice] = useState<string | null>(answered ? decision.answer_choice : null);
  const [otherText, setOtherText] = useState<string>(
    answered && decision.answer_choice === OTHER_KEY ? decision.answer_text ?? '' : ''
  );

  const options: DecisionOption[] = decision.options;

  if (decision.status === 'withdrawn') {
    return (
      <div className="bg-white rounded-lg border border-gray-200">
        <div className="p-4">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-medium text-gray-700">Your answer</h3>
          </div>
          <div className="bg-gray-50 border border-gray-200 rounded-md px-3 py-2 text-sm text-gray-600 mb-3">
            This decision was withdrawn. It no longer needs an answer.
          </div>
          <div className="space-y-2">
            {options.map((o) => (
              <OptionButton
                key={o.key}
                chip={o.key}
                label={o.label}
                detail={o.detail}
                recommended={o.key === decision.recommended_key}
                selected={false}
                readOnly
                dim
              />
            ))}
          </div>
        </div>
      </div>
    );
  }

  const readOnly = answered && !editing;
  const controlsDisabled = busy || !!disabledReason;

  if (readOnly) {
    const chosen = decision.answer_choice;
    return (
      <div className="bg-white rounded-lg border border-gray-200">
        <div className="p-4">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-medium text-gray-700">Answer</h3>
          </div>
          {notice && (
            <div role="status" className="bg-amber-50 border border-amber-200 rounded-md px-3 py-2 text-sm text-amber-800 mb-3">
              {notice}
            </div>
          )}
          <div className="bg-green-50 border border-green-200 rounded-md px-3 py-2 text-sm text-green-800 mb-3 flex items-center gap-2">
            <Check className="h-4 w-4 shrink-0" />
            <span>
              {answeredByOwner(decision) ? (
                <>
                  Answered by <strong className="font-semibold">Owner</strong>
                </>
              ) : (
                'Answered (imported)'
              )}
              {decision.answered_at ? ` · ${formatDecisionTimestamp(decision.answered_at)}` : ''}
            </span>
          </div>
          <div className="space-y-2">
            {options.map((o) => (
              <OptionButton
                key={o.key}
                chip={o.key}
                label={o.label}
                detail={o.detail}
                recommended={o.key === decision.recommended_key}
                selected={chosen === o.key}
                readOnly
                dim={chosen !== o.key}
              />
            ))}
            <OptionButton
              chip="+"
              label="Other"
              detail={chosen === OTHER_KEY ? null : 'Write your own answer'}
              selected={chosen === OTHER_KEY}
              readOnly
              dim={chosen !== OTHER_KEY}
            />
          </div>
          {chosen === OTHER_KEY && (
            <div className="mt-2 text-sm text-gray-700 whitespace-pre-wrap bg-gray-50 rounded-md px-3 py-2 border border-gray-100">
              {decision.answer_text}
            </div>
          )}
          {disabledReason && <div className="mt-3 text-sm text-red-600">{disabledReason}</div>}
          <div className="flex items-center justify-between mt-4 gap-3">
            <span className="text-xs text-gray-400">Changing the answer is recorded below.</span>
            <Button
              variant="secondary"
              onClick={() => {
                setChoice(decision.answer_choice);
                setOtherText(decision.answer_choice === OTHER_KEY ? decision.answer_text ?? '' : '');
                setEditing(true);
              }}
              disabled={controlsDisabled}
            >
              <Pencil className="h-3.5 w-3.5" />
              Change answer
            </Button>
          </div>
        </div>
      </div>
    );
  }

  const ok = canConfirm(choice, otherText) && !controlsDisabled;

  async function handleConfirm() {
    if (!choice || !canConfirm(choice, otherText)) return;
    const saved = await onConfirm(choice, choice === OTHER_KEY ? otherText.trim() : null, displayedRevision);
    if (saved) setEditing(false);
  }

  return (
    <div className="bg-white rounded-lg border border-gray-200">
      <div className="p-4">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm font-medium text-gray-700">Your answer</h3>
          <span className="text-xs text-gray-400">Pick one, then confirm</span>
        </div>
        {notice && (
          <div role="status" className="bg-amber-50 border border-amber-200 rounded-md px-3 py-2 text-sm text-amber-800 mb-3">
            {notice}
          </div>
        )}
        <div className="space-y-2" role="group" aria-label="Options">
          {options.map((o) => (
            <OptionButton
              key={o.key}
              chip={o.key}
              label={o.label}
              detail={o.detail}
              recommended={o.key === decision.recommended_key}
              selected={choice === o.key}
              readOnly={controlsDisabled}
              dim={false}
              onPick={() => setChoice(o.key)}
            />
          ))}
          <OptionButton
            chip="+"
            label="Other"
            detail="Write your own answer"
            selected={choice === OTHER_KEY}
            readOnly={controlsDisabled}
            dim={false}
            onPick={() => setChoice(OTHER_KEY)}
          />
        </div>
        {choice === OTHER_KEY && (
          <div className="mt-3">
            <textarea
              aria-label="Your answer"
              rows={3}
              className={INPUT}
              placeholder="Write your answer..."
              value={otherText}
              disabled={controlsDisabled}
              onChange={(e) => setOtherText(e.target.value)}
            />
            <div className="mt-1 text-xs text-gray-400">Required when Other is selected</div>
          </div>
        )}
        {(error || disabledReason) && (
          <div role="alert" className="mt-3 text-sm text-red-600">
            {disabledReason ?? error}
          </div>
        )}
        <div className="flex items-center justify-between mt-4 gap-3">
          <span className="text-xs text-gray-400">Not saved until you confirm</span>
          <div className="flex items-center gap-2">
            {editing && (
              <Button variant="secondary" onClick={() => setEditing(false)} disabled={busy}>
                Cancel
              </Button>
            )}
            <Button onClick={handleConfirm} disabled={!ok}>
              <Check className="h-4 w-4" />
              {busy ? 'Saving...' : 'Confirm answer'}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
