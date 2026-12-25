/**
 * Support sessions and brokerage groups — BACKLOG-4293 phase 3.
 *
 * The REAL pages, getDataClient, scoped client and supabase-js, over the fake
 * PostgREST in helpers/groupsWorld.ts. The service client has no row security,
 * so what a support session shows is exactly what its requests ask for.
 *
 * support-today.golden.json holds every request the support session sent at
 * f4d56da1d (the commit before this change), captured by running this file with
 * CAPTURE_GOLDEN=1 on that code; the fixture ids are written as names. It is
 * the measure of "as today".
 *
 * @jest-environment node
 */

import { readFileSync, readdirSync, writeFileSync } from 'fs';
import { join } from 'path';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import {
  DEALS,
  DEAL_KEYS,
  ORG,
  PEOPLE,
  SUBMITTER,
  missingFunction,
  named,
  requestLines,
  resetWorld,
  serviceClient,
  userClient,
  world,
  type DealKey,
  type PersonKey,
  type World,
} from '../helpers/groupsWorld';

let mockTarget: PersonKey = 'groupBroker';
jest.mock('@/lib/impersonation', () => ({
  getImpersonationSession: jest.fn(async () => ({
    target_user_id: PEOPLE[mockTarget],
    target_email: 'target-4293@fixture.example.test',
    target_name: 'Target Fixture',
  })),
}));
jest.mock('@/lib/supabase/service', () => ({ createServiceClient: jest.fn(() => serviceClient()) }));
jest.mock('@/lib/supabase/server', () => ({ createClient: jest.fn(async () => userClient()) }));
jest.mock('next/navigation', () => ({
  redirect: (to: string) => {
    throw new Error(`redirect:${to}`);
  },
  notFound: () => {
    throw new Error('notFound');
  },
  usePathname: () => '/dashboard/submissions',
  useRouter: () => ({ push: jest.fn(), refresh: jest.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href }: { children: React.ReactNode; href: string }) => <a href={href}>{children}</a>,
}));
jest.mock('@/components/submission/SubmissionListClient', () => ({
  SubmissionListClient: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
jest.mock('@/components/submission/AttachmentViewerModal', () => ({ AttachmentViewerModal: () => null }));
jest.mock('@/components/submission/MessageList', () => ({ MessageList: function MessageList() { return null; } }));
jest.mock('@/components/submission/AttachmentList', () => ({ AttachmentList: function AttachmentList() { return null; } }));
jest.mock('@/components/submission/ReviewActions', () => ({ ReviewActions: function ReviewActions() { return null; } }));
jest.mock('@/components/submission/StatusHistory', () => ({ StatusHistory: function StatusHistory() { return null; } }));
jest.mock('@/components/submission/ChecklistReview', () => ({ ChecklistReview: function ChecklistReview() { return null; } }));

import { isMissingFunction } from '@/lib/supabase/missingFunction';
import DashboardPage from '@/app/dashboard/page';
import SubmissionsPage from '@/app/dashboard/submissions/page';
import { SubmissionPhoneFilters } from '@/components/submission/SubmissionFilters';
import SubmissionDetailPage from '@/app/dashboard/submissions/[id]/page';
import { MessageList } from '@/components/submission/MessageList';
import { AttachmentList } from '@/components/submission/AttachmentList';
import { StatusHistory } from '@/components/submission/StatusHistory';
import { SubmissionVersions } from '@/components/submission/SubmissionVersions';

const SCOPE_FN = 'group_review_scope_for';
const ERROR_TEXT = 'Submissions could not be loaded. Reload the page to try again.';

let quiet: jest.SpyInstance[] = [];
beforeEach(() => {
  quiet = (['error', 'warn'] as const).map((m) => jest.spyOn(console, m).mockImplementation(() => {}));
});
afterEach(() => quiet.forEach((s) => s.mockRestore()));

function given(target: PersonKey, next: Partial<World> = {}): void {
  mockTarget = target;
  resetWorld({ signedIn: null, ...next });
}

/** The deals a piece of HTML names (an address starts with the deal's id). */
const dealsIn = (html: string): DealKey[] => DEAL_KEYS.filter((k) => html.includes(DEALS[k]));

async function dashboard() {
  const html = renderToStaticMarkup(await DashboardPage());
  // New, Resubmitted, Under Review, Needs Changes.
  const counts = [...html.matchAll(/data-stat-value="true"[^>]*>(\d+)</g)].map((m) => Number(m[1]));
  return { html, recent: dealsIn(html), counts };
}
async function list(params: Record<string, string> = {}) {
  const element = await SubmissionsPage({ searchParams: Promise.resolve(params) });
  const html = renderToStaticMarkup(element);
  return { html, deals: dealsIn(html), totals: listTotals(element) };
}

function findProps(node: unknown, type: unknown): Record<string, unknown> | null {
  if (Array.isArray(node)) {
    for (const n of node) {
      const hit = findProps(n, type);
      if (hit) return hit;
    }
    return null;
  }
  if (!React.isValidElement(node)) return null;
  const el = node as React.ReactElement<Record<string, unknown>>;
  if (el.type === type) return el.props;
  for (const value of Object.values(el.props ?? {})) {
    const hit = findProps(value, type);
    if (hit) return hit;
  }
  return null;
}

/** The numbers and agent options the list hands to its filters, which count more than the page's own rows. */
function listTotals(element: unknown) {
  const p = findProps(element, SubmissionPhoneFilters) as unknown as {
    matchingCount: number;
    scopeTotal: number;
    agents: { id: string }[];
    facets: { count: number }[];
  };
  return {
    matching: p.matchingCount,
    scope: p.scopeTotal,
    facets: p.facets.reduce((n, f) => n + f.count, 0),
    agents: p.agents.map((a) => a.id).sort(),
  };
}
const totalsOf = (heads: readonly DealKey[]) => ({
  matching: heads.length,
  scope: heads.length,
  facets: heads.length,
  agents: Array.from(new Set(heads.map((d) => PEOPLE[SUBMITTER[d]]))).sort() as string[],
});

async function detail(key: DealKey) {
  try {
    const el = await SubmissionDetailPage({ params: Promise.resolve({ id: DEALS[key] }) });
    return {
      opened: true as const,
      messages: JSON.stringify(findProps(el, MessageList)),
      attachments: JSON.stringify(findProps(el, AttachmentList)),
      history: JSON.stringify(findProps(el, StatusHistory)),
      versions: JSON.stringify(findProps(el, SubmissionVersions)),
    };
  } catch (e) {
    if ((e as Error).message !== 'notFound') throw e;
    return { opened: false as const };
  }
}

// ---------------------------------------------------------------------------
// As today
// ---------------------------------------------------------------------------

const GOLDEN = join(__dirname, 'support-today.golden.json');
const VIEWS: Record<string, () => Promise<unknown>> = {
  dashboard,
  list: () => list(),
  'list, filtered': () => list({ status: 'submitted', search: 'Fixture', agent: PEOPLE.agentOther, sort: 'oldest' }),
  board: () => list({ view: 'board', closed: '1' }),
  'detail with an earlier version': () => detail('handedOver'),
  'detail with a newer version': () => detail('handedOverV1'),
};

/** Every request of the view, sorted (parallel reads have no fixed order), without the new question itself. */
async function requestsOf(view: string): Promise<string[]> {
  world.requests = [];
  await VIEWS[view]();
  return requestLines('service').filter((l) => !l.includes(SCOPE_FN)).map(named).sort();
}

if (process.env.CAPTURE_GOLDEN) {
  it('captures the golden requests', async () => {
    given('groupBroker', { groups: false });
    const out: Record<string, string[]> = {};
    for (const view of Object.keys(VIEWS)) out[view] = await requestsOf(view);
    writeFileSync(GOLDEN, `${JSON.stringify(out, null, 2)}\n`);
  });
}
const golden = (): Record<string, string[]> => JSON.parse(readFileSync(GOLDEN, 'utf8'));


/** The P2b CONTRACT row (tracker row 3048bb6e); used until its migration is on this branch. */
const CONTRACT_SIGNATURE = 'CREATE FUNCTION public.group_review_scope_for(p_viewer uuid, p_org uuid)';
/** The golden was captured for groupBroker; another target differs only in the membership read. */
const goldenFor = (view: string, target: PersonKey): string[] =>
  golden()[view].map((l) => l.replace('user_id=eq.person:groupBroker', `user_id=eq.person:${target}`)).sort();

describe('exactly as today', () => {
  const NO_FILTER: [string, PersonKey, Partial<World>][] = [
    ['no groups, a broker', 'groupBroker', { groups: false }],
    ['no groups, an agent (whole_org false, no submitters)', 'agentIn', { groups: false }],
    ['the function is missing (a database without groups)', 'groupBroker', { missing: [SCOPE_FN] }],
    ['groups, a brokerage admin', 'admin', {}],
    ['groups, an IT admin', 'itAdmin', {}],
  ];
  it.each(NO_FILTER.flatMap(([label, target, next]) => Object.keys(VIEWS).map((view) => [label, view, target, next] as const)))(
    '%s: %s sends the same requests',
    async (_label, view, target, next) => {
      given(target, next);
      expect(await requestsOf(view)).toEqual(goldenFor(view, target));
      // The question was asked, once, and through the service client.
      expect(world.requests.filter((r) => r.url === `rpc/${SCOPE_FN}`)).toEqual([
        expect.objectContaining({ client: 'service', method: 'POST' }),
      ]);
    }
  );

  it('control: a group broker does not send the same requests (the comparison can fail)', async () => {
    given('groupBroker');
    expect(await requestsOf('list')).not.toEqual(goldenFor('list', 'groupBroker'));
  });
});

describe('what the impersonated person reviews, in a brokerage with groups', () => {
  const ALL: DealKey[] = ['agentIn', 'agentOther', 'agentNone', 'agentBoth', 'groupBroker', 'looseBroker', 'handedOver', 'handedOverV1'];
  /** Deals that open, heads listed, and the four stat cards (New, Resubmitted, Under Review, Needs Changes). */
  const EXPECTED: Record<string, { opens: DealKey[]; heads: DealKey[]; counts: number[] }> = {
    admin: { opens: ALL, heads: ALL.filter((d) => d !== 'handedOverV1'), counts: [6, 1, 0, 0] },
    itAdmin: { opens: ALL, heads: ALL.filter((d) => d !== 'handedOverV1'), counts: [6, 1, 0, 0] },
    groupBroker: {
      opens: ['agentIn', 'agentBoth', 'groupBroker', 'handedOver'],
      heads: ['agentIn', 'agentBoth', 'groupBroker', 'handedOver'],
      counts: [3, 1, 0, 0],
    },
    looseBroker: { opens: ['looseBroker'], heads: ['looseBroker'], counts: [1, 0, 0, 0] },
    agentIn: { opens: [], heads: [], counts: [0, 0, 0, 0] },
    // The other organization, which has no groups.
    outsider: { opens: ['outsider'], heads: ['outsider'], counts: [1, 0, 0, 0] },
  };
  const targets = Object.keys(EXPECTED) as PersonKey[];

  it.each(targets.flatMap((t) => DEAL_KEYS.map((d) => [t, d] as const)))('%s, deal of %s', async (target, deal) => {
    given(target);
    const page = await detail(deal);
    const children = requestLines('service').filter((l) => /submission_(messages|attachments)/.test(l));
    if (EXPECTED[target].opens.includes(deal)) {
      expect(page).toMatchObject({ opened: true });
      if (page.opened) {
        expect(page.messages).toContain(`Mail of ${DEALS[deal]}`);
        expect(page.attachments).toContain(`att-${DEALS[deal]}`);
      }
      expect(children).toHaveLength(2);
    } else {
      expect(page).toEqual({ opened: false });
      // Its messages and attachments are not even read.
      expect(children).toEqual([]);
    }
  });

  it.each(targets)('%s: list, board, recent deals and counts', async (target) => {
    const { heads, counts } = EXPECTED[target];
    given(target);
    const plain = await list();
    expect(plain.deals).toEqual(heads);
    expect(plain.totals).toEqual(totalsOf(heads));
    const board = await list({ view: 'board' });
    expect(board.deals).toEqual(heads);
    expect(board.html).toContain(`${heads.length} submission${heads.length === 1 ? '' : 's'}`);
    const home = await dashboard();
    expect(home.counts).toEqual(counts);
    expect(home.recent.every((d) => heads.includes(d) || (target.endsWith('dmin') && d === 'handedOverV1'))).toBe(true);
    expect(home.recent.length).toBe(Math.min(5, heads.length));
  });

  it('naming another group\'s agent in the agent filter lists nothing', async () => {
    given('groupBroker');
    expect((await list({ agent: PEOPLE.agentOther })).deals).toEqual([]);
    given('admin');
    expect((await list({ agent: PEOPLE.agentOther })).deals).toEqual(['agentOther']);
  });

  it('an earlier version sent by another group is left out of the history and the version links', async () => {
    given('groupBroker');
    const narrowed = await detail('handedOver');
    given('admin');
    const whole = await detail('handedOver');
    if (!narrowed.opened || !whole.opened) throw new Error('both open');
    expect(whole.history).toContain('note-handedOverV1');
    expect(whole.versions).toContain(DEALS.handedOverV1);
    expect(narrowed.history).toContain('note-handedOver"');
    expect(narrowed.history).not.toContain('note-handedOverV1');
    expect(narrowed.versions).not.toContain(DEALS.handedOverV1);
  });

  it('a newer version sent by another group is not linked', async () => {
    // agentOther's own earlier version, seen by someone who reviews only agentOther.
    given('groupBroker', {
      answers: { [SCOPE_FN]: { status: 200, body: { ok: true, has_groups: true, whole_org: false, submitters: [PEOPLE.agentOther] } } },
    });
    const page = await detail('handedOverV1');
    if (!page.opened) throw new Error('opens');
    expect(page.versions).not.toContain(DEALS.handedOver);
  });
});

describe('the question was not answered: nothing is shown', () => {
  const good = { ok: true, has_groups: true, whole_org: true, submitters: [PEOPLE.agentIn] };
  const without = (key: string) => Object.fromEntries(Object.entries(good).filter(([k]) => k !== key));
  const pg = (status: number, code: string) => ({ status, body: { code, details: null, hint: null, message: 'fixture' } });
  // Reasons: the P2b CONTRACT row. whole_org is true throughout, so a parser that skipped a check would show everything.
  const BAD: [string, { status: number; body: unknown }][] = [
    ...['not_service_role', 'missing_argument', 'not_a_member', 'unreadable'].map(
      (reason): [string, { status: number; body: unknown }] => [`refused: ${reason}`, { status: 200, body: { ok: false, reason } }]
    ),
    ['ok false beside a full answer', { status: 200, body: { ...good, ok: false } }],
    ['ok is a string', { status: 200, body: { ...good, ok: 'true' } }],
    ['null', { status: 200, body: null }],
    ['an array', { status: 200, body: [good] }],
    ...['ok', 'has_groups', 'whole_org', 'submitters'].map((k): [string, { status: number; body: unknown }] => [
      `no ${k}`,
      { status: 200, body: without(k) },
    ]),
    ['has_groups null', { status: 200, body: { ...good, has_groups: null } }],
    ['no groups but no submitters key', { status: 200, body: { ok: true, has_groups: false, whole_org: false } }],
    ['submitters null', { status: 200, body: { ...good, submitters: null } }],
    ['submitters holds a null', { status: 200, body: { ...good, submitters: [null] } }],
    ['42501 permission denied', pg(403, '42501')],
    ['42883 raised while the function ran', pg(404, '42883')],
    ['57014 cancelled', pg(500, '57014')],
    ['PGRST205, a missing table', pg(404, 'PGRST205')],
    ['a gateway page', { status: 502, body: 'Bad gateway' }],
    // supabase-js turns a 404 with an empty body into success with no data (postgrest-js PostgrestBuilder.ts).
    ['404 with an empty body', { status: 404, body: undefined }],
  ];

  it.each(BAD)('%s', async (_label, answered) => {
    given('admin', { answers: { [SCOPE_FN]: answered } });
    const listed = await list();
    expect(listed.deals).toEqual([]);
    expect(listed.html).toContain(ERROR_TEXT);
    expect(listed.totals).toEqual(totalsOf([]));
    expect((await list({ view: 'board' })).deals).toEqual([]);
    const home = await dashboard();
    expect(home.recent).toEqual([]);
    expect(home.counts).toEqual([0, 0, 0, 0]);
    expect(await detail('agentIn')).toEqual({ opened: false });
    expect(requestLines('service').filter((l) => /submission_(messages|attachments)/.test(l))).toEqual([]);
  });

  it('someone who reviews nobody sees an empty list, not the error', async () => {
    given('agentIn');
    const listed = await list();
    expect(listed.deals).toEqual([]);
    expect(listed.html).not.toContain(ERROR_TEXT);
  });
});

describe('the call', () => {
  it('names the target, the brokerage, and exactly the function\'s own arguments', async () => {
    given('groupBroker');
    await list();
    const call = world.requests.find((r) => r.url === `rpc/${SCOPE_FN}`)!;
    expect(call.body).toEqual({ p_viewer: PEOPLE.groupBroker, p_org: ORG });
    // Wrong argument names answer PGRST202, which reads as "no such function".
    const dir = join(__dirname, '../../../supabase/migrations');
    const file = readdirSync(dir).find((f) => f.startsWith('20270102100000'));
    const source = file ? readFileSync(join(dir, file), 'utf8') : CONTRACT_SIGNATURE;
    const signature = /CREATE (?:OR REPLACE )?FUNCTION public\.group_review_scope_for\(([^)]*)\)/.exec(source)?.[1] ?? '';
    expect(signature.split(',').map((a) => a.trim().split(/\s+/)[0]).sort()).toEqual(Object.keys(call.body as object).sort());
  });

  it('the missing-function answer is told apart by its code alone', () => {
    const answered = missingFunction(SCOPE_FN, { p_viewer: '', p_org: '' });
    expect(isMissingFunction(answered.body)).toBe(true);
    expect(isMissingFunction({ ...answered.body, code: '42883' })).toBe(false);
    expect(isMissingFunction({ message: answered.body.message })).toBe(false);
    expect(isMissingFunction(null)).toBe(false);
  });
});
