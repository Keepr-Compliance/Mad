/**
 * BACKLOG-4274 (L3p): the desktop sign-in page and its callback, for a sign-in started at the
 * desktop lock screen (`purpose=unlock`) and for every other desktop sign-in.
 *
 * Real: /auth/desktop (marker write), the callback page, lib/desktop-handoff (real
 * sessionStorage), enforceSingleDesktopSession, sessionMarker. Mocked: the browser Supabase
 * client, mint, token claim, the IdP-name sync and JIT step, and the service client, whose rpc
 * is DesktopSessionsDb (transcribed from the 20260728 migration).
 *
 * THIS_MAC is the session the desktop holds today; MINTED is the one the callback mints.
 */

import { render, waitFor, screen, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom';
import { DesktopSessionsDb, makeToken } from '../../../helpers/desktopSessionsDb';

let mockSearchParams = new URLSearchParams();
const mockMint = jest.fn();
const mockClaim = jest.fn();
const mockServiceGetUser = jest.fn();
let mockDb: DesktopSessionsDb;

jest.mock('next/navigation', () => ({ useSearchParams: () => mockSearchParams }));
jest.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    auth: {
      getSession: jest.fn().mockResolvedValue({
        data: { session: { access_token: 'browser-access', refresh_token: 'r', provider_token: 'p', provider_refresh_token: 'pr' } },
        error: null,
      }),
      getUser: jest.fn().mockResolvedValue({ data: { user: { id: 'user-1', app_metadata: { provider: 'azure' } } }, error: null }),
      signOut: jest.fn().mockResolvedValue({ error: null }),
      signInWithOAuth: jest.fn().mockResolvedValue({ error: null }),
    },
    from: () => ({ select: () => ({ eq: () => ({ limit: async () => ({ data: [] }) }) }) }),
  }),
}));
jest.mock('@/lib/actions/syncDesktopIdpNames', () => ({ syncDesktopIdpNames: jest.fn().mockResolvedValue(undefined) }));
jest.mock('@/lib/actions/desktopJitJoin', () => ({ desktopJitJoin: jest.fn().mockResolvedValue({ status: 'ok' }) }));
jest.mock('@/lib/actions/mintDesktopSession', () => ({ mintDesktopSession: (...a: unknown[]) => mockMint(...a) }));
jest.mock('@/lib/actions/createTokenClaim', () => ({ createTokenClaim: (...a: unknown[]) => mockClaim(...a) }));
jest.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => ({
    auth: { getUser: (...a: unknown[]) => mockServiceGetUser(...a) },
    rpc: (fn: string, args: Record<string, unknown>) => mockDb.rpc(fn, args),
  }),
}));

import DesktopLoginPage from '@/app/auth/desktop/page';
import DesktopCallbackPage from '@/app/auth/desktop/callback/page';

const USER = 'user-1';
const THIS_MAC = 'sess-this-mac';
const OTHER_COMPUTER = 'sess-other-computer';
const MINTED = 'sess-minted';
const MINTED_ACCESS = makeToken({ session_id: MINTED, sub: USER });

/** Open /auth/desktop with the given query, the way the desktop app (or a re-entry) does. */
async function visitDesktopPage(query: string) {
  mockSearchParams = new URLSearchParams(query);
  render(<DesktopLoginPage />);
  await screen.findByRole('button', { name: /continue with google/i });
  cleanup();
}

async function runCallback() {
  render(<DesktopCallbackPage />);
  await waitFor(() => expect(mockClaim).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(mockDb.calls.some((c) => c.fn === 'track_desktop_session')).toBe(true));
}

