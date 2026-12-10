/**
 * BACKLOG-4268 PR-2 fixtures: a fake of the NEW database (after migration 20261210100000) behind the service client.
 *
 * Sources, transcribed (not invented):
 *   - Claims: supabase/migrations/20261210100000_backlog_4268_notice_retry.sql :87-138 (connect), :140-189 (move),
 *     :191-241 (account). Give-up (status 'due', lease free with the 1-minute slack, first_attempt_at <= now - 24 h AND
 *     attempts >= 8 -> 'failed', last_error coalesce 'attempts'); due filter (lease free, next_attempt_at NULL or
 *     <= now + 1 minute); order by event time, id; limit least(greatest(p_limit,0),50); lease 5 minutes;
 *     attempts + 1; first_attempt_at = coalesce(first_attempt_at, now); next_attempt_at = now + backoff(attempts).
 *     Backoff (_security_notice_backoff, :74-79): 5, 5, 10, 15, 30, then 60 minutes. Give-up policy
 *     (_security_notice_giveup, :81-85): 24 hours AND 8 claims. Answer keys: the KEYS:claim lines (:129-131, :182,
 *     :233-234).
 *   - Dones: unchanged (20261118180000:228-249, 20261123100000:922-944, 20261209100000:465-486): update only when id,
 *     attempts and status = 'due' match; 'failed' is an accepted status in all three.
 *   - security_notice_gave_up_list (:243-301): per copy, rows 'failed' AND alerted_at NULL AND (alert_tried_at NULL OR
 *     alert_tried_at <= now - CASE WHEN now - gave_up_at < 24 h THEN 1 h ELSE 24 h END) (a NULL gave_up_at takes the
 *     24 h branch); sets gave_up_at = coalesce(gave_up_at, now), alert_tried_at = now; at most 500 per copy; answer
 *     {connect, move, account} of {id, code}, code = coalesce(last_error, 'attempts'). No raw list answer exists in
 *     the NAS runs (scratchpad/4268/window-nas/run/: units reduce answers to booleans); the shape was measured there
 *     by unit LIST_SHAPE = PASS (a11-controls-fix.out; helper supabase/tests/backlog-4268/gen.py:587-591: exactly the
 *     three keys, each element exactly ["code","id"], code 'attempts').
 *   - security_notice_gave_up_ack (:303-329): NULL or more than 500 ids -> ERRCODE 22023 'security_notice_gave_up_ack:
 *     between 0 and 500 ids' (measured: a46-controls-ack_cap.out, "nul": "ERR 22023 security_notice_gave_up_ack:
 *     between 0 and 500 ids"); updates only status 'failed' AND alerted_at NULL rows; answers the count.
 *   - Caller refusal of every new function: RAISE 'Unauthorized' USING ERRCODE '42501' (:95, :251, :310), as
 *     PostgREST carries it: { code: '42501', message: 'Unauthorized' }.
 *   - Missing function (an old database): the PostgREST shape of __tests__/ai-app-notices-4263/fixtures.ts
 *     (MISSING_CLAIM_FUNCTION), with this function's name.
 * The ids are invented (all-zero pattern).
 */

export const MIN = 60_000;
export const HOUR = 60 * MIN;
export const BASE = Date.parse('2026-12-10T09:00:00.000Z');

export const ID = {
  c1: '00000000-0000-4000-8000-0000426801c1', // pii-allow-uuid: invented fixture id
  c2: '00000000-0000-4000-8000-0000426801c2', // pii-allow-uuid: invented fixture id
  c3: '00000000-0000-4000-8000-0000426801c3', // pii-allow-uuid: invented fixture id
  m1: '00000000-0000-4000-8000-0000426802a1', // pii-allow-uuid: invented fixture id
  m2: '00000000-0000-4000-8000-0000426802a2', // pii-allow-uuid: invented fixture id
  a1: '00000000-0000-4000-8000-0000426803b1', // pii-allow-uuid: invented fixture id
};
export const USER_A = '00000000-0000-4000-8000-0000426811a1'; // pii-allow-uuid: invented fixture id
export const USER_B = '00000000-0000-4000-8000-0000426811b2'; // pii-allow-uuid: invented fixture id
export const ADDRESS_A = 'person-a@example.test';
export const ADDRESS_B = 'person-b@example.test';

export type Kind = 'connect' | 'move' | 'account';
type Status = 'due' | 'sent' | 'queued' | 'failed' | 'skipped';

export interface Row {
  kind: Kind;
  id: string;
  user_id: string;
  event: number;
  status: Status;
  attempts: number;
  lease_until: number | null;
  next_attempt_at: number | null;
  first_attempt_at: number | null;
  last_error: string | null;
  gave_up_at: number | null;
  alert_tried_at: number | null;
  alerted_at: number | null;
  can_change_todos?: boolean;
}

