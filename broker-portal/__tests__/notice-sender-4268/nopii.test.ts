/**
 * @jest-environment node
 *
 * BACKLOG-4268 PR-2, C-NOPII: no address, notice id, user id, subject or provider text in ANY log line or Sentry call
 * of the notice sender, driven through EVERY log and signal call site (a coverage list below, checked against the
 * source), on the REAL sendEmail (lib/email/send-email.ts, its Graph client mocked): the notice path reaches
 * send-email's breadcrumb, its console line and its Sentry report, and those must stay closed for notices.
 * '@sentry/nextjs' is a recording fake: every captureMessage, captureException and addBreadcrumb argument is checked
 * (a breadcrumb rides on later events, so recording it at the call is at least as strict as reading envelopes).
 * Jest fake timers drive the timeouts.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { ADDRESS_A, ADDRESS_B, BASE, FN, HOUR, ID, MIN, UNAUTHORIZED, USER_A, USER_B, makeFakeDb, missingFunction, never, userAnswer, type FakeDb } from './fixtures';
import { makeSentryFake } from './sentryFake';

let db: FakeDb;
const mockSentry = makeSentryFake();
let mockServiceThrows = false;
const mockPost = jest.fn();

jest.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => {
    if (mockServiceThrows) throw new Error(`service down for ${'person-a@example.test'}`);
    return db.service;
  },
}));
// The real graph-client.ts runs (its credentials check included); only the SDK under it is replaced.
jest.mock('@azure/identity', () => ({ ClientSecretCredential: jest.fn() }));
jest.mock('@microsoft/microsoft-graph-client', () => ({
  Client: { initWithMiddleware: () => ({ api: () => ({ post: (...a: unknown[]) => mockPost(...a) }) }) },
}));
jest.mock('@microsoft/microsoft-graph-client/authProviders/azureTokenCredentials', () => ({ TokenCredentialAuthenticationProvider: jest.fn() }));
jest.mock('@sentry/nextjs', () => {
  const call = (k: string) => (...a: unknown[]) => (mockSentry.module[k] as (...x: unknown[]) => unknown)(...a);
  return { captureMessage: call('captureMessage'), captureException: call('captureException'), addBreadcrumb: call('addBreadcrumb'), getClient: call('getClient'), flush: call('flush') };
});

import { GET as connectGET } from '@/app/api/cron/ai-app-notices/route';
import { GET as cloudGET } from '@/app/api/cron/cloud-notices/route';
import { runNoticeJob } from '@/lib/aiApps/noticeDriver';
import { CONNECT_NOTICE_CONFIG } from '@/lib/aiApps/connectNotices';

const SECRET = 'cron-secret-value';
const SUBJECTS = ['Claude was connected to your Keepr account', 'Keepr Cloud moved to another computer'];
const PROVIDER_TEXT = `mailbox ${ADDRESS_A} is full`;
const SECRETS = [ADDRESS_A, ADDRESS_B, USER_A, USER_B, ...Object.values(ID), ...SUBJECTS, PROVIDER_TEXT, 'person-a'];

const consoleCalls: unknown[][] = [];

async function settle(p: Promise<unknown>): Promise<void> {
  let done = false;
  void p.then(() => (done = true));
  for (let i = 0; i < 3000 && !done; i += 1) await jest.advanceTimersByTimeAsync(50);
  if (!done) throw new Error('run did not settle');
  await p;
}
const req = (p: string) => new Request(`https://x${p}`, { headers: { authorization: `Bearer ${SECRET}` } });
const connect = () => settle(connectGET(req('/api/cron/ai-app-notices')));
const move = () => settle(cloudGET(req('/api/cron/cloud-notices')));

function fresh(): void {
  db = makeFakeDb();
  Object.defineProperty(db, 'now', { get: () => Date.now(), set: () => {}, configurable: true });
  db.users[USER_A] = userAnswer(ADDRESS_A);
  db.users[USER_B] = userAnswer(ADDRESS_B);
  mockSentry.reset();
  mockServiceThrows = false;
  mockPost.mockReset();
  mockPost.mockResolvedValue(undefined);
}
const gaveUp = () => db.add('connect', ID.c3, USER_B, BASE - 30 * HOUR, { status: 'failed', last_error: 'attempts' });
const due = () => {
  db.add('connect', ID.c1, USER_A, BASE - 40 * MIN);
  db.add('connect', ID.c2, USER_B, BASE - MIN);
};
const graphRefuses = (statusCode: number) => mockPost.mockRejectedValue(Object.assign(new Error(PROVIDER_TEXT), { statusCode, body: PROVIDER_TEXT }));

/** Every Sentry call of the notice path, recorded across all scenarios. */
const sentryCalls: unknown[] = [];

