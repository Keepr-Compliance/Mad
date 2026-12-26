/**
 * @jest-environment node
 *
 * BACKLOG-4263 K9: GET /api/cron/cloud-notices and the computer-move notice drain behind it.
 * The service client and sendEmail are mocked at the module boundary; nothing reaches a network.
 *
 * The fake database models the contract of the two functions in
 * supabase/migrations/20261123100000_backlog_4263_one_computer.sql:
 *   - cloud_computer_move_notice_claim (:874-918): 'due' rows older than 2 days -> 'skipped'/'stale'; 'due' rows with
 *     attempts >= 5 -> 'failed'/'attempts'; then claims at most min(p_limit, 50) rows that are 'due', attempts < 5,
 *     not under a live lease and not older than 2 days, ordered by moved_at, id; each claimed row gets attempts + 1
 *     and a 5-minute lease. FOR UPDATE SKIP LOCKED plus the lease mean a row is in at most one claim answer while its
 *     lease runs; the fake's claim runs without an await inside it, so two overlapping drains see each other's leases.
 *   - cloud_computer_move_notice_done (:922-944): updates only when id, attempts and status = 'due' all match; clears
 *     the lease; answers true when one row changed.
 * sendEmail's mock writes the email_delivery_log row the real sendEmail writes (status + metadata).
 *
 * BACKLOG-4268: this is an OLD-DATABASE suite. The fake claim models the claim BEFORE migration 20261210100000
 * (2-day stale skip, 5-attempt cap), and the rpc mock answers PGRST202 for security_notice_gave_up_list, so the shared
 * sender (lib/aiApps/noticeDriver.ts) runs today's behaviour. It is valid only under that label. The rules that hold
 * on both databases (no address -> done('failed'), mail not configured -> 'due') are pinned here too. Date.now() is
 * the fake's clock (the late sentence reads it). The new database's behaviour is __tests__/notice-sender-4268/.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import {
  ADDRESS_A,
  ADDRESS_B,
  MISSING_MOVE_CLAIM,
  MOVE_A,
  MOVE_B,
  MOVE_C,
  USER_A,
  USER_B,
  USER_NOT_FOUND,
  moveClaimRow,
} from './fixtures';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';

type Answer = { data: unknown; error: unknown };

interface NoticeRow {
  id: string;
  user_id: string;
  moved_at: number;
  status: 'due' | 'sent' | 'queued' | 'failed' | 'skipped';
  attempts: number;
  lease_until: number | null;
  last_error: string | null;
}

interface LogRow {
  status: string;
  metadata: Record<string, unknown>;
}

const MIN = 60_000;
const BASE = Date.parse('2026-11-23T09:41:07.123Z');

let now: number;
let notices: NoticeRow[];
let deliveryLog: LogRow[];
let users: Record<string, Answer>;
let calls: Array<[string, ...unknown[]]>;
let tables: string[];
let claimOverride: Answer | null;
let doneThrows: boolean;
/** Control switch: the fake's claim ignores leases (what the database would do without SKIP LOCKED and the lease). */
let fakeIgnoresLease: boolean;
const mockSend = jest.fn();

const iso = (ms: number) => new Date(ms).toISOString().replace('Z', '000+00:00');

function addNotice(id: string, userId: string, movedAt = now): void {
  notices.push({ id, user_id: userId, moved_at: movedAt, status: 'due', attempts: 0, lease_until: null, last_error: null });
}

function claimFn(pLimit: unknown): Answer {
  const live = (n: NoticeRow) => n.lease_until !== null && n.lease_until > now && !fakeIgnoresLease;
  for (const n of notices) {
    if (n.status === 'due' && n.moved_at < now - 2 * 24 * 60 * MIN && !live(n)) Object.assign(n, { status: 'skipped', last_error: 'stale', lease_until: null });
  }
  for (const n of notices) {
    if (n.status === 'due' && n.attempts >= 5 && !live(n)) Object.assign(n, { status: 'failed', last_error: n.last_error ?? 'attempts', lease_until: null });
  }
  const limit = Math.min(Math.max(Number(pLimit) || 0, 0), 50);
  const picked = notices
    .filter((n) => n.status === 'due' && n.attempts < 5 && !live(n) && n.moved_at >= now - 2 * 24 * 60 * MIN)
    .sort((a, b) => a.moved_at - b.moved_at || a.id.localeCompare(b.id))
    .slice(0, limit);
  for (const n of picked) Object.assign(n, { attempts: n.attempts + 1, lease_until: now + 5 * MIN });
  return { data: picked.map((n) => ({ id: n.id, user_id: n.user_id, moved_at: iso(n.moved_at), attempts: n.attempts })), error: null };
}

