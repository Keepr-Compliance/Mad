/**
 * BACKLOG-4238 — the consent page: the MCP gate, checks before the database,
 * exactly one view call per render, the strict view envelope, the text shown
 * and in what order, and the account it names.
 */

import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';

const mockRpc = jest.fn();
const mockGetUser = jest.fn();
let mockCookieHeader: string | null = null;

jest.mock('next/headers', () => ({
  headers: async () => ({ get: (name: string) => (name.toLowerCase() === 'cookie' ? mockCookieHeader : null) }),
}));
jest.mock('@/lib/supabase/server', () => ({
  createClient: async () => ({ rpc: (...a: unknown[]) => mockRpc(...a), auth: { getUser: () => mockGetUser() } }),
}));
jest.mock('@/lib/mcp/account/actions', () => ({ approveAiApp: jest.fn(), denyAiApp: jest.fn() }));
class Redirect extends Error {
  constructor(public readonly to: string) {
    super('NEXT_REDIRECT');
  }
}
class NotFound extends Error {}
jest.mock('@/components/sentry/ReplayOff', () => ({
  // BACKLOG-4259: marks where the page mounts the replay stop (tested in replay-routes-4259.test.tsx)
  ReplayOff: () => require('react').createElement('span', { 'data-testid': 'replay-off' }),
}));
jest.mock('next/navigation', () => ({
  redirect: (to: string) => {
    throw new Redirect(to);
  },
  notFound: () => {
    throw new NotFound();
  },
}));

import * as PageModule from '@/app/dashboard/account/ai-apps/connect/[requestId]/page';
import { CONSENT, CONSENT_V2, CONSENT_V3, CONSENT_V4, M_C, NOTICE_TEXT, PROVIDER_LABELS } from '@/lib/mcp/account/messages';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';
import { bindingDigest } from '@/lib/mcp/oauth/crypto';
import { BIND_COOKIE, BINDING, EMAIL, NONCE, REQUEST_ID, clearMcpEnv, refused, setMcpEnv, viewOk } from './fixtures';
import { captureConsole } from '../oauth/fixtures';

const Page = PageModule.default;

let restoreEnv: () => void;
beforeEach(() => {
  restoreEnv = setMcpEnv();
  mockRpc.mockReset();
  mockGetUser.mockReset();
  mockGetUser.mockResolvedValue({ data: { user: { id: 'u', email: EMAIL } } });
  mockCookieHeader = BIND_COOKIE;
  jest.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => {
  restoreEnv();
  jest.restoreAllMocks();
});

async function renderPage(requestId: string = REQUEST_ID) {
  const el = await Page({ params: Promise.resolve({ requestId }) });
  return render(el);
}

const viewCalls = () => mockRpc.mock.calls.filter(([fn]) => fn === 'mcp_authorize_view');
const buttons = () => screen.queryAllByRole('button');

describe('MCP off', () => {
  it('is notFound before any header read or database call', async () => {
    clearMcpEnv();
    await expect(Page({ params: Promise.resolve({ requestId: REQUEST_ID }) })).rejects.toBeInstanceOf(NotFound);
    expect(mockRpc).not.toHaveBeenCalled();
    expect(mockGetUser).not.toHaveBeenCalled();
  });
});

describe('checks before the database', () => {
  it.each(['A'.repeat(21), 'A'.repeat(23), `${'A'.repeat(21)}=`])('a malformed request id %s → in-page message, no rpc', async (id) => {
    await renderPage(id);
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.badId);
    expect(mockRpc).not.toHaveBeenCalled();
    expect(buttons()).toEqual([]);
  });

  it('a support-session cookie → support-session message, no rpc', async () => {
    mockCookieHeader = `impersonation_session=x; ${BIND_COOKIE}`;
    await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.supportSession);
    expect(mockRpc).not.toHaveBeenCalled();
  });

  it('signed out → /login', async () => {
    mockGetUser.mockResolvedValue({ data: { user: null } });
    await expect(Page({ params: Promise.resolve({ requestId: REQUEST_ID }) })).rejects.toMatchObject({ to: '/login' });
    expect(mockRpc).not.toHaveBeenCalled();
  });

  it('pepper missing → not-available message, no rpc', async () => {
    delete process.env.MCP_TOKEN_PEPPER;
    await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.misconfigured);
    expect(mockRpc).not.toHaveBeenCalled();
  });

  it.each([
    ['no binding cookie', 'a=1'],
    ['two binding cookies', `${BIND_COOKIE}; ${BIND_COOKIE}`],
    ['two different binding cookies', `${BIND_COOKIE}; __Host-kpr_mcp_bind=kpr_bd_${'Z'.repeat(43)}`],
    ['a malformed binding cookie', '__Host-kpr_mcp_bind=kpr_bd_x'],
  ])('%s → different-browser message, no rpc', async (_label, header) => {
    mockCookieHeader = header;
    await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.noBinding);
    expect(mockRpc).not.toHaveBeenCalled();
  });
});

