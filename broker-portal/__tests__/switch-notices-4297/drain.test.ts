/**
 * @jest-environment node
 *
 * BACKLOG-4297: GET /api/cron/ai-connection-notices, the e-mail about a change of the AI app connections switch.
 * sendEmail and '@sentry/nextjs' are recording mocks; nothing reaches a network.
 *
 * The fake database is the one of ../notice-sender-4268/fixtures.ts (its connect copy): migration 20270109100000 takes
 * its claim, done, give-up list and acknowledgement from the same texts (supabase/tests/backlog-4297-notices/migration.py
 * asserts their md5), so lease, retry and give-up behave the same. Only the claim answer differs: SHAPE below is
 * transcribed from the KEYS:claim statement of 20270109100000 and compared with it in the contract test.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { ADDRESS_A, ADDRESS_B, BASE, FN, HOUR, ID, MIN, USER_A, USER_B, iso, makeFakeDb, missingFunction, userAnswer, type FakeDb } from '../notice-sender-4268/fixtures';
import { makeSentryFake } from '../notice-sender-4268/sentryFake';

let db: FakeDb;
const mockSentry = makeSentryFake();
const mockSend = jest.fn();

jest.mock('@/lib/supabase/service', () => ({ createServiceClient: () => db.service }));
jest.mock('@/lib/email/send-email', () => ({ sendEmail: (...a: unknown[]) => mockSend(...a) }));
jest.mock('@sentry/nextjs', () => {
  const call = (k: string) => (...a: unknown[]) => (mockSentry.module[k] as (...x: unknown[]) => unknown)(...a);
  return { captureMessage: call('captureMessage'), captureException: call('captureException'), addBreadcrumb: call('addBreadcrumb'), getClient: call('getClient'), flush: call('flush') };
});

import { GET } from '@/app/api/cron/ai-connection-notices/route';
import {
  CHANGES_CLAIM_KEYS,
  CHANGER_KEYS,
  CLAIM_KEYS,
  CLAIM_LIMIT,
  SWITCH_CLAIM_FN,
  SWITCH_DONE_FN,
  SWITCH_GAVE_UP_ACK_FN,
  SWITCH_GAVE_UP_LIST_FN,
  ANSWER_KEYS,
  parseSwitchClaimAnswer,
  parseSwitchGaveUpList,
} from '@/lib/aiApps/switchNotices';

const MIGRATION = readFileSync(path.resolve(__dirname, '../../../supabase/migrations/20270109100000_backlog_4297_ai_connections_notices.sql'), 'utf8');
const SECRET = 'cron-secret-value';
type Rpc = (fn: string, args?: Record<string, unknown>) => Promise<{ data: unknown; error: unknown }>;

/** What the claim says about gaps. */
let late = 0;
let missing = 0;
/** What each fake notice is about, by notice id. */
let about: Record<string, { enabled: boolean; organization_name: string; changed_by: Record<string, string | null> | null; switch?: 'changes' }>;
const BY = { email: 'avery@example.test', name: 'Avery Example' };
const change = (id: string, user: string, enabled: boolean, at = BASE - MIN, by: typeof BY | null = BY) => {
  about[id] = { enabled, organization_name: 'Example realty', changed_by: by };
  return db.add('connect', id, user, at);
};

/**
 * The same about the changes switch. Its extra key is transcribed from the reviewed claim text (BACKLOG-4297, pm_comments 523651c8, M3):
 *   || CASE WHEN a.switch_kind = 'changes' THEN jsonb_build_object('switch', 'changes') ELSE '{}'::jsonb END
 */
const changesChange = (id: string, user: string, enabled: boolean, at = BASE - MIN) => {
  change(id, user, enabled, at);
  about[id].switch = 'changes';
};

const run = async () => (await GET(new Request('https://x/api/cron/ai-connection-notices', { headers: { authorization: `Bearer ${SECRET}` } }))).json();
const sends = () => mockSend.mock.calls.map((c) => c[0] as { to: string; subject: string; text: string; html: string; logMetadata: Record<string, unknown> });
const named = (fn: string) => db.calls.filter((c) => c.fn === fn);

