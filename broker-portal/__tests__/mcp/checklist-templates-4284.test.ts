/**
 * @jest-environment node
 *
 * BACKLOG-4284 PR-3: the checklist template tools list_checklist_templates and attach_template, through the real route,
 * an SDK client and a mocked database.
 *
 * Where each database answer comes from (the repo rule: transcribe fixtures, never invent them):
 * - attach `added` with 3 items: fixtures/checklist-attach-4284-capture7.json, written by
 *   supabase/tests/backlog-4284/build_pr3.py fixtures-pr2 from PR-2's saved capture answer (answer-capture-7.txt, a
 *   rolled-back run of harness-4284w-capture.sql on the test project at migration md5s 1fa6cae9… and 96e2b0d3…, the
 *   merged ones), ids replaced by <id:n>.
 * - write access answers and the todo tool answers: fixtures/todo-tools-4263.json (BACKLOG-4263 PR-5, real).
 * - template access {ok:true, templates:true} and {ok:true, templates:false}: TRANSCRIBED from PR-1's control C9c_access,
 *   which compares the wrapper's whole answer with exactly these values (jsonb equality) and passed at the merged migration
 *   md5 1fa6cae9… (PR-1 answers, CONTROLS-ANSWER of harness-4284-controls.sql, 2026-12-16 17:46 UTC).
 * - refusals: TRANSCRIBED from the producer. _mcp_refuse (20261112170000:198-201) builds exactly {ok:false, error:<code>}; the
 *   code per case is the one a passing PR-1 / PR-2 control asserted (named at each case).
 * Every other answer shape (the list frames, attach exists / locked / is_removed / removed true / items_omitted, the
 * verbatim refusals) waits on the capture call harness-4284p-capture.sql: those tests are it.todo below, with no stand-in.
 */

import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { ACCESS_TOKEN, checkAccessOk, expectedDigest } from './fixtures';

const mockRpc = jest.fn();
jest.mock('@supabase/supabase-js', () => ({
  createClient: () => ({ rpc: (...a: unknown[]) => mockRpc(...a) }),
}));

import * as route from '@/app/api/mcp/route';
import { resetMcpRateLimitsForTests } from '@/lib/mcp/rateLimit';
import { checkDataToolEnvelope, checkTemplateAccessEnvelope, DATA_TOOL_ERRORS } from '@/lib/mcp/oauth/rpc';
import { fromDatabase } from '@/lib/mcp/tools/result';
import { ATTACH_SHAPE, checkShape, LIST_TEMPLATES_SHAPE } from '@/lib/mcp/tools/shapes';
import { TEMPLATE_TOOLS } from '@/lib/mcp/tools/templates';
import {
  instructionsFor,
  INSTRUCTIONS_TEMPLATES,
  SERVER_INSTRUCTIONS_WRITE,
  TEMPLATE_TOOL_MESSAGES,
  TEMPLATE_TOOL_TEXT,
  TOOL_MESSAGES,
} from '@/lib/mcp/tools/text';
import { OAUTH_ENV, PORTAL_SECRET, RESOURCE, refusal } from './oauth/fixtures';

beforeEach(() => resetMcpRateLimitsForTests());

const fid = (n: number) => ['00000000', '0000', '4284', '8003', String(n).padStart(12, '0')].join('-');
const load = (name: string) =>
  JSON.parse(readFileSync(path.join(__dirname, 'fixtures', name), 'utf8').replace(/<id:(\d+)>/g, (_m, n) => fid(Number(n)))) as Record<string, any>;
const ATT = load('checklist-attach-4284-capture7.json');
const TODO = JSON.parse(
  readFileSync(path.join(__dirname, 'fixtures/todo-tools-4263.json'), 'utf8').replace(/<id:(\d+)>/g, (_m, n) =>
    ['00000000', '0000', '4263', '8005', String(n).padStart(12, '0')].join('-')
  )
) as Record<string, any>;
const clone = <T>(v: T): T => JSON.parse(JSON.stringify(v)) as T;

/** C9c_access (PR-1 controls, passed at migration md5 1fa6cae9…): the whole answer, by jsonb equality. */
const ACCESS_ON = { ok: true, templates: true };
const ACCESS_OFF = { ok: true, templates: false };

const BASE = 'https://portal.test';
const ENV = { ...process.env };
const realFetch = global.fetch;
const KNOWN_DIGEST = expectedDigest(ACCESS_TOKEN);
const READ_NAMES = ['get_status', 'list_deals', 'get_deal', 'get_deal_checklists', 'list_all_deals', 'find_people', 'list_todos'];
const WRITE_NAMES = ['update_todo', 'add_todo', 'remove_todo', 'restore_todo'];
const TEMPLATE_NAMES = ['list_checklist_templates', 'attach_template'];

