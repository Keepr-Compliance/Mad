/**
 * Route audit — BACKLOG-3080 (C-audit).
 *
 * The floor is: the welcome dashboard, the person's own support tickets, and
 * My Account. EVERYTHING else must be refused on the server to a brokerage
 * agent and to the owner of a personal organization — by the page or action
 * itself, not by middleware. Pages are invoked directly here, so middleware is
 * not in the path; server actions never pass through middleware at all.
 *
 * Every refused entry is also run for a brokerage ADMIN, who must get through.
 * That is what shows the harness can tell admission from refusal.
 *
 * The emulator is the client behind `createClient`, `getDataClient` and the
 * service client, so every table read before a refusal is recorded.
 *
 * Set completeness: every page under app/dashboard, every export of every
 * 'use server' module, and every route handler under app/ is discovered from
 * disk and must be classified below. A new page, action or handler nobody
 * classified turns this file red.
 */

import { readdirSync, readFileSync, statSync } from 'fs';
import { join, relative, win32 } from 'path';
import {
  FIXTURE_BROKERAGE_ORG_ID,
  FIXTURE_INVITE_ID,
  FIXTURE_OTHER_USER_ID,
  FIXTURE_PERSONAL_ORG_ID,
  FIXTURE_USER_ID,
  brokerageMembership,
  createPostgrestEmulator,
  pendingInvite,
  personalMembership,
  type Row,
} from '../helpers/postgrestEmulator';

const mockEmulator = createPostgrestEmulator();
const mockGetUser = jest.fn();
/**
 * can_edit_checklist_templates, transcribed from
 * supabase/migrations/20260925044046_backlog_3535_solo_checklists.sql: the
 * caller is a member of p_org_id AND (role is broker / admin / it_admin OR the
 * caller is that organization's personal owner) AND the feature is allowed.
 * The feature half is taken as ON, the same convention as the forced-ON
 * feature-gate mock below. Reads the fixture rows directly so the read log the
 * refusal rows assert on is unchanged. Every other RPC answers null.
 *
 * BACKLOG-3917: production's definitions of this function,
 * can_create_own_checklist_templates and can_review_submission(_of) now also
 * require member_status_grants_access(license_status) (migration
 * 20261014002359). The three emulations below KEEP the earlier shape on
 * purpose: the BACKLOG-3917 block at the end of this file proves the portal
 * refuses a deactivated member on its own, which is only observable while the
 * emulated database would still have said yes.
 */
/**
 * BACKLOG-3513 PR-3b: ONE shared report in the brokerage, so /dashboard/reports/d/[id] renders for the
 * admitted personas and its no-write / no-table-read checks run on a real page, not only on notFound.
 * Shape transcribed from broker_report_def_get (migrations 20261112200000 + 20261112210000). Every
 * caller is a viewer: the emulation decides nothing, the report gate decides who reaches it.
 */
const SHARED_REPORT_DEF_ID = '00000000-0000-4000-8000-0000003513e1'; // pii-allow-uuid: invented fixture id
function mockSharedReportDefinition(defId: unknown) {
  if (defId !== SHARED_REPORT_DEF_ID) return null;
  return {
    id: SHARED_REPORT_DEF_ID,
    organization_id: FIXTURE_BROKERAGE_ORG_ID,
    dataset_key: 'submissions',
    name: 'Shared fixture report',
    description: null,
    definition: { filters: {}, sort: null },
    row_scope: 'all',
    general_access: 'organization',
    level: 'viewer',
    owner: { name: 'Fixture Owner', is_you: false },
    updated_at: '2026-11-12T10:00:00+00:00',
    reassign_available: false,
  };
}
/** The shared-report write functions (migrations 20261112200000 + 20261112220000). No page may call one. */
const REPORT_WRITE_RPCS = [
  'broker_report_def_create', 'broker_report_def_update', 'broker_report_def_delete', 'broker_report_share_set',
  'broker_report_share_remove', 'broker_report_set_general_access', 'broker_report_transfer', 'broker_report_reassign',
];
const CHECKLIST_EDITOR_ROLES = ['broker', 'admin', 'it_admin'];
function canEditChecklistTemplates(orgId: unknown): boolean {
  return (mockEmulator.state.rows.organization_members ?? []).some((m) => {
    const org = m.organizations as { personal_owner_user_id?: string | null } | undefined;
    return (
      m.organization_id === orgId &&
      m.user_id === FIXTURE_USER_ID &&
      (CHECKLIST_EDITOR_ROLES.includes(m.role as string) || org?.personal_owner_user_id === m.user_id)
    );
  });
}
/**
 * can_create_own_checklist_templates, transcribed from
 * supabase/migrations/20261001054306_backlog_3618_agent_checklist_templates.sql
 * §2: the caller is a member of p_org_id (any role) AND the feature is
 * allowed (taken as ON, same convention as above). BACKLOG-3618 deliberately
 * admits brokerage agents to the Checklists page through this function.
 */
function canCreateOwnChecklistTemplates(orgId: unknown): boolean {
  return (mockEmulator.state.rows.organization_members ?? []).some(
    (m) => m.organization_id === orgId && m.user_id === FIXTURE_USER_ID
  );
}
/**
 * can_review_submission_of (20261230100000_backlog_4293_groups.sql): the
 * caller is a member of p_org_id with role broker / admin / it_admin
 * (can_review_submission, 20260925073000 §3) AND the group rule for
 * p_submitter. No organization here has groups, except that a submitter in
 * `mockOutsideMyGroups` is one the caller does not review.
 * No feature term (the reviewer RPCs check the feature themselves).
 */
const SUBMISSION_REVIEWER_ROLES = ['broker', 'admin', 'it_admin'];
let mockOutsideMyGroups: string[] = [];
function canReviewSubmissionOf(orgId: unknown, submitter: unknown): boolean {
  return !mockOutsideMyGroups.includes(submitter as string) && (mockEmulator.state.rows.organization_members ?? []).some(
    (m) =>
      m.organization_id === orgId &&
      m.user_id === FIXTURE_USER_ID &&
      SUBMISSION_REVIEWER_ROLES.includes(m.role as string)
  );
}
const mockRpc = jest.fn(async (name: string, args?: Record<string, unknown>) =>
  // BACKLOG-3853 PR-2B: no brokerage in this file is suspended.
  name === 'org_billing_suspended'
    ? { data: false, error: null }
    : name === 'can_edit_checklist_templates'
    ? { data: canEditChecklistTemplates(args?.p_org_id), error: null }
    : name === 'can_create_own_checklist_templates'
      ? { data: canCreateOwnChecklistTemplates(args?.p_org_id), error: null }
    : name === 'can_review_submission_of'
      ? { data: canReviewSubmissionOf(args?.p_org_id, args?.p_submitter), error: null }
    : name === 'broker_report_def_get'
      ? { data: mockSharedReportDefinition(args?.p_def), error: null }
      : { data: null, error: null }
);

jest.mock('@/lib/supabase/server', () => ({
  createClient: jest.fn(async () => ({
    auth: { getUser: mockGetUser, signOut: jest.fn(async () => ({ error: null })) },
    from: (table: string) => mockEmulator.from(table),
    rpc: mockRpc,
  })),
}));
jest.mock('@/lib/supabase/service', () => ({
  createServiceClient: jest.fn(() => ({
    from: (table: string) => mockEmulator.from(table),
    rpc: mockRpc,
  })),
}));
jest.mock('@/lib/impersonation', () => ({
  getImpersonationSession: jest.fn(async () => null),
}));
// Every fail-closed feature check is forced ON, so a refusal below can only be
// the role check. A feature check doing the refusing would hide a deleted gate.
jest.mock('@/lib/feature-gate', () => ({
  ...jest.requireActual('@/lib/feature-gate'),
  isFeatureEnabledFailClosed: jest.fn(async () => true),
  // BACKLOG-3593: the My Transactions gate answers from one fetched feature set
  // with isFeatureEnabledStrict (fail-closed); forced ON for the same reason.
  isFeatureEnabledStrict: jest.fn(() => true),
}));
jest.mock('@/lib/email', () => ({
  sendInviteEmail: jest.fn(async () => ({ success: true, outcome: 'sent' })),
}));
jest.mock('@sentry/nextjs', () => ({
  captureException: jest.fn(),
  captureMessage: jest.fn(),
  addBreadcrumb: jest.fn(),
}));
jest.mock('next/cache', () => ({ revalidatePath: jest.fn() }));
// BACKLOG-4238: the consent page, the AI apps page and their actions read the
// raw Cookie header through this module (next/headers throws outside a request
// scope). Only this module is replaced; nothing else in this file reads it.
const mockReadAccountRequest = jest.fn(async () => ({ impersonating: false, binding: null as string | null }));
jest.mock('@/lib/mcp/account/request', () => ({ readAccountRequest: () => mockReadAccountRequest() }));
// BACKLOG-3851: a pass-through spy on the plan view every billing action acts
// on, so a case can assert WHICH organization it resolved (the real function
// runs; nothing is stubbed).
const mockGetAgentPlanView = jest.fn();
jest.mock('@/lib/billing/agentPlan', () => {
  const actual = jest.requireActual('@/lib/billing/agentPlan');
  mockGetAgentPlanView.mockImplementation(actual.getAgentPlanView);
  return { ...actual, getAgentPlanView: (...a: unknown[]) => mockGetAgentPlanView(...a) };
});
// BACKLOG-3847: the billing page and actions read Agent prices from Stripe; no network.
jest.mock('stripe', () => ({
  __esModule: true,
  default: jest.fn().mockImplementation(() => ({
    prices: { list: jest.fn(async () => ({ object: 'list', data: [], has_more: false, url: '/v1/prices' })) },
  })),
}));
// Presentation only: these submission-detail components pull browser-only
// modules at import time. The gate under test runs before any of them.
jest.mock('@/components/submission/MessageList', () => ({ MessageList: () => null }));
jest.mock('@/components/submission/ReviewActions', () => ({ ReviewActions: () => null }));
jest.mock('@/components/submission/AttachmentList', () => ({ AttachmentList: () => null }));
jest.mock('@/components/submission/StatusHistory', () => ({ StatusHistory: () => null }));
jest.mock('@/components/submission/ChecklistReview', () => ({ ChecklistReview: () => null }));

class Redirect extends Error {
  constructor(public readonly to: string) {
    super('NEXT_REDIRECT');
  }
}
class NotFound extends Error {
  constructor() {
    super('NEXT_NOT_FOUND');
  }
}
jest.mock('next/navigation', () => ({
  redirect: (to: string) => {
    throw new Redirect(to);
  },
  notFound: () => {
    throw new NotFound();
  },
}));

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

/** A colleague in the same brokerage — the target of the user-admin actions. */
const TARGET_MEMBER_ID = '00000000-0000-4000-8000-000000308010'; // pii-allow-uuid: invented fixture id
const TARGET_MEMBER: Row = {
  id: TARGET_MEMBER_ID,
  user_id: FIXTURE_OTHER_USER_ID,
  role: 'agent',
  organization_id: FIXTURE_BROKERAGE_ORG_ID,
  license_status: 'active',
  invited_email: null,
  invited_by: null,
};
const INVITE = pendingInvite('invitee-3080@fixture.example.test', 'agent');
/** A checklist template in the brokerage, for the admitted-admin control only. */
const TEMPLATE_ID = '00000000-0000-4000-8000-000000308020'; // pii-allow-uuid: invented fixture id
/** A checklist template in the personal organization, for the admitted-owner control only (BACKLOG-3535). */
const PERSONAL_TEMPLATE_ID = '00000000-0000-4000-8000-000000353520'; // pii-allow-uuid: invented fixture id
/** BACKLOG-3618: the fixture user's OWN template in the brokerage. */
const OWN_TEMPLATE_ID = '00000000-0000-4000-8000-000000361801'; // pii-allow-uuid: invented fixture id
/** BACKLOG-3618: another member's own template in the brokerage (RLS hides it; the page check must too). */
const PEER_TEMPLATE_ID = '00000000-0000-4000-8000-000000361802'; // pii-allow-uuid: invented fixture id

/** BACKLOG-3080 (My Transactions): the fixture user's OWN submission in the brokerage. */
const OWN_SUBMISSION_ID = '00000000-0000-4000-8000-000000308031'; // pii-allow-uuid: invented fixture id

const second = (row: Row): Row => ({ ...row, id: `${row.id as string}-second` });

const PERSONAS = {
  'brokerage agent': [brokerageMembership('agent')],
  'personal-org owner': [personalMembership()],
  '[agent, broker] (two brokerage rows)': [brokerageMembership('agent'), second(brokerageMembership('broker'))],
} as const;
const ADMIN = [brokerageMembership('admin')];

function given(memberships: readonly Row[]): void {
  mockGetUser.mockResolvedValue({
    data: { user: { id: FIXTURE_USER_ID, email: 'floor-fixture-3080@fixture.example.test', user_metadata: {} } },
  });
  mockEmulator.reset();
  mockEmulator.set({
    columnPresent: true,
    rows: {
      organization_members: [...memberships, TARGET_MEMBER, INVITE],
      checklist_templates: [
        {
          id: TEMPLATE_ID,
          organization_id: FIXTURE_BROKERAGE_ORG_ID,
          name: 'Fixture template',
          created_by: null,
          updated_by: null,
          archived_by: null,
          archived_at: null,
          updated_at: '2026-09-01T00:00:00Z',
          owner_user_id: null,
          include_in_submission: true,
          checklist_template_items: [],
        },
        {
          id: OWN_TEMPLATE_ID,
          organization_id: FIXTURE_BROKERAGE_ORG_ID,
          name: 'Fixture own template',
          created_by: null,
          updated_by: null,
          archived_by: null,
          archived_at: null,
          updated_at: '2026-09-01T00:00:00Z',
          owner_user_id: FIXTURE_USER_ID,
          include_in_submission: true,
          checklist_template_items: [],
        },
        {
          id: PEER_TEMPLATE_ID,
          organization_id: FIXTURE_BROKERAGE_ORG_ID,
          name: 'Fixture peer template',
          created_by: null,
          updated_by: null,
          archived_by: null,
          archived_at: null,
          updated_at: '2026-09-01T00:00:00Z',
          owner_user_id: FIXTURE_OTHER_USER_ID,
          include_in_submission: true,
          checklist_template_items: [],
        },
        {
          id: PERSONAL_TEMPLATE_ID,
          organization_id: FIXTURE_PERSONAL_ORG_ID,
          name: 'Fixture personal template',
          created_by: null,
          updated_by: null,
          archived_by: null,
          archived_at: null,
          updated_at: '2026-09-01T00:00:00Z',
          owner_user_id: null,
          include_in_submission: true,
          checklist_template_items: [],
        },
      ],
      transaction_submissions: [
        {
          id: 'sub-3080-audit',
          organization_id: FIXTURE_BROKERAGE_ORG_ID,
          submitted_by: FIXTURE_OTHER_USER_ID,
          status: 'submitted',
          property_address: 'Audit Fixture Street',
          created_at: '2026-09-01T00:00:00Z',
          // Integer counters (default 0 in public.transaction_submissions) the detail page prints.
          message_count: 0,
          attachment_count: 0,
        },
        {
          id: OWN_SUBMISSION_ID,
          organization_id: FIXTURE_BROKERAGE_ORG_ID,
          submitted_by: FIXTURE_USER_ID,
          status: 'submitted',
          property_address: 'Own Audit Fixture Street',
          created_at: '2026-09-01T00:00:00Z',
          message_count: 0,
          attachment_count: 0,
          status_history: [],
        },
      ],
    },
  });
}

