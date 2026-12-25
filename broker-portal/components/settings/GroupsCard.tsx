'use client';

/**
 * Organization settings > Groups (BACKLOG-4293 phase 5). The page passes the
 * groups for an admin or an IT admin only, never in a support session. Rows
 * follow the People card's list, which sits under this one.
 */

import { useState } from 'react';
import { Plus } from 'lucide-react';
import { Badge, Card, CardContent, CardHeader } from '@keepr/design-system';
import { Button } from '@keepr/ui';
import { GroupDialog } from './GroupDialog';
import { liveGroups, partOf, type BrokerageGroup, type GroupPerson } from '@/lib/groups/model';
import type { GroupsWithPeople } from '@/lib/groups/read';
import { GROUP_TEXT, agentCountText, reviewersText } from '@/lib/groups/texts';

/** As the People card: this many rows, then "Show more". */
const SHOW = 5;

function GroupRow({ group, people, onEdit }: { group: BrokerageGroup; people: GroupPerson[]; onEdit: () => void }) {
  if (group.archived) {
    return (
      <li className="flex flex-wrap items-center gap-2 p-4" data-testid="group-row">
        <span className="text-sm font-semibold text-gray-500">{group.name}</span>
        <Badge hue="gray">Archived</Badge>
      </li>
    );
  }
  const person = new Map(people.map((p) => [p.userId, p]));
  const reviewers = group.members
    .filter((m) => partOf(m.groupRole, person.get(m.userId)?.role) === 'reviewer')
    .map((m) => person.get(m.userId)?.name ?? '')
    .sort((a, b) => a.localeCompare(b));
  return (
    <li className="flex flex-col gap-3 p-4 sm:flex-row sm:items-start sm:gap-6" data-testid="group-row">
      <div className="min-w-0 sm:w-1/3">
        <p className="break-words text-sm font-semibold text-gray-900">{group.name}</p>
        <p className="text-xs text-gray-500">{agentCountText(group.members.length - reviewers.length)}</p>
      </div>
      <p className="min-w-0 flex-1 text-sm text-gray-700">
        {reviewers.length > 0 ? reviewersText(reviewers) : GROUP_TEXT.noReviewer}
      </p>
      <Button size="sm" variant="secondary" className="max-md:h-11" onClick={onEdit} aria-label={`Edit ${group.name}`}>
        Edit
      </Button>
    </li>
  );
}

export function GroupsCard({ data }: { data: Exclude<GroupsWithPeople, { status: 'absent' }> }) {
  /** 'new', or the group as it was when its window opened: a refresh must not move what the window compares with. */
  const [editing, setEditing] = useState<'new' | BrokerageGroup | null>(null);
  const [expanded, setExpanded] = useState(false);

  const groups = data.status === 'ok' ? data.groups : [];
  const people = data.status === 'ok' ? data.people : [];
  const live = liveGroups(groups);
  const shown = expanded ? groups : groups.slice(0, SHOW);

  return (
    <Card padding="none">
      <CardHeader
        className="gap-3"
        action={
          data.status === 'ok' ? (
            <Button className="max-md:h-11" onClick={() => setEditing('new')}>
              <Plus className="h-4 w-4" />
              {GROUP_TEXT.add}
            </Button>
          ) : undefined
        }
      >
        <h2 className="text-lg font-semibold text-gray-900">{GROUP_TEXT.title}</h2>
        <p className="mt-1 text-sm text-gray-500">{GROUP_TEXT.line}</p>
      </CardHeader>
      <CardContent className="space-y-4">
        {data.status === 'failed' ? <p className="text-sm text-gray-600">{GROUP_TEXT.loadFailed}</p> : null}
        {data.status === 'ok' && live.length === 0 ? <p className="text-sm text-gray-500">{GROUP_TEXT.empty}</p> : null}
        {groups.length > 0 ? (
          <ul className="divide-y divide-gray-200 rounded-md border border-gray-200" aria-label={GROUP_TEXT.title}>
            {shown.map((g) => (
              <GroupRow key={g.id} group={g} people={people} onEdit={() => setEditing(g)} />
            ))}
          </ul>
        ) : null}
        {groups.length > shown.length ? (
          <button type="button" className="text-sm text-primary-600 max-md:min-h-11" onClick={() => setExpanded(true)}>
            Show more ({groups.length - shown.length})
          </button>
        ) : null}
      </CardContent>
      {editing ? (
        <GroupDialog
          group={editing === 'new' ? null : editing}
          people={people}
          liveCount={live.length}
          groupIds={groups.map((g) => g.id)}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Card>
  );
}