let logs: unknown[][];
beforeEach(() => {
  db = makeFakeDb();
  about = {};
  late = 0;
  missing = 0;
  const rpc = (db.service as { rpc: Rpc }).rpc;
  db.override[SWITCH_CLAIM_FN] = async (a) => {
    const r = await rpc(FN.claim.connect, a);
    const rows = r.data as Array<{ id: string; user_id: string; connected_at: string; attempts: number }>;
    const notices = rows.map((x) => ({ id: x.id, user_id: x.user_id, changed_at: x.connected_at, attempts: x.attempts, ...about[x.id] }));
    return { data: { notices, backstop_queued: late, changes_without_notices: missing }, error: null };
  };
  db.override[SWITCH_DONE_FN] = (a) => rpc(FN.done.connect, a);
  db.override[SWITCH_GAVE_UP_LIST_FN] = async () => ({ data: ((await rpc(FN.list)).data as { connect: unknown[] }).connect, error: null });
  db.override[SWITCH_GAVE_UP_ACK_FN] = (a) => rpc(FN.ack, a);
  db.users[USER_A] = userAnswer(ADDRESS_A);
  db.users[USER_B] = userAnswer(ADDRESS_B);
  mockSentry.reset();
  mockSend.mockReset();
  mockSend.mockImplementation(async (p: { logMetadata?: Record<string, unknown> }) => {
    db.log.push({ status: 'sent', metadata: { ...(p.logMetadata ?? {}) } });
    return { success: true, outcome: 'sent' };
  });
  process.env.CRON_SECRET = SECRET;
  process.env.NEXT_PUBLIC_APP_URL = 'https://portal.example.test';
  jest.spyOn(Date, 'now').mockImplementation(() => db.now);
  logs = [];
  for (const level of ['log', 'info', 'warn', 'error'] as const) jest.spyOn(console, level).mockImplementation((...a: unknown[]) => void logs.push(a));
});
afterEach(() => jest.restoreAllMocks());

describe('one e-mail per change and person', () => {
  it('one change, two admins (one of them made it) -> one e-mail each', async () => {
    change(ID.c1, USER_A, false);
    change(ID.c2, USER_B, false);
    expect(await run()).toEqual({ claimed: 2, sent: 2, queued: 0, skipped: 0, failed: 0, backstopQueued: 0, changesWithoutNotices: 0 });
    expect(sends().map((s) => s.to)).toEqual([ADDRESS_A, ADDRESS_B]);
    expect(sends().map((s) => s.logMetadata)).toEqual([ID.c1, ID.c2].map((notice_id) => ({ kind: 'ai_connections_switched', notice_id })));
  });

  it('off, then on a second later -> two e-mails to the same person, each about its own change', async () => {
    change(ID.c1, USER_A, false, BASE - 2000);
    change(ID.c2, USER_A, true, BASE - 1000);
    await run();
    expect(sends().map((s) => [s.to, s.subject])).toEqual([
      [ADDRESS_A, 'AI app connections were turned off for your brokerage'],
      [ADDRESS_A, 'AI app connections were turned on for your brokerage'],
    ]);
  });

  it('rows go out in the order of the claim answer (the database takes turns between brokerages)', async () => {
    change(ID.c1, USER_A, false, BASE - 3000);
    change(ID.c2, USER_B, false, BASE - 1000);
    const claim = db.override[SWITCH_CLAIM_FN];
    db.override[SWITCH_CLAIM_FN] = async (a) => {
      const r = (await claim(a)) as { data: { notices: unknown[] }; error: null };
      return { ...r, data: { ...r.data, notices: [...r.data.notices].reverse() } };
    };
    await run();
    expect(sends().map((s) => s.to)).toEqual([ADDRESS_B, ADDRESS_A]);
  });

  it('names the person the notice holds, with the account address', async () => {
    change(ID.c1, USER_A, false);
    await run();
    expect(sends()[0].text).toContain(', Avery Example (avery@example.test) turned off AI app connections for Example realty.');
  });

  it('a second run sends nothing more', async () => {
    change(ID.c1, USER_A, false);
    await run();
    db.now += 24 * HOUR;
    expect(await run()).toEqual({ claimed: 0, sent: 0, queued: 0, skipped: 0, failed: 0, backstopQueued: 0, changesWithoutNotices: 0 });
    expect(mockSend).toHaveBeenCalledTimes(1);
  });
});

