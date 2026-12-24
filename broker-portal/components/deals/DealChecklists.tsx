'use client';

/**
 * My deals (BACKLOG-4295): a deal's checklists, read-only, drawn with the review page's own parts (ChecklistParts.tsx).
 * ChecklistReview itself is not used: it imports the review page's writes, and nothing this page loads may reach them.
 * What the review page has no counterpart for follows the desktop: the private list comes first, says who sees it and
 * shows no Required / Optional; a due day is a pill.
 */

import { useState } from 'react';
import {
  CHECKLIST_CARD_CLASS,
  ChecklistCount,
  ChecklistHeader,
  ChecklistNote,
  EmptyChecklist,
  ExpandCollapse,
  ItemIcon,
  ItemRow,
  RequiredPill,
  SectionBadge,
  SectionBanner,
  SectionHeader,
} from '@/components/submission/ChecklistParts';
import { DEALS_TEXT } from '@/lib/deals/text';
import type { Checklist } from '@/lib/deals/webReads';
import type { RequiredCount } from '@/lib/submissions/checklistModel';

/** Required items ticked, of those required (the review page's and the desktop's count). */
function countRequired(lists: Checklist[]): RequiredCount {
  const required = lists.flatMap((l) => l.items).filter((i) => i.required === true);
  return { done: required.filter((i) => i.done === true).length, total: required.length };
}

/** "Nov 20", the calendar day itself. */
function shortDay(day: string): string {
  return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }).format(
    new Date(`${day.slice(0, 10)}T00:00:00Z`)
  );
}

/** `cut`: the reader left items out, so no count is shown. */
export function DealChecklists({ checklists, cut }: { checklists: Checklist[]; cut: boolean }) {
  const lists = [...checklists.filter((l) => l.private === true), ...checklists.filter((l) => l.private !== true)];
  const [open, setOpen] = useState<Set<string>>(() => new Set(lists.slice(0, 1).map((l) => l.checklist_id)));
  const toggle = (id: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  return (
    <div className={CHECKLIST_CARD_CLASS} data-testid="deal-checklists">
      <ChecklistHeader
        pill={!cut && lists.length > 0 ? <RequiredPill count={countRequired(lists)} /> : null}
        line={
          cut ? (
            <p className="mt-1 text-sm text-gray-500" data-testid="todos-cut">
              {DEALS_TEXT.checklistMore}
            </p>
          ) : (
            <ChecklistCount count={lists.length} />
          )
        }
        controls={
          <div className="flex flex-wrap items-center gap-2">
            <ExpandCollapse
              expandDisabled={lists.every((l) => open.has(l.checklist_id))}
              collapseDisabled={lists.every((l) => !open.has(l.checklist_id))}
              onExpand={() => setOpen(new Set(lists.map((l) => l.checklist_id)))}
              onCollapse={() => setOpen(new Set())}
            />
          </div>
        }
      />
      {lists.length === 0 && !cut ? <ChecklistNote>{DEALS_TEXT.checklistEmpty}</ChecklistNote> : null}
      {lists.map((list, idx) => {
        const isPrivate = list.private === true;
        const isOpen = open.has(list.checklist_id);
        const count = countRequired([list]);
        const bodyId = `checklist-section-${list.checklist_id}`;
        return (
          <section key={list.checklist_id} className={idx > 0 ? 'border-t border-gray-200' : ''} data-testid="deal-checklist">
            <SectionHeader
              name={list.name ?? '-'}
              isOpen={isOpen}
              bodyId={bodyId}
              onToggle={() => toggle(list.checklist_id)}
              badges={isPrivate ? <SectionBadge tone="purple">{DEALS_TEXT.checklistPrivate}</SectionBadge> : null}
              pill={cut || (isPrivate && count.total === 0) ? null : <RequiredPill count={count} />}
            />
            {isOpen ? (
              <div id={bodyId}>
                {isPrivate ? <SectionBanner>{DEALS_TEXT.myItemsLine}</SectionBanner> : null}
                {list.items.length === 0 && !cut ? <EmptyChecklist /> : null}
                {list.items.map((it, itemIdx) => {
                  const item = { title: it.title ?? '-', description: it.description, note: it.note, isRequired: it.required === true };
                  return (
                    <ItemRow
                      key={it.item_id}
                      item={item}
                      divider={itemIdx > 0 || isPrivate}
                      required={!isPrivate}
                      mark={<ItemIcon item={{ isChecked: it.done === true, isRequired: item.isRequired }} />}
                      badges={it.due_date ? <SectionBadge tone="gray">{DEALS_TEXT.itemDue(shortDay(it.due_date))}</SectionBadge> : null}
                    />
                  );
                })}
              </div>
            ) : null}
          </section>
        );
      })}
    </div>
  );
}
