/**
 * @jest-environment node
 *
 * BACKLOG-4268 PR-2: the shared security notice sender on the NEW database (migration 20261210100000), driven through
 * both cron routes. The service client is the fake of ./fixtures.ts (transcribed from the migration), sendEmail and
 * '@sentry/nextjs' are recording mocks. Nothing reaches a network. The old database is
 * __tests__/ai-app-notices-4263 and __tests__/cloud-notices-4263; the time budget is budget.test.ts; the
 * transport-confirmed acknowledgement with the real SDK is alert-ack.test.ts.
 */

import { readFileSync, readdirSync, existsSync } from 'node:fs';
import path from 'node:path';
import { ADDRESS_A, ADDRESS_B, BASE, FN, HOUR, ID, MIN, UNAUTHORIZED, USER_A, USER_B, iso, makeFakeDb, missingFunction, userAnswer, type FakeDb } from './fixtures';
import { makeSentryFake } from './sentryFake';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';

let db: FakeDb;
const mockSentry = makeSentryFake();
const mockSend = jest.fn();
let mockTemplateThrows = false;

jest.mock('@/lib/supabase/service', () => ({ createServiceClient: () => db.service }));
jest.mock('@/lib/email/send-email', () => ({ sendEmail: (...a: unknown[]) => mockSend(...a) }));
jest.mock('@sentry/nextjs', () => {
  const call = (k: string) => (...a: unknown[]) => (mockSentry.module[k] as (...x: unknown[]) => unknown)(...a);
  return { captureMessage: call('captureMessage'), captureException: call('captureException'), addBreadcrumb: call('addBreadcrumb'), getClient: call('getClient'), flush: call('flush') };
});
jest.mock('@/lib/email/templates/ai-app-connected', () => {
  const actual = jest.requireActual('@/lib/email/templates/ai-app-connected');
  return {
    ...actual,
    buildAiAppConnectedEmail: (...a: unknown[]) => {
      if (mockTemplateThrows) throw new Error('template');
      return actual.buildAiAppConnectedEmail(...a);
    },
  };
});

import { GET as connectGET, maxDuration as connectMax } from '@/app/api/cron/ai-app-notices/route';
import { GET as cloudGET } from '@/app/api/cron/cloud-notices/route';
import {
  NOTICE_CRON_MONITOR,
  NOTICE_GAVEUP_SHOWN_TO_PERSON,
  NOTICE_GRAPH_TIMEOUT_MS,
  NOTICE_LATE_AFTER_MS,
  runNoticeJob,
  parseGaveUpList,
} from '@/lib/aiApps/noticeDriver';
import { ACCOUNT_NOTICE_CONFIG, parseAccountClaimAnswer } from '@/lib/aiApps/cloudNotices';

const SECRET = 'cron-secret-value';
const req = (p: string) => new Request(`https://x${p}`, { headers: { authorization: `Bearer ${SECRET}` } });
const runConnect = async () => (await connectGET(req('/api/cron/ai-app-notices'))).json();
const runMove = async () => (await cloudGET(req('/api/cron/cloud-notices'))).json();

const sends = () => mockSend.mock.calls.map((c) => c[0] as Record<string, unknown>);
const doneCalls = (kind: 'connect' | 'move' = 'connect') => db.calls.filter((c) => c.fn === FN.done[kind]).map((c) => c.args as Record<string, unknown>);
const rpcOrder = () => db.calls.filter((c) => !c.fn.startsWith('from:') && c.fn !== 'getUserById').map((c) => c.fn);
const fatal = () => mockSentry.events.filter((e) => e.ctx.level === 'fatal');
const errors = () => mockSentry.events.filter((e) => e.ctx.level === 'error');
const fingerprints = (evs = mockSentry.events) => evs.map((e) => e.ctx.fingerprint);

/** The default send: the provider accepts, and the delivery-log row is written as the real sendEmail writes it. */
function accepts() {
  return async (p: { logMetadata?: Record<string, unknown> }) => {
    db.log.push({ status: 'sent', metadata: { ...(p.logMetadata ?? {}) } });
    return { success: true, outcome: 'sent' };
  };
}

let logs: unknown[][];

