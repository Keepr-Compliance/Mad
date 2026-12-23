'use client';

/**
 * Decisions list body (BACKLOG-4292): header, search, Cards / Table switch, Expand all
 * / Collapse all, filters, sort, the list, paging.
 *
 * Server side (pm_list_decisions, R:135-188): status, backlog item, who wrote last,
 * search, sort and the page (limit/offset). Cards and Table render the same response
 * in the same order. Client side: only which cards are expanded (keyed by decision id,
 * so it survives re-sorting, filtering and paging) and the layout choice. The item
 * filter's options come from one unfiltered call (sorted by item, up to 500 rows),
 * because no RPC lists the items that have decisions.
 *
 * Every call goes through the signed-in browser client (lib/pm-queries).
 * Saved views (filters only) are kept in this browser: decisionsSavedViews.ts.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, PageHeader } from '@keepr/design-system';
import { SegmentedTabs } from '@keepr/ui';
import { listAssignableUsers, listDecisions } from '@/lib/pm-queries';
import type {
  DecisionActorKind,
  DecisionListResponse,
  DecisionSort,
  DecisionStatus,
  PmDecision,
} from '@/lib/pm-types';
import { useAuth } from '@/components/providers/AuthProvider';
import { errorMessage, itemRef } from '@/lib/pm-decision-display';
import { waitingCountPhrase } from '@/lib/pm-decision-wording';
import { useViewerIsDecisionOwner } from '@/lib/pm-decisions/use-viewer-is-decision-owner';
import type { MultiSelectOption } from '@/components/shared/MultiSelectDropdown';
import { TaskSearchBar } from '../components/TaskSearchBar';
import { DecisionCard } from './components/DecisionCard';
import { DecisionTable } from './components/DecisionTable';
import { DecisionFilters } from './components/DecisionFilters';
import { DecisionUsersContext, type DecisionUserMap } from './components/DecisionUsers';
import { DecisionSavedViews } from './components/DecisionSavedViews';
import { sanitizeViewFilters } from './decisionsSavedViews';
import {
  DECISIONS_LIST_PANEL_ID,
  DECISIONS_VIEW_PARAM,
  decisionsViewCookie,
  parseDecisionsListView,
  type DecisionsListView,
} from './decisionsListView';

export const DECISIONS_PAGE_SIZE = 50;
/** pm_list_decisions accepts at most 500 (R:159). */
const ITEM_OPTIONS_LIMIT = 500;

const VIEW_ITEMS = [
  { value: 'cards', label: 'Cards' },
  { value: 'table', label: 'Table' },
];

const BAR_BUTTON =
  'inline-flex items-center px-3 py-1.5 text-sm font-medium text-gray-700 bg-white border border-gray-300 rounded-md hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-primary-500';

interface DecisionsListProps {
  initialView: DecisionsListView;
  /** ?item=<uuid>: preselects the backlog item filter (the item page's "View in Decisions"). */
  initialItemIds?: string[];
}

