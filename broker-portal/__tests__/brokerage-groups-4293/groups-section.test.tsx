/**
 * BACKLOG-4293: the Groups section of the Users page (?tab=groups), its card
 * and its windows, and who gets it. The real page, components, actions and reads run; the database is
 * helpers/groupScreensWorld.ts. The texts are typed here as the approved
 * design has them.
 */
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { GROUP, MISSING_TABLE, ORG, PEOPLE, client, groupRow, inGroup, portalAccess, resetWorld, rosterOf, setRole, withGroups, world, type PersonKey } from '../helpers/groupScreensWorld';

const mockImpersonation = jest.fn(async (): Promise<unknown> => null);
const mockRefresh = jest.fn();
jest.mock('@/lib/supabase/server', () => ({ createClient: async () => client() }));
jest.mock('@/lib/auth/portalAccess', () => ({ getPortalAccess: () => portalAccess() }));
jest.mock('@/lib/impersonation', () => ({ getImpersonationSession: () => mockImpersonation() }));
jest.mock('@/lib/impersonation-guards', () => ({
  blockWriteDuringImpersonation: async () => null,
  getDataClient: async () => ({ client: client(), organizationId: ORG, targetUserId: PEOPLE.drew.id }),
}));
jest.mock('@/lib/actions/resendInvite', () => ({ resendInvite: jest.fn() }));
jest.mock('@/lib/actions/inviteUser', () => ({ inviteUser: jest.fn() }));
jest.mock('@/lib/feature-gate', () => ({ isFeatureEnabledFailClosed: async () => false }));
jest.mock('@/lib/domain/claimView', () => ({ loadVerifiedDomains: async () => [] }));
jest.mock('@/lib/aiApps/teamToolsSwitch', () => ({ readAiTeamToolsState: async () => null }));
jest.mock('@/lib/aiApps/connectionsSwitch', () => ({ readAiConnectionsState: async () => null }));
jest.mock('@/lib/actions/scim', () => ({ getConsentStatus: async () => null, getRetentionPolicy: async () => ({ retentionYears: 7 }) }));
jest.mock('@/components/settings/PeopleCard', () => ({ PeopleCard: () => <div data-testid="people-card" /> }));
jest.mock('next/navigation', () => ({ useRouter: () => ({ refresh: mockRefresh, push: jest.fn() }),
  redirect: (to: string) => {
    throw new Error(`redirect:${to}`);
  },
}));

/** Set to lose the browser's answer to the next createGroup, after the server did all of it. */
const mockLost = { create: false };
jest.mock('@/lib/actions/organizationGroups', () => {
  const actual = jest.requireActual('@/lib/actions/organizationGroups');
  return {
    ...actual,
    createGroup: async (...a: unknown[]) => {
      const answer = await actual.createGroup(...a);
      if (!mockLost.create) return answer;
      mockLost.create = false;
      throw new TypeError('Failed to fetch');
    },
  };
});

import SettingsPage from '@/app/dashboard/settings/page';
import UsersPage from '@/app/dashboard/users/page';
import { CHECK_AGAIN_MS } from '@/components/users/GroupDialog';

const NOTICE =
  'When you save this group, brokers will see only the deals of people in their own groups. A broker in no group sees only their own deals. Agents in no group are seen only by admins.';
const user = userEvent.setup();
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const dialog = () => screen.getByRole('dialog');
const rowOf = (name: string) => screen.getAllByTestId('group-row').find((r) => r.textContent!.includes(name))!;
const personRow = (name: string) => screen.getAllByTestId('group-person').find((r) => r.textContent!.includes(name))!;
const partOf = (name: string) => within(personRow(name)).queryByRole('combobox') as HTMLSelectElement | null;
const save = () => user.click(button('Save'));

