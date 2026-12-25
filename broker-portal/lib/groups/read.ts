/**
 * Reads of the brokerage groups (BACKLOG-4293 phase 5), with the signed-in
 * admin's own client: row security on organization_groups and
 * organization_group_members gives an active admin or IT admin every row of
 * their brokerage (migration 20261230100000). A support session's client has no
 * grant on either table, so the pages do not call this for one.
 *
 * A list is read whole or not at all. PostgREST cuts an answer at max_rows
 * without an error, and a cut member list would mark people as
 * ungrouped who are in a group, so every list is paged against its exact count.
 *
 * Reachability: app/dashboard/settings/page.tsx, app/dashboard/users/page.tsx
 * and lib/actions/organizationGroups.ts.
 */

import type { SupabaseClient } from '@supabase/supabase-js';
import type { Role } from '@/lib/types/users';
import { formatUserDisplayName } from '@/lib/utils/userDisplay';
import { isBillingOnly, type BrokerageGroup, type GroupMember, type GroupPerson, type GroupRole } from './model';

export type GroupsReader = Pick<SupabaseClient, 'from'>;

/** 'absent': this database has no group tables yet, or the organization cannot have groups. */
export type GroupsRead = { status: 'ok'; groups: BrokerageGroup[] } | { status: 'absent' } | { status: 'failed' };
export type GroupsWithPeople =
  | { status: 'ok'; groups: BrokerageGroup[]; people: GroupPerson[] }
  | { status: 'absent' }
  | { status: 'failed' };

const PAGE = 1000;
/**
 * How PostgREST says a table does not exist (src/PostgREST/Error.hs): v13 and
 * v14 answer PGRST205 (`code TableNotFound{}`) from the schema cache; v12 has
 * no such error and passes on Postgres's own 42P01 (undefined_table).
 */
export const MISSING_TABLE_CODES: readonly unknown[] = ['PGRST205', '42P01'];

class ReadFailed extends Error {
  constructor(readonly missingTable: boolean) {
    super('groups_read_failed');
  }
}

/** Every row, or a throw. Each page starts where the previous answer ended, however short the server cut it. */
async function readAll<T>(
  page: (from: number, to: number) => PromiseLike<{ data: unknown; error: unknown; count: number | null }>
): Promise<T[]> {
  const rows: T[] = [];
  for (;;) {
    const { data, error, count } = await page(rows.length, rows.length + PAGE - 1);
    if (error) throw new ReadFailed(MISSING_TABLE_CODES.includes((error as { code?: unknown }).code));
    const got = (data ?? []) as T[];
    rows.push(...got);
    if (typeof count !== 'number') throw new ReadFailed(false);
    if (rows.length >= count) return rows;
    if (got.length === 0) throw new ReadFailed(false);
  }
}

interface GroupRow {
  id: string;
  name: string;
  archived_at: string | null;
}
interface GroupMemberRow {
  group_id: string;
  user_id: string;
  group_role: GroupRole;
}

const toMember = (r: GroupMemberRow): GroupMember => ({ userId: r.user_id, groupRole: r.group_role });

async function loadGroups(client: GroupsReader, organizationId: string): Promise<BrokerageGroup[]> {
  const groups = await readAll<GroupRow>((from, to) =>
    client
      .from('organization_groups')
      .select('id, name, archived_at', { count: 'exact' })
      .eq('organization_id', organizationId)
      .order('id', { ascending: true })
      .range(from, to)
  );
  if (groups.length === 0) return [];
  const members = await readAll<GroupMemberRow>((from, to) =>
    client
      .from('organization_group_members')
      .select('group_id, user_id, group_role', { count: 'exact' })
      .eq('organization_id', organizationId)
      .order('group_id', { ascending: true })
      .order('user_id', { ascending: true })
      .range(from, to)
  );
  const byGroup = new Map<string, GroupMember[]>();
  for (const m of members) byGroup.set(m.group_id, [...(byGroup.get(m.group_id) ?? []), toMember(m)]);
  return groups
    .map((g) => ({ id: g.id, name: g.name, archived: g.archived_at !== null, members: byGroup.get(g.id) ?? [] }))
    .sort((a, b) => Number(a.archived) - Number(b.archived) || a.name.localeCompare(b.name));
}

function failure(e: unknown): { status: 'absent' } | { status: 'failed' } {
  if (e instanceof ReadFailed && e.missingTable) return { status: 'absent' };
  console.error('[groups] read failed');
  return { status: 'failed' };
}