function doneFn(a: Record<string, unknown>): Answer {
  const n = notices.find((x) => x.id === a.p_id && x.attempts === a.p_attempts && x.status === 'due');
  if (!n) return { data: false, error: null };
  Object.assign(n, { status: a.p_status, last_error: a.p_error === null ? null : String(a.p_error).slice(0, 40), lease_until: null });
  return { data: true, error: null };
}

const mockService = {
  rpc: async (fn: string, args: Record<string, unknown>) => {
    calls.push(['rpc', fn, args]);
    if (fn === 'cloud_computer_move_notice_claim') return claimOverride ?? claimFn(args.p_limit);
    if (fn === 'cloud_computer_move_notice_done') {
      if (doneThrows) throw new Error('connection lost');
      return doneFn(args);
    }
    return { data: null, error: { code: 'PGRST202' } };
  },
  from: (table: string) => {
    tables.push(table);
    const eqs: Array<[string, unknown]> = [];
    let statuses: unknown[] = [];
    const chain = {
      select: () => chain,
      eq: (k: string, v: unknown) => (eqs.push([k, v]), chain),
      in: (_k: string, v: unknown[]) => ((statuses = v), chain),
      limit: async () => {
        if (table !== 'email_delivery_log') return { data: null, error: { code: '42P01' } };
        const field = (r: LogRow, k: string) => (k.startsWith('metadata->>') ? r.metadata[k.slice('metadata->>'.length)] : undefined);
        const data = deliveryLog.filter((r) => statuses.includes(r.status) && eqs.every(([k, v]) => field(r, k) === v)).map((r) => ({ status: r.status }));
        return { data, error: null };
      },
    };
    return chain;
  },
  auth: {
    admin: {
      getUserById: async (id: string) => {
        calls.push(['getUserById', id]);
        return users[id] ?? { data: { user: null }, error: USER_NOT_FOUND };
      },
    },
  },
};

jest.mock('@/lib/supabase/service', () => ({ createServiceClient: () => mockService }));
jest.mock('@/lib/email/send-email', () => ({ sendEmail: (...a: unknown[]) => mockSend(...a) }));

import { GET } from '@/app/api/cron/cloud-notices/route';
import { drainCloudComputerMoveNotices, parseMoveClaimAnswer, CLAIM_LIMIT } from '@/lib/aiApps/cloudNotices';

const SECRET = 'cron-secret-value';
const ORIGINAL_SECRET = process.env.CRON_SECRET;
const ORIGINAL_APP_URL = process.env.NEXT_PUBLIC_APP_URL;

function req(auth: string | null = `Bearer ${SECRET}`): Request {
  return new Request('https://x/api/cron/cloud-notices', { method: 'GET', headers: auth !== null ? { authorization: auth } : {} });
}

const user = (email: string | null): Answer => ({ data: { user: { id: 'u', email } }, error: null });

/** The default send: the provider accepts, and the log row is written as the real sendEmail writes it. */
function sendAccepts(outcome: 'sent' | 'queued' = 'sent') {
  return async (opts: { logMetadata?: Record<string, unknown> }) => {
    calls.push(['send']);
    deliveryLog.push({ status: outcome, metadata: { ...(opts.logMetadata ?? {}) } });
    return { success: true, outcome };
  };
}

