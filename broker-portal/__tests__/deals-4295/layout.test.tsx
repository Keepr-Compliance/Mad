/**
 * BACKLOG-4295 PR-2 (SR S5): the dashboard layout's My deals read. It starts before the layout's other reads (not
 * after them), and a failed, refused or thrown read hides the entry without breaking the shell.
 * Same harness as __tests__/app/dashboard/layout-checklists.test.tsx (PostgREST emulator for the membership read).
 */

import { brokerageMembership, createPostgrestEmulator } from '../helpers/postgrestEmulator';

const mockGetUser = jest.fn();
const mockEmulator = createPostgrestEmulator();
const mockGetImpersonationSession = jest.fn();
const mockOrder: string[] = [];
let mockEntitled: () => unknown = () => ({ data: true, error: null });
let mockOrgSuspended = false;

jest.mock('@/lib/supabase/server', () => ({
  createClient: async () => ({
    auth: { getUser: () => mockGetUser() },
    from: (table: string) => mockEmulator.from(table),
    rpc: (fn: string) => {
      if (fn === 'org_billing_suspended') return Promise.resolve({ data: mockOrgSuspended, error: null });
      if (fn !== 'cloud_autosave_entitled') return Promise.resolve({ data: null, error: null });
      mockOrder.push('nav read');
      return mockEntitled();
    },
  }),
}));
jest.mock('@/lib/impersonation', () => ({ getImpersonationSession: () => mockGetImpersonationSession() }));
jest.mock('@/lib/checklist-access', () => ({
  isChecklistPageEnabled: async () => {
    mockOrder.push('checklist gate');
    return false;
  },
}));
jest.mock('next/navigation', () => ({
  redirect: () => {
    throw new Error('NEXT_REDIRECT');
  },
}));

import DashboardLayout from '@/app/dashboard/layout';
import { DashboardShell } from '@/components/layout/DashboardShell';

async function shellProps(): Promise<Record<string, unknown>> {
  const element = await DashboardLayout({ children: null });
  expect(element.type).toBe(DashboardShell);
  return element.props as Record<string, unknown>;
}

beforeEach(() => {
  mockOrder.length = 0;
  mockGetUser.mockResolvedValue({ data: { user: { id: 'u1', email: 'agent@example.test' } } });
  mockEmulator.reset();
  mockEmulator.set({ rows: { organization_members: [brokerageMembership('agent', 'post', 'u1')] } });
  mockGetImpersonationSession.mockResolvedValue(null);
  mockEntitled = () => Promise.resolve({ data: true, error: null });
  mockOrgSuspended = false;
});

describe('DashboardLayout: showMyDeals', () => {
  it('is true on cloud_autosave_entitled() = true, and the read starts before the other layout reads', async () => {
    expect((await shellProps()).showMyDeals).toBe(true);
    expect(mockOrder[0]).toBe('nav read');
    expect(mockOrder).toContain('checklist gate');
  });

  it.each([
    ['false', () => Promise.resolve({ data: false, error: null })],
    ['an error answer', () => Promise.resolve({ data: null, error: { code: 'PGRST202' } })],
    ['a rejected call', () => Promise.reject(new Error('network'))],
    [
      'a synchronous throw',
      () => {
        throw new Error('boom');
      },
    ],
  ])('%s hides the entry and the shell still renders', async (_n, answer) => {
    mockEntitled = answer;
    expect((await shellProps()).showMyDeals).toBe(false);
  });

  // Middleware refuses these people the path (lib/auth/membership.ts) or keeps them to Billing / Support / My Account,
  // so the layout neither asks nor shows the entry; the shell still renders.
  it.each([
    ['a deactivated member', () => mockEmulator.set({ rows: { organization_members: [{ ...brokerageMembership('agent', 'post', 'u1'), license_status: 'suspended' }] } })],
    ['an unlicensed member', () => mockEmulator.set({ rows: { organization_members: [{ ...brokerageMembership('agent', 'post', 'u1'), license_status: 'unassigned' }] } })],
    [
      'a suspended account',
      () =>
        mockEmulator.set({
          rows: { organization_members: [brokerageMembership('agent', 'post', 'u1')], licenses: [{ user_id: 'u1', status: 'suspended' }] },
        }),
    ],
    [
      'an admin of a suspended brokerage',
      () => {
        mockEmulator.set({ rows: { organization_members: [brokerageMembership('admin', 'post', 'u1')] } });
        mockOrgSuspended = true;
      },
    ],
  ])('%s: no nav read, no entry, and the shell renders', async (_n, setup) => {
    mockEmulator.reset();
    setup();
    expect((await shellProps()).showMyDeals).toBe(false);
    expect(mockOrder).not.toContain('nav read');
  });

  it('control for the four cases above: an active admin of a brokerage that is not suspended does get the read', async () => {
    mockEmulator.reset();
    mockEmulator.set({ rows: { organization_members: [brokerageMembership('admin', 'post', 'u1')] } });
    expect((await shellProps()).showMyDeals).toBe(true);
    expect(mockOrder).toContain('nav read');
  });

  it('during a support session the read is not made', async () => {
    mockGetImpersonationSession.mockResolvedValue({ target_email: 't@example.test', target_name: 'T' });
    expect((await shellProps()).showMyDeals).toBe(false);
    expect(mockOrder).not.toContain('nav read');
  });
});