describe('the view call', () => {
  it('one render makes exactly one view call, with the request id and the SHA-256 of the binding value', async () => {
    mockRpc.mockResolvedValue({ data: viewOk(), error: null });
    await renderPage();
    expect(viewCalls()).toEqual([
      ['mcp_authorize_view', { p_request_id: REQUEST_ID, p_browser_binding_sha256: bindingDigest(BINDING) }],
    ]);
    expect(mockRpc).toHaveBeenCalledTimes(1);
  });

  it('the module exports no generateMetadata', () => {
    expect(Object.keys(PageModule)).not.toContain('generateMetadata');
  });
});

describe('the consent text', () => {
  beforeEach(() => mockRpc.mockResolvedValue({ data: viewOk(), error: null }));

  it('shows every line and two enabled-after-mount buttons', async () => {
    const { container } = await renderPage();
    const text = container.textContent ?? '';
    for (const line of [
      CONSENT.lead('Claude (Anthropic)'),
      `${CONSENT.nameLabel}“Claude”${CONSENT.nameHost('claude.ai')}`,
      CONSENT.onlyIf('Claude (Anthropic)'),
      CONSENT.scope,
      CONSENT.agreement('Claude (Anthropic)'),
      CONSENT.disconnect,
      CONSENT.whatDisconnects,
    ]) {
      expect(text).toContain(line);
    }
    expect(screen.getByRole('button', { name: CONSENT.allow })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: CONSENT.deny })).toBeInTheDocument();
  });

  it('states what the app reads, where it goes and what disconnects it, as approved (BACKLOG-4245)', async () => {
    const { container } = await renderPage();
    const text = container.textContent ?? '';
    expect(text).toContain(
      'It can read the deals you saved to Keepr Cloud: details, prices, commission, checklists (including private ones) and todos. ' +
        'It can also read the people on each deal, with their names, companies, email addresses, phone numbers and notes. ' +
        'It cannot read your emails, texts, files or contact list. ' +
        'It cannot change, send or delete anything.',
    );
    expect(text).toContain(
      "What it reads, including other people's contact details, is sent to Claude (Anthropic). " +
        'What Claude (Anthropic) does with it is covered by your agreement with Claude (Anthropic).',
    );
    expect(text).toContain(
      'Turning Keepr Cloud off deletes your online copy and disconnects every AI app. ' +
        'Signing out does not disconnect them, including "Sign out all devices".',
    );
    expect(text).toContain("other people's contact details");
    expect(text).toContain('including private ones');
    expect(text).not.toContain('texts and emails waiting');
    expect(text).not.toContain('{provider}');
  });

  it('names the signed-in account directly above the buttons', async () => {
    const { container } = await renderPage();
    const line = screen.getByText(CONSENT.signedInAs(EMAIL));
    expect(line).toBeInTheDocument();
    const allow = screen.getByRole('button', { name: CONSENT.allow });
    expect(line.compareDocumentPosition(allow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const paragraphs = Array.from(container.querySelectorAll('p')).map((p) => p.textContent);
    expect(paragraphs[paragraphs.length - 1]).toBe(CONSENT.signedInAs(EMAIL));
  });

  it('shows the email of the account getUser returned, as text', async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: 'u', email: '<b>other-4238</b>@example.test' } } });
    const { container } = await renderPage();
    expect(screen.getByText(CONSENT.signedInAs('<b>other-4238</b>@example.test'))).toBeInTheDocument();
    expect(container.querySelector('b')).toBeNull();
    expect(container.textContent).not.toContain(EMAIL);
  });

  it('a user with no email → fixed message, no buttons', async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: 'u', email: undefined } } });
    await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.failed);
    expect(buttons()).toEqual([]);
  });

  it('the app name is literal text inside <bdi>, after the provider, with the return host after it on the same line', async () => {
    const name = '‮ppa <script>x</script>';
    mockRpc.mockResolvedValue({ data: viewOk({ client_name: name }), error: null });
    const { container } = await renderPage();
    const bdi = container.querySelector('bdi');
    expect(bdi).not.toBeNull();
    expect(bdi!.textContent).toBe(name);
    expect(container.querySelector('script')).toBeNull();
    const text = container.textContent ?? '';
    const lead = text.indexOf(CONSENT.lead('Claude (Anthropic)'));
    const host = text.indexOf(CONSENT.nameHost('claude.ai'));
    const at = text.indexOf(name);
    expect(lead).toBeGreaterThanOrEqual(0);
    expect(at).toBeGreaterThan(lead);
    expect(host).toBeGreaterThan(at);
    const line = screen.getByTestId('consent-name-host');
    expect(line).toContainElement(bdi as HTMLElement);
    expect(line.textContent).toBe(`${CONSENT.nameLabel}“${name}”${CONSENT.nameHost('claude.ai')}`);
  });

  it('replaces_existing true → the replacement sentence, before the buttons', async () => {
    mockRpc.mockResolvedValue({ data: viewOk({ replaces_existing: true }), error: null });
    const { container } = await renderPage();
    const note = screen.getByRole('note');
    expect(note).toHaveTextContent(CONSENT.replaces('Claude (Anthropic)'));
    const allow = screen.getByRole('button', { name: CONSENT.allow });
    expect(note.compareDocumentPosition(allow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(container.textContent).toContain('You already connected Claude (Anthropic). Allowing this replaces that connection.');
  });

  it('mounts the replay stop once', async () => {
    await renderPage();
    expect(screen.getAllByTestId('replay-off')).toHaveLength(1);
  });

  it('replaces_existing false → no replacement sentence', async () => {
    const { container } = await renderPage();
    expect(screen.queryByRole('note')).toBeNull();
    expect(container.textContent).not.toContain(CONSENT.replaces('Claude (Anthropic)'));
  });

  it('openai is labelled ChatGPT (OpenAI)', async () => {
    mockRpc.mockResolvedValue({ data: viewOk({ provider: 'openai', redirect_host: 'chatgpt.com' }), error: null });
    const { container } = await renderPage();
    expect(container.textContent).toContain(CONSENT.lead('ChatGPT (OpenAI)'));
  });
});

