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
 *
 * Below md the controls are the phone kit toolbar (DecisionPhoneFilters); from md up the
 * desktop rows. CSS hides one of the two; both read and write the state held here.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, PageHeader } from '@keepr/design-system';
import { SegmentedTabs } from '@keepr/ui';
import { listAssignableUsers, listDecisions } from '@/lib/pm-queries';
import { readWhenSignedIn } from '@/lib/supabase/signedInCall';
import type {
  DecisionActorKind,
  DecisionListResponse,
  DecisionSort,
  DecisionStatus,
  PmDecision,
} from '@/lib/pm-types';
import { useAuth } from '@/components/providers/AuthProvider';
import { itemRef } from '@/lib/pm-decision-display';
import { waitingCountPhrase } from '@/lib/pm-decision-wording';
import { loadFailure, type LoadFailure } from '@/lib/pm-decisions/load-failure';
import { useViewerIsDecisionOwner } from '@/lib/pm-decisions/use-viewer-is-decision-owner';
import type { MultiSelectOption } from '@/components/shared/MultiSelectDropdown';
import { TaskSearchBar } from '../components/TaskSearchBar';
import { DecisionCard } from './components/DecisionCard';
import { DecisionTable } from './components/DecisionTable';
import { DecisionFilters } from './components/DecisionFilters';
import { DecisionLoadError } from './components/DecisionLoadError';
import { DecisionPhoneFilters } from './components/DecisionPhoneFilters';
import { DecisionUsersContext, type DecisionUserMap } from './components/DecisionUsers';
import { DecisionSavedViews } from './components/DecisionSavedViews';
import { sanitizeViewFilters, type DecisionSavedView } from './decisionsSavedViews';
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
  // The text in the search box, shared by the desktop bar and the phone field. The desktop
  // bar (always mounted, hidden below md) debounces it into `search`.
  const [searchText, setSearchText] = useState('');
  const [sort, setSort] = useState<DecisionSort>('default');
  const [page, setPage] = useState(1);

  const [data, setData] = useState<DecisionListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<LoadFailure | null>(null);
  /** Bumped by "Try again": every read of the page runs again. */
  const [attempt, setAttempt] = useState(0);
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
      setError(loadFailure(err));
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, [params]);

  useEffect(() => {
    load();
  }, [load, attempt]);

  const retry = () => {
    setLoading(true);
    setError(null);
    setAttempt((n) => n + 1);
  };

  // Item filter options and the unfiltered total, once (and again on "Try again").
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
  }, [attempt]);

  // Names for internal users; a miss renders as "unknown user".
  useEffect(() => {
    let live = true;
    readWhenSignedIn(listAssignableUsers)
      .then((rows) => {
        if (live) setUsers(new Map(rows.map((u) => [u.id, { display_name: u.display_name, email: u.email }])));
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [attempt]);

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

  const setAllExpanded = (open: boolean) =>
    setExpanded((prev) => {
      const next = { ...prev };
      for (const d of decisions) next[d.id] = open;
      return next;
    });
  const allExpanded = decisions.length > 0 && decisions.every((d) => expanded[d.id]);

  const expandButtons = (
    <div className="flex items-center gap-2">
      <button type="button" className={BAR_BUTTON} onClick={() => setAllExpanded(true)}>
        Expand all
      </button>
      <button type="button" className={BAR_BUTTON} onClick={() => setAllExpanded(false)}>
        Collapse all
      </button>
    </div>
  );

  const onStatusesChange = (v: DecisionStatus[]) => {
    setStatuses(v);
    resetPage();
  };
  const onItemIdsChange = (v: string[]) => {
    setItemIds(v);
    resetPage();
  };
  const onLastByChange = (v: DecisionActorKind[]) => {
    setLastBy(v);
    resetPage();
  };
  const onSortChange = (v: DecisionSort) => {
    setSort(v);
    resetPage();
  };
  const savedViewsProps = {
    userId: viewerId,
    currentFilters: { statuses, itemIds, lastBy },
    onLoadView: (v: DecisionSavedView) => {
      const f = sanitizeViewFilters(v);
      setStatuses(f.statuses);
      setItemIds(f.itemIds);
      setLastBy(f.lastBy);
      resetPage();
    },
  };
  const itemCapNote = itemOptionsCapped ? `Showing items from the first ${ITEM_OPTIONS_LIMIT} decisions` : null;

  // Full content width, one card per row (as the table). Long prose is capped inside the card.
  const cardList = (
    <div data-testid="card-list" className="space-y-4">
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

        {/* Below md: the phone kit toolbar. From md up: the desktop controls. Same state. */}
        <div data-testid="phone-toolbar" className="md:hidden mb-3">
          <DecisionPhoneFilters
            searchText={searchText}
            onSearchTextChange={setSearchText}
            statuses={statuses}
            itemIds={itemIds}
            lastBy={lastBy}
            sort={sort}
            itemOptions={itemOptions}
            itemOptionsNote={itemCapNote}
            onStatusesChange={onStatusesChange}
            onItemIdsChange={onItemIdsChange}
            onLastByChange={onLastByChange}
            onSortChange={onSortChange}
            shown={decisions.length}
            total={total}
            savedViews={<DecisionSavedViews {...savedViewsProps} compact panelId="decision-saved-views-panel-phone" />}
            allExpanded={allExpanded}
            onExpandAll={() => setAllExpanded(true)}
            onCollapseAll={() => setAllExpanded(false)}
          />
        </div>

        <div data-testid="desktop-toolbar" className="hidden md:block">
          <div className="flex items-center gap-x-4 gap-y-2 mb-4 flex-wrap">
            <div className="flex-1 min-w-[200px]">
              <TaskSearchBar
                placeholder="Search decisions..."
                onSearch={onSearch}
                value={searchText}
                onValueChange={setSearchText}
              />
            </div>
            <DecisionSavedViews {...savedViewsProps} />
          </div>

          <div className="mb-4 flex items-center justify-between gap-3 flex-wrap">
            {/* Narrow screens show cards only: no selector (the whole block is also hidden below md). */}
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
            {view === 'cards' && expandButtons}
          </div>

          <div className="mb-4">
            <DecisionFilters
              statuses={statuses}
              itemIds={itemIds}
              lastBy={lastBy}
              sort={sort}
              itemOptions={itemOptions}
              onStatusesChange={onStatusesChange}
              onItemIdsChange={onItemIdsChange}
              onLastByChange={onLastByChange}
              onSortChange={onSortChange}
            />
            {itemCapNote && (
              <p data-testid="item-filter-cap-note" className="mt-1.5 text-xs text-gray-500">
                {itemCapNote}
              </p>
            )}
          </div>
        </div>

        <div id={DECISIONS_LIST_PANEL_ID} role="tabpanel" data-view={view}>
          {loading && !data ? (
            <div className="bg-white rounded-lg border border-gray-200 p-12 text-center">
              <p className="text-gray-500 text-sm">Loading...</p>
            </div>
          ) : error && !data ? (
            <DecisionLoadError failure={error} onRetry={retry} layout="page" />
          ) : (
            <>
              {error && <DecisionLoadError failure={error} onRetry={retry} layout="banner" />}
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
                    <DecisionTable decisions={decisions} sort={sort} onSort={onSortChange} />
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
