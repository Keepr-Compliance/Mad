/**
 * One brokerage with people, groups and submissions, behind a fake PostgREST
 * that the REAL supabase-js client talks to — BACKLOG-4293 phase 3.
 *
 * The fake answers HTTP, not builder calls, so a test sees the request the
 * portal would send. Filters are applied for real; every request is recorded.
 *
 * FIXTURE PROVENANCE (every id and address invented):
 *   - reviews() is can_review_submission AND _org_group_clause, transcribed from
 *     supabase/migrations/20261020220000 §2 and 20261230100000 (GC:own, GC:wide,
 *     GC:no_groups, then the shared live group).
 *   - the signed-in SELECT on transaction_submissions is the policy text of
 *     20261230110000 (own rows, or reviews()). `rowSecurity: 'organization'` is
 *     the policy before it (20260925073000): organization-wide reviewers.
 *   - UPDATE: the same migration's reviewer arm (role broker/admin, open status).
 *   - group_review_scope_for: scopeAnswer(), from the P2b CONTRACT row.
 *   - the missing-function answer: MISSING_FUNCTION below.
 *   - row shapes: submissionRows.ts, postgrestEmulator.ts, orgFeatures.ts.
 */

import { createClient, type SupabaseClient } from '@supabase/supabase-js';
import { FIXTURE_BROKERAGE_ORG_ID, brokerageMembership, type Row } from './postgrestEmulator';
import { attachmentRow, historyEntry, messageRow, submissionRow } from './submissionRows';
import { NOT_AUTHENTICATED_PAYLOAD, ORG_WITHOUT_PLAN_FEATURES, withFeature } from '../fixtures/orgFeatures';

export const ORG = FIXTURE_BROKERAGE_ORG_ID;
export const OTHER_ORG = '00000000-0000-4000-8000-0000004293b2'; // pii-allow-uuid: invented fixture id

const person = (n: number) => `00000000-0000-4000-8000-0000004293${String(n).padStart(2, '0')}`; // pii-allow-uuid: invented fixture id
export const PEOPLE = {
  admin: person(1),
  itAdmin: person(2),
  groupBroker: person(3),
  looseBroker: person(4),
  agentIn: person(5),
  agentOther: person(6),
  agentNone: person(7),
  agentBoth: person(8),
  outsider: person(9),
} as const;
export type PersonKey = keyof typeof PEOPLE;

const ROLES: Record<PersonKey, string> = {
  admin: 'admin',
  itAdmin: 'it_admin',
  groupBroker: 'broker',
  looseBroker: 'broker',
  agentIn: 'agent',
  agentOther: 'agent',
  agentNone: 'agent',
  agentBoth: 'agent',
  outsider: 'admin',
};

/** organization_group_members rows of two live groups, as [group, user, group_role]. */
const GROUP_ROWS: [string, string, string][] = [
  ['north', PEOPLE.groupBroker, 'broker'],
  ['north', PEOPLE.agentIn, 'agent'],
  ['north', PEOPLE.agentBoth, 'agent'],
  ['south', PEOPLE.agentOther, 'agent'],
  ['south', PEOPLE.agentBoth, 'agent'],
];

const sub = (n: number) => `00000000-0000-4000-8000-00000042931${n}`; // pii-allow-uuid: invented fixture id
/** One deal per submitter, plus a resubmission whose first version was sent by someone in another group. */
export const DEALS = {
  agentIn: sub(1),
  agentOther: sub(2),
  agentNone: sub(3),
  agentBoth: sub(4),
  groupBroker: sub(5),
  looseBroker: sub(6),
  handedOver: sub(7),
  handedOverV1: sub(8),
  /** A deal of the other organization, whose admin is `outsider`. */
  outsider: sub(9),
} as const;
export type DealKey = keyof typeof DEALS;

export const SUBMITTER: Record<DealKey, PersonKey> = {
  agentIn: 'agentIn',
  agentOther: 'agentOther',
  agentNone: 'agentNone',
  agentBoth: 'agentBoth',
  groupBroker: 'groupBroker',
  looseBroker: 'looseBroker',
  handedOver: 'agentIn',
  handedOverV1: 'agentOther',
  outsider: 'outsider',
};
export const DEAL_KEYS = Object.keys(DEALS) as DealKey[];

