'use client';

/**
 * Decision Detail Page - PM Module (BACKLOG-4292)
 *
 * Layout follows tasks/[id]/page.tsx: header, 3:2 grid; left = context, the
 * answer (DecisionOptions), discussion (composer + thread); right = facts and
 * the other decisions on the same backlog item.
 *
 * Every read and write goes through the signed-in browser client (lib/pm-queries).
 */

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'next/navigation';
import Link from 'next/link';
import { ArrowLeft, CircleHelp } from 'lucide-react';
import { getDecisionDetail, listAssignableUsers } from '@/lib/pm-queries';
import type { DecisionDetailResponse } from '@/lib/pm-types';
import {
  answeredByOwner,
  DECISION_STATUS_COLORS,
  DECISION_STATUS_LABELS,
  errorMessage,
  formatDecisionTimestamp,
  itemRef,
  userName,
} from '@/lib/pm-decision-display';
import { contentSignature } from '@/lib/pm-decision-revision';
import { TaskStatusBadge } from '../../components/TaskStatusBadge';
import { TaskCommentComposer } from '../../components/TaskCommentComposer';
import { DecisionStatusBadge } from '../components/DecisionStatusBadge';
import { DecisionOptions } from '../components/DecisionOptions';
import { DecisionThread } from '../components/DecisionThread';
import { ActorBadge } from '../components/ActorBadge';
import { useDecisionActions } from '../components/useDecisionActions';

const LBL = 'text-xs font-medium text-gray-500 uppercase tracking-wider';

type UserMap = Map<string, { display_name: string | null; email: string }>;

function LoadingSkeleton() {
  return (
    <div className="max-w-7xl mx-auto animate-pulse">
      <div className="h-8 bg-gray-200 rounded w-64 mb-6" />
      <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
        <div className="lg:col-span-3 space-y-4">
          <div className="h-32 bg-gray-200 rounded" />
          <div className="h-24 bg-gray-200 rounded" />
          <div className="h-48 bg-gray-200 rounded" />
        </div>
        <div className="lg:col-span-2 space-y-4">
          <div className="h-64 bg-gray-200 rounded" />
          <div className="h-32 bg-gray-200 rounded" />
        </div>
      </div>
    </div>
  );
}

function SidebarRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="px-4 py-3">
      <div className={`${LBL} mb-1.5`}>{label}</div>
      {children}
    </div>
  );
}

export default function DecisionDetailPage() {
  return (
    <Suspense fallback={<LoadingSkeleton />}>
      <DecisionDetailContent />
    </Suspense>
  );
}

