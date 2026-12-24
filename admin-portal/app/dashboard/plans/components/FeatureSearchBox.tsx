'use client';

/**
 * FeatureSearchBox - search field above a plan's feature list (BACKLOG-4299).
 */

import { useId, useRef } from 'react';
import { X } from 'lucide-react';
import { SearchInput } from '@keepr/design-system';
import { isFeatureSearchActive } from '@/lib/plan-feature-search';

interface FeatureSearchBoxProps {
  query: string;
  onQueryChange: (query: string) => void;
  shownCount: number;
  totalCount: number;
}

export function FeatureSearchBox({ query, onQueryChange, shownCount, totalCount }: FeatureSearchBoxProps) {
  const inputId = useId();
  const containerRef = useRef<HTMLDivElement>(null);
  const active = isFeatureSearchActive(query);

  const clear = () => {
    onQueryChange('');
    // The clear button unmounts, so hand focus back to the field.
    containerRef.current?.querySelector('input')?.focus();
  };

  return (
    <div ref={containerRef} data-testid="feature-search">
      <label htmlFor={inputId} className="sr-only">
        Search features
      </label>
      <SearchInput
        id={inputId}
        placeholder="Search features"
        value={query}
        onChange={(e) => onQueryChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && query) {
            e.preventDefault();
            clear();
          }
        }}
        // The browser's own clear icon is hidden: the button below replaces it.
        className="min-h-[44px] [&::-webkit-search-cancel-button]:appearance-none"
        trailing={
          query && (
            <button
              type="button"
              aria-label="Clear search"
              onClick={clear}
              className="-mr-3 inline-flex h-11 w-10 items-center justify-center rounded-lg text-gray-500 hover:text-gray-700 focus:outline-none focus:ring-2 focus:ring-primary-500"
            >
              <X className="h-4 w-4" />
            </button>
          )
        }
      />
      {/* Always mounted, so screen readers announce the count when it appears. */}
      <p aria-live="polite" className={active ? 'mt-2 text-xs text-gray-500' : undefined}>
        {active ? `Showing ${shownCount} of ${totalCount} features` : null}
      </p>
    </div>
  );
}