/** The groups of one brokerage, active ones first, each list by name. Never throws. */
export async function readGroups(client: GroupsReader, organizationId: string): Promise<GroupsRead> {
  try {
    return { status: 'ok', groups: await loadGroups(client, organizationId) };
  } catch (e) {
    return failure(e);
  }
}

interface PersonRow {
  user_id: string | null;
  role: Role;
  provisioning_metadata: Record<string, unknown> | null;
  user: PersonUser | PersonUser[] | null;
}
interface PersonUser {
  email: string | null;
  first_name: string | null;
  last_name: string | null;
  display_name: string | null;
}

/** The groups and the people who can be in them, for the Settings card. Never throws. */
export async function readGroupsWithPeople(client: GroupsReader, organizationId: string): Promise<GroupsWithPeople> {
  try {
    const { data: org, error } = await client
      .from('organizations')
      .select('personal_owner_user_id')
      .eq('id', organizationId)
      .maybeSingle();
    if (error || !org) return failure(error);
    // The write functions refuse a personal organization (_org_group_admin_ok).
    if ((org as { personal_owner_user_id: string | null }).personal_owner_user_id) return { status: 'absent' };

    const groups = await loadGroups(client, organizationId);
    const rows = await readAll<PersonRow>((from, to) =>
      client
        .from('organization_members')
        .select(
          'user_id, role, provisioning_metadata, user:users!organization_members_user_id_public_users_fkey (email, first_name, last_name, display_name)',
          { count: 'exact' }
        )
        .eq('organization_id', organizationId)
        .order('id', { ascending: true })
        .range(from, to)
    );
    const people = rows.flatMap((r): GroupPerson[] => {
      if (!r.user_id) return [];
      const user = Array.isArray(r.user) ? r.user[0] : r.user;
      return [
        {
          userId: r.user_id,
          name: formatUserDisplayName(user ?? null, user?.email),
          email: user?.email ?? '',
          role: r.role,
          billingOnly: isBillingOnly(r.provisioning_metadata),
        },
      ];
    });
    people.sort((a, b) => a.name.localeCompare(b.name));
    return { status: 'ok', groups, people };
  } catch (e) {
    return failure(e);
  }
}

/** One group as it is now, or null when this brokerage has no such group the caller can read. Throws when a read fails. */
export async function readOneGroup(client: GroupsReader, organizationId: string, groupId: string): Promise<BrokerageGroup | null> {
  const { data, error } = await client
    .from('organization_groups')
    .select('id, name, archived_at')
    .eq('organization_id', organizationId)
    .eq('id', groupId)
    .maybeSingle();
  if (error) throw new ReadFailed(false);
  if (!data) return null;
  const g = data as GroupRow;
  const members = await readAll<GroupMemberRow>((from, to) =>
    client
      .from('organization_group_members')
      .select('group_id, user_id, group_role', { count: 'exact' })
      .eq('organization_id', organizationId)
      .eq('group_id', groupId)
      .order('user_id', { ascending: true })
      .range(from, to)
  );
  return { id: g.id, name: g.name, archived: g.archived_at !== null, members: members.map(toMember) };
}

/**
 * The active group this person made under one of `names`, not counting the ones
 * in `knownIds`; null when there is none. For a create whose answer never came:
 * it may have worked. Throws when a read fails.
 */
export async function readGroupMadeBy(
  client: GroupsReader,
  organizationId: string,
  userId: string,
  names: readonly string[],
  knownIds: readonly string[]
): Promise<BrokerageGroup | null> {
  const rows = await readAll<GroupRow>((from, to) =>
    client
      .from('organization_groups')
      .select('id, name, archived_at', { count: 'exact' })
      .eq('organization_id', organizationId)
      .eq('created_by', userId)
      .order('id', { ascending: true })
      .range(from, to)
  );
  // Active names are unique without regard to case (organization_groups_live_name_key).
  const sent = new Set(names.map((n) => n.trim().toLowerCase()));
  const made = rows.find((g) => g.archived_at === null && sent.has(g.name.toLowerCase()) && !knownIds.includes(g.id));
  return made ? readOneGroup(client, organizationId, made.id) : null;
}

/** Each member's brokerage role, by user id. Throws when the read fails. */
export async function readRoles(client: GroupsReader, organizationId: string): Promise<Map<string, string>> {
  const rows = await readAll<{ user_id: string | null; role: string }>((from, to) =>
    client
      .from('organization_members')
      .select('user_id, role', { count: 'exact' })
      .eq('organization_id', organizationId)
      .order('id', { ascending: true })
      .range(from, to)
  );
  return new Map(rows.flatMap((r) => (r.user_id ? [[r.user_id, r.role] as const] : [])));
}
