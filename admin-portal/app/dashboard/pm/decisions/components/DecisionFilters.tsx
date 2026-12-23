'use client';

/**
 * DecisionFilters - the filter row of the decisions list (BACKLOG-4292), TaskFilters'
 * markup with MultiSelectDropdown: status, backlog item, who wrote last, and the sort.
 * Shared by the Cards and Table views; every value maps to a pm_list_decisions parameter.
 *
 * "Last written by" offers Owner and Others: the database records a signed-in
 * non-owner as kind agent, so "agent" means "not the owner".
 */

import { Filter, X } from 'lucide-react';
import { MultiSelectDropdown, type MultiSelectOption } from '@/components/shared/MultiSelectDropdown';
import type { DecisionActorKind, DecisionSort, DecisionStatus } from '@/lib/pm-types';

export const SORT_OPTIONS: { value: DecisionSort; label: string }[] = [
  { value: 'default', label: 'Open first, then last activity' },
  { value: 'activity', label: 'Last activity' },
  { value: 'number', label: 'Number (newest first)' },
  { value: 'item', label: 'Backlog item' },
];

export const STATUS_OPTIONS: MultiSelectOption[] = [
  { value: 'open', label: 'Open' },
  { value: 'answered', label: 'Answered' },
  { value: 'withdrawn', label: 'Withdrawn' },
];

export const LAST_BY_OPTIONS: MultiSelectOption[] = [
  { value: 'owner', label: 'Owner' },
  { value: 'agent', label: 'Others' },
];

interface DecisionFiltersProps {
  statuses: DecisionStatus[];
  itemIds: string[];
  lastBy: DecisionActorKind[];
  sort: DecisionSort;
  itemOptions: MultiSelectOption[];
  onStatusesChange: (v: DecisionStatus[]) => void;
  onItemIdsChange: (v: string[]) => void;
  onLastByChange: (v: DecisionActorKind[]) => void;
  onSortChange: (v: DecisionSort) => void;
}

export function DecisionFilters({
  statuses,
  itemIds,
  lastBy,
  sort,
  itemOptions,
  onStatusesChange,
  onItemIdsChange,
  onLastByChange,
  onSortChange,
}: DecisionFiltersProps) {
  const hasFilters = statuses.length > 0 || itemIds.length > 0 || lastBy.length > 0;
  return (
    <div className="flex items-center gap-3 flex-wrap">
      <div className="flex items-center gap-1.5 text-gray-500">
        <Filter className="h-4 w-4" />
        <span className="text-sm font-medium">Filters</span>
      </div>
      <MultiSelectDropdown
        label="All Statuses"
        options={STATUS_OPTIONS}
        selected={statuses}
        onChange={(v) => onStatusesChange(v as DecisionStatus[])}
      />
      <MultiSelectDropdown
        label="All Backlog Items"
        options={itemOptions}
        selected={itemIds}
        onChange={onItemIdsChange}
        className="max-w-[220px]"
      />
      <MultiSelectDropdown
        label="Last written by"
        options={LAST_BY_OPTIONS}
        selected={lastBy}
        onChange={(v) => onLastByChange(v as DecisionActorKind[])}
      />
      <label className="flex items-center gap-1.5 text-sm text-gray-500">
        <span className="font-medium">Sort</span>
        <select
          aria-label="Sort"
          value={sort}
          onChange={(e) => onSortChange(e.target.value as DecisionSort)}
          className="text-sm text-gray-700 border border-gray-300 rounded-md px-3 py-1.5 bg-white focus:outline-none focus:ring-2 focus:ring-primary-500"
        >
          {SORT_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </label>
      {hasFilters && (
        <button
          type="button"
          onClick={() => {
            onStatusesChange([]);
            onItemIdsChange([]);
            onLastByChange([]);
          }}
          className="inline-flex items-center gap-1 text-sm text-gray-500 hover:text-gray-700"
        >
          <X className="h-3.5 w-3.5" />
          Clear
        </button>
      )}
    </div>
  );
}