const usersAt = (tab?: string | string[]) => UsersPage({ searchParams: Promise.resolve(tab === undefined ? {} : { tab }) });
const groupsCard = () => screen.queryByRole('heading', { name: 'Groups' });
const userList = () => document.querySelector('table');
const sections = () => screen.queryByRole('navigation', { name: 'Users and groups' });
async function openGroups(caller: PersonKey = 'drew') {
  world.caller = caller;
  const view = render(await usersAt('groups'));
  mockRefresh.mockImplementation(async () => {
    const next = await usersAt('groups');
    act(() => view.rerender(next));
  });
  await screen.findByText("Manage your organization's team members");
}
async function addPerson(name: string) {
  await user.click(screen.getByLabelText('Add a person', { selector: 'button' }));
  await user.click(screen.getByRole('option', { name: new RegExp(name) }));
}
async function openEdit(name: string) {
  await user.click(button(`Edit ${name}`));
}

beforeEach(() => {
  resetWorld();
  mockImpersonation.mockResolvedValue(null);
  mockRefresh.mockReset();
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  jest.restoreAllMocks();
});

describe('the card', () => {
  it.each(['drew', 'ivy'] as const)('no groups yet (%s): the card, its line, the empty text and Add group', async (who) => {
    await openGroups(who);
    expect(screen.getByRole('heading', { name: 'Groups' })).toBeInTheDocument();
    expect(screen.getByText('Reviewers see the deals submitted by people in their groups. Admins see all deals.')).toBeInTheDocument();
    expect(screen.getByText('There are no active groups. Brokers see the deals of every agent.')).toBeInTheDocument();
    expect(button('Add group')).toBeEnabled();
  });

  it('with groups: agents counted, reviewers named, archived last without a button', async () => {
    withGroups();
    world.groups.push(groupRow(GROUP.east, 'East office'));
    world.groupMembers.push(inGroup(GROUP.east, 'jordan', 'agent'));
    await openGroups();
    const rows = screen.getAllByTestId('group-row').map((r) => r.textContent);
    expect(rows).toEqual([
      'East office1 agentNo reviewer yetEdit',
      'North office3 agentsReviewer: Blake BrokerEdit',
      'South office1 agentReviewers: Blake Broker, Casey BrokerEdit',
      'West officeArchived',
    ]);
    expect(within(rowOf('West office')).queryByRole('button')).toBeNull();
    expect(screen.queryByText(/There are no active groups/)).toBeNull();
  });

  it('more than three reviewers: three names, then how many more', async () => {
    resetWorld({ groups: [groupRow(GROUP.north, 'North office')], groupMembers: (['drew', 'blake', 'casey', 'riley'] as const).map((k) => inGroup(GROUP.north, k, PEOPLE[k].role)) });
    await openGroups();
    expect(rowOf('North office')).toHaveTextContent('Reviewers: Blake Broker, Casey Broker, Drew Admin +1 more');
  });

  it('only an archived group: the empty text above it', async () => {
    resetWorld({ groups: [groupRow(GROUP.west, 'West office', '2026-12-01T00:00:00Z')] });
    await openGroups();
    expect(screen.getByText(/There are no active groups/)).toBeInTheDocument();
    expect(rowOf('West office')).toHaveTextContent('Archived');
  });

  it('the groups cannot be read: says so and offers nothing', async () => {
    world.fail = { organization_groups: { code: '57014', message: 'timeout' } };
    await openGroups();
    expect(screen.getByText('Groups could not be loaded.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add group' })).toBeNull();
  });

  it.each<[string, () => void]>([
    ['the database has no group tables', () => (world.fail = { organization_groups: MISSING_TABLE('organization_groups') })],
    ['a personal organization', () => (world.personalOwner = PEOPLE.drew.id)],
  ])('no Groups section: %s: the link gives the Users list, without a switch', async (_l, arrange) => {
    arrange();
    for (const tab of ['groups', undefined]) {
      render(await usersAt(tab));
      expect([tab, groupsCard(), sections(), userList() !== null]).toEqual([tab, null, null, true]);
      cleanup();
    }
  });
});

