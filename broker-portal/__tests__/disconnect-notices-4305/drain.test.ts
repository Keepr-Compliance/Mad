/**
 * @jest-environment node
 *
 * BACKLOG-4305: GET /api/cron/ai-disconnect-notices, the e-mails after an admin ended every AI app connection.
 * sendEmail, the service client and '@sentry/nextjs' are recording mocks, and any network connection fails the suite.
 *
 * The fake database is the one of ../notice-sender-4268/fixtures.ts (its connect copy): migration 20270110100000 takes its
 * lease, retry and give-up rules from the same texts. Only the claim answer differs: SHAPE below is transcribed from the
 * KEYS:claim statement of 20270110100000 and compared with it in the contract test.
 */

import http from 'node:http';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { ADDRESS_A, ADDRESS_B, BASE, FN, HOUR, ID, MIN, USER_A, USER_B, iso, makeFakeDb, missingFunction, userAnswer, type FakeDb } from '../notice-sender-4268/fixtures';
import { makeSentryFake } from '../notice-sender-4268/sentryFake';
import { forbidNetwork } from './noNetwork';

let db: FakeDb;
const mockSentry = makeSentryFake();
const mockSend = jest.fn();

jest.mock('@/lib/supabase/service', () => ({ createServiceClient: () => db.service }));
jest.mock('@/lib/email/send-email', () => ({ sendEmail: (...a: unknown[]) => mockSend(...a) }));
jest.mock('@sentry/nextjs', () => {
  const call = (k: string) => (...a: unknown[]) => (mockSentry.module[k] as (...x: unknown[]) => unknown)(...a);
  return { captureMessage: call('captureMessage'), captureException: call('captureException'), addBreadcrumb: call('addBreadcrumb'), getClient: call('getClient'), flush: call('flush') };
});

import { GET } from '@/app/api/cron/ai-disconnect-notices/route';
import { GET as switchGET } from '@/app/api/cron/ai-connection-notices/route';
import {
  ANSWER_KEYS,
  CLAIM_KEYS,
  CLAIM_LIMIT,
  DISCONNECT_CLAIM_FN,
  DISCONNECT_DONE_FN,
  DISCONNECT_GAVE_UP_ACK_FN,
  DISCONNECT_GAVE_UP_LIST_FN,
  DONE_BY_KEYS,
  parseDisconnectClaimAnswer,
  parseDisconnectGaveUpList,
} from '@/lib/aiApps/disconnectNotices';
import { SWITCH_CLAIM_FN, SWITCH_DONE_FN, SWITCH_GAVE_UP_LIST_FN } from '@/lib/aiApps/switchNotices';

const network = forbidNetwork();
const migration = () => readFileSync(path.resolve(__dirname, '../../../supabase/migrations/20270110100000_backlog_4305_disconnect_org_ai_apps.sql'), 'utf8');
const SECRET = 'cron-secret-value';
type Rpc = (fn: string, args?: Record<string, unknown>) => Promise<{ data: unknown; error: unknown }>;
type About = Record<string, unknown>;

const BY = { email: 'avery@example.test', name: 'Avery Example' };
const ADMIN_ROW = { is_admin: true, lost_apps: false, connections_ended: 9, people_affected: 8, connections_on: true, organization_name: 'Example realty', done_by: BY };
const PERSON_ROW = { ...ADMIN_ROW, is_admin: false, lost_apps: true, done_by: null };

/** What the claim says about gaps. */
let late = 0;
let missing = 0;
let about: Record<string, About>;
const notice = (id: string, user: string, what: About = ADMIN_ROW, at = BASE - MIN) => {
  about[id] = what;
  return db.add('connect', id, user, at);
};