describe('view refusals and malformed answers', () => {
  it.each([
    ['request_invalid', M_C.requestInvalid],
    ['impersonating', M_C.supportSession],
    ['disabled', M_C.disabled],
    ['org_off', 'Your brokerage has turned off AI app connections, so you cannot connect an AI app right now.'], // BACKLOG-4297
    ['account_suspended', 'Your Keepr account is suspended, so you cannot connect an AI app right now. Contact Keepr support.'], // BACKLOG-4259
  ])('%s → fixed message, no buttons, no database text', async (code, message) => {
    mockRpc.mockResolvedValue({ data: refused(code), error: null });
    const { container } = await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(message);
    expect(container.textContent).not.toContain(code);
    expect(buttons()).toEqual([]);
  });

  it('not_signed_in → /login', async () => {
    mockRpc.mockResolvedValue({ data: refused('not_signed_in'), error: null });
    await expect(Page({ params: Promise.resolve({ requestId: REQUEST_ID }) })).rejects.toMatchObject({ to: '/login' });
  });

  // 3 has a text since BACKLOG-4284 PR-5, 4 since BACKLOG-4276 PR-3; 5 is the next version without one
  it.each([0, 5, 99])('notice_version %p (no text for that version) → update message, no buttons', async (n) => {
    mockRpc.mockResolvedValue({ data: viewOk({ notice_version: n }), error: null });
    await renderPage();
    expect(screen.getAllByTestId('replay-off')).toHaveLength(1);
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.noticeVersion);
    expect(buttons()).toEqual([]);
  });

  it.each([
    ['an unknown provider', viewOk({ provider: 'acme-ai' })],
    ['an extra key', { ...viewOk(), extra: 'x' }],
    ['a missing key', (() => { const v: Record<string, unknown> = viewOk(); delete v.scope; return v; })()],
    ['another request id', viewOk({ request_id: 'B'.repeat(22) })],
    ['a wider scope', viewOk({ scope: 'mcp:read mcp:write' })],
    ['a short nonce', viewOk({ nonce: 'N'.repeat(42) })],
    ['replaces_existing missing', (() => { const v: Record<string, unknown> = viewOk(); delete v.replaces_existing; return v; })()],
    ['replaces_existing as a string', viewOk({ replaces_existing: 'true' })],
    ['an empty app name', viewOk({ client_name: '' })],
    ['an app name of 101 characters', viewOk({ client_name: 'x'.repeat(101) })],
    ['ok as a string', viewOk({ ok: 'true' })],
    ['an unknown refusal code', refused('other')],
    ['null', null],
  ])('%s → fixed message, no buttons, nothing raw shown', async (_label, data) => {
    mockRpc.mockResolvedValue({ data, error: null });
    const { container } = await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.failed);
    expect(buttons()).toEqual([]);
    expect(container.textContent).not.toContain('acme-ai');
  });

  it('a transport error → fixed message', async () => {
    mockRpc.mockResolvedValue({ data: null, error: { name: 'PostgrestError', message: 'raw database text' } });
    const { container } = await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.failed);
    expect(container.textContent).not.toContain('raw database text');
  });
});

describe('log lines', () => {
  it('a transport failure logs view_transport with the error code only', async () => {
    const logs = captureConsole();
    try {
      mockRpc.mockResolvedValue({ data: null, error: { name: 'PostgrestError', code: '57014', message: 'raw database text 4238' } });
      await renderPage();
      const lines = logs.lines();
      expect(lines).toHaveLength(1);
      expect(lines[0]).toContain('"route":"consent"');
      expect(lines[0]).toContain('"outcome":"view_transport"');
      expect(lines[0]).toContain('"error":"57014"');
      for (const needle of ['raw database text', REQUEST_ID, BINDING, EMAIL]) expect(lines[0]).not.toContain(needle);
    } finally {
      logs.restore();
    }
  });

  it('a refusal logs view_<code> and nothing else', async () => {
    const logs = captureConsole();
    try {
      mockRpc.mockResolvedValue({ data: refused('request_invalid'), error: null });
      await renderPage();
      const lines = logs.lines();
      expect(lines).toHaveLength(1);
      expect(lines[0]).toContain('"outcome":"view_request_invalid"');
      expect(lines[0]).not.toContain(REQUEST_ID);
    } finally {
      logs.restore();
    }
  });
});