beforeEach(() => {
  db = makeFakeDb();
  db.users[USER_A] = userAnswer(ADDRESS_A);
  db.users[USER_B] = userAnswer(ADDRESS_B);
  mockSentry.reset();
  mockSend.mockReset();
  mockSend.mockImplementation(accepts());
  mockTemplateThrows = false;
  process.env.CRON_SECRET = SECRET;
  process.env.NEXT_PUBLIC_APP_URL = 'https://portal.example.test';
  jest.spyOn(Date, 'now').mockImplementation(() => db.now);
  logs = [];
  for (const level of ['log', 'info', 'warn', 'error'] as const) {
    jest.spyOn(console, level).mockImplementation((...a: unknown[]) => void logs.push(a));
  }
});

afterEach(() => jest.restoreAllMocks());

describe('C-ALERT-FIRST: the alert step runs before the claim, on both routes', () => {
  it.each([
    ['connect', runConnect, FN.claim.connect],
    ['move', runMove, FN.claim.move],
  ] as const)('%s route: list -> alert -> ack -> claim', async (_l, run, claimFn) => {
    db.add('move', ID.m1, USER_A, BASE - 30 * HOUR, { status: 'failed', last_error: 'attempts' });
    await run();
    expect(rpcOrder()).toEqual([FN.list, FN.ack, claimFn]);
    expect(fatal()).toHaveLength(1);
  });
});

describe('C-ONEPERROW: one e-mail per claimed row, never merged per person', () => {
  it('connect: two notices of the same person -> two e-mails, two sent rows', async () => {
    db.add('connect', ID.c1, USER_A, BASE - 2 * MIN);
    db.add('connect', ID.c2, USER_A, BASE - MIN);
    const body = await runConnect();
    expect(body).toEqual({ claimed: 2, sent: 2, queued: 0, skipped: 0, failed: 0 });
    expect(sends().map((s) => s.to)).toEqual([ADDRESS_A, ADDRESS_A]);
    expect(sends().map((s) => (s.logMetadata as Record<string, unknown>).notice_id)).toEqual([ID.c1, ID.c2]);
    expect([db.get(ID.c1).status, db.get(ID.c2).status]).toEqual(['sent', 'sent']);
  });

  it('connect: three notices of two people -> three e-mails in event order', async () => {
    db.add('connect', ID.c1, USER_A, BASE - 3 * MIN);
    db.add('connect', ID.c2, USER_B, BASE - 2 * MIN);
    db.add('connect', ID.c3, USER_A, BASE - MIN);
    await runConnect();
    expect(sends().map((s) => s.to)).toEqual([ADDRESS_A, ADDRESS_B, ADDRESS_A]);
  });

  it('move: two moves of the same person -> two e-mails', async () => {
    db.add('move', ID.m1, USER_A, BASE - 2 * MIN);
    db.add('move', ID.m2, USER_A, BASE - MIN);
    await runMove();
    expect(sends().map((s) => s.to)).toEqual([ADDRESS_A, ADDRESS_A]);
  });
});

describe('C-NOQUEUE: on the new database a notice never goes to the generic queue', () => {
  it('sendEmail gets exactly: no durable queue, nothing to Sentry, no in-request retry, the send timeout', async () => {
    db.add('connect', ID.c1, USER_A, BASE - MIN);
    db.add('move', ID.m1, USER_A, BASE - MIN);
    await runConnect();
    await runMove();
    const opts = mockSend.mock.calls.map((c) => c[1]);
    expect(opts).toEqual([
      { durableQueue: false, reportToSentry: false, inRequestRetries: 0, timeoutMs: NOTICE_GRAPH_TIMEOUT_MS },
      { durableQueue: false, reportToSentry: false, inRequestRetries: 0, timeoutMs: NOTICE_GRAPH_TIMEOUT_MS },
    ]);
    expect(NOTICE_GRAPH_TIMEOUT_MS).toBe(8_000);
  });
});

