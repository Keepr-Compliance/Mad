'use client';

/**
 * Add group / Edit group (BACKLOG-4293 phase 5).
 *
 * The people are the kit's AccessList, as in the Share dialog: one button per
 * person whose menu holds Agent, Reviewer and the removal. For an agent
 * Reviewer is greyed out with the reason. AccessListAdd adds a person (a bottom
 * sheet on a phone). Menu and list change only this window; Save sends it.
 *
 * The window keeps the group as it was when it opened and sends that with a
 * save, so the server can tell when someone else changed the group meanwhile.
 *
 * A create can work and its answer still be lost. Then the group counts already,
 * so no other create may run before the groups were read again: a group this
 * window made is taken over and finished, never made a second time.
 *
 * Mounted while open; the parent unmounts it to close.
 */

import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Alert, Badge, FieldError, Input, Label, type BadgeHue } from '@keepr/design-system';
import {
  AccessList,
  AccessListAdd,
  AccessMenuLayer,
  Button,
  ConfirmationDialog,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  useAccessMenuHost,
} from '@keepr/ui';
import { groupPartChoices } from './groupPartChoices';
import { useMediaQuery } from '@/hooks/useMediaQuery';
import { archiveGroup, createGroup, findCreatedGroup, saveGroup, type GroupChoice, type GroupResult, type GroupSnapshot } from '@/lib/actions/organizationGroups';
import { MAX_GROUP_PEOPLE, canBeReviewer, canJoinGroup, partOf, type BrokerageGroup, type GroupPart, type GroupPerson } from '@/lib/groups/model';
import { EARLIER_SAVED, GROUP_TEXT, archiveTitleText, groupErrorText, nameErrorText, partLabelText } from '@/lib/groups/texts';
import { ROLE_LABELS, type Role } from '@/lib/types/users';

/** The People card's hues. */
const ROLE_HUES: Record<Role, BadgeHue> = { admin: 'purple', it_admin: 'blue', agent: 'green', broker: 'amber' };

export interface GroupDialogProps {
  /** null adds a group. */
  group: BrokerageGroup | null;
  people: GroupPerson[];
  /** Active groups in the brokerage now. */
  liveCount: number;
  /** Every group the card shows, archived ones too. */
  groupIds: string[];
  onClose: () => void;
}

const sameChoices = (a: GroupChoice[], b: GroupChoice[]) =>
  a.length === b.length && a.every((x) => b.some((y) => y.userId === x.userId && y.part === x.part));

/** While the groups cannot be read after an unanswered create: how long until the next try. */
export const CHECK_AGAIN_MS = 5000;

/** The stored rows are the ones these choices ask for. */
const storedAs = (members: GroupSnapshot['members'], sent: GroupChoice[]) =>
  members.length === sent.length &&
  sent.every((c) => members.some((m) => m.userId === c.userId && (m.groupRole !== 'agent') === (c.part === 'reviewer')));

