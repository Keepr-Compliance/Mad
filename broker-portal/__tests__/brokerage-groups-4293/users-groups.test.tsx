/**
 * BACKLOG-4293 phase 5: groups on the Users page. The real page, components,
 * actions and reads run; the database is helpers/groupScreensWorld.ts. The
 * page of a brokerage without an active group: users-no-groups.test.tsx.
 */
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { GROUP, client, inGroup, portalAccess, rosterOf, setRole, withGroups, world, type PersonKey } from '../helpers/groupScreensWorld';

const mockRefresh = jest.fn();
jest.mock('@/lib/supabase/server', () => ({ createClient: async () => client() }));
jest.mock('@/lib/auth/portalAccess', () => ({ getPortalAccess: () => portalAccess() }));
jest.mock('@/lib/impersonation', () => ({ getImpersonationSession: async () => null }));
jest.mock('@/lib/impersonation-guards', () => ({ getDataClient: jest.fn(), blockWriteDuringImpersonation: async () => null }));
jest.mock('next/navigation', () => ({ useRouter: () => ({ refresh: mockRefresh, push: jest.fn() }), redirect: jest.fn() }));
jest.mock('@/lib/actions/resendInvite', () => ({ resendInvite: jest.fn() }));
jest.mock('@/lib/actions/inviteUser', () => ({ inviteUser: jest.fn() }));

import UsersPage from '@/app/dashboard/users/page';

const user = userEvent.setup();
const setPhone = (on: boolean) =>
  Object.defineProperty(window, 'matchMedia', {
    configurable: true, writable: true,
    value: on ? () => ({ matches: true, addEventListener: () => {}, removeEventListener: () => {} }) : undefined,
  });
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const row = (name: string) => Array.from(document.querySelectorAll('tbody tr')).find((r) => r.textContent!.includes(name)) as HTMLElement;
const cell = (name: string) => within(row(name)).getByTestId('group-cell');
/** The invitation nobody accepted: Users shows its address, it has no name. */
const INVITED = 'sam@example.test';
const shown = () => Array.from(document.querySelectorAll('tbody tr')).map((r) => r.querySelector('a')!.textContent!.replace('(You)', ''));
const openMenu = (name: string) => user.click(button(`Actions for ${name}`));

async function openUsers(caller: PersonKey = 'drew') {
  world.caller = caller;
  const view = render(await UsersPage({}));
  mockRefresh.mockImplementation(async () => {
    const next = await UsersPage({});
    act(() => view.rerender(next));
  });
}
async function openEditGroups(name: string) {
  await openMenu(name);
  await user.click(screen.getByRole('menuitem', { name: 'Edit Groups' }));
  return screen.getByRole('dialog', { name: `Edit Groups for ${name}` });
}
/** The one button of a group's row: it reads the person's part and opens the menu. */
const partIn = (group: string) => screen.getByRole('button', { name: new RegExp(`^Role for .+ in ${group}: `) });
const pickItem = async (group: string, role: 'menuitem' | 'menuitemradio', name: string) => {
  await user.click(partIn(group));
  await user.click(within(screen.getByRole('menu')).getByRole(role, { name }));
};
const removeFrom = (group: string) => pickItem(group, 'menuitem', 'Remove from group');
async function addGroup(name: string) {
  await user.click(screen.getByLabelText('Add to a group', { selector: 'button' }));
  await user.click(screen.getByRole('option', { name }));
}

beforeEach(() => {
  withGroups();
  setPhone(false);
  mockRefresh.mockReset();
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  setPhone(false);
  jest.restoreAllMocks();
});

describe('the Group column', () => {
  it('sits between Status and Joined and names each active group, with "(reviewer)" where they review', async () => {
    await openUsers();
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['', 'User', 'Role', 'Status', 'Group', 'Joined', '']);
    expect(cell('Alex Agent')).toHaveTextContent(/^North office, South office$/);
    expect(cell('Blake Broker')).toHaveTextContent(/^North office \(reviewer\), South office \(reviewer\)$/);
    expect(cell('Casey Broker')).toHaveTextContent(/^North office, South office \(reviewer\)$/);
  });

  it('"No group": an agent and a broker in no active group (an archived one does not count)', async () => {
    await openUsers();
    for (const name of ['Jordan Agent', 'Riley Broker']) {
      expect(cell(name)).toHaveTextContent(/^No group$/);
      expect(cell(name).querySelector('.bg-amber-100')).not.toBeNull();
    }
  });

  it('a dash, not the badge: admins, IT admins, an invitation, a billing-only login', async () => {
    await openUsers();
    for (const name of ['Drew Admin', 'Ivy Itadmin', INVITED, 'Billie Billing']) expect(cell(name)).toHaveTextContent(/^-$/);
  });

  it('a reviewer who became an agent is no longer marked "(reviewer)"', async () => {
    setRole('blake', 'agent');
    await openUsers();
    expect(cell('Blake Broker')).toHaveTextContent(/^North office, South office$/);
  });

  it('card view: the group line, the badge, and one group in the singular', async () => {
    await openUsers();
    await user.click(button('Card view'));
    const lines = screen.getAllByTestId('group-line').map((l) => l.textContent);
    expect(lines).toEqual([
      'Groups: North office (reviewer), South office (reviewer)',
      'Groups: North office, South office (reviewer)',
      'Groups: North office, South office',
      'Group: North office',
    ]);
    expect(screen.getAllByText('No group').filter((e) => e.className.includes('bg-amber-100'))).toHaveLength(2);
  });

  it('the groups cannot be read: says so, and shows no column, filter, badge or menu choice', async () => {
    world.fail = { organization_group_members: { code: '57014', message: 'timeout' } };
    await openUsers();
    expect(screen.getByRole('alert')).toHaveTextContent('Groups could not be loaded.');
    expect(screen.queryByTestId('group-cell')).toBeNull();
    expect(document.getElementById('group-filter')).toBeNull();
    expect(screen.queryByText('No group')).toBeNull();
    await openMenu('Alex Agent');
    expect(screen.queryByRole('menuitem', { name: 'Edit Groups' })).toBeNull();
  });
});

