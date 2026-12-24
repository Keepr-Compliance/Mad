/**
 * My deals (BACKLOG-4295): a deal's Checklist tab, read-only, in the desktop's order (TransactionChecklistTab.tsx): the
 * total line, the person's private list first, then the others. A row reads as the desktop's (ChecklistItemRow.tsx): a
 * tick box, the title, Required or Optional (not on a private list), the due day, the note. The box is a picture of the
 * state, not a control. Server-renderable.
 */

import { StatusPill } from '@keepr/ui';
import { Check } from 'lucide-react';
import { EmptyState, InboxIcon } from '@/components/ui/EmptyState';
import { DEALS_TEXT } from '@/lib/deals/text';
import type { Checklist, ChecklistItem, DealView } from '@/lib/deals/webReads';

/** The desktop's count (checklistDbService.ts): required items only, across every list given. */
export function checklistCounts(lists: Checklist[]): { done: number; total: number } {
  const required = lists.flatMap((l) => l.items).filter((i) => i.required === true);
  return { done: required.filter((i) => i.done === true).length, total: required.length };
}

/** "Nov 20", the calendar day itself. */
function shortDay(day: string): string {
  return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }).format(
    new Date(`${day.slice(0, 10)}T00:00:00Z`)
  );
}

function Item({ it, isPrivate }: { it: ChecklistItem; isPrivate: boolean }) {
  const title = it.title ?? '-';
  return (
    <li className="flex items-start gap-3 px-4 py-3" data-testid="todo-item">
      <span
        role="checkbox"
        aria-checked={it.done === true}
        aria-readonly="true"
        aria-label={title}
        className={`mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md border-2 ${
          it.done ? 'border-blue-500 bg-blue-500' : 'border-gray-300 bg-white'
        }`}
      >
        {it.done ? <Check className="h-4 w-4 text-white" aria-hidden="true" /> : null}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex min-h-7 flex-wrap items-center gap-2">
          <span className={`break-words text-sm font-medium ${it.done ? 'text-gray-600' : 'text-gray-900'}`}>{title}</span>
          {isPrivate ? null : (
            <StatusPill hue={it.required ? 'indigo' : 'gray'}>{it.required ? DEALS_TEXT.itemRequired : DEALS_TEXT.itemOptional}</StatusPill>
          )}
          {it.due_date ? <StatusPill hue="gray">{DEALS_TEXT.itemDue(shortDay(it.due_date))}</StatusPill> : null}
        </div>
        {it.description ? <p className="mt-1 whitespace-pre-wrap break-words text-xs text-gray-500">{it.description}</p> : null}
        {it.note ? (
          <div className="mt-2 rounded-lg border border-gray-200 bg-gray-50 p-3">
            <span className="block text-xs font-medium uppercase tracking-wider text-gray-500">{DEALS_TEXT.itemNote}</span>
            <p className="whitespace-pre-wrap break-words text-sm text-gray-700">{it.note}</p>
          </div>
        ) : null}
      </div>
    </li>
  );
}

function List({ list, cut }: { list: Checklist; cut: boolean }) {
  const isPrivate = list.private === true;
  const { done, total } = checklistCounts([list]);
  const count = !cut && total > 0 ? ` ${DEALS_TEXT.myItemsDone(done, total)}` : '';
  return (
    <section className="overflow-hidden rounded-lg border border-gray-200 bg-white" data-testid="deal-checklist">
      <div className="flex items-start justify-between gap-2 border-b border-gray-200 px-4 py-3">
        <div className="min-w-0">
          <h3 className="break-words text-base font-semibold text-gray-900">{list.name ?? '-'}</h3>
          {isPrivate ? (
            <p className="text-xs text-gray-500">{`${DEALS_TEXT.myItemsLine}${count}`}</p>
          ) : cut ? null : (
            <p className="text-xs text-gray-500">{DEALS_TEXT.checklistItems(list.items.length)}</p>
          )}
        </div>
        {isPrivate ? <StatusPill hue="purple">{DEALS_TEXT.checklistPrivate}</StatusPill> : null}
      </div>
      {list.items.length === 0 && !cut ? (
        <p className="px-4 py-3 text-sm text-gray-500">{DEALS_TEXT.checklistNoItems}</p>
      ) : (
        <ul className="divide-y divide-gray-200">
          {list.items.map((it) => (
            <Item key={it.item_id} it={it} isPrivate={isPrivate} />
          ))}
        </ul>
      )}
    </section>
  );
}

export function DealChecklists({ view }: { view: DealView }) {
  const all = view.checklists.checklists;
  const cut = view.todosCut;
  if (all.length === 0 && !cut) {
    return (
      <div className="rounded-lg border border-gray-200 bg-white">
        <EmptyState title={DEALS_TEXT.checklistEmpty} icon={<InboxIcon />} />
      </div>
    );
  }
  const { done, total } = checklistCounts(all);
  const lists = [...all.filter((l) => l.private === true), ...all.filter((l) => l.private !== true)];
  return (
    <div className="space-y-4">
      <h2 className="text-lg font-semibold text-gray-900">{DEALS_TEXT.checklists}</h2>
      {cut ? (
        <p className="text-sm text-gray-500" data-testid="todos-cut">
          {DEALS_TEXT.checklistMore}
        </p>
      ) : (
        <p className="rounded-lg border border-gray-200 bg-white px-4 py-3 text-sm font-medium text-gray-700" data-testid="checklist-progress">
          {DEALS_TEXT.progress(done, total)}
        </p>
      )}
      {lists.map((l) => (
        <List key={l.checklist_id} list={l} cut={cut} />
      ))}
    </div>
  );
}
