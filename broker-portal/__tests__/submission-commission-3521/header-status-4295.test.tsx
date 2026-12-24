/**
 * The status pill of the submission review page header — BACKLOG-4295.
 *
 * The header card is a part My deals uses too (components/submission/PropertyParts.tsx), so a change made for My deals
 * can reach this page. Runs the real server page against the PostgREST emulator; the mocks and the submission row are
 * transcribed from ./commission.test.tsx, whose suite does not look at the pill.
 */

import type React from 'react';

import {
  FIXTURE_BROKERAGE_ORG_ID,
  FIXTURE_USER_ID,
  brokerageMembership,
  createPostgrestEmulator,
  type Row,
} from '../helpers/postgrestEmulator';
import { ORG_WITHOUT_PLAN_FEATURES, withFeature } from '../fixtures/orgFeatures';

const mockEmulator = createPostgrestEmulator();
const mockGetUser = jest.fn();
const mockRpc = jest.fn(async (name: string) =>
  name === 'broker_get_org_features'
    ? { data: withFeature(ORG_WITHOUT_PLAN_FEATURES, 'broker_portal_access', true), error: null }
    : { data: name === 'can_review_submission' ? true : null, error: null }
);

jest.mock('@/lib/supabase/server', () => ({
  createClient: jest.fn(async () => ({
    auth: { getUser: mockGetUser },
    from: (table: string) => mockEmulator.from(table),
    rpc: mockRpc,
  })),
}));
jest.mock('@/lib/supabase/service', () => ({
  createServiceClient: jest.fn(() => ({ from: (t: string) => mockEmulator.from(t), rpc: mockRpc })),
}));
jest.mock('@/lib/impersonation', () => ({ getImpersonationSession: jest.fn(async () => null) }));
jest.mock('next/navigation', () => ({
  redirect: (to: string) => {
    throw new Error(`redirect:${to}`);
  },
  notFound: () => {
    throw new Error('notFound');
  },
  useRouter: () => ({ refresh: jest.fn(), push: jest.fn() }),
}));
jest.mock('@/lib/actions/submissionChecklists', () => ({
  setReviewerCheck: jest.fn(),
  addChecklistAtReview: jest.fn(),
  removeChecklistAtReview: jest.fn(),
  restoreChecklistAtReview: jest.fn(),
}));
jest.mock('@/components/submission/AttachmentViewerModal', () => ({ AttachmentViewerModal: () => null }));
jest.mock('next/link', () => ({ __esModule: true, default: () => null }));
jest.mock('@/components/submission/MessageList', () => ({
  ...jest.requireActual('@/components/submission/MessageList'),
  MessageList: function MessageList() {
    return null;
  },
}));
jest.mock('@/components/submission/AttachmentList', () => ({ AttachmentList: function AttachmentList() { return null; } }));
jest.mock('@/components/submission/ReviewActions', () => ({ ReviewActions: function ReviewActions() { return null; } }));
jest.mock('@/components/submission/StatusHistory', () => ({ StatusHistory: function StatusHistory() { return null; } }));
jest.mock('@/components/submission/ChecklistReview', () => ({ ChecklistReview: function ChecklistReview() { return null; } }));
jest.mock('@/components/submission/SubmissionVersions', () => ({ SubmissionVersions: function SubmissionVersions() { return null; } }));

import { render, screen } from '@testing-library/react';
import SubmissionDetailPage from '@/app/dashboard/submissions/[id]/page';

const SUB = '00000000-0000-4000-8000-000000352101'; // pii-allow-uuid: invented fixture id
const AGENT_ID = '00000000-0000-4000-8000-000000352102'; // pii-allow-uuid: invented fixture id

const subRow = (status: string): Row => ({
  id: SUB,
  organization_id: FIXTURE_BROKERAGE_ORG_ID,
  submitted_by: AGENT_ID,
  local_transaction_id: 'deal-1',
  version: 1,
  status,
  property_address: 'Fixture Street',
  property_city: 'Fixture City',
  property_state: 'CA',
  property_zip: '00000',
  transaction_type: 'purchase',
  listing_price: null,
  sale_price: null,
  started_at: null,
  closed_at: null,
  message_count: 3,
  attachment_count: 1,
  parent_submission_id: null,
  created_at: '2026-09-29T09:00:00+00:00',
  status_history: [],
  commission_adjustment_reason: null,
  commission_offered_rate: null,
  commission_actual_rate: null,
  commission_gross_amount: null,
});

let quiet: jest.SpyInstance[] = [];
beforeEach(() => {
  quiet = [jest.spyOn(console, 'error').mockImplementation(() => {}), jest.spyOn(console, 'log').mockImplementation(() => {})];
});
afterEach(() => quiet.forEach((s) => s.mockRestore()));

// Decided and sent-back statuses only: opening a 'submitted' one marks it under review.
it.each([
  ['needs_changes', 'Needs Changes', 'bg-orange-100 text-orange-800'],
  ['approved', 'Approved', 'bg-green-100 text-green-800'],
  ['rejected', 'Rejected', 'bg-red-100 text-red-800'],
])('the header shows the status %s as "%s", in its colour, beside the address', async (status, label, colour) => {
  mockGetUser.mockResolvedValue({ data: { user: { id: FIXTURE_USER_ID, email: 'viewer@fixture.example.test' } } });
  mockEmulator.reset();
  mockEmulator.set({
    rows: {
      organization_members: [brokerageMembership('broker')],
      transaction_submissions: [subRow(status)],
      users: [{ id: FIXTURE_USER_ID, display_name: 'viewer', first_name: null, last_name: null, email: 'viewer@fixture.example.test' }],
      submission_attachments: [],
      submission_messages: [],
    },
  });
  render((await SubmissionDetailPage({ params: Promise.resolve({ id: SUB }) })) as React.ReactElement);
  const pill = screen.getByText(label);
  expect(pill.className).toContain(colour);
  expect(pill.parentElement?.contains(screen.getByRole('heading', { level: 1, name: 'Fixture Street' }))).toBe(true);
});
