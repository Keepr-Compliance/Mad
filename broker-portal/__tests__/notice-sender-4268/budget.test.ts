/**
 * @jest-environment node
 *
 * BACKLOG-4268 PR-2, C-BUDGET / C-ALERT-FIRST (hung sends) / B3: the time budget of one run (plan rev 3 §C.10).
 * Jest fake timers drive the clock (Date.now and every timer); a hung network call is a promise that never settles.
 * A run "returns" when the route's promise settles; the time it took is the simulated clock.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { ADDRESS_A, BASE, FN, HOUR, ID, MIN, USER_A, makeFakeDb, never, userAnswer, type FakeDb } from './fixtures';
import { makeSentryFake } from './sentryFake';

let db: FakeDb;
const mockSentry = makeSentryFake();
const mockSend = jest.fn();

jest.mock('@/lib/supabase/service', () => ({ createServiceClient: () => db.service }));
jest.mock('@/lib/email/send-email', () => ({ sendEmail: (...a: unknown[]) => mockSend(...a) }));
jest.mock('@sentry/nextjs', () => {
  const call = (k: string) => (...a: unknown[]) => (mockSentry.module[k] as (...x: unknown[]) => unknown)(...a);
  return { captureMessage: call('captureMessage'), captureException: call('captureException'), addBreadcrumb: call('addBreadcrumb'), getClient: call('getClient'), flush: call('flush') };
});

import { GET as connectGET, maxDuration as connectMax } from '@/app/api/cron/ai-app-notices/route';
import { maxDuration as cloudMax } from '@/app/api/cron/cloud-notices/route';
import { maxDuration as switchMax } from '@/app/api/cron/ai-connection-notices/route';
import { maxDuration as disconnectMax } from '@/app/api/cron/ai-disconnect-notices/route';
import {
  NOTICE_ALERT_STEP_MS,
  NOTICE_DB_TIMEOUT_MS,
  NOTICE_FINAL_FLUSH_MS,
  NOTICE_GRAPH_TIMEOUT_MS,
  NOTICE_LEASE_MS,
  NOTICE_LEASE_SLACK_MS,
  NOTICE_ROW_STEP_MS,
  NOTICE_RUN_BUDGET_MS,
  NOTICE_RUN_MARGIN_MS,
} from '@/lib/aiApps/noticeDriver';
import { NOTICE_ALERT_CONFIRM_MS } from '@/lib/aiApps/noticeAlert';

const SECRET = 'cron-secret-value';
/** The worst case a run may take once started: budget + the longest step + the final flush (margin excluded). */
const WORST = NOTICE_RUN_BUDGET_MS + NOTICE_ROW_STEP_MS + NOTICE_FINAL_FLUSH_MS;

/** Starts a connect run and advances the fake clock until it settles; answers the simulated time it took. */
async function timedRun(limitMs = 120_000): Promise<{ ms: number; settled: boolean }> {
  const start = Date.now();
  let settled = false;
  const p = connectGET(new Request('https://x/api/cron/ai-app-notices', { headers: { authorization: `Bearer ${SECRET}` } })).then(() => {
    settled = true;
  });
  while (!settled && Date.now() - start < limitMs) await jest.advanceTimersByTimeAsync(50);
  if (settled) await p;
  return { ms: Date.now() - start, settled };
}

const at = (fn: string) => db.calls.filter((c) => c.fn === fn).map((c) => c.at - BASE);
const doneCalls = () => db.calls.filter((c) => c.fn === FN.done.connect);

beforeEach(() => {
  jest.useFakeTimers({ now: BASE });
  db = makeFakeDb();
  // the fake database reads the same (fake) clock
  Object.defineProperty(db, 'now', { get: () => Date.now(), set: () => {}, configurable: true });
  db.users[USER_A] = userAnswer(ADDRESS_A);
  mockSentry.reset();
  mockSend.mockReset();
  mockSend.mockImplementation(async (p: { logMetadata?: Record<string, unknown> }) => {
    db.log.push({ status: 'sent', metadata: { ...(p.logMetadata ?? {}) } });
    return { success: true, outcome: 'sent' };
  });
  process.env.CRON_SECRET = SECRET;
  for (const level of ['log', 'info', 'warn', 'error'] as const) jest.spyOn(console, level).mockImplementation(() => {});
});

afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

const twenty = () => {
  for (let i = 0; i < 20; i += 1) db.add('connect', `00000000-0000-4000-8000-0000426899${String(i).padStart(2, '0')}`, USER_A, BASE - MIN + i); // pii-allow-uuid: invented fixture ids
};

describe('C-BUDGET (c): the arithmetic, from the exported constants and the routes', () => {
  it('budget + longest step + final flush + margin <= maxDuration, for every route', () => {
    expect(NOTICE_ROW_STEP_MS).toBe(3 * NOTICE_DB_TIMEOUT_MS + NOTICE_GRAPH_TIMEOUT_MS);
    expect(NOTICE_ALERT_STEP_MS).toBe(NOTICE_DB_TIMEOUT_MS + NOTICE_ALERT_CONFIRM_MS + NOTICE_DB_TIMEOUT_MS);
    expect(NOTICE_ALERT_STEP_MS).toBeGreaterThanOrEqual(NOTICE_ROW_STEP_MS - 10_000);
    for (const max of [connectMax, cloudMax, switchMax, disconnectMax]) {
      expect(NOTICE_RUN_BUDGET_MS + Math.max(NOTICE_ROW_STEP_MS, NOTICE_ALERT_STEP_MS) + NOTICE_FINAL_FLUSH_MS + NOTICE_RUN_MARGIN_MS).toBeLessThanOrEqual(max * 1000);
    }
    expect([NOTICE_RUN_BUDGET_MS, NOTICE_ROW_STEP_MS, NOTICE_FINAL_FLUSH_MS, NOTICE_RUN_MARGIN_MS]).toEqual([23_000, 23_000, 2_000, 10_000]);
  });

  it('the cold-start margin is at least 10 s', () => expect(NOTICE_RUN_MARGIN_MS).toBeGreaterThanOrEqual(10_000));

  it('the alert step and the claim end before the budget, so the claim always starts', () => {
    expect(NOTICE_ALERT_STEP_MS + NOTICE_DB_TIMEOUT_MS).toBeLessThan(NOTICE_RUN_BUDGET_MS);
  });

  it('a run ends at least 3 minutes before the lease filter (5-minute lease, 1-minute slack) can hand its rows out again', () => {
    for (const max of [connectMax, cloudMax, switchMax, disconnectMax]) expect(NOTICE_LEASE_MS - NOTICE_LEASE_SLACK_MS - max * 1000).toBeGreaterThanOrEqual(3 * 60_000);
    expect(connectMax).toBeLessThanOrEqual(60);
    expect(cloudMax).toBeLessThanOrEqual(60);
    expect(switchMax).toBeLessThanOrEqual(60);
    expect(disconnectMax).toBeLessThanOrEqual(60);
  });

  it('the lease constants are the migration claim text (5 minutes, 1-minute slack)', () => {
    const sql = readFileSync(path.resolve(__dirname, '../../../supabase/migrations/20261210100000_backlog_4268_notice_retry.sql'), 'utf8');
    expect(NOTICE_LEASE_MS).toBe(5 * 60_000);
    expect(NOTICE_LEASE_SLACK_MS).toBe(60_000);
    expect(sql.split("lease_until = now() + interval '5 minutes'").length - 1).toBe(3);
    expect(sql.split("x.lease_until <= now() + interval '1 minute')   /*LEASE:free*/").length - 1).toBe(3);
  });
});

describe('C-BUDGET (a): every network call that never answers still lets the run return in time', () => {
  it.each([
    ['the give-up list', () => (db.override[FN.list] = never)],
    ['the claim', () => (db.override[FN.claim.connect] = never)],
    ['every address lookup', () => (db.override.getUserById = never)],
    ['every delivery-log read', () => (db.override['from:email_delivery_log'] = never)],
    ['every send', () => mockSend.mockImplementation(never)],
    ['every done', () => (db.override[FN.done.connect] = never)],
    ['the final flush', () => (mockSentry.flush = never)],
  ])('%s hangs -> the run returns within budget + one row + flush', async (_l, hang) => {
    twenty();
    hang();
    const { ms, settled } = await timedRun();
    expect(settled).toBe(true);
    expect(ms).toBeLessThanOrEqual(WORST);
  });

  it('everything hangs at once (list, confirm, ack, rows, flush) -> still within the worst case', async () => {
    twenty();
    db.add('connect', ID.c1, USER_A, BASE - 30 * HOUR, { status: 'failed', last_error: 'attempts' });
    mockSentry.answer = () => null;
    db.override[FN.ack] = never;
    db.override.getUserById = never;
    mockSentry.flush = never;
    const { ms, settled } = await timedRun();
    expect(settled).toBe(true);
    expect(ms).toBeLessThanOrEqual(WORST);
  });
});

