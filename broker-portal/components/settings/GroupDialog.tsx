'use client';

/**
 * Add group / Edit group (BACKLOG-4293 phase 5).
 *
 * Composed from the parts of the People card's "Edit office contacts" window
 * (@keepr/ui OrgPeoplePanel, which does not export it): kit Dialog, a bordered
 * list with a remove button per person, and one Dropdown to add a person (a
 * bottom sheet on a phone). A broker or an admin also gets an Agent / Reviewer
 * choice; an agent does not.
 *
 * The window keeps the group as it was when it opened and sends that with a
 * save, so the server can tell when someone else changed the group meanwhile.
 *
 * Mounted while open; the parent unmounts it to close.
 */

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { X } from 'lucide-react';
import { Alert, Badge, FieldError, Input, Label, Select, type BadgeHue } from '@keepr/design-system';
import {
  Button,
  ConfirmationDialog,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Dropdown,
} from '@keepr/ui';
import { useMediaQuery } from '@/hooks/useMediaQuery';
import { archiveGroup, createGroup, saveGroup, type GroupChoice, type GroupResult, type GroupSnapshot } from '@/lib/actions/organizationGroups';
import { MAX_GROUP_PEOPLE, canBeReviewer, canJoinGroup, partOf, type BrokerageGroup, type GroupPart, type GroupPerson } from '@/lib/groups/model';
import { EARLIER_SAVED, GROUP_TEXT, archiveTitleText, groupErrorText, nameErrorText, partLabelText } from '@/lib/groups/texts';
import { ROLE_LABELS, type Role } from '@/lib/types/users';

/** The People card's hues, on the same page. */
const ROLE_HUES: Record<Role, BadgeHue> = { admin: 'purple', it_admin: 'blue', agent: 'green', broker: 'amber' };

export interface GroupDialogProps {
  /** null adds a group. */
  group: BrokerageGroup | null;
  people: GroupPerson[];
  /** Active groups in the brokerage now. */
  liveCount: number;
  onClose: () => void;
}

const sameChoices = (a: GroupChoice[], b: GroupChoice[]) =>
  a.length === b.length && a.every((x) => b.some((y) => y.userId === x.userId && y.part === x.part));

