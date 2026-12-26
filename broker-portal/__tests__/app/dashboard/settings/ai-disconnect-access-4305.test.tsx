/**
 * BACKLOG-4305: who reaches "Disconnect everyone's AI apps", and what the server action makes of the database's answer.
 *
 *   - page.tsx gives the card to role 'admin' and 'it_admin', also when the switch cannot be read; a broker, an agent, a person
 *     who may not open Settings (a personal organization's owner included) and a support session get none
 *   - disconnectOrgAiApps refuses everyone else before any database call, without saying why, takes the organization from the
 *     server and asks the database once, as the signed-in person
 *   - only the function's exact answers count; everything else is 'unconfirmed'
 *
 * The answers of the function are those of migration 20270110100000 (supabase/tests/backlog-4305: C_answer_exact, C_zero_press,
 * C_callers_refused, C_busy_after_three, C_ten_an_hour). The database is mocked at the client.
 */

const mockAccess = jest.fn();
const mockImpersonation = jest.fn();
const mockRpc = jest.fn();
const mockCreateClient = jest.fn();
/** Answers of seesOrgPolicy, in order; empty: the real one. */
const mockSees: boolean[] = [];

jest.mock('@/lib/supabase/server', () => ({ createClient: () => mockCreateClient() }));
jest.mock('@/lib/impersonation', () => ({ getImpersonationSession: () => mockImpersonation() }));
jest.mock('@/lib/impersonation-guards', () => ({ blockWriteDuringImpersonation: async () => ((await mockImpersonation()) ? { error: 'read-only' } : null) }));
jest.mock('@/lib/org-settings-access', () => {
  const actual = jest.requireActual('@/lib/org-settings-access');
  return { ...actual, seesOrgPolicy: (role: string) => (mockSees.length ? mockSees.shift() : actual.seesOrgPolicy(role)), checkOrgSettingsAccess: () => mockAccess(), resolveOrgSettingsFeatures: async () => actual.impersonationFeatureView() };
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
import { disconnectOrgAiApps } from '@/lib/actions/aiConnections';
import { parseDisconnectAnswer } from '@/lib/aiApps/disconnectEveryone';
import { classifyPortalAccess, type PortalMembershipRow } from '@/lib/auth/membership';

const as = (role: string) => ({ allowed: true, userId: 'u-1', organizationId: 'org-1', role });
const DONE = { ok: true, disconnected: 9, people: 8 };
const page = async () => (await SettingsPage()) as ReactElement<{ aiConnections?: unknown }>;
const answers = (data: unknown, error: unknown = null) => mockRpc.mockResolvedValue({ data, error });

beforeEach(() => {
  mockAccess.mockReset();
  mockImpersonation.mockReset().mockResolvedValue(null);
  mockRpc.mockReset().mockResolvedValue({ data: DONE, error: null });
  mockCreateClient.mockReset().mockImplementation(async () => ({ rpc: mockRpc }));
});

describe('who gets the card', () => {
  it.each(['admin', 'it_admin'])('%s, and the switch cannot be read: the card is asked for, without a switch', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    answers(null, { code: 'PGRST202', message: 'not found' });
    const el = await page();
    expect(el.type).toBe(OrgSettingsClient);
    // null is "not read"; undefined would be "no card"
    expect(el.props.aiConnections).toBeNull();
  });

  it.each(['broker', 'agent'])('%s: another page, without this card', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    expect((await page()).type).not.toBe(OrgSettingsClient);
  });

  it('a role that must not see the card but got past the check for the whole page: no value, so no card', async () => {
    mockAccess.mockResolvedValue(as('admin'));
    mockSees.push(true, false);
    const el = await page();
    expect(mockSees).toEqual([]);
    expect(el.type).toBe(OrgSettingsClient);
    expect(el.props.aiConnections).toBeUndefined();
    expect(mockRpc.mock.calls.filter(([fn]) => String(fn).includes('connection'))).toEqual([]);
  });

  it('a support session: the page without a value for the card', async () => {
    mockImpersonation.mockResolvedValue({ target_user_id: 'u-2' });
    const el = await page();
    expect(el.type).toBe(OrgSettingsClient);
    expect('aiConnections' in el.props).toBe(false);
  });

  it("the owner of a personal organization does not have the full portal, so Settings turns them away", async () => {
    const row = { role: 'admin', organization_id: 'org-p', license_status: 'active', organizations: { id: 'org-p', name: 'P', personal_owner_user_id: 'u-1' } } as unknown as PortalMembershipRow;
    expect(classifyPortalAccess([row], 'u-1').kind).not.toBe('full');
    mockAccess.mockResolvedValue({ allowed: false, reason: 'unauthorized' });
    await expect(page()).rejects.toThrow('NEXT_REDIRECT');
  });
});

