/**
 * One brokerage with people and groups behind a small Supabase client stand-in,
 * for the groups screens (BACKLOG-4293 phase 5).
 *
 * FIXTURE PROVENANCE (every id, name and address invented):
 *   - callRpc() is create_organization_group, rename_organization_group,
 *     archive_organization_group and set_organization_group_members, transcribed
 *     from supabase/migrations/20261230100000_backlog_4293_groups.sql: the same
 *     checks in the same order, the same answer keys and refusal codes.
 *   - table rows: the columns app/dashboard/users/page.tsx selects, and the two
 *     group tables of the same migration.
 *   - MISSING_TABLE: the answer for a table that does not exist, DERIVED from
 *     src/PostgREST/Error.hs, not captured: v13.0.4 and v14.1 build PGRST205;
 *     v12.2.3 has no such error and passes on Postgres's 42P01.
 */

type Row = Record<string, unknown>;
type Answer = { data: unknown; error: unknown; count?: number | null };

const uuid = (n: number) => `00000000-0000-4000-8000-0000004293${n.toString(16).padStart(2, '0')}`; // pii-allow-uuid: invented fixture id
export const ORG = uuid(0xf0);
export const GROUP = { north: uuid(0xa1), south: uuid(0xa2), east: uuid(0xa3), west: uuid(0xa4) } as const;

export const PEOPLE = {
  drew: { id: uuid(0x21), name: 'Drew Admin', role: 'admin' },
  ivy: { id: uuid(0x22), name: 'Ivy Itadmin', role: 'it_admin' },
  blake: { id: uuid(0x23), name: 'Blake Broker', role: 'broker' },
  casey: { id: uuid(0x24), name: 'Casey Broker', role: 'broker' },
  riley: { id: uuid(0x25), name: 'Riley Broker', role: 'broker' },
  alex: { id: uuid(0x26), name: 'Alex Agent', role: 'agent' },
  avery: { id: uuid(0x27), name: 'Avery Agent', role: 'agent' },
  jordan: { id: uuid(0x28), name: 'Jordan Agent', role: 'agent' },
} as const;
export type PersonKey = keyof typeof PEOPLE;
const mail = (name: string) => `${name.split(' ')[0].toLowerCase()}@example.test`;

function memberRow(key: PersonKey): Row {
  const p = PEOPLE[key];
  const [first, last] = p.name.split(' ');
  return {
    id: `member-${key}`, organization_id: ORG, user_id: p.id, role: p.role, license_status: 'active',
    invited_email: null, invited_first_name: null, invited_last_name: null, invitation_token: null,
    invitation_expires_at: null, invited_by: null, invited_at: null, joined_at: '2026-03-03T12:00:00Z',
    last_invited_at: null, created_at: '2026-03-03T12:00:00Z', updated_at: '2026-03-03T12:00:00Z',
    provisioned_by: 'invite', provisioned_at: null, scim_synced_at: null, provisioning_metadata: null,
    idp_groups: null, group_sync_enabled: false,
    user: { id: p.id, email: mail(p.name), first_name: first, last_name: last, display_name: p.name, avatar_url: null },
  };
}
/** An invitation nobody accepted yet: no user_id. */
const INVITED: Row = {
  ...memberRow('alex'), id: 'member-sam', user_id: null, license_status: 'pending', invited_email: 'sam@example.test',
  invitation_token: 'fixture-token', invited_at: '2026-05-01T12:00:00Z', joined_at: null, user: null,
};
/** A billing-only login: role agent, no license, provisioning_metadata.billing_only (20261020180000). */
const BILLING_ONLY: Row = {
  ...memberRow('jordan'), id: 'member-billie', user_id: uuid(0x29), license_status: 'unassigned',
  provisioning_metadata: { billing_only: true },
  user: {
    id: uuid(0x29),
    email: 'billie@example.test',
    first_name: 'Billie',
    last_name: 'Billing',
    display_name: 'Billie Billing',
    avatar_url: null,
  },
};