describe('the nonce reaches the form unchanged', () => {
  it('the form receives the nonce of this render', async () => {
    mockRpc.mockResolvedValue({ data: viewOk(), error: null });
    const el = await Page({ params: Promise.resolve({ requestId: REQUEST_ID }) });
    expect(JSON.stringify(el)).toContain(NONCE);
  });
});

describe('BACKLOG-4263 PR-5: the wording follows the scope the database would grant', () => {
  it('a read grant (scope mcp:read) shows the read-only wording and nothing about changes', async () => {
    mockRpc.mockResolvedValue({ data: viewOk({ scope: 'mcp:read' }), error: null });
    const { container } = await renderPage();
    const text = container.textContent ?? '';
    expect(text).toContain(CONSENT.lead('Claude (Anthropic)'));
    expect(text).toContain(CONSENT.scope);
    expect(text).not.toContain(CONSENT.write.scope);
    expect(text).not.toContain(CONSENT.write.changes);
    expect(text).not.toMatch(/tick, add, edit and remove/);
  });

  it('a write grant (scope mcp:todos) shows the wording the founder accepted (Q4, change a), and not the read-only line', async () => {
    mockRpc.mockResolvedValue({ data: viewOk({ scope: 'mcp:todos' }), error: null });
    const { container } = await renderPage();
    const text = container.textContent ?? '';
    expect(text).toContain('Claude (Anthropic) wants to use your Keepr data.');
    expect(text).toContain(
      'It can read the deals you saved to Keepr Cloud: details, prices, commission, checklists (including private ones) and todos, ' +
        'and the people on each deal with their names, companies, email addresses, phone numbers and notes. ' +
        'It can tick, add, edit and remove your todos and set their notes and due dates. ' +
        'It cannot read, send or delete your emails or texts, cannot read your files or contact list, and cannot change anything else.',
    );
    expect(text).toContain('Every change shows which app made it. You can see every change in Keepr and restore removed todos for 30 days.');
    expect(text).not.toContain(CONSENT.scope);
    expect(text).not.toContain(CONSENT.lead('Claude (Anthropic)'));
    expect(screen.getByRole('button', { name: CONSENT.allow })).toBeInTheDocument();
  });

  it.each([['mcp:write'], ['mcp:read mcp:todos'], ['MCP:TODOS']])('any other scope %p is "could not complete", with no buttons', async (scope) => {
    mockRpc.mockResolvedValue({ data: viewOk({ scope }), error: null });
    await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.failed);
    expect(buttons()).toHaveLength(0);
  });
});