export function DecisionsList({ initialView, initialItemIds = [] }: DecisionsListProps) {
  const { user } = useAuth();
  const viewerId = user?.id ?? null;
  const viewerOwner = useViewerIsDecisionOwner();
  const [view, setView] = useState<DecisionsListView>(initialView);
  const [statuses, setStatuses] = useState<DecisionStatus[]>([]);
  const [itemIds, setItemIds] = useState<string[]>(initialItemIds);
  const [lastBy, setLastBy] = useState<DecisionActorKind[]>([]);
  const [search, setSearch] = useState('');
  const [sort, setSort] = useState<DecisionSort>('default');
  const [page, setPage] = useState(1);

  const [data, setData] = useState<DecisionListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [allTotal, setAllTotal] = useState<number | null>(null);
  const [itemOptions, setItemOptions] = useState<MultiSelectOption[]>([]);
  // True when the unfiltered call (limit 500) matched more decisions than it returned.
  const [itemOptionsCapped, setItemOptionsCapped] = useState(false);
  const [users, setUsers] = useState<DecisionUserMap>(new Map());

  // Only the newest request may write the list (a slow older answer is dropped).
  const requestSeq = useRef(0);

  const params = useMemo(
    () => ({
      status: statuses,
      itemIds,
      lastBy,
      search,
      sort,
      limit: DECISIONS_PAGE_SIZE,
      offset: (page - 1) * DECISIONS_PAGE_SIZE,
    }),
    [statuses, itemIds, lastBy, search, sort, page]
  );

  const load = useCallback(async () => {
    const seq = ++requestSeq.current;
    try {
      const r = await listDecisions(params);
      if (seq !== requestSeq.current) return;
      setData(r);
      setError(null);
    } catch (err) {
      if (seq !== requestSeq.current) return;
      setError(errorMessage(err, 'Failed to load decisions'));
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, [params]);

  useEffect(() => {
    load();
  }, [load]);

  // Item filter options and the unfiltered total, once.
  useEffect(() => {
    let live = true;
    listDecisions({ sort: 'item', limit: ITEM_OPTIONS_LIMIT })
      .then((r) => {
        if (!live) return;
        setAllTotal(r.total);
        setItemOptionsCapped(r.total > r.decisions.length);
        const seen = new Map<string, string>();
        for (const d of r.decisions) seen.set(d.item.id, `${itemRef(d.item)} ${d.item.title}`);
        setItemOptions(Array.from(seen, ([value, label]) => ({ value, label })));
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  // Names for internal users; a miss renders as "unknown user".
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

  const resetPage = () => setPage(1);

  // TaskSearchBar calls this on every render with its debounced text: change the page
  // only when the text really changed.
  const searchRef = useRef('');
  const onSearch = useCallback((q: string) => {
    if (q === searchRef.current) return;
    searchRef.current = q;
    setSearch(q);
    setPage(1);
  }, []);

  const onViewChange = (value: string) => {
    const next = parseDecisionsListView(value);
    if (!next) return;
    setView(next);
    document.cookie = decisionsViewCookie(next);
    const url = new URL(window.location.href);
    url.searchParams.set(DECISIONS_VIEW_PARAM, next);
    window.history.replaceState(null, '', url);
  };

  const toggle = useCallback((id: string) => {
    setExpanded((prev) => ({ ...prev, [id]: !prev[id] }));
  }, []);

  // A saved answer: show what the database returned in that row right away.
  const applyAnswered = useCallback((saved: PmDecision) => {
    setData((prev) =>
      prev ? { ...prev, decisions: prev.decisions.map((d) => (d.id === saved.id ? { ...d, ...saved } : d)) } : prev
    );
  }, []);

  const decisions = data?.decisions ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / DECISIONS_PAGE_SIZE));
  const first = total === 0 ? 0 : (page - 1) * DECISIONS_PAGE_SIZE + 1;
  const last = Math.min(page * DECISIONS_PAGE_SIZE, total);

  const cardList = (
    <div className="max-w-[860px] space-y-4">
      {decisions.map((d) => (
        <DecisionCard
          key={d.id}
          decision={d}
          expanded={!!expanded[d.id]}
          viewerId={viewerId}
          viewerOwner={viewerOwner}
          onToggle={toggle}
          onChanged={load}
          onAnswered={applyAnswered}
        />
      ))}
    </div>
  );
  return (
    <DecisionUsersContext.Provider value={users}>
      <div className="max-w-7xl mx-auto">
        <PageHeader
          title="Decisions"
          subtitle={
            allTotal === null && !data
              ? undefined
              : `${allTotal ?? total} decisions · ${waitingCountPhrase(viewerOwner, data?.open ?? 0)}`
          }
        />

        <div className="flex items-center gap-x-4 gap-y-2 mb-4 flex-wrap">
          <div className="flex-1 min-w-[200px]">
            <TaskSearchBar placeholder="Search decisions..." onSearch={onSearch} />
          </div>
          <DecisionSavedViews
            userId={viewerId}
            currentFilters={{ statuses, itemIds, lastBy }}
            onLoadView={(view) => {
              const f = sanitizeViewFilters(view);
              setStatuses(f.statuses);
              setItemIds(f.itemIds);
              setLastBy(f.lastBy);
              resetPage();
            }}
          />
        </div>

        <div className="mb-4 flex items-center justify-between gap-3 flex-wrap">
          {/* Narrow screens (below md, where the table already stacks) show cards only: no selector. */}
          <div data-testid="view-selector" className="hidden md:block">
            <SegmentedTabs
              items={VIEW_ITEMS}
              value={view}
              onValueChange={onViewChange}
              ariaLabel="List view"
              panelId={DECISIONS_LIST_PANEL_ID}
              className="inline-flex"
            />
          </div>
          {view === 'cards' && (
            <div className="flex items-center gap-2">
              <button
                type="button"
                className={BAR_BUTTON}
                onClick={() =>
                  setExpanded((prev) => {
                    const next = { ...prev };
                    for (const d of decisions) next[d.id] = true;
                    return next;
                  })
                }
              >
                Expand all
              </button>
              <button
                type="button"
                className={BAR_BUTTON}
                onClick={() =>
                  setExpanded((prev) => {
                    const next = { ...prev };
                    for (const d of decisions) next[d.id] = false;
                    return next;
                  })
                }
              >
                Collapse all
              </button>
            </div>
          )}
        </div>

        <div className="mb-4">
          <DecisionFilters
            statuses={statuses}
            itemIds={itemIds}
            lastBy={lastBy}
            sort={sort}
            itemOptions={itemOptions}
            onStatusesChange={(v) => {
              setStatuses(v);
              resetPage();
            }}
            onItemIdsChange={(v) => {
              setItemIds(v);
              resetPage();
            }}
            onLastByChange={(v) => {
              setLastBy(v);
              resetPage();
            }}
            onSortChange={(v) => {
              setSort(v);
              resetPage();
            }}
          />
          {itemOptionsCapped && (
            <p data-testid="item-filter-cap-note" className="mt-1.5 text-xs text-gray-500">
              Showing items from the first {ITEM_OPTIONS_LIMIT} decisions
            </p>
          )}
        </div>

        <div id={DECISIONS_LIST_PANEL_ID} role="tabpanel" data-view={view}>
          {loading && !data ? (
            <div className="bg-white rounded-lg border border-gray-200 p-12 text-center">
              <p className="text-gray-500 text-sm">Loading...</p>
            </div>
          ) : error && !data ? (
            <div className="bg-white rounded-lg border border-red-200 p-8 text-center">
              <p className="text-red-600 text-sm">{error}</p>
            </div>
          ) : (
            <>
              {error && (
                <div role="alert" className="mb-4 bg-red-50 border border-red-200 rounded-md px-3 py-2 text-sm text-red-700">
                  Could not refresh the list: {error}
                </div>
              )}
              {decisions.length === 0 ? (
                <div className="bg-white rounded-lg border border-gray-200 p-12 text-center">
                  <p className="text-gray-500 text-sm">No decisions found.</p>
                </div>
              ) : view === 'cards' ? (
                cardList
              ) : (
                <>
                  {/* Table preference on a narrow screen: cards (the stored preference is untouched). */}
                  <div data-testid="narrow-cards" className="md:hidden">
                    {cardList}
                  </div>
                  <div data-testid="wide-table" className="hidden md:block">
                    <DecisionTable
                      decisions={decisions}
                      sort={sort}
                      onSort={(s) => {
                        setSort(s);
                        resetPage();
                      }}
                    />
                  </div>
                </>
              )}
              {total > 0 && (
                <div className="mt-3 flex items-center justify-between gap-3 flex-wrap">
                  <p className="text-sm text-gray-500">
                    Showing {first}-{last} of {total}
                  </p>
                  {totalPages > 1 && (
                    <div className="flex items-center gap-2">
                      <Button variant="secondary" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                        Prev
                      </Button>
                      <span className="text-sm text-gray-500">
                        Page {page} of {totalPages}
                      </span>
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={page >= totalPages}
                        onClick={() => setPage(page + 1)}
                      >
                        Next
                      </Button>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </DecisionUsersContext.Provider>
  );
}
