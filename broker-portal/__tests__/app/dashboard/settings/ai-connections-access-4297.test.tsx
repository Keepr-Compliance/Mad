/**
 * BACKLOG-4297: who reaches the brokerage switch for AI app connections.
 *
 *   - page.tsx reads it for role 'admin' and 'it_admin' alike and passes it to the settings client; a broker, an agent
 *     and a support session get no state. A database without the function, or any failure, never takes Settings down.
 *   - setAiConnectionsEnabled admits both roles, refuses a support session and everyone else BEFORE any database call,
 *     and takes the organization from the server.
 *
 * The database is mocked at the client, so page, action and lib/aiApps/connectionsSwitch.ts run as they are.
 */

const mockAccess = jest.fn();
const mockImpersonation = jest.fn();
const mockRpc = jest.fn();
const mockCreateClient = jest.fn();

jest.mock('@/lib/supabase/server', () => ({ createClient: () => mockCreateClient() }));
jest.mock('@/lib/impersonation', () => ({ getImpersonationSession: () => mockImpersonation() }));
jest.mock('@/lib/impersonation-guards', () => ({
  blockWriteDuringImpersonation: async () => ((await mockImpersonation()) ? { error: 'read-only' } : null),
}));
jest.mock('@/lib/org-settings-access', () => {
  const actual = jest.requireActual('@/lib/org-settings-access');
  return { ...actual, checkOrgSettingsAccess: () => mockAccess(), resolveOrgSettingsFeatures: async () => actual.impersonationFeatureView() };
});
jest.mock('@/lib/domain/claimView', () => ({ loadVerifiedDomains: async () => [] }));
jest.mock('@/lib/groups/read', () => ({ readGroupsWithPeople: async () => ({ status: 'absent' }) }));
jest.mock('@/components/settings/PeopleCard', () => ({ PeopleCard: () => null }));
jest.mock('next/navigation', () => ({
  redirect: () => {
    throw new Error('NEXT_REDIRECT');
  },
}));

import type { ReactElement } from 'react';
import SettingsPage from '@/app/dashboard/settings/page';
import OrgSettingsClient from '@/app/dashboard/settings/OrgSettingsClient';
import { setAiConnectionsEnabled } from '@/lib/actions/aiConnections';

const as = (role: string) => ({ allowed: true, userId: 'u-1', organizationId: 'org-1', role });
const ANSWER = { ok: true, connections_enabled: true, plan_allows: true, updated_by: null, updated_at: null };
const STATE = { enabled: true, planAllows: true, changedBy: null, changedAt: null };
const calls = (fn: string) => mockRpc.mock.calls.filter((c) => c[0] === fn);
type Props = { aiConnections?: unknown; aiTeamTools?: unknown };
const page = async () => (await SettingsPage()) as ReactElement<Props>;

beforeEach(() => {
  mockAccess.mockReset();
  mockImpersonation.mockReset().mockResolvedValue(null);
  mockRpc.mockReset().mockImplementation(async (fn: string) =>
    fn === 'get_org_ai_connections'
      ? { data: ANSWER, error: null }
      : fn === 'set_org_ai_connections'
        ? { data: { ok: true, connections_enabled: true }, error: null }
        : { data: { ok: false, error: 'not_allowed' }, error: null },
  );
  mockCreateClient.mockReset().mockImplementation(async () => ({ rpc: mockRpc }));
});

describe('the settings page', () => {
  it.each(['admin', 'it_admin'])('%s: read once with the server-side organization and passed on', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    const el = await page();
    expect(el.type).toBe(OrgSettingsClient);
    expect(el.props.aiConnections).toEqual(STATE);
    expect(calls('get_org_ai_connections')).toEqual([['get_org_ai_connections', { p_org: 'org-1' }]]);
  });

  it.each(['broker', 'agent'])('%s: never read, and the page it gets has no such card', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    const el = await page();
    expect(el.type).not.toBe(OrgSettingsClient);
    expect(calls('get_org_ai_connections')).toEqual([]);
  });

  it('a support session: never read, no state', async () => {
    mockImpersonation.mockResolvedValue({ target_user_id: 'u-2' });
    const el = await page();
    expect(el.type).toBe(OrgSettingsClient);
    expect(el.props.aiConnections ?? null).toBeNull();
    expect(mockRpc).not.toHaveBeenCalled();
  });

  it.each<[string, () => Promise<unknown>]>([
    ['the function is missing', async () => ({ data: null, error: { code: 'PGRST202', message: 'not found' } })],
    ['the call throws', async () => { throw new Error('network'); }],
    ['the getter without plan_allows', async () => ({ data: { ok: true, connections_enabled: true, updated_by: null, updated_at: null }, error: null })],
  ])('%s: the page renders without the switch, and nothing is logged', async (_w, answer) => {
    const logs = (['error', 'warn', 'log'] as const).map((m) => jest.spyOn(console, m).mockImplementation(() => {}));
    mockAccess.mockResolvedValue(as('admin'));
    mockRpc.mockImplementation(async (fn: string) => (fn === 'get_org_ai_connections' ? answer() : { data: null, error: null }));
    const el = await page();
    expect(el.type).toBe(OrgSettingsClient);
    expect(el.props.aiConnections).toBeNull();
    for (const l of logs) {
      expect(l).not.toHaveBeenCalled();
      l.mockRestore();
    }
  });
});

describe('setAiConnectionsEnabled', () => {
  it.each(['admin', 'it_admin'])('%s: sets the server-side organization, then answers the read-back', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    expect(await setAiConnectionsEnabled(false)).toEqual({ ok: true, state: STATE });
    expect(mockRpc.mock.calls).toEqual([
      ['set_org_ai_connections', { p_org: 'org-1', p_enabled: false }],
      ['get_org_ai_connections', { p_org: 'org-1' }],
    ]);
  });

  // a server action can be called with any arguments: an organization id sent by the browser must have no effect
  it.each(['admin', 'it_admin'])('%s: an organization id sent by the browser is ignored, in the change and in the read-back', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    const fromBrowser = setAiConnectionsEnabled as unknown as (..._args: unknown[]) => Promise<unknown>;
    expect(await fromBrowser(false, 'org-of-someone-else')).toEqual({ ok: true, state: STATE });
    expect(mockRpc.mock.calls).toEqual([
      ['set_org_ai_connections', { p_org: 'org-1', p_enabled: false }],
      ['get_org_ai_connections', { p_org: 'org-1' }],
    ]);
  });

  it.each<[string, () => void, unknown, string]>([
    ['a support session', () => { mockImpersonation.mockResolvedValue({ target_user_id: 'u-2' }); mockAccess.mockResolvedValue(as('admin')); }, true, 'impersonating'],
    ['a broker', () => mockAccess.mockResolvedValue(as('broker')), true, 'not_allowed'],
    ['an agent', () => mockAccess.mockResolvedValue(as('agent')), true, 'not_allowed'],
    ['no access to Settings', () => mockAccess.mockResolvedValue({ allowed: false, reason: 'unauthorized' }), false, 'not_allowed'],
    ['a value that is not true or false', () => mockAccess.mockResolvedValue(as('admin')), 'no', 'invalid_input'],
  ])('%s: refused before any database call', async (_w, arrange, value, error) => {
    arrange();
    expect(await setAiConnectionsEnabled(value as boolean)).toEqual({ ok: false, error });
    expect(mockCreateClient).not.toHaveBeenCalled();
  });
});