describe('C-NOADDR: no user or no address -> given up at once, then alerted', () => {
  it.each([
    ['no user', undefined],
    ['an empty address', userAnswer('')],
    ['a null address', userAnswer(null)],
  ])('%s -> done(failed, no_address), nothing sent; the next run alerts it once', async (_l, answer) => {
    db.users[USER_A] = answer as never;
    db.add('connect', ID.c1, USER_A, BASE - MIN);
    expect(await runConnect()).toEqual({ claimed: 1, sent: 0, queued: 0, skipped: 1, failed: 0 });
    expect(mockSend).not.toHaveBeenCalled();
    expect(doneCalls()).toEqual([{ p_id: ID.c1, p_attempts: 1, p_status: 'failed', p_error: 'no_address' }]);
    expect(fatal()).toHaveLength(0);
    db.now += 5 * MIN;
    await runConnect();
    expect(fingerprints(fatal())).toEqual([['security_notice_gave_up', 'connect', 'no_address', expect.any(String)]]);
    expect(db.get(ID.c1).alerted_at).toBe(db.now);
  });
});

describe('C-NOTCONF: mail not configured is retried, never final', () => {
  it('outcome skipped -> done(due, email_not_configured); the row is claimed again after 5 minutes', async () => {
    db.add('move', ID.m1, USER_A, BASE - MIN);
    mockSend.mockResolvedValueOnce({ success: false, outcome: 'skipped' });
    expect(await runMove()).toEqual({ move: { claimed: 1, sent: 0, queued: 0, skipped: 0, failed: 1 } });
    expect(doneCalls('move')).toEqual([{ p_id: ID.m1, p_attempts: 1, p_status: 'due', p_error: 'email_not_configured' }]);
    expect(db.get(ID.m1).status).toBe('due');
    db.now += 5 * MIN;
    await runMove();
    expect(db.get(ID.m1).status).toBe('sent');
  });
});

describe('C-EARLIER: an earlier send in the delivery log', () => {
  it("'queued' is NOT final on the new database: the notice is sent again", async () => {
    db.add('connect', ID.c1, USER_A, BASE - MIN);
    db.log.push({ status: 'queued', metadata: { kind: 'ai_app_connected', notice_id: ID.c1 } });
    await runConnect();
    expect(mockSend).toHaveBeenCalledTimes(1);
    expect(doneCalls()).toEqual([{ p_id: ID.c1, p_attempts: 1, p_status: 'sent', p_error: null }]);
  });

  it("'sent' is final: no second send", async () => {
    db.add('move', ID.m1, USER_A, BASE - MIN);
    db.log.push({ status: 'sent', metadata: { kind: 'cloud_computer_moved', notice_id: ID.m1 } });
    await runMove();
    expect(mockSend).not.toHaveBeenCalled();
    expect(doneCalls('move')).toEqual([{ p_id: ID.m1, p_attempts: 1, p_status: 'sent', p_error: null }]);
  });
});

describe('C-STOP429: the run stops on the first 429/5xx from the mail provider', () => {
  it.each([429, 500, 503])('%s on the first row -> one send, one done, nothing for the untried rows, one provider_throttled signal', async (status) => {
    db.add('connect', ID.c1, USER_A, BASE - 3 * MIN);
    db.add('connect', ID.c2, USER_B, BASE - 2 * MIN);
    db.add('connect', ID.c3, USER_A, BASE - MIN);
    mockSend.mockResolvedValueOnce({ success: false, outcome: 'failed', errorStatus: status });
    const body = await runConnect();
    expect(body).toEqual({ claimed: 3, sent: 0, queued: 0, skipped: 0, failed: 1 });
    expect(mockSend).toHaveBeenCalledTimes(1);
    expect(doneCalls()).toEqual([{ p_id: ID.c1, p_attempts: 1, p_status: 'due', p_error: 'send_failed' }]);
    for (const id of [ID.c2, ID.c3]) {
      const r = db.get(id);
      expect([r.status, r.attempts, r.lease_until, r.next_attempt_at]).toEqual(['due', 1, BASE + 5 * MIN, BASE + 5 * MIN]);
    }
    expect(fingerprints(errors()).filter((f) => (f as string[])[0] === 'security_notice_claim')).toEqual([
      ['security_notice_claim', 'connect', 'provider_throttled', '2026-12-10'],
    ]);
    expect(logs).toContainEqual(['[cron/ai-app-notices] provider_throttled', 2]);
  });

  it.each([400, 403, null])('%s (not throttling) -> the run goes on', async (status) => {
    db.add('connect', ID.c1, USER_A, BASE - 2 * MIN);
    db.add('connect', ID.c2, USER_B, BASE - MIN);
    mockSend.mockResolvedValueOnce({ success: false, outcome: 'failed', errorStatus: status });
    await runConnect();
    expect(mockSend).toHaveBeenCalledTimes(2);
  });
});