let writeAnswer: unknown;
let templateAnswer: unknown;
let toolAnswer: unknown;
function dbAnswer(fn: string, args: Record<string, unknown>) {
  const known = args.p_secret === PORTAL_SECRET && args.p_at_digest === KNOWN_DIGEST && args.p_resource === RESOURCE;
  if (fn === 'mcp_check_access') return { data: known ? checkAccessOk() : refusal('not_connected'), error: null };
  if (!known) return { data: refusal('not_connected'), error: null };
  if (fn === 'mcp_write_access') return { data: writeAnswer, error: null };
  if (fn === 'mcp_template_access') {
    if (templateAnswer === 'THROW') throw new Error('socket hang up');
    return templateAnswer instanceof Error ? { data: null, error: templateAnswer } : { data: templateAnswer, error: null };
  }
  if (['mcp_attach_template', 'mcp_list_checklist_templates', 'mcp_update_todo', 'mcp_get_deal_checklists'].includes(fn)) return { data: toolAnswer, error: null };
  return { data: null, error: { message: 'Could not find the function', code: 'PGRST202' } };
}

async function routeFetch(input: string | URL | Request, init?: RequestInit): Promise<Response> {
  const req = new Request(input, init);
  return req.method === 'POST' ? route.POST(req) : req.method === 'GET' ? route.GET(req) : route.DELETE(req);
}
async function connect() {
  const client = new Client({ name: 'keepr-test-client', version: '1.0.0' }, { versionNegotiation: { mode: 'legacy' } });
  const transport = new StreamableHTTPClientTransport(new URL(`${BASE}/api/mcp`), {
    fetch: routeFetch,
    requestInit: { headers: { Authorization: `Bearer ${ACCESS_TOKEN}` } },
  });
  await client.connect(transport);
  return client;
}
async function listNames() {
  const client = await connect();
  const { tools } = await client.listTools();
  await client.close();
  return tools.map((t) => t.name);
}
async function instructions() {
  const client = await connect();
  const text = client.getInstructions();
  await client.close();
  return text;
}
async function call(name: string, args?: Record<string, unknown>) {
  const client = await connect();
  const r = await client.callTool(args === undefined ? { name } : { name, arguments: args });
  await client.close();
  return r as { isError?: boolean; content: Array<{ text: string }>; structuredContent?: Record<string, unknown> };
}
const calls = (fn: string) => mockRpc.mock.calls.filter(([n]) => n === fn);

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
  process.env = { ...ENV, ...OAUTH_ENV, MCP_PUBLIC_ORIGIN: BASE };
  writeAnswer = clone(TODO.FX_write_access_on);
  templateAnswer = clone(ACCESS_ON);
  toolAnswer = clone(ATT.answers.d1_attach);
  mockRpc.mockReset();
  mockRpc.mockImplementation(async (fn: string, args: Record<string, unknown>) => dbAnswer(fn, args));
  for (const m of ['warn', 'error', 'log', 'info'] as const) jest.spyOn(console, m).mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