export function GroupDialog({ group, people: peopleNow, liveCount, groupIds, onClose }: GroupDialogProps) {
  const router = useRouter();
  const narrow = useMediaQuery('(max-width: 767px)');
  const menuHost = useAccessMenuHost();
  /** As the window opened: a refresh that fails must not empty the list under it. */
  const [people] = useState(peopleNow);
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
  /** The groups there were when this window opened: none of them was made here. */
  const [knownIds] = useState(groupIds);
  /** Creates sent from here that got no clear answer. */
  const unanswered = useRef<{ name: string; rows: GroupChoice[] }[]>([]);
  /** An unanswered create could not be looked up yet: no Save until it was. */
  const [unknown, setUnknown] = useState(false);

  const trimmed = name.trim();
  const unchanged = group !== null && saved !== null && trimmed === saved.name && sameChoices(rows, opened);

  const show = (r: Extract<GroupResult, { ok: false }>) => {
    const underName = nameErrorText(r.error);
    setNameError(underName);
    setError(underName ? null : [groupErrorText(r.error), r.renamed ? EARLIER_SAVED : ''].filter(Boolean).join(' '));
  };

  function close() {
    if (unanswered.current.length > 0) router.refresh();
    onClose();
  }

  type Made = { id: string } & GroupSnapshot;
  /** What became of the unanswered creates: the group one of them made (`stored`: its people too), none, or not readable. */
  async function lookUp(): Promise<{ made: Made | null; stored?: boolean } | { error: string }> {
    const sent = unanswered.current;
    const r = await findCreatedGroup(sent.map((s) => s.name), knownIds).catch(() => ({ ok: false as const, error: 'not_read' }));
    if (!r.ok) return { error: r.error };
    if (!r.group) return { made: null };
    const { id, name: storedName, members } = r.group;
    // The same call may have stored its people too. Anything else in the list is not from here: then the save says so.
    const ours = sent.some((s) => storedAs(members, s.rows));
    return { made: { id, name: storedName, members: ours ? members : [] }, stored: ours };
  }

  // Keeps trying while the groups cannot be read; Save stays off meanwhile.
  useEffect(() => {
    if (!unknown) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const again = async () => {
      const r = await lookUp();
      if (stopped) return;
      if ('error' in r) {
        timer = setTimeout(() => void again(), CHECK_AGAIN_MS);
        return;
      }
      if (r.made) setSaved(r.made);
      setError(r.stored ? null : groupErrorText(r.made ? 'people_not_saved' : 'failed'));
      setUnknown(false);
      router.refresh();
    };
    timer = setTimeout(() => void again(), CHECK_AGAIN_MS);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
    // lookUp reads only a ref and values fixed when the window opened.
  }, [unknown]);

  /** Creates the group, or takes over the one an unanswered create made. null: there is a refusal on screen. */
  async function create(): Promise<GroupResult | null> {
    let made: Made | null = null;
    const check = async (): Promise<boolean> => {
      const r = await lookUp();
      if ('error' in r) {
        setError(groupErrorText(r.error));
        setUnknown(true);
        return false;
      }
      made = r.made;
      return true;
    };
    let result: GroupResult = { ok: false, error: 'failed' };
    // An earlier create may have gone through after it was looked up.
    if (unanswered.current.length > 0 && !(await check())) return null;
    if (!made) {
      result = await createGroup(trimmed, rows).catch(() => ({ ok: false as const, error: 'failed' }));
      if (result.ok || result.groupId) return result;
      // 'failed' is not an answer from the database. Neither is "taken" when an earlier unanswered create sent that name.
      const mayBeOurs =
        result.error === 'failed' ||
        (result.error === 'name_taken' && unanswered.current.some((s) => s.name.toLowerCase() === trimmed.toLowerCase()));
      if (!mayBeOurs) return result;
      unanswered.current.push({ name: trimmed, rows });
      if (!(await check())) return null;
      if (!made) return result;
    }
    const taken: Made = made;
    setSaved(taken);
    const r = await saveGroup(taken.id, { name: trimmed, people: rows }, { name: taken.name, members: taken.members }).catch(
      () => ({ ok: false as const, error: 'failed' })
    );
    return r.ok || r.error !== 'failed' ? r : { ...r, error: 'people_not_saved' };
  }

  async function save() {
    setError(null);
    setNameError(null);
    if (trimmed === '') return setNameError(nameErrorText('invalid_name'));
    if (rows.length > MAX_GROUP_PEOPLE) return setError(groupErrorText('too_many'));
    setBusy(true);
    try {
      const r = saved
        ? await saveGroup(saved.id, { name: trimmed, people: rows }, { name: saved.name, members: saved.members })
        : await create();
      if (r === null) return router.refresh();
      if (r.ok) {
        router.refresh();
        onClose();
        return;
      }
      // The group exists from here on: the next Save finishes it and never creates a second one.
      if (r.groupId) setSaved({ id: r.groupId, name: trimmed, members: [] });
      if (r.renamed) setSaved((s) => s && { ...s, name: trimmed });
      show(r);
      // A create that failed may have made the group all the same: the card must not deny it.
      if (!saved || r.renamed || r.error === 'changed' || r.error === 'archived') router.refresh();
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
        if (!open && !busy) close();
      }}
    >
      {/* The box itself does not scroll: the row menu opens in it, over the body that does. */}
      <DialogContent ref={menuHost.boxRef} className="max-w-[520px] bg-white max-md:flex max-md:max-h-[90vh] max-md:flex-col">
        <div className="grid auto-rows-max gap-4 max-md:-m-1 max-md:min-h-0 max-md:overflow-y-auto max-md:p-1" data-slot="group-window-body">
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
          <AccessList<GroupPart>
            ariaLabel="People"
            variant="boxed"
            menuHost={menuHost}
            fallbackFocusId="group-add-person"
            layoutKey={`${error !== null}|${nameError !== null}`}
            disabled={busy}
            empty={<p className="text-sm italic text-gray-500">No one added</p>}
            rows={rows.map((row) => {
              const p = personOf(row.userId);
              return {
                key: row.userId,
                kind: 'person',
                name: p?.name ?? 'Unknown User',
                badge: p ? <Badge hue={ROLE_HUES[p.role]}>{ROLE_LABELS[p.role]}</Badge> : null,
                detail: p?.email,
                choices: groupPartChoices(p?.role),
                value: row.part,
              };
            })}
            menuLabel={(row) => partLabelText(row.name, trimmed)}
            onChoose={setPart}
            onRemove={(userId) => setRows(rows.filter((r) => r.userId !== userId))}
            removeLabel={GROUP_TEXT.remove}
          />
          <AccessListAdd
            id="group-add-person"
            label="Add a person"
            options={options}
            disabled={busy}
            presentation={narrow ? 'sheet' : 'popover'}
            placeholder="Search by name or email"
            searchPlaceholder="Search name or email"
            onAdd={(userId) => setRows([...rows, { userId, part: canBeReviewer(personOf(userId)?.role) ? 'reviewer' : 'agent' }])}
            hint={GROUP_TEXT.notListed}
          />
          {saved === null && liveCount === 0 ? <Alert variant="warning">{GROUP_TEXT.firstNotice}</Alert> : null}
          <DialogFooter className="sm:items-center">
            {group ? (
              <Button variant="secondary" className="max-md:h-11 sm:mr-auto" disabled={busy} onClick={() => setAsking(true)}>
                {GROUP_TEXT.archive}
              </Button>
            ) : null}
            <Button variant="secondary" className="max-md:h-11" disabled={busy} onClick={close}>
              Cancel
            </Button>
            <Button className="max-md:h-11" disabled={busy || unchanged || unknown} onClick={() => void save()}>
              {busy ? 'Saving…' : 'Save'}
            </Button>
          </DialogFooter>
        </div>
        <AccessMenuLayer host={menuHost} />
      </DialogContent>
    </Dialog>
  );
}
