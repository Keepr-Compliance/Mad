'use client';

/**
 * The look of a checklist on the review page: the required pill, Expand / Collapse all, a section's header and an item
 * row. Moved here from ChecklistReview.tsx (BACKLOG-4295) so My deals shows a deal's checklists with the same parts.
 *
 * Keep this file free of actions: ChecklistReview imports the review page's writes, this file must not, because a
 * page that only reads renders it.
 */

import type { ReactNode } from 'react';
import { AlertTriangle, CheckCircle2, ChevronRight, Circle } from 'lucide-react';
import { formatRequired, type RequiredCount } from '@/lib/submissions/checklistModel';

export const CHECKLIST_CARD_CLASS = 'overflow-hidden rounded-lg border border-gray-200 bg-white shadow-sm';

export function RequiredPill({ count }: { count: RequiredCount }) {
  const done = count.done === count.total;
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-3 py-1 text-[13px] font-semibold ${
        done ? 'bg-green-100 text-green-800' : 'border border-amber-200 bg-amber-50 text-amber-700'
      }`}
    >
      {done ? <CheckCircle2 className="h-3.5 w-3.5" aria-hidden /> : <AlertTriangle className="h-3.5 w-3.5" aria-hidden />}
      {formatRequired(count)}
    </span>
  );
}

export function ItemIcon({ item }: { item: { isChecked: boolean; isRequired: boolean } }) {
  if (item.isChecked) return <CheckCircle2 className="mt-0.5 h-[22px] w-[22px] shrink-0 text-green-600" aria-label="Checked by agent" />;
  if (item.isRequired) return <AlertTriangle className="mt-0.5 h-[22px] w-[22px] shrink-0 text-amber-500" aria-label="Not checked" />;
  return <Circle className="mt-0.5 h-[22px] w-[22px] shrink-0 text-gray-300" aria-label="Not checked" />;
}

/** The card's top row: title, overall pill, the count line; the controls on the right. */
export function ChecklistHeader({
  pill,
  line,
  controls,
  children,
}: {
  pill: ReactNode;
  line: ReactNode;
  controls: ReactNode;
  /** A full-width line under both. */
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3 border-b border-gray-200 px-6 py-4">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-lg font-semibold text-gray-900">Checklists</h2>
          {pill}
        </div>
        {line}
      </div>
      {controls}
      {children}
    </div>
  );
}

const TEXT_BUTTON =
  'rounded-md px-2 py-1 text-sm font-medium text-primary-600 hover:text-primary-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 disabled:cursor-not-allowed disabled:text-gray-400';

export function ExpandCollapse({
  expandDisabled,
  collapseDisabled,
  onExpand,
  onCollapse,
}: {
  expandDisabled: boolean;
  collapseDisabled: boolean;
  onExpand: () => void;
  onCollapse: () => void;
}) {
  return (
    <>
      <button type="button" onClick={onExpand} disabled={expandDisabled} className={TEXT_BUTTON}>
        Expand all
      </button>
      <span className="text-gray-300" aria-hidden>
        ·
      </span>
      <button type="button" onClick={onCollapse} disabled={collapseDisabled} className={TEXT_BUTTON}>
        Collapse all
      </button>
    </>
  );
}

export function SectionHeader({
  name,
  isOpen,
  bodyId,
  onToggle,
  badges,
  pill,
}: {
  name: string;
  isOpen: boolean;
  bodyId: string;
  onToggle: () => void;
  badges?: ReactNode;
  pill: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-expanded={isOpen}
      aria-controls={bodyId}
      onClick={onToggle}
      className="flex w-full flex-col items-start gap-2 md:flex-row md:items-center md:justify-between md:gap-3 bg-gray-50 px-6 py-[15px] text-left transition-colors hover:bg-gray-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary-500"
    >
      <span className="flex min-w-0 items-center gap-2.5">
        <ChevronRight className={`h-4 w-4 shrink-0 text-gray-400 transition-transform ${isOpen ? 'rotate-90' : ''}`} aria-hidden />
        <span className="text-[15px] font-semibold text-gray-900">{name}</span>
        {badges}
      </span>
      {pill}
    </button>
  );
}

/** "N checklists", under the title. */
export function ChecklistCount({ count, children }: { count: number; children?: ReactNode }) {
  return (
    <p className="mt-1 text-sm text-gray-500">
      {count} checklist{count === 1 ? '' : 's'}
      {children}
    </p>
  );
}

/** A sentence in place of the sections. */
export function ChecklistNote({ children }: { children: ReactNode }) {
  return <p className="px-6 py-6 text-sm text-gray-500">{children}</p>;
}

export function SectionBadge({ tone, children }: { tone: 'purple' | 'gray'; children: ReactNode }) {
  const cls =
    tone === 'purple'
      ? 'rounded-full bg-purple-100 px-2 py-0.5 text-xs font-medium text-purple-800'
      : 'rounded-full bg-gray-200 px-2 py-0.5 text-xs font-medium text-gray-700';
  return <span className={cls}>{children}</span>;
}

/** A line across the top of an open section. */
export function SectionBanner({ children }: { children: ReactNode }) {
  return <p className="bg-purple-100 px-6 py-3 text-[13px] text-purple-800">{children}</p>;
}

export function EmptyChecklist() {
  return <p className="px-6 py-4 text-sm text-gray-500">This checklist has no items.</p>;
}

/** One item: its mark, title, Required or Optional, then description and note. */
export function ItemRow({
  mark,
  item,
  divider,
  required = true,
  badges,
  meta,
  children,
}: {
  mark: ReactNode;
  item: { title: string; description: string | null; isRequired: boolean; note: string | null };
  divider: boolean;
  /** Show the Required / Optional word (default yes). */
  required?: boolean;
  badges?: ReactNode;
  /** A line under the title. */
  meta?: ReactNode;
  /** After the note. */
  children?: ReactNode;
}) {
  return (
    <div
      data-testid="checklist-item"
      className={`flex flex-wrap items-start gap-3.5 px-6 py-4 sm:flex-nowrap ${divider ? 'border-t border-gray-200' : ''}`}
    >
      {mark}
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-medium text-gray-900">{item.title}</span>
          {required && (
            <span
              className={`text-[11px] font-semibold uppercase tracking-wide ${item.isRequired ? 'text-gray-600' : 'text-gray-400'}`}
            >
              {item.isRequired ? 'Required' : 'Optional'}
            </span>
          )}
          {badges}
        </div>
        {meta}
        {item.description && <p className="mt-1 text-[13px] text-gray-500">{item.description}</p>}
        {item.note && <div className="mt-2 rounded-md bg-gray-50 px-3 py-2.5 text-[13px] text-gray-600">{item.note}</div>}
        {children}
      </div>
    </div>
  );
}