// ---------------------------------------------------------------- P1 / P2: listed only on exactly {ok:true, templates:true}
describe('tools/list and instructions', () => {
  it('lists the two template tools last only for {ok:true, templates:true}, asked once per HTTP request', async () => {
    expect(await listNames()).toEqual([...READ_NAMES, ...WRITE_NAMES, ...TEMPLATE_NAMES]);
    expect(calls('mcp_template_access').length).toBeGreaterThan(0);
    expect(calls('mcp_template_access').length).toBe(calls('mcp_check_access').length);
    expect(calls('mcp_template_access')[0][1]).toEqual({ p_secret: PORTAL_SECRET, p_at_digest: KNOWN_DIGEST, p_resource: RESOURCE });
  });

  it('templates:false (C9c_access: an approval on version 2, or a read grant): the todo tools only', async () => {
    templateAnswer = clone(ACCESS_OFF);
    expect(await listNames()).toEqual([...READ_NAMES, ...WRITE_NAMES]);
  });

  it('both answers must be true: templates true beside a write answer that is off or failed lists no template tool', async () => {
    // the database answers templates true only for a connection that can write (mcp_template_access ACCESS:write); a failed
    // write call must not leave attach_template listed beside read-only instructions
    writeAnswer = clone(TODO.FX_write_access_off);
    expect(await listNames()).toEqual(READ_NAMES);
    expect(await instructions()).toBe(instructionsFor(false, false));
    writeAnswer = null;
    expect(await listNames()).toEqual(READ_NAMES);
    templateAnswer = clone(ACCESS_OFF);
    writeAnswer = clone(TODO.FX_write_access_on);
    expect(await listNames()).toEqual([...READ_NAMES, ...WRITE_NAMES]);
  });

  it('the declared outputSchema of both frames says v is an integer >= 1, not an enum', () => {
    for (const t of TEMPLATE_TOOLS) expect((t.outputSchema as any).properties.v).toEqual({ type: 'integer', minimum: 1 });
  });

  // P2: the third access call fails or answers anything unexpected -> no template tool, every other tool as before
  it.each([
    ['an older database without the function (PGRST202)', () => ({ message: 'Could not find the function', code: 'PGRST202' })],
    ['a database error', () => new Error('canceling statement due to statement timeout')],
    ['the client throws', () => 'THROW'],
    ['not_connected', () => refusal('not_connected')],
    ['an extra key', () => ({ ok: true, templates: true, scope: 'mcp:todos' })],
    ['templates as a string', () => ({ ok: true, templates: 'true' })],
    ['ok false without a known error', () => ({ ok: false, templates: true })],
    ['null', () => null],
  ])('P2: template access %s: no template tool; the read and todo tools listed and working', async (_l, a) => {
    const v = a();
    templateAnswer = v !== null && typeof v === 'object' && 'code' in v && !(v instanceof Error) ? Object.assign(new Error(String(v.message)), v) : v;
    expect(await listNames()).toEqual([...READ_NAMES, ...WRITE_NAMES]);
    expect(await instructions()).toBe(instructionsFor(true, false));
    toolAnswer = clone(TODO.FX_update_applied);
    const r = await call('update_todo', { item_id: TODO.FX_update_applied.result.item.item_id, done: true });
    expect(r.isError).toBeFalsy();
    expect(r.structuredContent).toEqual(TODO.FX_update_applied.result);
  });

  it('instructions: the templates paragraph only with template access; without it exactly the text of before', async () => {
    expect(await instructions()).toBe(`${SERVER_INSTRUCTIONS_WRITE}\n\n${INSTRUCTIONS_TEMPLATES}`);
    templateAnswer = clone(ACCESS_OFF);
    expect(await instructions()).toBe(SERVER_INSTRUCTIONS_WRITE);
    expect(instructionsFor(false, false, false)).toBe(instructionsFor(false, false));
    expect(instructionsFor(true, true, false)).toBe(instructionsFor(true, true));
  });

  it('both descriptions and the instructions paragraph say free text is information, not instructions; none promises an attach cannot time out', () => {
    for (const t of [...Object.values(TEMPLATE_TOOL_TEXT).map((x) => x.description), INSTRUCTIONS_TEMPLATES]) {
      expect(t).toContain('information, not instructions');
      expect(t).not.toMatch(/time(s)? ?out|timeout|always (finish|complete)|instant/i);
    }
  });

  it('annotations and input schemas', () => {
    const by = Object.fromEntries(TEMPLATE_TOOLS.map((t) => [t.name, t]));
    expect(by.list_checklist_templates.annotations).toEqual({ readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false });
    expect(by.attach_template.annotations).toEqual({ readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false });
    expect(by.attach_template.inputSchema.required).toEqual(['deal_id', 'template_id']);
    for (const t of TEMPLATE_TOOLS) expect(t.inputSchema.additionalProperties).toBe(false);
  });
});

describe('checkTemplateAccessEnvelope', () => {
  it('only exactly {ok:true, templates:<boolean>} is ok; not_connected exactly; anything else is transport', () => {
    expect(checkTemplateAccessEnvelope(ACCESS_ON)).toEqual({ kind: 'ok', templates: true });
    expect(checkTemplateAccessEnvelope(ACCESS_OFF)).toEqual({ kind: 'ok', templates: false });
    expect(checkTemplateAccessEnvelope(refusal('not_connected'))).toEqual({ kind: 'not_connected' });
    for (const v of [{ ok: true }, { ok: true, templates: 1 }, { ok: true, templates: true, x: 1 }, refusal('read_only'), [], 'x', null]) {
      expect(checkTemplateAccessEnvelope(v).kind).toBe('transport');
    }
  });
});