describe('BACKLOG-4263 PR-10.5: the request age line', () => {
  // sha256 of container.innerHTML for viewOk() (the 9-key answer), recorded against the page at
  // 692793496, before the age line existed. The 9-key answer must keep rendering exactly that markup.
  const OLD_SHAPE_MARKUP_SHA256 = '67d15e23dd9af57456f47a54c65f1d3a4335f3ab6327833c74b6145807342663';
  const sha256 = (s: string) => (require('node:crypto') as typeof import('node:crypto')).createHash('sha256').update(s).digest('hex');
  const AGE_PREFIX = 'This request was started';

  it('the 9-key answer renders the markup the page rendered before the age line existed', async () => {
    mockRpc.mockResolvedValue({ data: viewOk(), error: null });
    const { container } = await renderPage();
    expect(sha256(container.innerHTML)).toBe(OLD_SHAPE_MARKUP_SHA256);
    expect(container.textContent).not.toContain(AGE_PREFIX);
  });

  it('the 9-key answer with a write grant shows no age line either', async () => {
    mockRpc.mockResolvedValue({ data: viewOk({ scope: 'mcp:todos' }), error: null });
    const { container } = await renderPage();
    expect(screen.getByRole('button', { name: CONSENT.allow })).toBeInTheDocument();
    expect(container.textContent).not.toContain(AGE_PREFIX);
  });

  it.each([
    [0, 'This request was started just now.'],
    [1, 'This request was started 1 second ago.'],
    [2, 'This request was started 2 seconds ago.'],
    [40, 'This request was started 40 seconds ago.'],
    [179, 'This request was started 179 seconds ago.'],
    [180, 'This request was started 180 seconds ago.'],
    [181, 'This request was started more than 3 minutes ago.'],
    [86400, 'This request was started more than 3 minutes ago.'],
  ])('age_seconds %p → %p', async (age, sentence) => {
    mockRpc.mockResolvedValue({ data: { ...viewOk(), age_seconds: age }, error: null });
    const { container } = await renderPage();
    const lines = Array.from(container.querySelectorAll('p')).filter((p) => (p.textContent ?? '').startsWith(AGE_PREFIX));
    expect(lines).toHaveLength(1);
    expect(lines[0].textContent).toBe(sentence);
    expect(CONSENT.startedAgo(age)).toBe(sentence);
  });

  it('the age line is a plain grey paragraph right after the "only continue" line, and the only change to the markup', async () => {
    mockRpc.mockResolvedValue({ data: { ...viewOk(), age_seconds: 40 }, error: null });
    const { container } = await renderPage();
    const line = screen.getByText('This request was started 40 seconds ago.');
    expect(line.tagName).toBe('P');
    expect(line.className).toBe('text-gray-600');
    expect(line.children).toHaveLength(0);
    expect(line.previousElementSibling?.textContent).toBe(CONSENT.onlyIf('Claude (Anthropic)'));
    const paragraphs = Array.from(container.querySelectorAll('p')).map((p) => p.textContent);
    expect(paragraphs[paragraphs.length - 1]).toBe(CONSENT.signedInAs(EMAIL));
    line.remove();
    expect(sha256(container.innerHTML)).toBe(OLD_SHAPE_MARKUP_SHA256);
  });

  it('the age comes from the database answer, never from the portal clock', async () => {
    jest.spyOn(Date, 'now').mockReturnValue(Date.parse('2030-01-01T00:00:00Z'));
    mockRpc.mockResolvedValue({ data: { ...viewOk(), age_seconds: 40 }, error: null });
    const { container } = await renderPage();
    expect(container.textContent).toContain('This request was started 40 seconds ago.');
  });

  it('the line is static server-rendered text: no timer is started', async () => {
    const setInterval = jest.spyOn(global, 'setInterval');
    mockRpc.mockResolvedValue({ data: { ...viewOk(), age_seconds: 40 }, error: null });
    await renderPage();
    expect(setInterval).not.toHaveBeenCalled();
  });

  it.each([
    ['a string', '40'],
    ['a fraction', 40.5],
    ['negative', -1],
    ['null', null],
    ['too large', 1e12],
    ['one over the limit', 86401],
    ['NaN', Number.NaN],
    ['a boolean', true],
  ])('age_seconds as %s → fixed message, no buttons, no age line', async (_label, age) => {
    mockRpc.mockResolvedValue({ data: { ...viewOk(), age_seconds: age }, error: null });
    const { container } = await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.failed);
    expect(buttons()).toEqual([]);
    expect(container.textContent).not.toContain(AGE_PREFIX);
  });

  it.each([
    ['the 9 keys plus another key', { ...viewOk(), extra: 'x' }],
    ['the 9 keys, age_seconds and another key', { ...viewOk(), age_seconds: 40, extra: 'x' }],
    ['age_seconds with an old key missing', (() => { const v: Record<string, unknown> = { ...viewOk(), age_seconds: 40 }; delete v.scope; return v; })()],
    ['age_seconds in place of an old key', (() => { const v: Record<string, unknown> = { ...viewOk(), age_seconds: 40 }; delete v.replaces_existing; return v; })()],
    ['started_at instead of age_seconds', { ...viewOk(), started_at: '2026-11-18T12:00:00+00:00' }],
  ])('%s → fixed message, no buttons', async (_label, data) => {
    mockRpc.mockResolvedValue({ data, error: null });
    await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.failed);
    expect(buttons()).toEqual([]);
  });
});

