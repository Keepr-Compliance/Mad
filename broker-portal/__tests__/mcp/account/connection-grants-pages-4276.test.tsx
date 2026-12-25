/**
 * BACKLOG-4276: the approval page, its Allow action and the AI apps page for a connection with personal access, team
 * access, or both, on the answers before and from migration 20261220200000.
 *
 * Database answers, TRANSCRIBED from the database contract (pm_comments 4c3f733b, sections 1, 3 and 4), not captured:
 * - mcp_authorize_view: the 13 keys of today plus `team` on every ok answer. 'mcp:read' / 'mcp:todos' with team false is
 *   personal, with team true both; 'mcp:team' always has team true. not_entitled and busy are refusals of view and approve.
 * - mcp_list_my_connection_access: the 5 keys of today plus `team`, templates_reconnect and team_reconnect, 8 keys
 *   (contract addendum 1, pm_comments 4ca9c524). The 6-key row without the last two is accepted but never shipped. `messages` is true for a team-only connection too.
 * - mcp_list_my_connections: unchanged; a connection with both shows 'mcp:read' or 'mcp:todos', a team-only one 'mcp:team'.
 */

import { act, fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';

const mockRpc = jest.fn();
let mockCookieHeader: string | null = null;
jest.mock('next/headers', () => ({
  headers: async () => ({ get: (name: string) => (name.toLowerCase() === 'cookie' ? mockCookieHeader : null) }),
}));
jest.mock('@/lib/supabase/server', () => ({
  createClient: async () => ({
    rpc: (...a: unknown[]) => mockRpc(...a),
    auth: { getUser: async () => ({ data: { user: { id: 'u', email: 'consent-4238@example.test' } } }) },
  }),
}));
jest.mock('next/cache', () => ({ revalidatePath: jest.fn() }));
jest.mock('@/components/sentry/ReplayOff', () => ({ ReplayOff: () => null }));
jest.mock('next/navigation', () => ({
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  notFound: () => {
    throw new Error('notFound');
  },
}));

import ConsentPage from '@/app/dashboard/account/ai-apps/connect/[requestId]/page';
import AiAppsPage from '@/app/dashboard/account/ai-apps/page';
import { approveAiApp } from '@/lib/mcp/account/actions';
import { AI_APPS, CONSENT, CONSENT_V4, M_C, PROVIDER_LABELS } from '@/lib/mcp/account/messages';
import { checkConnectionAccess, viewRequest } from '@/lib/mcp/account/rpc';
import { BIND_COOKIE, CONNECTION_ID, CONNECTION_ID_2, NONCE, REQUEST_ID, connectionRow, decisionOk, refused, setMcpEnv, viewOk } from './fixtures';

const CLAUDE = PROVIDER_LABELS.anthropic;
const TEAM = CONSENT_V4.team;
/** Anything that names team access to someone. */
const TEAM_WORDS = /\bteam\b|brokerage|submitted/i;

/** Today's 13 keys (20261220150000), at version 4. */
const VIEW13 = (over: Record<string, unknown> = {}) =>
  viewOk({ notice_version: 4, age_seconds: 40, message_scope: 'deal', message_text_days: null, message_email_days: null, ...over });
/** The 14 keys of 20261220200000. */
const VIEW14 = (team: boolean, over: Record<string, unknown> = {}) => VIEW13({ team, ...over });

let restoreEnv: () => void;
beforeEach(() => {
  restoreEnv = setMcpEnv();
  mockRpc.mockReset();
  mockCookieHeader = BIND_COOKIE;
  for (const m of ['warn', 'error', 'log', 'info'] as const) jest.spyOn(console, m).mockImplementation(() => {});
});
afterEach(() => {
  restoreEnv();
  jest.restoreAllMocks();
});

const answers = (map: Record<string, unknown>) =>
  mockRpc.mockImplementation(async (fn: string) =>
    fn in map ? { data: map[fn], error: null } : { data: null, error: { name: 'PostgrestError', code: 'PGRST202', message: 'not found' } }
  );

async function consent(view: unknown) {
  answers({ mcp_authorize_view: view });
  const r = render(await ConsentPage({ params: Promise.resolve({ requestId: REQUEST_ID }) }));
  return { ...r, text: r.container.textContent ?? '' };
}

describe('the approval page', () => {
  const PERSONAL_READ = [CONSENT_V4.scope, CONSENT_V4.agreement(CLAUDE), CONSENT_V4.readLog];
  const PERSONAL_WRITE = [CONSENT_V4.write.scope, CONSENT_V4.write.changes, CONSENT_V4.agreement(CLAUDE), CONSENT_V4.readLog];

  it('both, read-only: one lead naming both, the personal part, the team part, both agreements', async () => {
    const { text } = await consent(VIEW14(true, { scope: 'mcp:read' }));
    expect(text).toContain("Claude (Anthropic) wants to read your Keepr data and your brokerage's submitted deals.");
    for (const line of [...PERSONAL_READ, TEAM.both.scope, TEAM.agreement(CLAUDE)]) expect(text).toContain(line);
    expect(text).not.toContain(CONSENT_V4.write.scope);
    expect(screen.getByRole('button', { name: CONSENT.allow })).toBeInTheDocument();
    expect(screen.queryAllByRole('checkbox')).toEqual([]);
  });

  it('both, with todo changes: the lead says use, and the write wording stays', async () => {
    const { text } = await consent(VIEW14(true, { scope: 'mcp:todos' }));
    expect(text).toContain("Claude (Anthropic) wants to use your Keepr data and read your brokerage's submitted deals.");
    for (const line of [...PERSONAL_WRITE, TEAM.both.scope, TEAM.agreement(CLAUDE)]) expect(text).toContain(line);
  });

  it('both: nothing on the page denies the personal access it grants', async () => {
    const { text } = await consent(VIEW14(true));
    expect(text).not.toContain(TEAM.scope);
    expect(text).not.toContain('personal Keepr data');
  });

  it('team only: the approved team wording and no personal line, the same page as the answer without the team key', async () => {
    const now = await consent(VIEW14(true, { scope: 'mcp:team' }));
    for (const line of [TEAM.lead(CLAUDE), TEAM.scope, TEAM.agreement(CLAUDE)]) expect(now.text).toContain(line);
    for (const line of [...PERSONAL_READ, ...PERSONAL_WRITE, TEAM.both.scope]) expect(now.text).not.toContain(line);
    const html = now.container.innerHTML;
    now.unmount();
    expect((await consent(VIEW13({ scope: 'mcp:team' }))).container.innerHTML).toBe(html);
  });

  it.each(['mcp:read', 'mcp:todos'])('personal only (%s, team false): the same page as the answer without the team key, nothing about teams', async (scope) => {
    const now = await consent(VIEW14(false, { scope }));
    expect(now.text).toContain(scope === 'mcp:todos' ? CONSENT_V4.write.lead(CLAUDE) : CONSENT_V4.lead(CLAUDE));
    expect(now.text).not.toMatch(TEAM_WORDS);
    const html = now.container.innerHTML;
    now.unmount();
    expect((await consent(VIEW13({ scope }))).container.innerHTML).toBe(html);
  });

  it.each([1, 2, 3])('both on version %p (no team wording): "needs an update", no buttons', async (notice_version) => {
    await consent(VIEW14(true, { notice_version }));
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.noticeVersion);
    expect(screen.queryAllByRole('button')).toEqual([]);
  });

  it('the view refuses not_entitled: its own text, which names no team access, and not "try again"', async () => {
    const { text } = await consent(refused('not_entitled'));
    expect(screen.getByRole('alert')).toHaveTextContent('This app asked for access your account does not have.');
    expect(text).not.toMatch(TEAM_WORDS);
    expect(text).not.toContain(M_C.failed);
    expect(screen.queryAllByRole('button')).toEqual([]);
  });

  it('the view refuses busy: "try again in a minute", as before', async () => {
    await consent(refused('busy'));
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.failed);
  });

  it.each([
    ['team not a boolean', VIEW14(true, { team: 'true' })],
    ['team null', VIEW14(true, { team: null })],
    ["'mcp:team' with team false", VIEW14(false, { scope: 'mcp:team' })],
    ['an unknown key beside team', VIEW14(true, { extra: 1 })],
    ['team without the age', (({ age_seconds: _a, ...v }) => v)(VIEW14(true) as Record<string, unknown>)],
    ['team without the consent keys', { ...viewOk({ notice_version: 4, age_seconds: 40 }), team: true }],
  ])('a malformed answer is refused: %s', async (_l, view) => {
    answers({ mcp_authorize_view: view });
    expect((await viewRequest(REQUEST_ID, '\\x00')).kind).toBe('transport');
    await consent(view);
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.failed);
    expect(screen.queryAllByRole('button')).toEqual([]);
  });
});

