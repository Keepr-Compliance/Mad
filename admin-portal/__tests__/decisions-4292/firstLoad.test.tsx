// @vitest-environment jsdom

/**
 * BACKLOG-4292: the first load of the decisions pages.
 * - No request goes out before the browser client has a session.
 * - A first answer refused for lack of a session is followed by exactly one more try.
 * - A failed load shows a fixed sentence, never the text of the error.
 *
 * Error objects are not written by hand: `realError` runs the real supabase-js client
 * over a fake fetch and returns the `error` it hands back.
 */
import React from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { createClient as createRealClient } from '@supabase/supabase-js';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { callNames, fail, ok, resetRpc, rpcState, SIGNED_IN, stubClient, type RpcHandler } from './rpcStub';
import { FX, id } from './fixtures';
import { listCaptured, waitingCaptured } from './listFixtures';

vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'user-test', email: 'someone@example.test', user_metadata: {} }, signOut: vi.fn() }),
}));
vi.mock('@/components/providers/PermissionsProvider', () => ({
  usePermissions: () => ({ hasPermission: () => true, roleName: 'Admin', loading: false }),
}));
vi.mock('@/lib/supabase/client', () => ({ createClient: () => stubClient() }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/dashboard/pm/decisions',
  useParams: () => ({ id: 'decision-test' }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import { DecisionsList } from '@/app/dashboard/pm/decisions/DecisionsList';
import DecisionDetailPage from '@/app/dashboard/pm/decisions/[id]/page';
import { DecisionsPanel } from '@/app/dashboard/pm/components/DecisionsPanel';
import { Sidebar } from '@/components/layout/Sidebar';
import { resetViewerOwnerCache } from '@/lib/pm-decisions/use-viewer-is-decision-owner';
import { LOAD_FAILED_TEXT, NO_ACCESS_TEXT } from '@/lib/pm-decisions/load-failure';
import { isMissingSessionRefusal, SESSION_WAIT_MS } from '@/lib/supabase/signedInCall';

const REFUSED_LIST = {
  code: '42501',
  details: null,
  hint: null,
  message: 'permission denied for function pm_list_decisions',
};

const flush = (ms = 50) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
const calls = (fn: string) => callNames().filter((n) => n === fn).length;
/** The main list call; the item-options call asks for 500. */
const listCalls = () =>
  rpcState.calls.filter((c) => c.fn === 'pm_list_decisions' && c.params?.p_limit !== 500).length;
const retryButton = () => screen.queryByRole('button', { name: 'Try again' });

const answers: Record<string, RpcHandler> = {
  pm_list_decisions: ok(listCaptured),
  pm_list_assignable_users: ok([]),
  pm_decision_viewer_is_owner: ok(false),
  pm_decisions_waiting_count: ok(waitingCaptured),
  pm_list_item_decisions: ok(FX.item_empty),
};

/** `refusals` refused answers, then the good one (main list call only). */
function refusedThenOk(refusals: number): RpcHandler {
  let n = 0;
  return (params) => {
    if (params?.p_limit === 500) return { data: listCaptured, error: null };
    n += 1;
    return n <= refusals ? { data: null, error: REFUSED_LIST } : { data: listCaptured, error: null };
  };
}

async function realError(fetchImpl: () => Promise<Response>): Promise<unknown> {
  const client = createRealClient('https://example.test', 'key-test', {
    auth: { persistSession: false, autoRefreshToken: false },
    global: { fetch: fetchImpl },
  });
  return (await client.rpc('pm_list_decisions')).error;
}
const json = (status: number, body: unknown) => async () =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(console, 'error').mockImplementation(() => {});
  resetViewerOwnerCache();
  resetRpc(answers);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('no request before the session', () => {
  const sites: Array<[string, () => React.ReactElement, string[]]> = [
    [
      'list',
      () => <DecisionsList initialView="cards" />,
      ['pm_list_decisions', 'pm_list_assignable_users', 'pm_decision_viewer_is_owner'],
    ],
    [
      'detail',
      () => <DecisionDetailPage />,
      ['pm_get_decision_detail', 'pm_list_assignable_users', 'pm_decision_viewer_is_owner'],
    ],
    ['item panel', () => <DecisionsPanel itemId={id(2)} />, ['pm_list_item_decisions', 'pm_decision_viewer_is_owner']],
    [
      'sidebar',
      () => <Sidebar collapsed={false} onToggle={() => {}} />,
      ['pm_decisions_waiting_count', 'pm_decision_viewer_is_owner'],
    ],
  ];

  it.each(sites)('%s: none while there is no session, each one after it arrives', async (_name, ui, expected) => {
    rpcState.session = null;
    render(ui());
    await flush(15_000);
    expect(callNames().filter((n) => expected.includes(n))).toEqual([]);
    expect(retryButton()).toBeNull();
    rpcState.session = SIGNED_IN;
    await flush(1_000);
    for (const fn of expected) expect(calls(fn), fn).toBeGreaterThan(0);
  });

  it('the list shows the loading state while waiting, then the list by itself', async () => {
    rpcState.session = null;
    render(<DecisionsList initialView="cards" />);
    await flush(15_000);
    expect(screen.getByText('Loading...')).toBeTruthy();
    rpcState.session = SIGNED_IN;
    await flush(1_000);
    expect(screen.getAllByTestId('decision-card').length).toBeGreaterThan(0);
  });

  it('a session that never arrives: the sentence after the wait, no request; "Try again" loads it', async () => {
    rpcState.session = null;
    render(<DecisionsList initialView="cards" />);
    await flush(SESSION_WAIT_MS - 1_000);
    expect(screen.getByText('Loading...')).toBeTruthy();
    await flush(2_000);
    expect(screen.getByText(LOAD_FAILED_TEXT)).toBeTruthy();
    expect(rpcState.calls).toEqual([]);
    rpcState.session = SIGNED_IN;
    fireEvent.click(retryButton() as HTMLElement);
    await flush();
    expect(screen.getAllByTestId('decision-card').length).toBeGreaterThan(0);
    expect(screen.queryByText(LOAD_FAILED_TEXT)).toBeNull();
  });
});

describe('one more try after a refusal for lack of a session', () => {
  it('waits for the session, then exactly one more call, then the list', async () => {
    const inner = refusedThenOk(1);
    resetRpc({
      ...answers,
      // The session is gone by the time the request is made.
      pm_list_decisions: (p) => {
        const r = inner(p);
        if (r.error) rpcState.session = null;
        return r;
      },
    });
    render(<DecisionsList initialView="cards" />);
    await flush(10_000);
    expect(listCalls()).toBe(1);
    expect(screen.getByText('Loading...')).toBeTruthy();
    rpcState.session = SIGNED_IN;
    await flush(1_000);
    expect(listCalls()).toBe(2);
    expect(screen.getAllByTestId('decision-card').length).toBeGreaterThan(0);
    await flush(60_000);
    expect(listCalls()).toBe(2);
  });

  it('refused every time: two calls, then the sentence, and no more calls', async () => {
    resetRpc({ ...answers, pm_list_decisions: refusedThenOk(20) });
    render(<DecisionsList initialView="cards" />);
    await flush(60_000);
    expect(listCalls()).toBe(2);
    expect(screen.getByText(LOAD_FAILED_TEXT)).toBeTruthy();
    expect(retryButton()).toBeTruthy();
  });

  it('a signed-in user without access: one call, the access sentence, no button', async () => {
    resetRpc({ ...answers, pm_list_decisions: fail(FX.err_stranger_list) });
    render(<DecisionsList initialView="cards" />);
    await flush(60_000);
    expect(listCalls()).toBe(1);
    expect(screen.getByText(NO_ACCESS_TEXT)).toBeTruthy();
    expect(retryButton()).toBeNull();
  });

  it('which refusals count as a missing session', () => {
    for (const fn of Object.keys(answers)) {
      expect(isMissingSessionRefusal({ ...REFUSED_LIST, message: `permission denied for function ${fn}` })).toBe(true);
    }
    for (const code of ['PGRST301', 'PGRST302', 'PGRST303']) expect(isMissingSessionRefusal({ code })).toBe(true);
    for (const err of [FX.err_stranger_list, FX.err_not_owner, FX.err_not_found, new Error('x'), null, 'x']) {
      expect(isMissingSessionRefusal(err)).toBe(false);
    }
  });
});

describe('the text of an error never reaches the page', () => {
  const failures: Array<[string, () => Promise<unknown>, string]> = [
    ['refused, no session', () => realError(json(401, REFUSED_LIST)), LOAD_FAILED_TEXT],
    ['no internal role', () => realError(json(403, FX.err_stranger_list)), NO_ACCESS_TEXT],
    ['network', () => realError(async () => Promise.reject(new TypeError('Failed to fetch'))), LOAD_FAILED_TEXT],
    ['gateway page', () => realError(async () => new Response('<html>Bad Gateway</html>', { status: 502 })), LOAD_FAILED_TEXT],
    ['server error', () => realError(json(500, { code: 'XX000', details: null, hint: null, message: 'boom' })), LOAD_FAILED_TEXT],
  ];
  const pages: Array<[string, string, () => React.ReactElement]> = [
    ['list', 'pm_list_decisions', () => <DecisionsList initialView="cards" />],
    ['detail', 'pm_get_decision_detail', () => <DecisionDetailPage />],
    ['item panel', 'pm_list_item_decisions', () => <DecisionsPanel itemId={id(2)} />],
  ];
  const cases = pages.flatMap((p) => failures.map((f) => [p[0], f[0], p, f] as const));

  it.each(cases)('%s: %s', async (_p, _f, [, fn, ui], [, make, sentence]) => {
    const pending = make();
    await flush(5_000);
    const error = (await pending) as { message: string };
    expect(error.message.length).toBeGreaterThan(0);
    resetRpc({ ...answers, [fn]: fail(error) });
    render(ui());
    await flush(1_000);
    expect(screen.getByRole('alert').querySelector('p')?.textContent).toBe(sentence);
    expect(document.body.textContent).not.toContain(error.message);
    expect(!!retryButton()).toBe(sentence === LOAD_FAILED_TEXT);
  });

  it.each(pages)('%s: "Try again" makes the call again', async (_p, fn, ui) => {
    resetRpc({ ...answers, [fn]: fail(FX.err_key_with_text) });
    render(ui());
    await flush(1_000);
    const before = calls(fn);
    fireEvent.click(retryButton() as HTMLElement);
    await flush(1_000);
    expect(calls(fn)).toBeGreaterThan(before);
    expect(retryButton()).toBeTruthy();
  });

  const malformed: Array<[string, unknown]> = [
    ['null', null],
    ['a string', 'nope'],
    ['an empty object', {}],
    ['a row without its fields', { decisions: [{}], total: 1, open: 1, decision: {}, comments: [], events: [], related: [] }],
  ];
  it.each(pages.slice(0, 2).flatMap((p) => malformed.map((m) => [p[0], m[0], p, m] as const)))(
    '%s: malformed answer, %s',
    async (_p, _m, [, fn, ui], [, data]) => {
      resetRpc({ ...answers, [fn]: ok(data) });
      render(ui());
      await flush(1_000);
      expect(screen.getByRole('alert').querySelector('p')?.textContent).toBe(LOAD_FAILED_TEXT);
      expect(document.body.textContent).not.toContain('Invalid response');
    }
  );

  it('a refresh that fails keeps the list and shows the sentence above it', async () => {
    let failing = false;
    resetRpc({
      ...answers,
      pm_list_decisions: () => (failing ? { data: null, error: FX.err_key_with_text } : { data: listCaptured, error: null }),
    });
    render(<DecisionsList initialView="table" />);
    await flush(1_000);
    failing = true;
    fireEvent.change(screen.getAllByPlaceholderText('Search decisions...')[0], { target: { value: 'x' } });
    await flush(2_000);
    expect(screen.getByRole('alert').textContent).toBe(`${LOAD_FAILED_TEXT}Try again`);
    expect(screen.getAllByTestId('decision-card').length).toBeGreaterThan(0);
  });

  it('the sidebar shows no number and no text on a refusal', async () => {
    resetRpc({ ...answers, pm_decisions_waiting_count: fail(REFUSED_LIST) });
    render(<Sidebar collapsed={false} onToggle={() => {}} />);
    await flush(60_000);
    expect(calls('pm_decisions_waiting_count')).toBe(2);
    expect(screen.queryByTestId('decisions-waiting-count')).toBeNull();
    expect(document.body.textContent).not.toContain('permission denied');
  });
});
