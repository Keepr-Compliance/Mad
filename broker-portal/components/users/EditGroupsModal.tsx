'use client';

/**
 * Edit Groups for one person (BACKLOG-4293 phase 5), from the three-dot menu
 * on Users. Same arrangement as GroupDialog.tsx, turned
 * around: the rows are this person's groups. Mounted while open.
 */

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { Alert, Badge } from '@keepr/design-system';
import {
  AccessList,
  AccessListAdd,
  AccessMenuLayer,
  Button,
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  useAccessMenuHost,
} from '@keepr/ui';
import { groupPartChoices } from './groupPartChoices';
import { useMediaQuery } from '@/hooks/useMediaQuery';
import { savePersonGroups, type PersonGroupChange } from '@/lib/actions/organizationGroups';
import { canBeReviewer, groupRoleFor, liveGroups, partOf, type BrokerageGroup, type GroupPart, type GroupRole } from '@/lib/groups/model';
import { EARLIER_SAVED, GROUP_TEXT, groupErrorText, partLabelText, personTitleText } from '@/lib/groups/texts';
import type { Role } from '@/lib/types/users';

export interface EditGroupsModalProps {
  userId: string;
  memberName: string;
  role: Role;
  groups: BrokerageGroup[];
  onClose: () => void;
}

export default function EditGroupsModal({ userId, memberName, role, groups, onClose }: EditGroupsModalProps) {
  const router = useRouter();
  const narrow = useMediaQuery('(max-width: 767px)');
  const menuHost = useAccessMenuHost();
  /** The active groups and this person's rows as they were when the window opened (or as an earlier Save here left them). */
  const [opened, setOpened] = useState(() =>
    liveGroups(groups).map((g) => ({
      id: g.id,
      name: g.name,
      stored: (g.members.find((m) => m.userId === userId)?.groupRole ?? null) as GroupRole | null,
    }))
  );
  const openedPart = (id: string): GroupPart | null => {
    const stored = opened.find((g) => g.id === id)?.stored ?? null;
    return stored === null ? null : partOf(stored, role);
  };
  const [rows, setRows] = useState<{ groupId: string; part: GroupPart }[]>(() =>
    opened.flatMap((g) => (g.stored === null ? [] : [{ groupId: g.id, part: partOf(g.stored, role) }]))
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reviewer = canBeReviewer(role);
  const partIn = (id: string): GroupPart | null => rows.find((r) => r.groupId === id)?.part ?? null;
  const changes: PersonGroupChange[] = opened
    .filter((g) => partIn(g.id) !== openedPart(g.id))
    .map((g) => ({ groupId: g.id, part: partIn(g.id), expected: g.stored }));
  const nameOf = (id: string) => opened.find((g) => g.id === id)?.name ?? '';

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const r = await savePersonGroups(userId, changes);
      if (r.ok) {
        router.refresh();
        onClose();
        return;
      }
      const reason = groupErrorText(r.error);
      const done = r.savedGroupIds ?? [];
      const storedNow = (id: string) => {
        const part = partIn(id);
        return part === null ? null : groupRoleFor(part, role);
      };
      if (done.length > 0) setOpened(opened.map((g) => (done.includes(g.id) ? { ...g, stored: storedNow(g.id) } : g)));
      setError([r.groupName ? `${r.groupName}: ${reason}` : reason, done.length > 0 ? EARLIER_SAVED : ''].filter(Boolean).join(' '));
      if (done.length > 0 || r.error === 'changed' || r.error === 'archived') router.refresh();
    } catch {
      setError(groupErrorText('failed'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      {/* The box itself does not scroll: the row menu opens in it, over the body that does. */}
      <DialogContent
        ref={menuHost.boxRef}
        className="max-w-[480px] bg-white max-md:flex max-md:max-h-[90vh] max-md:flex-col"
        aria-describedby={undefined}
      >
        <div className="grid auto-rows-max gap-4 max-md:-m-1 max-md:min-h-0 max-md:overflow-y-auto max-md:p-1" data-slot="group-window-body">
          <DialogHeader className="pr-8">
            <DialogTitle className="text-gray-900">{personTitleText(memberName)}</DialogTitle>
          </DialogHeader>
          {error ? <Alert variant="error">{error}</Alert> : null}
          <AccessList<GroupPart>
            ariaLabel={GROUP_TEXT.title}
            variant="boxed"
            menuHost={menuHost}
            fallbackFocusId="person-add-group"
            layoutKey={error ? 'error' : ''}
            disabled={busy}
            empty={
              role === 'agent' || role === 'broker' ? (
                <div className="space-y-2">
                  <Badge hue="amber">{GROUP_TEXT.noGroup}</Badge>
                  <p className="text-sm text-gray-600">{role === 'agent' ? GROUP_TEXT.agentUngrouped : GROUP_TEXT.brokerUngrouped}</p>
                </div>
              ) : null
            }
            rows={rows.map((row) => ({
              key: row.groupId,
              kind: 'group',
              name: nameOf(row.groupId),
              choices: groupPartChoices(role),
              value: row.part,
            }))}
            menuLabel={(row) => partLabelText(memberName, row.name)}
            onChoose={(groupId, part) => setRows(rows.map((r) => (r.groupId === groupId ? { ...r, part } : r)))}
            onRemove={(groupId) => setRows(rows.filter((r) => r.groupId !== groupId))}
            removeLabel={GROUP_TEXT.remove}
          />
          <AccessListAdd
            id="person-add-group"
            label={GROUP_TEXT.personAdd}
            options={opened.filter((g) => partIn(g.id) === null).map((g) => ({ value: g.id, label: g.name }))}
            disabled={busy}
            presentation={narrow ? 'sheet' : 'popover'}
            placeholder={GROUP_TEXT.personChoose}
            onAdd={(groupId) => setRows([...rows, { groupId, part: reviewer ? 'reviewer' : 'agent' }])}
          />
          <DialogFooter className="sm:items-center">
            <Button variant="secondary" className="max-md:h-11" disabled={busy} onClick={onClose}>
              Cancel
            </Button>
            <Button className="max-md:h-11" disabled={busy || changes.length === 0} onClick={() => void save()}>
              {busy ? 'Saving…' : 'Save'}
            </Button>
          </DialogFooter>
        </div>
        <AccessMenuLayer host={menuHost} />
      </DialogContent>
    </Dialog>
  );
}
