'use client';

/**
 * DecisionCard - one decision on the list page, Cards view (BACKLOG-4292).
 *
 * Collapsed: chevron + bold id + title, status pill, the who-is-waiting line,
 * two lines of context, one row of option chips.
 * Expanded: the linked backlog item, full context, the SAME DecisionOptions as the detail page (radio group,
 * Other + Confirm, the displayed revision, the content-changed notice), the last two
 * comments, a link to the full discussion and a comment box.
 *
 * The chevron is a real button at the top left, before the id; the title row toggles
 * too. Expanded state is owned by the list (keyed by decision id). Each card has its
 * own useDecisionActions: an answer sends the revision this card displayed, a stale
 * refusal refetches the list and is never resubmitted.
 */

import Link from 'next/link';
import { ChevronDown, ChevronUp } from 'lucide-react';
import type { PmDecision } from '@/lib/pm-types';
import { itemRef } from '@/lib/pm-decision-display';
import type { ViewerOwner } from '@/lib/pm-decision-wording';
import { TaskCommentComposer } from '../../components/TaskCommentComposer';
import { DecisionStatusBadge } from './DecisionStatusBadge';
import { DecisionOptions } from './DecisionOptions';
import { CommentCard } from './DecisionThread';
import { DecisionOptionChips, DecisionStatusLine } from './DecisionListParts';
import { useDecisionActions } from './useDecisionActions';

/**
 * The card spans the list width; prose blocks (context, comments) stop at about 90 characters
 * a line so they stay readable. The header row, status line and options use the full width.
 */
const PROSE = 'max-w-[75ch]';

interface DecisionCardProps {
  decision: PmDecision;
  expanded: boolean;
  /** The signed-in user's id (null until known): "You" is written only when it matches an id on the row. */
  viewerId: string | null;
  /** Wording only (BACKLOG-4292): never gates a control. */
  viewerOwner?: ViewerOwner;
  onToggle: (id: string) => void;
  /** Reload the list (after a write, and after a refused answer). */
  onChanged: () => Promise<void>;
  /** A saved answer: the decision the database returned. */
  onAnswered: (saved: PmDecision) => void;
}

export function DecisionCard({ decision: d, expanded, viewerId, viewerOwner = null, onToggle, onChanged, onAnswered }: DecisionCardProps) {
  const actions = useDecisionActions(d.id, onChanged, onAnswered);
  const regionId = `cx-${d.id}`;
  const detailHref = `/dashboard/pm/decisions/${d.id}`;

  return (
    <article
      data-testid="decision-card"
      data-decision-id={d.id}
      className="bg-white rounded-lg border border-gray-200 p-4 sm:p-5 min-w-0 break-words"
    >
      <div className="cursor-pointer" onClick={() => onToggle(d.id)}>
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-1.5 min-w-0">
            <button
              type="button"
              data-testid="card-chevron"
              aria-expanded={expanded}
              aria-controls={expanded ? regionId : undefined}
              aria-label={`${expanded ? 'Show less of' : 'Show more of'} D-${d.decision_number}`}
              title={expanded ? 'Show less' : 'Show more'}
              onClick={(e) => {
                e.stopPropagation();
                onToggle(d.id);
              }}
              className="shrink-0 -ml-1 mt-0.5 inline-flex items-center justify-center h-6 w-6 rounded text-gray-500 hover:bg-gray-100 hover:text-gray-900 focus:outline-none focus:ring-2 focus:ring-primary-500"
            >
              {expanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            </button>
            <h2 className="text-base text-gray-900 min-w-0">
              <span className="font-bold font-mono mr-1.5">D-{d.decision_number}</span>
              <span className="font-medium">{d.title}</span>
            </h2>
          </div>
          <span className="shrink-0">
            <DecisionStatusBadge status={d.status} />
          </span>
        </div>
      </div>

      <div data-testid="status-line" className="mt-2 flex items-center gap-x-2 gap-y-1 flex-wrap text-xs text-gray-500">
        <DecisionStatusLine decision={d} viewerId={viewerId} viewerOwner={viewerOwner} />
      </div>

      {!expanded ? (
        <>
          <p className={`mt-3 text-sm text-gray-600 line-clamp-2 ${PROSE}`} data-testid="card-context">
            {d.context}
          </p>
          <DecisionOptionChips decision={d} />
        </>
      ) : (
        <div id={regionId}>
          <div data-testid="card-item-line" className="mt-3 flex items-center gap-2 flex-wrap text-xs text-gray-500">
            <Link
              href={`/dashboard/pm/tasks/${d.item.id}`}
              className="inline-flex items-center gap-1.5 min-w-0 max-w-full hover:text-primary-600"
            >
              <span className="font-mono text-primary-600">{itemRef(d.item)}</span>
              <span className="truncate">{d.item.title}</span>
            </Link>
          </div>
          <div
            data-testid="card-context-full"
            className={`mt-3 text-sm text-gray-700 whitespace-pre-wrap bg-gray-50 rounded-md px-3 py-2 border border-gray-100 ${PROSE}`}
          >
            {d.context || 'No context given.'}
          </div>
          <div className="mt-4">
            <DecisionOptions
              key={`${d.id}:${actions.resetToken}`}
              decision={d}
              onConfirm={actions.answer}
              busy={actions.busy}
              error={actions.error}
              disabledReason={actions.disabledReason}
              errorDetail={actions.errorDetail}
              disabledDetail={actions.disabledDetail}
              notice={actions.notice}
            />
          </div>
          <div className="mt-4">
            <div className="flex items-center justify-between mb-2">
              <h3 className="text-sm font-medium text-gray-700">Discussion ({d.comment_count})</h3>
              <Link href={detailHref} className="text-xs text-primary-600 hover:text-primary-700 font-medium">
                View full discussion
              </Link>
            </div>
            {/* last_comments: at most two, oldest first (R:118-123), as the mock shows them */}
            {d.last_comments.length > 0 ? (
              <div data-testid="card-comments" className={`space-y-2 ${PROSE}`}>
                {d.last_comments.map((c) => (
                  <CommentCard key={c.id} comment={c} />
                ))}
              </div>
            ) : (
              <p className="text-xs text-gray-400">No comments yet</p>
            )}
            <div className="mt-3">
              <TaskCommentComposer onSubmit={actions.comment} submitLabel="Send" />
            </div>
          </div>
        </div>
      )}
    </article>
  );
}
