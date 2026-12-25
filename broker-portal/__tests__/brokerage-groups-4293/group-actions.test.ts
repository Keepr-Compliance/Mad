/**
 * @jest-environment node
 *
 * BACKLOG-4293 phase 5: the server actions behind the groups screens, against
 * the write functions transcribed in helpers/groupScreensWorld.ts.
 */
import { GROUP, MISSING_TABLE, ORG, OTHER_GROUP, PEOPLE, client, groupRow, inGroup, portalAccess, resetWorld, rosterOf, setRole, withGroups, world, type PersonKey } from '../helpers/groupScreensWorld';

const mockImpersonating = jest.fn(async (): Promise<unknown> => null);
jest.mock('@/lib/supabase/server', () => ({ createClient: async () => client() }));
jest.mock('@/lib/auth/portalAccess', () => ({ getPortalAccess: () => mockPortalAccess() }));
jest.mock('@/lib/impersonation-guards', () => ({ blockWriteDuringImpersonation: () => mockImpersonating() }));
const mockPortalAccess = jest.fn(async (): Promise<unknown> => portalAccess());

import { archiveGroup, createGroup, findCreatedGroup, saveGroup, savePersonGroups, type GroupSnapshot } from '@/lib/actions/organizationGroups';
import { groupsOfMember, isUngrouped } from '@/lib/groups/model';
import { readGroups, readGroupsWithPeople, type GroupsReader } from '@/lib/groups/read';

const id = (k: PersonKey) => PEOPLE[k].id;
const agent = (k: PersonKey) => ({ userId: id(k), part: 'agent' as const });
const reviewer = (k: PersonKey) => ({ userId: id(k), part: 'reviewer' as const });
const names = () => world.calls.map((c) => c.name);
const reader = () => client() as unknown as GroupsReader;
/** The group as a window opened now would hold it. */
async function snapshot(groupId: string): Promise<GroupSnapshot> {
  const r = await readGroups(reader(), ORG);
  if (r.status !== 'ok') throw new Error(r.status);
  const g = r.groups.find((x) => x.id === groupId)!;
  return { name: g.name, members: g.members };
}
const NORTH_AS_SHOWN = [reviewer('blake'), agent('casey'), agent('alex'), agent('avery')];