const tablesRead = () => Array.from(new Set(mockEmulator.state.selects.map((s) => s.table))).sort();

type Outcome =
  | { redirect: string }
  | { notFound: true }
  | { element: string }
  | { threw: string }
  | { returned: unknown };

async function run(fn: () => unknown): Promise<Outcome> {
  try {
    const value = await fn();
    if (value && typeof value === 'object' && '$$typeof' in (value as object)) {
      const type = (value as { type: unknown }).type;
      return { element: typeof type === 'function' ? type.name : String(type) };
    }
    return { returned: value };
  } catch (e) {
    if (e instanceof Redirect) return { redirect: e.to };
    if (e instanceof NotFound) return { notFound: true };
    return { threw: e instanceof Error ? e.message : String(e) };
  }
}

// ---------------------------------------------------------------------------
// Pages
// ---------------------------------------------------------------------------

const idParams = (id: string) => ({ params: Promise.resolve({ id }) });

interface PageEntry {
  invoke: () => Promise<unknown>;
  /** The same page as the personal-org owner would open it, where the id differs. */
  invokeAsOwner?: () => Promise<unknown>;
  /** The refusal every floor persona must get. */
  refused: Outcome;
}

const REFUSED_PAGES: Record<string, PageEntry> = {
  // The BROKER content of /dashboard is refused: a floor user gets the floor
  // view instead, and the submissions query never runs.
  'app/dashboard/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/page')).default(),
    refused: { element: 'FloorDashboard' },
  },
  'app/dashboard/submissions/page.tsx': {
    invoke: async () =>
      (await import('@/app/dashboard/submissions/page')).default({ searchParams: Promise.resolve({}) }),
    refused: { redirect: '/dashboard' },
  },
  'app/dashboard/submissions/[id]/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/submissions/[id]/page')).default(idParams('sub-3080-audit')),
    refused: { redirect: '/dashboard' },
  },
  'app/dashboard/users/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/users/page')).default({}),
    refused: { redirect: '/dashboard' },
  },
  'app/dashboard/users/[id]/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/users/[id]/page')).default(idParams(TARGET_MEMBER_ID)),
    refused: { redirect: '/dashboard' },
  },
  'app/dashboard/settings/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/settings/page')).default(),
    refused: { redirect: '/dashboard' },
  },
  'app/dashboard/settings/scim/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/settings/scim/page')).default(),
    refused: { notFound: true },
  },
  // BACKLOG-3962: domain verification; admin / IT admin of the brokerage only.
  'app/dashboard/settings/domain/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/settings/domain/page')).default(),
    refused: { redirect: '/dashboard' },
  },
  // BACKLOG-4007 PR-3: the setup guide is for a brokerage's broker/admin only.
  'app/dashboard/setup/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/setup/page')).default({ searchParams: Promise.resolve({}) }),
    refused: { redirect: '/dashboard' },
  },
};

/** The floor: open to every portal user. Scoping of their data is covered elsewhere. */
const FLOOR_PAGES = [
  'app/dashboard/account/page.tsx',
  'app/dashboard/support/page.tsx',
  'app/dashboard/support/new/page.tsx',
  'app/dashboard/support/[id]/page.tsx',
];

/**
 * D4: these carry their own gate (lib/checklist-access.ts). BACKLOG-3535 admits
 * the owner of a personal organization (feature on).
 *
 * BACKLOG-3618 CHANGED THIS DELIBERATELY: a brokerage agent is now ADMITTED to
 * the list and to /new (their own checklists; the brokerage's read-only),
 * through can_create_own_checklist_templates. What still refuses an agent is
 * a brokerage template's editor (`[id]` on TEMPLATE_ID) and another member's
 * own template (PEER_TEMPLATE_ID). `refused` below is what a REFUSED agent
 * gets; AGENT_ADMITTED_PAGES lists the pages that no longer refuse them.
 */
const OWN_GATE_PAGES: Record<string, PageEntry> = {
  'app/dashboard/checklists/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/checklists/page')).default(),
    refused: { notFound: true },
  },
  'app/dashboard/checklists/new/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/checklists/new/page')).default(),
    refused: { notFound: true },
  },
  'app/dashboard/checklists/[id]/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/checklists/[id]/page')).default(idParams(TEMPLATE_ID)),
    invokeAsOwner: async () =>
      (await import('@/app/dashboard/checklists/[id]/page')).default(idParams(PERSONAL_TEMPLATE_ID)),
    refused: { notFound: true },
  },
};
/**
 * Who the own gate refuses. The gate asks the database one question per
 * organization, can_edit_checklist_templates(org), so the refusing personas are
 * those whose chosen organization holds no editor row for them:
 * - a brokerage agent;
 * - a brokerage agent who also owns a personal organization: the brokerage row
 *   wins and there is no fall-through to the personal organization.
 * The shared '[agent, broker] (two brokerage rows)' persona is not used here:
 * both rows sit in ONE organization, a state UNIQUE (organization_id, user_id)
 * on organization_members rules out, and the database rule admits any editor
 * row in the organization.
 */
const OWN_GATE_PERSONAS = {
  'brokerage agent': PERSONAS['brokerage agent'],
  '[brokerage agent, personal-org owner]': [brokerageMembership('agent'), personalMembership()],
} as const;
const ownGatePersonaNames = Object.keys(OWN_GATE_PERSONAS) as (keyof typeof OWN_GATE_PERSONAS)[];
/** BACKLOG-3618: pages a brokerage agent now reaches (feature on). */
const AGENT_ADMITTED_PAGES = ['app/dashboard/checklists/page.tsx', 'app/dashboard/checklists/new/page.tsx'];
const editPage = (id: string) => async () => (await import('@/app/dashboard/checklists/[id]/page')).default(idParams(id));

/**
 * BACKLOG-3080 (My Transactions): gated by lib/my-transactions-access.ts. Only a
 * floor user routed on a BROKERAGE row is admitted (feature checks are forced
 * ON in this file, so the admitted persona gets the real page, not the plan
 * message; key-off, key-absent and key-error are covered in
 * my-transactions.test.tsx with the feature gate unmocked). Everyone else gets
 * notFound() before any submission is read, including broker/admin/it_admin
 * (their own rows are in the review queue). '[agent, broker] (two brokerage
 * rows)' is not used: UNIQUE (organization_id, user_id) rules it out.
 */
const PLAN_GATED_PAGES: Record<string, PageEntry> = {
  'app/dashboard/my-transactions/page.tsx': {
    invoke: async () =>
      (await import('@/app/dashboard/my-transactions/page')).default({ searchParams: Promise.resolve({}) }),
    refused: { notFound: true },
  },
  'app/dashboard/my-transactions/[id]/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/my-transactions/[id]/page')).default(idParams(OWN_SUBMISSION_ID)),
    refused: { notFound: true },
  },
};
/** BACKLOG-3844: the page refuses everyone but a personal-org owner and a full-portal user. */
const BILLING_PAGES: Record<string, PageEntry> = {
  'app/dashboard/billing/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/billing/page')).default({}),
    refused: { notFound: true },
  },
};

/**
 * BACKLOG-3505: the Reports pages, gated by lib/reports/report-gate.ts.
 * BACKLOG-3513 PR-3a registers Submissions (agent-scoped), so with the feature
 * forced on in this file the index and the report open for a brokerage agent
 * and every full role, and refuse a personal-org owner. The per-role rule is
 * covered in __tests__/reports-3505 and __tests__/reports-3513.
 */
const REPORTS_PAGES: Record<string, PageEntry & { admitted?: Outcome }> = {
  'app/dashboard/reports/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/reports/page')).default(),
    refused: { notFound: true },
  },
  'app/dashboard/reports/submissions/page.tsx': {
    invoke: async () =>
      (await import('@/app/dashboard/reports/submissions/page')).default({ searchParams: Promise.resolve({}) }),
    refused: { notFound: true },
    // BACKLOG-3513 PR-3b: the page returns the shared report body.
    admitted: { element: 'SubmissionsReportBody' },
  },
  // BACKLOG-3513 PR-3b: one shared report (the emulator holds one definition, see
  // mockSharedReportDefinition): admitted personas get the report body.
  'app/dashboard/reports/d/[id]/page.tsx': {
    invoke: async () =>
      (await import('@/app/dashboard/reports/d/[id]/page')).default({
        params: Promise.resolve({ id: SHARED_REPORT_DEF_ID }),
        searchParams: Promise.resolve({}),
      }),
    refused: { notFound: true },
    admitted: { element: 'SubmissionsReportBody' },
  },
};
const REPORTS_REFUSED = { 'personal-org owner': [personalMembership()] } as const;
const REPORTS_ADMITTED = {
  'brokerage agent': [brokerageMembership('agent')],
  '[agent, broker] (two brokerage rows)': [brokerageMembership('agent'), second(brokerageMembership('broker'))],
  'brokerage broker': [brokerageMembership('broker')],
  'brokerage admin': ADMIN,
  'brokerage it_admin': [brokerageMembership('it_admin')],
} as const;

/**
 * BACKLOG-4238: the AI apps pages. Every portal user may connect an AI app, so
 * no persona is refused by role; the gate is MCP_ENABLED (+ MCP_PUBLIC_ORIGIN).
 * With MCP off both pages are notFound() for every persona, before any read.
 */
const MCP_GATED_PAGES: Record<string, PageEntry> = {
  'app/dashboard/account/ai-apps/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/account/ai-apps/page')).default({ searchParams: Promise.resolve({}) }),
    refused: { notFound: true },
  },
  'app/dashboard/account/ai-apps/connect/[requestId]/page.tsx': {
    invoke: async () =>
      (await import('@/app/dashboard/account/ai-apps/connect/[requestId]/page')).default({
        params: Promise.resolve({ requestId: 'A'.repeat(22) }),
      }),
    refused: { notFound: true },
  },
};

/**
 * BACKLOG-4295 PR-2: My deals. No portal-side role or plan gate: every read is a web_* function through the session
 * client, and the DATABASE refuses (not_signed_in, impersonating, not_entitled). So every persona gets the page
 * element (here the emulator answers null, which the page shows as its error text), and the checks are that it reads
 * no table, calls nothing but web_* functions and writes nothing. Refusal states: __tests__/deals-4295.
 */
const CLOUD_GATED_PAGES: Record<string, PageEntry> = {
  'app/dashboard/deals/page.tsx': {
    invoke: async () => (await import('@/app/dashboard/deals/page')).default({ searchParams: Promise.resolve({}) }),
    refused: { element: 'div' },
  },
  'app/dashboard/deals/[id]/page.tsx': {
    invoke: async () =>
      (await import('@/app/dashboard/deals/[id]/page')).default({
        params: Promise.resolve({ id: OWN_SUBMISSION_ID }),
        searchParams: Promise.resolve({}),
      }),
    refused: { element: 'div' },
  },
  'app/dashboard/deals/[id]/messages/[messageId]/page.tsx': {
    invoke: async () =>
      (await import('@/app/dashboard/deals/[id]/messages/[messageId]/page')).default({
        params: Promise.resolve({ id: OWN_SUBMISSION_ID, messageId: OWN_SUBMISSION_ID }),
        searchParams: Promise.resolve({}),
      }),
    refused: { element: 'div' },
  },
};

const PLAN_GATED_ADMITTED = {
  'brokerage agent': [brokerageMembership('agent')],
  '[brokerage agent, personal-org owner]': [brokerageMembership('agent'), personalMembership()],
} as const;
const PLAN_GATED_REFUSED = {
  'personal-org owner': [personalMembership()],
  'brokerage broker': [brokerageMembership('broker')],
  'brokerage admin': ADMIN,
  'brokerage it_admin': [brokerageMembership('it_admin')],
} as const;

// ---------------------------------------------------------------------------
// Server actions
// ---------------------------------------------------------------------------

type ActionEntry = () => Promise<unknown>;
const act = <M, K extends keyof M>(load: () => Promise<M>, name: K, ...args: unknown[]): ActionEntry =>
  async () => ((await load())[name] as unknown as (...a: unknown[]) => unknown)(...args);

const users = () => import('@/lib/actions/bulkUpdateRole');
const scim = () => import('@/lib/actions/scim');
const checklists = () => import('@/lib/actions/checklists');
const submissionChecklists = () => import('@/lib/actions/submissionChecklists');
const organizationGroups = () => import('@/lib/actions/organizationGroups');
const GROUP_ID = '00000000-0000-4000-8000-0000004293a1'; // pii-allow-uuid: invented fixture id

