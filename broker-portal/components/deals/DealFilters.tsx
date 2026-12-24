'use client';

/**
 * My deals (BACKLOG-4295): address search and status filter, laid out as on Submissions: the shared filter card from md
 * up; below md the phone kit's search field and a filter button with its sheet. The URL is the only state. A search is
 * sent on Enter (or when cleared), not while typing: every send is a read, and two at once answer `busy`.
 */

import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { BottomSheet, FilterSelectButton, SearchField } from '@keepr/ui';
import ListFilterCard from '@/components/ui/ListFilterCard';
import { DEALS_BASE, DEAL_STATUSES, parseSearch, withQuery } from '@/lib/deals/listUrl';
import { DEALS_TEXT } from '@/lib/deals/text';
import { FILTER_WORDS } from '@/lib/submissions/listWords';

export function DealFilters({ status, search }: { status: string | null; search: string | null }) {
  const router = useRouter();
  const [text, setText] = useState(search ?? '');
  const [open, setOpen] = useState(false);
  useEffect(() => setText(search ?? ''), [search]);

  const go = (nextStatus: string | null, nextSearch: string | null) => {
    if (nextStatus !== status || nextSearch !== search) {
      router.push(withQuery(DEALS_BASE, { status: nextStatus, search: nextSearch }));
    }
  };
  const submit = () => go(status, parseSearch(text));
  const change = (value: string) => {
    setText(value);
    if (value === '') go(status, null);
  };
  const statuses = [{ value: '', label: FILTER_WORDS.all }, ...DEAL_STATUSES.map((s) => ({ value: s as string, label: DEALS_TEXT.status[s] }))];
  const current = status ?? '';

  return (
    <>
      <div className="max-md:hidden">
        <ListFilterCard
          search={{
            id: 'deals-search-desktop',
            label: DEALS_TEXT.search,
            placeholder: DEALS_TEXT.search,
            value: text,
            onChange: change,
            onSubmit: submit,
          }}
          filters={[
            {
              id: 'deals-status-desktop',
              label: FILTER_WORDS.filterByStatus,
              value: current,
              onChange: (v) => go(v || null, parseSearch(text)),
              options: statuses.map((s) => (s.value ? s : { ...s, label: FILTER_WORDS.allStatuses })),
            },
          ]}
        />
      </div>
      <div className="space-y-2 md:hidden">
        <form
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <SearchField label={DEALS_TEXT.search} placeholder={DEALS_TEXT.search} value={text} onChange={change} onClear={() => change('')} />
        </form>
        <FilterSelectButton
          className="w-full"
          label={FILTER_WORDS.status}
          value={statuses.find((s) => s.value === current)?.label ?? current}
          active={current !== ''}
          expanded={open}
          onClick={() => setOpen(true)}
        />
        <BottomSheet open={open} onOpenChange={setOpen} title={FILTER_WORDS.status}>
          <div className="flex flex-wrap gap-2">
            {statuses.map((s) => (
              <button
                key={s.value || 'all'}
                type="button"
                aria-pressed={current === s.value}
                onClick={() => {
                  setOpen(false);
                  go(s.value || null, parseSearch(text));
                }}
                className={`min-h-11 rounded-full border px-3.5 text-sm font-semibold ${
                  current === s.value ? 'border-primary-600 bg-primary-50 text-primary-800' : 'border-gray-300 bg-white text-gray-700'
                }`}
              >
                {s.label}
              </button>
            ))}
          </div>
        </BottomSheet>
      </div>
    </>
  );
}