// ---------------------------------------------------------------------------------------------- BACKLOG-4263 P11
// The view answer at version 2 is transcribed from the T-N harness sample (fixtures/ai-approval-notice-2-4263.json).
describe('BACKLOG-4263 P11: approval page version 2', () => {
  const FX = require('../fixtures/ai-approval-notice-2-4263.json') as { view_v2: Record<string, unknown> };
  const v2 = (over: Record<string, unknown> = {}) => ({ ...FX.view_v2, nonce: NONCE, request_id: REQUEST_ID, ...over });
  const V1_READ_SCOPE = 'It cannot read your emails, texts, files or contact list.';
  const V1_WRITE_SCOPE = 'It cannot read, send or delete your emails or texts, cannot read your files or contact list, and cannot change anything else.';

  it('the transcribed view answer at version 2 is accepted and shows the version-2 sentences, with the buttons', async () => {
    mockRpc.mockResolvedValue({ data: v2(), error: null });
    const { container } = await renderPage();
    const text = container.textContent ?? '';
    expect(text).toContain(
      'It can read the deals you saved to Keepr Cloud: details, prices, commission, checklists (including private ones) and todos. ' +
        'It can also read the people on each deal, with their names, companies, email addresses, phone numbers and notes. ' +
        'It can also read the emails and texts attached to each deal, including emails Keepr matched by a contact only (marked Needs review) ' +
        'and texts you hid from exports. Each one is marked so the app can tell you. ' +
        'It sees the names, types and sizes of attached files, but cannot open them. ' +
        'It cannot read your other emails or texts, or your contact list. ' +
        'It cannot change, send or delete anything.',
    );
    expect(text).toContain(
      "What it reads, including other people's contact details, emails and texts, is sent to ChatGPT (OpenAI). " +
        'What ChatGPT (OpenAI) does with it is covered by your agreement with ChatGPT (OpenAI).',
    );
    expect(screen.getByTestId('consent-read-log')).toHaveTextContent(
      'Keepr keeps a list of every email and text the app reads. You can see it in My Account > AI apps.',
    );
    expect(text).not.toContain(V1_READ_SCOPE);
    expect(screen.getByRole('button', { name: CONSENT.allow })).toBeInTheDocument();
  });

  it('version 2 with a write grant shows the version-2 write wording, not version 1\'s', async () => {
    mockRpc.mockResolvedValue({ data: v2({ scope: 'mcp:todos' }), error: null });
    const { container } = await renderPage();
    const text = container.textContent ?? '';
    expect(text).toContain(CONSENT_V2.write.scope);
    expect(text).toContain(
      'It can also read the emails and texts attached to each deal, including ones marked Needs review or hidden from exports, ' +
        "and see attached files' names, types and sizes. ",
    );
    expect(text).toContain('It cannot open files, send or delete emails or texts, read your contact list, or change anything else.');
    expect(text).not.toContain(V1_WRITE_SCOPE);
    expect(screen.getByTestId('consent-read-log')).toBeInTheDocument();
  });

  it('version 1 shows no read-log line and none of the version-2 sentences', async () => {
    mockRpc.mockResolvedValue({ data: viewOk(), error: null });
    const { container } = await renderPage();
    expect(screen.queryByTestId('consent-read-log')).toBeNull();
    expect(container.textContent).toContain(V1_READ_SCOPE);
    expect(container.textContent).not.toContain('emails and texts attached to each deal');
  });

  it('the version map holds versions 1 and 2 as before; version 1 is the text approved before (CONSENT, unchanged)', () => {
    expect(Object.keys(NOTICE_TEXT)).toEqual(['1', '2', '3', '4']);
    expect(NOTICE_TEXT[1]).toBe(CONSENT);
    expect(NOTICE_TEXT[2]).toBe(CONSENT_V2);
    for (const k of ['lead', 'nameLabel', 'nameHost', 'replaces', 'onlyIf', 'disconnect', 'whatDisconnects', 'signedInAs', 'startedAgo'] as const) {
      expect(CONSENT_V2[k]).toBe(CONSENT[k]);
    }
    expect(CONSENT_V2.write.lead).toBe(CONSENT.write.lead);
    expect(CONSENT_V2.write.changes).toBe(CONSENT.write.changes);
  });
});