/** Everything above the floor. 6 user-admin + 11 in scim.ts. */
const REFUSED_ACTIONS: Record<string, ActionEntry> = {
  'lib/actions/bulkUpdateRole.ts#bulkUpdateRole': act(users, 'bulkUpdateRole', {
    organizationId: FIXTURE_BROKERAGE_ORG_ID,
    memberIds: [TARGET_MEMBER_ID],
    newRole: 'broker',
  }),
  'lib/actions/deactivateUser.ts#deactivateUser': act(() => import('@/lib/actions/deactivateUser'), 'deactivateUser', {
    memberId: TARGET_MEMBER_ID,
  }),
  'lib/actions/removeUser.ts#removeUser': act(() => import('@/lib/actions/removeUser'), 'removeUser', {
    memberId: TARGET_MEMBER_ID,
  }),
  'lib/actions/updateUserRole.ts#updateUserRole': act(() => import('@/lib/actions/updateUserRole'), 'updateUserRole', {
    memberId: TARGET_MEMBER_ID,
    newRole: 'broker',
  }),
  'lib/actions/inviteUser.ts#inviteUser': act(() => import('@/lib/actions/inviteUser'), 'inviteUser', {
    email: 'new-invitee-3080@fixture.example.test',
    role: 'agent',
    organizationId: FIXTURE_BROKERAGE_ORG_ID,
  }),
  'lib/actions/resendInvite.ts#resendInvite': act(() => import('@/lib/actions/resendInvite'), 'resendInvite', {
    memberId: FIXTURE_INVITE_ID,
    organizationId: FIXTURE_BROKERAGE_ORG_ID,
  }),
  // BACKLOG-3851: refused before set_member_license is called.
  'lib/actions/memberLicense.ts#setMemberLicense': act(() => import('@/lib/actions/memberLicense'), 'setMemberLicense', {
    memberId: TARGET_MEMBER_ID,
    action: 'assign',
  }),
  // BACKLOG-3991: refused before set_member_name is called.
  'lib/actions/memberName.ts#setMemberName': act(() => import('@/lib/actions/memberName'), 'setMemberName', {
    memberId: TARGET_MEMBER_ID,
    firstName: 'Audit',
    lastName: 'Name',
  }),
  'lib/actions/scim.ts#getScimFeatureStatus': act(scim, 'getScimFeatureStatus'),
  'lib/actions/scim.ts#generateScimToken': act(scim, 'generateScimToken', 'fixture'),
  'lib/actions/scim.ts#revokeScimToken': act(scim, 'revokeScimToken', 'token-3080'),
  'lib/actions/scim.ts#listScimTokens': act(scim, 'listScimTokens'),
  'lib/actions/scim.ts#getRetentionPolicy': act(scim, 'getRetentionPolicy'),
  'lib/actions/scim.ts#updateRetentionPolicy': act(scim, 'updateRetentionPolicy', 5),
  'lib/actions/scim.ts#getConsentStatus': act(scim, 'getConsentStatus'),
  'lib/actions/scim.ts#getJitFeatureStatus': act(scim, 'getJitFeatureStatus'),
  'lib/actions/scim.ts#getJitStatus': act(scim, 'getJitStatus'),
  'lib/actions/scim.ts#updateJitStatus': act(scim, 'updateJitStatus', true),
  'lib/actions/scim.ts#listScimSyncLogs': act(scim, 'listScimSyncLogs'),
  // BACKLOG-4007 PR-3: the Billing step; broker/admin of the organization only.
  'lib/actions/billingSetup.ts#completeBillingSetup': act(() => import('@/lib/actions/billingSetup'), 'completeBillingSetup', {
    organizationId: FIXTURE_BROKERAGE_ORG_ID,
    expectedVersion: 1,
    acceptTerms: true,
    contact: { who: 'me', phone: '2065550100' },
    company: { legal_name: 'Audit LLC', address_line1: '1 Main', city: 'Seattle', region: 'WA', postal_code: '98101', country: 'US' },
  }),
  'lib/actions/billingSetup.ts#askAboutPrice': act(() => import('@/lib/actions/billingSetup'), 'askAboutPrice', FIXTURE_BROKERAGE_ORG_ID),
  // BACKLOG-4007 PR-4: Org Settings > People; broker/admin of the organization only.
  'lib/actions/orgContacts.ts#listOrgContacts': act(() => import('@/lib/actions/orgContacts'), 'listOrgContacts', FIXTURE_BROKERAGE_ORG_ID),
  'lib/actions/orgContacts.ts#saveOrgContact': act(() => import('@/lib/actions/orgContacts'), 'saveOrgContact', FIXTURE_BROKERAGE_ORG_ID, {
    role: 'office',
    member_id: TARGET_MEMBER_ID,
  }),
  'lib/actions/orgContacts.ts#removeOrgContact': act(() => import('@/lib/actions/orgContacts'), 'removeOrgContact', FIXTURE_BROKERAGE_ORG_ID, TARGET_MEMBER_ID),
  // BACKLOG-4007 People v2: "Invite new person" from People (admin / IT admin for an IT admin invite).
  'lib/actions/orgContacts.ts#invitePerson': act(() => import('@/lib/actions/orgContacts'), 'invitePerson', FIXTURE_BROKERAGE_ORG_ID, {
    slot: 'it',
    email: 'it-3080@fixture.example.test',
    firstName: '',
    lastName: '',
    phone: '',
  }),
  // BACKLOG-3962: domain verification; admin / IT admin of the brokerage only.
  'lib/actions/domainClaim.ts#createDomainClaim': act(() => import('@/lib/actions/domainClaim'), 'createDomainClaim', 'brokerage-audit.example'),
  'lib/actions/domainClaim.ts#checkDomainClaim': act(() => import('@/lib/actions/domainClaim'), 'checkDomainClaim', '00000000-0000-4000-8000-000000003962'), // pii-allow-uuid: invented fixture id
  'lib/actions/domainClaim.ts#withdrawDomainClaim': act(() => import('@/lib/actions/domainClaim'), 'withdrawDomainClaim', '00000000-0000-4000-8000-000000003962'), // pii-allow-uuid: invented fixture id
  // BACKLOG-3962 PR4a: the personal-accounts switch, same gate.
  'lib/actions/domainClaim.ts#setBlockSoloSignups': act(() => import('@/lib/actions/domainClaim'), 'setBlockSoloSignups', '00000000-0000-4000-8000-000000003962', true), // pii-allow-uuid: invented fixture id
  // BACKLOG-3962 PR3a: requireDomainClaimAccess (admin / it_admin of the session's organization).
  'lib/actions/domainCapture.ts#startCapture': act(() => import('@/lib/actions/domainCapture'), 'startCapture', {
    claimId: '00000000-0000-4000-8000-000000003962', // pii-allow-uuid: invented fixture id
    userIds: ['00000000-0000-4000-8000-000000003963'], // pii-allow-uuid: invented fixture id
  }),
  'lib/actions/domainCapture.ts#cancelCapture': act(() => import('@/lib/actions/domainCapture'), 'cancelCapture', '00000000-0000-4000-8000-000000003962'), // pii-allow-uuid: invented fixture id
  // BACKLOG-4276 PR-4: the brokerage switch for AI team tools; admin of the brokerage only, refused before any rpc.
  'lib/actions/aiConnections.ts#setAiConnectionsEnabled': act(() => import('@/lib/actions/aiConnections'), 'setAiConnectionsEnabled', true),
  'lib/actions/aiConnections.ts#setAiChangesEnabled': act(() => import('@/lib/actions/aiConnections'), 'setAiChangesEnabled', true),
  'lib/actions/aiConnections.ts#disconnectOrgAiApps': act(() => import('@/lib/actions/aiConnections'), 'disconnectOrgAiApps'),
  'lib/actions/aiTeamTools.ts#setAiTeamToolsEnabled': act(() => import('@/lib/actions/aiTeamTools'), 'setAiTeamToolsEnabled', true),
  // BACKLOG-4293 phase 5: the groups screens; admin and IT admin only, organization from the server
  'lib/actions/organizationGroups.ts#createGroup': act(organizationGroups, 'createGroup', 'Audit group', [{ userId: FIXTURE_USER_ID, part: 'agent' }]),
  'lib/actions/organizationGroups.ts#findCreatedGroup': act(organizationGroups, 'findCreatedGroup', ['Audit group'], []),
  'lib/actions/organizationGroups.ts#saveGroup': act(organizationGroups, 'saveGroup', GROUP_ID, { name: 'Audit group', people: [] }, { name: 'Before', members: [] }),
  'lib/actions/organizationGroups.ts#archiveGroup': act(organizationGroups, 'archiveGroup', GROUP_ID),
  'lib/actions/organizationGroups.ts#savePersonGroups': act(organizationGroups, 'savePersonGroups', FIXTURE_USER_ID, [{ groupId: GROUP_ID, part: 'agent', expected: null }]),
};

/**
 * D4 for actions: the checklist writes carry the same own gate as the checklist
 * pages (lib/checklist-access.ts). Admitted to a brokerage admin and to the
 * personal-org owner (BACKLOG-3535).
 *
 * BACKLOG-3618 CHANGED THIS DELIBERATELY: a brokerage agent passes the gate
 * (they keep their own checklists), so these entries no longer refuse an agent
 * at the gate. Each is run against the BROKERAGE template instead, and
 * AGENT_ACTION_OUTCOMES pins what the agent gets: nothing written, a plain
 * message.
 */
const OWN_GATE_ACTIONS: Record<string, ActionEntry> = {
  'lib/actions/checklists.ts#saveChecklistTemplate': act(checklists, 'saveChecklistTemplate', {}),
  'lib/actions/checklists.ts#archiveChecklistTemplate': act(checklists, 'archiveChecklistTemplate', TEMPLATE_ID),
  'lib/actions/checklists.ts#restoreChecklistTemplate': act(checklists, 'restoreChecklistTemplate', TEMPLATE_ID),
};

/**
 * BACKLOG-3477: the submission review writes carry their own gate,
 * lib/submissions/reviewAccess.ts (requireSubmissionReviewer): the submission
 * is read under RLS, then can_review_submission_of(its org, its submitter) decides. Refused to a
 * brokerage agent and to the personal-org owner (no reviewer row in the
 * submission's organization); admitted to a brokerage admin. The only table
 * read before refusal is transaction_submissions (the RLS-scoped lookup of the
 * submission's organization). '[agent, broker] (two brokerage rows)' is not
 * used: UNIQUE (organization_id, user_id) rules it out.
 */
const REVIEWER_ACTIONS: Record<string, ActionEntry> = {
  'lib/actions/submissionChecklists.ts#setReviewerCheck': act(
    submissionChecklists,
    'setReviewerCheck',
    'sub-3080-audit',
    'item-3477-audit',
    true
  ),
  'lib/actions/submissionChecklists.ts#addChecklistAtReview': act(
    submissionChecklists,
    'addChecklistAtReview',
    'sub-3080-audit',
    TEMPLATE_ID
  ),
  // BACKLOG-3607: same gate (requireSubmissionReviewer) before one RPC.
  'lib/actions/submissionChecklists.ts#removeChecklistAtReview': act(
    submissionChecklists,
    'removeChecklistAtReview',
    'sub-3080-audit',
    'hdr-3607-audit'
  ),
  'lib/actions/submissionChecklists.ts#restoreChecklistAtReview': act(
    submissionChecklists,
    'restoreChecklistAtReview',
    'sub-3080-audit',
    'hdr-3607-audit'
  ),
};
const REVIEWER_REFUSED: Outcome = {
  returned: {
    ok: false,
    reason: 'not_authorized',
    message: "You don't have permission to review this submission's checklists.",
  },
};
const REVIEWER_REFUSED_PERSONAS = {
  'brokerage agent': PERSONAS['brokerage agent'],
  'personal-org owner': PERSONAS['personal-org owner'],
} as const;

/**
 * The exact refusal each action gives a floor persona. Where the brokerage
 * agent (a member of the target's organization, refused on role) gets a
 * different message from a caller with no row there, both are listed.
 */