describe('the two sections', () => {
  beforeEach(() => withGroups());
  const links = () => within(sections()!).getAllByRole('link').map((l) => [l.textContent, l.getAttribute('href'), l.getAttribute('aria-current')]);

  it.each(['drew', 'ivy'] as const)('?tab=groups (%s): Groups, and only Groups', async (who) => {
    await openGroups(who);
    expect(groupsCard()).toBeInTheDocument();
    expect(userList()).toBeNull();
    expect(links()).toEqual([
      ['Users', '/dashboard/users', null],
      ['Groups', '/dashboard/users?tab=groups', 'page'],
    ]);
  });

  it.each<[string, string | string[] | undefined]>([
    ['no tab', undefined],
    ['users', 'users'],
    ['an unknown one', 'billing'],
    ['another case', 'Groups'],
    ['empty', ''],
    ['the name of an object member', 'constructor'],
    ['another object member', '__proto__'],
    ['given twice', ['groups', 'groups']],
  ])('tab %s: Users, and only Users', async (_l, tab) => {
    render(await usersAt(tab));
    expect(userList()).toBeInTheDocument();
    expect(groupsCard()).toBeNull();
    expect(links()).toEqual([
      ['Users', '/dashboard/users', 'page'],
      ['Groups', '/dashboard/users?tab=groups', null],
    ]);
  });

  it('the groups cannot be read: the switch stays, so the card can say so', async () => {
    world.fail = { organization_groups: { code: '57014', message: 'timeout' } };
    render(await usersAt());
    expect(links()).toHaveLength(2);
    expect(userList()).toBeInTheDocument();
  });

  it.each(['blake', 'alex'] as const)('%s (no admin): sent to the dashboard, whatever the tab', async (who) => {
    world.caller = who;
    for (const tab of ['groups', undefined]) await expect(usersAt(tab)).rejects.toThrow('redirect:/dashboard');
  });

  it('a support session: the read-only Users list, no switch, whatever the tab', async () => {
    mockImpersonation.mockResolvedValue({ target_user_id: PEOPLE.drew.id });
    render(await usersAt('groups'));
    expect(screen.getByText('Read-only during support session')).toBeInTheDocument();
    expect(userList()).toBeInTheDocument();
    expect(groupsCard()).toBeNull();
    expect(sections()).toBeNull();
  });
});

describe('organization settings no longer has the card', () => {
  beforeEach(() => withGroups());

  it.each(['drew', 'ivy'] as const)('%s: the settings page without Groups', async (who) => {
    world.caller = who;
    render(await SettingsPage());
    expect(await screen.findByText('Manage your organization settings')).toBeInTheDocument();
    expect(screen.getByTestId('people-card')).toBeInTheDocument();
    expect(groupsCard()).toBeNull();
    expect(screen.queryByText('North office')).toBeNull();
  });

  it('a broker still gets the People-only page', async () => {
    world.caller = 'blake';
    render(await SettingsPage());
    expect(screen.getByTestId('people-card')).toBeInTheDocument();
    expect(screen.queryByText('Manage your organization settings')).toBeNull();
    expect(groupsCard()).toBeNull();
  });
});

