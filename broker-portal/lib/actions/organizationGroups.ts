'use server';

/**
 * BACKLOG-4293 phase 5: the writes of the groups screens.
 *
 * Every action refuses a support session and anyone who is not an admin or IT
 * admin of the brokerage before it touches a group; the organization comes from
 * the server, never from the browser. The database functions
 * (create_ / rename_ / archive_organization_group, set_organization_group_members,
 * migration 20261230100000) refuse the same callers again and stay the
 * authority on who may be in a group and as what.
 *
 * set_organization_group_members replaces a group's whole list and has no
 * version check. So each save reads the group again first and compares it with
 * what the window was showing: if someone else changed it, nothing is written
 * ('changed'). The time between that read and the write is not covered.
 */

import { createClient } from '@/lib/supabase/server';
import { blockWriteDuringImpersonation } from '@/lib/impersonation-guards';
import { checkOrgSettingsAccess, seesOrgPolicy } from '@/lib/org-settings-access';
import {
  MAX_GROUP_PEOPLE,
  groupRoleFor,
  partOf,
  sameMembers,
  type GroupMember,
  type GroupPart,
  type GroupRole,
} from '@/lib/groups/model';
import { readGroupMadeBy, readOneGroup, readRoles } from '@/lib/groups/read';

export interface GroupChoice {
  userId: string;
  part: GroupPart;
}
export interface GroupSnapshot {
  name: string;
  members: GroupMember[];
}
export interface PersonGroupChange {
  groupId: string;
  /** null takes the person out of the group. */
  part: GroupPart | null;
  /** The person's row when the window opened; null when they were not in the group. */
  expected: GroupRole | null;
}

export type GroupResult =
  | { ok: true }
  | {
      ok: false;
      error: string;
      /** createGroup: the group exists although its people were not saved. */
      groupId?: string;
      /** saveGroup: the new name was saved before this failure. */
      renamed?: boolean;
      /** savePersonGroups: the group whose save failed, and the groups saved before it. */
      groupName?: string;
      savedGroupIds?: string[];
    };

type ServerClient = Awaited<ReturnType<typeof createClient>>;
type Caller = { ok: true; supabase: ServerClient; organizationId: string; userId: string } | { ok: false; error: string };

async function groupAdmin(): Promise<Caller> {
  if (await blockWriteDuringImpersonation()) return { ok: false, error: 'impersonating' };
  const access = await checkOrgSettingsAccess();
  if (!access.allowed) return { ok: false, error: access.reason === 'unauthenticated' ? 'not_signed_in' : 'not_allowed' };
  if (!seesOrgPolicy(access.role)) return { ok: false, error: 'not_allowed' };
  return { ok: true, supabase: await createClient(), organizationId: access.organizationId, userId: access.userId };
}

const isPart = (v: unknown): v is GroupPart => v === 'agent' || v === 'reviewer';
const isChoices = (v: unknown): v is GroupChoice[] =>
  Array.isArray(v) && v.every((c) => typeof c?.userId === 'string' && isPart(c.part));

/** One write function's answer: null when it worked, else its refusal code ('failed' for anything else). */
async function write(supabase: ServerClient, fn: string, args: Record<string, unknown>): Promise<{ error: string | null; groupId?: string }> {
  const { data, error } = await supabase.rpc(fn, args);
  const answer = (data ?? null) as { ok?: unknown; error?: unknown; group_id?: unknown } | null;
  if (!error && answer?.ok === true) {
    return { error: null, groupId: typeof answer.group_id === 'string' ? answer.group_id : undefined };
  }
  if (error) console.error(`[groups] ${fn} failed`);
  return { error: !error && typeof answer?.error === 'string' ? answer.error : 'failed' };
}

const writeMembers = (supabase: ServerClient, groupId: string, members: GroupMember[]) =>
  write(supabase, 'set_organization_group_members', {
    p_group: groupId,
    p_members: members.map((m) => ({ user_id: m.userId, group_role: m.groupRole })),
  });

/** The rows to store for the choices, with each reviewer's role as it is now. */
function rowsFor(choices: readonly GroupChoice[], roles: ReadonlyMap<string, string>): GroupMember[] {
  return choices.map((c) => ({ userId: c.userId, groupRole: groupRoleFor(c.part, roles.get(c.userId)) }));
}

/** Creates a group, then stores its people. When only the second step fails the answer carries the group's id. */
export async function createGroup(name: string, people: GroupChoice[]): Promise<GroupResult> {
  if (typeof name !== 'string' || !isChoices(people)) return { ok: false, error: 'invalid_input' };
  const caller = await groupAdmin();
  if (!caller.ok) return caller;
  if (people.length > MAX_GROUP_PEOPLE) return { ok: false, error: 'too_many' };
  try {
    // Read before the group exists: a failed read must not leave an empty group behind.
    const rows = people.length > 0 ? rowsFor(people, await readRoles(caller.supabase, caller.organizationId)) : [];
    const made = await write(caller.supabase, 'create_organization_group', { p_org: caller.organizationId, p_name: name });
    if (made.error || !made.groupId) return { ok: false, error: made.error ?? 'failed' };
    if (rows.length === 0) return { ok: true };
    const saved = await writeMembers(caller.supabase, made.groupId, rows).catch(() => ({ error: 'failed' }));
    return saved.error ? { ok: false, error: 'people_not_saved', groupId: made.groupId } : { ok: true };
  } catch {
    return { ok: false, error: 'failed' };
  }
}