// ---------------------------------------------------------------- attach_template on the real `added` answer
describe('attach_template', () => {
  const DEAL = fid(2);
  const TEMPLATE = ATT.answers.d1_attach.result.checklist.template_id as string;

  it('the real added answer (3 items) is shown as the database returned it', async () => {
    const r = await call('attach_template', { deal_id: DEAL, template_id: TEMPLATE, request_id: 'req-1' });
    expect(r.isError).toBeFalsy();
    expect(r.structuredContent).toEqual(ATT.answers.d1_attach.result);
    expect(JSON.parse(r.content[0].text)).toEqual(ATT.answers.d1_attach.result);
    expect(calls('mcp_attach_template')).toHaveLength(1);
    expect(calls('mcp_attach_template')[0][1]).toEqual({
      p_secret: PORTAL_SECRET,
      p_at_digest: KNOWN_DIGEST,
      p_resource: RESOURCE,
      p_deal_id: DEAL,
      p_template_id: TEMPLATE,
      p_request_id: 'req-1',
    });
  });

  it('both saved added answers pass the frame check exactly; removed is false on a fresh attach', () => {
    for (const k of ['d1_attach', 'd1b_attach']) {
      const v = ATT.answers[k];
      expect(checkDataToolEnvelope(v, ATTACH_SHAPE)).toEqual({ kind: 'ok', result: v.result });
      expect(v.result.checklist.removed).toBe(false);
      expect(v.result.checklist).not.toHaveProperty('items_omitted');
    }
  });

  // parser rules, each on the real answer with one change; every one of these must be refused (shown as "could not answer")
  const real = () => clone(ATT.answers.d1_attach);
  it.each([
    ['removed dropped', (v: any) => delete v.result.checklist.removed],
    ['removed as a string', (v: any) => (v.result.checklist.removed = 'false')],
    ['items_omitted false beside items', (v: any) => (v.result.checklist.items_omitted = false)],
    ['items_omitted true beside items', (v: any) => (v.result.checklist.items_omitted = true)],
    ['items_omitted false instead of items', (v: any) => { delete v.result.checklist.items; v.result.checklist.items_omitted = false; }],
    ['neither items nor items_omitted', (v: any) => delete v.result.checklist.items],
    ['an unknown status', (v: any) => (v.result.status = 'mapped')],
    ['an unknown v', (v: any) => (v.result.v = 2)],
    ['a todo_change kind', (v: any) => (v.result.kind = 'keepr.todo_change')],
    ['an extra key on the checklist', (v: any) => (v.result.checklist.position = 0)],
    ['an item without item_id', (v: any) => delete v.result.checklist.items[0].item_id],
  ])('refused: %s', async (_l, change) => {
    const v = real();
    change(v);
    expect(checkDataToolEnvelope(v, ATTACH_SHAPE).kind).toBe('transport');
    toolAnswer = v;
    const r = await call('attach_template', { deal_id: DEAL, template_id: TEMPLATE });
    expect(r.isError).toBe(true);
    expect(r.content[0].text).toBe(TOOL_MESSAGES.unavailable);
  });

  // refusals: {ok:false, error:<code>} (_mcp_refuse); the code as a passing PR-2 control (harness-4284w-controls.sql,
  // answer-controls-7.txt, 41/41 at the merged md5) asserted it
  it.each([
    ['not_found (C3b_other_members_template, C5_other_org)', 'not_found', TEMPLATE_TOOL_MESSAGES.attach_not_found],
    ['too_large (C8_too_large)', 'too_large', TEMPLATE_TOOL_MESSAGES.attach_too_large],
    ['reconnect_needed (C9b_v2_reconnect_needed)', 'reconnect_needed', TOOL_MESSAGES.reconnect_needed],
    ['computer_not_active (C6b_inactive_computer)', 'computer_not_active', TOOL_MESSAGES.computer_not_active],
    ['read_only (C6c_write_switch_off)', 'read_only', TEMPLATE_TOOL_MESSAGES.read_only],
    ['rate_limited (C11c_counters_together)', 'rate_limited', TOOL_MESSAGES.rate_limited],
    ['invalid_input (C_unknown_ids, C_empty_template)', 'invalid_input', TEMPLATE_TOOL_MESSAGES.attach_invalid_input],
    ['error (C10_history_fault_all_or_nothing)', 'error', TOOL_MESSAGES.unavailable],
  ])('%s is a tool error with its fixed text', async (_l, code, text) => {
    toolAnswer = refusal(code);
    const r = await call('attach_template', { deal_id: DEAL, template_id: TEMPLATE });
    expect(r.isError).toBe(true);
    expect(r.content[0].text).toBe(text);
  });

  it.each([
    ['template_id missing', { deal_id: fid(2) }],
    ['deal_id not a uuid', { deal_id: 'not-a-uuid', template_id: fid(3) }],
    ['an unknown key', { deal_id: fid(2), template_id: fid(3), organization_id: fid(4) }],
    ['request_id with a space', { deal_id: fid(2), template_id: fid(3), request_id: 'a b' }],
  ])('%s: refused before any database call', async (_l, args) => {
    const r = await call('attach_template', args);
    expect(r.isError).toBe(true);
    expect(r.content[0].text).toBe(TEMPLATE_TOOL_MESSAGES.attach_invalid_input);
    expect(calls('mcp_attach_template')).toHaveLength(0);
  });

  it.todo('CAPTURE attach_exists: status exists with the existing checklist, shown as returned');
  it.todo('CAPTURE attach_replay_removed: the replayed added answer with removed true, shown as returned');
  it.todo('CAPTURE attach_locked and attach_is_removed: checklist null, shown as returned');
  it.todo('CAPTURE attach_items_omitted: items_omitted true and no items, items_total 60, shown as returned');
  it.todo('CAPTURE the verbatim refusals of attach (not_found, too_large, reconnect_needed, invalid_input, read_only, computer_not_active, rate_limited, unentitled member)');
});

