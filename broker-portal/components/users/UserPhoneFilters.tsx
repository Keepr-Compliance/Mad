'use client';

/**
 * Users phone filters (below md) — BACKLOG-3904.
 *
 * The shared phone bar (search + Role / Status buttons) and results row
 * ("Showing X of Y users", Invite user, Clear filters) from @keepr/ui, with a
 * bottom sheet per filter. State stays in UserListClient; this only presents it.
 * The filters and their options are the desktop ones (UserSearchFilter).
 *
 * BACKLOG-4293: PhoneFilterBar holds two named filters, so the Group filter is
 * the kit's FilterButton in the bar's square `trailing` slot, with the same
 * bottom sheet. No side padding: the count and the icon must fit 44px.
 */

import { useState, type ReactNode } from 'react';
import { Plus } from 'lucide-react';
import { BottomSheet, Button, FilterButton, PhoneClearFilters, PhoneFilterBar, PhoneResultsRow } from '@keepr/ui';
import { ROLE_LABELS, LICENSE_STATUS_LABELS } from '@/lib/types/users';
import { GROUP_TEXT } from '@/lib/groups/texts';

export const ROLE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'all', label: 'All Roles' },
  ...Object.entries(ROLE_LABELS).map(([value, label]) => ({ value, label })),
];

export const STATUS_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'all', label: 'All Statuses' },
  ...Object.entries(LICENSE_STATUS_LABELS).map(([value, label]) => ({ value, label })),
];

interface Props {
  searchQuery: string;
  onSearchChange: (value: string) => void;
  roleFilter: string;
  onRoleChange: (value: string) => void;
  statusFilter: string;
  onStatusChange: (value: string) => void;
  /** Members matching (X) and all members (Y). */
  shown: number;
  total: number;
  /** Members that would match a role, status and group, with the search applied. */
  countFor: (role: string, status: string, group?: string) => number;
  /** BACKLOG-4293: present when the brokerage has an active group. */
  group?: { value: string; onChange: (value: string) => void; options: Array<{ value: string; label: string }> };
  hasFilters: boolean;
  onClearAll: () => void;
  /** Present only when the viewer may invite. */
  onInvite?: () => void;
}

function usersText(n: number): string {
  return `${n} user${n === 1 ? '' : 's'}`;
}

type Sheet = 'role' | 'status' | 'group';

export default function UserPhoneFilters(p: Props) {
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [pending, setPending] = useState('all');

  const group = p.group?.value ?? 'all';

  function open(which: Sheet) {
    setPending(which === 'role' ? p.roleFilter : which === 'status' ? p.statusFilter : group);
    setSheet(which);
  }

  const options = sheet === 'status' ? STATUS_OPTIONS : sheet === 'group' ? (p.group?.options ?? []) : ROLE_OPTIONS;
  const sheetTitle = sheet === 'status' ? 'Status' : sheet === 'group' ? GROUP_TEXT.column : 'Role';
  const countIn = (value: string) =>
    sheet === 'role'
      ? p.countFor(value, p.statusFilter, group)
      : sheet === 'group'
        ? p.countFor(p.roleFilter, p.statusFilter, value)
        : p.countFor(p.roleFilter, value, group);
  const label = (opts: typeof ROLE_OPTIONS, v: string) => opts.find((o) => o.value === v)?.label ?? v;

  const action: ReactNode = (
    <>
      {p.hasFilters ? <PhoneClearFilters onClick={p.onClearAll} /> : null}
      {p.onInvite ? (
        <Button onClick={p.onInvite} className="h-11 px-3">
          <Plus className="h-4 w-4" />
          Invite user
        </Button>
      ) : null}
    </>
  );

  return (
    <PhoneFilterBar
      className="md:hidden"
      search={{
        id: 'user-search-phone',
        label: 'Search users',
        placeholder: 'Search by name or email...',
        value: p.searchQuery,
        onChange: p.onSearchChange,
        onClear: () => p.onSearchChange(''),
      }}
      filters={[
        {
          label: 'Role',
          value: label(ROLE_OPTIONS, p.roleFilter),
          active: p.roleFilter !== 'all',
          expanded: sheet === 'role',
          onClick: () => open('role'),
        },
        {
          label: 'Status',
          value: label(STATUS_OPTIONS, p.statusFilter),
          active: p.statusFilter !== 'all',
          expanded: sheet === 'status',
          onClick: () => open('status'),
        },
      ]}
      trailing={
        p.group ? (
          <FilterButton
            label={GROUP_TEXT.column}
            count={group === 'all' ? 0 : 1}
            expanded={sheet === 'group'}
            onClick={() => open('group')}
            className="px-0"
          />
        ) : undefined
      }
      results={
        <PhoneResultsRow
          shown={p.shown}
          total={p.total}
          noun="user"
          action={p.hasFilters || p.onInvite ? action : null}
        />
      }
    >
      <BottomSheet
        open={sheet !== null}
        onOpenChange={(o) => !o && setSheet(null)}
        title={sheetTitle}
        headerAction={
          <button
            type="button"
            onClick={() => setPending('all')}
            className="min-h-11 px-2 text-sm font-semibold text-primary-700"
          >
            Clear
          </button>
        }
        primaryAction={
          <button
            type="button"
            onClick={() => {
              if (sheet === 'role') p.onRoleChange(pending);
              if (sheet === 'status') p.onStatusChange(pending);
              if (sheet === 'group') p.group?.onChange(pending);
              setSheet(null);
            }}
            className="flex min-h-12 w-full items-center justify-center rounded-lg bg-primary-600 text-base font-semibold text-white"
          >
            Show {usersText(countIn(pending))}
          </button>
        }
      >
        {sheet ? (
          <fieldset className="divide-y divide-gray-100 overflow-hidden rounded-lg border border-gray-200">
            <legend className="sr-only">{sheetTitle}</legend>
            {options.map((o) => (
              <label
                key={o.value}
                className={`flex min-h-12 items-center gap-3 px-3 text-base text-gray-900 ${pending === o.value ? 'bg-primary-50' : 'bg-white'}`}
              >
                <input
                  type="radio"
                  name={`users-${sheet}`}
                  value={o.value}
                  checked={pending === o.value}
                  aria-label={o.label}
                  onChange={() => setPending(o.value)}
                  className="h-5 w-5 accent-primary-600"
                />
                <span className="flex-1 truncate">{o.label}</span>
                <span className="text-sm text-gray-500">
                  {countIn(o.value)}
                </span>
              </label>
            ))}
          </fieldset>
        ) : null}
      </BottomSheet>
    </PhoneFilterBar>
  );
}