/**
 * After a create that got no clear answer: the group it made, if it made one.
 * That is an active group with a name this window sent, made by this caller,
 * and not among the groups the window opened with. Writes nothing.
 */
export async function findCreatedGroup(
  names: string[],
  knownIds: string[]
): Promise<{ ok: true; group: ({ id: string } & GroupSnapshot) | null } | { ok: false; error: string }> {
  const strings = (v: unknown): v is string[] => Array.isArray(v) && v.every((x) => typeof x === 'string');
  if (!strings(names) || !strings(knownIds)) return { ok: false, error: 'invalid_input' };
  const caller = await groupAdmin();
  if (!caller.ok) return caller;
  try {
    const g = await readGroupMadeBy(caller.supabase, caller.organizationId, caller.userId, names, knownIds);
    return { ok: true, group: g && { id: g.id, name: g.name, members: g.members } };
  } catch {
    return { ok: false, error: 'not_read' };
  }
}

/** Saves the name and the people of an existing group, unless someone else changed it since `expected` was read. */
export async function saveGroup(
  groupId: string,
  next: { name: string; people: GroupChoice[] },
  expected: GroupSnapshot
): Promise<GroupResult> {
  if (typeof groupId !== 'string' || typeof next?.name !== 'string' || !isChoices(next.people) || !Array.isArray(expected?.members)) {
    return { ok: false, error: 'invalid_input' };
  }
  const caller = await groupAdmin();
  if (!caller.ok) return caller;
  if (next.people.length > MAX_GROUP_PEOPLE) return { ok: false, error: 'too_many' };
  let renamed = false;
  try {
    const now = await readOneGroup(caller.supabase, caller.organizationId, groupId);
    if (!now) return { ok: false, error: 'not_found' };
    if (now.archived) return { ok: false, error: 'archived' };
    const rows = rowsFor(next.people, await readRoles(caller.supabase, caller.organizationId));
    const name = next.name.trim();
    const saveName = name !== now.name;
    const savePeople = !sameMembers(now.members, rows);
    // Already as asked counts as saved: that is a retry after an answer that was lost.
    if ((saveName && now.name !== expected.name) || (savePeople && !sameMembers(now.members, expected.members))) {
      return { ok: false, error: 'changed' };
    }
    if (saveName) {
      const r = await write(caller.supabase, 'rename_organization_group', { p_group: groupId, p_name: name });
      if (r.error) return { ok: false, error: r.error };
      renamed = true;
    }
    if (savePeople) {
      const r = await writeMembers(caller.supabase, groupId, rows);
      if (r.error) return { ok: false, error: r.error, renamed };
    }
    return { ok: true };
  } catch {
    return { ok: false, error: 'failed', renamed };
  }
}

/** Archives a group. The database has no restore. */
export async function archiveGroup(groupId: string): Promise<GroupResult> {
  if (typeof groupId !== 'string') return { ok: false, error: 'invalid_input' };
  const caller = await groupAdmin();
  if (!caller.ok) return caller;
  try {
    const r = await write(caller.supabase, 'archive_organization_group', { p_group: groupId });
    return r.error ? { ok: false, error: r.error } : { ok: true };
  } catch {
    return { ok: false, error: 'failed' };
  }
}

/**
 * Changes one person's groups. Each group's list is read again and only this
 * person's row in it changes, so people others added meanwhile stay.
 */
export async function savePersonGroups(userId: string, changes: PersonGroupChange[]): Promise<GroupResult> {
  const valid =
    typeof userId === 'string' &&
    Array.isArray(changes) &&
    changes.every((c) => typeof c?.groupId === 'string' && (c.part === null || isPart(c.part)));
  if (!valid) return { ok: false, error: 'invalid_input' };
  const caller = await groupAdmin();
  if (!caller.ok) return caller;
  const savedGroupIds: string[] = [];
  let groupName: string | undefined;
  const refuse = (error: string): GroupResult => ({ ok: false, error, groupName, savedGroupIds });
  try {
    const roles = await readRoles(caller.supabase, caller.organizationId);
    for (const change of changes) {
      groupName = undefined;
      const now = await readOneGroup(caller.supabase, caller.organizationId, change.groupId);
      if (!now) return refuse('not_found');
      groupName = now.name;
      if (now.archived) return refuse('archived');
      const current = now.members.find((m) => m.userId === userId)?.groupRole ?? null;
      const wanted = change.part === null ? null : groupRoleFor(change.part, roles.get(userId));
      if (current !== wanted) {
        if (current !== change.expected) return refuse('changed');
        const others = now.members
          .filter((m) => m.userId !== userId)
          // Someone who can no longer review is stored as an agent; the database refuses the whole list otherwise.
          .map((m) => ({ userId: m.userId, part: partOf(m.groupRole, roles.get(m.userId)) }));
        const list = change.part === null ? others : [...others, { userId, part: change.part }];
        if (list.length > MAX_GROUP_PEOPLE) return refuse('too_many');
        const r = await writeMembers(caller.supabase, change.groupId, rowsFor(list, roles));
        if (r.error) return refuse(r.error);
        savedGroupIds.push(change.groupId);
      }
    }
    return { ok: true };
  } catch {
    return refuse('failed');
  }
}
