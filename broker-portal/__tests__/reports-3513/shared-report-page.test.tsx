/**
 * Shared report page, Save as report, Delete — BACKLOG-3513 PR-3b.
 * The index moved to reports-index.test.tsx in PR-3g.
 *
 * The REAL page (app/dashboard/reports/d/[id]/page.tsx), the REAL server reads
 * (lib/reports/definitions/server.ts) and the REAL loader run. Mocked: the gate's
 * caller (getReportsCaller / requireMyReports), the session client's rpc and the
 * organizations name read, the browser client, next/navigation.
 *
 * Reply shapes transcribed from migration 20261112200000: broker_report_def_get
 * {id, organization_id, dataset_key, name, description, definition, row_scope,
 * general_access, level, owner {name, is_you}, updated_at, reassign_available}
 * (reassign_available: 20261112220000); broker_report_orphans [{id, name,
 * dataset_key, owner_name, owner_state 'gone'|'deactivated', level}] (20261112210000);
 * broker_report_share_list
 * {owner {id, name, role, is_you}, ...} (owner.role NULL when the owner is not an
 * active member); broker_report_def_list [{id, name, dataset_key, level,
 * owner_name, updated_at}]; broker_report_scope {level, row_scope, service_off,
 * effective_scope}. Ids and names are invented.
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import React from 'react';
import type { ReportCaller } from '@/lib/reports/report-gate';

// pii-allow-uuid: invented fixture ids below (whole block)
const ORG = '00000000-0000-4000-8000-0000003513c0'; // pii-allow-uuid: invented fixture id
const OTHER_ORG = '00000000-0000-4000-8000-0000003513c9'; // pii-allow-uuid: invented fixture id
const DEF = '00000000-0000-4000-8000-0000003513CA'; // pii-allow-uuid: invented fixture id (upper case on purpose)
const ME = '00000000-0000-4000-8000-0000003513c3'; // pii-allow-uuid: invented fixture id

type Rpc = (name: string, args: Record<string, unknown>) => Promise<{ data: unknown; error: unknown }>;
const mockRpc = jest.fn<ReturnType<Rpc>, Parameters<Rpc>>();
const mockClientRpc = jest.fn<ReturnType<Rpc>, Parameters<Rpc>>(async () => ({ data: [], error: null }));
const mockCaller = jest.fn();
const mockPush = jest.fn();
const mockRefresh = jest.fn();

jest.mock('@/lib/reports/report-gate', () => ({
  getReportsCaller: (...a: unknown[]) => mockCaller(...a),
}));
jest.mock('@/lib/supabase/client', () => ({ createClient: () => ({ rpc: mockClientRpc }) }));
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
jest.mock('next/navigation', () => ({
  notFound: () => {
    throw new Error('NEXT_NOT_FOUND');
  },
  useRouter: () => ({ push: mockPush, replace: jest.fn(), refresh: mockRefresh }),
  usePathname: () => '/dashboard/reports/d/x',
  useSearchParams: () => new URLSearchParams(),
}));

import SharedReportPage from '@/app/dashboard/reports/d/[id]/page';
import { SaveAsReport } from '@/components/reports/SaveAsReport';
import { DeleteReportButton, UpdateReportButton } from '@/components/reports/ReportDefinitionActions';
import { canReassign } from '@/components/reports/ReassignReport';
import { resolveDefinitionFilters } from '@/lib/reports/datasets/submissions-filters';

type Level = 'owner' | 'editor' | 'viewer';

function caller(kind: 'full' | 'agent', role = kind === 'full' ? 'broker' : 'agent'): ReportCaller {
  return {
    supabase: {
      rpc: mockRpc,
      from: (table: string) => ({
        select: () => ({
          eq: () => ({
            maybeSingle: async () => ({ data: table === 'organizations' ? { name: 'Maple Realty' } : null, error: null }),
          }),
          in: async () => ({ data: [], error: null }),
        }),
      }),
    } as unknown as ReportCaller['supabase'],
    userId: ME,
    organizationId: ORG,
    role,
    kind,
  };
}

interface World {
  level: Level;
  org?: string;
  getError?: boolean;
  /** def_get reassign_available (the database's reassign test for this caller). */
  reassign?: boolean;
  definition?: unknown;
}