describe('adding a group', () => {
  it('the first one: the notice is on screen, and saving stores the group and its people', async () => {
    await openGroups();
    await user.click(button('Add group'));
    expect(dialog()).toHaveTextContent('Pick agents, and the brokers or admins who review their deals.');
    expect(within(dialog()).getByText(NOTICE)).toBeInTheDocument();
    expect(within(dialog()).getByText('No one added')).toBeInTheDocument();
    expect(within(dialog()).getByText('Not listed? People appear here after they accept their invite.')).toBeInTheDocument();
    await user.type(screen.getByLabelText('Group name'), 'North office');
    await addPerson('Blake Broker');
    await addPerson('Alex Agent');
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(rosterOf(world.groups[0].id as string)).toEqual({ blake: 'broker', alex: 'agent' });
    expect(rowOf('North office')).toHaveTextContent('Reviewer: Blake Broker');
  });

  it('a group is already active: no notice', async () => {
    withGroups();
    await openGroups();
    await user.click(button('Add group'));
    expect(dialog()).toHaveTextContent('Group name');
    expect(screen.queryByText(NOTICE)).toBeNull();
  });

  it('only archived groups left: the notice is back', async () => {
    resetWorld({ groups: [groupRow(GROUP.west, 'West office', '2026-12-01T00:00:00Z')] });
    await openGroups();
    await user.click(button('Add group'));
    expect(within(dialog()).getByText(NOTICE)).toBeInTheDocument();
  });

  it('who is offered: agents, brokers and admins who accepted; not IT admins, billing-only logins or invitations', async () => {
    await openGroups();
    await user.click(button('Add group'));
    await user.click(screen.getByLabelText('Add a person', { selector: 'button' }));
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Alex Agentalex@example.test · Agent',
      'Avery Agentavery@example.test · Agent',
      'Blake Brokerblake@example.test · Broker',
      'Casey Brokercasey@example.test · Broker',
      'Drew Admindrew@example.test · Admin',
      'Jordan Agentjordan@example.test · Agent',
      'Riley Brokerriley@example.test · Broker',
    ]);
  });

  it('the choice: a broker and an admin start as Reviewer and can be Agent; an agent has no choice', async () => {
    await openGroups();
    await user.click(button('Add group'));
    await addPerson('Blake Broker');
    await addPerson('Drew Admin');
    await addPerson('Alex Agent');
    expect(partOf('Blake Broker')!.value).toBe('reviewer');
    expect(Array.from(partOf('Drew Admin')!.options).map((o) => o.text)).toEqual(['Agent', 'Reviewer']);
    expect(partOf('Alex Agent')).toBeNull();
    await user.selectOptions(partOf('Blake Broker')!, 'agent');
    await user.type(screen.getByLabelText('Group name'), 'North office');
    await save();
    await waitFor(() => expect(world.groups).toHaveLength(1));
    expect(rosterOf(world.groups[0].id as string)).toEqual({ blake: 'agent', drew: 'admin', alex: 'agent' });
  });

  it('names: empty, and taken, are said under the field and nothing is created', async () => {
    withGroups();
    await openGroups();
    await user.click(button('Add group'));
    await save();
    expect(screen.getByText('Enter a name of 1 to 80 characters.')).toBeInTheDocument();
    expect(world.calls).toEqual([]);
    await user.type(screen.getByLabelText('Group name'), 'north office');
    await save();
    expect(await screen.findByText('A group with this name already exists.')).toBeInTheDocument();
    expect(world.groups).toHaveLength(3);
  });

  it('created but its people not saved: says so, and Save again finishes that group instead of making a second one', async () => {
    world.fail = { set_organization_group_members: { message: 'timeout' } };
    await openGroups();
    await user.click(button('Add group'));
    await user.type(screen.getByLabelText('Group name'), 'North office');
    await addPerson('Alex Agent');
    await save();
    expect(await screen.findByText('The group was created, but its people were not saved. Try again.')).toBeInTheDocument();
    expect(screen.queryByText(NOTICE)).toBeNull();
    world.fail = {};
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(world.groups).toHaveLength(1);
    expect(world.calls.filter((c) => c.name === 'create_organization_group')).toHaveLength(1);
    expect(rosterOf(world.groups[0].id as string)).toEqual({ alex: 'agent' });
  });

  it('created but not finished, then renamed in the window: still one group, with the new name', async () => {
    world.fail = { set_organization_group_members: { message: 'timeout' } };
    await openGroups();
    await user.click(button('Add group'));
    await user.type(screen.getByLabelText('Group name'), 'North office');
    await addPerson('Alex Agent');
    await save();
    await screen.findByText(/its people were not saved/);
    world.fail = {};
    await user.type(screen.getByLabelText('Group name'), ' 2');
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(world.groups.map((g) => g.name)).toEqual(['North office 2']);
  });
});