describe('C-LATE: the late sentence, first, only when built more than 30 minutes after the event', () => {
  const LATE = PENDING_WORDING.notice_late.text;
  it.each([
    ['29 min', 29 * MIN, false],
    ['30 min exactly', 30 * MIN, false],
    ['30 min + 1 ms', 30 * MIN + 1, true],
    ['31 min', 31 * MIN, true],
    ['3 days', 72 * HOUR, true],
  ])('connect, %s after the event -> late %s', async (_l, age, late) => {
    db.add('connect', ID.c1, USER_A, BASE - age);
    await runConnect();
    const s = sends()[0];
    expect((s.text as string).startsWith(`${s.subject}\n\n${LATE}\n\n`)).toBe(late);
    expect((s.text as string).includes(LATE)).toBe(late);
  });

  it.each([
    ['29 min', 29 * MIN, false],
    ['31 min', 31 * MIN, true],
  ])('move, %s -> late %s', async (_l, age, late) => {
    db.add('move', ID.m1, USER_A, BASE - age);
    await runMove();
    expect((sends()[0].text as string).includes(LATE)).toBe(late);
  });

  it('the threshold is 30 minutes', () => expect(NOTICE_LATE_AFTER_MS).toBe(30 * 60_000));
});

describe('C-FIRSTFAIL: a row first failure raises one error-level signal; later failures do not', () => {
  it('claims 1..7 all fail -> exactly one first_failure event, level error, fingerprint (kind, code, UTC date)', async () => {
    db.add('connect', ID.c1, USER_A, BASE - MIN);
    mockSend.mockResolvedValue({ success: false, outcome: 'failed', errorStatus: 400 });
    for (const step of [0, 5, 5, 10, 15, 30, 60]) {
      db.now += step * MIN;
      await runConnect();
    }
    expect(db.get(ID.c1).attempts).toBe(7);
    const ff = mockSentry.events.filter((e) => (e.ctx.fingerprint as string[])[0] === 'security_notice_first_failure');
    expect(ff.map((e) => [e.ctx.level, e.ctx.fingerprint])).toEqual([['error', ['security_notice_first_failure', 'connect', 'send_failed', '2026-12-10']]]);
    expect(ff[0].ctx.tags).toEqual({ notice_signal: 'first_failure', notice_kind: 'connect', notice_code: 'send_failed' });
  });
});