function dealRows(): Row[] {
  return DEAL_KEYS.map((key, i) => ({
    ...submissionRow({
      id: DEALS[key],
      organizationId: key === 'outsider' ? OTHER_ORG : ORG,
      submittedBy: PEOPLE[SUBMITTER[key]],
      status: key === 'handedOver' ? 'resubmitted' : key === 'handedOverV1' ? 'needs_changes' : 'submitted',
      parentSubmissionId: key === 'handedOver' ? DEALS.handedOverV1 : null,
      createdAt: `2026-12-0${9 - i}T00:00:00Z`,
      // The note names the deal, so a history merged across versions shows whose entries it holds.
      statusHistory: [historyEntry('submitted', `note-${key}`)],
    }),
    version: key === 'handedOver' ? 2 : 1,
  }));
}

/**
 * PostgREST's answer for a function that is not in its schema cache: HTTP 404,
 * code PGRST202. DERIVED from PostgREST source, src/PostgREST/Error.hs v14.1
 * (`status NoRpc{} = HTTP.status404`, `code NoRpc{} = "PGRST202"`, message and
 * details builders; same code in v12.2.3 and v13.0.4), not from a capture.
 */
export function missingFunction(name: string, args: Record<string, unknown>) {
  const names = Object.keys(args).sort().join(', ');
  return {
    status: 404,
    body: {
      code: 'PGRST202',
      details: `Searched for the function public.${name} with parameters ${names} or with a single unnamed json/jsonb parameter, but no matches were found in the schema cache.`,
      hint: null,
      message: `Could not find the function public.${name}(${names}) in the schema cache`,
    },
  };
}

export interface HttpAnswer {
  status: number;
  body: unknown;
}

export interface World {
  /** Whether the brokerage has live groups. */
  groups: boolean;
  /** 'groups' = the policy on this branch; 'organization' = the one before it. */
  rowSecurity: 'groups' | 'organization';
  /** Functions PostgREST does not know. */
  missing: string[];
  /** Overrides one function's HTTP answer. */
  answers: Record<string, HttpAnswer>;
  /** The signed-in person; null in a support session. */
  signedIn: PersonKey | null;
  requests: { client: 'user' | 'service'; method: string; url: string; body: unknown }[];
}

export const world: World = {
  groups: true,
  rowSecurity: 'groups',
  missing: [],
  answers: {},
  signedIn: null,
  requests: [],
};

export function resetWorld(next: Partial<World> = {}): void {
  Object.assign(world, { groups: true, rowSecurity: 'groups', missing: [], answers: {}, signedIn: null, requests: [] }, next);
}

const orgOf = (key: PersonKey) => (key === 'outsider' ? OTHER_ORG : ORG);
const keyOf = (id: unknown) => (Object.keys(PEOPLE) as PersonKey[]).find((k) => PEOPLE[k] === id) ?? null;

/** can_review_submission(org) for a viewer. */
export function reviewsOrg(viewer: PersonKey | null, org: unknown): boolean {
  return viewer !== null && orgOf(viewer) === org && ['broker', 'admin', 'it_admin'].includes(ROLES[viewer]);
}

/** can_review_submission_of(org, submitter) for a viewer. */
export function reviews(viewer: PersonKey | null, org: unknown, submitter: unknown): boolean {
  if (viewer === null || !reviewsOrg(viewer, org)) return false;
  const me = PEOPLE[viewer];
  if (submitter === me) return true;
  if (['admin', 'it_admin'].includes(ROLES[viewer])) return true;
  if (!world.groups || org !== ORG) return true;
  return GROUP_ROWS.some(
    ([g, u, r]) => u === me && ['broker', 'admin'].includes(r) && GROUP_ROWS.some(([g2, u2]) => g2 === g && u2 === submitter)
  );
}

/**
 * group_review_scope_for(viewer, org).
 * TRANSCRIBED from the "P2b CONTRACT" row on BACKLOG-4293 (tracker row
 * 3048bb6e): the four keys and its truth table. The migration was not merged
 * when this was written, so nothing here is a captured answer.
 */