describe("a create whose answer never came", () => {
  const creates = () => world.calls.filter((c) => c.name === 'create_organization_group').length;
  const live = () => world.groups.map((g) => g.name);
  const fillIn = async () => {
    await user.click(button('Add group'));
    await user.type(screen.getByLabelText('Group name'), 'North office');
    await addPerson('Alex Agent');
  };

  it('the group was made: it is looked up, finished and shown, in one Save', async () => {
    world.loseAnswer = ['create_organization_group'];
    await openGroups();
    await fillIn();
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(live()).toEqual(['North office']);
    expect(rosterOf(world.groups[0].id as string)).toEqual({ alex: 'agent' });
    expect(rowOf('North office')).toBeInTheDocument();
    expect(screen.queryByText(/There are no active groups/)).toBeNull();
  });

  it("the browser lost it after the server stored the people too: taken as saved", async () => {
    mockLost.create = true;
    await openGroups();
    await fillIn();
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(live()).toEqual(['North office']);
    expect(world.calls.map((c) => c.name)).toEqual(['create_organization_group', 'set_organization_group_members']);
  });

  it.each([
    ['Save again', ''],
    ['another name', ' 2'],
  ])('its people fail as well, then %s: still one group', async (_l, more) => {
    world.loseAnswer = ['create_organization_group'];
    world.fail = { set_organization_group_members: { message: 'timeout' } };
    await openGroups();
    await fillIn();
    await save();
    expect(await within(dialog()).findByRole('alert')).toHaveTextContent('The group was created, but its people were not saved. Try again.');
    expect(screen.queryByText(NOTICE)).toBeNull();
    expect(screen.queryByText(/There are no active groups/)).toBeNull();
    world.fail = {};
    if (more) await user.type(screen.getByLabelText('Group name'), more);
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(live()).toEqual([`North office${more}`]);
    expect(creates()).toBe(1);
    expect(rosterOf(world.groups[0].id as string)).toEqual({ alex: 'agent' });
  });

  it('nothing was made: says it failed, and Save creates it once', async () => {
    world.fail = { create_organization_group: { message: 'TypeError: fetch failed' } };
    await openGroups();
    await fillIn();
    await save();
    expect(await within(dialog()).findByRole('alert')).toHaveTextContent('Something went wrong. Please try again.');
    world.fail = {};
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(live()).toEqual(['North office']);
  });

  it('it landed only after the look-up, and the next Save has another name: that Save finds it and makes no second group', async () => {
    world.fail = { create_organization_group: { message: 'TypeError: fetch failed' } };
    await openGroups();
    await fillIn();
    await save();
    await within(dialog()).findByRole('alert');
    world.fail = {};
    world.groups.push(groupRow(GROUP.north, 'North office', null, PEOPLE.drew.id));
    await user.type(screen.getByLabelText('Group name'), ' 2');
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(live()).toEqual(['North office 2']);
    expect(creates()).toBe(1);
  });

  it('it lands between that look-up and the next create: "taken" is then this group, not a refusal', async () => {
    world.fail = { create_organization_group: { message: 'TypeError: fetch failed' } };
    await openGroups();
    await fillIn();
    await save();
    await within(dialog()).findByRole('alert');
    world.fail = {};
    world.beforeRpc = (name) => {
      if (name === 'create_organization_group') world.groups.push(groupRow(GROUP.north, 'North office', null, PEOPLE.drew.id));
      world.beforeRpc = null;
    };
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(live()).toEqual(['North office']);
    expect(rosterOf(GROUP.north)).toEqual({ alex: 'agent' });
  });

  it('the groups cannot be read either: says so, Save stays off, no second create; once readable the group is taken over', async () => {
    world.loseAnswer = ['create_organization_group'];
    await openGroups();
    await fillIn();
    world.fail = { organization_groups: { code: '57014', message: 'timeout' } };
    jest.useFakeTimers();
    const click = (name: string) => act(async () => button(name).click());
    const wait = () => act(async () => jest.advanceTimersByTimeAsync(CHECK_AGAIN_MS));
    try {
      await click('Save');
      await act(async () => jest.advanceTimersByTimeAsync(0));
      expect(within(dialog()).getByRole('alert')).toHaveTextContent('Groups could not be loaded.');
      expect(button('Save')).toBeDisabled();
      // The failed refresh behind the window did not empty it.
      expect(personRow('Alex Agent')).toBeInTheDocument();
      await click('Save');
      await wait();
      expect(button('Save')).toBeDisabled();
      expect(creates()).toBe(1);
      world.fail = {};
      await wait();
      expect(within(dialog()).getByRole('alert')).toHaveTextContent('The group was created, but its people were not saved. Try again.');
      expect(button('Save')).toBeEnabled();
      await click('Save');
      await act(async () => jest.advanceTimersByTimeAsync(0));
    } finally {
      jest.useRealTimers();
    }
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(live()).toEqual(['North office']);
    expect(creates()).toBe(1);
    expect(rosterOf(world.groups[0].id as string)).toEqual({ alex: 'agent' });
  });

  it('the server had stored the people too, and the list is edited before the look-up works: saved, not called a change by someone else', async () => {
    mockLost.create = true;
    await openGroups();
    await fillIn();
    world.beforeRpc = (name) => {
      if (name === 'set_organization_group_members') world.fail = { organization_groups: { code: '57014', message: 'timeout' } };
    };
    jest.useFakeTimers();
    const click = (name: string) => act(async () => button(name).click());
    try {
      await click('Save');
      await act(async () => jest.advanceTimersByTimeAsync(0));
      expect(button('Save')).toBeDisabled();
      await click('Remove Alex Agent');
      world.beforeRpc = null;
      world.fail = {};
      await act(async () => jest.advanceTimersByTimeAsync(CHECK_AGAIN_MS));
      expect(within(dialog()).queryByRole('alert')).toBeNull();
      await click('Save');
      await act(async () => jest.advanceTimersByTimeAsync(0));
    } finally {
      jest.useRealTimers();
    }
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(live()).toEqual(['North office']);
    expect(rosterOf(world.groups[0].id as string)).toEqual({});
  });

  it('someone else made a group of that name: not taken over, the name is refused', async () => {
    await openGroups();
    await fillIn();
    world.groups.push(groupRow(GROUP.north, 'North office', null, PEOPLE.ivy.id));
    await save();
    expect(await screen.findByText('A group with this name already exists.')).toBeInTheDocument();
    expect(rosterOf(GROUP.north)).toEqual({});
    // The card behind was refreshed and shows it.
    expect(screen.queryByText(/There are no active groups/)).toBeNull();
  });
});