export const MISSING_TABLE = (t: string, postgrest: 12 | 13 = 13) =>
  postgrest === 13
    ? { code: 'PGRST205', details: null, hint: null, message: `Could not find the table 'public.${t}' in the schema cache` }
    : { code: '42P01', details: null, hint: null, message: `relation "public.${t}" does not exist` };

export interface World {
  members: Row[];
  groups: Row[];
  groupMembers: Row[];
  /** personal_owner_user_id of the organization. */
  personalOwner: string | null;
  caller: PersonKey;
  /** Rows per answer, like PostgREST's max_rows. */
  maxRows: number;
  /** Errors by table or function name; a function entry may be an answer. */
  fail: Record<string, unknown>;
  /** Functions whose next call does its work but whose answer is lost on the way (used up by that call). */
  loseAnswer: string[];
  /** Runs before a function changes anything: another admin's save landing in between. */
  beforeRpc: ((name: string) => void) | null;
  calls: { name: string; args: Row }[];
}
export const world = {} as World;
let made = 0;

/** created_by: Avery's id by default, so nobody who can call the functions. */
export const groupRow = (id: string, name: string, archived_at: string | null = null, created_by: string = PEOPLE.avery.id): Row => ({
  organization_id: ORG, id, name, archived_at, created_by, created_at: '2026-11-01T00:00:00Z', updated_by: created_by, updated_at: '2026-11-01T00:00:00Z',
});
export const inGroup = (group: string, who: PersonKey, group_role: string): Row => ({
  organization_id: ORG, group_id: group, user_id: PEOPLE[who].id, group_role, added_by: null, added_at: '2026-11-01T00:00:00Z',
});

/**
 * A second brokerage whose rows the caller can read too (an admin of both: row
 * security would return them), so a read that forgets its organization shows.
 */
export const OTHER_ORG = uuid(0xf1);
export const OTHER_GROUP = uuid(0xa9);
const OTHER = {
  members: [{ ...memberRow('drew'), id: 'member-other-drew', organization_id: OTHER_ORG, role: 'agent' }],
  groups: [{ ...groupRow(OTHER_GROUP, 'Harbor'), organization_id: OTHER_ORG, created_by: PEOPLE.drew.id }],
  groupMembers: [{ ...inGroup(OTHER_GROUP, 'drew', 'agent'), organization_id: OTHER_ORG }],
};

export function resetWorld(next: Partial<World> = {}): void {
  made = 0;
  Object.assign(world, {
    members: [...(Object.keys(PEOPLE) as PersonKey[]).map(memberRow), INVITED, BILLING_ONLY].map((r) => ({ ...r })),
    groups: [], groupMembers: [], personalOwner: null, caller: 'drew', maxRows: 1000, fail: {}, beforeRpc: null, calls: [], loseAnswer: [],
  }, next);
}
/** North (Blake reviews; Casey, Alex, Avery listed as agents), South (Blake and Casey review Alex), West archived. */
export function withGroups(next: Partial<World> = {}): void {
  resetWorld({
    groups: [groupRow(GROUP.north, 'North office'), groupRow(GROUP.south, 'South office'), groupRow(GROUP.west, 'West office', '2026-12-01T00:00:00Z')],
    groupMembers: [
      inGroup(GROUP.north, 'blake', 'broker'), inGroup(GROUP.north, 'casey', 'agent'), inGroup(GROUP.north, 'alex', 'agent'), inGroup(GROUP.north, 'avery', 'agent'),
      inGroup(GROUP.south, 'blake', 'broker'), inGroup(GROUP.south, 'casey', 'broker'), inGroup(GROUP.south, 'alex', 'agent'),
      inGroup(GROUP.west, 'jordan', 'agent'),
    ],
    ...next,
  });
}
export const setRole = (who: PersonKey, role: string) => {
  world.members.find((m) => m.user_id === PEOPLE[who].id)!.role = role;
};
export const rosterOf = (group: string) =>
  Object.fromEntries(world.groupMembers.filter((m) => m.group_id === group).map((m) => [
    (Object.keys(PEOPLE) as PersonKey[]).find((k) => PEOPLE[k].id === m.user_id) ?? m.user_id, m.group_role,
  ]));