// ---------------------------------------------------------------------------------------------- BACKLOG-4284 PR-5
// Version 3 (migration 20261217120000 bumps mcp_settings.notice_version 2 -> 3). No database has answered a view at
// version 3 yet: the answer used here is the transcribed version-2 answer above with notice_version 3, the only key
// mcp_authorize_view takes from the setting (s.notice_version, 20261118170000). The C9b call
// (supabase/tests/backlog-4284/harness-4284c-c9b.sql) records a real version-3 view answer for the next round.
describe('BACKLOG-4284 PR-5: approval page version 3 (checklist templates)', () => {
  const FX = require('../fixtures/ai-approval-notice-2-4263.json') as { view_v2: Record<string, unknown> };
  const v3 = (over: Record<string, unknown> = {}) => ({ ...FX.view_v2, notice_version: 3, nonce: NONCE, request_id: REQUEST_ID, ...over });
  const TODO = 'It can tick, add, edit and remove your todos and set their notes and due dates. ';
  const TEMPLATES = 'It can see the checklist templates you can use and add one to a deal as a new checklist.';

  it('the template sentence is the registry entry, typed here character for character, approved by the owner on 2026-12-20', () => {
    expect(PENDING_WORDING.consent_v3_templates.text).toBe(TEMPLATES);
    expect(PENDING_WORDING.consent_v3_templates.approved).toBe(true);
  });

  it('version 3 with a write grant shows the version-2 write wording with the template sentence right after the todo sentence', async () => {
    mockRpc.mockResolvedValue({ data: v3({ scope: 'mcp:todos' }), error: null });
    const { container } = await renderPage();
    const text = container.textContent ?? '';
    expect(text).toContain(
      'It can read the deals you saved to Keepr Cloud: details, prices, commission, checklists (including private ones) and todos, ' +
        'and the people on each deal with their names, companies, email addresses, phone numbers and notes. ' +
        'It can also read the emails and texts attached to each deal, including ones marked Needs review or hidden from exports, ' +
        "and see attached files' names, types and sizes. " +
        TODO +
        TEMPLATES +
        ' It cannot open files, send or delete emails or texts, read your contact list, or change anything else.',
    );
    expect(text).toContain(CONSENT_V3.write.scope);
    expect(text).not.toContain(CONSENT_V2.write.scope);
    expect(screen.getByTestId('consent-read-log')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: CONSENT.allow })).toBeInTheDocument();
  });

  it('version 3 with a read grant shows the version-2 read-only wording and no template sentence', async () => {
    mockRpc.mockResolvedValue({ data: v3({ scope: 'mcp:read' }), error: null });
    const { container } = await renderPage();
    const text = container.textContent ?? '';
    expect(text).toContain(CONSENT_V2.scope);
    expect(text).not.toContain(TEMPLATES);
    expect(text).not.toContain(TODO.trim());
    expect(screen.getByRole('button', { name: CONSENT.allow })).toBeInTheDocument();
  });

  it('version 2 still shows no template sentence (a page at version 2 never names templates)', async () => {
    mockRpc.mockResolvedValue({ data: { ...FX.view_v2, nonce: NONCE, request_id: REQUEST_ID, scope: 'mcp:todos' }, error: null });
    const { container } = await renderPage();
    expect(container.textContent).toContain(CONSENT_V2.write.scope);
    expect(container.textContent).not.toContain(TEMPLATES);
  });

  it('version 5 is not on this page: "needs an update", no buttons', async () => {
    mockRpc.mockResolvedValue({ data: v3({ notice_version: 5, scope: 'mcp:todos' }), error: null });
    await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.noticeVersion);
    expect(buttons()).toHaveLength(0);
  });

  it('version 3 is version 2 except the write scope; the write scope is version 2 plus the one sentence', () => {
    expect(NOTICE_TEXT[3]).toBe(CONSENT_V3);
    for (const k of Object.keys(CONSENT_V2) as Array<keyof typeof CONSENT_V2>) {
      if (k !== 'write') expect(CONSENT_V3[k]).toBe(CONSENT_V2[k]);
    }
    expect(CONSENT_V3.write.lead).toBe(CONSENT_V2.write.lead);
    expect(CONSENT_V3.write.changes).toBe(CONSENT_V2.write.changes);
    expect(CONSENT_V3.write.scope.replace(`${TEMPLATES} `, '')).toBe(CONSENT_V2.write.scope);
    expect(CONSENT_V3.write.scope.split(TODO)).toHaveLength(2);
    expect(CONSENT_V3.write.scope.split(TODO)[1].startsWith(`${TEMPLATES} It cannot`)).toBe(true);
  });
});

// ---------------------------------------------------------------------------------------------- BACKLOG-4276 PR-3
// Version 4 (migration 20261220170000 bumps mcp_settings.notice_version 3 -> 4): the team wording. No database has
// answered a view at version 4 or for 'mcp:team' yet: the answer is the transcribed version-2 answer with notice_version
// and scope changed, the two keys the view takes from the setting and the request (s.notice_version; 'scope',
// v_req.scope, 20261220150000:284). The T3 harness (supabase/tests/backlog-4276/harness-4276t3-controls-1.sql) runs the
// real chain at version 4.
describe('BACKLOG-4276 PR-3: approval page version 4 (team wording)', () => {
  const FX = require('../fixtures/ai-approval-notice-2-4263.json') as { view_v2: Record<string, unknown> };
  const v = (over: Record<string, unknown> = {}) => ({ ...FX.view_v2, nonce: NONCE, request_id: REQUEST_ID, ...over });
  const team = CONSENT_V4.team;

  it('a team request on version 4 shows the team wording only: no personal scope, no todos lines, no read log', async () => {
    mockRpc.mockResolvedValue({ data: v({ notice_version: 4, scope: 'mcp:team' }), error: null });
    const { container } = await renderPage();
    const text = container.textContent ?? '';
    const provider = PROVIDER_LABELS[FX.view_v2.provider as 'anthropic' | 'openai'];
    expect(text).toContain(team.lead(provider));
    expect(screen.getByTestId('consent-team-scope')).toHaveTextContent(team.scope);
    expect(text).toContain(team.agreement(provider));
    for (const personal of [CONSENT_V3.scope, CONSENT_V3.write.scope, CONSENT_V3.write.changes, CONSENT_V3.agreement(provider), CONSENT_V3.lead(provider)]) {
      expect(text).not.toContain(personal);
    }
    expect(screen.queryByTestId('consent-read-log')).toBeNull();
    expect(screen.getByRole('button', { name: CONSENT.allow })).toBeInTheDocument();
  });

  it.each([1, 2, 3])('a team request on version %p (no team wording) cannot be approved: "needs an update", no buttons', async (n) => {
    mockRpc.mockResolvedValue({ data: v({ notice_version: n, scope: 'mcp:team' }), error: null });
    await renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent(M_C.noticeVersion);
    expect(buttons()).toEqual([]);
  });

  it.each(['mcp:read', 'mcp:todos'])('a personal request (%s) on version 4 shows the version-3 wording unchanged and no team text', async (scope) => {
    mockRpc.mockResolvedValue({ data: v({ notice_version: 4, scope }), error: null });
    const { container } = await renderPage();
    const text = container.textContent ?? '';
    expect(text).toContain(scope === 'mcp:todos' ? CONSENT_V3.write.scope : CONSENT_V3.scope);
    expect(text).not.toContain(team.scope);
    expect(screen.queryByTestId('consent-team-scope')).toBeNull();
  });

  it('version 4 is version 3 plus the team block; the team texts are the registry texts, approved', () => {
    expect(NOTICE_TEXT[4]).toBe(CONSENT_V4);
    for (const k of Object.keys(CONSENT_V3) as Array<keyof typeof CONSENT_V3>) expect(CONSENT_V4[k]).toBe(CONSENT_V3[k]);
    expect(Object.keys(CONSENT_V4).sort()).toEqual([...Object.keys(CONSENT_V3), 'team'].sort());
    expect(NOTICE_TEXT[1].team).toBeUndefined();
    expect(NOTICE_TEXT[2].team).toBeUndefined();
    expect(NOTICE_TEXT[3].team).toBeUndefined();
    expect(team.scope).toBe(PENDING_WORDING.consent_v4_team_scope.text);
    expect(team.lead('X')).toBe(PENDING_WORDING.consent_v4_team_lead.text.replace('{provider}', 'X'));
    expect(team.agreement('X')).not.toContain('{provider}');
    for (const k of ['consent_v4_team_lead', 'consent_v4_team_scope', 'consent_v4_team_agreement'] as const) expect(PENDING_WORDING[k].approved).toBe(true);
  });
});