function given(w: World) {
  mockRpc.mockImplementation(async (name, args) => {
    if (name === 'broker_report_def_get') {
      if (w.getError) return { data: null, error: { message: 'Report not found' } };
      return {
        data: {
          id: args.p_def,
          organization_id: w.org ?? ORG,
          dataset_key: 'submissions',
          name: 'Q4 deals',
          description: null,
          definition: w.definition ?? { filters: { status: 'approved' }, sort: null },
          row_scope: 'all',
          general_access: 'restricted',
          level: w.level,
          owner: { name: 'Avery Quinn', is_you: w.level === 'owner' },
          updated_at: '2026-11-12T10:00:00.123456+00:00',
          reassign_available: w.reassign === true,
        },
        error: null,
      };
    }
    // The page never reads share_list (owner state comes from def_get.reassign_available).
    if (name === 'broker_report_scope') return { data: { level: w.level, row_scope: 'all', service_off: false, effective_scope: 'all' }, error: null };
    if (name === 'broker_report_submissions_rows_multi') return { data: [], error: null };
    return { data: null, error: { message: `unexpected rpc ${name}` } };
  });
}

async function pageElement(kind: 'full' | 'agent', w: World, search: Record<string, string> = {}, role?: string) {
  given(w);
  mockCaller.mockResolvedValue(caller(kind, role));
  return SharedReportPage({ params: Promise.resolve({ id: DEF }), searchParams: Promise.resolve(search) });
}

async function renderPage(kind: 'full' | 'agent', w: World, search: Record<string, string> = {}, role?: string) {
  return render(await pageElement(kind, w, search, role));
}

const q = {
  share: () => screen.queryByRole('button', { name: 'Share Q4 deals' }),
  update: () => screen.queryByRole('button', { name: 'Save changes' }),
  del: () => screen.queryByRole('button', { name: 'Delete' }),
  reassign: () => screen.queryByRole('button', { name: 'Reassign' }),
  takeOver: () => screen.queryByRole('button', { name: /take over/i }),
};

beforeEach(() => {
  jest.clearAllMocks();
  // clearAllMocks keeps queued once-replies: drop them so one test's reply cannot reach the next.
  mockClientRpc.mockReset();
  mockClientRpc.mockImplementation(async () => ({ data: [], error: null }));
  mockRefresh.mockReset();
  jest.spyOn(console, 'error').mockImplementation(() => {});
});

describe('who gets which action', () => {
  it('an agent viewer: no Share, no Save changes, no Delete', async () => {
    await renderPage('agent', { level: 'viewer' }, { status: 'rejected' });
    expect(screen.getByRole('heading', { name: 'Q4 deals' })).toBeInTheDocument();
    expect(q.share()).toBeNull();
    expect(q.update()).toBeNull();
    expect(q.del()).toBeNull();
  });

  it('a broker viewer: no Share either', async () => {
    await renderPage('full', { level: 'viewer' });
    expect(q.share()).toBeNull();
    expect(q.del()).toBeNull();
  });

  // BACKLOG-4254: Save changes is always there for an owner or editor; these pages carry a change (status=rejected vs the saved 'approved') so it is enabled.
  it('an agent editor: Share and Save changes, no Delete (V5, Q5)', async () => {
    await renderPage('agent', { level: 'editor' }, { status: 'rejected' });
    expect(q.share()).toBeInTheDocument();
    expect(q.update()).toBeEnabled();
    expect(q.del()).toBeNull();
  });

  it('a broker editor: Share, no Delete', async () => {
    await renderPage('full', { level: 'editor' });
    expect(q.share()).toBeInTheDocument();
    expect(q.del()).toBeNull();
  });

  it('the owner (an agent): Share, Save changes and Delete', async () => {
    await renderPage('agent', { level: 'owner' }, { status: 'rejected' });
    expect(q.share()).toBeInTheDocument();
    expect(q.update()).toBeEnabled();
    expect(q.del()).toBeInTheDocument();
  });
});

