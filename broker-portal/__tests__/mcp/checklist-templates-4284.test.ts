/**
 * @jest-environment node
 *
 * BACKLOG-4284 PR-3: the checklist template tools list_checklist_templates and attach_template, through the real route,
 * an SDK client and a mocked database.
 *
 * Where each database answer comes from (the repo rule: transcribe fixtures, never invent them):
 * - fixtures/checklist-templates-4284.json: the answers of the capture call harness-4284p-capture.sql (md5 84470e56…),
 *   sent once on the test project 2026-12-17 06:17:05 UTC and rolled back (answer-p-capture-1.txt), written by
 *   supabase/tests/backlog-4284/build_pr3.py fixtures: every part answered as its EXPECT entry, ids replaced by <id:n>,
 *   the desktop push answer and the install claim answer left out (not parsed here). Every value is one the call made.
 * - fixtures/checklist-attach-4284-capture7.json: PR-2's capture answer (answer-capture-7.txt), attach added with 3 items.
 * - write access answers and the todo tool answers: fixtures/todo-tools-4263.json (BACKLOG-4263 PR-5, real).
 * - two answers that are not in a capture, each named where it is used: list too_large (verbatim from PR-1's cap call,
 *   big_with_items) and attach error (TRANSCRIBED: _mcp_refuse 20261112170000:198-201, code asserted by PR-2's C10).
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
const CAP = JSON.parse(
  readFileSync(path.join(__dirname, 'fixtures/checklist-templates-4284.json'), 'utf8').replace(/<id:(\d+)>/g, (_m, n) =>
    ['00000000', '0000', '4284', '8004', String(n).padStart(12, '0')].join('-')
  )
) as { migration_md5: string; write_side_md5: string; answers: Record<string, any> };
const A = CAP.answers;

/** mcp_template_access, verbatim: a todo connection approved on version 3, and one on version 2. */
const ACCESS_ON = A.access_todos_v3;
const ACCESS_OFF = A.access_todos_v2;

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

  it('a member without Keepr Cloud (unentitled_member): template access true, so both tools are listed, as the todo tools are', async () => {
    templateAnswer = clone(A.unentitled_member.access);
    expect(await listNames()).toEqual([...READ_NAMES, ...WRITE_NAMES, ...TEMPLATE_NAMES]);
  });

  it('templates:false (access_todos_v2: an approval on version 2): the todo tools only', async () => {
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
    ['not_connected (verbatim: a token of no connection)', () => clone(A.access_unknown_token)],
    ['templates false, the write switch off (verbatim)', () => clone(A.write_switch_off.access)],
    ['templates false, a read grant (verbatim)', () => clone(A.access_read_v3)],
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

  it('the capture is at the merged migrations', () => {
    expect([CAP.migration_md5, CAP.write_side_md5]).toEqual(['1fa6cae9f6aac211f1f64fe14a83695b', '96e2b0d3fd2e31b0911d85c67ebbeafb']);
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

  // refusals, verbatim from the capture (part name in each case); `error` alone is transcribed (no capture reaches it)
  it.each([
    ['not_found (attach_not_found: another member\'s template)', () => A.attach_not_found, TEMPLATE_TOOL_MESSAGES.attach_not_found],
    ['not_found (unentitled_member.attach: not the person\'s deal)', () => A.unentitled_member.attach, TEMPLATE_TOOL_MESSAGES.attach_not_found],
    ['too_large (attach_too_large: 201 items)', () => A.attach_too_large, TEMPLATE_TOOL_MESSAGES.attach_too_large],
    ['reconnect_needed (attach_todos_v2)', () => A.attach_todos_v2, TOOL_MESSAGES.reconnect_needed],
    ['computer_not_active (attach_inactive_computer)', () => A.attach_inactive_computer.attach, TOOL_MESSAGES.computer_not_active],
    ['read_only (attach_read_scope)', () => A.attach_read_scope, TEMPLATE_TOOL_MESSAGES.read_only],
    ['read_only (write_switch_off.attach)', () => A.write_switch_off.attach, TEMPLATE_TOOL_MESSAGES.read_only],
    ['rate_limited (attach_rate_limited)', () => A.attach_rate_limited, TOOL_MESSAGES.rate_limited],
    ['invalid_input (attach_bad_id)', () => A.attach_bad_id, TEMPLATE_TOOL_MESSAGES.attach_invalid_input],
    ['invalid_input (attach_empty_template)', () => A.attach_empty_template, TEMPLATE_TOOL_MESSAGES.attach_invalid_input],
    ['error (TRANSCRIBED, C10_history_fault_all_or_nothing)', () => refusal('error'), TOOL_MESSAGES.unavailable],
    // busy has its own pending text (T-8); timeout has no attach-specific text, so it takes the shared unavailable text
    ['busy (TRANSCRIBED, _mcp_refuse code; attach has its own text)', () => refusal('busy'), TEMPLATE_TOOL_MESSAGES.busy],
    ['timeout (TRANSCRIBED, _mcp_refuse code; no attach text, shared unavailable)', () => refusal('timeout'), TOOL_MESSAGES.unavailable],
  ])('%s is a tool error with its fixed text', async (_l, answer, text) => {
    toolAnswer = clone(answer());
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

  // every attach frame the capture produced, shown as the database returned it
  it.each([
    ['added (attach_added)', () => A.attach_added],
    ['added, first call (attach_exists.first)', () => A.attach_exists.first],
    ['exists (attach_exists.second)', () => A.attach_exists.second],
    ['added replayed after the desktop removed the checklist: removed true (attach_replay_removed.replay)', () => A.attach_replay_removed.replay],
    ['locked: checklist null (attach_locked)', () => A.attach_locked],
    ['is_removed: checklist null (attach_is_removed)', () => A.attach_is_removed],
    ['items_omitted: 60 items over 60,000 bytes (attach_items_omitted)', () => A.attach_items_omitted],
  ])('%s', async (_l, answer) => {
    const v = clone(answer());
    expect(checkDataToolEnvelope(v, ATTACH_SHAPE)).toEqual({ kind: 'ok', result: v.result });
    toolAnswer = v;
    const r = await call('attach_template', { deal_id: DEAL, template_id: TEMPLATE });
    expect(r.isError).toBeFalsy();
    expect(r.structuredContent).toEqual(v.result);
  });

  // boundaries of the attach frame, each on a captured answer
  it('exists names the checklist the first call added; nothing about it changed', () => {
    expect(A.attach_exists.second.result.status).toBe('exists');
    expect(A.attach_exists.second.result.checklist).toEqual(A.attach_exists.first.result.checklist);
  });
  it('removed: false on a fresh attach, true on the replay after removal, same checklist id', () => {
    expect(A.attach_replay_removed.first.result.checklist.removed).toBe(false);
    expect(A.attach_replay_removed.replay.result.checklist.removed).toBe(true);
    expect(A.attach_replay_removed.replay.result.checklist.checklist_id).toBe(A.attach_replay_removed.first.result.checklist.checklist_id);
  });
  it.each([['attach_locked'], ['attach_is_removed']])('%s: checklist is null; any object without items or items_omitted there is refused', (k) => {
    expect(A[k].result.checklist).toBeNull();
    const v = clone(A[k]);
    v.result.checklist = {};
    expect(checkDataToolEnvelope(v, ATTACH_SHAPE).kind).toBe('transport');
  });
  it('items_omitted: true, no items key, items_total still counts all 60', () => {
    const c = A.attach_items_omitted.result.checklist;
    expect(c.items_omitted).toBe(true);
    expect(c).not.toHaveProperty('items');
    expect(c.items_total).toBe(60);
    const v = clone(A.attach_items_omitted);
    v.result.checklist.items_omitted = false;
    expect(checkDataToolEnvelope(v, ATTACH_SHAPE).kind).toBe('transport');
  });
});

// ---------------------------------------------------------------- list_checklist_templates
describe('list_checklist_templates', () => {
  // refusals, verbatim from the capture; too_large verbatim from PR-1's cap call (answers/cap.txt, big_with_items)
  it.each([
    ['read_only (list_read_scope)', () => A.list_read_scope, TEMPLATE_TOOL_MESSAGES.read_only],
    ['read_only (write_switch_off.list)', () => A.write_switch_off.list, TEMPLATE_TOOL_MESSAGES.read_only],
    ['reconnect_needed (list_todos_v2)', () => A.list_todos_v2, TOOL_MESSAGES.reconnect_needed],
    ['invalid_input (list_bad_cursor)', () => A.list_bad_cursor, TEMPLATE_TOOL_MESSAGES.list_invalid_input],
    ['not_entitled (unentitled_member.list)', () => A.unentitled_member.list, TOOL_MESSAGES.not_entitled],
    ['too_large (PR-1 cap call, big_with_items)', () => ({ ok: false, error: 'too_large' }), TEMPLATE_TOOL_MESSAGES.list_too_large],
  ])('%s is a tool error with its fixed text', async (_l, answer, text) => {
    toolAnswer = clone(answer());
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

  const P = () => A.list_items_pages;
  // every list frame the capture produced, shown as the database returned it
  it.each([
    ['no items: 6 templates, next_cursor null (list_no_items)', () => A.list_no_items, false],
    ['with items, page 1 (list_items_pages.p1)', () => P().p1, true],
    ['with items, page 2 (list_items_pages.p2)', () => P().p2, true],
    ['with items, page 3 (list_items_pages.p3)', () => P().p3, true],
    ['an organization without checklist templates: organization null, no templates (list_feature_off)', () => A.list_feature_off, false],
  ])('%s', async (_l, answer, items) => {
    const v = clone(answer());
    expect(checkDataToolEnvelope(v, LIST_TEMPLATES_SHAPE)).toEqual({ kind: 'ok', result: v.result });
    toolAnswer = v;
    const r = await call('list_checklist_templates', { include_items: items });
    expect(r.isError).toBeFalsy();
    expect(r.structuredContent).toEqual(v.result);
  });

  it('pages: each next_cursor is sent back as it came, and the last page ends with next_cursor null', async () => {
    for (const [page, next] of [[P().p1, P().p2], [P().p2, P().p3]] as const) {
      mockRpc.mockClear();
      toolAnswer = clone(next);
      const cursor = page.result.page.next_cursor as string;
      const r = await call('list_checklist_templates', { include_items: true, cursor });
      expect(r.isError).toBeFalsy();
      expect(calls('mcp_list_checklist_templates')[0][1]).toMatchObject({ p_include_items: true, p_cursor: cursor });
    }
    expect(P().p3.result.page.next_cursor).toBeNull();
    expect(A.list_no_items.result.page.next_cursor).toBeNull();
  });

  // boundaries of the list frame, each on a captured answer
  it('without include_items no template has items or items_omitted', () => {
    expect(A.list_no_items.result.templates).toHaveLength(6);
    for (const t of A.list_no_items.result.templates) {
      expect(t).not.toHaveProperty('items');
      expect(t).not.toHaveProperty('items_omitted');
    }
  });
  it('items_total above 200 comes with items_omitted true and no items (p2: 201)', () => {
    const [t] = P().p2.result.templates;
    expect([t.items_total, t.items_omitted, 'items' in t]).toEqual([201, true, false]);
  });
  it('p3: a template with no items has items [] (not omitted); one with exactly one item; one omitted by bytes (60 items)', () => {
    const ts = P().p3.result.templates;
    expect(ts.map((t: any) => [t.items_total, t.items === undefined ? 'none' : t.items.length, t.items_omitted ?? false])).toEqual([
      [0, 0, false],
      [1, 1, false],
      [60, 'none', true],
    ]);
  });
  it.each([
    ['items_omitted false', (v: any) => { delete v.result.templates[0].items; v.result.templates[0].items_omitted = false; }],
    ['items beside items_omitted', (v: any) => (v.result.templates[0].items_omitted = true)],
    ['an unknown scope', (v: any) => (v.result.templates[0].scope = 'team')],
    ['a cursor of another shape (template id only)', (v: any) => (v.result.page.next_cursor = v.result.templates[1].template_id)],
    ['a cursor with an empty id', (v: any) => (v.result.page.next_cursor = '2|')],
    ['a cursor with an 11-digit sort key', (v: any) => (v.result.page.next_cursor = '12345678901|' + v.result.templates[1].template_id)],
    ['organization missing', (v: any) => delete v.result.organization],
    ['next_cursor missing', (v: any) => delete v.result.page.next_cursor],
    ['returned as a string', (v: any) => (v.result.page.returned = '2')],
    ['an extra key on a template', (v: any) => (v.result.templates[0].owner = 'x')],
    ['an item without required', (v: any) => delete v.result.templates[0].items[0].required],
    ['an attach kind', (v: any) => (v.result.kind = 'keepr.checklist_attach')],
  ])('refused on page 1: %s', async (_l, change) => {
    const v = clone(P().p1);
    change(v);
    expect(checkDataToolEnvelope(v, LIST_TEMPLATES_SHAPE).kind).toBe('transport');
    toolAnswer = v;
    const r = await call('list_checklist_templates', { include_items: true });
    expect(r.isError).toBe(true);
    expect(r.content[0].text).toBe(TOOL_MESSAGES.unavailable);
  });
  it('a negative sort key in the cursor is accepted (the database cursor allows -?[0-9]{1,10})', () => {
    const v = clone(P().p1);
    v.result.page.next_cursor = '-7|' + v.result.templates[1].template_id;
    expect(checkDataToolEnvelope(v, LIST_TEMPLATES_SHAPE).kind).toBe('ok');
  });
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