describe('two switches, one job', () => {
  it('a batch with both kinds, off and on -> each e-mail is about its own switch', async () => {
    change(ID.c1, USER_A, false, BASE - 4000);
    changesChange(ID.c2, USER_A, false, BASE - 3000);
    changesChange(ID.c3, USER_A, true, BASE - 2000);
    expect(await run()).toEqual({ claimed: 3, sent: 3, queued: 0, skipped: 0, failed: 0, backstopQueued: 0, changesWithoutNotices: 0 });
    expect(sends().map((s) => s.subject)).toEqual([
      'AI app connections were turned off for your brokerage',
      'Changes by AI apps were turned off for your brokerage',
      'Changes by AI apps were turned on for your brokerage',
    ]);
    expect(sends()[1].text).toContain(', Avery Example (avery@example.test) turned off changes by AI apps for Example realty.');
    expect(mockSentry.events).toEqual([]);
  });
});

describe('a failed send is retried and never doubled', () => {
  it('fails once, is not due before its next try, is sent then, once', async () => {
    change(ID.c1, USER_A, false);
    mockSend.mockImplementationOnce(async () => ({ success: false, outcome: 'failed', errorStatus: 400 }));
    expect((await run()).failed).toBe(1);
    expect([db.get(ID.c1).status, db.get(ID.c1).last_error]).toEqual(['due', 'send_failed']);
    expect((await run()).claimed).toBe(0);
    db.now += 5 * MIN;
    expect((await run()).sent).toBe(1);
    db.now += HOUR;
    await run();
    expect(mockSend).toHaveBeenCalledTimes(2);
    expect(db.get(ID.c1).status).toBe('sent');
  });

  it('sent, but the run died before recording it -> the next claim records it and does not send again', async () => {
    change(ID.c1, USER_A, false);
    const real = db.override[SWITCH_DONE_FN];
    db.override[SWITCH_DONE_FN] = () => {
      throw new Error('gone');
    };
    await run();
    expect(db.get(ID.c1).status).toBe('due');
    db.override[SWITCH_DONE_FN] = real;
    db.now += 10 * MIN;
    expect((await run()).sent).toBe(1);
    expect(mockSend).toHaveBeenCalledTimes(1);
    expect(db.get(ID.c1).status).toBe('sent');
  });
});

describe('giving up uses this copy\'s own list and acknowledgement', () => {
  it('alerts with the kind and code only, acknowledges, never calls the shared pair by itself', async () => {
    change(ID.c1, USER_A, false, BASE - 30 * HOUR);
    Object.assign(db.get(ID.c1), { status: 'failed', last_error: 'attempts' });
    await run();
    expect(mockSentry.events.map((e) => [e.message, e.ctx.level])).toEqual([['security notice gave up: switch attempts', 'fatal']]);
    expect(named(SWITCH_GAVE_UP_LIST_FN)).toHaveLength(1);
    expect(named(SWITCH_GAVE_UP_ACK_FN).map((c) => c.args)).toEqual([{ p_ids: [ID.c1] }]);
    expect(db.get(ID.c1).alerted_at).toBe(BASE);
  });
});