type Persona = keyof typeof PERSONAS;
const NOT_AUTHORIZED_THROW: Outcome = { threw: 'Not authorized' };
const DOMAIN_CLAIM_REFUSED: Outcome = {
  returned: { success: false, message: 'Only an admin or IT admin of this brokerage can verify a domain.' },
};
const DOMAIN_CAPTURE_REFUSED: Outcome = {
  returned: { success: false, message: 'Only an admin of this brokerage can do this.' },
};
const byPersona = (agent: Outcome, others: Outcome): Record<Persona, Outcome> => ({
  'brokerage agent': agent,
  'personal-org owner': others,
  '[agent, broker] (two brokerage rows)': others,
});
const failed = (error: string): Outcome => ({ returned: { success: false, error } });
const CHECKLIST_REFUSED: Outcome = {
  returned: { ok: false, message: "You don't have permission to change checklist templates." },
};
const REFUSALS: Record<string, Outcome | Record<Persona, Outcome>> = {
  'lib/actions/bulkUpdateRole.ts#bulkUpdateRole': failed('Not authorized to update roles'),
  'lib/actions/deactivateUser.ts#deactivateUser': byPersona(
    failed('Not authorized to deactivate users'),
    failed('Not authorized')
  ),
  'lib/actions/removeUser.ts#removeUser': byPersona(failed('Not authorized to remove users'), failed('Not authorized')),
  'lib/actions/updateUserRole.ts#updateUserRole': byPersona(
    failed('Not authorized to change roles'),
    failed('Not authorized')
  ),
  'lib/actions/inviteUser.ts#inviteUser': failed('Not authorized to invite users'),
  'lib/actions/resendInvite.ts#resendInvite': { returned: { success: false, error: 'Not authorized' } },
  'lib/actions/memberLicense.ts#setMemberLicense': failed('Not authorized'),
  'lib/actions/memberName.ts#setMemberName': failed('Not authorized'),
  'lib/actions/domainClaim.ts#createDomainClaim': DOMAIN_CLAIM_REFUSED,
  'lib/actions/domainClaim.ts#checkDomainClaim': DOMAIN_CLAIM_REFUSED,
  'lib/actions/domainClaim.ts#withdrawDomainClaim': DOMAIN_CLAIM_REFUSED,
  'lib/actions/domainClaim.ts#setBlockSoloSignups': DOMAIN_CLAIM_REFUSED,
  'lib/actions/domainCapture.ts#startCapture': DOMAIN_CAPTURE_REFUSED,
  'lib/actions/domainCapture.ts#cancelCapture': DOMAIN_CAPTURE_REFUSED,
  'lib/actions/billingSetup.ts#completeBillingSetup': {
    returned: {
      success: false,
      code: 'not_authorized',
      error: 'Only a broker or admin of this brokerage can finish billing setup.',
      reload: false,
    },
  },
  'lib/actions/billingSetup.ts#askAboutPrice': failed('Only a broker or admin of this brokerage can finish billing setup.'),
  'lib/actions/orgContacts.ts#listOrgContacts': { returned: { ok: false, error: 'not_authorized' } },
  'lib/actions/orgContacts.ts#saveOrgContact': { returned: { ok: false, error: 'not_authorized' } },
  'lib/actions/orgContacts.ts#removeOrgContact': { returned: { ok: false, error: 'not_authorized' } },
  'lib/actions/orgContacts.ts#invitePerson': { returned: { ok: false, error: 'not_authorized' } },
  'lib/actions/scim.ts#getScimFeatureStatus': { returned: { enabled: false } },
  'lib/actions/scim.ts#generateScimToken': NOT_AUTHORIZED_THROW,
  'lib/actions/scim.ts#revokeScimToken': NOT_AUTHORIZED_THROW,
  'lib/actions/scim.ts#listScimTokens': NOT_AUTHORIZED_THROW,
  'lib/actions/scim.ts#getRetentionPolicy': NOT_AUTHORIZED_THROW,
  'lib/actions/scim.ts#updateRetentionPolicy': NOT_AUTHORIZED_THROW,
  'lib/actions/scim.ts#getConsentStatus': NOT_AUTHORIZED_THROW,
  'lib/actions/scim.ts#getJitFeatureStatus': { returned: { enabled: false } },
  'lib/actions/scim.ts#getJitStatus': NOT_AUTHORIZED_THROW,
  'lib/actions/scim.ts#updateJitStatus': NOT_AUTHORIZED_THROW,
  'lib/actions/scim.ts#listScimSyncLogs': NOT_AUTHORIZED_THROW,
  'lib/actions/aiConnections.ts#setAiConnectionsEnabled': { returned: { ok: false, error: 'not_allowed' } },
  'lib/actions/aiConnections.ts#setAiChangesEnabled': { returned: { ok: false, error: 'not_allowed' } },
  // answers every refusal alike, without saying which
  'lib/actions/aiConnections.ts#disconnectOrgAiApps': { returned: { ok: false, error: 'not_done' } },
  'lib/actions/aiTeamTools.ts#setAiTeamToolsEnabled': { returned: { ok: false, error: 'not_allowed' } },
  'lib/actions/organizationGroups.ts#createGroup': { returned: { ok: false, error: 'not_allowed' } },
  'lib/actions/organizationGroups.ts#findCreatedGroup': { returned: { ok: false, error: 'not_allowed' } },
  'lib/actions/organizationGroups.ts#saveGroup': { returned: { ok: false, error: 'not_allowed' } },
  'lib/actions/organizationGroups.ts#archiveGroup': { returned: { ok: false, error: 'not_allowed' } },
  'lib/actions/organizationGroups.ts#savePersonGroups': { returned: { ok: false, error: 'not_allowed' } },
};
const OWN_GATE_REFUSALS: Record<string, Outcome> = {
  'lib/actions/checklists.ts#saveChecklistTemplate': {
    returned: { ok: false, reason: 'not_authorized', message: "You don't have permission to edit checklist templates." },
  },
  'lib/actions/checklists.ts#archiveChecklistTemplate': CHECKLIST_REFUSED,
  'lib/actions/checklists.ts#restoreChecklistTemplate': CHECKLIST_REFUSED,
};
/** BACKLOG-3618: what an admitted agent gets from each own-gate action, run against the brokerage template. */
const BROKERAGE_READ_ONLY: Outcome = {
  returned: { ok: false, message: 'Only your broker or an admin can change brokerage checklists.' },
};
const AGENT_ACTION_OUTCOMES: Record<string, Outcome> = {
  // An empty payload: the gate admits, validation refuses before the database.
  'lib/actions/checklists.ts#saveChecklistTemplate': {
    returned: { ok: false, reason: 'invalid', message: 'Some fields could not be saved. Check the template and try again.' },
  },
  'lib/actions/checklists.ts#archiveChecklistTemplate': BROKERAGE_READ_ONLY,
  'lib/actions/checklists.ts#restoreChecklistTemplate': BROKERAGE_READ_ONLY,
};

function refusalFor(name: string, persona: Persona): Outcome {
  const r = REFUSALS[name];
  return persona in (r as object) ? (r as Record<Persona, Outcome>)[persona] : (r as Outcome);
}

/**
 * Tables an action may read before it refuses. organization_members always;
 * inviteUser also reads the caller's OWN users row (its self-invite check runs
 * before the role check).
 */
const READS_BEFORE_REFUSAL: Record<string, string[]> = {
  'lib/actions/inviteUser.ts#inviteUser': ['licenses', 'organization_members', 'users'],
};

/** Open to every signed-in person: their own devices, and the desktop sign-in flow. */
const FLOOR_ACTIONS = [
  'lib/actions/getActiveDevices.ts#getActiveDevices',
  'lib/actions/signOutAllDevices.ts#signOutAllDevices',
  'lib/actions/enforceSingleDesktopSession.ts#enforceSingleDesktopSession',
  'lib/actions/mintDesktopSession.ts#mintDesktopSession',
  // BACKLOG-3543: verifies the access token it stores and binds the claim to its owner.
  'lib/actions/createTokenClaim.ts#createTokenClaim',
  // BACKLOG-3991: verifies the access token and writes only that user's own names.
  'lib/actions/syncDesktopIdpNames.ts#syncDesktopIdpNames',
  // BACKLOG-3962 PR4a: verifies the access token; JIT and caller_domain_managed decide on auth.uid().
  'lib/actions/desktopJitJoin.ts#desktopJitJoin',
  // BACKLOG-4007 People v2: My Account phone; my_phone_get / my_phone_set touch only auth.uid()'s row.
  'lib/actions/myPhone.ts#getMyPhone',
  'lib/actions/myPhone.ts#setMyPhone',
  // BACKLOG-4019: set_org_auto_renew with the user's session; the database admits only the
  // brokerage's Admin and billing contact (42501 for everyone else), refused while suspended.
  'lib/actions/autoRenew.ts#setAutoRenew',
  // BACKLOG-3854: their own gate (lib/billing/orgActionContext.ts: flag, session, billingCapabilities
  // with the real set-up), then broker_add_seats with the user's session (42501 unless an active
  // Broker/Admin). An agent is refused before any Stripe call (__tests__/seats-3854).
  'lib/actions/seats.ts#addSeats',
  'lib/actions/billingPortal.ts#openBrokerageBillingPortal',
  // BACKLOG-3962 PR3a: the signed-in person opts out of their OWN scheduled move;
  // domain_capture_opt_out_self refuses any row whose user_id is not auth.uid().
  'lib/actions/domainCapture.ts#optOutSelf',
  // BACKLOG-3962 "Join now": the signed-in person joins from their OWN scheduled move; the user is
  // the session's (auth.getUser()), the server-role read is filtered to it, and
  // _domain_capture_join_now refuses any row whose user_id is not that user.
  'lib/actions/domainCapture.ts#joinNowSelf',
];

/**
 * BACKLOG-3847: the Agent plan actions. Their own gate (lib/actions/agentPlan.ts):
 * flag, then a signed-in personal-org OWNER, then billingCapabilities. Every
 * brokerage persona is refused before any billing table is read.
 */
const agentPlan = () => import('@/lib/actions/agentPlan');
const billingCard = () => import('@/lib/actions/billingCard');
const BILLING_ACTIONS: Record<string, ActionEntry> = {
  'lib/actions/agentPlan.ts#startAgentCheckout': act(agentPlan, 'startAgentCheckout', 'month'),
  'lib/actions/agentPlan.ts#endAgentPlanAtPeriodEnd': act(agentPlan, 'endAgentPlanAtPeriodEnd'),
  'lib/actions/agentPlan.ts#keepAgentPlan': act(agentPlan, 'keepAgentPlan'),
  'lib/actions/agentPlan.ts#confirmAgentCheckout': act(agentPlan, 'confirmAgentCheckout', 'cs_test_route_audit'),
  // BACKLOG-3848: same gate (lib/billing/personalActionContext.ts).
  'lib/actions/agentPlan.ts#endAgentPlanNow': act(agentPlan, 'endAgentPlanNow'),
  'lib/actions/billingCard.ts#startCardUpdate': act(billingCard, 'startCardUpdate'),
  'lib/actions/billingCard.ts#confirmCardUpdate': act(billingCard, 'confirmCardUpdate', 'cs_test_route_audit'),
  'lib/actions/billingCard.ts#updateBillingContact': act(billingCard, 'updateBillingContact', { name: 'Audit', email: 'audit@example.invalid' }),
};
const BILLING_ACTION_REFUSED: Outcome = { returned: { error: 'Billing is not available for this account.' } };

/**
 * BACKLOG-4238: the consent and AI apps actions. Open to every signed-in person
 * while MCP is on (the database checks auth.uid()); with MCP off each refuses
 * with no database call.
 */
const mcpAccount = () => import('@/lib/mcp/account/actions');
const MCP_GATED_ACTIONS: Record<string, ActionEntry> = {
  'lib/mcp/account/actions.ts#approveAiApp': act(mcpAccount, 'approveAiApp', 'A'.repeat(22), 'N'.repeat(43)),
  'lib/mcp/account/actions.ts#denyAiApp': act(mcpAccount, 'denyAiApp', 'A'.repeat(22), 'N'.repeat(43)),
  'lib/mcp/account/actions.ts#disconnectAiApp': act(
    mcpAccount,
    'disconnectAiApp',
    '00000000-0000-4000-8000-000000423801' // pii-allow-uuid: invented fixture id
  ),
  'lib/mcp/account/actions.ts#disconnectAllAiApps': act(mcpAccount, 'disconnectAllAiApps'),
};
const MCP_OFF_MESSAGE = 'AI app connections are turned off right now.';
const MCP_GATED_ACTION_OFF: Record<string, Outcome> = {
  'lib/mcp/account/actions.ts#approveAiApp': { returned: { kind: 'refused', message: MCP_OFF_MESSAGE } },
  'lib/mcp/account/actions.ts#denyAiApp': { returned: { kind: 'refused', message: MCP_OFF_MESSAGE } },
  'lib/mcp/account/actions.ts#disconnectAiApp': { returned: { ok: false, message: MCP_OFF_MESSAGE } },
  'lib/mcp/account/actions.ts#disconnectAllAiApps': { returned: { ok: false, message: MCP_OFF_MESSAGE } },
};

/** Helpers exported from a 'use server' file; the org-scoped callers above decide. */
const HELPER_ACTIONS = [
  'lib/actions/users.ts#getCurrentUserMembership',
  'lib/actions/users.ts#canManageMembers',
  'lib/actions/users.ts#hasMinimumRole',
  'lib/actions/users.ts#getAssignableRoles',
  'lib/actions/users.ts#canAssignRole',
  'lib/actions/users.ts#wouldRemoveLastAdmin',
  'lib/actions/users.ts#canPerformMemberAction',
];

/**
 * R2: `/setup/consent/callback` writes `organizations.graph_admin_consent_granted`
 * with no role check in TypeScript. The guard of record is RLS policy
 * `admins_can_modify_org` on `organizations` (read from production pg_policies
 * 2026-09-25): `id IN (SELECT organization_id FROM organization_members WHERE
 * user_id = auth.uid() AND role IN ('admin','it_admin'))`. PR 1 does not edit
 * this handler (D3 struck).
 */
const RLS_GUARDED_HANDLERS = ['app/setup/consent/callback/route.ts'];

/**
 * BACKLOG-3080 (R8): every route handler under app/, discovered from disk. The
 * 21 handlers that exist when My Transactions ships; it adds none. A new
 * handler (for example one that signs a storage path from the request) must be
 * added here on purpose, where review sees it.
 */
const KNOWN_ROUTE_HANDLERS = [
  // BACKLOG-3676: GET only, Bearer JWT (verifyBearerUser); returns the Agent
  // price from Stripe and the booking URL. No request-supplied ids, no write.
  'app/api/billing/agent-prices/route.ts',
  // BACKLOG-3863 PR-2: GET only, Bearer JWT (verifyBearerUser); reads the
  // verified caller's own plan, no request-supplied ids. Display only.
  'app/api/billing/plan-summary/route.ts',
  // BACKLOG-4274 (L3p): POST only, Bearer JWT (verifyBearerUserWithToken); user id and session
  // id come from the verified token, the body and query are never read. Touches only the
  // caller's own tracked desktop sessions.
  'app/api/desktop/revoke-other-sessions/route.ts',
  // BACKLOG-3962 PR3a: GET only, CRON_SECRET bearer (isAuthorizedCronRequest); no session, no
  // request-supplied ids. Switch rows, claims and organizations come from the due query.
  'app/api/cron/domain-capture-switch/route.ts',
  // BACKLOG-3962 PR2: GET only, CRON_SECRET bearer (isAuthorizedCronRequest); no session, no
  // request-supplied ids. Claims and their organizations come from the due query.
  'app/api/cron/domain-recheck/route.ts',
  'app/api/cron/email-retry/route.ts',
  // BACKLOG-4263 PR-10.8: GET only, CRON_SECRET bearer (isAuthorizedCronRequest); no session, no
  // request-supplied ids. Notices come from ai_app_notice_claim; the answer is counts only.
  'app/api/cron/ai-app-notices/route.ts',
  // BACKLOG-4263 K9: GET only, CRON_SECRET bearer (isAuthorizedCronRequest); no session, no
  // request-supplied ids. Notices come from cloud_computer_move_notice_claim; the answer is counts only.
  'app/api/cron/cloud-notices/route.ts',
  // BACKLOG-4297: GET only, CRON_SECRET bearer (isAuthorizedCronRequest); no session, no
  // request-supplied ids. Notices come from org_ai_connection_notice_claim; the answer is counts only.
  'app/api/cron/ai-connection-notices/route.ts',
  // BACKLOG-4305: GET only, CRON_SECRET bearer (isAuthorizedCronRequest); no session, no
  // request-supplied ids. Notices come from org_ai_disconnect_notice_claim; the answer is counts only.
  'app/api/cron/ai-disconnect-notices/route.ts',
  // BACKLOG-4237: POST only; MCP_ENABLED, Origin and a Bearer token with a client_id
  // claim are checked first; one tool that reads no user data.
  'app/api/mcp/route.ts',
  // BACKLOG-4237: GET only; static protected-resource metadata, no session.
  'app/api/mcp/resource-metadata/route.ts',
  'app/api/cron/payment-reconcile/route.ts',
  'app/api/download/route.ts',
  'app/api/email/internal-invite/route.ts',
  // BACKLOG-3851 PR-2c: POST only, x-api-secret callers only (the scim Edge
  // Function); no session path, no request-supplied ids.
  'app/api/email/seat-limit-reached/route.ts',
  // BACKLOG-4027: POST only, x-api-secret callers only (the scim and directory-sync Edge
  // Functions); no session path, no request-supplied ids.
  'app/api/email/last-admin-kept/route.ts',
  'app/api/email/send-download-invite/route.ts',
  'app/api/email/send-invite/route.ts',
  'app/api/email/ticket-confirmation/route.ts',
  'app/api/email/ticket-notification/route.ts',
  'app/api/email/ticket-resolved/route.ts',
  'app/api/impersonation/end/route.ts',
  // BACKLOG-3849: billing outbox drain, called by a database cron job with a
  // secret header; no user session, no request-supplied ids.
  'app/api/internal/billing/drain/route.ts',
  // BACKLOG-3684: POST only, same-origin; validates the token read-only and sets
  // the keepr_invite cookie. No session, no write.
  'app/api/invite/start/route.ts',
  'app/api/invite/validate/route.ts',
  'app/api/payments/charge/route.ts',
  'app/api/payments/checkout-session/route.ts',
  'app/api/payments/status/route.ts',
  // BACKLOG-3676: POST only, Bearer JWT (verifyBearerUserWithToken); the body is
  // never read. Membership read as the verified caller, own rows only.
  'app/api/payments/subscription-session/route.ts',
  'app/api/payments/webhook/route.ts',
  'app/api/send-download-link/route.ts',
  'app/auth/callback/route.ts',
  'app/auth/impersonate/route.ts',
  'app/auth/logout/route.ts',
  'app/auth/setup/callback/route.ts',
  // BACKLOG-4238: GET only; checks the authorization request, one anon RPC
  // (mcp_authorize_begin) that checks the portal secret inside, then a redirect
  // to the consent page with a binding cookie. No session read.
  'app/oauth/authorize/route.ts',
  // BACKLOG-4238: GET/HEAD only; static authorization server metadata from
  // MCP_PUBLIC_ORIGIN, no session, no database call.
  'app/oauth/metadata/route.ts',
  // BACKLOG-4238: POST only; JSON client registration, no session; one anon
  // RPC (mcp_register_client) that checks the portal secret inside.
  'app/oauth/register/route.ts',
  // BACKLOG-4238: POST only; form-encoded token request, no session; one anon
  // RPC (mcp_exchange_code or mcp_refresh) that checks the portal secret inside.
  'app/oauth/token/route.ts',
  'app/setup/consent/callback/route.ts',
];

