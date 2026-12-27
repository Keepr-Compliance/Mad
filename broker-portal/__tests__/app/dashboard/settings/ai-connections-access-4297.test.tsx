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
jest.mock('@/components/settings/PeopleCard', () => ({ PeopleCard: () => null }));
jest.mock('next/navigation', () => ({
  redirect: () => {
    throw new Error('NEXT_REDIRECT');
  },
}));

import type { ReactElement } from 'react';
import SettingsPage from '@/app/dashboard/settings/page';
import OrgSettingsClient from '@/app/dashboard/settings/OrgSettingsClient';
import { setAiChangesEnabled, setAiConnectionsEnabled } from '@/lib/actions/aiConnections';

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
    // the second switch is not found: that is never logged
    const missing = { data: null, error: { code: 'PGRST202', message: 'not found' } };
    mockRpc.mockImplementation(async (fn: string) => (fn === 'get_org_ai_connections' ? answer() : fn === 'get_org_ai_changes' ? missing : { data: null, error: null }));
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

describe('the second switch: changes by AI apps', () => {
  // the answer shape of get_org_ai_changes (pm_comments 5c0777d3, section 3 c); the connections switch answers something else beside it
  const CHANGES = { ok: true, changes_enabled: false, plan_allows: true, updated_by: null, updated_at: null };
  const CHANGES_STATE = { enabled: false, planAllows: true, changedBy: null, changedAt: null };
  const props = async () => (await page()).props as Props & { aiChanges?: unknown };
  const answers = (changes: () => Promise<unknown>) =>
    mockRpc.mockImplementation(async (fn: string) =>
      fn === 'get_org_ai_connections'
        ? { data: ANSWER, error: null }
        : fn === 'get_org_ai_changes'
          ? changes()
          : fn === 'set_org_ai_changes'
            ? { data: { ok: true, changes_enabled: false }, error: null }
            : fn === 'get_my_ai_changes_allowed'
              ? { data: { ok: true, allowed: true }, error: null }
              : { data: { ok: false, error: 'not_allowed' }, error: null },
    );
  beforeEach(() => answers(async () => ({ data: CHANGES, error: null })));

  it.each(['admin', 'it_admin'])('%s: the page reads the brokerage\'s switch once, never the person\'s own answer, and passes both on', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    const p = await props();
    expect([p.aiConnections, p.aiChanges]).toEqual([STATE, CHANGES_STATE]);
    expect(calls('get_org_ai_changes')).toEqual([['get_org_ai_changes', { p_org: 'org-1' }]]);
    expect(calls('get_my_ai_changes_allowed')).toEqual([]);
  });

  it('a broker and a support session: never read', async () => {
    mockAccess.mockResolvedValue(as('broker'));
    await page();
    mockImpersonation.mockResolvedValue({ target_user_id: 'u-2' });
    expect((await props()).aiChanges ?? null).toBeNull();
    expect(calls('get_org_ai_changes')).toEqual([]);
  });

  // [what, the answer, the line logged without its duration; null: nothing is logged]
  const LINE = { route: 'settings', status: 200 };
  it.each<[string, () => Promise<unknown>, Record<string, unknown> | null]>([
    ['the function is missing', async () => ({ data: null, error: { code: 'PGRST202', message: 'not found' } }), null],
    ['no permission', async () => ({ data: null, error: { code: '42501', message: 'raw database text' } }), { ...LINE, outcome: 'changes_transport', error: '42501' }],
    ['a timeout', async () => ({ data: null, error: { code: '57014', message: 'raw database text' } }), { ...LINE, outcome: 'changes_transport', error: '57014' }],
    ['a failure without a code', async () => ({ data: null, error: { message: 'raw database text' } }), { ...LINE, outcome: 'changes_transport', error: 'none' }],
    ['the call throws', async () => { throw new Error('raw database text'); }, { ...LINE, outcome: 'changes_transport', error: 'none' }],
    ['a refusal', async () => ({ data: { ok: false, error: 'not_allowed' }, error: null }), { ...LINE, outcome: 'changes_refused' }],
    ['an extra key', async () => ({ data: { ...CHANGES, name: 'raw database text' }, error: null }), { ...LINE, outcome: 'changes_shape' }],
    ['no answer', async () => ({ data: null, error: null }), { ...LINE, outcome: 'changes_shape' }],
  ])('%s: no second switch, the connections switch as before, and one fixed line at most', async (_w, answer, line) => {
    const logs = (['error', 'warn', 'log'] as const).map((m) => jest.spyOn(console, m).mockImplementation(() => {}));
    mockAccess.mockResolvedValue(as('admin'));
    answers(answer);
    const p = await props();
    expect([p.aiConnections, p.aiChanges]).toEqual([STATE, null]);
    const lines = logs.flatMap((l) => l.mock.calls.map(([text]) => String(text)));
    for (const l of logs) l.mockRestore();
    expect(lines).toHaveLength(line === null ? 0 : 1);
    for (const text of lines) {
      const { ms, ...rest } = JSON.parse(text.replace('[mcp-oauth] ', ''));
      expect(typeof ms).toBe('number');
      expect(rest).toEqual(line);
    }
  });

  it('no client for the second read: the page still renders, and one line is logged', async () => {
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
    mockAccess.mockResolvedValue(as('admin'));
    // the page makes three clients before the later switch: the domains read, then the two switches
    const client = { rpc: mockRpc };
    mockCreateClient.mockReset().mockResolvedValue(client).mockResolvedValueOnce(client).mockResolvedValueOnce(client).mockRejectedValueOnce(new Error('no session store'));
    const p = await props();
    expect([p.aiConnections, p.aiChanges]).toEqual([STATE, null]);
    expect(warn.mock.calls.map(([l]) => /"outcome":"(\w+)"/.exec(String(l))?.[1])).toEqual(['changes_transport']);
    warn.mockRestore();
  });

  it.each(['admin', 'it_admin'])('%s: the action sets the server-side organization and ignores one from the browser', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    const fromBrowser = setAiChangesEnabled as unknown as (..._args: unknown[]) => Promise<unknown>;
    expect(await fromBrowser(false, 'org-of-someone-else')).toEqual({ ok: true, state: CHANGES_STATE });
    expect(mockRpc.mock.calls).toEqual([
      ['set_org_ai_changes', { p_org: 'org-1', p_enabled: false }],
      ['get_org_ai_changes', { p_org: 'org-1' }],
    ]);
  });

  it.each<[string, () => void, unknown, string]>([
    ['a support session', () => { mockImpersonation.mockResolvedValue({ target_user_id: 'u-2' }); mockAccess.mockResolvedValue(as('admin')); }, true, 'impersonating'],
    ['a broker', () => mockAccess.mockResolvedValue(as('broker')), true, 'not_allowed'],
    ['an agent', () => mockAccess.mockResolvedValue(as('agent')), true, 'not_allowed'],
    ['no access to Settings', () => mockAccess.mockResolvedValue({ allowed: false, reason: 'unauthorized' }), false, 'not_allowed'],
    ['a value that is not true or false', () => mockAccess.mockResolvedValue(as('admin')), 'no', 'invalid_input'],
  ])('%s: the action refuses before any database call', async (_w, arrange, value, error) => {
    arrange();
    expect(await setAiChangesEnabled(value as boolean)).toEqual({ ok: false, error });
    expect(mockCreateClient).not.toHaveBeenCalled();
  });
});
