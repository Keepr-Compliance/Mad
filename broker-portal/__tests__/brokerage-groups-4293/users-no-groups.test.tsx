/**
 * BACKLOG-4293 phase 5: a brokerage with no active group gets the Users page
 * exactly as it was.
 *
 * users-no-groups.recorded.json was RECORDED from the code before the groups
 * screens (int-portal/brokerage-groups at a492483b4), by this file run with
 * RECORD_USERS_TODAY=1: the whole document after rendering the real page for
 * the same people.
 *
 * The one difference since: the Users / Groups switch, where the group tables
 * exist (that is where the first group is added). It is taken out before the
 * comparison, so the rest is still the page as recorded.
 *
 * When a later change to the Users page is meant to show without groups too,
 * this goes red: check the difference is only that change, then record again
 * the same way.
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { GROUP, MISSING_TABLE, client, groupRow, inGroup, portalAccess, resetWorld, type PersonKey, type World } from '../helpers/groupScreensWorld';

jest.mock('@/lib/supabase/server', () => ({ createClient: async () => client() }));
jest.mock('@/lib/auth/portalAccess', () => ({ getPortalAccess: () => portalAccess() }));
jest.mock('@/lib/impersonation', () => ({ getImpersonationSession: async () => null }));
jest.mock('@/lib/impersonation-guards', () => ({ getDataClient: jest.fn(), blockWriteDuringImpersonation: async () => null }));
jest.mock('next/navigation', () => ({ useRouter: () => ({ refresh: jest.fn(), push: jest.fn() }), redirect: jest.fn() }));
jest.mock('@/lib/actions/resendInvite', () => ({ resendInvite: jest.fn() }));
jest.mock('@/lib/actions/inviteUser', () => ({ inviteUser: jest.fn() }));

import UsersPage from '@/app/dashboard/users/page';

const FILE = path.join(__dirname, 'users-no-groups.recorded.json');
const RECORD = process.env.RECORD_USERS_TODAY === '1';
/** One entry per view: the markup, cut between tags so the file can be read and scanned. */
const recorded: Record<string, string[]> = existsSync(FILE) ? JSON.parse(readFileSync(FILE, 'utf8')) : {};

const setPhone = (on: boolean) => {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true, writable: true,
    value: on ? () => ({ matches: true, addEventListener: () => {}, removeEventListener: () => {} }) : undefined,
  });
};
const menuOf = (name: string) => fireEvent.click(screen.getByRole('button', { name: `Actions for ${name}` }));

const VIEWS: [string, PersonKey, boolean, () => void][] = [
  ['list, admin', 'drew', false, () => {}],
  ['list, IT admin', 'ivy', false, () => {}],
  ['menu of an agent', 'drew', false, () => menuOf('Alex Agent')],
  ['menu of a broker', 'drew', false, () => menuOf('Blake Broker')],
  ['menu of an invitation', 'drew', false, () => menuOf('sam@example.test')],
  ['card view', 'drew', false, () => fireEvent.click(screen.getByRole('button', { name: 'Card view' }))],
  ['a filter set, nobody found', 'drew', false, () => fireEvent.change(document.getElementById('status-filter')!, { target: { value: 'expired' } })],
  ['phone', 'drew', true, () => {}],
  ['phone, Role list open', 'drew', true, () => fireEvent.click(screen.getByRole('button', { name: 'Role: All Roles' }))],
];
const WORLDS: [string, Partial<World>][] = [
  ['no groups', {}],
  ['only an archived group', { groups: [groupRow(GROUP.west, 'West office', '2026-12-01T00:00:00Z')], groupMembers: [inGroup(GROUP.west, 'alex', 'agent')] }],
  ['a database without the group tables', { fail: { organization_groups: MISSING_TABLE('organization_groups') } }],
  ['a database without the group tables, older PostgREST', { fail: { organization_groups: MISSING_TABLE('organization_groups', 12) } }],
];

afterEach(cleanup);
afterAll(() => {
  if (RECORD) writeFileSync(FILE, `${JSON.stringify(recorded, null, 1)}\n`);
});

describe.each(RECORD ? WORLDS.slice(0, 1) : WORLDS)('Users with %s', (_w, next) => {
  const noTables = 'fail' in next;
  it.each(VIEWS)('%s: the same page as before', async (view, caller, phone, act) => {
    resetWorld({ ...next, caller });
    setPhone(phone);
    render(await UsersPage({}));
    await waitFor(() => expect(document.querySelectorAll('tbody tr').length > 0).toBe(!phone));
    act();
    const switches = document.querySelectorAll('[data-slot=users-sections]');
    expect(switches).toHaveLength(noTables ? 0 : 1);
    switches.forEach((s) => s.remove());
    // React numbers its generated ids across the whole file: the number is not part of the page.
    const html = document.body.innerHTML.replace(/:r[0-9a-z]+:/g, ':r:');
    expect(html).toContain('Users Management');
    if (RECORD) recorded[view] = html.split(/(?<=>)(?=<)/);
    expect(html.length).toBeGreaterThan(5000);
    expect(html).toBe(recorded[view].join(''));
  });
});