// BACKLOG-4254: "Save changes" is enabled (green) only when the page's filters or sort differ from the saved
// definition, and gray and disabled otherwise. The default definition is the 2.48 shape {filters: {status: 'approved'}, sort: null}.
describe('Save changes is enabled only after a change', () => {
  it('(a) unchanged (no filters in the URL): Save changes disabled', async () => {
    await renderPage('full', { level: 'owner' });
    expect(q.del()).toBeInTheDocument();
    expect(q.update()).toBeDisabled();
  });

  it('(b) a changed status: Save changes', async () => {
    await renderPage('full', { level: 'owner' }, { status: 'rejected' });
    expect(q.update()).toBeEnabled();
  });

  it('(b) no status filter at all (status=all) is a change too', async () => {
    await renderPage('full', { level: 'editor' }, { status: 'all' });
    expect(q.update()).toBeEnabled();
  });

  it('(c) changed, then changed back: Save changes is disabled again', async () => {
    const first = await renderPage('full', { level: 'owner' }, { status: 'rejected' });
    expect(q.update()).toBeEnabled();
    first.unmount();
    await renderPage('full', { level: 'owner' }, { status: 'approved' });
    expect(q.del()).toBeInTheDocument();
    expect(q.update()).toBeDisabled();
  });

  it('(d) a 2.48 one-string status with the same status in the URL: Save changes disabled', async () => {
    await renderPage('full', { level: 'owner' }, { status: 'approved' });
    expect(q.update()).toBeDisabled();
  });

  it('(d) list order, a one-item list, and an explicit default sort compare equal', async () => {
    const agentA = '00000000-0000-4000-8000-0000003513c5'; // pii-allow-uuid: invented fixture id
    const agentB = '00000000-0000-4000-8000-0000003513c6'; // pii-allow-uuid: invented fixture id
    await renderPage(
      'full',
      { level: 'owner', definition: { filters: { status: ['rejected', 'approved'], agent: [agentB, agentA] }, sort: { key: 'newest', direction: 'desc' } } },
      { status: 'approved,rejected', agent: `${agentA},${agentB}` }
    );
    expect(q.update()).toBeDisabled();
  });

  it('(d) right after a save: the saved definition equals the URL', async () => {
    await renderPage('full', { level: 'editor', definition: { filters: { status: 'rejected' }, sort: { key: 'oldest', direction: 'asc' } } }, {
      status: 'rejected',
      sort: 'oldest',
      page: '3',
    });
    expect(q.update()).toBeDisabled();
  });

  it('(e) a viewer who changed the filters: no Save changes', async () => {
    await renderPage('full', { level: 'viewer' }, { status: 'rejected', sort: 'oldest' });
    expect(screen.getByRole('heading', { name: 'Q4 deals' })).toBeInTheDocument();
    expect(q.update()).toBeNull();
  });

  it('(f) a sort-only change: Save changes', async () => {
    await renderPage('full', { level: 'owner' }, { status: 'approved', sort: 'oldest' });
    expect(q.update()).toBeEnabled();
  });

  const AGENT = '00000000-0000-4000-8000-0000003513c5'; // pii-allow-uuid: invented fixture id
  // Every filter set, as filtersToViewState stores it, and the URL the controls build for it.
  const FULL_DEF = {
    filters: { status: 'approved', agent: AGENT, from: '2026-01-01', to: '2026-03-31' },
    sort: { key: 'oldest', direction: 'asc' },
  };
  const FULL_URL = { status: 'approved', agent: AGENT, from: '2026-01-01', to: '2026-03-31', sort: 'oldest' };

  it('every filter and the sort untouched, opened with and without them in the URL: Save changes disabled', async () => {
    const first = await renderPage('full', { level: 'owner', definition: FULL_DEF }, FULL_URL);
    expect(q.del()).toBeInTheDocument();
    expect(q.update()).toBeDisabled();
    first.unmount();
    await renderPage('full', { level: 'owner', definition: FULL_DEF });
    expect(q.del()).toBeInTheDocument();
    expect(q.update()).toBeDisabled();
  });

  it.each([
    ['status added', { status: 'approved,rejected' }],
    ['agent cleared', { agent: '' }],
    ['from moved', { from: '2026-01-02' }],
    ['from cleared', { from: '' }],
    ['to moved', { to: '2026-03-30' }],
    ['to cleared', { to: '' }],
    ['sort changed', { sort: 'price_asc' }],
    ['sort back to the default', { sort: '' }],
  ])('only one thing changed (%s): Save changes', async (_what, patch) => {
    await renderPage('full', { level: 'editor', definition: FULL_DEF }, { ...FULL_URL, ...patch });
    expect(q.update()).toBeEnabled();
  });

  it('a report saved with no filters and status=all in the URL: Save changes disabled', async () => {
    const first = await renderPage('full', { level: 'owner', definition: { filters: {}, sort: null } }, { status: 'all' });
    expect(q.del()).toBeInTheDocument();
    expect(q.update()).toBeDisabled();
    first.unmount();
    await renderPage('full', { level: 'owner', definition: {} }, { status: 'all' });
    expect(q.del()).toBeInTheDocument();
    expect(q.update()).toBeDisabled();
  });

  it('save, then the refresh with the same URL: Save changes is disabled', async () => {
    mockClientRpc.mockResolvedValueOnce({ data: { updated_at: '2026-11-12T11:00:00+00:00' }, error: null });
    const search = { status: 'rejected', sort: 'oldest' };
    const view = await renderPage('full', { level: 'editor' }, search);
    fireEvent.click(q.update()!);
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    const saved = mockClientRpc.mock.calls.find(([n]) => n === 'broker_report_def_update')![1].p_definition;
    view.rerender(await pageElement('full', { level: 'editor', definition: saved }, search));
    expect(q.del()).toBeNull();
    expect(q.share()).toBeInTheDocument();
    expect(q.update()).toBeDisabled();
  });

  it('a refused save keeps the button and the message, also after a refresh; reverting drops the message for good', async () => {
    // broker_report_def_update on a stale p_expected_updated_at: RAISE 'Report changed', 40001.
    mockClientRpc.mockResolvedValueOnce({ data: null, error: { code: '40001', message: 'Report changed', details: null, hint: null } });
    const theirs = { filters: { status: 'needs_changes' }, sort: null };
    const view = await renderPage('full', { level: 'editor' }, { status: 'rejected' });
    fireEvent.click(q.update()!);
    expect(await screen.findByRole('alert')).toHaveTextContent('Report changed');
    expect(q.update()).toBeEnabled();
    expect(mockRefresh).not.toHaveBeenCalled();

    view.rerender(await pageElement('full', { level: 'editor', definition: theirs }, { status: 'rejected' }));
    expect(q.update()).toBeEnabled();
    expect(screen.getByRole('alert')).toHaveTextContent('Report changed');

    view.rerender(await pageElement('full', { level: 'editor', definition: theirs }, { status: 'needs_changes' }));
    expect(q.update()).toBeDisabled();
    expect(screen.queryByRole('alert')).toBeNull();

    view.rerender(await pageElement('full', { level: 'editor', definition: theirs }, { status: 'approved' }));
    expect(q.update()).toBeEnabled();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('saving still sends the read updated_at (the database refuses a stale one)', async () => {
    mockClientRpc.mockResolvedValueOnce({ data: { updated_at: '2026-11-12T11:00:00+00:00' }, error: null });
    await renderPage('full', { level: 'owner' }, { status: 'rejected' });
    fireEvent.click(q.update()!);
    await waitFor(() =>
      expect(mockClientRpc).toHaveBeenCalledWith('broker_report_def_update', {
        p_def: DEF,
        p_name: 'Q4 deals',
        p_description: null,
        p_definition: { filters: { status: 'rejected' }, sort: null },
        p_row_scope: 'all',
        p_expected_updated_at: '2026-11-12T10:00:00.123456+00:00',
      })
    );
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
  });
});

// BACKLOG-4254 follow-up: how Save changes looks in each state.
//
// router.refresh() runs inside a transition, and in Next the transition stays pending until the new
// page has rendered. A jest mock of refresh returns at once, which would end it at once, so the
// held refresh below does what Next does: the refresh call starts an update that suspends (so the
// transition stays pending and the old page stays on screen) until release() lets it finish.
function Slow({ gate }: { gate: { released: boolean; promise: Promise<void> } }) {
  if (!gate.released) throw gate.promise;
  return null;
}
function Held({ children, hold }: { children: React.ReactNode; hold: (start: (slow: React.ReactNode) => void) => void }) {
  const [slow, setSlow] = React.useState<React.ReactNode>(null);
  hold(setSlow);
  return (
    <React.Suspense fallback={null}>
      {children}
      {slow}
    </React.Suspense>
  );
}

async function renderHeld(w: World, search: Record<string, string>) {
  const gate = { released: false, promise: Promise.resolve() };
  let resolve: () => void = () => {};
  gate.promise = new Promise<void>((r) => (resolve = r));
  let start: (slow: React.ReactNode) => void = () => {};
  const wrap = (el: React.ReactElement) => (
    <Held hold={(f) => (start = f)}>{el}</Held>
  );
  mockRefresh.mockImplementationOnce(() => React.startTransition(() => start(<Slow gate={gate} />)));
  const view = render(wrap(await pageElement('full', w, search)));
  return {
    view,
    /** The refresh lands: the new props arrive and the held transition completes. */
    async land(nextW: World, nextSearch: Record<string, string>) {
      gate.released = true;
      const el = await pageElement('full', nextW, nextSearch);
      resolve();
      view.rerender(wrap(el));
    },
    async rerender(nextW: World, nextSearch: Record<string, string>) {
      view.rerender(wrap(await pageElement('full', nextW, nextSearch)));
    },
  };
}

describe('Save changes states', () => {
  const GRAY = ['!bg-gray-200', '!text-gray-500', '!border-gray-200', '!opacity-100'];
  const GREEN = 'bg-success-600';
  const rpcOk = () => mockClientRpc.mockResolvedValueOnce({ data: { updated_at: '2026-11-12T11:00:00+00:00' }, error: null });
  const sentDefinition = () => mockClientRpc.mock.calls.find(([n]) => n === 'broker_report_def_update')![1].p_definition;
  const expectGray = () => {
    expect(q.update()).toBeDisabled();
    for (const c of GRAY) expect(q.update()).toHaveClass(c);
    expect(q.update()).not.toHaveClass(GREEN);
  };
  const expectGreen = () => {
    expect(q.update()).toBeEnabled();
    expect(q.update()).toHaveClass(GREEN);
    for (const c of GRAY) expect(q.update()).not.toHaveClass(c);
  };

  it.each(['owner', 'editor'] as const)('%s, nothing changed: rendered, disabled and gray', async (level) => {
    await renderPage('full', { level });
    expectGray();
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('changed: enabled and green, not gray', async () => {
    await renderPage('full', { level: 'editor' }, { status: 'rejected' });
    expectGreen();
  });

  it('a viewer: never, changed or not', async () => {
    const first = await renderPage('full', { level: 'viewer' }, { status: 'rejected' });
    expect(q.update()).toBeNull();
    first.unmount();
    await renderPage('full', { level: 'viewer' });
    expect(q.update()).toBeNull();
  });

  it.each([[null], ['viewer' as const]])('the button itself, level %s: never, changed or not', (level) => {
    for (const changed of [true, false]) {
      const { unmount } = render(
        <UpdateReportButton defId={DEF} name="Q4 deals" description={null} rowScope="all" updatedAt="x" level={level} current={{ filters: {}, sort: null } as never} changed={changed} api={{} as never} />
      );
      expect(q.update()).toBeNull();
      unmount();
    }
  });

  it('first load: no "Saved"', async () => {
    await renderPage('full', { level: 'owner' }, { status: 'rejected' });
    expect(screen.queryByText('Saved')).toBeNull();
  });

  it('after a save: gray and disabled from the save until the new props arrive, a second click sends nothing', async () => {
    rpcOk();
    const search = { status: 'rejected' };
    const held = await renderHeld({ level: 'editor' }, search);
    expectGreen();
    fireEvent.click(q.update()!);
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    // The save resolved, the refresh has not landed: the same stale props, the button still gray.
    await waitFor(() => expectGray());
    fireEvent.click(q.update()!);
    expect(mockClientRpc.mock.calls.filter(([n]) => n === 'broker_report_def_update')).toHaveLength(1);
    expectGray();
    // The new props arrive.
    await held.land({ level: 'editor', definition: sentDefinition() }, search);
    expect(await screen.findByRole('status')).toHaveTextContent('Saved');
    expectGray();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('"Saved" has role=status and is green text', async () => {
    rpcOk();
    const search = { status: 'rejected' };
    const held = await renderHeld({ level: 'owner' }, search);
    fireEvent.click(q.update()!);
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    await held.land({ level: 'owner', definition: sentDefinition() }, search);
    const saved = await screen.findByRole('status');
    expect(saved).toHaveClass('text-sm', 'text-green-600');
  });

  it('"Saved" comes before the button, so the button does not move when it appears; the refusal stays after it', async () => {
    mockClientRpc.mockResolvedValueOnce({ data: null, error: { code: '40001', message: 'Report changed', details: null, hint: null } });
    rpcOk();
    const search = { status: 'rejected' };
    const held = await renderHeld({ level: 'owner' }, search);
    fireEvent.click(q.update()!);
    const alert = await screen.findByRole('alert');
    expect(q.update()!.compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(q.update()!);
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    await held.land({ level: 'owner', definition: sentDefinition() }, search);
    const saved = await screen.findByRole('status');
    expect(saved.compareDocumentPosition(q.update()!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('both states are h-9, the height of Share and Delete', async () => {
    const first = await renderPage('full', { level: 'owner' });
    expect(q.update()).toHaveClass('h-9');
    first.unmount();
    await renderPage('full', { level: 'owner' }, { status: 'rejected' });
    expect(q.update()).toHaveClass('h-9');
  });

  it('"Saved" stays until the next change, and does not come back when it is changed back', async () => {
    rpcOk();
    const search = { status: 'rejected' };
    const held = await renderHeld({ level: 'owner' }, search);
    fireEvent.click(q.update()!);
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    const def = sentDefinition();
    await held.land({ level: 'owner', definition: def }, search);
    expect(await screen.findByRole('status')).toHaveTextContent('Saved');
    // Same props again (a re-render, nothing changed): still there.
    await held.rerender({ level: 'owner', definition: def }, search);
    expect(screen.getByRole('status')).toHaveTextContent('Saved');
    // The next change to the filters: gone, button green.
    await held.rerender({ level: 'owner', definition: def }, { status: 'approved' });
    expect(screen.queryByRole('status')).toBeNull();
    expectGreen();
    // Changed back: gray again and "Saved" does not return.
    await held.rerender({ level: 'owner', definition: def }, search);
    expectGray();
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('a refresh that ends without new props does not leave the button stuck: enabled again, no "Saved"', async () => {
    rpcOk();
    // No hold: the mocked refresh returns at once and the page keeps its old props.
    await renderPage('full', { level: 'owner' }, { status: 'rejected' });
    fireEvent.click(q.update()!);
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    await waitFor(() => expectGreen());
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('a refused save: the message shows, never together with "Saved"; a later successful save shows "Saved" only', async () => {
    mockClientRpc.mockResolvedValueOnce({ data: null, error: { code: '40001', message: 'Report changed', details: null, hint: null } });
    rpcOk();
    const search = { status: 'rejected' };
    const held = await renderHeld({ level: 'owner' }, search);
    fireEvent.click(q.update()!);
    expect(await screen.findByRole('alert')).toHaveTextContent('Report changed');
    expect(screen.queryByRole('status')).toBeNull();
    expectGreen();
    fireEvent.click(q.update()!);
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    expect(screen.queryByRole('alert')).toBeNull();
    await held.land({ level: 'owner', definition: sentDefinition() }, search);
    expect(await screen.findByRole('status')).toHaveTextContent('Saved');
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('Reassign (founder ruling 2026-11-13: IT admin, or admin when the brokerage has no IT admin)', () => {
  it('reassign_available false: no Reassign, and never a Take over', async () => {
    await renderPage('full', { level: 'editor', reassign: false }, {}, 'it_admin');
    expect(q.reassign()).toBeNull();
    expect(screen.queryByTestId('report-reassign')).toBeNull();
    expect(q.takeOver()).toBeNull();
  });

  it.each([['it_admin'], ['admin']])('a %s VIEWER with reassign_available: Reassign, no Take over', async (role) => {
    await renderPage('full', { level: 'viewer', reassign: true }, {}, role);
    expect(screen.getByTestId('report-reassign')).toHaveTextContent('The owner of this report is no longer active.');
    expect(q.reassign()).toBeInTheDocument();
    expect(q.takeOver()).toBeNull();
    expect(q.share()).toBeNull();
  });

  it('an agent, even if the flag were set: no Reassign', async () => {
    await renderPage('agent', { level: 'editor', reassign: true });
    expect(q.reassign()).toBeNull();
  });

  it('the page never reads share_list for the owner state', async () => {
    await renderPage('full', { level: 'viewer', reassign: true }, {}, 'it_admin');
    expect(mockRpc.mock.calls.map(([n]) => n)).not.toContain('broker_report_share_list');
  });

  it('the rule itself', () => {
    expect(canReassign({ kind: 'full', reassignAvailable: true })).toBe(true);
    expect(canReassign({ kind: 'full', reassignAvailable: false })).toBe(false);
    expect(canReassign({ kind: 'agent', reassignAvailable: true })).toBe(false);
  });
});

describe('rows and filters', () => {
  it('PR-3c: the page has a Back link to the Reports index', async () => {
    await renderPage('agent', { level: 'viewer' });
    expect(screen.getByRole('link', { name: 'Back' })).toHaveAttribute('href', '/dashboard/reports');
  });

  it('PR-3c (founder ruling A): no personal saved-views panel on a shared report', async () => {
    await renderPage('full', { level: 'owner' });
    expect(document.querySelector('[data-slot="saved-views"]')).toBeNull();
    expect(screen.queryByRole('button', { name: /^Views/ })).toBeNull();
    expect(mockClientRpc.mock.calls.map(([n]) => n)).not.toContain('broker_report_list_views');
  });

  // The default definition is the 2.48 shape: {filters: {status: 'approved'}} (one string).
  // Mutation (run): the reader takes lists only -> red.
  it('U6 every request reads the definition, then rows with p_def = this report and its saved filters', async () => {
    await renderPage('full', { level: 'viewer' });
    const names = mockRpc.mock.calls.map(([n]) => n);
    expect(names[0]).toBe('broker_report_def_get');
    const rows = mockRpc.mock.calls.filter(([n]) => n === 'broker_report_submissions_rows_multi').map(([, a]) => a);
    expect(rows.length).toBeGreaterThan(0);
    for (const a of rows) expect(a).toMatchObject({ p_org: ORG, p_def: DEF, p_statuses: ['approved'] });
    expect(mockRpc.mock.calls.find(([n]) => n === 'broker_report_scope')![1]).toEqual({ p_org: ORG, p_def: DEF });
  });

  it('filters the person changed on the page (status in the URL) win over the saved ones', async () => {
    await renderPage('full', { level: 'viewer' }, { status: 'all' });
    const rows = mockRpc.mock.calls.filter(([n]) => n === 'broker_report_submissions_rows_multi').map(([, a]) => a);
    expect(rows.length).toBeGreaterThan(0);
    for (const a of rows) expect(a.p_statuses).toBeNull();
  });

  it('a definition saved with lists sends the lists', async () => {
    const agentA = '00000000-0000-4000-8000-0000003513c5'; // pii-allow-uuid: invented fixture id
    await renderPage('full', { level: 'viewer', definition: { filters: { status: ['approved', 'rejected'], agent: agentA }, sort: null } });
    const rows = mockRpc.mock.calls.filter(([n]) => n === 'broker_report_submissions_rows_multi').map(([, a]) => a);
    expect(rows.length).toBeGreaterThan(0);
    expect(rows[0]).toMatchObject({ p_statuses: ['approved', 'rejected'], p_agents: [agentA] });
  });

  it('a page link alone keeps the saved filters', () => {
    expect(resolveDefinitionFilters({ page: '2' }, { filters: { status: 'approved' }, sort: { key: 'oldest' } })).toMatchObject({
      statuses: ['approved'],
      sort: 'oldest',
      page: 2,
    });
  });

});

describe('refusals are notFound', () => {
  it('the database refuses the definition', async () => {
    await expect(renderPage('full', { level: 'viewer', getError: true })).rejects.toThrow('NEXT_NOT_FOUND');
  });

  it('a definition from another organization', async () => {
    await expect(renderPage('full', { level: 'owner', org: OTHER_ORG })).rejects.toThrow('NEXT_NOT_FOUND');
  });

  it('the report gate refuses', async () => {
    given({ level: 'owner' });
    mockCaller.mockResolvedValue(null);
    await expect(SharedReportPage({ params: Promise.resolve({ id: DEF }), searchParams: Promise.resolve({}) })).rejects.toThrow(
      'NEXT_NOT_FOUND'
    );
    expect(mockRpc).not.toHaveBeenCalled();
  });
});

describe('Save as report and Delete', () => {
  it('saves the current filters as a new report and opens it (agents too)', async () => {
    mockClientRpc.mockResolvedValueOnce({ data: DEF, error: null });
    render(<SaveAsReport orgId={ORG} current={{ filters: { status: 'approved' }, sort: null }} />);
    fireEvent.click(screen.getByRole('button', { name: 'Save as report' }));
    // PR-3g C10: the dialog says the new report is private, and def_create gets no general-access argument.
    expect(await screen.findByRole('dialog', { name: 'Save as report' })).toHaveTextContent('Only you can see it until you share it.');
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: '  Q4 deals ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith(`/dashboard/reports/d/${encodeURIComponent(DEF)}`));
    expect(mockClientRpc).toHaveBeenCalledWith('broker_report_def_create', {
      p_org: ORG,
      p_dataset: 'submissions',
      p_name: 'Q4 deals',
      p_description: null,
      p_definition: { filters: { status: 'approved' }, sort: null },
      p_row_scope: 'all',
    });
    const createArgs = mockClientRpc.mock.calls.find(([n]) => n === 'broker_report_def_create')![1];
    expect(Object.keys(createArgs).filter((k) => /general|access/i.test(k))).toEqual([]);
  });

  it('Delete asks first, then calls broker_report_def_delete and goes to the index', async () => {
    mockClientRpc.mockResolvedValueOnce({ data: { success: true }, error: null });
    render(<DeleteReportButton defId={DEF} name="Q4 deals" level="owner" />);
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    const confirm = await screen.findByRole('alertdialog');
    expect(mockClientRpc).not.toHaveBeenCalled();
    fireEvent.click(within(confirm).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(mockClientRpc).toHaveBeenCalledWith('broker_report_def_delete', { p_def: DEF }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/dashboard/reports'));
  });

  it.each([['editor' as const], ['viewer' as const]])('Delete is not offered to an %s', (level) => {
    render(<DeleteReportButton defId={DEF} name="Q4 deals" level={level} />);
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
  });
});
