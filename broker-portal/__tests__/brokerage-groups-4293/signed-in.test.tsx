/**
 * Signed-in reviewers and brokerage groups — BACKLOG-4293 phase 3.
 *
 * The REAL detail page, lists, dashboard, reviewer server actions, review gate
 * and supabase-js, over the fake PostgREST in helpers/groupsWorld.ts.
 *
 * Two layers refuse another group's deal: the database (the row is not read)
 * and the portal's own check on the deal's submitter. `rowSecurity:
 * 'organization'` takes the first layer away, so only the second is measured.
 *
 * signed-in-today.golden.json holds each outcome for a brokerage without
 * groups at f4d56da1d (the commit before this change), captured by running this
 * file with CAPTURE_GOLDEN=1 on that code.
 *
 * @jest-environment node
 */

import { readFileSync, writeFileSync } from 'fs';
import { join } from 'path';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import {
  DEALS,
  DEAL_KEYS,
  ORG,
  OTHER_ORG,
  PEOPLE,
  SUBMITTER,
  resetWorld,
  reviews,
  serviceClient,
  userClient,
  world,
  type DealKey,
  type PersonKey,
  type World,
} from '../helpers/groupsWorld';

jest.mock('@/lib/impersonation', () => ({ getImpersonationSession: jest.fn(async () => null) }));
jest.mock('@/lib/supabase/service', () => ({ createServiceClient: jest.fn(() => serviceClient()) }));
jest.mock('@/lib/supabase/server', () => ({ createClient: jest.fn(async () => userClient()) }));
jest.mock('next/cache', () => ({ revalidatePath: jest.fn() }));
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
jest.mock('@/components/submission/MessageList', () => ({ MessageList: () => null }));
jest.mock('@/components/submission/AttachmentList', () => ({ AttachmentList: () => null }));
jest.mock('@/components/submission/ReviewActions', () => ({ ReviewActions: function ReviewActions() { return null; } }));
jest.mock('@/components/submission/StatusHistory', () => ({ StatusHistory: () => null }));
jest.mock('@/components/submission/ChecklistReview', () => ({ ChecklistReview: function ChecklistReview() { return null; } }));

import DashboardPage from '@/app/dashboard/page';
import SubmissionsPage from '@/app/dashboard/submissions/page';
import { SubmissionPhoneFilters } from '@/components/submission/SubmissionFilters';
import SubmissionDetailPage from '@/app/dashboard/submissions/[id]/page';
import { ReviewActions } from '@/components/submission/ReviewActions';
import { ChecklistReview } from '@/components/submission/ChecklistReview';
import {
  addChecklistAtReview,
  removeChecklistAtReview,
  restoreChecklistAtReview,
  setReviewerCheck,
} from '@/lib/actions/submissionChecklists';
import { NO_CAPABILITIES, getReviewCapabilities, type ReviewedSubmission } from '@/lib/submissions/reviewAccess';

let quiet: jest.SpyInstance[] = [];
beforeEach(() => {
  quiet = (['error', 'warn'] as const).map((m) => jest.spyOn(console, m).mockImplementation(() => {}));
});
afterEach(() => quiet.forEach((s) => s.mockRestore()));

const VIEWERS: PersonKey[] = ['admin', 'itAdmin', 'groupBroker', 'looseBroker', 'agentIn', 'outsider'];
const PAIRS = VIEWERS.flatMap((v) => DEAL_KEYS.map((d) => [v, d] as const));

/** Each reviewer action, and the database function it calls when admitted. */
const ACTIONS = {
  setReviewerCheck: [(id: string) => setReviewerCheck(id, 'item-4293', true), 'set_submission_checklist_reviewer_check'],
  addChecklistAtReview: [(id: string) => addChecklistAtReview(id, 'template-4293'), 'add_submission_checklist_at_review'],
  removeChecklistAtReview: [(id: string) => removeChecklistAtReview(id, 'hdr-4293'), 'remove_submission_checklist_at_review'],
  restoreChecklistAtReview: [(id: string) => restoreChecklistAtReview(id, 'hdr-4293'), 'restore_submission_checklist_at_review'],
} as const;
type ActionName = keyof typeof ACTIONS;
const ACTION_NAMES = Object.keys(ACTIONS) as ActionName[];

