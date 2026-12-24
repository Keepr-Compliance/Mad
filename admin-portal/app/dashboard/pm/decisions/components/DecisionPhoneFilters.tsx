'use client';

/**
 * DecisionPhoneFilters - the decisions list toolbar below md (BACKLOG-4292), built from the
 * phone kit in @keepr/ui, as broker Users / Submissions do:
 *   row 1: search (the same text as the desktop search bar);
 *   row 2: Status, Filters (Last written by + Backlog items, with how many of the two are
 *          active) and the sort button, each opening a bottom sheet;
 *   row 3: the count, Saved views and one Expand all / Collapse all control.
 * Presentation only: every value and handler belongs to DecisionsList, the same ones the
 * desktop controls use. A sheet toggle applies at once, as the desktop dropdowns do.
 * The page hides this from md up (`md:hidden`).
 */

import { useState, type ReactNode } from 'react';
import { ChevronsDownUp, ChevronsUpDown } from 'lucide-react';
import { BottomSheet, DropdownOptions, PhoneFilterBar, PhoneResultsRow, PhoneSortButton } from '@keepr/ui';
import type { MultiSelectOption } from '@/components/shared/MultiSelectDropdown';
import type { DecisionActorKind, DecisionSort, DecisionStatus } from '@/lib/pm-types';
import { LAST_BY_OPTIONS, SORT_OPTIONS, STATUS_OPTIONS } from './DecisionFilters';

type Sheet = 'status' | 'filters' | 'sort' | null;

interface DecisionPhoneFiltersProps {
  searchText: string;
  onSearchTextChange: (value: string) => void;
  statuses: DecisionStatus[];
  itemIds: string[];
  lastBy: DecisionActorKind[];
  sort: DecisionSort;
  itemOptions: MultiSelectOption[];
  /** The item options came from a capped call: says so in the Filters sheet. */
  itemOptionsNote?: string | null;
  onStatusesChange: (v: DecisionStatus[]) => void;
  onItemIdsChange: (v: string[]) => void;
  onLastByChange: (v: DecisionActorKind[]) => void;
  onSortChange: (v: DecisionSort) => void;
  /** Decisions on this page and all that match. */
  shown: number;
  total: number;
  /** The Saved views menu (compact), rendered by the list. */
  savedViews?: ReactNode;
  /** Every listed card is expanded. */
  allExpanded: boolean;
  onExpandAll: () => void;
  onCollapseAll: () => void;
}

/** How many of the two filters in the Filters sheet are set (0-2). */
export function activeSheetFilterCount(itemIds: readonly string[], lastBy: readonly string[]): number {
  return (itemIds.length > 0 ? 1 : 0) + (lastBy.length > 0 ? 1 : 0);
}

function statusValue(statuses: readonly string[]): string {
  if (statuses.length === 0) return 'All';
  if (statuses.length === 1) return STATUS_OPTIONS.find((o) => o.value === statuses[0])?.label ?? statuses[0];
  return `${statuses.length} selected`;
}

const SECTION_TITLE = 'mb-2 text-sm font-semibold text-gray-900';
const DONE =
  'flex min-h-12 w-full items-center justify-center rounded-lg bg-primary-600 text-base font-semibold text-white';
const CLEAR = 'min-h-11 px-2 text-sm font-semibold text-primary-700';

