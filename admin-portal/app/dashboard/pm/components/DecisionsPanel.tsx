'use client';

/**
 * DecisionsPanel - PM Item Detail Sidebar (BACKLOG-4292)
 *
 * Collapsible section listing the owner decisions tied to this backlog item, with
 * how many are open. Read through pm_list_item_decisions on the signed-in client.
 *
 * Pattern: SupportTicketLinksPanel (collapsible header with count and triangle,
 * mono number, small pill, truncated title at pl-5).
 */

import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { CircleHelp, Loader2 } from 'lucide-react';
import { listItemDecisions } from '@/lib/pm-queries';
import type { ItemDecisionsResponse } from '@/lib/pm-types';
import { loadFailure, type LoadFailure } from '@/lib/pm-decisions/load-failure';
import { waitingCountPhrase, waitingPhrase } from '@/lib/pm-decision-wording';
import { useViewerIsDecisionOwner } from '@/lib/pm-decisions/use-viewer-is-decision-owner';
import { useAuth } from '@/components/providers/AuthProvider';
import { DecisionLoadError } from '../decisions/components/DecisionLoadError';
import { DecisionStatusBadge } from '../decisions/components/DecisionStatusBadge';

interface DecisionsPanelProps {
  itemId: string;
}

export function DecisionsPanel({ itemId }: DecisionsPanelProps) {
  const [expanded, setExpanded] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<LoadFailure | null>(null);
  const [data, setData] = useState<ItemDecisionsResponse | null>(null);
  const { user } = useAuth();
  const viewerId = user?.id ?? null;
  const viewerOwner = useViewerIsDecisionOwner();

  const fetchDecisions = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await listItemDecisions(itemId));
    } catch (err) {
      setError(loadFailure(err));
    } finally {
      setLoading(false);
    }
  }, [itemId]);

  useEffect(() => {
    fetchDecisions();
  }, [fetchDecisions]);

  const decisions = data?.decisions ?? [];
  const waiting = data?.open ?? 0;

  return (
    <div className="px-4 py-3">
      <button
        type="button"
        onClick={() => setExpanded(!expanded)}
        className="flex items-center justify-between w-full text-left"
      >
        <span className="text-xs font-medium text-gray-500 uppercase tracking-wider">
          Decisions ({decisions.length})
          {waiting > 0 && (
            <span className="normal-case tracking-normal text-amber-700 font-medium ml-1">
              · {waitingCountPhrase(viewerOwner, waiting)}
            </span>
          )}
        </span>
        <span className="text-xs text-gray-400">{expanded ? '▲' : '▼'}</span>
      </button>

      {expanded && (
        <div className="mt-2">
          {loading ? (
            <div className="flex items-center gap-2 text-xs text-gray-400 py-1">
              <Loader2 className="h-3 w-3 animate-spin" />
              Loading...
            </div>
          ) : error ? (
            <DecisionLoadError failure={error} onRetry={fetchDecisions} layout="panel" />
          ) : decisions.length === 0 ? (
            <p className="text-xs text-gray-400 py-1">No decisions</p>
          ) : (
            <div className="space-y-1.5">
              {decisions.map((d) => {
                const w = waitingPhrase(d, viewerId, viewerOwner);
                return (
                <div key={d.id} className="py-1.5" data-testid="item-decision-row">
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <CircleHelp className="h-3.5 w-3.5 text-gray-400 shrink-0" />
                    <Link
                      href={`/dashboard/pm/decisions/${d.id}`}
                      className="text-sm text-gray-700 hover:text-primary-600 font-mono"
                    >
                      D-{d.decision_number}
                    </Link>
                    <DecisionStatusBadge status={d.status} />
                    {d.status === 'open' && w && (
                      <span
                        className={`inline-flex items-center gap-1 text-xs font-medium ${w.onViewer ? 'text-amber-700' : 'text-gray-700'}`}
                      >
                        <span className={`h-1.5 w-1.5 rounded-full ${w.onViewer ? 'bg-amber-500' : 'bg-gray-400'}`} />
                        {w.text}
                      </span>
                    )}
                  </div>
                  <Link
                    href={`/dashboard/pm/decisions/${d.id}`}
                    className="block text-sm text-gray-600 hover:text-primary-600 truncate mt-0.5 pl-5"
                  >
                    {d.title}
                  </Link>
                </div>
                );
              })}
            </div>
          )}
          {!loading && !error && (
            <Link
              href={`/dashboard/pm/decisions?item=${encodeURIComponent(itemId)}`}
              className="flex items-center gap-1 text-xs text-primary-600 hover:text-primary-700 font-medium mt-2"
            >
              View in Decisions
            </Link>
          )}
        </div>
      )}
    </div>
  );
}