const doneCalls = () => calls.filter((c) => c[0] === 'rpc' && c[1] === 'cloud_computer_move_notice_done').map((c) => c[2] as Record<string, unknown>);
const sends = () => mockSend.mock.calls.map((c) => c[0] as Record<string, unknown>);
const statusOf = (id: string) => notices.find((n) => n.id === id)?.status;

async function run(r: Request = req()) {
  const res = await GET(r);
  return { res, body: (await res.json()) as Record<string, unknown> };
}

let logs: unknown[][];

beforeEach(() => {
  now = BASE;
  jest.spyOn(Date, 'now').mockImplementation(() => now);
  notices = [];
  deliveryLog = [];
  users = { [USER_A]: user(ADDRESS_A), [USER_B]: user(ADDRESS_B) };
  calls = [];
  tables = [];
  claimOverride = null;
  doneThrows = false;
  fakeIgnoresLease = false;
  mockSend.mockReset();
  mockSend.mockImplementation(sendAccepts());
  process.env.CRON_SECRET = SECRET;
  process.env.NEXT_PUBLIC_APP_URL = 'https://portal.example.test';
  logs = [];
  for (const level of ['log', 'info', 'warn', 'error'] as const) {
    jest.spyOn(console, level).mockImplementation((...a: unknown[]) => void logs.push(a));
  }
});

afterEach(() => jest.restoreAllMocks());

afterAll(() => {
  if (ORIGINAL_SECRET === undefined) delete process.env.CRON_SECRET;
  else process.env.CRON_SECRET = ORIGINAL_SECRET;
  if (ORIGINAL_APP_URL === undefined) delete process.env.NEXT_PUBLIC_APP_URL;
  else process.env.NEXT_PUBLIC_APP_URL = ORIGINAL_APP_URL;
});

describe('the route', () => {
  it('refuses a request without the cron secret: no database call, no email', async () => {
    const { res } = await run(req(null));
    expect(res.status).toBe(401);
    expect(calls).toEqual([]);
    expect(mockSend).not.toHaveBeenCalled();
  });

  it('answers counts only', async () => {
    addNotice(MOVE_A, USER_A);
    const { res, body } = await run();
    expect(res.status).toBe(200);
    expect(body).toEqual({ move: { claimed: 1, sent: 1, queued: 0, skipped: 0, failed: 0 } });
  });

  it('is scheduled in vercel.json beside the connect-notice cron, on the same schedule (crons run on production only)', () => {
    const cfg = JSON.parse(readFileSync(path.resolve(__dirname, '../../vercel.json'), 'utf8')) as { crons: Array<{ path: string; schedule: string }> };
    const connect = cfg.crons.find((c) => c.path === '/api/cron/ai-app-notices');
    const mine = cfg.crons.filter((c) => c.path === '/api/cron/cloud-notices');
    expect(mine).toHaveLength(1);
    expect(mine[0].schedule).toBe(connect?.schedule);
  });
});