describe('the Group filter', () => {
  it('desktop: a third select with every active group and "No group"', async () => {
    await openUsers();
    const select = screen.getByLabelText('Filter by group') as HTMLSelectElement;
    expect(Array.from(select.options).map((o) => o.text)).toEqual(['All Groups', 'North office', 'South office', 'No group']);
    await user.selectOptions(select, 'South office');
    expect(shown()).toEqual(['Blake Broker', 'Casey Broker', 'Alex Agent']);
    await user.selectOptions(select, 'No group');
    expect(shown()).toEqual(['Riley Broker', 'Jordan Agent']);
    await user.selectOptions(document.getElementById('role-filter')!, 'Agent');
    expect(shown()).toEqual(['Jordan Agent']);
  });

  it('phone: a square button after Role and Status opens the list; it shows it is on, and Clear filters resets it', async () => {
    setPhone(true);
    await openUsers();
    const square = button('Group');
    expect(square.className).toMatch(/\bh-11\b/);
    expect(square.className).toMatch(/\bmin-w-11\b/);
    expect(square.className).toMatch(/\bpx-0\b/);
    expect(square.className).not.toMatch(/\bpx-3\b/);
    const grid = square.parentElement!;
    expect(grid.className).toContain('grid-cols-[minmax(0,1fr)_minmax(0,1fr)_2.75rem]');
    expect(Array.from(grid.children).map((c) => c.getAttribute('aria-label'))).toEqual(['Role: All Roles', 'Status: All Statuses', 'Group']);
    await user.click(square);
    const sheet = screen.getByRole('dialog', { name: 'Group' });
    expect(within(sheet).getAllByRole('radio').map((r) => r.closest('label')!.textContent)).toEqual(['All Groups10', 'North office4', 'South office3', 'No group2']);
    await user.click(within(sheet).getByLabelText('No group'));
    await user.click(within(sheet).getByRole('button', { name: 'Show 2 users' }));
    expect(button('Group, 1 active')).toBeInTheDocument();
    expect(document.querySelector('[data-slot=phone-results-row]')).toHaveTextContent('Showing 2 of 10 users');
    await user.click(button('Role: All Roles'));
    expect(within(screen.getByRole('dialog', { name: 'Role' })).getByLabelText('Broker').closest('label')).toHaveTextContent('Broker1');
    await user.keyboard('{Escape}');
    await user.click(button('Clear filters'));
    expect(button('Group')).toBeInTheDocument();
  });

  it('the chosen group is archived meanwhile: back to all', async () => {
    await openUsers();
    await user.selectOptions(screen.getByLabelText('Filter by group'), 'South office');
    world.groups.find((g) => g.id === GROUP.south)!.archived_at = '2026-12-02T00:00:00Z';
    await act(async () => mockRefresh());
    expect(shown()).toHaveLength(10);
  });
});