describe('the note that an earlier connection is replaced', () => {
  const NOTE = 'You already connected Claude (Anthropic). Allowing this replaces that connection.';
  const PAGES: Array<[string, (_replaces: boolean) => unknown]> = [
    ['personal', (replaces_existing) => VIEW14(false, { replaces_existing })],
    ['both', (replaces_existing) => VIEW14(true, { replaces_existing })],
    ['team only', (replaces_existing) => VIEW14(true, { scope: 'mcp:team', replaces_existing })],
  ];

  it.each(PAGES)('%s page, the app is already connected: the note, before the buttons', async (_l, view) => {
    await consent(view(true));
    const note = screen.getByRole('note');
    expect(note).toHaveTextContent(NOTE);
    expect(note.compareDocumentPosition(screen.getByRole('button', { name: CONSENT.allow })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it.each(PAGES)('%s page, the app is not connected yet: no note', async (_l, view) => {
    const { text } = await consent(view(false));
    expect(screen.getByRole('button', { name: CONSENT.allow })).toBeInTheDocument();
    expect(screen.queryByRole('note')).toBeNull();
    expect(text).not.toContain('replaces that connection');
  });
});

describe('the warning about a request the person did not start', () => {
  it.each([
    ['personal', VIEW14(false)],
    ['both', VIEW14(true)],
    ['team only', VIEW14(true, { scope: 'mcp:team' })],
  ])('%s page: the line, before the buttons', async (_l, view) => {
    await consent(view);
    const line = screen.getByText('Only continue if you just started connecting Keepr from Claude (Anthropic). Otherwise choose Deny.');
    expect(line.compareDocumentPosition(screen.getByRole('button', { name: CONSENT.allow })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe('Allow refused as not_entitled: the text follows what the page showed', () => {
  async function allowOn(view: unknown, approve: unknown) {
    answers({ mcp_authorize_view: view, mcp_authorize_approve: approve });
    const r = render(await ConsentPage({ params: Promise.resolve({ requestId: REQUEST_ID }) }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: CONSENT.allow }));
    });
    return r;
  }

  it.each([
    ['personal, from the answer without the team key', VIEW13(), 'Connecting an AI app needs Keepr Cloud on your account.'],
    ['personal', VIEW14(false), 'Connecting an AI app needs Keepr Cloud on your account.'],
    ['both', VIEW14(true), 'This app asked for access your account does not have.'],
    ['team only', VIEW14(true, { scope: 'mcp:team' }), 'Team tools are not available for your account.'],
  ])('%s', async (_l, view, text) => {
    await allowOn(view, refused('not_entitled'));
    expect(screen.getByRole('alert')).toHaveTextContent(text);
    // what was shown never reaches the database: the approve call has its four parameters, as before
    const call = mockRpc.mock.calls.find(([fn]) => fn === 'mcp_authorize_approve')!;
    expect(Object.keys(call[1] as object).sort()).toEqual(['p_browser_binding_sha256', 'p_code_digest', 'p_nonce', 'p_request_id']);
  });

  it('both, one part lost (request_invalid): connect again', async () => {
    await allowOn(VIEW14(true), refused('request_invalid'));
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.requestInvalid);
  });

  it('busy: "try again in a minute", as before', async () => {
    await allowOn(VIEW14(true), refused('busy'));
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.failed);
  });

  it('any other third argument, or a fourth, is a bad argument with no database call', async () => {
    answers({ mcp_authorize_approve: decisionOk() });
    for (const args of [[REQUEST_ID, NONCE, 'personal'], [REQUEST_ID, NONCE, 'x'], [REQUEST_ID, NONCE, undefined], [REQUEST_ID, NONCE, 'both', 1]]) {
      expect(await approveAiApp(...args)).toEqual({ kind: 'refused', message: M_C.failed });
    }
    expect(mockRpc).not.toHaveBeenCalled();
    expect(await approveAiApp(REQUEST_ID, NONCE, 'both')).toMatchObject({ kind: 'redirect' });
  });
});

describe('the AI apps page', () => {
  const ACCESS5 = (over: Record<string, unknown> = {}) => ({ id: CONNECTION_ID, messages: true, message_scope_max: 'deal', text_days: null, email_days: null, ...over });
  const ACCESS6 = (team: boolean, over: Record<string, unknown> = {}) => ACCESS5({ team, ...over });
  const ACCESS8 = (templates_reconnect: unknown, team_reconnect: unknown, over: Record<string, unknown> = {}) =>
    ACCESS6(false, { templates_reconnect, team_reconnect, ...over });
  const TEMPLATES_HINT = 'To use checklist templates, connect this app again.';
  const TEAM_HINT = 'To add team tools, connect this app again.';
  const TEAM_LINE = 'Allowed: read deals submitted to your brokerage.';

  async function apps(connections: unknown[], access: unknown[]) {
    answers({
      mcp_list_my_connections: { ok: true, connections },
      mcp_list_my_connection_access: { ok: true, connections: access },
      mcp_list_my_message_reads: { ok: true, reads: [], next_cursor: null },
    });
    const { container } = render(await AiAppsPage({ searchParams: Promise.resolve({}) }));
    const row = (i: number) => {
      const el = within(screen.getAllByTestId('ai-app-row')[i]);
      const t = (id: string) => el.queryByTestId(id)?.textContent ?? null;
      return { allowed: t('ai-app-allowed'), team: t('ai-app-allowed-team'), hint: t('ai-app-hint') };
    };
    return { row, text: container.textContent ?? '' };
  }

  it.each([
    ['personal', 'mcp:read', ACCESS6(false), { allowed: AI_APPS.allowedReadMessages, team: null, hint: null }],
    ['personal, no messages', 'mcp:read', ACCESS6(false, { messages: false }), { allowed: AI_APPS.allowedRead, team: null, hint: AI_APPS.noMessages }],
    ['both', 'mcp:read', ACCESS6(true), { allowed: AI_APPS.allowedReadMessages, team: TEAM_LINE, hint: null }],
    ['both, with todo changes', 'mcp:todos', ACCESS6(true), { allowed: AI_APPS.allowedTodosMessages, team: TEAM_LINE, hint: null }],
    ['team only (messages true says nothing there)', 'mcp:team', ACCESS6(true), { allowed: null, team: TEAM_LINE, hint: null }],
    ['team only, approved before the team wording', 'mcp:team', ACCESS6(false, { messages: false }), { allowed: null, team: null, hint: null }],
    ['personal, answer without the team key', 'mcp:todos', ACCESS5(), { allowed: AI_APPS.allowedTodosMessages, team: null, hint: null }],
    ['personal, no messages, answer without the team key', 'mcp:read', ACCESS5({ messages: false }), { allowed: AI_APPS.allowedRead, team: null, hint: AI_APPS.noMessages }],
    ['team only, answer without the team key', 'mcp:team', ACCESS5(), { allowed: null, team: TEAM_LINE, hint: null }],
  ])('%s', async (_l, scope, access, want) => {
    expect((await apps([connectionRow({ scope })], [access])).row(0)).toEqual(want);
  });

  describe('the reconnect hints', () => {
    const shown = () => ['ai-app-templates-hint', 'ai-app-team-hint'].map((id) => screen.queryAllByTestId(id).map((e) => e.textContent));

    it.each([
      ['templates only', ACCESS8(true, false), [TEMPLATES_HINT], []],
      ['team only', ACCESS8(false, true), [], [TEAM_HINT]],
      ['both', ACCESS8(true, true), [TEMPLATES_HINT], [TEAM_HINT]],
      ['neither', ACCESS8(false, false), [], []],
      ['keys absent (6 keys)', ACCESS6(false), [], []],
      ['keys absent (5 keys)', ACCESS5(), [], []],
      ['keys absent (2 keys)', { id: CONNECTION_ID, messages: true }, [], []],
    ])('%s', async (_l, access, templates, team) => {
      expect(checkConnectionAccess({ ok: true, connections: [access] }).kind).toBe('ok');
      const { row, text } = await apps([connectionRow({ scope: 'mcp:todos' })], [access]);
      expect(shown()).toEqual([templates, team]);
      expect(row(0)).toEqual({ allowed: AI_APPS.allowedTodosMessages, team: null, hint: null });
      if (team.length === 0) expect(text).not.toMatch(TEAM_WORDS);
    });

    it('each hint is on its own connection', async () => {
      await apps(
        [connectionRow({ scope: 'mcp:todos' }), connectionRow({ id: CONNECTION_ID_2, scope: 'mcp:read' })],
        [ACCESS8(true, false), ACCESS8(false, true, { id: CONNECTION_ID_2 })]
      );
      const [a, b] = screen.getAllByTestId('ai-app-row');
      expect(a).toHaveTextContent(TEMPLATES_HINT);
      expect(a).not.toHaveTextContent(TEAM_HINT);
      expect(b).toHaveTextContent(TEAM_HINT);
      expect(b).not.toHaveTextContent(TEMPLATES_HINT);
    });

    it('a connection with both kinds of access keeps its team line beside a templates hint', async () => {
      const { row } = await apps([connectionRow({ scope: 'mcp:todos' })], [ACCESS8(true, false, { team: true })]);
      expect(row(0).team).toBe(TEAM_LINE);
      expect(shown()).toEqual([[TEMPLATES_HINT], []]);
    });
  });

  it('two connections: only the one with team access says so', async () => {
    const { row } = await apps(
      [connectionRow({ scope: 'mcp:read' }), connectionRow({ id: CONNECTION_ID_2, scope: 'mcp:read' })],
      [ACCESS6(true), ACCESS6(false, { id: CONNECTION_ID_2 })]
    );
    expect([row(0).team, row(1).team]).toEqual([TEAM_LINE, null]);
  });

  it.each([
    ['answer with the team key', ACCESS6(false)],
    ['answer without it', ACCESS5()],
  ])('a person whose connections have no team access reads nothing about teams (%s)', async (_l, access) => {
    expect((await apps([connectionRow({ scope: 'mcp:todos' })], [access])).text).not.toMatch(TEAM_WORDS);
  });

  it.each([
    ['team not a boolean', ACCESS6(true, { team: 'true' })],
    ['team null', ACCESS6(true, { team: null })],
    ['team without the three ceiling keys', { id: CONNECTION_ID, messages: true, team: true }],
    ['an unknown key beside team', ACCESS6(true, { x: 1 })],
    ['7 keys: templates_reconnect alone', ACCESS6(false, { templates_reconnect: true })],
    ['7 keys: team_reconnect alone', ACCESS6(false, { team_reconnect: true })],
    ['7 keys: both reconnect keys without team', (({ team: _t, ...r }) => r)(ACCESS8(true, true) as Record<string, unknown>)],
    ['9 keys', ACCESS8(true, true, { x: 1 })],
    ['templates_reconnect not a boolean', ACCESS8('true', false)],
    ['team_reconnect null', ACCESS8(false, null)],
  ])('a malformed access row is unknown, the row says nothing about what the app can read: %s', async (_l, access) => {
    expect(checkConnectionAccess({ ok: true, connections: [access] })).toEqual({ kind: 'unknown', reason: 'transport' });
    expect((await apps([connectionRow({ scope: 'mcp:read' })], [access])).row(0)).toEqual({ allowed: null, team: null, hint: null });
    expect(screen.queryByTestId('ai-app-templates-hint')).toBeNull();
    expect(screen.queryByTestId('ai-app-team-hint')).toBeNull();
  });

  it.each(['mcp:read', 'mcp:todos', 'mcp:team'])('no access answer (%s): no "Allowed" line, no hint; the row and Disconnect stay', async (scope) => {
    answers({
      mcp_list_my_connections: { ok: true, connections: [connectionRow({ scope })] },
      mcp_list_my_message_reads: { ok: true, reads: [], next_cursor: null },
    });
    const { container } = render(await AiAppsPage({ searchParams: Promise.resolve({}) }));
    const row = within(screen.getByTestId('ai-app-row'));
    expect(row.getByRole('button', { name: AI_APPS.disconnect })).toBeInTheDocument();
    expect(container.textContent).not.toContain('Allowed:');
    for (const hint of [AI_APPS.noMessages, TEMPLATES_HINT, TEAM_HINT]) expect(container.textContent).not.toContain(hint);
  });

  it('an answer that leaves one connection out: only that row says nothing about what the app can read', async () => {
    const { row } = await apps(
      [connectionRow({ scope: 'mcp:read' }), connectionRow({ id: CONNECTION_ID_2, scope: 'mcp:read' })],
      [ACCESS8(false, false, { team: true })]
    );
    expect(row(0)).toEqual({ allowed: AI_APPS.allowedReadMessages, team: TEAM_LINE, hint: null });
    expect(row(1)).toEqual({ allowed: null, team: null, hint: null });
  });
});
