/**
 * BACKLOG-4295 PR-2: how My deals is reached, and what its code may touch.
 * - Static: the pages and their modules import no service client, no support-session data client, and read no table.
 * - Middleware rule (lib/auth/membership.ts): /dashboard/deals opens for full users, a brokerage agent and a
 *   personal-org owner; never for a deactivated or unlicensed member.
 * - Nav: the entry shows only when the layout says so and never while impersonating; the layout's answer is true
 *   only on cloud_autosave_entitled() = true.
 * - Refresh: on focus and every 60 s, single flight, not while hidden.
 */

import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { act, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';

const mockRefresh = jest.fn();
const mockRouter = { refresh: mockRefresh };
jest.mock('next/navigation', () => ({
  useRouter: () => mockRouter, // one object, as Next's
  usePathname: () => '/dashboard/deals',
}));

import { mayOpenDashboardPath, type PortalAccess } from '@/lib/auth/membership';
import { myDealsNavVisible } from '@/lib/deals/nav';
import { Sidebar } from '@/components/layout/Sidebar';
import { DEALS_POLL_MS, DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import { getPhoneTitle } from '@/lib/dashboard-page-titles';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';

const ROOT = path.resolve(__dirname, '../..');
const walk = (p: string): string[] =>
  statSync(p).isDirectory() ? readdirSync(p).flatMap((e) => walk(path.join(p, e))) : /\.(ts|tsx)$/.test(p) ? [p] : [];
const FILES = ['app/dashboard/deals', 'components/deals', 'lib/deals'].flatMap((d) => walk(path.join(ROOT, d)));

describe('static: My deals reads only through the web_* functions with the session client', () => {
  it('finds the files it checks', () => {
    const rel = FILES.map((f) => path.relative(ROOT, f).split(path.sep).join('/')).sort();
    expect(rel).toEqual([
      'app/dashboard/deals/[id]/messages/[messageId]/page.tsx',
      'app/dashboard/deals/[id]/page.tsx',
      'app/dashboard/deals/page.tsx',
      'components/deals/DealChecklists.tsx',
      'components/deals/DealContacts.tsx',
      'components/deals/DealFilters.tsx',
      'components/deals/DealMessages.tsx',
      'components/deals/DealsAutoRefresh.tsx',
      'components/deals/DealsParts.tsx',
      'lib/deals/listUrl.ts',
      'lib/deals/messages.ts',
      'lib/deals/nav.ts',
      'lib/deals/text.ts',
      'lib/deals/types.ts',
      'lib/deals/webReads.ts',
    ]);
  });

  it.each(FILES.map((f) => [path.relative(ROOT, f), f]))('%s: no service client, no data client, no table read', (_r, f) => {
    const src = readFileSync(f, 'utf8');
    expect(src).not.toMatch(/supabase\/service|createServiceClient|SUPABASE_SERVICE_ROLE|impersonation-guards|getDataClient|scoped-client/);
    expect(src).not.toMatch(/\.from\(\s*['"`]/);
    expect(src).not.toMatch(/get:\s*true/);
    // Message bodies and every reader value are text: never parsed as HTML (SR S3).
    expect(src).not.toMatch(/dangerouslySetInnerHTML|innerHTML/);
  });

  it('the only rpc names are the four web_* functions (and cloud_autosave_entitled for the nav entry)', () => {
    const names = new Set<string>();
    for (const f of FILES) for (const m of readFileSync(f, 'utf8').matchAll(/['"`](web_[a-z_]+|cloud_[a-z_]+)['"`]/g)) names.add(m[1]);
    expect([...names].sort()).toEqual(['cloud_autosave_entitled', 'web_get_deal', 'web_get_message', 'web_list_deal_messages', 'web_list_deals']);
    const reads = readFileSync(path.join(ROOT, 'lib/deals/webReads.ts'), 'utf8');
    expect(reads).toMatch(/from '@\/lib\/supabase\/server'/);
  });
});

describe('who may open /dashboard/deals (middleware rule)', () => {
  const floor = (via: string) => ({ kind: 'floor', via, role: 'agent' }) as unknown as PortalAccess;
  it.each([
    ['full', { kind: 'full', role: 'admin' } as unknown as PortalAccess, true],
    ['floor brokerage agent', floor('brokerage'), true],
    ['floor personal-org owner', floor('personal_owner'), true],
    ['floor deactivated', floor('deactivated'), false],
    ['floor unlicensed', floor('unlicensed'), false],
    ['none', { kind: 'none' } as unknown as PortalAccess, false],
  ])('%s', (_n, access, expected) => {
    for (const p of ['/dashboard/deals', '/dashboard/deals/x', '/dashboard/deals/x/messages/y']) {
      expect(mayOpenDashboardPath(access, p)).toBe(expected);
    }
    expect(mayOpenDashboardPath(access, '/dashboard/dealsx')).toBe(access.kind === 'full');
  });
});

describe('the nav entry', () => {
  const base = { collapsed: false, onToggle: () => {}, displayEmail: 'a@example.test', floorOnly: true };
  it('shows My deals when the layout says so', () => {
    render(<Sidebar {...base} isImpersonating={false} showMyDeals />);
    expect(screen.getAllByText(PENDING_WORDING.deals_title.text)[0].closest('a')?.getAttribute('href')).toBe('/dashboard/deals');
  });
  it('hides it otherwise, and always while impersonating', () => {
    const { unmount } = render(<Sidebar {...base} isImpersonating={false} />);
    expect(screen.queryByText(PENDING_WORDING.deals_title.text)).toBeNull();
    unmount();
    render(<Sidebar {...base} isImpersonating showMyDeals />);
    expect(screen.queryByText(PENDING_WORDING.deals_title.text)).toBeNull();
  });
  it.each([
    [{ data: true, error: null }, true],
    [{ data: false, error: null }, false],
    [{ data: null, error: { code: 'PGRST202' } }, false],
    [{ data: 'true', error: null }, false],
  ])('cloud_autosave_entitled %j -> %s', async (answer, expected) => {
    const rpc = jest.fn(async () => answer);
    expect(await myDealsNavVisible({ rpc })).toBe(expected);
    expect(rpc).toHaveBeenCalledWith('cloud_autosave_entitled', {});
  });
  it('a thrown call hides it', async () => {
    expect(await myDealsNavVisible({ rpc: () => Promise.reject(new Error('x')) })).toBe(false);
  });
  it('phone title', () => {
    expect(getPhoneTitle('/dashboard/deals')).toBe(PENDING_WORDING.deals_title.text);
    expect(getPhoneTitle('/dashboard/deals/abc')).toBe(PENDING_WORDING.deals_title.text);
    expect(getPhoneTitle('/dashboard/deals/abc/messages/def')).toBe(PENDING_WORDING.deals_title.text);
  });
});

describe('refresh on focus and every 60 s', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    mockRefresh.mockReset();
  });
  afterEach(() => jest.useRealTimers());

  const back = () =>
    act(() => {
      // switching back to the tab fires both
      window.dispatchEvent(new Event('focus'));
      document.dispatchEvent(new Event('visibilitychange'));
    });

  it('every 60 s; on coming back, once and at most every 15 s; not while hidden', () => {
    render(<DealsAutoRefresh />);
    expect(DEALS_POLL_MS).toBe(60_000);
    expect(mockRefresh).not.toHaveBeenCalled();
    back();
    expect(mockRefresh).toHaveBeenCalledTimes(1);
    act(() => jest.advanceTimersByTime(14_999));
    back();
    expect(mockRefresh).toHaveBeenCalledTimes(1);
    act(() => jest.advanceTimersByTime(1));
    back();
    expect(mockRefresh).toHaveBeenCalledTimes(2);
    act(() => jest.advanceTimersByTime(45_000)); // the 60 s tick
    expect(mockRefresh).toHaveBeenCalledTimes(3);
    const vis = jest.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    act(() => jest.advanceTimersByTime(60_000));
    back();
    expect(mockRefresh).toHaveBeenCalledTimes(3);
    vis.mockRestore();
  });
});