describe('Edit Groups', () => {
  it('is in the menu of agents, brokers and admins, not of an IT admin, a billing-only login or an invitation', async () => {
    await openUsers('ivy');
    for (const [name, there] of [['Alex Agent', 1], ['Blake Broker', 1], ['Drew Admin', 1], ['Billie Billing', 0], [INVITED, 0]] as const) {
      await openMenu(name);
      expect(screen.queryAllByRole('menuitem', { name: 'Edit Groups' })).toHaveLength(there);
      await openMenu(name);
    }
    cleanup();
    await openUsers();
    await openMenu('Ivy Itadmin');
    expect(screen.queryByRole('menuitem', { name: 'Edit Groups' })).toBeNull();
  });

  it('the menu choice is 44px tall on a phone', async () => {
    await openUsers();
    await openMenu('Alex Agent');
    expect(screen.getByRole('menuitem', { name: 'Edit Groups' }).className).toContain('max-md:min-h-11');
  });

  it('a broker: changes the part in one group and leaves another', async () => {
    await openUsers();
    const window_ = await openEditGroups('Casey Broker');
    expect(partIn('North office')).toHaveAccessibleName('Role for Casey Broker in North office: Agent');
    expect(within(window_).getByRole('button', { name: 'Save' })).toBeDisabled();
    await pickItem('North office', 'menuitemradio', 'Reviewer');
    await removeFrom('South office');
    expect(world.calls).toEqual([]);
    await user.click(within(window_).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(rosterOf(GROUP.north).casey).toBe('broker');
    expect(rosterOf(GROUP.south)).not.toHaveProperty('casey');
    expect(cell('Casey Broker')).toHaveTextContent(/^North office \(reviewer\)$/);
  });

  it('an agent in no group: the badge and what it means; in an added group they can only be Agent', async () => {
    await openUsers();
    const window_ = await openEditGroups('Jordan Agent');
    expect(within(window_).getByText('No group')).toBeInTheDocument();
    expect(within(window_).getByText("Only admins see this agent's deals.")).toBeInTheDocument();
    expect(within(window_).getByText('Choose a group')).toBeInTheDocument();
    await addGroup('North office');
    expect(partIn('North office')).toHaveTextContent('Agent');
    await user.click(partIn('North office'));
    expect(within(screen.getByRole('menu')).getByRole('menuitemradio', { name: 'Reviewer Only a broker or an admin can be a reviewer.' })).toHaveAttribute('aria-disabled', 'true');
    await user.keyboard('{Escape}');
    expect(within(window_).queryByText('No group')).toBeNull();
    await user.click(within(window_).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(cell('Jordan Agent')).toHaveTextContent(/^North office$/));
    expect(rosterOf(GROUP.north).jordan).toBe('agent');
  });

  it('"Add to a group" offers no group they are in, and no archived one; one they are taken out of is offered again', async () => {
    const offered = async () => {
      await user.click(screen.getByLabelText('Add to a group', { selector: 'button' }));
      const names = screen.getAllByRole('option').map((o) => o.textContent);
      await user.keyboard('{Escape}');
      return names;
    };
    await openUsers();
    await openEditGroups('Avery Agent');
    expect(await offered()).toEqual(['South office']);
    await removeFrom('North office');
    expect(await offered()).toEqual(['North office', 'South office']);
    await addGroup('South office');
    expect(await offered()).toEqual(['North office']);
  });

  it('a broker in no group: its own sentence, and a new group starts as Reviewer', async () => {
    await openUsers();
    const window_ = await openEditGroups('Riley Broker');
    expect(within(window_).getByText('This broker sees only their own deals.')).toBeInTheDocument();
    await addGroup('South office');
    expect(partIn('South office')).toHaveTextContent('Reviewer');
  });

  it('another admin adds someone to the group while the window is open: both stay', async () => {
    await openUsers();
    const window_ = await openEditGroups('Jordan Agent');
    await addGroup('South office');
    world.groupMembers.push(inGroup(GROUP.south, 'avery', 'agent'));
    await user.click(within(window_).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(rosterOf(GROUP.south)).toMatchObject({ jordan: 'agent', avery: 'agent' });
  });

  it('the second of two groups fails: names it, says the first was saved, and Save again finishes', async () => {
    await openUsers();
    const window_ = await openEditGroups('Jordan Agent');
    await addGroup('North office');
    await addGroup('South office');
    let sets = 0;
    world.beforeRpc = () => {
      if (++sets === 2) world.fail = { set_organization_group_members: { ok: false, error: 'member_not_in_org' } };
    };
    await user.click(within(window_).getByRole('button', { name: 'Save' }));
    expect(await within(window_).findByRole('alert')).toHaveTextContent(
      'South office: Someone in this list is no longer in your brokerage. Reload the page. The changes before this one were saved.'
    );
    world.beforeRpc = null;
    world.fail = {};
    await user.click(within(window_).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(rosterOf(GROUP.north).jordan).toBe('agent');
    expect(rosterOf(GROUP.south).jordan).toBe('agent');
  });

  it('this person was changed by someone else meanwhile: said, not overwritten', async () => {
    await openUsers();
    const window_ = await openEditGroups('Alex Agent');
    await removeFrom('South office');
    world.groupMembers = world.groupMembers.filter((m) => m.group_id !== GROUP.south);
    world.groupMembers.push(inGroup(GROUP.south, 'alex', 'broker'));
    await user.click(within(window_).getByRole('button', { name: 'Save' }));
    expect(await within(window_).findByRole('alert')).toHaveTextContent(
      'South office: Someone changed this group while you were editing. Close this window and open it again.'
    );
    expect(world.calls).toEqual([]);
  });

  it('phone: 44px controls and the group picker as a bottom sheet', async () => {
    setPhone(true);
    await openUsers();
    const window_ = await openEditGroups('Blake Broker');
    for (const name of ['Cancel', 'Save', /in North office/]) expect(within(window_).getByRole('button', { name }).className).toContain('max-md:h-11');
    expect(window_.className).not.toContain('overflow-y-auto');
    expect(window_.querySelector('[data-slot=group-window-body]')!.className).toContain('max-md:overflow-y-auto');
    await user.click(screen.getByLabelText('Add to a group', { selector: 'button' }));
    expect(screen.getByRole('dialog', { name: 'Add to a group' })).toBeInTheDocument();
  });
});