export function scopeAnswer(viewer: PersonKey): Record<string, unknown> {
  const org = orgOf(viewer);
  const hasGroups = world.groups && org === ORG;
  const whole = reviewsOrg(viewer, org) && (!hasGroups || ['admin', 'it_admin'].includes(ROLES[viewer]));
  const submitters = Object.values(PEOPLE).filter(
    (id) =>
      reviewsOrg(viewer, org) &&
      (id === PEOPLE[viewer] ||
        (hasGroups &&
          GROUP_ROWS.some(
            ([g, u, r]) => u === PEOPLE[viewer] && r !== 'agent' && GROUP_ROWS.some(([g2, u2]) => g2 === g && u2 === id)
          )))
  );
  return { ok: true, has_groups: hasGroups, whole_org: whole, submitters };
}

function rpcAnswer(client: 'user' | 'service', name: string, args: Record<string, unknown>): HttpAnswer {
  if (world.missing.includes(name)) return missingFunction(name, args);
  if (world.answers[name]) return world.answers[name];
  const ok = (body: unknown): HttpAnswer => ({ status: 200, body });
  switch (name) {
    case 'broker_get_org_features': {
      if (world.signedIn === null) return ok({ ...NOT_AUTHENTICATED_PAYLOAD, org_id: args.p_org_id });
      let set = { ...ORG_WITHOUT_PLAN_FEATURES, org_id: args.p_org_id as string };
      for (const key of ['broker_portal_access', 'broker_text_view', 'broker_email_view', 'transaction_checklists']) {
        set = withFeature(set, key, true) as typeof set;
      }
      return ok(set);
    }
    case 'can_review_submission':
      return ok(reviewsOrg(world.signedIn, args.p_org_id));
    case 'can_review_submission_of':
      return ok(reviews(world.signedIn, args.p_org_id, args.p_submitter));
    case 'group_review_scope_for': {
      if (client !== 'service') return { status: 403, body: { code: '42501', details: null, hint: null, message: `permission denied for function ${name}` } };
      const viewer = keyOf(args.p_viewer);
      return ok(viewer ? scopeAnswer(viewer) : { ok: false, reason: 'not_a_member' });
    }
    case 'org_billing_suspended':
      return ok(false);
    case 'set_submission_checklist_reviewer_check':
      return ok({ changed: true, reviewer_checked: true, reviewer_checked_by: null, reviewer_checked_at: null });
    case 'add_submission_checklist_at_review':
      return ok({ status: 'added', checklist_id: 'hdr-4293', items: 1 });
    case 'remove_submission_checklist_at_review':
      return ok({ status: 'removed', checklist_id: 'hdr-4293' });
    case 'restore_submission_checklist_at_review':
      return ok({ status: 'restored', checklist_id: 'hdr-4293', items: 1, ticks_restored: 0 });
    default:
      return ok(null);
  }
}

function tableRows(client: 'user' | 'service', table: string): Row[] {
  const visible = (r: Row) =>
    client === 'service' ||
    (world.signedIn !== null &&
      (r.submitted_by === PEOPLE[world.signedIn] ||
        (world.rowSecurity === 'groups'
          ? reviews(world.signedIn, r.organization_id, r.submitted_by)
          : reviewsOrg(world.signedIn, r.organization_id))));
  const deals = dealRows().filter(visible);
  switch (table) {
    case 'transaction_submissions':
      return deals;
    case 'submission_messages':
      return deals.map((d) => messageRow({ id: `msg-${d.id as string}`, submissionId: d.id as string, subject: `Mail of ${d.id as string}` }));
    case 'submission_attachments':
      return deals.map((d) =>
        attachmentRow({ id: `att-${d.id as string}`, submissionId: d.id as string, organizationId: d.organization_id as string, filename: 'file.pdf', mimeType: 'application/pdf' })
      );
    case 'organization_members':
      return (Object.keys(PEOPLE) as PersonKey[]).map((k) => {
        const m = brokerageMembership(ROLES[k], 'post', PEOPLE[k]);
        const org = orgOf(k);
        return { ...m, id: `member-${k}`, organization_id: org, organizations: { ...(m.organizations as Row), id: org } };
      });
    case 'licenses':
      return Object.values(PEOPLE).map((id) => ({ user_id: id, status: 'active' }));
    default:
      return [];
  }
}

const SKIP = new Set(['select', 'order', 'limit', 'offset', 'columns']);