describe('C-ALERT-ONCE and C-REALERT: the acknowledgement and the re-alert schedule', () => {
  it('one give-up across three confirmed runs -> one alert, one ack', async () => {
    db.add('connect', ID.c1, USER_A, BASE - 30 * HOUR, { status: 'failed', last_error: 'send_failed' });
    for (let i = 0; i < 3; i += 1) {
      await runConnect();
      db.now += 5 * MIN;
    }
    expect(fingerprints(fatal())).toEqual([['security_notice_gave_up', 'connect', 'send_failed', expect.any(String)]]);
    expect(db.calls.filter((c) => c.fn === FN.ack).map((c) => c.args)).toEqual([{ p_ids: [ID.c1] }]);
  });

  it('a 429 from Sentry -> no ack; not offered again within the hour; offered again after it; acked on a 200', async () => {
    db.add('move', ID.m1, USER_A, BASE - 30 * HOUR, { status: 'failed', last_error: 'attempts' });
    mockSentry.answer = () => ({ statusCode: 429 });
    await runMove();
    expect(fatal()).toHaveLength(1);
    expect(db.calls.filter((c) => c.fn === FN.ack)).toHaveLength(0);
    expect(db.get(ID.m1).alerted_at).toBeNull();
    mockSentry.answer = () => ({ statusCode: 200 });
    db.now += 55 * MIN;
    await runMove();
    expect(fatal()).toHaveLength(1);
    db.now += 5 * MIN;
    await runMove();
    expect(fatal()).toHaveLength(2);
    expect(db.get(ID.m1).alerted_at).toBe(db.now);
  });

  it('one event per (kind, code), one ack call for every confirmed id', async () => {
    db.add('connect', ID.c1, USER_A, BASE, { status: 'failed', last_error: 'send_failed' });
    db.add('connect', ID.c2, USER_A, BASE, { status: 'failed', last_error: 'send_failed' });
    db.add('connect', ID.c3, USER_A, BASE, { status: 'failed', last_error: 'no_address' });
    db.add('move', ID.m1, USER_A, BASE, { status: 'failed', last_error: 'attempts' });
    db.add('account', ID.a1, USER_A, BASE, { status: 'failed', last_error: null });
    await runConnect();
    expect(fingerprints(fatal()).map((f) => (f as string[]).slice(1, 3)).sort()).toEqual([
      ['account', 'attempts'],
      ['connect', 'no_address'],
      ['connect', 'send_failed'],
      ['move', 'attempts'],
    ]);
    expect(fatal().map((e) => e.ctx.extra)).toContainEqual({ count: 2 });
    const acked = db.calls.filter((c) => c.fn === FN.ack).flatMap((c) => (c.args as { p_ids: string[] }).p_ids);
    expect(acked.sort()).toEqual([ID.c1, ID.c2, ID.c3, ID.m1, ID.a1].sort());
  });

  it('no DSN -> events captured, nothing acknowledged', async () => {
    mockSentry.dsn = false;
    db.add('connect', ID.c1, USER_A, BASE, { status: 'failed', last_error: 'attempts' });
    await runConnect();
    expect(fatal()).toHaveLength(1);
    expect(db.calls.filter((c) => c.fn === FN.ack)).toHaveLength(0);
  });
});

describe('C-FALLBACK-ERR: only a missing list function selects the old behaviour', () => {
  it.each([
    ['PGRST202', missingFunction(FN.list), true],
    ['42883', { code: '42883', message: 'function public.security_notice_gave_up_list() does not exist' }, true],
    ['42501 (caller refused)', UNAUTHORIZED, false],
    ['57014 (statement timeout)', { code: '57014', message: 'canceling statement due to statement timeout' }, false],
    ['PGRST301', { code: 'PGRST301', message: 'JWT expired' }, false],
  ])('list answers %s -> generic queue %s', async (_l, error, old) => {
    db.override[FN.list] = () => ({ data: null, error });
    db.add('connect', ID.c1, USER_A, BASE - MIN);
    db.log.push({ status: 'queued', metadata: { kind: 'ai_app_connected', notice_id: ID.c1 } });
    await runConnect();
    if (old) {
      // today's behaviour: the earlier 'queued' row is final, nothing is sent
      expect(mockSend).not.toHaveBeenCalled();
      expect(doneCalls()).toEqual([{ p_id: ID.c1, p_attempts: 1, p_status: 'queued', p_error: null }]);
      expect(errors()).toHaveLength(0);
    } else {
      expect(mockSend.mock.calls.map((c) => c[1].durableQueue)).toEqual([false]);
      expect(fingerprints(errors())).toEqual([['security_notice_claim', 'connect', 'list_error', '2026-12-10']]);
      expect(logs).toContainEqual(['[cron/ai-app-notices] list_error', (error as { code: string }).code]);
    }
  });

  it('a list answer of the wrong shape -> new behaviour, list_answer_invalid signalled', async () => {
    db.override[FN.list] = () => ({ data: { connect: [], move: [] }, error: null });
    db.add('connect', ID.c1, USER_A, BASE - MIN);
    await runConnect();
    expect(mockSend.mock.calls.map((c) => c[1].durableQueue)).toEqual([false]);
    expect(fingerprints(errors())).toEqual([['security_notice_claim', 'connect', 'list_answer_invalid', '2026-12-10']]);
  });
});