describe('property 1: one email per event, done only after the provider accepted it', () => {
  it('two moves of the same person -> two emails and two sent rows', async () => {
    addNotice(MOVE_A, USER_A, now - 2 * MIN);
    addNotice(MOVE_B, USER_A, now - MIN);
    const { body } = await run();
    expect(body).toEqual({ move: { claimed: 2, sent: 2, queued: 0, skipped: 0, failed: 0 } });
    expect(sends().map((s) => s.to)).toEqual([ADDRESS_A, ADDRESS_A]);
    expect(sends().map((s) => (s.logMetadata as Record<string, unknown>).notice_id)).toEqual([MOVE_A, MOVE_B]);
    expect([statusOf(MOVE_A), statusOf(MOVE_B)]).toEqual(['sent', 'sent']);
  });

  it('three moves of two people -> three emails', async () => {
    addNotice(MOVE_A, USER_A, now - 3 * MIN);
    addNotice(MOVE_B, USER_B, now - 2 * MIN);
    addNotice(MOVE_C, USER_A, now - MIN);
    await run();
    expect(sends().map((s) => s.to)).toEqual([ADDRESS_A, ADDRESS_B, ADDRESS_A]);
  });

  it('done is called after the send, with the claimed attempts', async () => {
    addNotice(MOVE_A, USER_A);
    await run();
    const order = calls.map((c) => (c[0] === 'send' ? 'send' : c[0] === 'rpc' ? String(c[1]) : String(c[0])));
    expect(order).toEqual(['security_notice_gave_up_list', 'cloud_computer_move_notice_claim', 'getUserById', 'send', 'cloud_computer_move_notice_done']);
    expect(doneCalls()).toEqual([{ p_id: MOVE_A, p_attempts: 1, p_status: 'sent', p_error: null }]);
  });

  it('a failed send is not marked done: the row stays due, and the next run after the lease sends it', async () => {
    addNotice(MOVE_A, USER_A);
    mockSend.mockImplementationOnce(async () => (calls.push(['send']), { success: false, outcome: 'failed' }));
    await run();
    expect(statusOf(MOVE_A)).toBe('due');
    expect(doneCalls()).toEqual([{ p_id: MOVE_A, p_attempts: 1, p_status: 'due', p_error: 'send_failed' }]);
    await run();
    expect(mockSend).toHaveBeenCalledTimes(2);
    expect(statusOf(MOVE_A)).toBe('sent');
  });

  it('a send that throws is not marked done', async () => {
    addNotice(MOVE_A, USER_A);
    mockSend.mockImplementationOnce(async () => {
      throw new Error('provider down');
    });
    await run();
    expect(statusOf(MOVE_A)).toBe('due');
    expect(doneCalls()[0]).toMatchObject({ p_status: 'due', p_error: 'send_threw' });
  });

  it('five failed sends -> the claim marks the row failed and no sixth send happens', async () => {
    addNotice(MOVE_A, USER_A);
    mockSend.mockImplementation(async () => ({ success: false, outcome: 'failed' }));
    for (let i = 0; i < 6; i += 1) await run();
    expect(mockSend).toHaveBeenCalledTimes(5);
    expect(statusOf(MOVE_A)).toBe('failed');
  });

  it('a queued send is recorded as queued', async () => {
    addNotice(MOVE_A, USER_A);
    mockSend.mockImplementation(sendAccepts('queued'));
    await run();
    expect(statusOf(MOVE_A)).toBe('queued');
  });

  it('mail not configured -> due with a fixed code (retried, BACKLOG-4268)', async () => {
    addNotice(MOVE_A, USER_A);
    mockSend.mockImplementation(async () => ({ success: false, outcome: 'skipped' }));
    await run();
    expect(doneCalls()).toEqual([{ p_id: MOVE_A, p_attempts: 1, p_status: 'due', p_error: 'email_not_configured' }]);
  });
});

describe('property 2: the email carries nothing beyond the move time', () => {
  it('subject, html, text and every send argument hold none of the row ids or the attempt count', async () => {
    addNotice(MOVE_A, USER_A);
    await run();
    const s = sends()[0];
    expect(Object.keys(s).sort()).toEqual(['emailType', 'html', 'logMetadata', 'subject', 'text', 'to']);
    expect(s.emailType).toBe('other');
    expect(s.logMetadata).toEqual({ kind: 'cloud_computer_moved', notice_id: MOVE_A });
    for (const part of [s.subject, s.html, s.text, s.to] as string[]) {
      for (const field of [MOVE_A, USER_A, MOVE_A.slice(-12), USER_A.slice(-12)]) expect(part).not.toContain(field);
    }
    expect(s.subject).toBe(PENDING_WORDING.move_email_subject.text);
    expect(s.text).toContain('23 November 2026 at 09:41 UTC');
  });

  it('the text part is exactly the subject, the four lines and the support link', async () => {
    addNotice(MOVE_A, USER_A);
    await run();
    expect(sends()[0].text).toBe(
      [
        PENDING_WORDING.move_email_subject.text,
        '',
        PENDING_WORDING.move_email_moved.text.replace('{when}', '23 November 2026 at 09:41 UTC'),
        '',
        PENDING_WORDING.move_email_if_you.text,
        '',
        PENDING_WORDING.move_email_if_not_you.text,
        '',
        PENDING_WORDING.move_email_nothing_deleted.text,
        '',
        'Contact support: https://portal.example.test/support/new',
        '',
      ].join('\n')
    );
  });
});

