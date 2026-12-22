// @vitest-environment jsdom

/**
 * BACKLOG-4292 PR-6: "is the viewer a listed owner" read, used for WORDING only, on five sites
 * (list status line + subtitle, detail header, item panel, sidebar pill title).
 * The RPC returns a bare boolean: true / false are literals. The anon refusal is
 * derivedViewerIsOwnerAnonRefused (DERIVED, no capture).
 * Rows: open decisions from the captured fixtures with derived fields marked in listFixtures.ts.
 */
import React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fail, ok, resetRpc, rpcState, stubClient, type RpcHandler } from './rpcStub';
import { FX, derivedViewerIsOwnerAnonRefused, id } from './fixtures';
import { fx } from './typed';
import { OWNER_ID, listOf, ownerCommentedLast, raceOwnerCommentAgentLast, waitingCaptured } from './listFixtures';
import type { PmDecision } from '@/lib/pm-types';

const auth = vi.hoisted(() => ({ user: { id: 'viewer-not-on-the-row' } as null | { id: string } }));
const route = vi.hoisted(() => ({ id: '' }));

vi.mock('@/components/providers/AuthProvider', () => ({ useAuth: () => ({ user: auth.user, signOut: vi.fn() }) }));
vi.mock('@/components/providers/PermissionsProvider', () => ({
  usePermissions: () => ({ hasPermission: () => true, roleName: 'Admin', loading: false }),
}));
vi.mock('@/lib/supabase/client', () => ({ createClient: () => stubClient() }));
vi.mock('next/navigation', () => ({
  useParams: () => ({ id: route.id }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/dashboard/pm/backlog',
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import { DecisionsList } from '@/app/dashboard/pm/decisions/DecisionsList';
import DecisionDetailPage from '@/app/dashboard/pm/decisions/[id]/page';
import { DecisionsPanel } from '@/app/dashboard/pm/components/DecisionsPanel';
import { Sidebar } from '@/components/layout/Sidebar';
import { resetDecisionSessionState } from '@/app/dashboard/pm/decisions/components/useDecisionActions';
import { getViewerIsDecisionOwner } from '@/lib/pm-queries';
import { resetViewerOwnerCache, useViewerIsDecisionOwner } from '@/lib/pm-decisions/use-viewer-is-decision-owner';

type Read = 'true' | 'false' | 'unknown' | 'error' | 'string' | 'refused';
const READ: Record<Read, RpcHandler> = {
  true: ok(true),
  false: ok(false),
  unknown: ok(null),
  error: fail({ code: 'XX000', message: 'boom', details: null, hint: null }),
  string: ok('true'),
  refused: fail(derivedViewerIsOwnerAnonRefused),
};

/** An open decision nobody on the row identifies the viewer against: created by an agent, agent wrote last. */
const agentOpen = (d: PmDecision): PmDecision =>
  ({ ...d, status: 'open', last_activity_by: 'agent', last_activity_kind: 'created', created_by_kind: 'agent', last_comments: [] }) as PmDecision;
const listRow = agentOpen(ownerCommentedLast);
const detailOpen = { ...fx.detailLoaded, decision: agentOpen(fx.detailLoaded.decision) };
const panelOpen = { open: 2, decisions: fx.itemA.decisions.map(agentOpen) };

beforeEach(() => {
  resetDecisionSessionState();
  resetViewerOwnerCache();
  auth.user = { id: 'viewer-not-on-the-row' };
});
afterEach(() => cleanup());

const SITES = ['list status line', 'list subtitle', 'detail header', 'item panel', 'sidebar pill title'] as const;
type Site = (typeof SITES)[number];

/** Renders one site with the read answering `read` and returns the wording text it shows. */
async function wording(site: Site, read: Read): Promise<string> {
  const base = {
    pm_decision_viewer_is_owner: READ[read],
    pm_list_assignable_users: ok([]),
    pm_decisions_waiting_count: ok(waitingCaptured),
    pm_list_decisions: ok(listOf(listRow)),
    pm_get_decision_detail: ok(detailOpen),
    pm_list_item_decisions: ok(panelOpen),
  };
  resetViewerOwnerCache();
  resetRpc(base);
  const settle = async () => {
    await waitFor(() => expect(rpcState.calls.some((c) => c.fn === 'pm_decision_viewer_is_owner')).toBe(true));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
  };
  if (site === 'list status line' || site === 'list subtitle') {
    render(<DecisionsList initialView="cards" />);
    const card = await screen.findByTestId('decision-card');
    await settle();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    if (site === 'list status line') return within(card).queryByText(/^Waiting on /)?.textContent ?? '';
    return (screen.getByText(/decisions ·/) as HTMLElement).textContent ?? '';
  }
  if (site === 'detail header') {
    route.id = id(17);
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first', { selector: 'h1' });
    await settle();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    return screen.queryAllByText(/^Waiting on /).map((e) => e.textContent).join(' | ');
  }
  if (site === 'item panel') {
    render(<DecisionsPanel itemId={id(2)} />);
    await screen.findAllByTestId('item-decision-row');
    await settle();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    const head = screen.getByText(/Decisions \(2\)/).textContent ?? '';
    const rows = screen.getAllByTestId('item-decision-row').map((r) => within(r).queryByText(/^Waiting on /)?.textContent ?? '');
    return `${head} || ${rows.join(' | ')}`;
  }
  render(<Sidebar collapsed={false} onToggle={() => {}} />);
  const pill = await screen.findByTestId('decisions-waiting-count');
  await settle();
  await act(async () => {
    await new Promise((r) => setTimeout(r, 20));
  });
  return pill.getAttribute('title') ?? '';
}

describe('the five sites word an open decision from the viewer read (BACKLOG-4292 PR-6)', () => {
  const EXPECT: Record<Site, Record<'true' | 'false' | 'neutral', RegExp>> = {
    'list status line': { true: /^Waiting on you$/, false: /^Waiting on the owner$/, neutral: /^$/ },
    'list subtitle': { true: /1 waiting on you$/, false: /1 waiting on the owner$/, neutral: /1 open$/ },
    'detail header': { true: /^Waiting on you \| Waiting on you$/, false: /^Waiting on the owner \| Waiting on the owner$/, neutral: /^$/ },
    'item panel': {
      true: /2 waiting on you \|\| Waiting on you \| Waiting on you$/,
      false: /2 waiting on the owner \|\| Waiting on the owner \| Waiting on the owner$/,
      neutral: /2 open \|\|\s+\|\s*$/,
    },
    'sidebar pill title': { true: /^Decisions waiting on you$/, false: /^Decisions waiting on the owner$/, neutral: /^Open decisions$/ },
  };

  for (const site of SITES) {
    it.each([
      ['true', 'true'],
      ['false', 'false'],
      ['unknown', 'neutral'],
      ['error', 'neutral'],
      ['string', 'neutral'],
      ['refused', 'neutral'],
    ] as const)(`${site}: read %s -> %s wording`, async (read, want) => {
      expect(await wording(site, read)).toMatch(EXPECT[site][want]);
    });
  }

  it('the same inputs to all five: a false read never produces "waiting on you" anywhere; an unknown read never does either', async () => {
    for (const read of ['false', 'unknown', 'error'] as const) {
      for (const site of SITES) {
        const t = await wording(site, read);
        expect(t, `${site} / ${read}`).not.toMatch(/waiting on you/i);
        cleanup();
      }
    }
  });
});

describe('row proof still counts where it says more', () => {
  async function line(row: PmDecision, viewer: string, read: Read) {
    auth.user = { id: viewer };
    resetRpc({ pm_decision_viewer_is_owner: READ[read], pm_list_assignable_users: ok([]), pm_list_decisions: ok(listOf(row)) });
    render(<DecisionsList initialView="cards" />);
    const card = await screen.findByTestId('decision-card');
    await waitFor(() => expect(rpcState.calls.some((c) => c.fn === 'pm_decision_viewer_is_owner')).toBe(true));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    const el = within(card).getByText(/^Waiting on /);
    return { text: el.textContent ?? '', cls: el.className };
  }

  it('the row shows this viewer on an owner action: unknown keeps today\'s "Waiting on you"; false says the owner; true says you', async () => {
    expect((await line(raceOwnerCommentAgentLast, OWNER_ID, 'unknown')).text).toBe('Waiting on you');
    cleanup();
    expect((await line(raceOwnerCommentAgentLast, OWNER_ID, 'false')).text).toBe('Waiting on the owner');
    cleanup();
    expect((await line(raceOwnerCommentAgentLast, OWNER_ID, 'true')).text).toBe('Waiting on you');
  });

  it('an internal creator waited on for a reply reads "Waiting on your reply" in grey, whatever the read says', async () => {
    const d27 = FX.list_default.decisions.find((d: { decision_number: number }) => d.decision_number === 27) as unknown as PmDecision;
    const row = { ...d27, last_activity_by: 'owner' } as PmDecision;
    for (const read of ['true', 'false', 'unknown'] as const) {
      const r = await line(row, 'id' in d27 ? (d27.caller_id as string) : '', read);
      expect(r.text).toBe('Waiting on your reply');
      expect(r.cls).toContain('text-gray-700');
      expect(r.cls).not.toContain('text-amber-700');
      cleanup();
    }
  });

  it('"Waiting on you" is amber, "Waiting on the owner" is grey', async () => {
    expect((await line(listRow, 'viewer-not-on-the-row', 'true')).cls).toContain('text-amber-700');
    cleanup();
    expect((await line(listRow, 'viewer-not-on-the-row', 'false')).cls).toContain('text-gray-700');
  });
});

describe('the read is wording only: a non-owner still gets the options and the refusal sentence', () => {
  it('read false: options present and enabled; answering gets the database refusal with the plain sentence', async () => {
    route.id = id(17);
    resetRpc({
      pm_decision_viewer_is_owner: READ.false,
      pm_get_decision_detail: ok(fx.detailLoaded),
      pm_answer_decision: fail(FX.err_not_owner),
      pm_list_assignable_users: ok([]),
    });
    render(<DecisionDetailPage />);
    await screen.findByText('fx4292r page first', { selector: 'h1' });
    await waitFor(() => expect(rpcState.calls.some((c) => c.fn === 'pm_decision_viewer_is_owner')).toBe(true));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    const radio = screen.getByRole('radio', { name: /^A\s*First/ }) as HTMLButtonElement;
    expect(radio.disabled).toBe(false);
    fireEvent.click(radio);
    const confirm = screen.getByRole('button', { name: /confirm answer/i }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);
    expect((await screen.findByRole('alert')).textContent).toContain('Only the owner can answer this decision.');
    expect(rpcState.calls.some((c) => c.fn === 'pm_answer_decision')).toBe(true);
  });
});

describe('the wrapper and the hook', () => {
  it('calls pm_decision_viewer_is_owner on the session client with no parameters; strict boolean only', async () => {
    resetRpc({ pm_decision_viewer_is_owner: ok(true) });
    expect(await getViewerIsDecisionOwner()).toBe(true);
    expect(rpcState.calls).toEqual([{ fn: 'pm_decision_viewer_is_owner', params: undefined }]);
    resetRpc({ pm_decision_viewer_is_owner: ok(false) });
    expect(await getViewerIsDecisionOwner()).toBe(false);
    for (const bad of [null, 'true', 1, 0, {}, []]) {
      resetRpc({ pm_decision_viewer_is_owner: ok(bad) });
      expect(await getViewerIsDecisionOwner(), String(bad)).toBeNull();
    }
  });

  it('an error or the anon refusal rejects the wrapper', async () => {
    resetRpc({ pm_decision_viewer_is_owner: READ.refused });
    await expect(getViewerIsDecisionOwner()).rejects.toMatchObject({ code: '42501' });
  });

  it('reads once per mount and again on focus; never polls', async () => {
    resetRpc({ pm_decision_viewer_is_owner: ok(true) });
    function Probe() {
      const v = useViewerIsDecisionOwner();
      return <span data-testid="v">{String(v)}</span>;
    }
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      render(<Probe />);
      await waitFor(() => expect(screen.getByTestId('v').textContent).toBe('true'));
      const n = () => rpcState.calls.filter((c) => c.fn === 'pm_decision_viewer_is_owner').length;
      expect(n()).toBe(1);
      await act(async () => {
        vi.advanceTimersByTime(10 * 60 * 1000);
      });
      expect(n()).toBe(1);
      await act(async () => {
        window.dispatchEvent(new Event('focus'));
      });
      await waitFor(() => expect(n()).toBe(2));
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('unknown read: no waiting phrase unless the row proves "you"', () => {
  it('a card for a viewer the row does not identify shows only the activity half', async () => {
    resetRpc({ pm_decision_viewer_is_owner: READ.unknown, pm_list_assignable_users: ok([]), pm_list_decisions: ok(listOf(listRow)) });
    render(<DecisionsList initialView="cards" />);
    const card = await screen.findByTestId('decision-card');
    await waitFor(() => expect(rpcState.calls.some((c) => c.fn === 'pm_decision_viewer_is_owner')).toBe(true));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(within(card).queryByText(/^Waiting on /)).toBeNull();
    expect(card.textContent).not.toMatch(/Waiting on/);
  });
});

describe('a non-owner keeps the options on the list card (the read is wording only)', () => {
  it('read false: the expanded card\'s options and Confirm stay enabled, and an answer shows the refusal sentence', async () => {
    resetRpc({
      pm_decision_viewer_is_owner: READ.false,
      pm_list_assignable_users: ok([]),
      pm_list_decisions: ok(listOf(listRow)),
      pm_answer_decision: fail(FX.err_not_owner),
    });
    render(<DecisionsList initialView="cards" />);
    const card = await screen.findByTestId('decision-card');
    await waitFor(() => expect(rpcState.calls.some((c) => c.fn === 'pm_decision_viewer_is_owner')).toBe(true));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    fireEvent.click(within(card).getByTestId('card-chevron'));
    const radios = within(card).getAllByRole('radio') as HTMLButtonElement[];
    expect(radios.length).toBeGreaterThan(0);
    for (const r of radios) expect(r.disabled).toBe(false);
    fireEvent.click(radios[0]);
    const confirm = within(card).getByRole('button', { name: /confirm answer/i }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);
    expect((await within(card).findByRole('alert')).textContent).toContain('Only the owner can answer this decision.');
    expect(rpcState.calls.some((c) => c.fn === 'pm_answer_decision')).toBe(true);
  });
});

describe('the last value is remembered per signed-in user', () => {
  function Probe() {
    const v = useViewerIsDecisionOwner();
    return <span data-testid="v">{String(v)}</span>;
  }
  const reads = () => rpcState.calls.filter((c) => c.fn === 'pm_decision_viewer_is_owner').length;

  it('a second mount for the same user starts from the cached value (no empty first paint), then re-reads', async () => {
    resetRpc({ pm_decision_viewer_is_owner: ok(true) });
    render(<Probe />);
    await waitFor(() => expect(screen.getByTestId('v').textContent).toBe('true'));
    cleanup();
    resetRpc({ pm_decision_viewer_is_owner: () => ({ data: null, error: null }) });
    const seen: string[] = [];
    function Recorder() {
      const v = useViewerIsDecisionOwner();
      seen.push(String(v));
      return null;
    }
    render(<Recorder />);
    expect(seen[0]).toBe('true'); // the very first render, before any effect or read
    await waitFor(() => expect(reads()).toBe(1));
  });

  it('a different user does not inherit it; the cache is cleared when the user id changes', async () => {
    resetRpc({ pm_decision_viewer_is_owner: ok(true) });
    render(<Probe />);
    await waitFor(() => expect(screen.getByTestId('v').textContent).toBe('true'));
    cleanup();
    auth.user = { id: 'another-user' };
    resetRpc({ pm_decision_viewer_is_owner: () => new Promise(() => {}) as never });
    const { container } = render(<Probe />);
    expect(container.textContent).toBe('null');
  });

  it('signed out: nothing is remembered or shown', async () => {
    resetRpc({ pm_decision_viewer_is_owner: ok(true) });
    render(<Probe />);
    await waitFor(() => expect(screen.getByTestId('v').textContent).toBe('true'));
    cleanup();
    auth.user = null;
    resetRpc({ pm_decision_viewer_is_owner: () => new Promise(() => {}) as never });
    const { container } = render(<Probe />);
    expect(container.textContent).toBe('null');
    cleanup();
    auth.user = { id: 'viewer-not-on-the-row' };
    render(<Probe />);
    expect(screen.getByTestId('v').textContent).toBe('null');
  });

  it('an error clears the remembered value', async () => {
    resetRpc({ pm_decision_viewer_is_owner: ok(true) });
    render(<Probe />);
    await waitFor(() => expect(screen.getByTestId('v').textContent).toBe('true'));
    act(() => {
      resetRpc({ pm_decision_viewer_is_owner: READ.error });
      window.dispatchEvent(new Event('focus'));
    });
    await waitFor(() => expect(screen.getByTestId('v').textContent).toBe('null'));
    cleanup();
    render(<Probe />);
    expect(screen.getByTestId('v').textContent).toBe('null');
  });
});