describe('BACKLOG-4297: the brokerage lets AI apps read only', () => {
  const LINE = 'Your brokerage allows AI apps to read only. This app can make changes only if your brokerage turns changes back on.';
  // the two keys get_my_ai_connections_allowed answers (20270105100000, MY:answer), as the plan gives them for get_my_ai_changes_allowed (pm_comments 5c0777d3, d)
  const READ_ONLY = { data: { ok: true, allowed: false }, error: null };
  const ON = { data: { ok: true, allowed: true }, error: null };
  const MISSING = { data: null, error: { name: 'PostgrestError', code: 'PGRST202', message: 'not found' } };
  const asked = () => mockRpc.mock.calls.filter(([fn]) => fn === 'get_my_ai_changes_allowed');
  const line = () => screen.queryByTestId('consent-changes-off');
  /** The page's markup; `changes` answers the second question. */
  const pageWith = async (scope: string, changes: () => Promise<unknown>) => {
    mockRpc.mockImplementation((fn: string) => (fn === 'get_my_ai_changes_allowed' ? changes() : Promise.resolve({ data: viewOk({ scope }), error: null })));
    return (await renderPage()).container;
  };

  it('an app that asks to make changes: the line, right after what the page says about changes; Allow stays', async () => {
    await pageWith('mcp:todos', async () => READ_ONLY);
    expect(line()!.textContent).toBe(LINE);
    expect(line()!.previousElementSibling!.textContent).toBe(CONSENT.write.changes);
    expect(screen.getByText(CONSENT.write.scope)).toBeInTheDocument();
    expect(screen.getAllByRole('button')).toHaveLength(2);
    expect(asked()).toEqual([['get_my_ai_changes_allowed']]);
  });

  it('an app that only reads: not asked, no line', async () => {
    await pageWith('mcp:read', async () => READ_ONLY);
    expect(line()).toBeNull();
    expect(asked()).toEqual([]);
  });

  // [label, the answer, the outcome logged; null: nothing is logged]
  it.each<[string, () => Promise<unknown>, string | null]>([
    ['the function is missing', async () => MISSING, null],
    ['a transport error', async () => ({ data: null, error: { name: 'PostgrestError', code: 'XX000', message: 'raw database text' } }), 'changes_transport'],
    ['a refusal', async () => ({ data: refused('impersonating'), error: null }), 'changes_refused'],
    ['allowed false with an extra key', async () => ({ data: { ok: true, allowed: false, x: 1 }, error: null }), 'changes_transport'],
    ['allowed as text', async () => ({ data: { ok: true, allowed: 'false' }, error: null }), 'changes_transport'],
    ['a call that throws', async () => { throw new Error('network'); }, 'changes_transport'],
  ])('%s: exactly the page shown when changes are on', async (_l, answer, outcome) => {
    const logs = captureConsole();
    try {
      const on = (await pageWith('mcp:todos', async () => ON)).innerHTML;
      expect(on).not.toContain('consent-changes-off');
      expect((await pageWith('mcp:todos', answer)).innerHTML).toBe(on);
      const lines = logs.lines();
      expect(lines).toHaveLength(outcome === null ? 0 : 1);
      for (const l of lines) expect(l).toContain(`"outcome":"${outcome}"`);
      expect(lines.join('')).not.toContain('raw database text');
    } finally {
      logs.restore();
    }
  });
});