/** One entry per log/signal call site (driver, alert module, and send-email on the notice path). */
const setCredentials = (on: boolean) => {
  for (const k of ['AZURE_TENANT_ID', 'AZURE_CLIENT_ID', 'AZURE_CLIENT_SECRET']) {
    if (on) process.env[k] = 'set-for-test';
    else delete process.env[k];
  }
};
/** PostgreSQL's check-violation message text (the message part only; PostgREST puts the row in `details`). */
const CHECK_VIOLATION = { code: '23514', message: 'new row for relation "email_delivery_log" violates check constraint "email_delivery_log_status_check"', details: `Failing row contains (${ADDRESS_A})` };

const SCENARIOS: Array<[string, () => Promise<void>]> = [
  // first: graph-client.ts warns once per process when the credentials are missing
  ['mail not configured (graph-client credentials missing)', async () => (setCredentials(false), due(), await connect(), setCredentials(true))],
  ['sent on the real sendEmail', async () => (due(), await connect())],
  ['delivery-log insert refused', async () => (due(), (db.override['insert:email_delivery_log'] = () => ({ error: CHECK_VIOLATION })), await connect())],
  ['delivery-log insert throws', async () => (due(), (db.override['insert:email_delivery_log'] = () => { throw new Error(ADDRESS_A); }), await connect())],
  ['old database: enqueue refused', async () => ((db.override[FN.list] = () => ({ data: null, error: missingFunction(FN.list) })), due(), graphRefuses(503), (db.override['insert:email_delivery_queue'] = () => ({ error: { ...CHECK_VIOLATION, message: CHECK_VIOLATION.message.replace(/email_delivery_log/g, 'email_delivery_queue') } })), await connect())],
  ['old database: enqueue throws', async () => ((db.override[FN.list] = () => ({ data: null, error: missingFunction(FN.list) })), due(), graphRefuses(503), (db.override['insert:email_delivery_queue'] = () => { throw new Error('fetch failed'); }), await connect())],
  ['Graph 503 -> first failure, provider stop, send-email status line', async () => (due(), graphRefuses(503), await connect())],
  ['Graph 400 on the move route', async () => (db.add('move', ID.m1, USER_A, BASE - MIN), graphRefuses(400), await move())],
  ['old database: list missing, Graph 503 -> generic queue', async () => ((db.override[FN.list] = () => ({ data: null, error: missingFunction(FN.list) })), due(), graphRefuses(503), await connect())],
  ['list refused', async () => ((db.override[FN.list] = () => ({ data: null, error: UNAUTHORIZED })), await connect())],
  ['list throws', async () => ((db.override[FN.list] = () => { throw new Error(ADDRESS_A); }), await connect())],
  ['list hangs', async () => ((db.override[FN.list] = never), await connect())],
  ['list malformed', async () => ((db.override[FN.list] = () => ({ data: { connect: [{ id: ID.c1, code: ADDRESS_A }] }, error: null })), await connect())],
  ['give-up alerted and acked', async () => (gaveUp(), await connect())],
  ['ack refused', async () => (gaveUp(), (db.override[FN.ack] = () => ({ data: null, error: { code: '22023', message: ADDRESS_A } })), await connect())],
  ['ack throws', async () => (gaveUp(), (db.override[FN.ack] = () => { throw new Error(ADDRESS_A); }), await connect())],
  ['ack hangs', async () => (gaveUp(), (db.override[FN.ack] = never), await connect())],
  ['Sentry capture throws', async () => (gaveUp(), (mockSentry.captureThrows = true), due(), graphRefuses(400), await connect())],
  ['service client throws', async () => ((mockServiceThrows = true), await connect())],
  ['claim refused', async () => ((db.override[FN.claim.connect] = () => ({ data: null, error: { ...UNAUTHORIZED, details: ADDRESS_A } })), await connect())],
  ['claim missing', async () => ((db.override[FN.claim.connect] = () => ({ data: null, error: missingFunction(FN.claim.connect) })), await connect())],
  ['claim throws', async () => ((db.override[FN.claim.connect] = () => { throw new Error(ADDRESS_A); }), await connect())],
  ['claim hangs', async () => ((db.override[FN.claim.connect] = never), await connect())],
  ['claim malformed', async () => ((db.override[FN.claim.connect] = () => ({ data: [{ id: ID.c1, email: ADDRESS_A }], error: null })), await connect())],
  ['done refused', async () => (due(), (db.override[FN.done.connect] = () => ({ data: null, error: { code: '22023', message: ADDRESS_A } })), await connect())],
  ['done answers false', async () => (due(), (db.override[FN.done.connect] = () => ({ data: false, error: null })), await connect())],
  ['done throws', async () => (due(), (db.override[FN.done.connect] = () => { throw new Error(ADDRESS_A); }), await connect())],
  ['done hangs', async () => (due(), (db.override[FN.done.connect] = never), await connect())],
  ['Graph hangs -> send timeouts until the budget ends', async () => {
    for (let i = 0; i < 6; i += 1) db.add('connect', `00000000-0000-4000-8000-0000426855${i}0`, USER_A, BASE - MIN); // pii-allow-uuid: invented fixture ids
    mockPost.mockImplementation(never);
    await connect();
  }],
  ['a copy that reports gaps (BACKLOG-4297)', async () => {
    await settle(runNoticeJob({ ...CONNECT_NOTICE_CONFIG, gaps: () => ({ backstopQueued: 2, changesWithoutNotices: 1 }) }));
  }],
  ['a row that throws', async () => {
    due();
    const poison = Object.defineProperty({ id: ID.c3, attempts: 1 }, 'user_id', { get() { throw new Error(ADDRESS_A); } });
    const config = { ...CONNECT_NOTICE_CONFIG, parse: (d: unknown) => { const r = CONNECT_NOTICE_CONFIG.parse(d); return r ? [poison as never, ...r] : null; } };
    await settle(runNoticeJob(config));
  }],
];

