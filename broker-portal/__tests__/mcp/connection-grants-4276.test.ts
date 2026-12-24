/**
 * @jest-environment node
 *
 * BACKLOG-4276: one connection can carry personal access, team access, or both. What tools/list shows and tools/call runs
 * for each grant, through the real MCP route and an SDK client; the scope the token route answers; the advertisements.
 *
 * Database answers, TRANSCRIBED from the database contract (pm_comments 4c3f733b, sections 1 and 3) for migration
 * 20261220200000, not captured (that migration had not run anywhere when this was written):
 * - mcp_team_access: {ok:true, team:boolean, personal:boolean}; before that migration {ok:true, team:boolean}
 *   (20261220160000:644).
 * - mcp_message_access answers messages true for a team-only connection approved on version 2 or later (section 1, "NOT
 *   REPLACED"), so every fixture here answers true.
 * - mcp_exchange_code / mcp_refresh answer the stored scope: 'mcp:team' for a team-only connection.
 */

import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client';
import { ACCESS_TOKEN, checkAccessOk } from './fixtures';

const mockRpc = jest.fn();
jest.mock('@supabase/supabase-js', () => ({
  createClient: () => ({ rpc: (...a: unknown[]) => mockRpc(...a) }),
}));
jest.mock('@sentry/nextjs', () => ({ captureMessage: jest.fn() }));

import * as route from '@/app/api/mcp/route';
import * as prm from '@/app/api/mcp/resource-metadata/route';
import * as asMetadata from '@/app/oauth/metadata/route';
import * as token from '@/app/oauth/token/route';
import { resetMcpRateLimitsForTests } from '@/lib/mcp/rateLimit';
import { checkTeamAccessEnvelope } from '@/lib/mcp/oauth/rpc';
import { scopesFor, toolsFor } from '@/lib/mcp/server';
import * as serverModule from '@/lib/mcp/server';
import { PROMPTS } from '@/lib/mcp/prompts';
import { TEAM_TOOL_NAMES } from '@/lib/mcp/tools/team';
import { INSTRUCTIONS_BOTH_TEAM, instructionsFor, TEAM_INSTRUCTIONS, TEAM_TOOL_MESSAGES, TOOL_MESSAGES } from '@/lib/mcp/tools/text';
import { CLIENT_ID, CODE, OAUTH_ENV, ORIGIN, REDIRECT_URI, REFRESH, refusal, tokenOk, VERIFIER } from './oauth/fixtures';

const ENV = { ...process.env };
const realFetch = global.fetch;

const READ = ['get_status', 'list_deals', 'get_deal', 'get_deal_checklists', 'list_all_deals', 'find_people', 'list_todos'];
const MESSAGES = ['list_deal_messages', 'get_message'];
const WRITES = ['update_todo', 'add_todo', 'remove_todo', 'restore_todo'];
const TEMPLATES = ['list_checklist_templates', 'attach_template'];
const PERSONAL_ALL = [...READ, ...MESSAGES, ...WRITES, ...TEMPLATES];
const TEAM = ['list_team_brokerages', 'list_team_submissions', 'get_team_submission', 'list_missing_items', 'team_report'];

const NEW = {
  personal: { ok: true, team: false, personal: true },
  both: { ok: true, team: true, personal: true },
  team: { ok: true, team: true, personal: false },
};
const OLD = { personal: { ok: true, team: false }, team: { ok: true, team: true } };

let teamAnswer: unknown;
/** The other three access answers: all true, so only the grant decides what is listed. */
let mayWrite = true;
function dbAnswer(fn: string) {
  switch (fn) {
    case 'mcp_check_access':
      return { data: checkAccessOk(), error: null };
    case 'mcp_write_access':
      return { data: { ok: true, write: mayWrite }, error: null };
    case 'mcp_message_access':
      return { data: { ok: true, messages: true }, error: null };
    case 'mcp_template_access':
      return { data: { ok: true, templates: mayWrite }, error: null };
    case 'mcp_team_access':
      return teamAnswer === 'MISSING'
        ? { data: null, error: { message: 'Could not find the function', code: 'PGRST202' } }
        : { data: teamAnswer, error: null };
    default:
      return { data: refusal('not_entitled'), error: null };
  }
}
const ACCESS_FNS = ['mcp_check_access', 'mcp_write_access', 'mcp_message_access', 'mcp_template_access', 'mcp_team_access'];
const toolCallsMade = () => mockRpc.mock.calls.map(([fn]) => fn as string).filter((fn) => !ACCESS_FNS.includes(fn));