// ---------------------------------------------------------------------------
// Discovery from disk (R3)
// ---------------------------------------------------------------------------

const ROOT = join(__dirname, '../..');

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === 'node_modules' || name === '.next' || name === '__tests__') continue;
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full, out);
    else out.push(full);
  }
  return out;
}

/** Separator-independent: every backslash becomes `/`, on whatever platform runs the test. */
function toPosix(p: string): string {
  return p.replace(/\\/g, '/');
}

/**
 * The one point where a discovered file becomes a classification key. Every
 * key is POSIX (`app/dashboard/...`), because the tables above are written that
 * way and Windows' `relative()` returns backslash-separated paths. `rel` is
 * injectable so the Windows shape can be exercised on any OS with `path.win32`.
 */
function repoKey(file: string, root: string = ROOT, rel: (from: string, to: string) => string = relative): string {
  return toPosix(rel(root, file));
}

function dashboardPageKeys(
  files: string[],
  root: string = ROOT,
  rel: (from: string, to: string) => string = relative
): string[] {
  return files
    .map((f) => repoKey(f, root, rel))
    .filter((k) => /\/page\.(tsx|ts|jsx|js)$/.test(k))
    .sort();
}

function discoverDashboardPages(): string[] {
  return dashboardPageKeys(walk(join(ROOT, 'app/dashboard')));
}

function routeHandlerKeys(
  files: string[],
  root: string = ROOT,
  rel: (from: string, to: string) => string = relative
): string[] {
  return files
    .map((f) => repoKey(f, root, rel))
    .filter((k) => /\/route\.(tsx|ts|jsx|js)$/.test(k))
    .sort();
}

function discoverRouteHandlers(): string[] {
  return routeHandlerKeys(walk(join(ROOT, 'app')));
}