const get = (route: typeof GET, name: string, authorization = `Bearer ${SECRET}`) => route(new Request(`https://x/api/cron/${name}`, { headers: { authorization } }));
const run = async () => (await get(GET, 'ai-disconnect-notices')).json();
const sends = () => mockSend.mock.calls.map((c) => c[0] as { to: string; subject: string; text: string; html: string; logMetadata: Record<string, unknown> });
const named = (fn: string) => db.calls.filter((c) => c.fn === fn);
const EMPTY = { claimed: 0, sent: 0, queued: 0, skipped: 0, failed: 0 };
const COUNTS = { ...EMPTY, backstopQueued: 0, eventsWithoutNotices: 0 };

let logs: unknown[][];
beforeEach(() => {
  db = makeFakeDb();
  about = {};
  late = 0;
  missing = 0;
  const rpc = (db.service as { rpc: Rpc }).rpc;
  db.override[DISCONNECT_CLAIM_FN] = async (a) => {
    const rows = (await rpc(FN.claim.connect, a)).data as Array<{ id: string; user_id: string; connected_at: string; attempts: number }>;
    const notices = rows.map((x) => ({ id: x.id, user_id: x.user_id, done_at: x.connected_at, attempts: x.attempts, ...about[x.id] }));
    return { data: { notices, backstop_queued: late, events_without_notices: missing }, error: null };
  };
  db.override[DISCONNECT_DONE_FN] = (a) => rpc(FN.done.connect, a);
  db.override[DISCONNECT_GAVE_UP_LIST_FN] = async () => ({ data: ((await rpc(FN.list)).data as { connect: unknown[] }).connect, error: null });
  db.override[DISCONNECT_GAVE_UP_ACK_FN] = (a) => rpc(FN.ack, a);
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

it('a network connection really fails here, so a forgotten mock cannot send', async () => {
  expect(() => http.get('http://127.0.0.1:59431')).toThrow('a test tried to open a network connection');
  await expect(fetch('http://127.0.0.1:59431')).rejects.toThrow();
  expect(network.attempts()).toBe(2);
  network.reset();
});

it('without the cron secret: refused, no database call, nothing sent', async () => {
  notice(ID.c1, USER_A);
  for (const auth of ['', 'Bearer wrong', SECRET]) expect((await get(GET, 'ai-disconnect-notices', auth)).status).toBe(401);
  expect([db.calls, mockSend.mock.calls]).toEqual([[], []]);
});

describe('one e-mail per notice', () => {
  it('the admin and the person each get their own; only the admin reads who did it and how many', async () => {
    notice(ID.c1, USER_A);
    notice(ID.c2, USER_B, PERSON_ROW);
    expect(await run()).toEqual({ ...COUNTS, claimed: 2, sent: 2 });
    expect(sends().map((s) => [s.to, s.subject, s.logMetadata])).toEqual([
      [ADDRESS_A, 'All AI apps were disconnected in your brokerage', { kind: 'ai_apps_disconnected', notice_id: ID.c1 }],
      [ADDRESS_B, 'Your AI apps were disconnected from Keepr', { kind: 'ai_apps_disconnected', notice_id: ID.c2 }],
    ]);
    expect(sends()[0].text).toContain(', Avery Example (avery@example.test) disconnected all AI apps for Example realty.\n\nThis ended 9 connections for 8 people.');
    for (const part of [sends()[1].text, sends()[1].html]) expect(part).not.toMatch(/Avery|avery@|9 connections|8 people/);
  });

  it.each<[string, About, string, string]>([
    ['an admin who lost one too', { ...ADMIN_ROW, lost_apps: true }, 'Your own AI apps were disconnected too.', 'including yours'],
    ['the switch is off, admin', { ...ADMIN_ROW, connections_on: false }, 'After AI app connections are turned back on, each person', 'To use an AI app again'],
    ['the switch is on, person', PERSON_ROW, 'To use an AI app again, connect it', 'turns AI app connections back on'],
    ['the switch is off, person', { ...PERSON_ROW, connections_on: false }, 'After your brokerage turns AI app connections back on', 'To use an AI app again'],
    ['nothing was connected', { ...ADMIN_ROW, connections_ended: 0, people_affected: 0 }, 'No AI app was connected at that time.', 'This ended'],
    ['an admin who lost none', ADMIN_ROW, 'This ended 9 connections', 'Your own AI apps'],
  ])('%s', async (_w, row, says, not) => {
    notice(ID.c1, USER_A, row);
    await run();
    expect(sends()).toHaveLength(1);
    expect(sends()[0].text).toContain(says);
    expect(sends()[0].text).not.toContain(not);
  });

  it('two uses: two e-mails to the same person', async () => {
    notice(ID.c1, USER_A, ADMIN_ROW, BASE - 2000);
    notice(ID.c2, USER_A, { ...ADMIN_ROW, connections_ended: 0, people_affected: 0 }, BASE - 1000);
    await run();
    expect(sends().map((s) => s.to)).toEqual([ADDRESS_A, ADDRESS_A]);
  });

  it('later than 30 minutes: it says so', async () => {
    notice(ID.c1, USER_A, ADMIN_ROW, BASE - 31 * MIN);
    notice(ID.c2, USER_B, PERSON_ROW, BASE - 29 * MIN);
    await run();
    expect(sends().map((s) => s.text.includes('This notice is late'))).toEqual([true, false]);
  });

  it("later than 30 minutes, a person's e-mail says so too", async () => {
    notice(ID.c1, USER_A, PERSON_ROW, BASE - 31 * MIN);
    await run();
    expect(sends().map((s) => [s.to, s.text.includes('This notice is late')])).toEqual([[ADDRESS_A, true]]);
  });

  it("the admin's e-mail links the support form on the portal, as an absolute address", async () => {
    notice(ID.c1, USER_A);
    await run();
    expect(sends()).toHaveLength(1);
    expect(sends()[0].text).toContain('https://portal.example.test/support');
    expect(sends()[0].html).toContain('href="https://portal.example.test/support');
  });

  it('claims at most 20 notices a run', async () => {
    await run();
    expect(named(DISCONNECT_CLAIM_FN).map((c) => c.args)).toEqual([{ p_limit: 20 }]);
  });

  it('a second run sends nothing more', async () => {
    notice(ID.c1, USER_A);
    await run();
    db.now += 24 * HOUR;
    expect(await run()).toEqual(COUNTS);
    expect(mockSend).toHaveBeenCalledTimes(1);
  });

  it('the same notice twice in one answer: refused, not sent twice', async () => {
    notice(ID.c1, USER_A);
    const claim = db.override[DISCONNECT_CLAIM_FN];
    db.override[DISCONNECT_CLAIM_FN] = async (a) => {
      const r = (await claim(a)) as { data: { notices: unknown[] }; error: null };
      return { ...r, data: { ...r.data, notices: [...r.data.notices, ...r.data.notices] } };
    };
    expect(await run()).toEqual(EMPTY);
    expect(mockSend).not.toHaveBeenCalled();
    expect(mockSentry.events.map((e) => e.ctx.fingerprint)).toEqual([['security_notice_claim', 'disconnect', 'claim_answer_invalid', '2026-12-10']]);
  });

  it.each(['member_removed', 'member_deactivated', 'everyone'])('a row that says its kind (%s), which the claim never does: nothing is sent, one signal', async (kind) => {
    notice(ID.c1, USER_A);
    notice(ID.c2, USER_B, { ...PERSON_ROW, kind });
    expect(await run()).toEqual(EMPTY);
    expect(mockSend).not.toHaveBeenCalled();
    expect(mockSentry.events).toHaveLength(1);
  });
});

describe('a failed send is retried and never doubled', () => {
  it('fails once, one signal; not due before its next try; sent then, once', async () => {
    notice(ID.c1, USER_A);
    mockSend.mockImplementationOnce(async () => ({ success: false, outcome: 'failed', errorStatus: 400 }));
    expect((await run()).failed).toBe(1);
    expect([db.get(ID.c1).status, db.get(ID.c1).last_error]).toEqual(['due', 'send_failed']);
    expect(mockSentry.events.map((e) => e.ctx.fingerprint)).toEqual([['security_notice_first_failure', 'disconnect', 'send_failed', '2026-12-10']]);
    expect((await run()).claimed).toBe(0);
    db.now += 5 * MIN;
    expect((await run()).sent).toBe(1);
    db.now += HOUR;
    await run();
    expect(mockSend).toHaveBeenCalledTimes(2);
    expect(db.get(ID.c1).status).toBe('sent');
  });

  it('sent, but the run died before recording it: the next claim records it and does not send again', async () => {
    notice(ID.c1, USER_A);
    const real = db.override[DISCONNECT_DONE_FN];
    db.override[DISCONNECT_DONE_FN] = () => {
      throw new Error('gone');
    };
    await run();
    db.override[DISCONNECT_DONE_FN] = real;
    db.now += 10 * MIN;
    expect((await run()).sent).toBe(1);
    expect(mockSend).toHaveBeenCalledTimes(1);
    expect(db.get(ID.c1).status).toBe('sent');
  });

  it('given up: an alert with the kind and code only, then acknowledged through its own pair', async () => {
    notice(ID.c1, USER_A, ADMIN_ROW, BASE - 30 * HOUR);
    Object.assign(db.get(ID.c1), { status: 'failed', last_error: 'attempts' });
    await run();
    expect(mockSentry.events.map((e) => [e.message, e.ctx.level])).toEqual([['security notice gave up: disconnect attempts', 'fatal']]);
    expect(named(DISCONNECT_GAVE_UP_LIST_FN)).toHaveLength(1);
    expect(named(DISCONNECT_GAVE_UP_ACK_FN).map((c) => c.args)).toEqual([{ p_ids: [ID.c1] }]);
  });
});

describe('uses that told nobody', () => {
  const line = (code: string) => logs.filter((l) => l[0] === `[cron/ai-disconnect-notices] ${code}`);

  it('some still have none: one error signal, both counts in the log and the answer, the e-mails still go out', async () => {
    notice(ID.c1, USER_A);
    late = 3;
    missing = 2;
    expect(await run()).toEqual({ ...COUNTS, claimed: 1, sent: 1, backstopQueued: 3, eventsWithoutNotices: 2 });
    expect(mockSentry.events.map((e) => [e.ctx.level, e.ctx.fingerprint])).toEqual([['error', ['security_notice_claim', 'disconnect', 'changes_without_notices', '2026-12-10']]]);
    expect([line('backstop_queued'), line('changes_without_notices')].map((l) => l[0][1])).toEqual([3, 2]);
  });

  it('the claim queued what was missing: logged, no signal', async () => {
    late = 1;
    await run();
    expect(mockSentry.events).toEqual([]);
    expect(line('backstop_queued')).toHaveLength(1);
  });

  it('nothing missing: nothing logged, nothing signalled', async () => {
    await run();
    expect([logs, mockSentry.events]).toEqual([[], []]);
  });
});

describe('before the migration is applied', () => {
  const without = () => {
    for (const fn of [DISCONNECT_CLAIM_FN, DISCONNECT_DONE_FN, DISCONNECT_GAVE_UP_LIST_FN, DISCONNECT_GAVE_UP_ACK_FN]) db.override[fn] = () => ({ data: null, error: missingFunction(fn) });
  };

  it('answers 200 with zeros, sends nothing, and signals one group a day', async () => {
    without();
    for (let i = 0; i < 3; i += 1) {
      const res = await get(GET, 'ai-disconnect-notices');
      expect([res.status, await res.json()]).toEqual([200, EMPTY]);
      db.now += 5 * MIN;
    }
    expect(mockSend).not.toHaveBeenCalled();
    const groups = mockSentry.events.map((e) => (e.ctx.fingerprint as string[]).join());
    expect(groups).toHaveLength(3);
    expect(new Set(groups)).toEqual(new Set(['security_notice_claim,disconnect,claim_missing_function,2026-12-10']));
  });

  it('the job for the connections switch answers, calls, sends, logs and signals the same whether these functions are there or not', async () => {
    const outcome = async (absent: boolean) => {
      db = makeFakeDb();
      const rpc = (db.service as { rpc: Rpc }).rpc;
      db.override[SWITCH_CLAIM_FN] = async (a) => {
        const rows = (await rpc(FN.claim.connect, a)).data as Array<{ id: string; user_id: string; connected_at: string; attempts: number }>;
        return { data: { notices: rows.map((x) => ({ id: x.id, user_id: x.user_id, changed_at: x.connected_at, attempts: x.attempts, enabled: false, organization_name: 'Example realty', changed_by: BY })), backstop_queued: 1, changes_without_notices: 1 }, error: null };
      };
      db.override[SWITCH_DONE_FN] = (a) => rpc(FN.done.connect, a);
      db.override[SWITCH_GAVE_UP_LIST_FN] = async () => ({ data: [], error: null });
      if (absent) without();
      db.users[USER_A] = userAnswer(ADDRESS_A);
      db.add('connect', ID.c1, USER_A, BASE - MIN);
      mockSend.mockClear();
      mockSentry.reset();
      logs = [];
      const res = await get(switchGET, 'ai-connection-notices');
      return JSON.stringify([res.status, await res.text(), db.calls, mockSend.mock.calls, logs, mockSentry.events.map((e) => [e.message, e.ctx])]);
    };
    const there = await outcome(false);
    expect(there).toContain(ADDRESS_A);
    expect(there).not.toContain('org_ai_disconnect');
    expect(await outcome(true)).toBe(there);
  });
});

it('nothing personal in a log line or signal', async () => {
  notice(ID.c1, USER_A);
  mockSend.mockImplementation(async () => ({ success: false, outcome: 'failed', errorStatus: 503 }));
  await run();
  db.override[DISCONNECT_CLAIM_FN] = () => ({ data: { notices: [{ id: ID.c1, done_by: BY }], backstop_queued: 0, events_without_notices: 0 }, error: null });
  await run();
  const out = JSON.stringify([logs, mockSentry.events.map((e) => [e.message, e.ctx])]);
  expect(logs.length).toBeGreaterThan(1);
  for (const secret of [ADDRESS_A, USER_A, ID.c1, 'Avery', 'avery@example.test', 'Example realty']) expect(out).not.toContain(secret);
});

describe('the contract with migration 20270110100000', () => {
  const answer = (notices: unknown, over = {}) => ({ notices, backstop_queued: 0, events_without_notices: 0, ...over });
  const SHAPE = { id: ID.c1, user_id: USER_A, done_at: iso(BASE), attempts: 1, ...ADMIN_ROW };
  const PERSON = { ...SHAPE, ...PERSON_ROW };

  it('the claim answers exactly the keys the parser accepts', () => {
    const sql = migration();
    const start = sql.indexOf("SELECT coalesce(jsonb_agg(jsonb_build_object('id', u.id");
    const end = sql.indexOf('/*KEYS:claim*/', start);
    const [rows, around] = [sql.slice(start, sql.indexOf('INTO v_rows', start)), sql.slice(sql.lastIndexOf('RETURN jsonb_build_object(', end), end)];
    const [outer, inner] = rows.split('jsonb_build_object(').slice(1);
    const names = (s: string) => Array.from(s.matchAll(/'(\w+)', (?:[uvo]\.|v_|CASE|coalesce)/g), (m) => m[1]).sort();
    expect(names(outer)).toEqual(CLAIM_KEYS);
    expect(names(inner)).toEqual(DONE_BY_KEYS);
    expect(names(around)).toEqual(ANSWER_KEYS);
    expect(Object.keys(SHAPE).sort()).toEqual(CLAIM_KEYS);
  });

  it('names the functions the sender calls, for the service role only', () => {
    const sql = migration();
    for (const fn of [DISCONNECT_CLAIM_FN, DISCONNECT_DONE_FN, DISCONNECT_GAVE_UP_LIST_FN, DISCONNECT_GAVE_UP_ACK_FN]) {
      expect(sql.match(new RegExp(`^GRANT EXECUTE ON FUNCTION public\\.${fn}\\(.*\\) TO (.*);$`, 'm'))?.[1]).toBe('service_role');
    }
  });

  it.each<[string, unknown, boolean]>([
    ['an admin', SHAPE, true],
    ['an admin who lost one too', { ...SHAPE, lost_apps: true }, true],
    ['nobody to name', { ...SHAPE, done_by: null }, true],
    ['nothing ended', { ...SHAPE, connections_ended: 0, people_affected: 0 }, true],
    ['a person', PERSON, true],
    ['a person, with who did it', { ...PERSON, done_by: BY }, false],
    ['a person who lost nothing', { ...PERSON, lost_apps: false }, false],
    ['lost one, but nothing ended', { ...SHAPE, lost_apps: true, connections_ended: 0, people_affected: 0 }, false],
    ['more people than connections', { ...SHAPE, connections_ended: 1, people_affected: 2 }, false],
    ['connections of nobody', { ...SHAPE, people_affected: 0 }, false],
    ['one more key', { ...SHAPE, organization_id: USER_A }, false],
    ['one key missing', (({ lost_apps: _l, ...rest }) => rest)(SHAPE), false],
    ['is_admin as text', { ...SHAPE, is_admin: 'true' }, false],
    ['the switch not known', { ...SHAPE, connections_on: null }, false],
    ['who did it with one more key', { ...SHAPE, done_by: { ...BY, id: USER_A } }, false],
    ['an unreadable time', { ...SHAPE, done_at: 'x' }, false],
    ['attempts 0', { ...SHAPE, attempts: 0 }, false],
    ['half a connection', { ...SHAPE, connections_ended: 9.5 }, false],
  ])('claim answer: %s', (_l, row, ok) => expect(parseDisconnectClaimAnswer(answer([row])) !== null).toBe(ok));

  it('the answer around the rows, and not more rows than asked for', () => {
    expect(parseDisconnectClaimAnswer(answer([]))).toEqual([]);
    for (const bad of [[], [SHAPE], null, answer({}), answer([], { more: 1 }), answer([], { backstop_queued: -1 }), answer([], { events_without_notices: null })]) expect(parseDisconnectClaimAnswer(bad)).toBeNull();
    const many = (n: number) => Array.from({ length: n }, (_, i) => ({ ...SHAPE, id: `00000000-0000-4000-8000-0000430500${String(i).padStart(2, '0')}` })); // pii-allow-uuid: invented fixture ids
    expect(parseDisconnectClaimAnswer(answer(many(CLAIM_LIMIT)))).toHaveLength(CLAIM_LIMIT);
    expect(parseDisconnectClaimAnswer(answer(many(CLAIM_LIMIT + 1)))).toBeNull();
  });

  it('the give-up list: grouped per code; the shared list\'s object is not accepted', () => {
    expect(parseDisconnectGaveUpList([{ id: ID.c1, code: 'attempts' }, { id: ID.c2, code: 'attempts' }, { id: ID.c3, code: 'no_address' }])).toEqual([
      { kind: 'disconnect', code: 'attempts', ids: [ID.c1, ID.c2] },
      { kind: 'disconnect', code: 'no_address', ids: [ID.c3] },
    ]);
    for (const bad of [{ connect: [], move: [], account: [] }, [{ id: ID.c1 }], [{ id: 'x', code: 'attempts' }], [{ id: ID.c1, code: 'x'.repeat(41) }]]) expect(parseDisconnectGaveUpList(bad)).toBeNull();
  });
});
