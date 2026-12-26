/**
 * BACKLOG-4276 PR-4: who reaches the brokerage switch for AI team tools.
 *
 *   - page.tsx reads the switch for role 'admin' (can change it) and, from q27, 'it_admin' (read-only), and passes it to
 *     the settings client; broker, agent and a support session get no state (so no card). A failed read never takes
 *     Settings down.
 *   - setAiTeamToolsEnabled refuses a support session and every role but admin BEFORE any database call, and takes the
 *     organization from the server.
 */

const mockAccess = jest.fn();
const mockImpersonation = jest.fn();
const mockRead = jest.fn();
const mockWrite = jest.fn();
const mockCreateClient = jest.fn(async () => ({ rpc: jest.fn() }));

jest.mock('@/lib/supabase/server', () => ({ createClient: () => mockCreateClient() }));
jest.mock('@/lib/impersonation', () => ({ getImpersonationSession: () => mockImpersonation() }));
jest.mock('@/lib/impersonation-guards', () => ({
  blockWriteDuringImpersonation: async () =>
    (await mockImpersonation()) ? { error: 'Write operations are not allowed during impersonation sessions' } : null,
}));
jest.mock('@/lib/org-settings-access', () => {
  const actual = jest.requireActual('@/lib/org-settings-access');
  return {
    ...actual,
    checkOrgSettingsAccess: () => mockAccess(),
    resolveOrgSettingsFeatures: async () => actual.impersonationFeatureView(),
  };
});
jest.mock('@/lib/domain/claimView', () => ({ loadVerifiedDomains: async () => [] }));
jest.mock('@/lib/aiApps/teamToolsSwitch', () => ({
  readAiTeamToolsState: (...a: unknown[]) => mockRead(...a),
  writeAiTeamTools: (...a: unknown[]) => mockWrite(...a),
}));
jest.mock('@/components/settings/PeopleCard', () => ({ PeopleCard: () => null }));
jest.mock('next/navigation', () => ({
  redirect: () => {
    throw new Error('NEXT_REDIRECT');
  },
}));

import type { ReactElement } from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import SettingsPage from '@/app/dashboard/settings/page';
import OrgSettingsClient from '@/app/dashboard/settings/OrgSettingsClient';
import { setAiTeamToolsEnabled } from '@/lib/actions/aiTeamTools';

const STATE = { enabled: true, planAllows: true, changedBy: 'Casey Can', changedAt: '2026-12-20T14:55:16Z' };
const as = (role: string) => ({ allowed: true, userId: 'u-1', organizationId: 'org-1', role });

beforeEach(() => {
  mockAccess.mockReset();
  mockImpersonation.mockReset();
  mockImpersonation.mockResolvedValue(null);
  mockRead.mockReset();
  mockRead.mockResolvedValue(STATE);
  mockWrite.mockReset();
  mockWrite.mockResolvedValue({ ok: true, state: STATE });
  mockCreateClient.mockClear();
});

type PageProps = { aiTeamTools?: unknown; aiTeamToolsCanChange?: unknown };