describe('editing a group', () => {
  beforeEach(() => withGroups());

  it('shows the people with reviewers first; Save waits for a change', async () => {
    await openGroups();
    await openEdit('North office');
    expect(dialog()).toHaveTextContent('Edit group');
    expect(screen.getAllByTestId('group-person').map((r) => r.querySelector('span')!.textContent)).toEqual([
      'Blake Broker', 'Alex Agent', 'Avery Agent', 'Casey Broker',
    ]);
    expect(partOf('Casey Broker')!.value).toBe('agent');
    expect(screen.getByRole('combobox', { name: 'Role for Blake Broker in North office' })).toBeInTheDocument();
    expect(button('Save')).toBeDisabled();
    await user.click(button('Remove Avery Agent'));
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(rosterOf(GROUP.north)).toEqual({ blake: 'broker', casey: 'agent', alex: 'agent' });
  });

  it('a reviewer who became an agent shows as Agent, with no choice, and the next save stores that', async () => {
    setRole('blake', 'agent');
    await openGroups();
    expect(rowOf('North office')).toHaveTextContent('4 agentsNo reviewer yet');
    await openEdit('North office');
    expect(partOf('Blake Broker')).toBeNull();
    await user.click(button('Remove Avery Agent'));
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(rosterOf(GROUP.north)).toEqual({ blake: 'agent', casey: 'agent', alex: 'agent' });
  });

  it('an IT admin already in a group is listed, gets no Reviewer choice, and can be removed', async () => {
    world.groupMembers.push(inGroup(GROUP.north, 'ivy', 'agent'));
    await openGroups();
    await openEdit('North office');
    expect(partOf('Ivy Itadmin')).toBeNull();
    expect(button('Remove Ivy Itadmin')).toBeEnabled();
  });

  it('another admin adds someone while the window is open: Save does not drop them', async () => {
    await openGroups();
    await openEdit('North office');
    world.groupMembers.push(inGroup(GROUP.north, 'jordan', 'agent'));
    await user.click(button('Remove Avery Agent'));
    await save();
    expect(await screen.findByText('Someone changed this group while you were editing. Close this window and open it again.')).toBeInTheDocument();
    expect(rosterOf(GROUP.north)).toMatchObject({ jordan: 'agent', avery: 'agent' });
    // The page behind was refreshed; the window still compares with what it showed.
    expect(rowOf('North office')).toHaveTextContent('4 agents');
    await save();
    expect(rosterOf(GROUP.north)).toHaveProperty('jordan');
    await user.click(button('Cancel'));
    await openEdit('North office');
    expect(personRow('Jordan Agent')).toBeInTheDocument();
  });

  it.each<[string, () => void, string]>([
    ['member_not_in_org', () => (world.fail = { set_organization_group_members: { ok: false, error: 'member_not_in_org' } }), 'Someone in this list is no longer in your brokerage. Reload the page.'],
    ['archived', () => (world.groups.find((g) => g.id === GROUP.north)!.archived_at = '2026-12-02T00:00:00Z'), 'This group was archived. Reload the page.'],
    ['not_found', () => (world.fail = { set_organization_group_members: { ok: false, error: 'not_found' } }), 'You cannot change groups for this brokerage. Reload the page.'],
    ['not_allowed (no longer an admin)', () => (world.caller = 'blake'), 'You cannot change groups for this brokerage. Reload the page.'],
    ['role_not_allowed', () => (world.fail = { set_organization_group_members: { ok: false, error: 'role_not_allowed' } }), 'Something went wrong. Please try again.'],
    ['invalid_members', () => (world.fail = { set_organization_group_members: { ok: false, error: 'invalid_members' } }), 'Something went wrong. Please try again.'],
    ['no answer', () => (world.fail = { set_organization_group_members: { message: 'timeout' } }), 'Something went wrong. Please try again.'],
  ])('refused with %s: the window stays open and says so', async (_code, arrange, text) => {
    await openGroups();
    await openEdit('North office');
    await user.click(button('Remove Avery Agent'));
    mockRefresh.mockImplementation(() => {});
    arrange();
    await save();
    expect(await within(dialog()).findByRole('alert')).toHaveTextContent(text);
  });

  it('the name went through and the people did not: says both', async () => {
    await openGroups();
    await openEdit('North office');
    await user.type(screen.getByLabelText('Group name'), ' 2');
    await user.click(button('Remove Avery Agent'));
    world.fail = { set_organization_group_members: { ok: false, error: 'member_not_in_org' } };
    await save();
    expect(await within(dialog()).findByRole('alert')).toHaveTextContent(
      'Someone in this list is no longer in your brokerage. Reload the page. The changes before this one were saved.'
    );
    world.fail = {};
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(rosterOf(GROUP.north)).not.toHaveProperty('avery');
  });

  it('501 people: refused before the database', async () => {
    const extra = Array.from({ length: 496 }, (_, i) => ({ ...inGroup(GROUP.north, 'alex', 'agent'), user_id: `crowd-${i}` }));
    world.groupMembers.push(...extra);
    await openGroups();
    await openEdit('North office');
    await addPerson('Jordan Agent');
    await save();
    expect(await screen.findByText('A group can have up to 500 people.')).toBeInTheDocument();
    expect(world.calls).toEqual([]);
  }, 60000);
});