describe('changes without a notice', () => {
  const GAP = ['security_notice_claim', 'switch', 'changes_without_notices', '2026-12-10'];
  const line = (code: string) => logs.filter((l) => l[0] === `[cron/ai-connection-notices] ${code}`);

  it('some still have none -> one error signal per run, both counts in the log and the answer, the e-mails still go out', async () => {
    change(ID.c1, USER_A, false);
    late = 3;
    missing = 2;
    expect(await run()).toEqual({ claimed: 1, sent: 1, queued: 0, skipped: 0, failed: 0, backstopQueued: 3, changesWithoutNotices: 2 });
    expect(mockSentry.events.map((e) => [e.ctx.level, e.ctx.fingerprint])).toEqual([['error', GAP]]);
    expect([line('backstop_queued'), line('changes_without_notices')]).toEqual([[['[cron/ai-connection-notices] backstop_queued', 3]], [['[cron/ai-connection-notices] changes_without_notices', 2]]]);
    await run();
    expect(mockSentry.events).toHaveLength(2);
  });

  it('the claim queued what was missing -> logged, no signal', async () => {
    late = 1;
    await run();
    expect(mockSentry.events).toEqual([]);
    expect(line('backstop_queued')).toHaveLength(1);
  });

  it('nothing missing -> nothing logged, nothing signalled', async () => {
    await run();
    expect([logs, mockSentry.events]).toEqual([[], []]);
  });

  it('the signal carries a fixed code only', async () => {
    missing = 1;
    await run();
    expect(mockSentry.events.map((e) => [e.message, e.ctx.tags, e.ctx.extra])).toEqual([
      ['security notice claim: switch changes_without_notices', { notice_signal: 'claim', notice_kind: 'switch', notice_code: 'changes_without_notices' }, undefined],
    ]);
  });
});

describe('before the migration is applied', () => {
  it('nothing is sent; the missing claim is signalled', async () => {
    for (const fn of [SWITCH_CLAIM_FN, SWITCH_GAVE_UP_LIST_FN]) db.override[fn] = () => ({ data: null, error: missingFunction(fn) });
    expect(await run()).toEqual({ claimed: 0, sent: 0, queued: 0, skipped: 0, failed: 0 });
    expect(mockSentry.events.map((e) => e.ctx.fingerprint)).toEqual([['security_notice_claim', 'switch', 'claim_missing_function', '2026-12-10']]);
  });
});

describe('nothing personal in a log line or signal', () => {
  it('sent, failed and refused rows', async () => {
    change(ID.c1, USER_A, false);
    mockSend.mockImplementation(async () => ({ success: false, outcome: 'failed', errorStatus: 503 }));
    await run();
    db.override[SWITCH_CLAIM_FN] = () => ({ data: { notices: [{ id: ID.c1, changed_by: BY }], backstop_queued: 0, changes_without_notices: 0 }, error: null });
    await run();
    const out = JSON.stringify([logs, mockSentry.events.map((e) => [e.message, e.ctx])]);
    expect(logs.length).toBeGreaterThan(1);
    for (const secret of [ADDRESS_A, USER_A, ID.c1, 'Avery', 'avery@example.test', 'Example realty', 'turned off']) expect(out).not.toContain(secret);
  });
});

