'use client';

/**
 * Small pieces shared by the decision cards and the table rows (BACKLOG-4292):
 * the who-is-waiting / last-activity line, the option chips, the chosen answer and
 * the "last written by" mark. Who acted always goes through actorDisplay.
 */

import { Check, MessageSquare } from 'lucide-react';
import type { PmDecision } from '@/lib/pm-types';
import { actorDisplay } from '@/lib/pm-decision-display';
import { lastActor, openWording, type ViewerOwner } from '@/lib/pm-decision-wording';
import { formatDate } from '../../components/TaskTableHeader';
import { ActorBadgeFor, AgentMark } from './ActorBadge';
import { OTHER_KEY } from './DecisionOptions';

/** The line under the item link: who the decision waits on, the last activity, the message count. */
export function DecisionStatusLine({
  decision: d,
  viewerId,
  viewerOwner = null,
}: {
  decision: PmDecision;
  viewerId: string | null;
  viewerOwner?: ViewerOwner;
}) {
  const rel = formatDate(d.last_activity_at);
  let main: React.ReactNode;
  if (d.status === 'open') {
    const w = openWording(d, viewerId, rel, viewerOwner);
    main = (
      <>
        {w.waitingOn !== null && (
          <>
            <span className={`font-medium ${w.onViewer ? 'text-amber-700' : 'text-gray-700'}`}>Waiting on {w.waitingOn}</span>
            <span className="text-gray-300">&middot;</span>
          </>
        )}
        <span>{w.activity}</span>
      </>
    );
  } else if (d.status === 'answered') {
    main = (
      <>
        <span className="font-medium text-green-700">
          Answered {d.answer_choice === OTHER_KEY ? '(Other)' : d.answer_choice}
        </span>
        <span className="text-gray-300">&middot;</span>
        <span>{d.answered_at ? formatDate(d.answered_at) : rel}</span>
      </>
    );
  } else {
    main = (
      <>
        <span className="font-medium text-gray-600">Withdrawn</span>
        <span className="text-gray-300">&middot;</span>
        <span>{rel}</span>
      </>
    );
  }
  return (
    <>
      {main}
      <span className="inline-flex items-center gap-1 ml-auto" aria-label={`${d.comment_count} messages`}>
        <MessageSquare className="h-3.5 w-3.5 text-gray-400" />
        {d.comment_count}
      </span>
    </>
  );
}

function Chip({ k, label, rec, on }: { k: string; label: string; rec?: boolean; on: boolean }) {
  return (
    <span
      data-testid="option-chip"
      data-chosen={on ? 'true' : 'false'}
      title={label}
      className={`inline-flex items-center gap-1 max-w-full rounded border px-2 py-0.5 text-xs ${
        on ? 'border-primary-300 bg-primary-50 text-primary-800' : 'border-gray-200 bg-white text-gray-700'
      }`}
    >
      <span className="font-semibold">{k}</span>
      <span className="truncate max-w-[11rem]">{label}</span>
      {rec && (
        <span className="rounded bg-primary-100 text-primary-800 px-1 text-[10px] font-medium" title="Recommended">
          Rec
        </span>
      )}
      {on && <Check className="h-3 w-3 shrink-0" />}
    </span>
  );
}

/** One row of option chips; the chosen one highlighted, Other when answered with Other. */
export function DecisionOptionChips({ decision: d }: { decision: PmDecision }) {
  const answered = d.status === 'answered';
  return (
    <div className="mt-3 flex flex-wrap gap-1.5" aria-label="Options">
      {d.options.map((o) => (
        <Chip
          key={o.key}
          k={o.key}
          label={o.label}
          rec={o.key === d.recommended_key}
          on={answered && d.answer_choice === o.key}
        />
      ))}
      {answered && d.answer_choice === OTHER_KEY && <Chip k="+" label={`Other: ${d.answer_text ?? ''}`} on />}
    </div>
  );
}

/** The chosen answer for the table's Answer column. */
export function DecisionChosen({ decision: d }: { decision: PmDecision }) {
  if (d.status !== 'answered') return <span className="text-gray-400">-</span>;
  if (d.answer_choice === OTHER_KEY) {
    return <span className="text-gray-700">Other: {d.answer_text}</span>;
  }
  const o = d.options.find((x) => x.key === d.answer_choice);
  return (
    <span className="inline-flex items-center gap-1.5 min-w-0">
      <span className="font-mono text-xs text-gray-400 mr-1">{d.answer_choice}</span>
      <span className="text-gray-700 truncate">{o?.label ?? ''}</span>
      {d.answer_source === 'imported' && <span className="text-xs text-gray-400">(imported)</span>}
    </span>
  );
}

/** "Last by": Owner from the kind; else the actor when the row can tell (lastActor, shared with the status line), else the Agent mark alone. */
export function DecisionLastBy({ decision: d }: { decision: PmDecision }) {
  if (d.last_activity_by === 'owner') {
    return <ActorBadgeFor actor={actorDisplay('owner', null)} />;
  }
  const who = lastActor(d);
  if (who) return <ActorBadgeFor actor={who} variant="created" />;
  return <AgentMark />;
}