/** Every line prefix the sender can log, and the call site it comes from. */
const LOG_LINES = [
  '[cron/ai-app-notices] list_missing_function',
  '[cron/ai-app-notices] list_error',
  '[cron/ai-app-notices] list_threw',
  '[cron/ai-app-notices] list_timeout',
  '[cron/ai-app-notices] list_answer_invalid',
  '[cron/ai-app-notices] ack_error',
  '[cron/ai-app-notices] ack_timeout',
  '[cron/ai-app-notices] claim_error',
  '[cron/ai-app-notices] claim_missing_function',
  '[cron/ai-app-notices] claim_threw',
  '[cron/ai-app-notices] claim_timeout',
  '[cron/ai-app-notices] claim_answer_invalid',
  '[cron/ai-app-notices] done_error',
  '[cron/ai-app-notices] done_threw',
  '[cron/ai-app-notices] done_timeout',
  '[cron/ai-app-notices] status_not_updated',
  '[cron/ai-app-notices] row_threw',
  '[cron/ai-app-notices] provider_throttled',
  '[cron/ai-app-notices] budget_end',
  '[cron/ai-app-notices] backstop_queued',
  '[cron/ai-app-notices] changes_without_notices',
  '[cron/ai-app-notices] some notices not sent',
  '[cron/cloud-notices] some move notices not sent',
  '[security-notice] gave_up connect attempts',
  '[security-notice] signal_threw',
  '[Email] Graph API error sending email, status',
  '[Email] email_delivery_log insert refused (23514)',
  '[Email] email_delivery_log insert threw',
  '[Email] Failed to enqueue email for retry:',
  '[Email] enqueueEmail threw:',
];

const SIGNAL_CODES = [
  'first_failure:send_failed',
  'first_failure:send_timeout',
  'claim:provider_throttled',
  'claim:budget_end',
  'claim:changes_without_notices',
  'claim:list_error',
  'claim:list_threw',
  'claim:list_timeout',
  'claim:list_answer_invalid',
  'claim:ack_error',
  'claim:ack_timeout',
  'claim:claim_error',
  'claim:claim_missing_function',
  'claim:claim_threw',
  'claim:claim_timeout',
  'claim:claim_answer_invalid',
  'gave_up:attempts',
];

const emittedLines = new Set<string>();
const emittedSignals = new Set<string>();