beforeEach(() => {
  jest.clearAllMocks();
  window.sessionStorage.clear();
  mockSearchParams = new URLSearchParams();
  mockDb = new DesktopSessionsDb();
  mockDb.addSession(THIS_MAC, USER, 'node', { tracked: true });
  mockDb.addSession(OTHER_COMPUTER, USER, 'node', { tracked: true });
  mockDb.addSession(MINTED, USER, 'node');
  mockServiceGetUser.mockResolvedValue({ data: { user: { id: USER } }, error: null });
  mockMint.mockResolvedValue({ access_token: MINTED_ACCESS, refresh_token: 'minted-refresh' });
  mockClaim.mockResolvedValue({ success: true, claimId: 'claim-1' });
  Object.defineProperty(window, 'location', {
    writable: true,
    configurable: true,
    value: { href: '', hash: '', search: '', origin: 'https://portal.test' },
  });
  jest.spyOn(console, 'error').mockImplementation(() => undefined);
});

afterEach(() => {
  cleanup();
  (console.error as jest.Mock).mockRestore?.();
});

describe('unlock (purpose=unlock)', () => {
  it('N1 tracks the minted session and revokes nothing; this Mac and the other computer stay', async () => {
    await visitDesktopPage('from=desktop&purpose=unlock');
    await runCallback();

    expect(mockDb.calls).toEqual([
      { fn: 'track_desktop_session', args: { p_user_id: USER, p_session_id: MINTED } },
    ]);
    expect(mockDb.sessionIds().sort()).toEqual([MINTED, OTHER_COMPUTER, THIS_MAC].sort());
    await waitFor(() => expect(window.location.href).toBe('keepr://callback?claim=claim-1'));
  });

  it('N1 a re-entry without parameters (Try Again) is still an unlock', async () => {
    await visitDesktopPage('from=desktop&purpose=unlock');
    await visitDesktopPage('');
    await runCallback();
    expect(mockDb.calls.map((c) => c.fn)).toEqual(['track_desktop_session']);
    expect(mockDb.sessionIds()).toContain(THIS_MAC);
  });

  it('N4 the claim fails: an error, no tokens in any URL, nothing revoked', async () => {
    mockClaim.mockResolvedValue({ success: false, error: 'claim infra down' });
    await visitDesktopPage('from=desktop&purpose=unlock');
    render(<DesktopCallbackPage />);

    expect(await screen.findByText('Sign in failed')).toBeInTheDocument();
    expect(
      screen.getByText('We could not finish signing you in to the desktop app. Please try signing in again.'),
    ).toBeInTheDocument();
    expect(window.location.href).toBe('');
    expect(document.body.innerHTML).not.toContain(MINTED_ACCESS);
    expect(document.body.innerHTML).not.toContain('access_token');
    expect(mockDb.sessionIds()).toContain(THIS_MAC);
    expect(mockDb.calls.some((c) => c.fn === 'revoke_desktop_sessions')).toBe(false);
  });
});

describe('every other desktop sign-in (unchanged)', () => {
  it('N2 from=desktop without purpose: LIST → REVOKE → TRACK; the other tracked sessions are revoked', async () => {
    await visitDesktopPage('from=desktop');
    await runCallback();

    expect(mockDb.calls.map((c) => c.fn)).toEqual([
      'list_other_desktop_sessions',
      'revoke_desktop_sessions',
      'track_desktop_session',
    ]);
    expect(mockDb.sessionIds()).toEqual([MINTED]);
  });

  it('N3 a fresh from=desktop after an unlock in the same tab revokes again', async () => {
    await visitDesktopPage('from=desktop&purpose=unlock');
    await visitDesktopPage('from=desktop');
    await runCallback();
    expect(mockDb.calls.map((c) => c.fn)).toContain('revoke_desktop_sessions');
    expect(mockDb.sessionIds()).toEqual([MINTED]);
  });

  it('N4 the claim fails: the token-in-URL fallback is used, as today', async () => {
    mockClaim.mockResolvedValue({ success: false, error: 'claim infra down' });
    await visitDesktopPage('from=desktop');
    render(<DesktopCallbackPage />);
    await waitFor(() => expect(window.location.href).toMatch(/^keepr:\/\/callback\?access_token=/));
    const url = new URL(window.location.href);
    expect(url.searchParams.get('access_token')).toBe(MINTED_ACCESS);
    expect(url.searchParams.get('refresh_token')).toBe('minted-refresh');
  });
});