describe('the contract with migration 20270109100000', () => {
  const answer = (notices: unknown, over = {}) => ({ notices, backstop_queued: 0, changes_without_notices: 0, ...over });
  const SHAPE = { id: ID.c1, user_id: USER_A, changed_at: iso(BASE), attempts: 1, enabled: false, organization_name: 'Example realty', changed_by: BY };

  it('the claim answers exactly the keys the parser accepts', () => {
    const start = MIGRATION.indexOf("SELECT coalesce(jsonb_agg(jsonb_build_object('id', u.id");
    const keys = MIGRATION.slice(start, MIGRATION.indexOf('/*KEYS:claim*/', start));
    const [outer, inner] = keys.split('jsonb_build_object(').slice(1);
    const names = (s: string) => Array.from(s.matchAll(/'(\w+)', (?:[uaop]\.|CASE)/g), (m) => m[1]).sort();
    expect(names(outer)).toEqual(CLAIM_KEYS);
    expect(names(inner)).toEqual(CHANGER_KEYS);
    expect(Object.keys(SHAPE).sort()).toEqual(CLAIM_KEYS);
  });

  it('names the functions the sender calls, for the service role only', () => {
    for (const fn of [SWITCH_CLAIM_FN, SWITCH_DONE_FN, SWITCH_GAVE_UP_LIST_FN, SWITCH_GAVE_UP_ACK_FN]) {
      expect(MIGRATION.match(new RegExp(`^GRANT EXECUTE ON FUNCTION public\\.${fn}\\(.*\\) TO (.*);$`, 'm'))?.[1]).toBe('service_role');
    }
  });

  it.each<[string, unknown, boolean]>([
    ['the shape', SHAPE, true],
    ['no changer', { ...SHAPE, changed_by: null }, true],
    ['a changer without a name or address', { ...SHAPE, changed_by: { email: null, name: null } }, true],
    ['one more key', { ...SHAPE, organization_id: USER_A }, false],
    ['one key missing', { ...SHAPE, enabled: undefined }, false],
    ['a changer with one more key', { ...SHAPE, changed_by: { ...BY, id: USER_A } }, false],
    ['enabled as text', { ...SHAPE, enabled: 'false' }, false],
    ['an unreadable time', { ...SHAPE, changed_at: 'x' }, false],
    ['attempts 0', { ...SHAPE, attempts: 0 }, false],
    ['the changes switch', { ...SHAPE, switch: 'changes' }, true],
    ['the changes switch, one more key', { ...SHAPE, switch: 'changes', organization_id: USER_A }, false],
    ['the changes switch, one key missing', { ...SHAPE, switch: 'changes', enabled: undefined }, false],
    ...['connections', 'Changes', 'changes ', '', null, true].map((v): [string, unknown, boolean] => [`switch ${JSON.stringify(v)}`, { ...SHAPE, switch: v }, false]),
  ])('claim answer: %s', (_l, row, ok) => expect(parseSwitchClaimAnswer(answer([row])) !== null).toBe(ok));

  it('the keys of a changes notice are the seven of the migration and `switch`', () => {
    expect(CHANGES_CLAIM_KEYS).toEqual(['attempts', 'changed_at', 'changed_by', 'enabled', 'id', 'organization_name', 'switch', 'user_id']);
  });

  it('the answer around the rows: exactly the three keys the migration writes, counts of 0 or more', () => {
    const end = MIGRATION.indexOf('/*KEYS:answer*/');
    const line = MIGRATION.slice(MIGRATION.lastIndexOf('RETURN jsonb_build_object(', end), end);
    expect(Array.from(line.matchAll(/'(\w+)', v_/g), (m) => m[1]).sort()).toEqual(ANSWER_KEYS);
    expect(parseSwitchClaimAnswer(answer([]))).toEqual([]);
    for (const bad of [[], [SHAPE], null, answer({}), answer([], { more: 1 }), answer([], { backstop_queued: -1 }), answer([], { changes_without_notices: null }), answer([], { changes_without_notices: 1.5 })]) {
      expect(parseSwitchClaimAnswer(bad)).toBeNull();
    }
  });

  it('more rows than asked for are refused', () => {
    expect(parseSwitchClaimAnswer(answer(Array(CLAIM_LIMIT).fill(SHAPE)))).toHaveLength(CLAIM_LIMIT);
    expect(parseSwitchClaimAnswer(answer(Array(CLAIM_LIMIT + 1).fill(SHAPE)))).toBeNull();
  });

  it('the give-up list: grouped per code; the shared list\'s object is not accepted', () => {
    expect(parseSwitchGaveUpList([{ id: ID.c1, code: 'attempts' }, { id: ID.c2, code: 'attempts' }, { id: ID.c3, code: 'no_address' }])).toEqual([
      { kind: 'switch', code: 'attempts', ids: [ID.c1, ID.c2] },
      { kind: 'switch', code: 'no_address', ids: [ID.c3] },
    ]);
    for (const bad of [{ connect: [], move: [], account: [] }, [{ id: ID.c1 }], [{ id: 'x', code: 'attempts' }], [{ id: ID.c1, code: 'x'.repeat(41) }], Array(501).fill({ id: ID.c1, code: 'a' })]) {
      expect(parseSwitchGaveUpList(bad)).toBeNull();
    }
  });
});