function DecisionDetailContent() {
  const params = useParams();
  const decisionId = params.id as string;

  const [detail, setDetail] = useState<DecisionDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [users, setUsers] = useState<UserMap>(new Map());

  const loadDetail = useCallback(async () => {
    try {
      const data = await getDecisionDetail(decisionId);
      setDetail(data);
      setError(null);
    } catch (err) {
      setError(errorMessage(err, 'Failed to load decision'));
    } finally {
      setLoading(false);
    }
  }, [decisionId]);

  useEffect(() => {
    loadDetail();
  }, [loadDetail]);

  // Names for answered_by; a miss renders as "unknown user".
  useEffect(() => {
    let live = true;
    listAssignableUsers()
      .then((rows) => {
        if (live) setUsers(new Map(rows.map((u) => [u.id, { display_name: u.display_name, email: u.email }])));
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  const actions = useDecisionActions(decisionId, loadDetail);

  // A refetch that brings different content than the owner was looking at clears
  // the pending pick and shows a notice. An answer of the page's own changes the
  // answer state, not the content, so it does not count.
  const seen = useRef<{ id: string; content: string; answerState: string } | null>(null);
  const { flagContentChanged } = actions;
  useEffect(() => {
    const d = detail?.decision;
    if (!d) return;
    const content = contentSignature(d);
    const answerState = JSON.stringify([d.status, d.answer_choice, d.answer_text]);
    const prev = seen.current;
    seen.current = { id: d.id, content, answerState };
    if (!prev || prev.id !== d.id || prev.content === content) return;
    const before = JSON.parse(prev.content) as unknown[];
    const after = JSON.parse(content) as unknown[];
    const textChanged = JSON.stringify(before.slice(1)) !== JSON.stringify(after.slice(1));
    if (textChanged || prev.answerState === answerState) flagContentChanged();
  }, [detail, flagContentChanged]);

  // Keyed on the content (and the reset token): new content always starts from a
  // cleared pick and an empty Other text.
  const optionsKey = useMemo(() => {
    const d = detail?.decision;
    return d
      ? `${d.id}:${d.status}:${d.answer_choice ?? ''}:${d.answer_text ?? ''}:${contentSignature(d)}:${actions.resetToken}`
      : 'none';
  }, [detail, actions.resetToken]);

  if (loading) return <LoadingSkeleton />;

  if (error || !detail) {
    return (
      <div className="max-w-7xl mx-auto">
        <Link
          href="/dashboard/pm/backlog"
          className="inline-flex items-center gap-1.5 text-sm text-gray-500 hover:text-gray-700 mb-6"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to Backlog
        </Link>
        <div className="bg-white rounded-lg border border-red-200 p-8 text-center">
          <p className="text-red-600 text-sm">{error || 'Decision not found'}</p>
        </div>
      </div>
    );
  }

  const { decision: d, comments, events, related } = detail;
  const itemHref = `/dashboard/pm/tasks/${d.item.id}`;
  const open = d.status === 'open';

  return (
    <div className="max-w-7xl mx-auto">
      {/* Header */}
      <div className="mb-6">
        <Link
          href={itemHref}
          className="inline-flex items-center gap-1.5 text-sm text-gray-500 hover:text-gray-700 mb-3"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to {itemRef(d.item)}
        </Link>
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-sm text-gray-500 font-mono">D-{d.decision_number}</span>
              <span className="text-xs text-gray-400">
                on{' '}
                <Link href={itemHref} className="text-primary-600 hover:text-primary-700 font-medium">
                  {itemRef(d.item)} {d.item.title}
                </Link>
              </span>
            </div>
            <h1 className="text-xl font-bold text-gray-900">{d.title}</h1>
          </div>
          <div className="flex items-center gap-2">
            {open && <span className="text-xs text-amber-700 font-medium">Waiting on you</span>}
            <DecisionStatusBadge status={d.status} />
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
        {/* Left: context, answer, discussion */}
        <div className="lg:col-span-3 space-y-6 min-w-0">
          <div>
            <h3 className="text-sm font-medium text-gray-700 mb-1">Context</h3>
            <div className="text-sm text-gray-700 whitespace-pre-wrap bg-gray-50 rounded-md px-3 py-2 border border-gray-100">
              {d.context || 'No context given.'}
            </div>
          </div>

          <DecisionOptions
            key={optionsKey}
            decision={d}
            onConfirm={actions.answer}
            busy={actions.busy}
            error={actions.error}
            disabledReason={actions.disabledReason}
            notice={actions.notice}
          />

          <div>
            <h3 className="text-sm font-medium text-gray-700 mb-2">Discussion ({d.comment_count})</h3>
            <div className="space-y-3">
              <TaskCommentComposer onSubmit={actions.comment} submitLabel="Send" />
              <DecisionThread comments={comments} events={events} />
            </div>
          </div>
        </div>

        {/* Right: facts, other decisions on the item */}
        <div className="lg:col-span-2 space-y-6 min-w-0">
          <div className="bg-white rounded-lg border border-gray-200 divide-y divide-gray-200">
            <SidebarRow label="Status">
              <div className="flex items-center gap-2">
                <DecisionStatusBadge status={d.status} />
                {open && <span className="text-xs text-amber-700">Waiting on you</span>}
              </div>
            </SidebarRow>
            <SidebarRow label="Linked backlog item">
              <Link href={itemHref} className="block rounded-md border border-gray-200 px-3 py-2 hover:bg-gray-50">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-sm text-primary-600 font-mono">{itemRef(d.item)}</span>
                  <TaskStatusBadge status={d.item.status} />
                </div>
                <div className="text-sm text-gray-700 mt-0.5">{d.item.title}</div>
              </Link>
            </SidebarRow>
            <SidebarRow label="Created by">
              <div className="flex items-center gap-2 text-sm text-gray-700">
                <ActorBadge kind={d.created_by_kind} label={d.created_by_label} />
              </div>
            </SidebarRow>
            <SidebarRow label="Created">
              <div className="text-sm text-gray-700">{formatDecisionTimestamp(d.created_at)}</div>
            </SidebarRow>
            <SidebarRow label="Last activity">
              <div className="text-sm text-gray-700">{formatDecisionTimestamp(d.last_activity_at)}</div>
            </SidebarRow>
            <SidebarRow label="Answered">
              <div className="text-sm text-gray-700" data-testid="answered-row">
                {d.status !== 'answered'
                  ? '-'
                  : answeredByOwner(d)
                    ? `Owner · ${userName(d.answered_by, users)}`
                    : 'Imported'}
              </div>
            </SidebarRow>
            <div className="px-4 py-3">
              <div className={`${LBL} mb-2`}>Other decisions on this item ({related.length})</div>
              {related.length > 0 ? (
                <div className="space-y-0.5">
                  {related.map((o) => (
                    <div key={o.id} className="group flex items-start gap-2 py-1.5">
                      <span className="text-gray-400 mt-0.5 shrink-0">
                        <CircleHelp className="h-3.5 w-3.5" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <Link
                          href={`/dashboard/pm/decisions/${o.id}`}
                          className="block text-sm text-gray-700 hover:text-primary-600 truncate"
                        >
                          <span className="font-mono">D-{o.decision_number}</span> {o.title}
                        </Link>
                        <div className="flex items-center gap-2 mt-0.5">
                          <span
                            className={`inline-flex items-center px-1.5 py-0.5 rounded text-xs font-medium ${DECISION_STATUS_COLORS[o.status]}`}
                          >
                            {DECISION_STATUS_LABELS[o.status]}
                          </span>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-gray-400 py-1">No other decisions</p>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
