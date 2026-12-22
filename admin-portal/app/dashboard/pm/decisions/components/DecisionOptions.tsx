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
 * Refusals come back from the database as text; `error` / `disabledReason` carry what
 * to show and `errorDetail` / `disabledDetail` the database's own text when a plain
 * sentence replaced it.
 *
 * Confirm sends the content revision of the decision this component was rendered
 * with. The component itself notices when the decision it is given changes under a
 * pending pick (new revision or text, or a new answer state): the pick and the Other
 * text are cleared and, when the content changed, a notice is shown. Every consumer
 * gets that by using this component.
 *
 * The options are a radio group: one tab stop (the picked option, else the first),
 * arrow keys move the pick, Other is one of the radios. A notice or refusal takes
 * focus when it appears (or when the component is remounted showing one).
 */

import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Check, Pencil } from 'lucide-react';
import { Button } from '@keepr/design-system';
import type { DecisionOption, PmDecision } from '@/lib/pm-types';
import { answeredByOwner, formatDecisionTimestamp } from '@/lib/pm-decision-display';
import {
  CONTENT_CHANGED_NOTICE,
  contentSignature,
  contentTextSignature,
  decisionRevision,
  type DecisionRevision,
} from '@/lib/pm-decision-revision';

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
  /** The database's own text for `error`, when `error` is a plain sentence instead. */
  errorDetail?: string | null;
  /** The database's own text for `disabledReason`, likewise. */
  disabledDetail?: string | null;
  /** A notice from the caller (shown above the options), e.g. a stale-revision refusal. */
  notice?: string | null;
}

function initialChoice(d: PmDecision): string | null {
  return d.status === 'answered' ? d.answer_choice : null;
}

function initialOther(d: PmDecision): string {
  return d.status === 'answered' && d.answer_choice === OTHER_KEY ? d.answer_text ?? '' : '';
}

/** What a pending pick was made against. */
function snapshot(d: PmDecision) {
  return {
    id: d.id,
    content: contentSignature(d),
    text: contentTextSignature(d),
    answerState: JSON.stringify([d.status, d.answer_choice, d.answer_text]),
  };
}

interface OptionRadioProps {
  chip: string;
  label: string;
  detail?: string | null;
  recommended?: boolean;
  selected: boolean;
  readOnly: boolean;
  dim: boolean;
  /** The one radio of the group that is in the tab order. */
  tabStop?: boolean;
  onPick?: () => void;
}

