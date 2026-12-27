/**
 * @jest-environment node
 *
 * BACKLOG-4297: what every AI tool answers when the database refuses with 'org_off' (the person's brokerage has turned AI
 * app connections off) or 'account_suspended' (BACKLOG-4259: the person's Keepr account is suspended), and that no answer
 * to any other code changed.
 *
 * The tools come from the server's own tools/list and are run through its own tools/call, so a new tool is covered or the
 * count below goes red. The MCP SDK is replaced by the two pieces lib/mcp/server.ts uses (it is not needed for the texts).
 *
 * fixtures/tool-refusals-b874b0d51.json: every tool's answer to every code, written by this file on commit b874b0d51 (the
 * base branch before BACKLOG-4297 P2) with KEEPR_WRITE_TOOL_REFUSALS=1. Do not edit or rewrite it by hand.
 */

import { readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';

type Handler = (_request: { params: { name: string; arguments?: unknown } }) => Promise<unknown>;
jest.mock(
  '@modelcontextprotocol/server',
  () => ({
    Server: class {
      handlers = new Map<string, unknown>();
      setRequestHandler(method: string, handler: unknown) {
        this.handlers.set(method, handler);
      }
    },
    createMcpHandler: () => ({}),
    DEFAULT_NEGOTIATED_PROTOCOL_VERSION: '2025-03-26',
    ProtocolError: class extends Error {},
    ProtocolErrorCode: {},
    isJsonContentType: () => true,
    readRequestBody: async () => '',
  }),
  // virtual only where the package is not installed: a virtual mock of an installed package is not applied once another
  // suite of the same process has loaded the real one
  {
    virtual: (() => {
      try {
        require.resolve('@modelcontextprotocol/server');
        return false;
      } catch {
        return true;
      }
    })(),
  },
);
const mockRpc = jest.fn();
jest.mock('@supabase/supabase-js', () => ({ createClient: () => ({ rpc: (...a: unknown[]) => mockRpc(...a) }) }));

import { DATA_TOOL_ERRORS, TEAM_TOOL_ERRORS } from '@/lib/mcp/oauth/rpc';
import { createMcpServer } from '@/lib/mcp/server';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';
import { MESSAGE_TOOL_MESSAGES, TOOL_MESSAGES } from '@/lib/mcp/tools/text';
import { OAUTH_ENV, refusal } from './oauth/fixtures';

const FIXTURE = path.join(__dirname, 'fixtures/tool-refusals-b874b0d51.json');
const WRITING = process.env.KEEPR_WRITE_TOOL_REFUSALS === '1';
const ID = '00000000-0000-4000-8000-000000429701'; // pii-allow-uuid: invented fixture id
const MESSAGE_TOOLS = ['list_deal_messages', 'get_message'];
/** The codes the fixture does not hold. The answer to each is checked in the last part of this file. */
const NOT_IN_FIXTURE = ['org_off', 'account_suspended'];

interface ToolShape {
  name: string;
  inputSchema: { required?: string[]; properties?: Record<string, { format?: string }> };
}
type Answer = { isError?: boolean; content: Array<{ type: string; text: string }> };

/** The server for a connection with every kind of access (messages or not). */
function handlers(messages = true): Map<string, Handler> {
  const extra = { atDigest: `\\x${'ab'.repeat(32)}`, canWrite: true, canReadMessages: messages, canUseTemplates: true, team: true, personal: true };
  const server = createMcpServer({ authInfo: { token: '', clientId: '', scopes: [], extra } } as never);
  return (server as unknown as { handlers: Map<string, Handler> }).handlers;
}
const listTools = async (messages = true): Promise<ToolShape[]> =>
  ((await handlers(messages).get('tools/list')!({ params: { name: '' } })) as { tools: ToolShape[] }).tools;

/** Valid arguments: the schema's required ids, plus what the tool asks for beyond its schema. */
const EXTRA_ARGS: Record<string, Record<string, unknown>> = { update_todo: { done: true }, add_todo: { title: 'A todo' }, find_people: { name: 'Ann' } };
const argsOf = (t: ToolShape) => ({
  ...Object.fromEntries((t.inputSchema.required ?? []).map((k) => [k, ID])),
  ...EXTRA_ARGS[t.name],
});

/** One tool's answer to one database answer. The database must have been asked exactly once. */
async function ask(t: ToolShape, db: unknown, messages = true): Promise<Answer> {
  mockRpc.mockReset();
  mockRpc.mockResolvedValue(db);
  const answer = (await handlers(messages).get('tools/call')!({ params: { name: t.name, arguments: argsOf(t) } })) as Answer;
  expect([t.name, mockRpc.mock.calls.length]).toEqual([t.name, 1]);
  return answer;
}

const BROKERAGES = [1, 2].map((n) => ({ organization_id: `00000000-0000-4000-8000-00000042971${n}`, name: `Fixture ${n}`, role: 'broker' })); // pii-allow-uuid: invented fixture ids
/** A key of the fixture -> the database answer it stands for. */
function dbFor(key: string): unknown {
  if (key === 'TRANSPORT') return { data: null, error: { name: 'PostgrestError', code: 'XX000', message: 'raw database text' } };
  if (key === 'choose_brokerage') return { data: { ...refusal(key), brokerages: BROKERAGES }, error: null };
  return { data: refusal(key), error: null };
}

const ENV = { ...process.env };
beforeEach(() => {
  process.env = { ...ENV, ...OAUTH_ENV };
  for (const m of ['warn', 'error', 'log', 'info'] as const) jest.spyOn(console, m).mockImplementation(() => {});
});
afterEach(() => {
  process.env = { ...ENV };
  jest.restoreAllMocks();
});

/** Codes no list names: the people search's own, one that is only logged, and one nobody sends. */
const OTHER = ['day_limit', 'choose_brokerage', 'refused', 'something_new', 'TRANSPORT'];
type Snapshot = Record<'with_messages' | 'without_messages', Record<string, Record<string, Answer>>>;
async function record(keys: readonly string[]): Promise<Snapshot> {
  const out: Snapshot = { with_messages: {}, without_messages: {} };
  for (const t of await listTools()) {
    out.with_messages[t.name] = {};
    for (const k of keys) out.with_messages[t.name][k] = await ask(t, dbFor(k));
    if (!MESSAGE_TOOLS.includes(t.name)) continue;
    out.without_messages[t.name] = {};
    for (const k of keys) out.without_messages[t.name][k] = await ask(t, dbFor(k), false);
  }
  // the invented brokerage ids are stored as names: the file holds no record id
  let text = JSON.stringify(out);
  BROKERAGES.forEach((b, i) => {
    text = text.split(b.organization_id).join(`@BROKERAGE_${i + 1}@`);
  });
  return JSON.parse(text) as Snapshot;
}

if (WRITING) {
  it('writes the fixture', async () => {
    const keys = [...new Set<string>([...DATA_TOOL_ERRORS, ...TEAM_TOOL_ERRORS, ...OTHER])];
    if (keys.some((k) => NOT_IN_FIXTURE.includes(k))) throw new Error('write the fixture on the base commit, not here');
    writeFileSync(FIXTURE, `${JSON.stringify({ keys, answers: await record(keys) }, null, 1)}\n`);
  });
} else {
  const saved = JSON.parse(readFileSync(FIXTURE, 'utf8')) as { keys: string[]; answers: Snapshot };

  describe('no answer changed for any code of the fixture', () => {
    it('the fixture covers every code of both lists but the two below, and every tool', async () => {
      const lists = new Set<string>([...DATA_TOOL_ERRORS, ...TEAM_TOOL_ERRORS]);
      expect([...lists].filter((k) => !saved.keys.includes(k)).sort()).toEqual([...NOT_IN_FIXTURE].sort());
      expect(Object.keys(saved.answers.with_messages)).toEqual((await listTools()).map((t) => t.name));
    });

    it('every tool answers every one of them exactly as the base commit did', async () => {
      expect(await record(saved.keys)).toEqual(saved.answers);
    });
  });

  // The refusal is {ok: false, error: <code>}: public._mcp_refuse, supabase/migrations/20261112170000_backlog_4238_mcp_oauth_server.sql:198
  describe.each([
    [
      'org_off',
      'the brokerage has turned AI app connections off',
      'Your brokerage has turned off AI app connections. Ask your brokerage admin to turn them back on.',
      PENDING_WORDING.ai_conn_refused_tool,
    ],
    // BACKLOG-4259
    ['account_suspended', 'the Keepr account is suspended', 'This Keepr account is suspended, so AI apps cannot use it. Contact Keepr support.', PENDING_WORDING.suspended_refused_tool],
  ])('%s: %s', (code, _what, text, entry) => {
    const OFF = { content: [{ type: 'text', text }], isError: true };

    it('the text is the approved one', () => {
      expect(text).toBe(entry.text);
    });

    it('all 20 tools answer it', async () => {
      const tools = await listTools();
      expect(tools).toHaveLength(20);
      const got: Array<[string, Answer]> = [];
      for (const t of tools) got.push([t.name, await ask(t, dbFor(code))]);
      expect(got).toEqual(tools.map((t) => [t.name, OFF]));
    });

    it('a connection without message access keeps the no-access text on the two message tools', async () => {
      const tools = (await listTools()).filter((t) => MESSAGE_TOOLS.includes(t.name));
      expect(tools).toHaveLength(2);
      for (const t of tools) {
        expect((await ask(t, dbFor(code), false)).content[0].text).toBe(MESSAGE_TOOL_MESSAGES.no_access);
      }
    });

    it.each([
      ['an extra key', { ok: false, error: code, x: 1 }],
      ['ok true', { ok: true, error: code }],
      ['a longer code', { ok: false, error: `${code}_x` }],
      ['another letter case', { ok: false, error: code.toUpperCase() }],
    ])('an answer that is not exactly the refusal (%s) gets the "could not answer" text', async (_l, data) => {
      for (const t of await listTools()) {
        expect([t.name, (await ask(t, { data, error: null })).content[0].text]).toEqual([t.name, TOOL_MESSAGES.unavailable]);
      }
    });
  });
}