describe('the settings page reads the switch for an admin (can change) and an IT admin (read-only)', () => {
  it('admin: read once with the server-side organization, passed to the client, can change it', async () => {
    mockAccess.mockResolvedValue(as('admin'));
    const el = (await SettingsPage()) as ReactElement<PageProps>;
    expect(el.type).toBe(OrgSettingsClient);
    expect(el.props.aiTeamTools).toEqual(STATE);
    expect(el.props.aiTeamToolsCanChange).toBe(true);
    expect(mockRead).toHaveBeenCalledTimes(1);
    expect(mockRead.mock.calls[0][1]).toBe('org-1');
  });

  it('it_admin (q27): read once with the server-side organization, passed to the client, read-only', async () => {
    mockAccess.mockResolvedValue(as('it_admin'));
    const el = (await SettingsPage()) as ReactElement<PageProps>;
    expect(el.type).toBe(OrgSettingsClient);
    expect(el.props.aiTeamTools).toEqual(STATE);
    expect(el.props.aiTeamToolsCanChange).toBe(false);
    expect(mockRead).toHaveBeenCalledTimes(1);
    expect(mockRead.mock.calls[0][1]).toBe('org-1');
  });

  it.each(['broker', 'agent'])('%s: never read; the page it gets has no switch card', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    const el = (await SettingsPage()) as ReactElement<PageProps>;
    expect(el.type).not.toBe(OrgSettingsClient);
    expect(el.props.aiTeamTools ?? null).toBeNull();
    expect(mockRead).not.toHaveBeenCalled();
    render(el);
    expect(screen.queryByTestId('ai-team-tools-header-row')).toBeNull();
    expect(screen.queryByRole('switch')).toBeNull();
  });

  it('agent as checkOrgSettingsAccess really answers (not allowed): redirected, never read', async () => {
    mockAccess.mockResolvedValue({ allowed: false, reason: 'unauthorized' });
    await expect(SettingsPage()).rejects.toThrow('NEXT_REDIRECT');
    expect(mockRead).not.toHaveBeenCalled();
  });

  it('a support session: never read, no state', async () => {
    mockImpersonation.mockResolvedValue({ target_user_id: 'u-2' });
    const el = (await SettingsPage()) as ReactElement<{ aiTeamTools?: unknown }>;
    expect(el.type).toBe(OrgSettingsClient);
    expect(el.props.aiTeamTools ?? null).toBeNull();
    expect(mockRead).not.toHaveBeenCalled();
  });

  it('a failed read: the page still renders, without the card', async () => {
    mockAccess.mockResolvedValue(as('admin'));
    mockRead.mockRejectedValue(new Error('network'));
    const el = (await SettingsPage()) as ReactElement<{ aiTeamTools?: unknown }>;
    expect(el.type).toBe(OrgSettingsClient);
    expect(el.props.aiTeamTools).toBeNull();
  });
});

describe('setAiTeamToolsEnabled', () => {
  it('admin: writes for the server-side organization and returns the read-back', async () => {
    mockAccess.mockResolvedValue(as('admin'));
    expect(await setAiTeamToolsEnabled(true)).toEqual({ ok: true, state: STATE });
    expect(mockWrite).toHaveBeenCalledTimes(1);
    expect(mockWrite.mock.calls[0].slice(1)).toEqual(['org-1', true]);
  });

  it('a support session: refused before any database call', async () => {
    mockImpersonation.mockResolvedValue({ target_user_id: 'u-2' });
    mockAccess.mockResolvedValue(as('admin'));
    expect(await setAiTeamToolsEnabled(true)).toEqual({ ok: false, error: 'impersonating' });
    expect(mockWrite).not.toHaveBeenCalled();
    expect(mockCreateClient).not.toHaveBeenCalled();
  });

  it.each(['it_admin', 'broker', 'agent'])('%s: refused before any database call', async (role) => {
    mockAccess.mockResolvedValue(as(role));
    expect(await setAiTeamToolsEnabled(true)).toEqual({ ok: false, error: 'not_allowed' });
    expect(mockWrite).not.toHaveBeenCalled();
  });

  it('not allowed on the settings page at all: refused', async () => {
    mockAccess.mockResolvedValue({ allowed: false, reason: 'unauthorized' });
    expect(await setAiTeamToolsEnabled(false)).toEqual({ ok: false, error: 'not_allowed' });
    expect(mockWrite).not.toHaveBeenCalled();
  });

  it('a non-boolean from the browser: refused', async () => {
    mockAccess.mockResolvedValue(as('admin'));
    expect(await setAiTeamToolsEnabled('yes' as unknown as boolean)).toEqual({ ok: false, error: 'invalid_input' });
    expect(mockWrite).not.toHaveBeenCalled();
  });
});