export function DecisionPhoneFilters(p: DecisionPhoneFiltersProps) {
  const [sheet, setSheet] = useState<Sheet>(null);
  const close = () => setSheet(null);
  const filterCount = activeSheetFilterCount(p.itemIds, p.lastBy);
  const sortLabel = SORT_OPTIONS.find((o) => o.value === p.sort)?.label ?? p.sort;
  const done = (
    <button type="button" onClick={close} className={DONE}>
      Done
    </button>
  );

  const expandToggle =
    p.shown > 0 ? (
      <button
        type="button"
        data-testid="phone-expand-toggle"
        aria-label={p.allExpanded ? 'Collapse all cards' : 'Expand all cards'}
        onClick={p.allExpanded ? p.onCollapseAll : p.onExpandAll}
        className="inline-flex h-11 items-center gap-1.5 rounded-md border border-gray-300 bg-white px-3 text-sm font-medium text-gray-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
      >
        {p.allExpanded ? (
          <ChevronsDownUp className="h-4 w-4" aria-hidden="true" />
        ) : (
          <ChevronsUpDown className="h-4 w-4" aria-hidden="true" />
        )}
        {p.allExpanded ? 'Collapse all' : 'Expand all'}
      </button>
    ) : null;

  return (
    <PhoneFilterBar
      search={{
        id: 'decision-search-phone',
        label: 'Search decisions',
        placeholder: 'Search decisions...',
        value: p.searchText,
        onChange: p.onSearchTextChange,
        onClear: () => p.onSearchTextChange(''),
      }}
      filters={[
        {
          label: 'Status',
          value: statusValue(p.statuses),
          active: p.statuses.length > 0,
          expanded: sheet === 'status',
          onClick: () => setSheet('status'),
        },
        {
          label: 'Filters',
          value: filterCount === 0 ? 'None' : `${filterCount} active`,
          active: filterCount > 0,
          expanded: sheet === 'filters',
          onClick: () => setSheet('filters'),
        },
      ]}
      trailing={
        <PhoneSortButton
          label={`Sort: ${sortLabel}`}
          active={p.sort !== 'default'}
          expanded={sheet === 'sort'}
          onClick={() => setSheet('sort')}
        />
      }
      results={
        <PhoneResultsRow
          shown={p.shown}
          total={p.total}
          noun="decision"
          action={
            p.savedViews || expandToggle ? (
              <>
                {/* Saved views rightmost: its panel is anchored to the right edge. */}
                {expandToggle}
                {p.savedViews}
              </>
            ) : null
          }
        />
      }
    >
      <BottomSheet
        open={sheet === 'status'}
        onOpenChange={(o) => !o && close()}
        title="Status"
        primaryAction={done}
      >
        <DropdownOptions
          mode="multi"
          ariaLabel="Status"
          searchable={false}
          size="comfortable"
          options={STATUS_OPTIONS}
          value={p.statuses}
          onChange={(v) => p.onStatusesChange(v as DecisionStatus[])}
        />
      </BottomSheet>

      <BottomSheet
        open={sheet === 'filters'}
        onOpenChange={(o) => !o && close()}
        title="Filters"
        fixedHeight
        headerAction={
          filterCount > 0 ? (
            <button
              type="button"
              className={CLEAR}
              onClick={() => {
                p.onItemIdsChange([]);
                p.onLastByChange([]);
              }}
            >
              Clear
            </button>
          ) : undefined
        }
        primaryAction={done}
      >
        <section aria-label="Last written by">
          <h3 className={SECTION_TITLE}>Last written by</h3>
          <DropdownOptions
            mode="multi"
            ariaLabel="Last written by"
            searchable={false}
            size="comfortable"
            options={LAST_BY_OPTIONS}
            value={p.lastBy}
            onChange={(v) => p.onLastByChange(v as DecisionActorKind[])}
          />
        </section>
        <section aria-label="Backlog items" className="mt-5">
          <h3 className={SECTION_TITLE}>Backlog items</h3>
          <DropdownOptions
            mode="multi"
            ariaLabel="Backlog items"
            searchPlaceholder="Search items..."
            size="comfortable"
            options={p.itemOptions}
            value={p.itemIds}
            onChange={p.onItemIdsChange}
          />
          {p.itemOptionsNote ? <p className="mt-1.5 text-xs text-gray-500">{p.itemOptionsNote}</p> : null}
        </section>
      </BottomSheet>

      <BottomSheet open={sheet === 'sort'} onOpenChange={(o) => !o && close()} title="Sort by">
        <fieldset className="divide-y divide-gray-100 overflow-hidden rounded-lg border border-gray-200">
          <legend className="sr-only">Sort by</legend>
          {SORT_OPTIONS.map((o) => {
            const checked = p.sort === o.value;
            return (
              <label
                key={o.value}
                className={`flex min-h-12 items-center gap-3 px-3 text-base text-gray-900 ${checked ? 'bg-primary-50' : 'bg-white'}`}
              >
                <input
                  type="radio"
                  name="decisions-sort"
                  value={o.value}
                  checked={checked}
                  aria-label={o.label}
                  onChange={() => {
                    p.onSortChange(o.value);
                    close();
                  }}
                  className="h-5 w-5 accent-primary-600"
                />
                <span className="flex-1">{o.label}</span>
              </label>
            );
          })}
        </fieldset>
      </BottomSheet>
    </PhoneFilterBar>
  );
}