beforeEach(() => {
  withGroups();
  mockImpersonating.mockResolvedValue(null);
  mockPortalAccess.mockReset().mockImplementation(async () => portalAccess());
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

const ALL: [string, () => Promise<unknown>][] = [
  ['createGroup', () => createGroup('East office', [agent('alex')])],
  ['saveGroup', async () => saveGroup(GROUP.north, { name: 'New name', people: NORTH_AS_SHOWN }, await snapshot(GROUP.north))],
  ['archiveGroup', () => archiveGroup(GROUP.north)],
  ['savePersonGroups', () => savePersonGroups(id('jordan'), [{ groupId: GROUP.north, part: 'agent', expected: null }])],
];

describe.each(ALL)('%s: who may call it', (_n, call) => {
  it.each(['blake', 'alex'] as const)('a broker or an agent (%s) is refused before any database write', async (who) => {
    world.caller = who;
    expect(await call()).toMatchObject({ ok: false, error: 'not_allowed' });
    expect(world.calls).toEqual([]);
  });

  it('a support session is refused before the caller is even looked up', async () => {
    mockImpersonating.mockResolvedValue({ error: 'read-only' });
    expect(await call()).toMatchObject({ ok: false, error: 'impersonating' });
    expect(mockPortalAccess).not.toHaveBeenCalled();
    expect(world.calls).toEqual([]);
  });

  it('nobody signed in: refused', async () => {
    mockPortalAccess.mockResolvedValue(null);
    expect(await call()).toMatchObject({ ok: false, error: 'not_signed_in' });
    expect(world.calls).toEqual([]);
  });

  it.each(['drew', 'ivy'] as const)('an admin and an IT admin (%s) reach the database', async (who) => {
    world.caller = who;
    await call();
    expect(world.calls.length).toBeGreaterThan(0);
  });
});

describe('createGroup', () => {
  it('creates in the server-side organization, then stores the people with their brokerage role', async () => {
    resetWorld();
    expect(await createGroup('North office', [reviewer('blake'), reviewer('drew'), agent('alex'), agent('casey')])).toEqual({ ok: true });
    expect(world.calls[0]).toEqual({ name: 'create_organization_group', args: { p_org: ORG, p_name: 'North office' } });
    expect(rosterOf(world.groups[0].id as string)).toEqual({ blake: 'broker', drew: 'admin', alex: 'agent', casey: 'agent' });
  });

  it('an IT admin sent as a reviewer is stored as an agent, never as a reviewer', async () => {
    resetWorld();
    expect(await createGroup('North office', [reviewer('ivy')])).toEqual({ ok: true });
    expect(rosterOf(world.groups[0].id as string)).toEqual({ ivy: 'agent' });
  });

  it.each([
    ['', 'invalid_name'],
    ['x'.repeat(81), 'invalid_name'],
    ['north OFFICE', 'name_taken'],
  ])('refused name %j: %s, and no group', async (name, error) => {
    const before = world.groups.length;
    expect(await createGroup(name, [])).toEqual({ ok: false, error });
    expect(world.groups).toHaveLength(before);
  });

  it('the people fail after the group was made: says so and names the group', async () => {
    resetWorld({ fail: { set_organization_group_members: { message: 'timeout' } } });
    const r = await createGroup('North office', [agent('alex')]);
    expect(r).toEqual({ ok: false, error: 'people_not_saved', groupId: world.groups[0].id });
  });

  it('finishing that group afterwards stores the people and makes no second group', async () => {
    resetWorld({ fail: { set_organization_group_members: { message: 'timeout' } } });
    const r = await createGroup('North office', [agent('alex')]);
    world.fail = {};
    const groupId = (r as { groupId: string }).groupId;
    expect(await saveGroup(groupId, { name: 'North office', people: [agent('alex')] }, { name: 'North office', members: [] })).toEqual({ ok: true });
    expect(world.groups).toHaveLength(1);
    expect(rosterOf(groupId)).toEqual({ alex: 'agent' });
    expect(names().filter((n) => n === 'create_organization_group')).toHaveLength(1);
  });

  it('roles cannot be read: nothing is created', async () => {
    resetWorld({ fail: { organization_members: { message: 'timeout' } } });
    expect(await createGroup('North office', [agent('alex')])).toEqual({ ok: false, error: 'failed' });
    expect(world.calls).toEqual([]);
  });

  it('more than 500 people: refused before the database', async () => {
    const many = Array.from({ length: 501 }, (_, i) => ({ userId: `u${i}`, part: 'agent' as const }));
    expect(await createGroup('Big', many)).toEqual({ ok: false, error: 'too_many' });
    expect(world.calls).toEqual([]);
  });
});

describe('findCreatedGroup', () => {
  const known = () => world.groups.map((g) => g.id as string);

  it('a create whose answer was lost: finds the group it made, with its people list, and writes nothing', async () => {
    const before = known();
    world.loseAnswer = ['create_organization_group'];
    expect(await createGroup('Midtown', [agent('alex')])).toEqual({ ok: false, error: 'failed' });
    world.calls = [];
    const made = world.groups.find((g) => g.name === 'Midtown')!;
    expect(await findCreatedGroup(['other', ' MIDTOWN '], before)).toEqual({ ok: true, group: { id: made.id, name: 'Midtown', members: [] } });
    expect(world.calls).toEqual([]);
  });

  it.each<[string, () => string[]]>([
    ['made by someone else', () => (world.groups.push(groupRow(GROUP.east, 'Midtown', null, id('ivy'))), [])],
    ['already there when the window opened', () => (world.groups.push(groupRow(GROUP.east, 'Midtown', null, id('drew'))), [GROUP.east])],
    ['archived', () => (world.groups.push(groupRow(GROUP.east, 'Midtown', '2026-12-02T00:00:00Z', id('drew'))), [])],
    ['of another name', () => (world.groups.push(groupRow(GROUP.east, 'Uptown', null, id('drew'))), [])],
  ])('a group %s is not taken for it', async (_l, arrange) => {
    expect(await findCreatedGroup(['Midtown'], arrange())).toEqual({ ok: true, group: null });
  });

  it("the caller's group of that name in another brokerage is not taken for it", async () => {
    expect(await findCreatedGroup(['Harbor'], [])).toEqual({ ok: true, group: null });
    // Nor does it hide the one made here.
    world.groups.push(groupRow(GROUP.east, 'Harbor', null, id('drew')));
    expect(await findCreatedGroup(['Harbor'], [])).toMatchObject({ ok: true, group: { id: GROUP.east } });
  });

  it('the groups cannot be read: says so, never "none"', async () => {
    world.fail = { organization_groups: { code: '57014', message: 'timeout' } };
    expect(await findCreatedGroup(['Midtown'], [])).toEqual({ ok: false, error: 'not_read' });
  });

  it.each(['blake', 'alex'] as const)('a broker or an agent (%s) is refused', async (who) => {
    world.caller = who;
    expect(await findCreatedGroup(['Midtown'], [])).toEqual({ ok: false, error: 'not_allowed' });
  });
});

describe("another brokerage's group, which the caller could read", () => {
  it('is not found, and no write is even tried', async () => {
    expect(await saveGroup(OTHER_GROUP, { name: 'Mine now', people: [] }, { name: 'Harbor', members: [] })).toEqual({ ok: false, error: 'not_found' });
    expect(await savePersonGroups(id('drew'), [{ groupId: OTHER_GROUP, part: null, expected: 'agent' }])).toMatchObject({ ok: false, error: 'not_found' });
    expect(world.calls).toEqual([]);
  });

  it('is in no list, nor are its people', async () => {
    const r = await readGroupsWithPeople(reader(), ORG);
    if (r.status !== 'ok') throw new Error(r.status);
    expect(r.groups.map((g) => g.name)).not.toContain('Harbor');
    expect(r.people.filter((p) => p.userId === id('drew')).map((p) => p.role)).toEqual(['admin']);
  });
});

describe('saveGroup', () => {
  it('renames and stores the new list', async () => {
    const seen = await snapshot(GROUP.north);
    const people = [reviewer('blake'), agent('alex'), agent('jordan')];
    expect(await saveGroup(GROUP.north, { name: 'Downtown', people }, seen)).toEqual({ ok: true });
    expect(world.groups.find((g) => g.id === GROUP.north)!.name).toBe('Downtown');
    expect(rosterOf(GROUP.north)).toEqual({ blake: 'broker', alex: 'agent', jordan: 'agent' });
  });

  it('a name change alone does not rewrite the people, and the other way round', async () => {
    const seen = await snapshot(GROUP.north);
    await saveGroup(GROUP.north, { name: 'Downtown', people: NORTH_AS_SHOWN }, seen);
    expect(names()).toEqual(['rename_organization_group']);
    world.calls = [];
    await saveGroup(GROUP.north, { name: 'Downtown', people: NORTH_AS_SHOWN.slice(1) }, { ...seen, name: 'Downtown' });
    expect(names()).toEqual(['set_organization_group_members']);
  });

  it('someone else added a person after the window opened: nothing is written and that person stays', async () => {
    const seen = await snapshot(GROUP.north);
    world.groupMembers.push(inGroup(GROUP.north, 'jordan', 'agent'));
    const r = await saveGroup(GROUP.north, { name: 'North office', people: NORTH_AS_SHOWN.slice(0, 3) }, seen);
    expect(r).toEqual({ ok: false, error: 'changed' });
    expect(world.calls).toEqual([]);
    expect(rosterOf(GROUP.north)).toHaveProperty('jordan', 'agent');
  });

  it('someone else renamed it after the window opened: a different new name is not written', async () => {
    const seen = await snapshot(GROUP.north);
    world.groups.find((g) => g.id === GROUP.north)!.name = 'Harbor';
    expect(await saveGroup(GROUP.north, { name: 'Downtown', people: NORTH_AS_SHOWN }, seen)).toEqual({ ok: false, error: 'changed' });
    expect(world.calls).toEqual([]);
  });

  it('a retry of a save that had already landed is a success, not a conflict', async () => {
    const seen = await snapshot(GROUP.north);
    const next = { name: 'North office', people: NORTH_AS_SHOWN.slice(0, 2) };
    await saveGroup(GROUP.north, next, seen);
    world.calls = [];
    expect(await saveGroup(GROUP.north, next, seen)).toEqual({ ok: true });
    expect(world.calls).toEqual([]);
  });

  it('a reviewer who became an agent: the next save stores them as an agent instead of being refused', async () => {
    setRole('blake', 'agent');
    const seen = await snapshot(GROUP.north);
    expect(seen.members.find((m) => m.userId === id('blake'))!.groupRole).toBe('broker');
    const people = [agent('blake'), agent('casey'), agent('alex')];
    expect(await saveGroup(GROUP.north, { name: 'North office', people }, seen)).toEqual({ ok: true });
    expect(rosterOf(GROUP.north).blake).toBe('agent');
  });

  it.each([
    ['archived', GROUP.west, 'archived'],
    ['not in this brokerage', GROUP.east, 'not_found'],
  ])('a group that is %s: refused', async (_l, groupId, error) => {
    expect(await saveGroup(groupId, { name: 'X', people: [] }, { name: 'X', members: [] })).toEqual({ ok: false, error });
    expect(world.calls).toEqual([]);
  });

  it("the database's own refusals come back as they are", async () => {
    const seen = await snapshot(GROUP.north);
    expect(await saveGroup(GROUP.north, { name: 'South office', people: NORTH_AS_SHOWN }, seen)).toEqual({ ok: false, error: 'name_taken' });
    const gone = { userId: '00000000-0000-4000-8000-00000042939f', part: 'agent' as const }; // pii-allow-uuid: invented fixture id
    expect(await saveGroup(GROUP.north, { name: 'North office', people: [...NORTH_AS_SHOWN, gone] }, seen)).toMatchObject({ ok: false, error: 'member_not_in_org' });
  });

  it('the name was saved and the people were not: says which', async () => {
    const seen = await snapshot(GROUP.north);
    world.fail = { set_organization_group_members: { ok: false, error: 'member_not_in_org' } };
    expect(await saveGroup(GROUP.north, { name: 'Downtown', people: [] }, seen)).toEqual({ ok: false, error: 'member_not_in_org', renamed: true });
  });
});

describe('savePersonGroups', () => {
  it("changes only this person's row: someone added by another admin meanwhile stays", async () => {
    world.groupMembers.push(inGroup(GROUP.south, 'avery', 'agent'));
    const r = await savePersonGroups(id('jordan'), [{ groupId: GROUP.south, part: 'agent', expected: null }]);
    expect(r).toEqual({ ok: true });
    expect(rosterOf(GROUP.south)).toEqual({ blake: 'broker', casey: 'broker', alex: 'agent', avery: 'agent', jordan: 'agent' });
  });

  it('adds, changes and removes in several groups', async () => {
    const r = await savePersonGroups(id('casey'), [
      { groupId: GROUP.north, part: 'reviewer', expected: 'agent' },
      { groupId: GROUP.south, part: null, expected: 'broker' },
    ]);
    expect(r).toEqual({ ok: true });
    expect(rosterOf(GROUP.north).casey).toBe('broker');
    expect(rosterOf(GROUP.south)).not.toHaveProperty('casey');
  });

  it("this person's own row was changed by someone else: not overwritten", async () => {
    world.groupMembers.find((m) => m.group_id === GROUP.north && m.user_id === id('casey'))!.group_role = 'broker';
    const r = await savePersonGroups(id('casey'), [{ groupId: GROUP.north, part: null, expected: 'agent' }]);
    expect(r).toMatchObject({ ok: false, error: 'changed', groupName: 'North office' });
    expect(rosterOf(GROUP.north).casey).toBe('broker');
  });

  it('another person in the group is a demoted reviewer: they are stored as an agent, and the save goes through', async () => {
    setRole('blake', 'agent');
    expect(await savePersonGroups(id('jordan'), [{ groupId: GROUP.north, part: 'agent', expected: null }])).toEqual({ ok: true });
    expect(rosterOf(GROUP.north)).toMatchObject({ blake: 'agent', jordan: 'agent' });
  });

  it('the second group fails: names it and lists the one already saved', async () => {
    world.groups.find((g) => g.id === GROUP.south)!.archived_at = '2026-12-02T00:00:00Z';
    const r = await savePersonGroups(id('jordan'), [
      { groupId: GROUP.north, part: 'agent', expected: null },
      { groupId: GROUP.south, part: 'agent', expected: null },
    ]);
    expect(r).toEqual({ ok: false, error: 'archived', groupName: 'South office', savedGroupIds: [GROUP.north] });
    expect(rosterOf(GROUP.north).jordan).toBe('agent');
  });
});

describe('archiveGroup', () => {
  it('archives, and archiving again is still a success', async () => {
    expect(await archiveGroup(GROUP.north)).toEqual({ ok: true });
    expect(world.groups.find((g) => g.id === GROUP.north)!.archived_at).not.toBeNull();
    expect(await archiveGroup(GROUP.north)).toEqual({ ok: true });
  });
});

describe('the member rules, given every group of the brokerage', () => {
  it('a membership in an archived group does not count', async () => {
    const r = await readGroups(reader(), ORG);
    if (r.status !== 'ok') throw new Error(r.status);
    const jordan = { user_id: id('jordan'), role: 'agent' as const };
    expect(r.groups.filter((g) => g.members.some((m) => m.userId === jordan.user_id)).map((g) => g.archived)).toEqual([true]);
    expect(groupsOfMember(jordan, r.groups)).toEqual([]);
    expect(isUngrouped(jordan, r.groups)).toBe(true);
  });
});

describe('the reads', () => {
  it('every page is read, however short the server cuts an answer', async () => {
    world.maxRows = 3;
    const r = await readGroupsWithPeople(reader(), ORG);
    if (r.status !== 'ok') throw new Error(r.status);
    expect(r.groups.map((g) => [g.name, g.archived, g.members.length])).toEqual([
      ['North office', false, 4],
      ['South office', false, 3],
      ['West office', true, 1],
    ]);
    expect(r.people).toHaveLength(9);
  });

  it('people: everyone who accepted their invite, named as on Users, billing-only logins marked', async () => {
    const r = await readGroupsWithPeople(reader(), ORG);
    if (r.status !== 'ok') throw new Error(r.status);
    expect(r.people.filter((p) => p.billingOnly).map((p) => p.name)).toEqual(['Billie Billing']);
    expect(r.people.some((p) => p.email === 'sam@example.test')).toBe(false);
  });

  it('no group tables, or a personal organization: absent. A failed read: failed', async () => {
    world.fail = { organization_groups: MISSING_TABLE('organization_groups') };
    expect(await readGroups(reader(), ORG)).toEqual({ status: 'absent' });
    world.fail = { organization_groups: MISSING_TABLE('organization_groups', 12) };
    expect(await readGroups(reader(), ORG)).toEqual({ status: 'absent' });
    world.fail = { organization_group_members: { code: '57014', message: 'canceling statement due to statement timeout' } };
    expect(await readGroups(reader(), ORG)).toEqual({ status: 'failed' });
    expect(await readGroupsWithPeople(reader(), ORG)).toEqual({ status: 'failed' });
    resetWorld({ personalOwner: id('drew'), groups: [groupRow(GROUP.north, 'North office')] });
    expect(await readGroupsWithPeople(reader(), ORG)).toEqual({ status: 'absent' });
  });
});