function applyFilters(rows: Row[], params: URLSearchParams): Row[] {
  let out = rows;
  for (const [column, expr] of params) {
    if (SKIP.has(column)) continue;
    const m = /^(eq|neq|in|is)\.([\s\S]*)$/.exec(expr);
    if (!m) throw new Error(`groupsWorld: filter not modelled: ${column}=${expr}`);
    const [, op, raw] = m;
    // in.() is an empty list (PostgREST SqlFragment.hs: `[""] -> "= ANY('{}') "`).
    const list = op === 'in' ? raw.slice(1, -1).split(',').filter(Boolean).map((v) => v.replace(/^"|"$/g, '')) : [];
    out = out.filter((r) => {
      const v = r[column] === null || r[column] === undefined ? null : String(r[column]);
      if (op === 'eq') return v === raw;
      if (op === 'neq') return v !== null && v !== raw;
      if (op === 'in') return v !== null && list.includes(v);
      return raw === 'null' ? v === null : v === raw;
    });
  }
  return out;
}

function answer(client: 'user' | 'service') {
  return async (input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> => {
    const url = new URL(String(input));
    const method = init.method ?? 'GET';
    const body = typeof init.body === 'string' ? JSON.parse(init.body) : null;
    const path = url.pathname.replace('/rest/v1/', '');
    world.requests.push({ client, method, url: decodeURIComponent(path + url.search), body });
    const send = (status: number, payload: unknown, headers: Record<string, string> = {}) =>
      new Response(payload === undefined ? null : JSON.stringify(payload), {
        status,
        headers: { 'content-type': 'application/json', ...headers },
      });

    if (path.startsWith('rpc/')) {
      const a = rpcAnswer(client, path.slice(4), body ?? {});
      return send(a.status, a.body);
    }

    let rows = applyFilters(tableRows(client, path), url.searchParams);
    if (method === 'PATCH') {
      // The reviewer arm of transaction_submissions_update_public.
      rows = rows.filter(
        (r) =>
          world.signedIn !== null &&
          ['broker', 'admin'].includes(ROLES[world.signedIn]) &&
          reviews(world.signedIn, r.organization_id, r.submitted_by)
      );
      return send(200, rows.map((r) => ({ id: r.id })));
    }
    if (method !== 'GET') throw new Error(`groupsWorld: ${method} not modelled`);
    const total = rows.length;
    const order = url.searchParams.get('order');
    if (order) {
      const [column, dir] = order.split(',')[0].split('.');
      rows = [...rows].sort((a, b) => String(a[column]).localeCompare(String(b[column])) * (dir === 'desc' ? -1 : 1));
    }
    const offset = Number(url.searchParams.get('offset') ?? 0);
    const limit = url.searchParams.get('limit');
    rows = rows.slice(offset, limit === null ? undefined : offset + Number(limit));
    const accept = new Headers(init.headers).get('accept') ?? '';
    if (accept.includes('vnd.pgrst.object')) {
      return rows.length === 1
        ? send(200, rows[0])
        : send(406, { code: 'PGRST116', details: `The result contains ${rows.length} rows`, hint: null, message: 'JSON object requested, multiple (or no) rows returned' });
    }
    return send(200, rows, { 'content-range': `${offset}-${offset + rows.length - 1}/${total}` });
  };
}

function client(kind: 'user' | 'service'): SupabaseClient {
  return createClient('http://groups-world.test', 'fixture-key', {
    auth: { persistSession: false, autoRefreshToken: false },
    global: { fetch: answer(kind) as typeof fetch },
  });
}

export const serviceClient = (): SupabaseClient => client('service');

/** The signed-in session client: the same requests, under row security. */
export function userClient() {
  const c = client('user');
  const id = world.signedIn ? PEOPLE[world.signedIn] : null;
  return {
    auth: {
      getUser: async () => ({
        data: { user: id ? { id, email: 'viewer-4293@fixture.example.test', user_metadata: {} } : null },
        error: null,
      }),
    },
    from: c.from.bind(c),
    rpc: c.rpc.bind(c),
  };
}

export const requestLines = (kind?: 'user' | 'service'): string[] =>
  world.requests.filter((r) => !kind || r.client === kind).map((r) => `${r.method} ${r.url}`);

/** A request line with the fixture ids replaced by their names (the golden file holds no ids). */
export function named(line: string): string {
  let out = line.split(ORG).join('org');
  for (const [key, id] of Object.entries(DEALS)) out = out.split(id).join(`deal:${key}`);
  for (const [key, id] of Object.entries(PEOPLE)) out = out.split(id).join(`person:${key}`);
  return out;
}