type Answer = { data: unknown; error: unknown };

export const FN = {
  claim: { connect: 'ai_app_notice_claim', move: 'cloud_computer_move_notice_claim', account: 'cloud_account_notice_claim' },
  done: { connect: 'ai_app_notice_done', move: 'cloud_computer_move_notice_done', account: 'cloud_account_notice_done' },
  list: 'security_notice_gave_up_list',
  ack: 'security_notice_gave_up_ack',
} as const;

export const missingFunction = (name: string) => ({
  code: 'PGRST202',
  details: `Searched for the function public.${name} without parameters or with a single unnamed json/jsonb parameter, but no matches were found in the schema cache.`,
  hint: null,
  message: `Could not find the function public.${name} without parameters in the schema cache`,
});
export const UNAUTHORIZED = { code: '42501', details: null, hint: null, message: 'Unauthorized' };
export const ACK_CAP_REFUSAL = { code: '22023', details: null, hint: null, message: 'security_notice_gave_up_ack: between 0 and 500 ids' };

export const iso = (ms: number) => new Date(ms).toISOString().replace('Z', '000+00:00');

const backoffMin = (n: number) => (n <= 2 ? 5 : n === 3 ? 10 : n === 4 ? 15 : n === 5 ? 30 : 60);

export interface FakeDb {
  now: number;
  rows: Row[];
  log: Array<{ status: string; metadata: Record<string, unknown> }>;
  users: Record<string, Answer | (() => Promise<Answer>)>;
  calls: Array<{ fn: string; args?: unknown; at: number }>;
  /** Replace a function's answer (or make it hang / throw) for this test. */
  override: Record<string, (args: Record<string, unknown> | undefined) => unknown>;
  add(kind: Kind, id: string, userId: string, eventMs: number, over?: Partial<Row>): Row;
  get(id: string): Row;
  service: unknown;
}