describe('parseGaveUpList: exactly the migration answer shape', () => {
  const ok = { connect: [{ id: ID.c1, code: 'attempts' }], move: [], account: [] };
  it('accepts the shape', () => expect(parseGaveUpList(ok)).toEqual([{ kind: 'connect', code: 'attempts', ids: [ID.c1] }]));
  it.each([
    ['a missing copy', { connect: [], move: [] }],
    ['an extra copy', { ...ok, read: [] }],
    ['an extra element key', { ...ok, connect: [{ id: ID.c1, code: 'x', user_id: USER_A }] }],
    ['an id that is not a uuid', { ...ok, connect: [{ id: 'x', code: 'attempts' }] }],
    ['a code over 40 characters', { ...ok, connect: [{ id: ID.c1, code: 'x'.repeat(41) }] }],
    ['an empty code', { ...ok, connect: [{ id: ID.c1, code: '' }] }],
    ['501 rows in one copy', { ...ok, connect: Array.from({ length: 501 }, () => ({ id: ID.c1, code: 'a' })) }],
    ['an array', []],
    ['null', null],
  ])('refuses %s', (_l, v) => expect(parseGaveUpList(v)).toBeNull());
});

describe('C-POISON: a row that throws does not stop the run', () => {
  it('the template throws -> done(due, template_failed) for each row, the run finishes; the next run sends both', async () => {
    db.add('connect', ID.c1, USER_A, BASE - 2 * MIN);
    db.add('connect', ID.c2, USER_B, BASE - MIN);
    mockTemplateThrows = true;
    const body = await runConnect();
    expect(body).toEqual({ claimed: 2, sent: 0, queued: 0, skipped: 0, failed: 2 });
    expect(doneCalls()).toEqual([
      { p_id: ID.c1, p_attempts: 1, p_status: 'due', p_error: 'template_failed' },
      { p_id: ID.c2, p_attempts: 1, p_status: 'due', p_error: 'template_failed' },
    ]);
    mockTemplateThrows = false;
    db.now += 5 * MIN;
    await runConnect();
    expect([db.get(ID.c1).status, db.get(ID.c2).status]).toEqual(['sent', 'sent']);
  });

  it('a row object that throws when read -> row_threw logged, the next row is still sent', async () => {
    const { CONNECT_NOTICE_CONFIG } = await import('@/lib/aiApps/connectNotices');
    db.add('connect', ID.c2, USER_B, BASE - MIN);
    const poison = Object.defineProperty({ id: ID.c1, attempts: 1 }, 'user_id', {
      get() {
        throw new Error('poison');
      },
    });
    const config = {
      ...CONNECT_NOTICE_CONFIG,
      parse: (d: unknown) => {
        const rows = CONNECT_NOTICE_CONFIG.parse(d);
        return rows ? [poison as never, ...rows] : null;
      },
    };
    const body = await runNoticeJob(config);
    expect(body).toEqual({ claimed: 2, sent: 1, queued: 0, skipped: 0, failed: 1 });
    expect(logs).toContainEqual(['[cron/ai-app-notices] row_threw']);
    expect(sends().map((s) => s.to)).toEqual([ADDRESS_B]);
  });
});

describe('C-CLAIMERR: a claim that cannot run is logged by code and signalled', () => {
  it.each([
    ['42501 caller refused', { data: null, error: UNAUTHORIZED }, 'claim_error', '42501'],
    ['missing function', { data: null, error: missingFunction(FN.claim.connect) }, 'claim_missing_function', 'PGRST202'],
    ['a malformed answer', { data: [{ id: ID.c1 }], error: null }, 'claim_answer_invalid', undefined],
  ])('%s', async (_l, answer, c, logged) => {
    db.override[FN.claim.connect] = () => answer;
    expect(await runConnect()).toEqual({ claimed: 0, sent: 0, queued: 0, skipped: 0, failed: 0 });
    expect(logs).toContainEqual(logged === undefined ? [`[cron/ai-app-notices] ${c}`] : [`[cron/ai-app-notices] ${c}`, logged]);
    expect(fingerprints(errors())).toEqual([['security_notice_claim', 'connect', c, '2026-12-10']]);
    expect(mockSend).not.toHaveBeenCalled();
  });

  it('move codes keep their move_ prefix', async () => {
    db.override[FN.claim.move] = () => ({ data: null, error: UNAUTHORIZED });
    await runMove();
    expect(logs).toContainEqual(['[cron/cloud-notices] move_claim_error', '42501']);
  });
});