beforeAll(async () => {
  process.env.CRON_SECRET = SECRET;
  process.env.EMAIL_SENDER_ADDRESS = 'sender@example.test';
  setCredentials(true);
  jest.useFakeTimers({ now: BASE });
  for (const level of ['log', 'info', 'warn', 'error'] as const) {
    jest.spyOn(console, level).mockImplementation((...a: unknown[]) => void consoleCalls.push(a));
  }
  for (const [, scenario] of SCENARIOS) {
    fresh();
    jest.setSystemTime(BASE);
    await scenario();
    for (const e of mockSentry.events) {
      sentryCalls.push(['captureMessage', e.message, e.ctx]);
      const tags = (e.ctx.tags ?? {}) as Record<string, string>;
      emittedSignals.add(`${tags.notice_signal}:${tags.notice_code}`);
    }
    for (const x of mockSentry.exceptions) sentryCalls.push(['captureException', ...x]);
    for (const b of mockSentry.breadcrumbs) sentryCalls.push(['addBreadcrumb', b]);
  }
  for (const c of consoleCalls) {
    const first = String(c[0]);
    const hit = LOG_LINES.find((l) => first === l || first.startsWith(`${l} `) || first.startsWith(l));
    if (hit) emittedLines.add(hit);
  }
});

afterAll(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

describe('C-NOPII: nothing personal in any log line or Sentry call', () => {
  it('the scenarios ran and logged', () => {
    expect(consoleCalls.length).toBeGreaterThan(SCENARIOS.length);
    expect(sentryCalls.length).toBeGreaterThan(10);
  });

  it.each(SECRETS)('no console argument contains %s', (secret) => {
    for (const c of consoleCalls) expect([c, JSON.stringify(c)]).toEqual([c, expect.not.stringContaining(secret)]);
  });

  it.each(SECRETS)('no Sentry call contains %s', (secret) => {
    for (const c of sentryCalls) expect([c, JSON.stringify(c)]).toEqual([c, expect.not.stringContaining(secret)]);
  });

  it('a notice send leaves no breadcrumb; the only exception report is the old-database enqueue throw (queue.ts, today)', () => {
    expect(sentryCalls.filter((c) => (c as unknown[])[0] === 'addBreadcrumb')).toEqual([]);
    expect(sentryCalls.filter((c) => (c as unknown[])[0] === 'captureException').map((c) => (c as unknown[])[2])).toEqual([{ tags: { email_stage: 'enqueue' } }]);
  });

  it('the send-path Sentry messages were driven: credentials missing, log insert refused and threw, enqueue refused', () => {
    const msgs = sentryCalls.filter((c) => (c as unknown[])[0] === 'captureMessage').map((c) => (c as unknown[])[1]);
    for (const m of ['Graph API credentials missing — email delivery will fail', 'email_delivery_log insert refused', 'email_delivery_log insert threw', 'Failed to enqueue email for retry'])
      expect(msgs).toContain(m);
  });
});

describe('every call site was driven', () => {
  it.each(LOG_LINES)('logged: %s', (line) => expect(emittedLines.has(line)).toBe(true));
  it.each(SIGNAL_CODES)('signalled: %s', (s) => expect(emittedSignals.has(s)).toBe(true));

  // the source without comments (a comment naming Sentry.flush is not a call)
  const src = (f: string) =>
    readFileSync(path.resolve(__dirname, '../../lib/aiApps', f), 'utf8')
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '');
  it('the driver makes no console or Sentry call of its own except the final flush', () => {
    const d = src('noticeDriver.ts');
    expect(d.match(/console\./g)).toBeNull();
    expect(d.match(/Sentry\.\w+/g)).toEqual(['Sentry.flush']);
  });
  it('the alert module: console only inside noticeLog, Sentry.captureMessage twice', () => {
    const a = src('noticeAlert.ts');
    expect(a.match(/console\.\w+/g)).toEqual(['console.error', 'console.warn']);
    expect(a.match(/Sentry\.\w+/g)).toEqual(['Sentry.captureMessage', 'Sentry.getClient', 'Sentry.captureMessage']);
  });
  it('the number of log call sites is pinned (a new one must join LOG_LINES)', () => {
    expect((src('noticeDriver.ts').match(/noticeLog\(/g) ?? []).length).toBe(22);
    expect((src('noticeAlert.ts').match(/noticeLog\(/g) ?? []).length).toBe(4);
  });
});