export function makeFakeDb(): FakeDb {
  const db: FakeDb = {
    now: BASE,
    rows: [],
    log: [],
    users: {},
    calls: [],
    override: {},
    add(kind, id, userId, eventMs, over = {}) {
      const r: Row = {
        kind,
        id,
        user_id: userId,
        event: eventMs,
        status: 'due',
        attempts: 0,
        lease_until: null,
        next_attempt_at: eventMs,
        first_attempt_at: null,
        last_error: null,
        gave_up_at: null,
        alert_tried_at: null,
        alerted_at: null,
        ...(kind === 'connect' ? { can_change_todos: false } : {}),
        ...over,
      };
      db.rows.push(r);
      return r;
    },
    get(id) {
      const r = db.rows.find((x) => x.id === id);
      if (!r) throw new Error(`no row ${id}`);
      return r;
    },
    service: null,
  };

  const free = (r: Row) => r.lease_until === null || r.lease_until <= db.now + MIN;

  function claim(kind: Kind, pLimit: unknown): Answer {
    const now = db.now;
    for (const r of db.rows.filter((x) => x.kind === kind)) {
      if (r.status === 'due' && free(r) && r.first_attempt_at !== null && r.first_attempt_at <= now - 24 * HOUR && r.attempts >= 8) {
        Object.assign(r, { status: 'failed', last_error: r.last_error ?? 'attempts', lease_until: null });
      }
    }
    const limit = Math.min(Math.max(Number(pLimit) || 0, 0), 50);
    const picked = db.rows
      .filter((r) => r.kind === kind && r.status === 'due' && free(r) && (r.next_attempt_at === null || r.next_attempt_at <= now + MIN))
      .sort((a, b) => a.event - b.event || a.id.localeCompare(b.id))
      .slice(0, limit);
    for (const r of picked) {
      r.attempts += 1;
      r.lease_until = now + 5 * MIN;
      r.first_attempt_at = r.first_attempt_at ?? now;
      r.next_attempt_at = now + backoffMin(r.attempts) * MIN;
    }
    const data = picked.map((r) =>
      kind === 'connect'
        ? { id: r.id, user_id: r.user_id, provider: 'anthropic', replaced: false, connected_at: iso(r.event), attempts: r.attempts, can_change_todos: r.can_change_todos === true }
        : kind === 'move'
          ? { id: r.id, user_id: r.user_id, moved_at: iso(r.event), attempts: r.attempts }
          : { id: r.id, user_id: r.user_id, kind: 'level_raised', created_at: iso(r.event), attempts: r.attempts }
    );
    return { data, error: null };
  }

  function done(kind: Kind, a: Record<string, unknown>): Answer {
    const r = db.rows.find((x) => x.kind === kind && x.id === a.p_id && x.attempts === a.p_attempts && x.status === 'due');
    if (!r) return { data: false, error: null };
    Object.assign(r, { status: a.p_status, last_error: a.p_error === null ? null : String(a.p_error).slice(0, 40), lease_until: null });
    return { data: true, error: null };
  }

  function list(): Answer {
    const now = db.now;
    const out: Record<Kind, Array<{ id: string; code: string }>> = { connect: [], move: [], account: [] };
    for (const kind of ['connect', 'move', 'account'] as Kind[]) {
      const offered = db.rows
        .filter((r) => r.kind === kind && r.status === 'failed' && r.alerted_at === null)
        .filter((r) => {
          if (r.alert_tried_at === null) return true;
          const fresh = r.gave_up_at !== null && now - r.gave_up_at < 24 * HOUR;
          return r.alert_tried_at <= now - (fresh ? HOUR : 24 * HOUR);
        })
        .sort((a, b) => a.id.localeCompare(b.id))
        .slice(0, 500);
      for (const r of offered) {
        r.gave_up_at = r.gave_up_at ?? now;
        r.alert_tried_at = now;
        out[kind].push({ id: r.id, code: r.last_error ?? 'attempts' });
      }
    }
    return { data: out, error: null };
  }

  function ack(a: Record<string, unknown> | undefined): Answer {
    const ids = a?.p_ids as string[] | null | undefined;
    if (!Array.isArray(ids) || ids.length > 500) return { data: null, error: ACK_CAP_REFUSAL };
    let n = 0;
    for (const r of db.rows) {
      if (ids.includes(r.id) && r.status === 'failed' && r.alerted_at === null) {
        r.alerted_at = db.now;
        n += 1;
      }
    }
    return { data: n, error: null };
  }

  const kindOf = (fn: string, table: Record<Kind, string>) => (Object.keys(table) as Kind[]).find((k) => table[k] === fn);

  db.service = {
    rpc: (fn: string, args?: Record<string, unknown>) => {
      db.calls.push({ fn, args, at: db.now });
      if (db.override[fn]) return Promise.resolve().then(() => db.override[fn](args));
      const ck = kindOf(fn, FN.claim);
      if (ck) return Promise.resolve(claim(ck, args?.p_limit));
      const dk = kindOf(fn, FN.done);
      if (dk) return Promise.resolve(done(dk, args ?? {}));
      if (fn === FN.list) return Promise.resolve(list());
      if (fn === FN.ack) return Promise.resolve(ack(args));
      return Promise.resolve({ data: null, error: missingFunction(fn) });
    },
    from: (table: string) => {
      db.calls.push({ fn: `from:${table}`, at: db.now });
      const eqs: Array<[string, unknown]> = [];
      let statuses: unknown[] = [];
      const chain = {
        select: () => chain,
        eq: (k: string, v: unknown) => (eqs.push([k, v]), chain),
        in: (_k: string, v: unknown[]) => ((statuses = v), chain),
        limit: () => {
          if (db.override['from:email_delivery_log']) return Promise.resolve().then(() => db.override['from:email_delivery_log'](undefined));
          const field = (r: { metadata: Record<string, unknown> }, k: string) => (k.startsWith('metadata->>') ? r.metadata[k.slice(11)] : undefined);
          const data = db.log.filter((r) => statuses.includes(r.status) && eqs.every(([k, v]) => field(r, k) === v)).map((r) => ({ status: r.status }));
          return Promise.resolve({ data, error: null });
        },
        insert: (row: { status: string; metadata: Record<string, unknown> }) => {
          if (db.override[`insert:${table}`]) return Promise.resolve().then(() => db.override[`insert:${table}`](row as never));
          if (table !== 'email_delivery_log') return Promise.resolve({ error: null });
          db.log.push({ status: row.status, metadata: row.metadata });
          return Promise.resolve({ error: null });
        },
      };
      return chain;
    },
    auth: {
      admin: {
        getUserById: (id: string) => {
          db.calls.push({ fn: 'getUserById', args: id, at: db.now });
          if (db.override.getUserById) return Promise.resolve().then(() => db.override.getUserById({ id }));
          const u = db.users[id];
          if (typeof u === 'function') return u();
          return Promise.resolve(u ?? { data: { user: null }, error: { name: 'AuthApiError', status: 404, code: 'user_not_found', message: 'User not found' } });
        },
      },
    },
  };
  return db;
}

export const userAnswer = (email: string | null) => ({ data: { user: { id: 'u', email } }, error: null });

/** A promise that never settles (a hung network call). */
export const never = () => new Promise<never>(() => {});