describe('C-BUDGET (b): rows not tried get no call at all', () => {
  it('every send hangs -> the run stops at the budget; done only for the rows it started', async () => {
    twenty();
    mockSend.mockImplementation(never);
    await timedRun();
    const started = db.calls.filter((c) => c.fn === 'getUserById').length;
    expect(started).toBeGreaterThan(0);
    expect(started).toBeLessThan(20);
    expect(doneCalls()).toHaveLength(started);
    expect(doneCalls().map((c) => (c.args as Record<string, unknown>).p_error)).toEqual(Array(started).fill('send_timeout'));
    // every row was claimed with its next try already set: the untried ones follow the schedule unaided
    const untried = db.rows.filter((r) => r.last_error === null);
    expect(untried).toHaveLength(20 - started);
    for (const r of untried) expect([r.status, r.next_attempt_at, r.lease_until]).toEqual(['due', BASE + 5 * MIN, BASE + 5 * MIN]);
    expect(mockSentry.events.map((e) => e.ctx.fingerprint)).toContainEqual(['security_notice_claim', 'connect', 'budget_end', '2026-12-10']);
  });

  it('no row starts once the budget is spent', async () => {
    twenty();
    mockSend.mockImplementation(never);
    await timedRun();
    for (const t of at('getUserById')) expect(t).toBeLessThan(NOTICE_RUN_BUDGET_MS);
  });
});

describe('B3 and C-ALERT-FIRST: the alert step is bounded and runs first', () => {
  const sixGroups = () => {
    const codes = ['attempts', 'no_address', 'send_failed'];
    let i = 0;
    for (const kind of ['connect', 'move'] as const)
      for (const c of codes) db.add(kind, `00000000-0000-4000-8000-0000426877${String(i++).padStart(2, '0')}`, USER_A, BASE - 30 * HOUR, { status: 'failed', last_error: c }); // pii-allow-uuid: invented fixture ids
  };

  it('six give-up events, none ever confirmed -> ONE shared 3 s wait: the claim starts by 3 s', async () => {
    sixGroups();
    mockSentry.answer = () => null;
    await timedRun();
    expect(mockSentry.events.filter((e) => e.ctx.level === 'fatal')).toHaveLength(6);
    expect(at(FN.claim.connect)).toEqual([NOTICE_ALERT_CONFIRM_MS]);
    expect(db.calls.filter((c) => c.fn === FN.ack)).toHaveLength(0);
  });

  it('three copies with 1,200 confirmed ids, every ack hangs -> 3 ack calls, one 5 s bound', async () => {
    let i = 0;
    for (const kind of ['connect', 'move', 'account'] as const)
      for (let k = 0; k < 400; k += 1) db.add(kind, `00000000-0000-4000-8000-00004268${String(i++).padStart(4, '0')}`, USER_A, BASE - 30 * HOUR, { status: 'failed', last_error: 'attempts' }); // pii-allow-uuid: invented fixture ids
    db.override[FN.ack] = never;
    await timedRun();
    const acks = db.calls.filter((c) => c.fn === FN.ack);
    expect(acks.map((c) => (c.args as { p_ids: string[] }).p_ids.length)).toEqual([500, 500, 200]);
    expect(at(FN.claim.connect)).toEqual([NOTICE_DB_TIMEOUT_MS]);
  });

  it('a run whose sends hang has already alerted (the alert step is not after the rows)', async () => {
    twenty();
    db.add('move', ID.m1, USER_A, BASE - 30 * HOUR, { status: 'failed', last_error: 'attempts' });
    mockSend.mockImplementation(never);
    await timedRun();
    expect(mockSentry.events.filter((e) => e.ctx.level === 'fatal')).toHaveLength(1);
    expect(db.get(ID.m1).alerted_at).toBe(BASE);
  });
});