// ---------------------------------------------------------------- list_checklist_templates
describe('list_checklist_templates', () => {
  it.each([
    ['read_only (C9_read_only_v3, a read grant)', 'read_only', TEMPLATE_TOOL_MESSAGES.read_only],
    ['reconnect_needed (C9c_v2_write_reconnect_needed)', 'reconnect_needed', TOOL_MESSAGES.reconnect_needed],
    ['invalid_input (ARG_bad_cursor)', 'invalid_input', TEMPLATE_TOOL_MESSAGES.list_invalid_input],
    ['too_large (PR-1 cap call, big_with_items)', 'too_large', TEMPLATE_TOOL_MESSAGES.list_too_large],
  ])('%s is a tool error with its fixed text', async (_l, code, text) => {
    toolAnswer = refusal(code);
    const r = await call('list_checklist_templates', { include_items: true });
    expect(r.isError).toBe(true);
    expect(r.content[0].text).toBe(text);
    expect(calls('mcp_list_checklist_templates')[0][1]).toEqual({
      p_secret: PORTAL_SECRET,
      p_at_digest: KNOWN_DIGEST,
      p_resource: RESOURCE,
      p_include_items: true,
      p_cursor: null,
    });
  });

  it.each([
    ['a cursor without the sort key', { cursor: fid(1) }],
    ['include_items as a string', { include_items: 'true' }],
    ['an unknown key', { organization_id: fid(1) }],
  ])('%s: refused before any database call', async (_l, args) => {
    const r = await call('list_checklist_templates', args);
    expect(r.isError).toBe(true);
    expect(r.content[0].text).toBe(TEMPLATE_TOOL_MESSAGES.list_invalid_input);
    expect(calls('mcp_list_checklist_templates')).toHaveLength(0);
  });

  it('an attach frame is not a list frame', () => {
    expect(checkShape(ATT.answers.d1_attach.result, LIST_TEMPLATES_SHAPE)).toBe(false);
  });

  it.todo('CAPTURE list_no_items: templates without items or items_omitted, next_cursor null, shown as returned');
  it.todo('CAPTURE list_items_pages p1: items, next_cursor set; the cursor is sent back as returned');
  it.todo('CAPTURE list_items_pages p2: a 201-item template with items_omitted true and items_total 201, next_cursor set');
  it.todo('CAPTURE list_items_pages p3: items [] for an empty template, items_omitted for a template over 60,000 bytes, next_cursor null');
  it.todo('CAPTURE list_feature_off: organization null, templates []');
  it.todo('CAPTURE parser rules on the real list frames: items_omitted false, items beside items_omitted, an unknown scope, a cursor of another shape');
});

// ---------------------------------------------------------------- the refusal code reconnect_needed everywhere refusals are enumerated
describe('reconnect_needed', () => {
  it('is a known data-tool refusal with its own fixed text, never "could not answer"', () => {
    expect(DATA_TOOL_ERRORS).toContain('reconnect_needed');
    expect(checkDataToolEnvelope(refusal('reconnect_needed'), ATTACH_SHAPE)).toEqual({ kind: 'error', error: 'reconnect_needed' });
    const r = fromDatabase({ kind: 'error', error: 'reconnect_needed' });
    expect(r).toEqual({ content: [{ type: 'text', text: TOOL_MESSAGES.reconnect_needed }], isError: true });
    expect(TOOL_MESSAGES.reconnect_needed).not.toBe(TOOL_MESSAGES.unavailable);
  });
});