const orgRole = (userId: unknown) => world.members.find((m) => m.organization_id === ORG && m.user_id === userId)?.role;
/** _org_group_admin_ok */
const adminOk = (org: unknown) => org === ORG && world.personalOwner === null && ['admin', 'it_admin'].includes(orgRole(PEOPLE[world.caller].id) as string);
const no = (error: string) => ({ ok: false, error });
// eslint-disable-next-line no-control-regex
const badName = (n: string) => [...n].length < 1 || [...n].length > 80 || /[\u0000-\u001f\u007f]/.test(n);
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function callRpc(name: string, args: Row): unknown {
  const pName = String(args.p_name ?? '').replace(/^ +| +$/g, '');
  const live = (id?: unknown) => world.groups.some((g) => g.archived_at === null && String(g.name).toLowerCase() === pName.toLowerCase() && g.id !== id);
  if (name === 'create_organization_group') {
    if (!adminOk(args.p_org)) return no('not_allowed');
    if (badName(pName)) return no('invalid_name');
    if (live()) return no('name_taken');
    const id = uuid(0xc0 + made++);
    world.groups.push(groupRow(id, pName, null, PEOPLE[world.caller].id));
    return { ok: true, group_id: id };
  }
  const g = world.groups.find((x) => x.id === args.p_group && adminOk(x.organization_id));
  if (!g) return no('not_found');
  if (name === 'archive_organization_group') {
    if (g.archived_at !== null) return { ok: true, group_id: g.id, already_archived: true };
    g.archived_at = '2026-12-25T00:00:00Z';
    return { ok: true, group_id: g.id, already_archived: false };
  }
  if (g.archived_at !== null) return no('archived');
  if (name === 'rename_organization_group') {
    if (badName(pName)) return no('invalid_name');
    if (live(g.id)) return no('name_taken');
    g.name = pName;
    return { ok: true, group_id: g.id };
  }
  if (name !== 'set_organization_group_members') throw new Error(`groupScreensWorld: ${name} not modelled`);
  const list = args.p_members as Row[] | null;
  if (!Array.isArray(list) || list.length > 500) return no('invalid_members');
  const ids = list.map((m) => String(m.user_id ?? '').toLowerCase());
  if (list.some((m) => !UUID.test(String(m.user_id ?? '')) || !['agent', 'broker', 'admin'].includes(String(m.group_role))) || new Set(ids).size !== ids.length) {
    return no('invalid_members');
  }
  if (list.some((m) => orgRole(m.user_id) === undefined)) return no('member_not_in_org');
  if (list.some((m) => m.group_role !== 'agent' && !['broker', 'admin'].includes(orgRole(m.user_id) as string))) return no('role_not_allowed');
  world.groupMembers = world.groupMembers
    .filter((m) => m.group_id !== g.id)
    .concat(list.map((m) => ({ organization_id: ORG, group_id: g.id, user_id: m.user_id, group_role: m.group_role, added_by: PEOPLE[world.caller].id, added_at: '2026-12-25T00:00:00Z' })));
  return { ok: true, group_id: g.id, members: list.length };
}

function rowsOf(table: string): Row[] {
  if (table === 'organization_members') return [...world.members, ...OTHER.members];
  if (table === 'organization_groups') return [...world.groups, ...OTHER.groups];
  if (table === 'organization_group_members') return [...world.groupMembers, ...OTHER.groupMembers];
  if (table === 'organizations') return [{ id: ORG, name: 'Example Realty', max_seats: null, personal_owner_user_id: world.personalOwner }];
  throw new Error(`groupScreensWorld: table ${table} not modelled`);
}

/**
 * The columns each table has: the group tables from the migration, the rest from
 * what app/dashboard/users/page.tsx and lib/users/seatAvailability.ts select.
 * PostgREST refuses any other name with Postgres's 42703.
 */