async function withClient<T>(use: (_c: Client) => Promise<T>): Promise<T> {
  const client = new Client({ name: 'keepr-test-client', version: '1.0.0' }, { versionNegotiation: { mode: 'legacy' } });
  await client.connect(
    new StreamableHTTPClientTransport(new URL(`${ORIGIN}/api/mcp`), {
      fetch: async (input, init) => {
        const req = new Request(input, init);
        return req.method === 'POST' ? route.POST(req) : req.method === 'GET' ? route.GET(req) : route.DELETE(req);
      },
      requestInit: { headers: { Authorization: `Bearer ${ACCESS_TOKEN}` } },
    })
  );
  try {
    return await use(client);
  } finally {
    await client.close();
  }
}
const names = () => withClient(async (c) => (await c.listTools()).tools.map((t) => t.name));

beforeAll(() => {
  global.fetch = (() => {
    throw new Error('network access in a test');
  }) as typeof fetch;
});
afterAll(() => {
  global.fetch = realFetch;
  process.env = ENV;
});
beforeEach(() => {
  resetMcpRateLimitsForTests();
  process.env = { ...ENV, ...OAUTH_ENV };
  mayWrite = true;
  mockRpc.mockReset();
  mockRpc.mockImplementation(async (fn: string) => dbAnswer(fn));
  for (const m of ['warn', 'error', 'log', 'info'] as const) jest.spyOn(console, m).mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

describe('tools/list by grant', () => {
  it.each([
    ['personal (new answer)', NEW.personal, PERSONAL_ALL],
    ['both (new answer)', NEW.both, [...PERSONAL_ALL, ...TEAM]],
    ['team only (new answer)', NEW.team, ['get_status', ...TEAM]],
    ['personal (answer without the personal key)', OLD.personal, PERSONAL_ALL],
    ['team (answer without the personal key)', OLD.team, ['get_status', ...TEAM]],
    ['no access answer (function missing)', 'MISSING', PERSONAL_ALL],
    ['neither (a team grant the team rule no longer counts)', { ok: true, team: false, personal: false }, ['get_status']],
  ])('%s', async (_l, answer, want) => {
    teamAnswer = answer;
    const got = await names();
    expect(got).toEqual(want);
    expect(new Set(got).size).toBe(got.length);
  });

  it('both, read-only: the read and message tools, then the team tools', async () => {
    teamAnswer = NEW.both;
    mayWrite = false;
    expect(await names()).toEqual([...READ, ...MESSAGES, ...TEAM]);
  });

  it('toolsFor, every combination: team tools exactly with team, personal tools exactly with personal, get_status once', () => {
    for (const w of [false, true]) for (const m of [false, true]) for (const t of [false, true])
      for (const team of [false, true]) for (const personal of [false, true]) {
        const got = toolsFor(w, m, t, team, personal).map((x) => x.name);
        const own = [...READ, ...(m ? MESSAGES : []), ...(w ? WRITES : []), ...(w && t ? TEMPLATES : [])];
        expect(got).toEqual([...(personal ? own : ['get_status']), ...(team ? TEAM : [])]);
      }
    expect([...TEAM_TOOL_NAMES]).toEqual(TEAM);
  });

  it('the internal scopes: each part named once', () => {
    expect(scopesFor(true, true, true)).toEqual(['mcp:read', 'mcp:todos', 'mcp:team']);
    expect(scopesFor(true, false, true)).toEqual(['mcp:read', 'mcp:team']);
    expect(scopesFor(true, false, false)).toEqual(['mcp:team']);
    expect(scopesFor(false, true, true)).toEqual(['mcp:read', 'mcp:todos']);
  });
});

describe('what the route passes on by grant: writes, messages and templates need personal access', () => {
  it.each([
    ['personal', NEW.personal, true, false],
    ['both', NEW.both, true, true],
    ['team only (the three answers are true and do not count)', NEW.team, false, true],
    ['personal, answer without the personal key', OLD.personal, true, false],
    ['team, answer without the personal key', OLD.team, false, true],
  ])('%s', async (_l, answer, personal, team) => {
    teamAnswer = answer;
    const real = serverModule.getMcpHandler();
    const seen: Array<Record<string, unknown> | undefined> = [];
    jest.spyOn(serverModule, 'getMcpHandler').mockReturnValue({
      ...real,
      fetch: (req: Request, opts?: Parameters<typeof real.fetch>[1]) => {
        seen.push(opts?.authInfo?.extra);
        return real.fetch(req, opts);
      },
    } as typeof real);
    await names();
    expect(seen.length).toBeGreaterThan(0);
    for (const extra of seen) {
      expect(extra).toMatchObject({ personal, team, canWrite: personal, canReadMessages: personal, canUseTemplates: personal });
    }
  });
});

describe('tools/call by grant', () => {
  const call = (name: string) =>
    withClient(async (c) => (await c.callTool({ name, arguments: {} })) as { isError?: boolean; content: Array<{ text: string }> });
  const UNKNOWN = { isError: true, content: [{ text: TOOL_MESSAGES.unknown_tool }] };

  it.each(PERSONAL_ALL.filter((n) => n !== 'get_status'))('team only: %s is refused with no database call', async (name) => {
    teamAnswer = NEW.team;
    expect(await call(name)).toMatchObject(UNKNOWN);
    expect(toolCallsMade()).toEqual([]);
  });

  it.each(TEAM)('personal only: %s is refused with no database call', async (name) => {
    teamAnswer = NEW.personal;
    expect(await call(name)).toMatchObject(UNKNOWN);
    expect(toolCallsMade()).toEqual([]);
  });

  it.each([...PERSONAL_ALL, ...TEAM])('both: %s is known', async (name) => {
    teamAnswer = NEW.both;
    expect((await call(name)).content[0].text).not.toBe(TOOL_MESSAGES.unknown_tool);
  });

  it('both: a personal and a team tool each reach their own database function', async () => {
    teamAnswer = NEW.both;
    await call('list_deals');
    await call('list_team_brokerages');
    expect(toolCallsMade()).toEqual(['mcp_list_deals', 'mcp_team_list_brokerages']);
  });

  it.each([NEW.personal, NEW.both, NEW.team])('get_status reaches the database for %j', async (answer) => {
    teamAnswer = answer;
    await call('get_status');
    expect(toolCallsMade()).toEqual(['mcp_get_status']);
  });
});

describe('instructions and prompts by grant', () => {
  const PERSONAL_TEXT = instructionsFor(true, true, true);
  it.each([
    ['personal', NEW.personal, PERSONAL_TEXT, PROMPTS.length],
    ['personal, answer without the personal key', OLD.personal, PERSONAL_TEXT, PROMPTS.length],
    ['both', NEW.both, `${PERSONAL_TEXT}\n\n${INSTRUCTIONS_BOTH_TEAM}`, PROMPTS.length],
    ['team only', NEW.team, TEAM_INSTRUCTIONS, 0],
    ['neither', { ok: true, team: false, personal: false }, TEAM_TOOL_MESSAGES.reconnect_needed, 0],
  ])('%s', async (_l, answer, text, prompts) => {
    teamAnswer = answer;
    await withClient(async (c) => {
      expect(c.getInstructions()).toBe(text);
      expect((await c.listPrompts()).prompts).toHaveLength(prompts);
    });
  });

  it('the text for both never says nothing in Keepr can be changed (it may change todos)', () => {
    expect(INSTRUCTIONS_BOTH_TEAM).not.toContain('nothing in Keepr can be changed');
  });
});

describe('mcp_team_access envelope: both shapes, nothing else', () => {
  it('accepts exactly {ok,team} and exactly {ok,team,personal}', () => {
    expect(checkTeamAccessEnvelope(OLD.team)).toEqual({ kind: 'ok', team: true });
    for (const a of Object.values(NEW)) expect(checkTeamAccessEnvelope(a)).toEqual({ kind: 'ok', team: a.team, personal: a.personal });
  });

  it.each([
    ['personal not a boolean', { ok: true, team: true, personal: 'true' }],
    ['personal null', { ok: true, team: true, personal: null }],
    ['personal without team', { ok: true, personal: true }],
    ['an unknown key beside both', { ok: true, team: true, personal: true, x: 1 }],
    ['ok a string', { ok: 'true', team: true, personal: true }],
  ])('refuses %s: no team tool is listed', async (_l, answer) => {
    expect(checkTeamAccessEnvelope(answer).kind).toBe('transport');
    teamAnswer = answer;
    expect(await names()).toEqual(PERSONAL_ALL);
  });
});

describe('the token response', () => {
  const FORMS: Record<string, Record<string, string>> = {
    exchange: { grant_type: 'authorization_code', code: CODE, code_verifier: VERIFIER, client_id: CLIENT_ID, redirect_uri: REDIRECT_URI },
    refresh: { grant_type: 'refresh_token', refresh_token: REFRESH, client_id: CLIENT_ID },
  };
  const FN: Record<string, string> = { exchange: 'mcp_exchange_code', refresh: 'mcp_refresh' };
  const post = (form: Record<string, string>) =>
    token.POST(
      new Request(`${ORIGIN}/oauth/token`, {
        method: 'POST',
        headers: { 'content-type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams(form).toString(),
      })
    );

  describe.each(['exchange', 'refresh'])('%s', (grant) => {
    it.each([
      ['mcp:team', 'mcp:read'],
      ['mcp:read', 'mcp:read'],
      ['mcp:todos', 'mcp:todos'],
    ])('the database answers %s, the AI app is told %s', async (stored, told) => {
      mockRpc.mockResolvedValue({ data: { ...tokenOk(), scope: stored }, error: null });
      const res = await post(FORMS[grant]);
      const text = await res.text();
      expect(res.status).toBe(200);
      expect(mockRpc.mock.calls.map(([fn]) => fn)).toEqual([FN[grant]]);
      expect(JSON.parse(text).scope).toBe(told);
      expect(text).not.toContain('mcp:team');
    });

    it('a client that sends the advertised scopes back is accepted', async () => {
      mockRpc.mockResolvedValue({ data: { ...tokenOk(), scope: 'mcp:team' }, error: null });
      const res = await post({ ...FORMS[grant], scope: 'mcp:read mcp:todos' });
      expect(res.status).toBe(200);
      expect((await res.json()).scope).toBe('mcp:read');
    });

    it("'mcp:team' as a sent scope is refused with no database call, as before", async () => {
      const res = await post({ ...FORMS[grant], scope: 'mcp:team' });
      expect(res.status).toBe(400);
      expect(await res.json()).toEqual({ error: 'invalid_scope' });
      expect(mockRpc).not.toHaveBeenCalled();
    });
  });
});

describe('the advertisements, byte for byte as before', () => {
  it('authorization server metadata', async () => {
    const res = await asMetadata.GET(new Request(`${ORIGIN}/oauth/metadata`));
    expect(await res.text()).toBe(
      '{"issuer":"https://portal.test","authorization_endpoint":"https://portal.test/oauth/authorize","token_endpoint":"https://portal.test/oauth/token","registration_endpoint":"https://portal.test/oauth/register","response_types_supported":["code"],"response_modes_supported":["query"],"grant_types_supported":["authorization_code","refresh_token"],"token_endpoint_auth_methods_supported":["none"],"code_challenge_methods_supported":["S256"],"scopes_supported":["mcp:read","mcp:todos"],"authorization_response_iss_parameter_supported":true,"client_id_metadata_document_supported":false}'
    );
  });

  it('protected resource metadata', async () => {
    const res = await prm.GET(new Request(`${ORIGIN}/api/mcp/resource-metadata`));
    expect(await res.text()).toBe(
      '{"resource":"https://portal.test/api/mcp","authorization_servers":["https://portal.test"],"scopes_supported":["mcp:read","mcp:todos"],"bearer_methods_supported":["header"],"resource_name":"Keepr"}'
    );
  });

  it('the 401 challenge', async () => {
    const res = await route.POST(new Request(`${ORIGIN}/api/mcp`, { method: 'POST', body: '{}' }));
    expect(res.status).toBe(401);
    expect(res.headers.get('www-authenticate')).toBe(
      'Bearer resource_metadata="https://portal.test/api/mcp/resource-metadata", scope="mcp:read mcp:todos"'
    );
  });
});