describe('every run ends with one Sentry flush', () => {
  it('on success and on a claim error', async () => {
    await runConnect();
    db.override[FN.claim.move] = () => ({ data: null, error: UNAUTHORIZED });
    await runMove();
    expect(mockSentry.flushes).toBe(2);
  });
});

describe('the account configuration: data only, no caller', () => {
  it('parses the transcribed claim element (20261210100000:233-234)', () => {
    const el = { id: ID.a1, user_id: USER_A, kind: 'level_raised', created_at: iso(BASE), attempts: 1 };
    expect(parseAccountClaimAnswer([el])).toEqual([el]);
    expect(parseAccountClaimAnswer([{ ...el, extra: 1 }])).toBeNull();
    expect(parseAccountClaimAnswer([{ ...el, kind: 'other' }])).toBeNull();
    expect(ACCOUNT_NOTICE_CONFIG.claimFn).toBe('cloud_account_notice_claim');
    expect('build' in ACCOUNT_NOTICE_CONFIG).toBe(false);
  });

  it('runNoticeJob does not accept it (no template): compile-time', () => {
    // @ts-expect-error -- the account configuration has no `build`, so it cannot be run (BACKLOG-4268 Q6)
    const call = () => runNoticeJob(ACCOUNT_NOTICE_CONFIG);
    expect(typeof call).toBe('function');
  });

  it('nothing in app/ or lib/ outside cloudNotices.ts names the account claim', () => {
    const ROOT = path.resolve(__dirname, '../..');
    const hits: string[] = [];
    const walk = (d: string) => {
      for (const e of readdirSync(d, { withFileTypes: true })) {
        const p = path.join(d, e.name);
        if (e.isDirectory()) walk(p);
        else if (/\.(ts|tsx)$/.test(e.name) && /ACCOUNT_NOTICE_CONFIG|cloud_account_notice_claim/.test(readFileSync(p, 'utf8'))) hits.push(path.relative(ROOT, p).split(path.sep).join('/'));
      }
    };
    for (const d of ['app', 'lib']) if (existsSync(path.join(ROOT, d))) walk(path.join(ROOT, d));
    expect(hits).toEqual(['lib/aiApps/cloudNotices.ts']);
  });
});

describe('owner items: one place each', () => {
  const ROOT = path.resolve(__dirname, '../..');
  const files: string[] = [];
  const walk = (d: string) => {
    for (const e of readdirSync(d, { withFileTypes: true })) {
      const p = path.join(d, e.name);
      if (e.isDirectory()) walk(p);
      else if (/\.(ts|tsx)$/.test(e.name)) files.push(p);
    }
  };
  for (const d of ['app', 'lib', 'components']) if (existsSync(path.join(ROOT, d))) walk(path.join(ROOT, d));
  const using = (needle: string) => files.filter((f) => readFileSync(f, 'utf8').includes(needle)).map((f) => path.relative(ROOT, f).split(path.sep).join('/'));

  it('Q3 and Q2 build defaults are false and read nowhere (nothing built for them)', () => {
    expect(NOTICE_GAVEUP_SHOWN_TO_PERSON).toBe(false);
    expect(NOTICE_CRON_MONITOR).toBe(false);
    expect(using('NOTICE_GAVEUP_SHOWN_TO_PERSON')).toEqual(['lib/aiApps/noticeDriver.ts']);
    expect(using('NOTICE_CRON_MONITOR')).toEqual(['lib/aiApps/noticeDriver.ts']);
    expect(using('captureCheckIn')).toEqual([]);
    expect(using('withMonitor')).toEqual([]);
  });

  it('Q4: no age cut-off anywhere in the sender (a 3-day-old notice is sent, late)', async () => {
    db.add('connect', ID.c1, USER_A, BASE - 72 * HOUR);
    await runConnect();
    expect(mockSend).toHaveBeenCalledTimes(1);
  });

  it('the routes keep maxDuration 60', () => expect(connectMax).toBe(60));
});