const DIRECTIVE = /^\s*(['"])use server\1\s*;?\s*$/;

/** Strip leading comments and blank lines; is the first statement 'use server'? */
function isUseServerModule(source: string): boolean {
  const body = source.replace(/^(\s*(\/\/[^\n]*\n|\/\*[\s\S]*?\*\/))*/, '');
  const firstLine = body.split('\n').find((l) => l.trim() !== '') ?? '';
  return DIRECTIVE.test(firstLine);
}

/** Runtime exports of a module: functions, consts/lets/vars, export lists, default. */
function runtimeExports(source: string): string[] {
  const names = new Set<string>();
  for (const m of source.matchAll(/^export\s+(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)/gm)) names.add(m[1]);
  for (const m of source.matchAll(/^export\s+(?:const|let|var)\s+([A-Za-z_$][\w$]*)/gm)) names.add(m[1]);
  for (const m of source.matchAll(/^export\s*\{([^}]*)\}/gm)) {
    for (const part of m[1].split(',')) {
      const trimmed = part.trim();
      if (!trimmed || trimmed.startsWith('type ')) continue;
      const alias = trimmed.split(/\s+as\s+/).pop()!.trim();
      if (alias) names.add(alias);
    }
  }
  if (/^export\s+default\b/m.test(source)) names.add('default');
  return [...names];
}

/** Functions that declare 'use server' in their own body (function-level directive). */
function inlineServerFunctions(source: string): string[] {
  const names: string[] = [];
  const re =
    /(?:function\s+([A-Za-z_$][\w$]*)\s*\([^)]*\)[^{]*\{|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*async\s*\([^)]*\)\s*=>\s*\{)\s*(['"])use server\3/g;
  for (const m of source.matchAll(re)) names.push(m[1] ?? m[2]);
  return names;
}

function discoverServerActions(): string[] {
  const files = ['app', 'lib', 'components']
    .flatMap((d) => walk(join(ROOT, d)))
    .filter((f) => /\.(ts|tsx|js|jsx)$/.test(f));
  const found: string[] = [];
  for (const file of files) {
    const source = readFileSync(file, 'utf8');
    const rel = repoKey(file);
    if (isUseServerModule(source)) {
      for (const name of runtimeExports(source)) found.push(`${rel}#${name}`);
    }
    for (const name of inlineServerFunctions(source)) found.push(`${rel}#${name} (inline)`);
  }
  return found.sort();
}

/**
 * BACKLOG-4293: the source of each export, from its declaration to the next
 * top-level export (or the end of the file).
 */
function exportBody(source: string, name: string): string {
  const at = source.search(new RegExp(`^export\\s+(?:async\\s+)?(?:function\\s*\\*?|const|let|var)\\s+${name}\\b`, 'm'));
  if (at < 0) return '';
  const next = source.slice(at + 1).search(/^export\s/m);
  return next < 0 ? source.slice(at) : source.slice(at, at + 1 + next);
}

/**
 * A server module that works on submissions: it names a submission table, the
 * attachment bucket or a submission function, takes a submission id, or imports
 * a submission helper. Read on the code without comments.
 */
const SUBMISSION_SOURCE =
  /transaction_submissions|submission-attachments|['"`]submission_\w+['"`]|['"`]\w+_submission_\w+['"`]|\bsubmission_?id\b|@\/lib\/submissions\/|\/submissions\/\w+['"]/i;
function worksOnSubmissions(source: string): boolean {
  return SUBMISSION_SOURCE.test(source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, ''));
}

/** Every submission action must pass this before anything else it does with the submission. */
const SUBMISSION_GATE = /const reviewer = await requireSubmissionReviewer\(submissionId\);\s*if \(!reviewer\) return /;
/** The submission actions of a module that do not. */
function ungatedSubmissionActions(source: string): string[] {
  if (!worksOnSubmissions(source)) return [];
  return [...runtimeExports(source), ...inlineServerFunctions(source)].filter(
    (name) => !SUBMISSION_GATE.test(exportBody(source, name))
  );
}

describe('discovery can see what it claims to see', () => {
  it('keys Windows-shaped paths the same as POSIX ones', () => {
    const root = 'C:\\repo\\broker-portal';
    expect(
      dashboardPageKeys(
        [
          'C:\\repo\\broker-portal\\app\\dashboard\\page.tsx',
          'C:\\repo\\broker-portal\\app\\dashboard\\users\\[id]\\page.tsx',
          'C:\\repo\\broker-portal\\app\\dashboard\\layout.tsx',
        ],
        root,
        win32.relative
      )
    ).toEqual(['app/dashboard/page.tsx', 'app/dashboard/users/[id]/page.tsx']);
    expect(repoKey('C:\\repo\\broker-portal\\lib\\actions\\scim.ts', root, win32.relative)).toBe(
      'lib/actions/scim.ts'
    );
    expect(toPosix('app\\dashboard\\users\\[id]\\page.tsx')).toBe('app/dashboard/users/[id]/page.tsx');
    expect(toPosix('app/dashboard/page.tsx')).toBe('app/dashboard/page.tsx');
  });

  it('reads CRLF sources (Windows checkout) the same as LF', () => {
    expect(isUseServerModule(`/** c */\r\n'use server';\r\nexport async function a() {}\r\n`)).toBe(true);
    expect(isUseServerModule(`// c\r\n"use server"\r\nexport const b = 1;\r\n`)).toBe(true);
    expect(isUseServerModule(`import x from 'y';\r\n'use server';\r\n`)).toBe(false);
    expect(
      runtimeExports(`export async function a() {}\r\nexport const c = 1;\r\nexport { d, e as f };\r\nexport default 1;\r\n`).sort()
    ).toEqual(['a', 'c', 'd', 'default', 'f']);
    expect(inlineServerFunctions(`async function save(x) {\r\n  'use server';\r\n}`)).toEqual(['save']);
  });

  it('finds the root dashboard page and a dynamic route (the 13-vs-14 glob trap)', () => {
    const pages = discoverDashboardPages();
    expect(pages).toContain('app/dashboard/page.tsx');
    expect(pages).toContain('app/dashboard/users/[id]/page.tsx');
    expect(pages.length).toBe(27); // base 19; BACKLOG-4295 PR-2: + deals, deals/[id], deals/[id]/messages/[messageId]; BACKLOG-4238: + account/ai-apps, account/ai-apps/connect/[requestId]; BACKLOG-3513 PR-3b: + reports/d/[id]; BACKLOG-3962: + settings/domain; BACKLOG-3513 PR-3a: + reports/submissions; BACKLOG-3505: + reports; BACKLOG-4007: - people (now a card on settings, /dashboard/people redirects in next.config.mjs); BACKLOG-4007 PR-3: + setup
  });

  it('finds route handlers, keyed POSIX on any OS (R8)', () => {
    const root = 'C:\\repo\\broker-portal';
    expect(
      routeHandlerKeys(
        [
          'C:\\repo\\broker-portal\\app\\api\\download\\route.ts',
          'C:\\repo\\broker-portal\\app\\auth\\callback\\route.tsx',
          'C:\\repo\\broker-portal\\app\\auth\\callback\\helpers.ts',
          'C:\\repo\\broker-portal\\app\\dashboard\\page.tsx',
        ],
        root,
        win32.relative
      )
    ).toEqual(['app/api/download/route.ts', 'app/auth/callback/route.tsx']);
    const handlers = discoverRouteHandlers();
    expect(handlers).toContain('app/setup/consent/callback/route.ts');
    expect(handlers.length).toBe(41); // base 28; BACKLOG-4274: + desktop/revoke-other-sessions; BACKLOG-4238: + oauth/authorize, oauth/token; + oauth/metadata, oauth/register; BACKLOG-4237: + mcp, mcp/resource-metadata; BACKLOG-3962: + cron/domain-recheck, cron/domain-capture-switch; BACKLOG-3851 PR-2c: + email/seat-limit-reached; BACKLOG-4027: + email/last-admin-kept; BACKLOG-3863: + billing/plan-summary; BACKLOG-3676: + billing/agent-prices, payments/subscription-session; BACKLOG-4263: + cron/ai-app-notices; BACKLOG-4263 K9: + cron/cloud-notices; BACKLOG-4297: + cron/ai-connection-notices; BACKLOG-4305: + cron/ai-disconnect-notices
  });

  it('recognises both directive quote styles, every export form, and function-level directives', () => {
    expect(isUseServerModule(`/** c */\n"use server";\nexport async function a() {}`)).toBe(true);
    expect(isUseServerModule(`'use server'\nexport const b = 1;`)).toBe(true);
    expect(isUseServerModule(`import x from 'y';\n'use server';`)).toBe(false);
    expect(
      runtimeExports(
        `export async function a() {}\nexport function b() {}\nexport const c = async () => {};\nexport { d, e as f, type G };\nexport interface H {}\nexport type I = 1;\nexport default async function () {}`
      ).sort()
    ).toEqual(['a', 'b', 'c', 'd', 'default', 'f']);
    expect(inlineServerFunctions(`async function save(x) {\n  'use server';\n}`)).toEqual(['save']);
    expect(inlineServerFunctions(`const go = async () => { "use server"; }`)).toEqual(['go']);
  });

  it('finds the known action files', () => {
    const actions = discoverServerActions();
    expect(actions).toContain('lib/actions/bulkUpdateRole.ts#bulkUpdateRole');
    expect(actions).toContain('lib/actions/scim.ts#listScimSyncLogs');
    expect(actions.length).toBe(80); // base 58; BACKLOG-4297: + setAiChangesEnabled; BACKLOG-4305: + disconnectOrgAiApps; BACKLOG-4297: + setAiConnectionsEnabled; BACKLOG-4293 phase 5: + createGroup, findCreatedGroup, saveGroup, archiveGroup, savePersonGroups; BACKLOG-4276 PR-4: + setAiTeamToolsEnabled; BACKLOG-4238: + approveAiApp, denyAiApp, disconnectAiApp, disconnectAllAiApps; BACKLOG-3962 PR4a: + setBlockSoloSignups, desktopJitJoin; BACKLOG-3962 join now: + joinNowSelf; BACKLOG-3962 PR3a: + startCapture, cancelCapture, optOutSelf; BACKLOG-3962: + createDomainClaim, checkDomainClaim, withdrawDomainClaim; BACKLOG-3854: + addSeats, openBrokerageBillingPortal; BACKLOG-4019: + setAutoRenew; BACKLOG-4007 People v2: + invitePerson, getMyPhone, setMyPhone, - setOrgBillingLogin; BACKLOG-4007 PR-4: + 4 People actions; BACKLOG-4007 PR-3: + completeBillingSetup, askAboutPrice; BACKLOG-3991: + setMemberName, syncDesktopIdpNames; BACKLOG-3851: + setMemberLicense; BACKLOG-3607: + removeChecklistAtReview, restoreChecklistAtReview; BACKLOG-3847: + 4 Agent plan actions; BACKLOG-3848: + endAgentPlanNow, startCardUpdate, confirmCardUpdate, updateBillingContact
  });
});

describe('reports pages with the shipped registry (BACKLOG-3505, BACKLOG-3513 PR-3a)', () => {
  const cases = Object.keys(REPORTS_PAGES).flatMap((file) => [
    ...Object.entries(REPORTS_REFUSED).map(([n, rows]) => [file, n, rows, 'refused'] as const),
    ...Object.entries(REPORTS_ADMITTED).map(([n, rows]) => [file, n, rows, 'admitted'] as const),
  ]);
  it.each(cases)('%s: the %s is %s, writes nothing, and never reads transaction_submissions', async (file, _n, rows, verdict) => {
    given(rows as readonly Row[]);
    const from = jest.spyOn(mockEmulator, 'from');
    const page = REPORTS_PAGES[file];
    const rpcBefore = mockRpc.mock.calls.length;
    const outcome = await run(page.invoke);
    if (verdict === 'refused') expect(outcome).toEqual(page.refused);
    else expect(outcome).toEqual(page.admitted ?? { element: 'div' });
    expect(mockEmulator.state.writes).toEqual([]);
    expect(from.mock.calls.map((c) => c[0])).not.toContain('transaction_submissions');
    // BACKLOG-3513 PR-3b: no shared-report write either.
    expect(mockRpc.mock.calls.slice(rpcBefore).map((c) => c[0]).filter((n) => REPORT_WRITE_RPCS.includes(n))).toEqual([]);
    from.mockRestore();
  });
});

describe('My deals pages (BACKLOG-4295 PR-2): the database decides, the portal reads no table', () => {
  const personas = { ...PERSONAS, 'brokerage admin': ADMIN } as Record<string, readonly Row[]>;
  const cases = Object.keys(CLOUD_GATED_PAGES).flatMap((file) => Object.keys(personas).map((n) => [file, n] as const));
  it.each(cases)('%s for the %s: renders, reads no table, calls only web_* functions, writes nothing', async (file, n) => {
    given(personas[n]);
    const from = jest.spyOn(mockEmulator, 'from');
    const rpcBefore = mockRpc.mock.calls.length;
    expect(await run(CLOUD_GATED_PAGES[file].invoke)).toEqual(CLOUD_GATED_PAGES[file].refused);
    expect(from).not.toHaveBeenCalled();
    const names = mockRpc.mock.calls.slice(rpcBefore).map((c) => c[0]);
    expect(names.length).toBeGreaterThan(0);
    for (const name of names) expect(name).toMatch(/^web_/);
    expect(mockEmulator.state.writes).toEqual([]);
    from.mockRestore();
  });
});

describe('set completeness', () => {
  it('every dashboard page is classified exactly once', () => {
    const classified = [
      ...Object.keys(REFUSED_PAGES),
      ...FLOOR_PAGES,
      ...Object.keys(OWN_GATE_PAGES),
      ...Object.keys(PLAN_GATED_PAGES),
      ...Object.keys(BILLING_PAGES),
      ...Object.keys(REPORTS_PAGES),
      ...Object.keys(MCP_GATED_PAGES),
      ...Object.keys(CLOUD_GATED_PAGES),
    ];
    expect(new Set(classified).size).toBe(classified.length);
    expect(discoverDashboardPages()).toEqual([...classified].sort());
  });

  it('every server action is classified exactly once', () => {
    const classified = [
      ...Object.keys(REFUSED_ACTIONS),
      ...Object.keys(OWN_GATE_ACTIONS),
      ...Object.keys(REVIEWER_ACTIONS),
      ...FLOOR_ACTIONS,
      ...HELPER_ACTIONS,
      ...Object.keys(BILLING_ACTIONS),
      ...Object.keys(MCP_GATED_ACTIONS),
    ];
    expect(new Set(classified).size).toBe(classified.length);
    expect(Object.keys(MCP_GATED_ACTION_OFF).sort()).toEqual(Object.keys(MCP_GATED_ACTIONS).sort());
    expect(Object.keys(REFUSALS).sort()).toEqual(Object.keys(REFUSED_ACTIONS).sort());
    expect(Object.keys(OWN_GATE_REFUSALS).sort()).toEqual(Object.keys(OWN_GATE_ACTIONS).sort());
    expect(Object.keys(AGENT_ACTION_OUTCOMES).sort()).toEqual(Object.keys(OWN_GATE_ACTIONS).sort());
    for (const name of Object.keys(READS_BEFORE_REFUSAL)) expect(REFUSED_ACTIONS).toHaveProperty([name]);
    expect(discoverServerActions()).toEqual([...classified].sort());
  });

  it('BACKLOG-4293: every server action on a submission asks the per-submission question first', () => {
    const files = ['app', 'lib', 'components']
      .flatMap((d) => walk(join(ROOT, d)))
      .filter((f) => /\.(ts|tsx|js|jsx)$/.test(f));
    const onSubmissions: string[] = [];
    for (const file of files) {
      const source = readFileSync(file, 'utf8');
      const inline = inlineServerFunctions(source);
      if (!isUseServerModule(source) && inline.length === 0) continue;
      if (!worksOnSubmissions(source)) continue;
      expect([repoKey(file), ungatedSubmissionActions(source)]).toEqual([repoKey(file), []]);
      for (const name of [...runtimeExports(source), ...inline]) onSubmissions.push(`${repoKey(file)}#${name}`);
    }
    // The scan finds the actions there are, and each one is run below.
    expect(onSubmissions.sort()).toEqual(Object.keys(REVIEWER_ACTIONS).sort());
  });

  it('BACKLOG-4293: the scan sees an action without the question', () => {
    const gate = 'const reviewer = await requireSubmissionReviewer(submissionId);\n  if (!reviewer) return no;\n';
    const action = (name: string, body: string) => `export async function ${name}(submissionId: string) {\n  ${body}\n}\n`;
    const read = "await supabase.from('transaction_submissions').select('*').eq('id', submissionId);";
    expect(ungatedSubmissionActions(`'use server';\n${action('a', gate + read)}`)).toEqual([]);
    expect(ungatedSubmissionActions(`'use server';\n${action('a', read)}`)).toEqual(['a']);
    // A gated neighbour does not vouch for it, before or after.
    expect(ungatedSubmissionActions(`'use server';\n${action('a', gate + read)}${action('b', read)}`)).toEqual(['b']);
    expect(ungatedSubmissionActions(`'use server';\n${action('b', read)}${action('a', gate + read)}`)).toEqual(['b']);
    // An answer nobody looks at is not a check.
    expect(ungatedSubmissionActions(`'use server';\n${action('a', `await requireSubmissionReviewer(submissionId);\n${read}`)}`)).toEqual(['a']);
    for (const source of [
      "import { loadVersionChain } from '@/lib/submissions/versions';",
      "supabase.rpc('remove_submission_checklist_at_review', {})",
      "supabase.from('submission_messages')",
      "supabase.storage.from('submission-attachments')",
      'export const x = async (submissionId: string) => {}',
    ]) expect([source, worksOnSubmissions(source)]).toEqual([source, true]);
    expect(worksOnSubmissions("/* transaction_submissions */\nargs.p_include_in_submission = payload.include_in_submission;")).toBe(false);
  });

  it('every route handler is known (R8)', () => {
    expect(new Set(KNOWN_ROUTE_HANDLERS).size).toBe(KNOWN_ROUTE_HANDLERS.length);
    for (const rel of RLS_GUARDED_HANDLERS) expect(KNOWN_ROUTE_HANDLERS).toContain(rel);
    expect(discoverRouteHandlers()).toEqual([...KNOWN_ROUTE_HANDLERS].sort());
  });

  it('records the RLS-guarded handler, which PR 1 leaves unedited', () => {
    for (const rel of RLS_GUARDED_HANDLERS) {
      const source = readFileSync(join(ROOT, rel), 'utf8');
      expect(source).toContain(".from('organizations')");
      expect(source).toContain('graph_admin_consent_granted');
    }
  });
});

// ---------------------------------------------------------------------------
// Refusals, persona by persona, with an admitted admin beside each
// ---------------------------------------------------------------------------

const personaNames = Object.keys(PERSONAS) as (keyof typeof PERSONAS)[];

let quiet: jest.SpyInstance[] = [];
beforeEach(() => {
  jest.clearAllMocks();
  quiet = [
    jest.spyOn(console, 'error').mockImplementation(() => {}),
    jest.spyOn(console, 'warn').mockImplementation(() => {}),
    jest.spyOn(console, 'log').mockImplementation(() => {}),
  ];
});
afterEach(() => quiet.forEach((s) => s.mockRestore()));

describe('refused pages', () => {
  const cases = Object.entries(REFUSED_PAGES).flatMap(([page, entry]) =>
    personaNames.map((persona) => [page, persona, entry] as const)
  );

  it.each(cases)('%s refuses the %s before reading anything else', async (_page, persona, entry) => {
    given(PERSONAS[persona]);
    expect(await run(entry.invoke)).toEqual(entry.refused);
    // BACKLOG-3878: the shared portal access read also reads the licence; the SCIM
    // page keeps its own membership-only gate.
    expect(tablesRead().filter((t) => t !== 'licenses')).toEqual(['organization_members']);
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(Object.entries(REFUSED_PAGES))('%s admits a brokerage admin', async (_page, entry) => {
    given(ADMIN);
    const outcome = await run(entry.invoke);
    expect(outcome).not.toEqual(entry.refused);
    expect(outcome).not.toHaveProperty('redirect');
    expect(outcome).not.toHaveProperty('notFound');
    expect(outcome).not.toHaveProperty('threw');
    expect(outcome).not.toHaveProperty('threw');
  });

  it.each([
    'app/dashboard/page.tsx',
    'app/dashboard/submissions/page.tsx',
    'app/dashboard/submissions/[id]/page.tsx',
  ])('%s: the read log sees the admitted admin read transaction_submissions', async (page) => {
    given(ADMIN);
    await run(REFUSED_PAGES[page].invoke);
    expect(tablesRead()).toContain('transaction_submissions');
  });
});

describe('own-gate pages (D4)', () => {
  const cases = Object.entries(OWN_GATE_PAGES)
    .filter(([page]) => !AGENT_ADMITTED_PAGES.includes(page))
    .flatMap(([page, entry]) => ownGatePersonaNames.map((persona) => [page, persona, entry] as const));

  it('BACKLOG-3618: every own-gate page is either agent-admitted or agent-refused, and both lists are live', () => {
    for (const page of AGENT_ADMITTED_PAGES) expect(OWN_GATE_PAGES).toHaveProperty([page]);
    expect(cases.length).toBeGreaterThan(0);
  });

  it.each(cases)('%s refuses the %s', async (_page, persona, entry) => {
    given(OWN_GATE_PERSONAS[persona]);
    // BACKLOG-3618: both personas now pass the gate on the brokerage row, so
    // each opens the BROKERAGE template: the 404 is the editor check in
    // [id]/page.tsx, not the org filter (the personal template would be).
    expect(await run(entry.invoke)).toEqual(entry.refused);
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(Object.entries(OWN_GATE_PAGES))('%s admits a brokerage admin', async (_page, entry) => {
    given(ADMIN);
    expect(await run(entry.invoke)).not.toEqual(entry.refused);
  });

  it.each(Object.entries(OWN_GATE_PAGES))('%s admits the personal-org owner', async (_page, entry) => {
    given(PERSONAS['personal-org owner']);
    expect(await run(entry.invokeAsOwner ?? entry.invoke)).not.toEqual(entry.refused);
  });

  // BACKLOG-3618: agents are admitted here on purpose (see OWN_GATE_PAGES).
  const admitted = AGENT_ADMITTED_PAGES.flatMap((page) => ownGatePersonaNames.map((persona) => [page, persona] as const));
  it.each(admitted)('BACKLOG-3618: %s admits the %s, and writes nothing', async (page, persona) => {
    given(OWN_GATE_PERSONAS[persona]);
    const outcome = await run(OWN_GATE_PAGES[page].invoke);
    expect(outcome).not.toHaveProperty('notFound');
    expect(outcome).not.toHaveProperty('threw');
    expect(outcome).not.toHaveProperty('redirect');
    expect(outcome).not.toHaveProperty('notFound');
    expect(outcome).not.toHaveProperty('threw');
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(ownGatePersonaNames)("BACKLOG-3618: [id] opens the %s's own template", async (persona) => {
    given(OWN_GATE_PERSONAS[persona]);
    const outcome = await run(editPage(OWN_TEMPLATE_ID));
    expect(outcome).not.toHaveProperty('notFound');
    expect(outcome).not.toHaveProperty('threw');
  });

  it.each([...ownGatePersonaNames, 'brokerage admin'] as const)(
    "BACKLOG-3618: [id] refuses another member's own template to the %s",
    async (persona) => {
      given(persona === 'brokerage admin' ? ADMIN : OWN_GATE_PERSONAS[persona]);
      expect(await run(editPage(PEER_TEMPLATE_ID))).toEqual({ notFound: true });
    }
  );
});

describe('own-gate server actions (D4)', () => {
  const cases = Object.keys(OWN_GATE_ACTIONS).flatMap((name) =>
    ownGatePersonaNames.map((persona) => [name, persona] as const)
  );

  // BACKLOG-3618: the agent passes the gate; on the brokerage template each
  // action still writes nothing and says why.
  it.each(cases)('%s gives the %s the agent outcome on a brokerage template, and writes nothing', async (name, persona) => {
    given(OWN_GATE_PERSONAS[persona]);
    expect(await run(OWN_GATE_ACTIONS[name])).toEqual(AGENT_ACTION_OUTCOMES[name]);
    expect(mockEmulator.state.writes).toEqual([]);
    expect(mockRpc.mock.calls.map((c) => c[0])).not.toContain('save_checklist_template');
    for (const table of tablesRead()) expect(['licenses', 'organization_members', 'checklist_templates']).toContain(table);
  });

  it.each(['lib/actions/checklists.ts#archiveChecklistTemplate', 'lib/actions/checklists.ts#restoreChecklistTemplate'])(
    'BACKLOG-3618: %s reaches the agent\'s own template (the write is attempted)',
    async (name) => {
      given(OWN_GATE_PERSONAS['brokerage agent']);
      const fn = name.endsWith('archiveChecklistTemplate') ? 'archiveChecklistTemplate' : 'restoreChecklistTemplate';
      await run(act(checklists, fn as 'archiveChecklistTemplate', OWN_TEMPLATE_ID));
      expect(mockEmulator.state.writes).toEqual([
        expect.objectContaining({ table: 'checklist_templates', op: 'update' }),
      ]);
    }
  );

  it.each(Object.keys(OWN_GATE_ACTIONS))('%s admits a brokerage admin', async (name) => {
    given(ADMIN);
    expect(await run(OWN_GATE_ACTIONS[name])).not.toEqual(OWN_GATE_REFUSALS[name]);
  });

  it.each(Object.keys(OWN_GATE_ACTIONS))('%s admits the personal-org owner', async (name) => {
    given(PERSONAS['personal-org owner']);
    expect(await run(OWN_GATE_ACTIONS[name])).not.toEqual(OWN_GATE_REFUSALS[name]);
  });
});

describe('reviewer server actions (BACKLOG-3477)', () => {
  const cases = Object.keys(REVIEWER_ACTIONS).flatMap((name) =>
    (Object.keys(REVIEWER_REFUSED_PERSONAS) as (keyof typeof REVIEWER_REFUSED_PERSONAS)[]).map(
      (persona) => [name, persona] as const
    )
  );

  it.each(cases)('%s refuses the %s, and writes nothing', async (name, persona) => {
    given(REVIEWER_REFUSED_PERSONAS[persona]);
    expect(await run(REVIEWER_ACTIONS[name])).toEqual(REVIEWER_REFUSED);
    expect(mockEmulator.state.writes).toEqual([]);
    for (const table of tablesRead()) expect(['transaction_submissions']).toContain(table);
    expect(mockRpc.mock.calls.map((c) => c[0])).not.toContain('set_submission_checklist_reviewer_check');
    expect(mockRpc.mock.calls.map((c) => c[0])).not.toContain('add_submission_checklist_at_review');
  });

  it.each(Object.keys(REVIEWER_ACTIONS))('%s admits a brokerage admin', async (name) => {
    given(ADMIN);
    expect(await run(REVIEWER_ACTIONS[name])).not.toEqual(REVIEWER_REFUSED);
    expect(mockRpc.mock.calls.map((c) => c[0])).toContain('can_review_submission_of');
  });

  it.each(Object.keys(REVIEWER_ACTIONS))('BACKLOG-4293: %s refuses a deal of a submitter the broker does not review', async (name) => {
    given([brokerageMembership('broker')]);
    expect(await run(REVIEWER_ACTIONS[name])).not.toEqual(REVIEWER_REFUSED);
    mockOutsideMyGroups = [FIXTURE_OTHER_USER_ID];
    try {
      given([brokerageMembership('broker')]);
      mockRpc.mockClear();
      expect(await run(REVIEWER_ACTIONS[name])).toEqual(REVIEWER_REFUSED);
      expect(mockEmulator.state.writes).toEqual([]);
      expect(mockRpc.mock.calls).toEqual([
        ['can_review_submission_of', { p_org_id: FIXTURE_BROKERAGE_ORG_ID, p_submitter: FIXTURE_OTHER_USER_ID }],
      ]);
    } finally {
      mockOutsideMyGroups = [];
    }
  });
});

describe('refused server actions', () => {
  const cases = Object.keys(REFUSED_ACTIONS).flatMap((name) =>
    personaNames.map((persona) => [name, persona] as const)
  );

  it.each(cases)('%s refuses the %s, and writes nothing', async (name, persona) => {
    given(PERSONAS[persona]);
    expect(await run(REFUSED_ACTIONS[name])).toEqual(refusalFor(name, persona));
    expect(mockEmulator.state.writes).toEqual([]);
    const allowed = READS_BEFORE_REFUSAL[name] ?? ['licenses', 'organization_members'];
    for (const table of tablesRead()) expect(allowed).toContain(table);
  });

  it.each(Object.keys(REFUSED_ACTIONS))('%s admits a brokerage admin', async (name) => {
    given(ADMIN);
    const outcome = await run(REFUSED_ACTIONS[name]);
    for (const persona of personaNames) expect(outcome).not.toEqual(refusalFor(name, persona));
  });
});

describe('plan-gated pages: My Transactions (BACKLOG-3080, R7)', () => {
  it('this harness reads the My Transactions key as ON, so refusals below are not the plan', async () => {
    const { isFeatureEnabledFailClosed } = await import('@/lib/feature-gate');
    expect(await isFeatureEnabledFailClosed(FIXTURE_BROKERAGE_ORG_ID, 'portal_my_transactions')).toBe(true);
    const { isFeatureEnabledStrict } = await import('@/lib/feature-gate');
    expect(isFeatureEnabledStrict(null, 'portal_my_transactions')).toBe(true);
  });

  const refusedCases = Object.entries(PLAN_GATED_PAGES).flatMap(([page, entry]) =>
    (Object.keys(PLAN_GATED_REFUSED) as (keyof typeof PLAN_GATED_REFUSED)[]).map((p) => [page, p, entry] as const)
  );
  it.each(refusedCases)('%s refuses the %s before reading anything else', async (_page, persona, entry) => {
    given(PLAN_GATED_REFUSED[persona]);
    expect(await run(entry.invoke)).toEqual(entry.refused);
    expect(tablesRead()).toEqual(['licenses', 'organization_members']);
    expect(mockEmulator.state.writes).toEqual([]);
  });

  const admittedCases = Object.entries(PLAN_GATED_PAGES).flatMap(([page, entry]) =>
    (Object.keys(PLAN_GATED_ADMITTED) as (keyof typeof PLAN_GATED_ADMITTED)[]).map((p) => [page, p, entry] as const)
  );
  it.each(admittedCases)('%s admits the %s, reads its submissions and writes nothing', async (_page, persona, entry) => {
    given(PLAN_GATED_ADMITTED[persona]);
    const outcome = await run(entry.invoke);
    expect(outcome).not.toEqual(entry.refused);
    expect(outcome).not.toHaveProperty('threw');
    expect(outcome).not.toHaveProperty('redirect');
    expect(outcome).not.toHaveProperty('notFound');
    expect(outcome).not.toHaveProperty('threw');
    expect(tablesRead()).toContain('transaction_submissions');
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(['app/dashboard/submissions/page.tsx', 'app/dashboard/submissions/[id]/page.tsx'])(
    'C3: %s still refuses a brokerage agent whose plan has My Transactions on',
    async (page) => {
      given(PLAN_GATED_ADMITTED['brokerage agent']);
      expect(await run(REFUSED_PAGES[page].invoke)).toEqual({ redirect: '/dashboard' });
      expect(tablesRead()).toEqual(['licenses', 'organization_members']);
    }
  );
});

/**
 * BACKLOG-3844 (SR R1): the billing page is its own gate. Middleware is not in
 * this path (pages are invoked directly), and a request carrying any
 * impersonation cookie skips middleware's membership check in production too,
 * so the refusals below are the page's own. The flag is forced ON so a refusal
 * can only be the access rule. A failed membership read and a real
 * impersonation session are covered in __tests__/app/dashboard/billing/.
 */
describe('billing page (BACKLOG-3844)', () => {
  const OLD = process.env.BILLING_ENABLED;
  const OLD_KEY = process.env.STRIPE_SECRET_KEY;
  beforeAll(() => {
    process.env.BILLING_ENABLED = 'true';
    process.env.STRIPE_SECRET_KEY = 'sk_test_route_audit';
  });
  afterAll(() => {
    if (OLD === undefined) delete process.env.BILLING_ENABLED;
    else process.env.BILLING_ENABLED = OLD;
    if (OLD_KEY === undefined) delete process.env.STRIPE_SECRET_KEY;
    else process.env.STRIPE_SECRET_KEY = OLD_KEY;
  });
  const page = BILLING_PAGES['app/dashboard/billing/page.tsx'];

  it.each([
    ['brokerage agent', PERSONAS['brokerage agent']],
    ['[agent, broker] (two brokerage rows)', PERSONAS['[agent, broker] (two brokerage rows)']],
    ['[brokerage agent, personal-org owner]', [brokerageMembership('agent'), personalMembership()]],
  ] as const)('refuses the %s before reading anything else, and writes nothing', async (_n, rows) => {
    given(rows);
    expect(await run(page.invoke)).toEqual(page.refused);
    expect(tablesRead()).toEqual(['licenses', 'organization_members']);
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each([
    ['personal-org owner', PERSONAS['personal-org owner']],
    ['brokerage admin', ADMIN],
  ] as const)('admits the %s, and writes nothing', async (_n, rows) => {
    given(rows);
    expect(await run(page.invoke)).toEqual({ element: 'BillingPage' });
    expect(mockEmulator.state.writes).toEqual([]);
  });
});

/**
 * BACKLOG-3847: the Agent plan actions refuse every brokerage persona (and a
 * brokerage admin, whose billing page is the organization's) before reading
 * any billing table, and write nothing. The personal-org owner passes the gate.
 */
describe('Agent plan actions (BACKLOG-3847)', () => {
  const OLD = process.env.BILLING_ENABLED;
  const OLD_KEY = process.env.STRIPE_SECRET_KEY;
  beforeAll(() => {
    process.env.BILLING_ENABLED = 'true';
    process.env.STRIPE_SECRET_KEY = 'sk_test_route_audit';
  });
  afterAll(() => {
    if (OLD === undefined) delete process.env.BILLING_ENABLED;
    else process.env.BILLING_ENABLED = OLD;
    if (OLD_KEY === undefined) delete process.env.STRIPE_SECRET_KEY;
    else process.env.STRIPE_SECRET_KEY = OLD_KEY;
  });
  const refusedPersonas = {
    'brokerage agent': PERSONAS['brokerage agent'],
    '[agent, broker] (two brokerage rows)': PERSONAS['[agent, broker] (two brokerage rows)'],
    '[brokerage agent, personal-org owner]': [brokerageMembership('agent'), personalMembership()],
    'brokerage admin': ADMIN,
  } as const;
  const cases = Object.keys(BILLING_ACTIONS).flatMap((name) =>
    (Object.keys(refusedPersonas) as (keyof typeof refusedPersonas)[]).map((persona) => [name, persona] as const)
  );

  it.each(cases)('%s refuses the %s before reading anything else', async (name, persona) => {
    given(refusedPersonas[persona]);
    expect(await run(BILLING_ACTIONS[name])).toEqual(BILLING_ACTION_REFUSED);
    expect(tablesRead()).toEqual(['licenses', 'organization_members']);
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(Object.keys(BILLING_ACTIONS))('%s admits the personal-org owner past the gate', async (name) => {
    given(PERSONAS['personal-org owner']);
    const outcome = await run(BILLING_ACTIONS[name]);
    expect(outcome).not.toEqual(BILLING_ACTION_REFUSED);
    expect(outcome).not.toHaveProperty('threw');
  });
});

// ===========================================================================
// BACKLOG-3917: a brokerage member whose license_status does not grant access.
// ===========================================================================
//
// The rows are the brokerage fixture rows with `license_status` as its writers
// leave it: 'suspended' is written by lib/actions/deactivateUser.ts (service
// client) and by directory-sync; 'expired' has NO writer today and is kept
// because the rule is an allow-list (a deny-list on 'suspended' would admit it).
//
// The emulated RPCs above are the PRE-3917 definitions (no status term), so
// every refusal below is the app's own: it holds even where the database would
// still have said yes.
//
// Founder decision c55ba156: My Account and their own Support only — no
// transactions, submissions, billing, checklists, admin or settings — and never
// their personal plan.

const deactivated = (role: string, status: string): Row => ({ ...brokerageMembership(role), license_status: status });

const DEACTIVATED_PERSONAS = {
  'suspended brokerage admin': [deactivated('admin', 'suspended')],
  'expired brokerage admin': [deactivated('admin', 'expired')],
  'suspended brokerage it_admin': [deactivated('it_admin', 'suspended')],
  'suspended brokerage broker': [deactivated('broker', 'suspended')],
  'suspended brokerage agent': [deactivated('agent', 'suspended')],
  // The fall-through case (SR 43bbc1c1): a personal row listed FIRST.
  '[personal-org owner, suspended brokerage admin]': [personalMembership(), deactivated('admin', 'suspended')],
} as const;
type DeactivatedPersona = keyof typeof DEACTIVATED_PERSONAS;
const deactivatedNames = Object.keys(DEACTIVATED_PERSONAS) as DeactivatedPersona[];
/**
 * BACKLOG-3851: the reverted persona (deactivated AND owns a personal row) is
 * back on individual pay-as-you-go, so Billing and their OWN checklists open
 * for them exactly as for a solo user; the BACKLOG-3851 block below pins that.
 * Every brokerage surface keeps refusing them (the loops above still include it).
 */
const REVERTED_PERSONA: DeactivatedPersona = '[personal-org owner, suspended brokerage admin]';
const notReverted = deactivatedNames.filter((p) => p !== REVERTED_PERSONA);

/** An ACTIVE brokerage admin whose own licence is suspended (BACKLOG-3878 scope add). */
function givenLicenceSuspendedAdmin(): void {
  given(ADMIN);
  mockEmulator.state.rows.licenses = [{ user_id: FIXTURE_USER_ID, status: 'suspended' }];
}

describe('BACKLOG-3917: deactivated brokerage member', () => {
  const OLD = process.env.BILLING_ENABLED;
  const OLD_KEY = process.env.STRIPE_SECRET_KEY;
  beforeAll(() => {
    process.env.BILLING_ENABLED = 'true';
    process.env.STRIPE_SECRET_KEY = 'sk_test_route_audit';
  });
  afterAll(() => {
    if (OLD === undefined) delete process.env.BILLING_ENABLED;
    else process.env.BILLING_ENABLED = OLD;
    if (OLD_KEY === undefined) delete process.env.STRIPE_SECRET_KEY;
    else process.env.STRIPE_SECRET_KEY = OLD_KEY;
  });

  const pageCases = (pages: Record<string, PageEntry>, names: DeactivatedPersona[] = deactivatedNames) =>
    Object.entries(pages).flatMap(([page, entry]) => names.map((p) => [page, p, entry] as const));

  it.each(pageCases(REFUSED_PAGES))('%s refuses the %s', async (_page, persona, entry) => {
    given(DEACTIVATED_PERSONAS[persona]);
    expect(await run(entry.invoke)).toEqual(entry.refused);
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(pageCases(OWN_GATE_PAGES, notReverted))('checklists: %s refuses the %s', async (_page, persona, entry) => {
    given(DEACTIVATED_PERSONAS[persona]);
    expect(await run(entry.invoke)).toEqual(entry.refused);
    if (entry.invokeAsOwner) expect(await run(entry.invokeAsOwner)).toEqual(entry.refused);
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(pageCases(PLAN_GATED_PAGES))('my transactions: %s refuses the %s', async (_page, persona, entry) => {
    given(DEACTIVATED_PERSONAS[persona]);
    expect(await run(entry.invoke)).toEqual(entry.refused);
    expect(tablesRead().filter((t) => t !== 'licenses')).toEqual(['organization_members']);
  });

  it.each(pageCases(BILLING_PAGES, notReverted))('billing: %s refuses the %s', async (_page, persona, entry) => {
    given(DEACTIVATED_PERSONAS[persona]);
    expect(await run(entry.invoke)).toEqual(entry.refused);
  });

  // support/[id] is a client component (useParams): no server gate to run here.
  it.each(FLOOR_PAGES.filter((p) => p !== 'app/dashboard/support/[id]/page.tsx'))(
    '%s is still open to a suspended brokerage admin (floor)',
    async (page) => {
      given(DEACTIVATED_PERSONAS['suspended brokerage admin']);
      const mod = (await import(`@/${page.replace(/\.tsx$/, '')}`)) as { default: (a: unknown) => unknown };
      const outcome = await run(() => mod.default(idParams('ticket-3917')));
      expect(outcome).not.toHaveProperty('redirect');
      expect(outcome).not.toHaveProperty('notFound');
      expect(outcome).not.toHaveProperty('threw');
    }
  );

  const actionCases = (names: string[], personas: DeactivatedPersona[] = deactivatedNames) =>
    names.flatMap((name) => personas.map((p) => [name, p] as const));

  it.each(actionCases(Object.keys(REFUSED_ACTIONS)))('%s refuses the %s, and writes nothing', async (name, persona) => {
    given(DEACTIVATED_PERSONAS[persona]);
    expect(await run(REFUSED_ACTIONS[name])).toEqual(refusalFor(name, 'personal-org owner'));
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(Object.keys(REFUSED_ACTIONS))('%s refuses an active admin whose licence is suspended', async (name) => {
    givenLicenceSuspendedAdmin();
    expect(await run(REFUSED_ACTIONS[name])).toEqual(refusalFor(name, 'personal-org owner'));
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(actionCases(Object.keys(OWN_GATE_ACTIONS), notReverted))('checklists: %s refuses the %s', async (name, persona) => {
    given(DEACTIVATED_PERSONAS[persona]);
    expect(await run(OWN_GATE_ACTIONS[name])).toEqual(OWN_GATE_REFUSALS[name]);
    expect(mockEmulator.state.writes).toEqual([]);
    expect(mockRpc.mock.calls.map((c) => c[0])).not.toContain('save_checklist_template');
  });

  const reviewerCases = actionCases(Object.keys(REVIEWER_ACTIONS));
  it.each(reviewerCases)('review: %s refuses the %s, and writes nothing', async (name, persona) => {
    given(DEACTIVATED_PERSONAS[persona]);
    expect(await run(REVIEWER_ACTIONS[name])).toEqual(REVIEWER_REFUSED);
    expect(mockEmulator.state.writes).toEqual([]);
    const called = mockRpc.mock.calls.map((c) => c[0]);
    for (const rpc of called) expect(rpc).toBe('can_review_submission_of');
  });

  it.each(Object.keys(REVIEWER_ACTIONS))('review: %s refuses an active admin whose licence is suspended', async (name) => {
    givenLicenceSuspendedAdmin();
    expect(await run(REVIEWER_ACTIONS[name])).toEqual(REVIEWER_REFUSED);
    expect(mockRpc.mock.calls.map((c) => c[0]).filter((n) => n !== 'can_review_submission_of')).toEqual([]);
  });

  it.each(Object.keys(BILLING_ACTIONS))('billing: %s refuses a suspended brokerage admin (no personal row)', async (name) => {
    given(DEACTIVATED_PERSONAS['suspended brokerage admin']);
    expect(await run(BILLING_ACTIONS[name])).toEqual(BILLING_ACTION_REFUSED);
    expect(tablesRead()).toEqual(['licenses', 'organization_members']);
    expect(mockEmulator.state.writes).toEqual([]);
  });

  // Positive twins: the same rows with license_status 'active' are admitted, so
  // the refusals above are about the status and nothing else.
  it.each(Object.keys(REFUSED_ACTIONS))('%s still admits an ACTIVE brokerage admin (twin)', async (name) => {
    given([deactivated('admin', 'active')]);
    expect(await run(REFUSED_ACTIONS[name])).not.toEqual(refusalFor(name, 'personal-org owner'));
  });
  it.each(Object.keys(REVIEWER_ACTIONS))('review: %s still admits an ACTIVE brokerage admin (twin)', async (name) => {
    given([deactivated('admin', 'active')]);
    expect(await run(REVIEWER_ACTIONS[name])).not.toEqual(REVIEWER_REFUSED);
  });
});

// ===========================================================================
// BACKLOG-3851: a deactivated member back on individual pay-as-you-go.
// ===========================================================================
//
// Founder ruling (BACKLOG-3851 PR-2a, QA-2 a): a member deactivated by their
// brokerage (suspended / expired) who holds their own personal row — the M2
// revert trigger attaches it — gets exactly what a solo user gets: Billing and
// their own Checklists page. The rows are the persona BACKLOG-3917 refused;
// each case below compares against the plain personal-org owner on the same
// entry, so "admitted" means "treated as the solo user", not merely "not
// refused". Brokerage surfaces keep refusing them (BACKLOG-3917 block above).

const REVERTED_ROWS = {
  'suspended, personal row first': [personalMembership(), deactivated('admin', 'suspended')],
  'suspended, personal row last': [deactivated('admin', 'suspended'), personalMembership()],
  'expired agent, personal row last': [deactivated('agent', 'expired'), personalMembership()],
} as const;
const revertedNames = Object.keys(REVERTED_ROWS) as (keyof typeof REVERTED_ROWS)[];
/** getPersonalOrganization's row (lib/billing/customers.ts reads id, is_test by personal_owner_user_id). */
const PERSONAL_ORG_ROW: Row = { id: FIXTURE_PERSONAL_ORG_ID, personal_owner_user_id: FIXTURE_USER_ID, is_test: true };

function givenWithPersonalOrg(rows: readonly Row[]): void {
  given(rows);
  mockEmulator.state.rows.organizations = [...(mockEmulator.state.rows.organizations ?? []), PERSONAL_ORG_ROW];
}

describe('BACKLOG-3851: deactivated member back on pay-as-you-go', () => {
  const OLD = process.env.BILLING_ENABLED;
  const OLD_KEY = process.env.STRIPE_SECRET_KEY;
  beforeAll(() => {
    process.env.BILLING_ENABLED = 'true';
    process.env.STRIPE_SECRET_KEY = 'sk_test_route_audit';
  });
  afterAll(() => {
    if (OLD === undefined) delete process.env.BILLING_ENABLED;
    else process.env.BILLING_ENABLED = OLD;
    if (OLD_KEY === undefined) delete process.env.STRIPE_SECRET_KEY;
    else process.env.STRIPE_SECRET_KEY = OLD_KEY;
  });

  /** The same entry run as the plain personal-org owner: outcome, tables read, writes. */
  async function asSoloOwner(entry: () => Promise<unknown>) {
    givenWithPersonalOrg(PERSONAS['personal-org owner']);
    mockGetAgentPlanView.mockClear();
    const outcome = await run(entry);
    return { outcome, tables: tablesRead(), writes: writesNoClock() };
  }

  /** The writes with clock values (e.g. archived_at = now) masked, so two runs compare. */
  function writesNoClock() {
    return JSON.parse(
      JSON.stringify(mockEmulator.state.writes).replace(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z/g, '<now>')
    );
  }

  const pageCases = (pages: Record<string, PageEntry>) =>
    Object.entries(pages).flatMap(([page, entry]) => revertedNames.map((p) => [page, p, entry] as const));

  it.each(pageCases(BILLING_PAGES))('billing: %s treats the %s member as the solo owner', async (_page, persona, entry) => {
    const solo = await asSoloOwner(entry.invoke);
    expect(solo.outcome).not.toEqual(entry.refused);
    givenWithPersonalOrg(REVERTED_ROWS[persona]);
    expect(await run(entry.invoke)).toEqual(solo.outcome);
  });

  const actionCases = Object.keys(BILLING_ACTIONS).flatMap((name) => revertedNames.map((p) => [name, p] as const));
  it.each(actionCases)('billing: %s acts on the personal organization of the %s member', async (name, persona) => {
    const solo = await asSoloOwner(BILLING_ACTIONS[name]);
    givenWithPersonalOrg(REVERTED_ROWS[persona]);
    mockGetAgentPlanView.mockClear();
    const outcome = await run(BILLING_ACTIONS[name]);
    expect(outcome).not.toEqual(BILLING_ACTION_REFUSED);
    // No 'threw' check here: with the personal organization seeded, two card
    // actions reach Stripe calls this file's Stripe stub does not provide, and
    // throw there — past the gate, identically for the solo owner (toEqual below).
    // The plan view the action acts on is the caller's personal organization.
    expect(mockGetAgentPlanView).toHaveBeenCalledTimes(1);
    expect(mockGetAgentPlanView.mock.calls[0][1]).toBe(FIXTURE_USER_ID);
    const view = (await mockGetAgentPlanView.mock.results[0].value) as { personalOrganizationId: string | null };
    expect(view.personalOrganizationId).toBe(FIXTURE_PERSONAL_ORG_ID);
    // Deliberately changed from ['licenses', 'organization_members']: the same
    // reads and writes as the solo owner.
    expect(outcome).toEqual(solo.outcome);
    expect(tablesRead()).toEqual(solo.tables);
    expect(writesNoClock()).toEqual(solo.writes);
  });

  it.each(pageCases(OWN_GATE_PAGES))('checklists: %s treats the %s member as the solo owner', async (_page, persona, entry) => {
    const solo = await asSoloOwner(entry.invokeAsOwner ?? entry.invoke);
    expect(solo.outcome).not.toEqual(entry.refused);
    givenWithPersonalOrg(REVERTED_ROWS[persona]);
    expect(await run(entry.invokeAsOwner ?? entry.invoke)).toEqual(solo.outcome);
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(revertedNames)('checklists: the brokerage template editor still refuses the %s member', async (persona) => {
    givenWithPersonalOrg(REVERTED_ROWS[persona]);
    expect(await run(OWN_GATE_PAGES['app/dashboard/checklists/[id]/page.tsx'].invoke)).toEqual({ notFound: true });
  });

  const ownActionCases = Object.keys(OWN_GATE_ACTIONS).flatMap((name) => revertedNames.map((p) => [name, p] as const));
  it.each(ownActionCases)('checklists: %s treats the %s member as the solo owner', async (name, persona) => {
    const solo = await asSoloOwner(OWN_GATE_ACTIONS[name]);
    givenWithPersonalOrg(REVERTED_ROWS[persona]);
    expect(await run(OWN_GATE_ACTIONS[name])).toEqual(solo.outcome);
    expect(writesNoClock()).toEqual(solo.writes);
  });
});

// ---------------------------------------------------------------------------
// BACKLOG-4238: AI apps pages and actions, gated by MCP_ENABLED
// ---------------------------------------------------------------------------

describe('MCP-gated pages and actions (BACKLOG-4238)', () => {
  const MCP_ENV = ['MCP_ENABLED', 'MCP_PUBLIC_ORIGIN'] as const;
  const saved: Record<string, string | undefined> = {};
  beforeAll(() => {
    for (const k of MCP_ENV) saved[k] = process.env[k];
  });
  afterEach(() => {
    for (const k of MCP_ENV) {
      if (saved[k] === undefined) delete process.env[k];
      else process.env[k] = saved[k];
    }
  });
  const mcpOff = () => {
    for (const k of MCP_ENV) delete process.env[k];
  };
  const mcpOn = () => {
    process.env.MCP_ENABLED = 'true';
    process.env.MCP_PUBLIC_ORIGIN = 'https://portal.test';
  };
  const everyone = { ...PERSONAS, 'brokerage admin': ADMIN } as Record<string, readonly Row[]>;
  const mcpRpcCalls = () => mockRpc.mock.calls.filter(([name]) => String(name).startsWith('mcp_'));

  const pageCases = Object.entries(MCP_GATED_PAGES).flatMap(([page, entry]) =>
    Object.keys(everyone).map((persona) => [page, persona, entry] as const)
  );
  it.each(pageCases)('MCP off: %s is notFound for the %s, before any read', async (_page, persona, entry) => {
    mcpOff();
    given(everyone[persona]);
    expect(await run(entry.invoke)).toEqual({ notFound: true });
    expect(mockReadAccountRequest).not.toHaveBeenCalled();
    expect(mcpRpcCalls()).toEqual([]);
    expect(tablesRead()).toEqual([]);
  });

  const actionCases = Object.keys(MCP_GATED_ACTIONS).flatMap((name) =>
    Object.keys(everyone).map((persona) => [name, persona] as const)
  );
  it.each(actionCases)('MCP off: %s refuses the %s with no database call', async (name, persona) => {
    mcpOff();
    given(everyone[persona]);
    expect(await run(MCP_GATED_ACTIONS[name])).toEqual(MCP_GATED_ACTION_OFF[name]);
    expect(mockReadAccountRequest).not.toHaveBeenCalled();
    expect(mcpRpcCalls()).toEqual([]);
    expect(mockEmulator.state.writes).toEqual([]);
  });

  it.each(pageCases)('MCP on: %s renders for the %s', async (_page, persona, entry) => {
    mcpOn();
    given(everyone[persona]);
    const outcome = await run(entry.invoke);
    expect(outcome).toHaveProperty('element');
  });

  it.each(actionCases)('MCP on: %s is past the MCP gate for the %s', async (name, persona) => {
    mcpOn();
    given(everyone[persona]);
    const outcome = await run(MCP_GATED_ACTIONS[name]);
    expect(outcome).toHaveProperty('returned');
    expect(outcome).not.toEqual(MCP_GATED_ACTION_OFF[name]);
  });
});