export function GroupDialog({ group, people, liveCount, onClose }: GroupDialogProps) {
  const router = useRouter();
  const narrow = useMediaQuery('(max-width: 767px)');
  const personOf = (id: string) => people.find((p) => p.userId === id);

  const [opened] = useState<GroupChoice[]>(() =>
    (group?.members ?? [])
      .map((m) => ({ userId: m.userId, part: partOf(m.groupRole, personOf(m.userId)?.role) }))
      .sort(
        (a, b) =>
          Number(b.part === 'reviewer') - Number(a.part === 'reviewer') ||
          (personOf(a.userId)?.name ?? '').localeCompare(personOf(b.userId)?.name ?? '')
      )
  );
  const [name, setName] = useState(group?.name ?? '');
  const [rows, setRows] = useState<GroupChoice[]>(opened);
  /** The group on the server: the one being edited, or the one an earlier Save here created. */
  const [saved, setSaved] = useState<({ id: string } & GroupSnapshot) | null>(
    group ? { id: group.id, name: group.name, members: group.members } : null
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nameError, setNameError] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);

  const trimmed = name.trim();
  const unchanged = group !== null && saved !== null && trimmed === saved.name && sameChoices(rows, opened);

  const show = (r: Extract<GroupResult, { ok: false }>) => {
    const underName = nameErrorText(r.error);
    setNameError(underName);
    setError(underName ? null : [groupErrorText(r.error), r.renamed ? EARLIER_SAVED : ''].filter(Boolean).join(' '));
  };

  async function save() {
    setError(null);
    setNameError(null);
    if (trimmed === '') return setNameError(nameErrorText('invalid_name'));
    if (rows.length > MAX_GROUP_PEOPLE) return setError(groupErrorText('too_many'));
    setBusy(true);
    try {
      const r = saved
        ? await saveGroup(saved.id, { name: trimmed, people: rows }, { name: saved.name, members: saved.members })
        : await createGroup(trimmed, rows);
      if (r.ok) {
        router.refresh();
        onClose();
        return;
      }
      // The group exists from here on: the next Save finishes it and never creates a second one.
      if (r.groupId) setSaved({ id: r.groupId, name: trimmed, members: [] });
      if (r.renamed) setSaved((s) => s && { ...s, name: trimmed });
      show(r);
      if (r.groupId || r.renamed || r.error === 'changed' || r.error === 'archived') router.refresh();
    } catch {
      setError(groupErrorText('failed'));
    } finally {
      setBusy(false);
    }
  }

  async function archive() {
    if (!group) return;
    setBusy(true);
    try {
      const r = await archiveGroup(group.id);
      if (r.ok) {
        router.refresh();
        onClose();
        return;
      }
      show(r);
    } catch {
      setError(groupErrorText('failed'));
    } finally {
      setBusy(false);
      setAsking(false);
    }
  }

  const setPart = (userId: string, part: GroupPart) => setRows(rows.map((r) => (r.userId === userId ? { ...r, part } : r)));
  const inList = new Set(rows.map((r) => r.userId));
  const options = people
    .filter((p) => canJoinGroup(p) && !inList.has(p.userId))
    .map((p) => ({ value: p.userId, label: p.name, description: `${p.email} · ${ROLE_LABELS[p.role]}`, keywords: [p.email] }));

  if (asking && group) {
    return (
      <ConfirmationDialog
        open
        title={archiveTitleText(group.name)}
        description={liveCount <= 1 ? GROUP_TEXT.archiveLastLine : GROUP_TEXT.archiveLine}
        confirmLabel={GROUP_TEXT.archive}
        isDestructive
        loading={busy}
        onConfirm={() => void archive()}
        onCancel={() => setAsking(false)}
      />
    );
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent className="max-w-[520px] bg-white max-md:max-h-[90vh] max-md:overflow-y-auto">
        <DialogHeader className="pr-8">
          <DialogTitle className="text-gray-900">{group ? GROUP_TEXT.edit : GROUP_TEXT.add}</DialogTitle>
          <DialogDescription className="text-gray-500">{GROUP_TEXT.windowLine}</DialogDescription>
        </DialogHeader>
        {error ? <Alert variant="error">{error}</Alert> : null}
        <div>
          <Label htmlFor="group-name" className="text-gray-900">
            {GROUP_TEXT.nameLabel}
          </Label>
          <Input
            id="group-name"
            className="max-md:min-h-11 !text-base md:!text-sm"
            value={name}
            onChange={(e) => setName(e.target.value)}
            aria-invalid={nameError !== null}
            aria-describedby={nameError ? 'group-name-error' : undefined}
          />
          {nameError ? (
            <div id="group-name-error" role="alert">
              <FieldError>{nameError}</FieldError>
            </div>
          ) : null}
        </div>
        {rows.length > 0 ? (
          <ul className="max-h-64 divide-y divide-gray-200 overflow-y-auto rounded-lg border border-gray-200" aria-label="People">
            {rows.map((row) => {
              const p = personOf(row.userId);
              const who = p?.name ?? 'Unknown User';
              return (
                <li key={row.userId} className="flex items-center gap-3 px-4 py-3 max-md:flex-wrap" data-testid="group-person">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium text-gray-900">{who}</span>
                      {p ? <Badge hue={ROLE_HUES[p.role]}>{ROLE_LABELS[p.role]}</Badge> : null}
                    </div>
                    <p className="break-all text-xs text-gray-500">{p?.email}</p>
                  </div>
                  {canBeReviewer(p?.role) ? (
                    <div className="w-36 shrink-0 max-md:order-last max-md:w-full">
                      <Select
                        className="max-md:min-h-11 !text-base md:!text-sm"
                        aria-label={partLabelText(who, trimmed)}
                        value={row.part}
                        disabled={busy}
                        onChange={(e) => setPart(row.userId, e.target.value as GroupPart)}
                      >
                        <option value="agent">{ROLE_LABELS.agent}</option>
                        <option value="reviewer">{GROUP_TEXT.reviewer}</option>
                      </Select>
                    </div>
                  ) : null}
                  <button
                    type="button"
                    aria-label={`Remove ${who}`}
                    disabled={busy}
                    className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 max-md:h-11 max-md:w-11"
                    onClick={() => setRows(rows.filter((r) => r.userId !== row.userId))}
                  >
                    <X className="h-4 w-4" aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-sm italic text-gray-500">No one added</p>
        )}
        <div>
          <Dropdown
            label="Add a person"
            id="group-add-person"
            className="max-md:[&_button]:min-h-11"
            options={options}
            value={null}
            disabled={busy}
            presentation={narrow ? 'sheet' : 'popover'}
            placeholder="Search by name or email"
            searchPlaceholder="Search name or email"
            onChange={(userId) => setRows([...rows, { userId, part: canBeReviewer(personOf(userId)?.role) ? 'reviewer' : 'agent' }])}
          />
          <p className="mt-1 text-xs text-gray-500">{GROUP_TEXT.notListed}</p>
        </div>
        {saved === null && liveCount === 0 ? <Alert variant="warning">{GROUP_TEXT.firstNotice}</Alert> : null}
        <DialogFooter className="sm:items-center">
          {group ? (
            <Button variant="secondary" className="max-md:h-11 sm:mr-auto" disabled={busy} onClick={() => setAsking(true)}>
              {GROUP_TEXT.archive}
            </Button>
          ) : null}
          <Button variant="secondary" className="max-md:h-11" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button className="max-md:h-11" disabled={busy || unchanged} onClick={() => void save()}>
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