function OptionRadio({ chip, label, detail, recommended, selected, readOnly, dim, tabStop = false, onPick }: OptionRadioProps) {
  return (
    <button
      type="button"
      role="radio"
      disabled={readOnly}
      onClick={readOnly ? undefined : onPick}
      aria-checked={selected}
      tabIndex={tabStop ? 0 : -1}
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

const ALERT_FOCUS = 'focus:outline-none focus:ring-2 focus:ring-primary-500';

function Detail({ text }: { text: string | null | undefined }) {
  return text ? <span className="block text-xs text-gray-500 mt-0.5">{text}</span> : null;
}

export function DecisionOptions({
  decision,
  onConfirm,
  busy,
  error,
  disabledReason,
  errorDetail = null,
  disabledDetail = null,
  notice = null,
}: DecisionOptionsProps) {
  const displayedRevision = decisionRevision(decision);
  const answered = decision.status === 'answered';
  const [editing, setEditing] = useState(false);
  const [choice, setChoice] = useState<string | null>(initialChoice(decision));
  const [otherText, setOtherText] = useState<string>(initialOther(decision));
  const [contentNotice, setContentNotice] = useState<string | null>(null);
  const [seen, setSeen] = useState(() => snapshot(decision));

  // The decision this was given changed (content or answer state): start over from a
  // cleared pick. A change of what the owner reads is announced; the answer the owner
  // just saved (answer state moved, only the revision with it) is not.
  const now = snapshot(decision);
  if (seen.id !== now.id || seen.content !== now.content || seen.answerState !== now.answerState) {
    setSeen(now);
    setEditing(false);
    setChoice(initialChoice(decision));
    setOtherText(initialOther(decision));
    const contentChanged = seen.id === now.id && seen.content !== now.content;
    if (contentChanged && (seen.text !== now.text || seen.answerState === now.answerState)) {
      setContentNotice(CONTENT_CHANGED_NOTICE);
    }
  }

  const shownNotice = notice ?? contentNotice;
  // A change of content makes an earlier refusal moot: it is hidden until the next attempt.
  const shownError = contentNotice ? null : error;
  const noticeRef = useRef<HTMLDivElement>(null);
  const errorRef = useRef<HTMLDivElement>(null);
  // A notice or refusal takes focus once nothing is in flight.
  useEffect(() => {
    if (busy) return;
    if (shownError) errorRef.current?.focus();
    else if (shownNotice) noticeRef.current?.focus();
  }, [busy, shownNotice, shownError]);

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
          <div className="space-y-2" role="radiogroup" aria-label="Options">
            {options.map((o) => (
              <OptionRadio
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
          {shownNotice && (
            <div
              ref={noticeRef}
              role="status"
              tabIndex={-1}
              className={`bg-amber-50 border border-amber-200 rounded-md px-3 py-2 text-sm text-amber-800 mb-3 ${ALERT_FOCUS}`}
            >
              {shownNotice}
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
          <div className="space-y-2" role="radiogroup" aria-label="Options">
            {options.map((o) => (
              <OptionRadio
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
            <OptionRadio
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
          {disabledReason && (
            <div className="mt-3 text-sm text-red-600">
              {disabledReason}
              <Detail text={disabledDetail} />
            </div>
          )}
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

  // Radio group: one tab stop (the picked option, else the first); arrow keys move
  // the pick and the focus, wrapping at the ends. Other is the last radio.
  const radioKeys = [...options.map((o) => o.key), OTHER_KEY];
  const tabStopKey = choice && radioKeys.includes(choice) ? choice : radioKeys[0];

  function handleArrowKeys(e: KeyboardEvent<HTMLDivElement>) {
    const step =
      e.key === 'ArrowDown' || e.key === 'ArrowRight' ? 1 : e.key === 'ArrowUp' || e.key === 'ArrowLeft' ? -1 : 0;
    if (step === 0 || controlsDisabled) return;
    const radios = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('[role="radio"]'));
    const at = radios.indexOf((e.target as HTMLElement).closest<HTMLElement>('[role="radio"]') as HTMLElement);
    if (at < 0) return;
    e.preventDefault();
    const to = (at + step + radios.length) % radios.length;
    setChoice(radioKeys[to]);
    radios[to].focus();
  }

  async function handleConfirm() {
    if (!choice || !canConfirm(choice, otherText)) return;
    setContentNotice(null);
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
        {shownNotice && (
          <div
            ref={noticeRef}
            role="status"
            tabIndex={-1}
            className={`bg-amber-50 border border-amber-200 rounded-md px-3 py-2 text-sm text-amber-800 mb-3 ${ALERT_FOCUS}`}
          >
            {shownNotice}
          </div>
        )}
        <div className="space-y-2" role="radiogroup" aria-label="Options" onKeyDown={handleArrowKeys}>
          {options.map((o) => (
            <OptionRadio
              key={o.key}
              chip={o.key}
              label={o.label}
              detail={o.detail}
              recommended={o.key === decision.recommended_key}
              selected={choice === o.key}
              readOnly={controlsDisabled}
              dim={false}
              tabStop={o.key === tabStopKey}
              onPick={() => setChoice(o.key)}
            />
          ))}
          <OptionRadio
            chip="+"
            label="Other"
            detail="Write your own answer"
            selected={choice === OTHER_KEY}
            readOnly={controlsDisabled}
            dim={false}
            tabStop={OTHER_KEY === tabStopKey}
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
        {(shownError || disabledReason) && (
          <div ref={errorRef} role="alert" tabIndex={-1} className={`mt-3 text-sm text-red-600 rounded ${ALERT_FOCUS}`}>
            {disabledReason ?? shownError}
            <Detail text={disabledReason ? disabledDetail : errorDetail} />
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