describe('archiving', () => {
  const LINE = 'Its reviewers stop seeing deals through this group. You cannot restore it.';
  const LAST = 'This is your last group. Brokers will see the deals of every agent again. You cannot restore it.';
  const ask = async () => {
    await openEdit('North office');
    await user.click(button('Archive group'));
    return screen.getByRole('alertdialog', { name: 'Archive North office?' });
  };

  it('another group stays active: its own text; Cancel goes back to the window; confirming archives', async () => {
    withGroups();
    await openGroups();
    let question = await ask();
    expect(question).toHaveTextContent(LINE);
    expect(question).not.toHaveTextContent(LAST);
    await user.click(within(question).getByRole('button', { name: 'Cancel' }));
    expect(dialog()).toHaveTextContent('Edit group');
    expect(world.calls).toEqual([]);
    await user.click(button('Archive group'));
    question = screen.getByRole('alertdialog');
    await user.click(within(question).getByRole('button', { name: 'Archive group' }));
    await waitFor(() => expect(rowOf('North office')).toHaveTextContent('Archived'));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('the last active group (an archived one does not count): the last-group text', async () => {
    withGroups();
    world.groups.find((g) => g.id === GROUP.south)!.archived_at = '2026-12-02T00:00:00Z';
    await openGroups();
    const question = await ask();
    expect(question).toHaveTextContent(LAST);
    expect(question).not.toHaveTextContent(LINE);
  });

  it('refused: back in the window, with the reason', async () => {
    withGroups();
    await openGroups();
    const question = await ask();
    world.fail = { archive_organization_group: { ok: false, error: 'not_found' } };
    await user.click(within(question).getByRole('button', { name: 'Archive group' }));
    expect(await within(dialog()).findByRole('alert')).toHaveTextContent('You cannot change groups for this brokerage. Reload the page.');
  });
});

describe('phone layout (classes only: jsdom has no widths)', () => {
  beforeEach(() => {
    withGroups();
    Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value: () => ({ matches: true, addEventListener: () => {}, removeEventListener: () => {} }) });
  });
  afterEach(() => {
    Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value: undefined });
  });

  it('every new control is at least 44px below md, the fields are 16px, and the window scrolls', async () => {
    await openGroups();
    for (const name of ['Add group', 'Edit North office']) expect(button(name).className).toContain('max-md:h-11');
    await openEdit('North office');
    for (const name of ['Archive group', 'Cancel', 'Save', 'Remove Alex Agent']) expect(button(name).className).toContain('max-md:h-11');
    expect(button('Remove Alex Agent').className).toContain('max-md:w-11');
    for (const field of [screen.getByLabelText('Group name'), partOf('Blake Broker')!]) {
      expect(field.className).toContain('max-md:min-h-11');
      expect(field.className).toContain('!text-base');
    }
    expect(personRow('Blake Broker').className).toContain('max-md:flex-wrap');
    expect(dialog().className).toContain('max-md:overflow-y-auto');
  });

  it('adding a person opens the kit bottom sheet', async () => {
    await openGroups();
    await openEdit('North office');
    const trigger = screen.getByLabelText('Add a person', { selector: 'button' });
    expect(trigger.closest('[data-slot=dropdown]')!.className).toContain('max-md:[&_button]:min-h-11');
    await user.click(trigger);
    await user.click(within(screen.getByRole('dialog', { name: 'Add a person' })).getByRole('option', { name: /Jordan Agent/ }));
    expect(personRow('Jordan Agent')).toBeInTheDocument();
  });
});