describe('disconnectOrgAiApps', () => {
  it.each(['admin', 'it_admin'])('%s: one call, with the organization from the server; the counts come back', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    expect(await disconnectOrgAiApps()).toEqual(DONE);
    expect(mockRpc.mock.calls).toEqual([['disconnect_org_ai_apps', { p_org: 'org-1' }]]);
  });

  it('an organization id sent by the browser has no effect', async () => {
    mockAccess.mockResolvedValue(as('admin'));
    await (disconnectOrgAiApps as unknown as (..._args: unknown[]) => Promise<unknown>)('org-of-someone-else');
    expect(mockRpc.mock.calls).toEqual([['disconnect_org_ai_apps', { p_org: 'org-1' }]]);
  });

  it.each<[string, () => void]>([
    ['a support session', () => { mockImpersonation.mockResolvedValue({ target_user_id: 'u-2' }); mockAccess.mockResolvedValue(as('admin')); }],
    ['a broker', () => mockAccess.mockResolvedValue(as('broker'))],
    ['an agent', () => mockAccess.mockResolvedValue(as('agent'))],
    ['no access to Settings', () => mockAccess.mockResolvedValue({ allowed: false, reason: 'unauthorized' })],
    ['nobody signed in', () => mockAccess.mockResolvedValue({ allowed: false, reason: 'unauthenticated' })],
    ['the access check fails', () => mockAccess.mockRejectedValue(new Error('boom'))],
  ])('%s: the same answer for all of them, and no database call', async (_w, arrange) => {
    arrange();
    expect(await disconnectOrgAiApps()).toStrictEqual({ ok: false, error: 'not_done' });
    expect(mockCreateClient).not.toHaveBeenCalled();
  });

  it.each(['not_signed_in', 'impersonating', 'invalid_input', 'not_allowed', 'busy'])('the database refuses (%s): nothing was done, and not which refusal it was', async (error) => {
    mockAccess.mockResolvedValue(as('admin'));
    answers({ ok: false, error });
    expect(await disconnectOrgAiApps()).toStrictEqual({ ok: false, error: 'not_done' });
    expect(mockRpc).toHaveBeenCalledTimes(1);
  });

  it('the bound of ten uses an hour has its own answer', async () => {
    mockAccess.mockResolvedValue(as('admin'));
    answers({ ok: false, error: 'rate_limited' });
    expect(await disconnectOrgAiApps()).toStrictEqual({ ok: false, error: 'rate_limited' });
  });

  it.each<[string, () => Promise<unknown>]>([
    ['a cancelled statement', async () => ({ data: null, error: { code: '57014', message: 'canceling statement due to statement timeout' } })],
    ['an error beside an answer', async () => ({ data: DONE, error: { code: 'XX000', message: 'boom' } })],
    ['the network fails', async () => { throw new Error('network'); }],
    ['no answer', async () => ({ data: null, error: null })],
  ])('%s: unconfirmed, after one call, and nothing is logged', async (_w, answer) => {
    const logs = (['error', 'warn', 'log'] as const).map((m) => jest.spyOn(console, m).mockImplementation(() => {}));
    mockAccess.mockResolvedValue(as('admin'));
    mockRpc.mockImplementation(answer);
    expect(await disconnectOrgAiApps()).toStrictEqual({ ok: false, error: 'unconfirmed' });
    expect(mockRpc).toHaveBeenCalledTimes(1);
    for (const l of logs) {
      expect(l).not.toHaveBeenCalled();
      l.mockRestore();
    }
  });
});

describe('the database does not have the function yet', () => {
  it.each(['PGRST202', '42883'])('%s: told apart from a lost answer, after one call', async (code) => {
    mockAccess.mockResolvedValue(as('admin'));
    answers(null, { code, message: 'Could not find the function' });
    expect(await disconnectOrgAiApps()).toStrictEqual({ ok: false, error: 'unavailable' });
    expect(mockRpc).toHaveBeenCalledTimes(1);
  });
});

describe('the answer', () => {
  it.each([[DONE], [{ ok: true, disconnected: 0, people: 0 }], [{ ok: true, disconnected: 1, people: 1 }], [{ ok: true, disconnected: 5, people: 1 }]])('%j is a success', (v) => {
    expect(parseDisconnectAnswer(v)).toStrictEqual(v);
  });

  it.each<[string, unknown]>([
    ['text', 'ok'],
    ['a list', [DONE]],
    ['nothing in it', {}],
    ['ok alone', { ok: true }],
    ['one key more', { ...DONE, organization_id: 'x' }],
    ['one key less', { ok: true, disconnected: 9 }],
    ['ok as text', { ...DONE, ok: 'true' }],
    ['a count as text', { ...DONE, disconnected: '9' }],
    ['a fraction', { ...DONE, disconnected: 9.5 }],
    ['a negative count', { ok: true, disconnected: -1, people: -1 }],
    ['more people than connections', { ok: true, disconnected: 1, people: 2 }],
    ['connections of nobody', { ok: true, disconnected: 2, people: 0 }],
    ['counts beside a refusal', { ...DONE, ok: false }],
    ['a success that names an error', { ...DONE, error: 'busy' }],
    ['a refusal with counts', { ok: false, error: 'busy', disconnected: 0, people: 0 }],
    ['a refusal this portal does not know', { ok: false, error: 'something_new' }],
    ['a refusal without a reason', { ok: false }],
    ['a reason that is no text', { ok: false, error: null }],
  ])('%s: unconfirmed', (_w, v) => {
    expect(parseDisconnectAnswer(v)).toStrictEqual({ ok: false, error: 'unconfirmed' });
  });
});
