/**
 * BACKLOG-4238 — the AI apps card on My Account: the connected apps are listed
 * on the card (read on the server through listMyConnections), the empty and
 * load-failed texts, a support session lists nothing and reads nothing, and the
 * whole card links to the AI apps page. Rows go through the real envelope
 * check: the RPC is mocked, listMyConnections is not.
 */

import { render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { readFileSync } from 'node:fs';
import path from 'node:path';

const mockRpc = jest.fn();
const mockGetUser = jest.fn();
const mockGetImpersonationSession = jest.fn();
let mockCookieHeader: string | null = null;
let mockClientImpersonating = false;

jest.mock('next/headers', () => ({
  headers: async () => ({ get: (name: string) => (name.toLowerCase() === 'cookie' ? mockCookieHeader : null) }),
}));
jest.mock('@/lib/supabase/server', () => ({
  createClient: async () => ({ rpc: (...a: unknown[]) => mockRpc(...a), auth: { getUser: () => mockGetUser() } }),
}));
jest.mock('@/lib/impersonation', () => ({ getImpersonationSession: () => mockGetImpersonationSession() }));
jest.mock('@/lib/account/getAccountView', () => ({ getAccountView: async () => null }));
jest.mock('next/navigation', () => ({
  redirect: (to: string) => {
    throw new Error(`NEXT_REDIRECT ${to}`);
  },
}));
jest.mock('@/lib/actions/myPhone', () => ({ getMyPhone: async () => ({ ok: true, phone: null }), setMyPhone: jest.fn() }));
jest.mock('@/components/providers/ImpersonationProvider', () => ({
  useImpersonation: () => ({ isImpersonating: mockClientImpersonating }),
}));
jest.mock('@/lib/actions/getActiveDevices', () => ({ getActiveDevices: async () => ({ success: true, devices: [] }) }));
jest.mock('@/components/ActiveSessionsList', () => ({ ActiveSessionsList: () => null }));
jest.mock('@/lib/actions/signOutAllDevices', () => ({ signOutAllDevices: async () => ({ success: true }) }));

import AccountPage from '@/app/dashboard/account/page';
import { IMPERSONATION_COOKIE_NAME } from '@/lib/constants';
import { AI_APPS, M_A, PROVIDER_LABELS } from '@/lib/mcp/account/messages';
import { CONNECTION_ID, CONNECTION_ID_2, EMAIL, clearMcpEnv, connectionRow, setMcpEnv } from './fixtures';

const AI_APPS_HREF = '/dashboard/account/ai-apps';
const IMPERSONATION_COOKIE = `${IMPERSONATION_COOKIE_NAME}=x`;

let restoreEnv: () => void;
beforeEach(() => {
  restoreEnv = setMcpEnv();
  mockRpc.mockReset();
  mockGetUser.mockReset();
  mockGetImpersonationSession.mockReset();
  mockGetUser.mockResolvedValue({ data: { user: { id: 'u', email: EMAIL } } });
  mockGetImpersonationSession.mockResolvedValue(null);
  mockCookieHeader = 'a=1';
  mockClientImpersonating = false;
});
afterEach(() => {
  restoreEnv();
});

function listOk(rows: unknown[]) {
  return { data: { ok: true, connections: rows }, error: null };
}

async function renderPage() {
  return render(await AccountPage());
}

const card = () => screen.getByTestId('account-ai-apps-card');
const listRpcCalls = () => mockRpc.mock.calls.filter((c) => c[0] === 'mcp_list_my_connections');

describe('connected apps on the card', () => {
  it('lists each app with its provider and last-used line, read once on the server', async () => {
    mockRpc.mockResolvedValue(
      listOk([
        connectionRow({ id: CONNECTION_ID, provider: 'anthropic', last_used_at: '2026-11-12T09:00:00+00:00' }),
        connectionRow({ id: CONNECTION_ID_2, provider: 'openai', client_name: 'ChatGPT', redirect_host: 'chatgpt.com' }),
      ])
    );
    await renderPage();
    expect(listRpcCalls()).toHaveLength(1);
    const items = within(card()).getAllByTestId('account-ai-app');
    expect(items.map((li) => li.textContent)).toEqual([
      `${PROVIDER_LABELS.anthropic} · ${AI_APPS.lastUsed('Nov 12, 2026')}`,
      `${PROVIDER_LABELS.openai} · ${AI_APPS.notUsed}`,
    ]);
    // Nothing the card does not need: no return host, no app name, no Disconnect.
    expect(card()).not.toHaveTextContent('chatgpt.com');
    expect(within(card()).queryByRole('button')).toBeNull();
  });

  it('names the first three and counts the rest', async () => {
    const ids = [1, 2, 3, 4, 5].map((n) => `00000000-0000-4000-8000-00000042380${n}`); // pii-allow-uuid: invented fixture ids
    mockRpc.mockResolvedValue(listOk(ids.map((id) => connectionRow({ id }))));
    await renderPage();
    expect(within(card()).getAllByTestId('account-ai-app')).toHaveLength(3);
    expect(card()).toHaveTextContent(AI_APPS.more(2));
  });

  it('none connected: the AI apps page empty text', async () => {
    mockRpc.mockResolvedValue(listOk([]));
    await renderPage();
    expect(card()).toHaveTextContent(M_A.empty);
    expect(within(card()).queryAllByTestId('account-ai-app')).toHaveLength(0);
  });

  it.each([
    ['a transport error', { data: null, error: { name: 'Err', code: 'X' } }],
    ['a refusal', { data: { ok: false, error: 'not_signed_in' }, error: null }],
    ['a malformed row', { data: { ok: true, connections: [{ id: CONNECTION_ID }] }, error: null }],
  ])('%s: the load-failed text, and the rest of the page still renders', async (_label, result) => {
    mockRpc.mockResolvedValue(result);
    await renderPage();
    expect(card()).toHaveTextContent(M_A.loadFailed);
    expect(screen.getByText('Session Management')).toBeInTheDocument();
  });

  it('a rejected RPC call: the load-failed text, no redirect', async () => {
    mockRpc.mockRejectedValue(new Error('boom'));
    await renderPage();
    expect(card()).toHaveTextContent(M_A.loadFailed);
  });
});

// ------------------------------------------------------------------------------------------------- BACKLOG-4297
// get_my_ai_connections_allowed exists in no database yet; its answers follow the plan (pm_comments daa133c3), not a capture.
describe('BACKLOG-4297: the brokerage has turned AI app connections off', () => {
  const OFF_TEXT = 'Your brokerage has turned off AI app connections.';
  const EMPTY_OFF = 'You have no AI apps connected.';
  const OFF = { data: { ok: true, allowed: false }, error: null };
  const ON = { data: { ok: true, allowed: true }, error: null };
  const MISSING = { data: null, error: { name: 'PostgrestError', code: 'PGRST202', message: 'not found' } };
  const allowedCalls = () => mockRpc.mock.calls.filter((c) => c[0] === 'get_my_ai_connections_allowed');
  const answer = (list: unknown, allowed: unknown) =>
    mockRpc.mockImplementation(async (fn: string) => {
      if (fn !== 'get_my_ai_connections_allowed') return list;
      if (allowed instanceof Error) throw allowed;
      return allowed;
    });
  /** The card's text block (everything but the arrow icon, a library's markup) for one pair of answers. */
  const cardWith = async (list: unknown, allowed: unknown) => {
    answer(list, allowed);
    const { unmount } = await renderPage();
    const html = card().firstElementChild!.outerHTML;
    unmount();
    return html;
  };

  it('off, with an app: says so above the list, which stays; one call for the switch', async () => {
    answer(listOk([connectionRow()]), OFF);
    await renderPage();
    const line = screen.getByTestId('account-ai-apps-off');
    expect(card()).toContainElement(line);
    expect(line.textContent).toBe(OFF_TEXT);
    const list = within(card()).getByTestId('account-ai-apps-list');
    expect(within(list).getAllByTestId('account-ai-app')).toHaveLength(1);
    expect(line.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(allowedCalls()).toEqual([['get_my_ai_connections_allowed']]);
    expect(screen.getByTestId('account-ai-apps-link')).toHaveAttribute('href', AI_APPS_HREF);
  });

  it('off, with no app: says so, and does not say how to connect one', async () => {
    answer(listOk([]), OFF);
    await renderPage();
    expect(screen.getByTestId('account-ai-apps-off').textContent).toBe(OFF_TEXT);
    expect(within(card()).getByText(EMPTY_OFF)).toBeInTheDocument();
    expect(card()).not.toHaveTextContent('To connect one');
  });

  it('on: the card of before, exact markup, with and without an app', async () => {
    // recorded from the card at e1b057144, before it read the switch
    const saved = JSON.parse(readFileSync(path.join(__dirname, '../fixtures/account-card-e1b057144.json'), 'utf8')) as Record<string, string>;
    expect(await cardWith(listOk([connectionRow()]), ON)).toBe(saved.one_app);
    expect(await cardWith(listOk([]), ON)).toBe(saved.no_app);
  });

  it.each<[string, unknown]>([
    ['the function is missing', MISSING],
    ['a transport error', { data: null, error: { name: 'PostgrestError', code: 'XX000', message: 'raw database text' } }],
    ['a call that throws', new Error('network')],
    ['impersonating', { data: { ok: false, error: 'impersonating' }, error: null }],
    ['allowed false with ok false', { data: { ok: false, allowed: false }, error: null }],
    ['allowed false with an extra key', { data: { ok: true, allowed: false, x: 1 }, error: null }],
    ['allowed null', { data: { ok: true, allowed: null }, error: null }],
    ['a bare false', { data: false, error: null }],
  ])('%s is never shown as off: exactly the card shown when connections are on', async (_l, allowed) => {
    for (const list of [listOk([connectionRow()]), listOk([])]) {
      expect(await cardWith(list, allowed)).toBe(await cardWith(list, ON));
    }
  });

  it('off with a list that cannot be read: the load-failed text only', async () => {
    const failed = { data: null, error: { name: 'Err', code: 'X' } };
    expect(await cardWith(failed, OFF)).toBe(await cardWith(failed, ON));
  });

  it('a support session does not ask', async () => {
    mockGetImpersonationSession.mockResolvedValue({ target_user_id: 'someone' });
    answer(listOk([]), OFF);
    await renderPage();
    expect(allowedCalls()).toEqual([]);
    expect(card()).toHaveTextContent(M_A.supportSession);
  });
});

describe('the way to the AI apps page', () => {
  it('the whole card is one link to the AI apps page', async () => {
    mockRpc.mockResolvedValue(listOk([connectionRow()]));
    await renderPage();
    const link = screen.getByTestId('account-ai-apps-link');
    expect(link.tagName).toBe('A');
    expect(link).toHaveAttribute('href', AI_APPS_HREF);
    expect(link).toContainElement(card());
  });
});

describe('support session', () => {
  it('impersonation session: no list call, the support message, no rows, no link', async () => {
    mockGetImpersonationSession.mockResolvedValue({ target_user_id: 'someone' });
    mockRpc.mockResolvedValue(listOk([connectionRow()]));
    await renderPage();
    expect(listRpcCalls()).toHaveLength(0);
    expect(card()).toHaveTextContent(M_A.supportSession);
    expect(within(card()).queryAllByTestId('account-ai-app')).toHaveLength(0);
    expect(screen.queryByTestId('account-ai-apps-link')).toBeNull();
  });

  it('support-session cookie present (the AI apps page rule): no list call, no rows', async () => {
    mockCookieHeader = `a=1; ${IMPERSONATION_COOKIE}`;
    mockRpc.mockResolvedValue(listOk([connectionRow()]));
    await renderPage();
    expect(listRpcCalls()).toHaveLength(0);
    expect(card()).toHaveTextContent(M_A.supportSession);
  });
});

describe('support session seen only by the client', () => {
  it('the client signal alone hides the rows and the link', async () => {
    mockClientImpersonating = true;
    mockRpc.mockResolvedValue(listOk([connectionRow()]));
    await renderPage();
    expect(card()).toHaveTextContent(M_A.supportSession);
    expect(within(card()).queryAllByTestId('account-ai-app')).toHaveLength(0);
    expect(screen.queryByTestId('account-ai-apps-link')).toBeNull();
  });
});

describe('MCP off', () => {
  it('no card and no list call', async () => {
    clearMcpEnv();
    mockRpc.mockResolvedValue(listOk([connectionRow()]));
    await renderPage();
    expect(screen.queryByTestId('account-ai-apps-card')).toBeNull();
    expect(listRpcCalls()).toHaveLength(0);
  });
});