describe('property 3: the address comes only from the account', () => {
  it('looks up the row user_id and sends to that account address', async () => {
    addNotice(MOVE_A, USER_B);
    await run();
    expect(calls.filter((c) => c[0] === 'getUserById')).toEqual([['getUserById', USER_B]]);
    expect(sends().map((s) => s.to)).toEqual([ADDRESS_B]);
  });

  it('no user -> failed with no_address (given up at once, BACKLOG-4268), no email', async () => {
    addNotice(MOVE_A, '00000000-0000-4000-8000-0000426391ff'); // pii-allow-uuid: invented fixture id
    await run();
    expect(mockSend).not.toHaveBeenCalled();
    expect(doneCalls()).toEqual([{ p_id: MOVE_A, p_attempts: 1, p_status: 'failed', p_error: 'no_address' }]);
  });

  it('an account without an address -> failed with no_address, no email', async () => {
    users[USER_A] = user(null);
    addNotice(MOVE_A, USER_A);
    await run();
    expect(mockSend).not.toHaveBeenCalled();
    expect(statusOf(MOVE_A)).toBe('failed');
  });

  it('a lookup error leaves the row due', async () => {
    users[USER_A] = { data: { user: null }, error: { status: 500, code: 'unexpected_failure' } };
    addNotice(MOVE_A, USER_A);
    await run();
    expect(mockSend).not.toHaveBeenCalled();
    expect(doneCalls()[0]).toMatchObject({ p_status: 'due', p_error: 'user_lookup_failed' });
  });
});

describe('property 5: two overlapping runs send each notice once', () => {
  it('two drains started together -> one email per notice', async () => {
    addNotice(MOVE_A, USER_A, now - 2 * MIN);
    addNotice(MOVE_B, USER_B, now - MIN);
    const [a, b] = await Promise.all([drainCloudComputerMoveNotices(), drainCloudComputerMoveNotices()]);
    expect(a.claimed + b.claimed).toBe(2);
    expect(mockSend).toHaveBeenCalledTimes(2);
    expect(sends().map((s) => (s.logMetadata as Record<string, unknown>).notice_id).sort()).toEqual([MOVE_A, MOVE_B].sort());
  });
});

describe('property 6: a crash between send and done', () => {
  it('the next run after the lease finds the delivery-log row and records it without a second email', async () => {
    addNotice(MOVE_A, USER_A);
    doneThrows = true;
    await run();
    expect(mockSend).toHaveBeenCalledTimes(1);
    expect(statusOf(MOVE_A)).toBe('due');
    doneThrows = false;
    await run(); // lease still live: nothing claimed
    expect(mockSend).toHaveBeenCalledTimes(1);
    now += 5 * MIN + 1;
    await run();
    expect(mockSend).toHaveBeenCalledTimes(1);
    expect(statusOf(MOVE_A)).toBe('sent');
    expect(doneCalls().at(-1)).toEqual({ p_id: MOVE_A, p_attempts: 2, p_status: 'sent', p_error: null });
  });

  it('a send that ended queued, then a crash before done: the next run records queued without a second email', async () => {
    addNotice(MOVE_A, USER_A);
    mockSend.mockImplementation(sendAccepts('queued')); // the log row is written with status 'queued'
    doneThrows = true;
    await run();
    expect(mockSend).toHaveBeenCalledTimes(1);
    expect(statusOf(MOVE_A)).toBe('due');
    expect(deliveryLog.map((r) => r.status)).toEqual(['queued']);
    doneThrows = false;
    now += 5 * MIN + 1;
    await run();
    expect(mockSend).toHaveBeenCalledTimes(1);
    expect(statusOf(MOVE_A)).toBe('queued');
    expect(doneCalls().at(-1)).toEqual({ p_id: MOVE_A, p_attempts: 2, p_status: 'queued', p_error: null });
  });

  it('a connect-notice log row for the same id does not count as an earlier send', async () => {
    addNotice(MOVE_A, USER_A);
    deliveryLog.push({ status: 'sent', metadata: { kind: 'ai_app_connected', notice_id: MOVE_A } });
    await run();
    expect(mockSend).toHaveBeenCalledTimes(1);
  });

  it('a delivery-log read error leaves the row due and sends nothing', async () => {
    addNotice(MOVE_A, USER_A);
    const from = mockService.from;
    mockService.from = () => {
      const chain = { select: () => chain, eq: () => chain, in: () => chain, limit: async () => ({ data: null, error: { code: '500' } }) };
      return chain as never;
    };
    try {
      await run();
    } finally {
      mockService.from = from;
    }
    expect(mockSend).not.toHaveBeenCalled();
    expect(doneCalls()[0]).toMatchObject({ p_status: 'due', p_error: 'delivery_log_read_failed' });
  });
});

