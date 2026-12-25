'use client';

/**
 * Edit Groups for one person (BACKLOG-4293 phase 5), from the three-dot menu
 * on Users. Same arrangement as components/settings/GroupDialog.tsx, turned
 * around: the rows are this person's groups. Mounted while open.
 */

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { X } from 'lucide-react';
import { Alert, Badge, Select } from '@keepr/design-system';
import { Button, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, Dropdown } from '@keepr/ui';
import { useMediaQuery } from '@/hooks/useMediaQuery';
import { savePersonGroups, type PersonGroupChange } from '@/lib/actions/organizationGroups';
import { canBeReviewer, groupRoleFor, liveGroups, partOf, type BrokerageGroup, type GroupPart, type GroupRole } from '@/lib/groups/model';
import { EARLIER_SAVED, GROUP_TEXT, groupErrorText, partLabelText, personTitleText } from '@/lib/groups/texts';
import { ROLE_LABELS, type Role } from '@/lib/types/users';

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
      <DialogContent
        className="max-w-[480px] bg-white max-md:max-h-[90vh] max-md:overflow-y-auto"
        aria-describedby={undefined}
      >
        <DialogHeader className="pr-8">
          <DialogTitle className="text-gray-900">{personTitleText(memberName)}</DialogTitle>
        </DialogHeader>
        {error ? <Alert variant="error">{error}</Alert> : null}
        {rows.length > 0 ? (
          <ul className="max-h-64 divide-y divide-gray-200 overflow-y-auto rounded-lg border border-gray-200" aria-label={GROUP_TEXT.title}>
            {rows.map((row) => (
              <li key={row.groupId} className="flex items-center gap-3 px-4 py-3 max-md:flex-wrap" data-testid="person-group">
                <span className="min-w-0 flex-1 break-words text-sm font-medium text-gray-900">{nameOf(row.groupId)}</span>
                {reviewer ? (
                  <div className="w-36 shrink-0 max-md:order-last max-md:w-full">
                    <Select
                      className="max-md:min-h-11 !text-base md:!text-sm"
                      aria-label={partLabelText(memberName, nameOf(row.groupId))}
                      value={row.part}
                      disabled={busy}
                      onChange={(e) =>
                        setRows(rows.map((r) => (r.groupId === row.groupId ? { ...r, part: e.target.value as GroupPart } : r)))
                      }
                    >
                      <option value="agent">{ROLE_LABELS.agent}</option>
                      <option value="reviewer">{GROUP_TEXT.reviewer}</option>
                    </Select>
                  </div>
                ) : null}
                <button
                  type="button"
                  aria-label={`Remove ${nameOf(row.groupId)}`}
                  disabled={busy}
                  className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 max-md:h-11 max-md:w-11"
                  onClick={() => setRows(rows.filter((r) => r.groupId !== row.groupId))}
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        ) : role === 'agent' || role === 'broker' ? (
          <div className="space-y-2">
            <Badge hue="amber">{GROUP_TEXT.noGroup}</Badge>
            <p className="text-sm text-gray-600">{role === 'agent' ? GROUP_TEXT.agentUngrouped : GROUP_TEXT.brokerUngrouped}</p>
          </div>
        ) : null}
        <Dropdown
          label={GROUP_TEXT.personAdd}
          id="person-add-group"
          className="max-md:[&_button]:min-h-11"
          options={opened.filter((g) => partIn(g.id) === null).map((g) => ({ value: g.id, label: g.name }))}
          value={null}
          disabled={busy}
          presentation={narrow ? 'sheet' : 'popover'}
          placeholder={GROUP_TEXT.personChoose}
          onChange={(groupId) => setRows([...rows, { groupId, part: reviewer ? 'reviewer' : 'agent' }])}
        />
        <DialogFooter className="sm:items-center">
          <Button variant="secondary" className="max-md:h-11" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button className="max-md:h-11" disabled={busy || changes.length === 0} onClick={() => void save()}>
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