function given(viewer: PersonKey, next: Partial<World> = {}): void {
  resetWorld({ signedIn: viewer, ...next });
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

/** What opening a deal gives: refused, or what the page lets this person do. */
async function open(deal: DealKey): Promise<string> {
  try {
    const el = await SubmissionDetailPage({ params: Promise.resolve({ id: DEALS[deal] }) });
    // The page marks the deal under review without waiting for it.
    await new Promise((r) => setTimeout(r, 0));
    const marked = world.requests.some((r) => r.method === 'PATCH');
    const tick = findProps(el, ChecklistReview)?.canTick;
    const decide = findProps(el, ReviewActions)?.canDecide;
    return `tick:${String(tick)} decide:${String(decide)} marked:${String(marked)}`;
  } catch (e) {
    return (e as Error).message;
  }
}

/** 'ok', or the refusal reason; plus whether the write function was reached. */
async function act(name: ActionName, deal: DealKey): Promise<string> {
  world.requests = [];
  const [run, fn] = ACTIONS[name];
  const result = await run(DEALS[deal]);
  const reached = world.requests.some((r) => r.url === `rpc/${fn}`);
  return `${result.ok ? 'ok' : result.reason} reached:${String(reached)}`;
}

const dealsIn = (html: string): DealKey[] => DEAL_KEYS.filter((k) => html.includes(DEALS[k]));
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

async function lists(): Promise<{ list: DealKey[]; board: DealKey[]; recent: DealKey[]; counts: number[] }> {
  const list = dealsIn(renderToStaticMarkup(await SubmissionsPage({ searchParams: Promise.resolve({}) })));
  const board = dealsIn(renderToStaticMarkup(await SubmissionsPage({ searchParams: Promise.resolve({ view: 'board' }) })));
  const dashboard = renderToStaticMarkup(await DashboardPage());
  // New, Resubmitted, Under Review, Needs Changes.
  const counts = [...dashboard.matchAll(/data-stat-value="true"[^>]*>(\d+)</g)].map((m) => Number(m[1]));
  return { list, board, recent: dealsIn(dashboard), counts };
}

// ---------------------------------------------------------------------------
// As today, for a brokerage without groups
// ---------------------------------------------------------------------------

const GOLDEN = join(__dirname, 'signed-in-today.golden.json');

async function everyOutcome(next: Partial<World> = {}): Promise<Record<string, string>> {
  const out: Record<string, string> = {};
  for (const [viewer, deal] of PAIRS) {
    given(viewer, { groups: false, ...next });
    out[`${viewer} opens ${deal}`] = await open(deal);
    for (const name of ACTION_NAMES) {
      given(viewer, { groups: false, ...next });
      out[`${viewer} ${name} ${deal}`] = await act(name, deal);
    }
  }
  for (const viewer of ['admin', 'groupBroker', 'looseBroker'] as const) {
    given(viewer, { groups: false, ...next });
    out[`${viewer} lists`] = JSON.stringify(await lists());
  }
  return out;
}

if (process.env.CAPTURE_GOLDEN) {
  it('captures the golden outcomes', async () => {
    writeFileSync(GOLDEN, `${JSON.stringify(await everyOutcome(), null, 2)}\n`);
  }, 60000);
}
const golden = (): Record<string, string> => JSON.parse(readFileSync(GOLDEN, 'utf8'));


const PREDICATE = 'can_review_submission_of';
const asked = (fn: string) => world.requests.filter((r) => r.url === `rpc/${fn}`).map((r) => r.body);

describe('a brokerage without groups is exactly as today', () => {
  it('every outcome equals the captured one', async () => {
    expect(await everyOutcome()).toEqual(golden());
  }, 60000);

  it('and so it is on a database without the group functions', async () => {
    expect(await everyOutcome({ missing: [PREDICATE] })).toEqual(golden());
  }, 60000);
});

/** The deals each person reviews in a brokerage with groups, written out by hand. */
const REVIEWED: Record<string, DealKey[]> = {
  admin: ['agentIn', 'agentOther', 'agentNone', 'agentBoth', 'groupBroker', 'looseBroker', 'handedOver', 'handedOverV1'],
  itAdmin: ['agentIn', 'agentOther', 'agentNone', 'agentBoth', 'groupBroker', 'looseBroker', 'handedOver', 'handedOverV1'],
  groupBroker: ['agentIn', 'agentBoth', 'groupBroker', 'handedOver'],
  looseBroker: ['looseBroker'],
  agentIn: [],
  outsider: ['outsider'],
};
/** Deals a person may read without reviewing them: an agent's own. */
const readsOwn = (viewer: PersonKey, deal: DealKey) => SUBMITTER[deal] === viewer;

describe('a brokerage with groups', () => {
  it('the fixture database answers the written table', () => {
    resetWorld();
    for (const [viewer, deal] of PAIRS) {
      const org = deal === 'outsider' ? OTHER_ORG : ORG;
      expect([viewer, deal, reviews(viewer, org, PEOPLE[SUBMITTER[deal]])]).toEqual([viewer, deal, REVIEWED[viewer].includes(deal)]);
    }
  });

  describe.each(['groups', 'organization'] as const)('row security by %s', (rowSecurity) => {
    it.each(PAIRS)('%s opens the deal of %s', async (viewer, deal) => {
      given(viewer, { rowSecurity });
      const outcome = await open(deal);
      const readable =
        REVIEWED[viewer].includes(deal) || (rowSecurity === 'organization' && viewer !== 'outsider' && deal !== 'outsider');
      if (viewer === 'agentIn') expect(outcome).toBe('redirect:/dashboard');
      else if (!readable) expect(outcome).toBe('notFound');
      // Readable but not reviewed: nothing to tick, nothing to decide, not marked under review.
      else if (!REVIEWED[viewer].includes(deal)) expect(outcome).toBe('tick:false decide:undefined marked:false');
      else expect(outcome).toBe(golden()[`${viewer} opens ${deal}`]);
    });

    it.each(ACTION_NAMES.flatMap((name) => PAIRS.map(([v, d]) => [name, v, d] as const)))(
      '%s called directly by %s with the deal of %s',
      async (name, viewer, deal) => {
        given(viewer, { rowSecurity });
        const outcome = await act(name, deal);
        expect(outcome).toBe(REVIEWED[viewer].includes(deal) ? 'ok reached:true' : 'not_authorized reached:false');
        const org = deal === 'outsider' ? OTHER_ORG : ORG;
        const sameOrg = (viewer === 'outsider') === (deal === 'outsider');
        const read =
          REVIEWED[viewer].includes(deal) || readsOwn(viewer, deal) ||
          (rowSecurity === 'organization' && sameOrg && viewer !== 'agentIn');
        // Asked about this deal's submitter, or not at all when the deal was not readable.
        expect(asked(PREDICATE)).toEqual(read ? [{ p_org_id: org, p_submitter: PEOPLE[SUBMITTER[deal]] }] : []);
        expect(asked('can_review_submission')).toEqual([]);
      }
    );
  });

  it.each([
    ['groupBroker', ['agentIn', 'agentBoth', 'groupBroker', 'handedOver'], [3, 1, 0, 0]],
    ['looseBroker', ['looseBroker'], [1, 0, 0, 0]],
    ['admin', ['agentIn', 'agentOther', 'agentNone', 'agentBoth', 'groupBroker', 'looseBroker', 'handedOver'], [6, 1, 0, 0]],
  ] as const)('%s: list, board, recent deals and counts', async (viewer, heads, counts) => {
    given(viewer);
    const seen = await lists();
    expect(seen.list).toEqual(heads);
    expect(seen.board).toEqual(heads);
    expect(seen.recent.every((d) => (heads as readonly string[]).includes(d))).toBe(true);
    expect(seen.counts).toEqual(counts);
    expect(listTotals(await SubmissionsPage({ searchParams: Promise.resolve({}) }))).toEqual(totalsOf(heads));
  });
});

describe('the review question fails closed', () => {
  const pg = (status: number, code: string) => ({ status, body: { code, details: null, hint: null, message: 'fixture' } });
  it.each([
    ['42501', pg(403, '42501')],
    ['42883 raised while it ran', pg(404, '42883')],
    ['a server error', pg(500, 'XX000')],
    ['null', { status: 200, body: null }],
    ['the string "true"', { status: 200, body: 'true' }],
  ])('%s refuses, without asking the organization-wide question', async (_label, answered) => {
    for (const name of ACTION_NAMES) {
      given('admin', { answers: { [PREDICATE]: answered } });
      expect(await act(name, 'agentIn')).toBe('not_authorized reached:false');
      expect(asked('can_review_submission')).toEqual([]);
    }
    given('admin', { answers: { [PREDICATE]: answered } });
    expect(await open('agentIn')).toBe('tick:false decide:undefined marked:false');
  });

  it('a submission without a submitter is refused, not asked about', async () => {
    given('admin', { missing: [PREDICATE] });
    expect(await getReviewCapabilities({ organization_id: ORG } as ReviewedSubmission)).toMatchObject({
      canTick: NO_CAPABILITIES.canTick,
      canDecide: NO_CAPABILITIES.canDecide,
    });
    expect(asked(PREDICATE)).toEqual([]);
    expect(asked('can_review_submission')).toEqual([]);
  });

  it('the arguments are the migration\'s own (a wrong name reads as a missing function)', async () => {
    given('admin');
    await act('setReviewerCheck', 'agentIn');
    const sql = readFileSync(join(__dirname, '../../../supabase/migrations/20261230100000_backlog_4293_groups.sql'), 'utf8');
    const signature = /FUNCTION public\.can_review_submission_of\(([^)]*)\)/.exec(sql)![1];
    expect(signature.split(',').map((a) => a.trim().split(/\s+/)[0])).toEqual(Object.keys(asked(PREDICATE)[0] as object));
  });
});