describe('the claim contract and the job scope', () => {
  it('rows older than two days are skipped by the claim, without an email', async () => {
    addNotice(MOVE_A, USER_A, now - 2 * 24 * 60 * MIN - 1);
    await run();
    expect(mockSend).not.toHaveBeenCalled();
    expect(statusOf(MOVE_A)).toBe('skipped');
  });

  it('calls only the give-up list and the two move functions, and reads only email_delivery_log (no todo or call-log reads)', async () => {
    addNotice(MOVE_A, USER_A);
    addNotice(MOVE_B, USER_B);
    await run();
    const rpcs = new Set(calls.filter((c) => c[0] === 'rpc').map((c) => c[1]));
    expect([...rpcs].sort()).toEqual(['cloud_computer_move_notice_claim', 'cloud_computer_move_notice_done', 'security_notice_gave_up_list']);
    expect([...new Set(tables)]).toEqual(['email_delivery_log']);
  });

  it('asks for CLAIM_LIMIT rows', async () => {
    await run();
    expect(calls[0]).toEqual(['rpc', 'security_notice_gave_up_list', undefined]);
    expect(calls[1]).toEqual(['rpc', 'cloud_computer_move_notice_claim', { p_limit: CLAIM_LIMIT }]);
  });

  it('a missing claim function -> nothing sent, a fixed code logged', async () => {
    claimOverride = { data: null, error: MISSING_MOVE_CLAIM };
    const { body } = await run();
    expect(body).toEqual({ move: { claimed: 0, sent: 0, queued: 0, skipped: 0, failed: 0 } });
    expect(logs.some((l) => l[0] === '[cron/cloud-notices] move_claim_missing_function')).toBe(true);
  });

  it.each([
    ['an extra key', [{ ...moveClaimRow(), provider: 'anthropic' }]],
    ['a missing key', [{ id: MOVE_A, user_id: USER_A, attempts: 1 }]],
    ['attempts 0', [moveClaimRow({ attempts: 0 })]],
    ['a bad time', [moveClaimRow({ moved_at: 'yesterday' })]],
    ['a bad id', [moveClaimRow({ id: 'x' })]],
    ['not an array', { id: MOVE_A }],
    ['too many rows', Array.from({ length: CLAIM_LIMIT + 1 }, () => moveClaimRow())],
  ])('an answer with %s is refused whole and nothing is sent', async (_l, data) => {
    claimOverride = { data, error: null };
    await run();
    expect(mockSend).not.toHaveBeenCalled();
    expect(parseMoveClaimAnswer(data)).toBeNull();
  });

  it('the transcribed answer shape is accepted', () => {
    expect(parseMoveClaimAnswer([moveClaimRow(), moveClaimRow({ id: MOVE_B, user_id: USER_B, attempts: 3 })])).toHaveLength(2);
  });

  it('logs carry no address and no id', async () => {
    addNotice(MOVE_A, USER_A);
    mockSend.mockImplementation(async () => ({ success: false, outcome: 'failed' }));
    await run();
    const text = JSON.stringify(logs);
    for (const v of [ADDRESS_A, MOVE_A, USER_A]) expect(text).not.toContain(v);
  });
});