const COLUMNS: Record<string, string> = {
  organization_groups: 'id organization_id name archived_at created_by created_at updated_by updated_at',
  organization_group_members: 'organization_id group_id user_id group_role added_by added_at',
  organizations: 'id name max_seats personal_owner_user_id',
  organization_members:
    'id organization_id user_id role license_status invited_email invited_first_name invited_last_name invitation_token invitation_expires_at invited_by invited_at joined_at last_invited_at created_at updated_at provisioned_by provisioned_at scim_synced_at provisioning_metadata idp_groups group_sync_enabled',
  users:
    'id email first_name last_name display_name avatar_url oauth_provider oauth_id last_login_at created_at updated_at last_sso_login_at last_sso_provider is_managed scim_external_id sso_only jit_provisioned jit_provisioned_at provisioning_source suspended_at suspension_reason idp_claims',
};
const unknownColumn = (table: string, names: string[]) => names.find((n) => !COLUMNS[table].split(' ').includes(n));
const listOf = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean);

function from(table: string) {
  let missing: string | null = null;
  const uses = (t: string, names: string[]) => {
    const bad = unknownColumn(t, names);
    if (bad) missing ??= `column ${t}.${bad} does not exist`;
  };
  let columns: string[] = [];
  let counted = false;
  let single = false;
  let window: [number, number] | null = null;
  const filters: ((r: Row) => boolean)[] = [];
  const run = (): Answer => {
    if (missing) return { data: null, error: { code: '42703', details: null, hint: null, message: missing }, count: null };
    const cut = (r: Row) => Object.fromEntries(columns.map((c) => [c, r[c]]));
    if (world.fail[table]) return { data: null, error: world.fail[table], count: null };
    const all = rowsOf(table).filter((r) => filters.every((f) => f(r)));
    if (single) return { data: all[0] ? cut(all[0]) : null, error: null };
    const [a, b] = window ?? [0, Infinity];
    return { data: all.slice(a, Math.min(b + 1, a + world.maxRows)).map(cut), error: null, count: counted ? all.length : null };
  };
  const q = {
    select: (list: string, o?: { count?: string }) => {
      counted = o?.count === 'exact';
      const embed = /user:users!organization_members_user_id_public_users_fkey\s*\(([^)]*)\)/.exec(list);
      const own = listOf(embed ? list.replace(embed[0], '') : list);
      uses(table, own);
      if (embed) uses('users', listOf(embed[1]));
      columns = embed ? [...own, 'user'] : own;
      return q;
    },
    eq: (c: string, v: unknown) => (uses(table, [c]), filters.push((r) => r[c] === v), q),
    in: (c: string, v: unknown[]) => (uses(table, [c]), filters.push((r) => v.includes(r[c])), q),
    order: (c: string) => (uses(table, [c]), q),
    range: (a: number, b: number) => ((window = [a, b]), q),
    maybeSingle: () => ((single = true), q),
    then: (ok: (a: Answer) => unknown, bad?: (e: unknown) => unknown) => Promise.resolve().then(run).then(ok, bad),
  };
  return q;
}

export const client = () => ({
  auth: { getUser: async () => ({ data: { user: { id: PEOPLE[world.caller].id } }, error: null }) },
  from,
  rpc: async (name: string, args: Row): Promise<Answer> => {
    world.calls.push({ name, args });
    world.beforeRpc?.(name);
    const f = world.fail[name];
    if (f !== undefined) return f && typeof f === 'object' && 'ok' in f ? { data: f, error: null } : { data: null, error: f };
    const data = callRpc(name, args);
    if (world.loseAnswer.includes(name)) {
      world.loseAnswer = world.loseAnswer.filter((n) => n !== name);
      return { data: null, error: { message: 'TypeError: fetch failed', details: '', hint: '', code: '' } };
    }
    return { data, error: null };
  },
});

/** lib/auth/portalAccess getPortalAccess, for the world's caller. */
export const portalAccess = async () => ({
  access: { kind: 'full', role: PEOPLE[world.caller].role, organizationId: ORG },
  user: { id: PEOPLE[world.caller].id },
  suspended: false,
  orgSuspended: false,
});
