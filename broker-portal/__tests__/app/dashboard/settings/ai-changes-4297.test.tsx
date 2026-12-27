/**
 * BACKLOG-4297: the second switch of the AI app connections card, whether AI apps can make changes.
 *
 *   - shown under the connections switch only when it could be read; without it the card is exactly the one before
 *   - a brokerage that turned changes off and then lost the plan still has the card, turns them on, and cannot turn them off again
 *   - it calls its own action, never the one of the connections switch (that one would cut off everybody)
 *   - one plain question before turning it off, none before turning it on; no optimistic flip; the others wait
 *   - the getter's exact answer, the write and its read-back (lib/aiApps/changesSwitch.ts)
 *
 * ANSWER is the answer shape of get_org_ai_changes in the plan (pm_comments 5c0777d3, section 3 c: exactly ok, changes_enabled,
 * plan_allows, updated_by, updated_at), with the value types get_org_ai_connections has (migration 20270105100000).
 */

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';

let mockImpersonating = false;
jest.mock('@/components/providers/ImpersonationProvider', () => ({ useImpersonation: () => ({ isImpersonating: mockImpersonating }) }));
jest.mock('@/lib/actions/scim', () => ({
  getConsentStatus: async () => ({ organizationId: 'org-1', tenantId: null, consentGranted: false, consentGrantedAt: null }),
  getRetentionPolicy: async () => ({ retentionYears: 7 }),
  getJitStatus: async () => ({ enabled: false }),
  updateRetentionPolicy: async () => ({ success: true }),
  updateJitStatus: async () => ({ success: true }),
}));
const mockMaster = jest.fn();
const mockChanges = jest.fn();
const mockEnd = jest.fn();
jest.mock('@/lib/actions/aiConnections', () => ({
  setAiConnectionsEnabled: (...a: unknown[]) => mockMaster(...a),
  setAiChangesEnabled: (...a: unknown[]) => mockChanges(...a),
  disconnectOrgAiApps: () => mockEnd(),
}));
jest.mock('@/lib/actions/aiTeamTools', () => ({ setAiTeamToolsEnabled: jest.fn() }));

import OrgSettingsClient from '@/app/dashboard/settings/OrgSettingsClient';
import { AiConnectionsCard } from '@/components/settings/AiConnectionsCard';
import { DOUBLE_PRESS_MS } from '@/components/settings/AiDisconnectPart';
import { parseChangesAnswer, readAiChangesState, writeAiChanges, type AiChangesState } from '@/lib/aiApps/changesSwitch';
import { SAVED_UNCONFIRMED } from '@/lib/aiApps/teamToolsSwitch';
import type { OrgSettingsFeatureView } from '@/lib/org-settings-access';

const FEATURES: OrgSettingsFeatureView = {
  retention: { policy: 'hidden', unlockLabel: null },
  scim: { policy: 'hidden', unlockLabel: null },
  jit: { policy: 'hidden', unlockLabel: null },
};
const NEVER = { changedBy: null, changedAt: null };
const MASTER_ON: AiChangesState = { enabled: true, planAllows: true, changedBy: 'Casey Can', changedAt: '2026-12-20T14:55:16.976703+00:00' };
const MASTER_OFF: AiChangesState = { ...MASTER_ON, enabled: false };
const ON: AiChangesState = { enabled: true, planAllows: true, ...NEVER };
const OFF: AiChangesState = { enabled: false, planAllows: true, changedBy: 'Morgan Moved', changedAt: '2026-12-21T09:00:00Z' };
const TITLE = 'Let AI apps make changes';
const LINE = 'When this is off, AI apps cannot change todos or add checklists. Reading stays as it is. Nobody is disconnected.';
const NOT_IN_PLAN = 'Your plan does not include turning this off.';

const master = () => screen.getByTestId('ai-connections-switch');
const row = () => screen.queryByTestId('ai-changes-row');
const theSwitch = () => screen.getByTestId('ai-changes-switch');
const question = () => screen.queryByRole('alertdialog');
const confirmButton = () => within(question()!).getByRole('button', { name: 'Turn off changes' });
const disconnectButton = () => within(screen.getByTestId('ai-disconnect-part')).getByRole('button', { hidden: true });
const show = (changes: AiChangesState | null, initial: AiChangesState | null = MASTER_ON) => render(<AiConnectionsCard initial={initial} changes={changes} />);
/** A call the test settles itself. */
function pending(mock: jest.Mock) {
  const settle = { resolve: (_v: unknown) => {} };
  mock.mockImplementation(() => new Promise((resolve) => { settle.resolve = resolve; }));
  return settle;
}

beforeEach(() => {
  mockImpersonating = false;
  for (const m of [mockMaster, mockChanges, mockEnd]) m.mockReset();
});

describe('where it is shown', () => {
  it('on organization settings, in the same card, under the connections switch, with its line and who changed it last', async () => {
    render(<OrgSettingsClient features={FEATURES} aiConnections={MASTER_ON} aiChanges={OFF} />);
    expect(await screen.findByRole('heading', { name: TITLE })).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: TITLE })).toBe(theSwitch());
    expect(theSwitch()).toHaveAttribute('aria-checked', 'false');
    expect(within(row()!).getByText(LINE)).toBeInTheDocument();
    expect(within(row()!).getByTestId('ai-changes-last-change').textContent).toBe('Last changed by Morgan Moved on Dec 21, 2026.');
    expect(master().compareDocumentPosition(theSwitch()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(theSwitch().compareDocumentPosition(disconnectButton()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('looks like the connections switch: the same classes on the row, the title, the switch and the line', () => {
    show(ON);
    const classes = (id: string) => {
      const r = screen.getByTestId(`${id}-header-row`);
      return [r, r.firstElementChild!, screen.getByTestId(`${id}-switch`), r.nextElementSibling!].map((e) => e.className);
    };
    expect(classes('ai-changes')).toEqual(classes('ai-connections'));
  });

  it.each([
    ['connections on', MASTER_ON],
    ['connections off', MASTER_OFF],
    ['connections on, never changed', { ...ON }],
    ['connections on, outside the plan', { ...MASTER_ON, planAllows: false }],
    ['connections not read', null],
  ])('it could not be read, %s: exactly the page without it', (_w, initial) => {
    const { container, unmount } = render(<AiConnectionsCard initial={initial} />);
    const before = container.innerHTML.replace(/radix-[^"]*/g, '');
    unmount();
    const now = show(null, initial).container.innerHTML.replace(/radix-[^"]*/g, '');
    expect(now).toBe(before);
    expect(row()).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('the connections switch could not be read: no second switch either, only the disconnect card', () => {
    show(OFF, null);
    expect(row()).toBeNull();
    expect(disconnectButton()).toBeInTheDocument();
  });

  it('a support session: nothing', () => {
    mockImpersonating = true;
    expect(show(OFF).container).toBeEmptyDOMElement();
  });

  it('can be changed while connections are off', async () => {
    mockChanges.mockResolvedValue({ ok: true, state: OFF });
    show(ON, MASTER_OFF);
    expect(theSwitch()).toBeEnabled();
    await userEvent.click(theSwitch());
    await userEvent.click(confirmButton());
    await waitFor(() => expect(theSwitch()).toHaveAttribute('aria-checked', 'false'));
    expect(master()).toHaveAttribute('aria-checked', 'false');
  });
});

describe('the note while connections are off', () => {
  const NOTE = 'AI app connections are off, so AI apps cannot make changes right now.';

  it.each([
    ['on', 'on', MASTER_ON, ON, false],
    ['on', 'off', MASTER_ON, OFF, false],
    ['off', 'on', MASTER_OFF, ON, true],
    ['off', 'off', MASTER_OFF, OFF, true],
  ])('connections %s, changes %s: the note follows the connections only, and the switch can be used', (_c, _s, connections, changes, shown) => {
    show(changes, connections);
    const note = within(row()!).queryByText(NOTE);
    expect(note !== null).toBe(shown);
    expect(theSwitch()).toBeEnabled();
    expect(theSwitch()).toHaveAttribute('aria-checked', String(changes.enabled));
  });

  it('comes and goes with the connections switch on the page', async () => {
    mockMaster.mockResolvedValueOnce({ ok: true, state: MASTER_OFF }).mockResolvedValueOnce({ ok: true, state: MASTER_ON });
    show(ON);
    await userEvent.click(master());
    await userEvent.click(within(question()!).getByRole('button', { name: 'Turn off AI connections' }));
    expect(await screen.findByText(NOTE)).toBeInTheDocument();
    expect(theSwitch()).toBeEnabled();
    await userEvent.click(master());
    await waitFor(() => expect(screen.queryByText(NOTE)).toBeNull());
  });
});

describe('the plan', () => {
  const NO_PLAN = { planAllows: false };

  it('changes off, plan gone, connections on: the switch is there, turns on, stays, and cannot be turned off again', async () => {
    mockChanges.mockResolvedValue({ ok: true, state: { ...ON, ...NO_PLAN } });
    show({ ...OFF, ...NO_PLAN }, { ...MASTER_ON, ...NO_PLAN });
    expect(theSwitch()).toBeEnabled();
    // the connections switch beside it: on, and it cannot be turned off without the plan
    expect(master()).toHaveAttribute('aria-checked', 'true');
    expect(master()).toBeDisabled();
    await userEvent.click(theSwitch());
    expect(mockChanges.mock.calls).toEqual([[true]]);
    await waitFor(() => expect(theSwitch()).toHaveAttribute('aria-checked', 'true'));
    expect(theSwitch()).toBeDisabled();
    await userEvent.click(theSwitch());
    expect(question()).toBeNull();
    expect(mockChanges).toHaveBeenCalledTimes(1);
  });

  it('plan gone and both on: no switch card, only the disconnect card', () => {
    show({ ...ON, ...NO_PLAN }, { ...MASTER_ON, ...NO_PLAN });
    expect(screen.queryByTestId('ai-connections-switch')).toBeNull();
    expect(row()).toBeNull();
    expect(disconnectButton()).toBeInTheDocument();
  });

  it('plan gone, connections off, changes on: the connections switch only (a second one could do nothing)', () => {
    show({ ...ON, ...NO_PLAN }, { ...MASTER_OFF, ...NO_PLAN });
    expect(master()).toBeEnabled();
    expect(row()).toBeNull();
  });

  it('refused by the plan on a page loaded before: says so in its own words, and shows the state read after it', async () => {
    mockChanges.mockResolvedValue({ ok: false, error: 'not_in_plan', state: { ...ON, ...NO_PLAN } });
    show(ON);
    await userEvent.click(theSwitch());
    await userEvent.click(confirmButton());
    expect((await within(row()!).findByRole('alert')).textContent).toBe(NOT_IN_PLAN);
    expect(theSwitch()).toHaveAttribute('aria-checked', 'true');
    expect(theSwitch()).toBeDisabled();
  });
});

describe('a change', () => {
  it('asks before turning off, with the normal buttons; then calls its own action once and never the other', async () => {
    mockChanges.mockResolvedValue({ ok: true, state: OFF });
    show(ON);
    await userEvent.click(theSwitch());
    expect(within(question()!).getByText('Stop AI apps from making changes?')).toBeInTheDocument();
    expect(within(question()!).getByText(LINE)).toBeInTheDocument();
    expect(confirmButton()).toHaveClass('bg-primary', 'text-primary-foreground');
    expect(within(question()!).getByRole('button', { name: 'Cancel' })).toHaveClass('border');
    expect(within(question()!).getByRole('button', { name: 'Cancel' })).not.toHaveClass('bg-primary');
    expect(mockChanges).not.toHaveBeenCalled();
    await userEvent.click(confirmButton());
    expect(mockChanges.mock.calls).toEqual([[false]]);
    await waitFor(() => expect(theSwitch()).toHaveAttribute('aria-checked', 'false'));
    expect(mockMaster).not.toHaveBeenCalled();
    expect(master()).toHaveAttribute('aria-checked', 'true');
  });

  it('Cancel: nothing is sent', async () => {
    show(ON);
    await userEvent.click(theSwitch());
    await userEvent.click(within(question()!).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(question()).toBeNull());
    expect(mockChanges).not.toHaveBeenCalled();
    expect(theSwitch()).toHaveAttribute('aria-checked', 'true');
  });

  it('turning on does not ask', async () => {
    mockChanges.mockResolvedValue({ ok: true, state: ON });
    show(OFF);
    await userEvent.click(theSwitch());
    expect(question()).toBeNull();
    expect(mockChanges.mock.calls).toEqual([[true]]);
    expect(mockMaster).not.toHaveBeenCalled();
  });

  it('the connections switch still calls its own action, not this one', async () => {
    mockMaster.mockResolvedValue({ ok: true, state: MASTER_ON });
    show(OFF, MASTER_OFF);
    await userEvent.click(master());
    expect(mockMaster.mock.calls).toEqual([[true]]);
    expect(mockChanges).not.toHaveBeenCalled();
  });

  it('no early flip: the old value, busy, "Saving…", the other switch and the disconnect button wait; then the database\'s state', async () => {
    const change = pending(mockChanges);
    show(OFF);
    await userEvent.click(theSwitch());
    expect(theSwitch()).toHaveAttribute('aria-checked', 'false');
    expect(theSwitch()).toHaveAttribute('aria-busy', 'true');
    expect(theSwitch()).toBeDisabled();
    expect(screen.getByTestId('ai-changes-saving').textContent).toBe('Saving…');
    expect(screen.getByTestId('ai-connections-saving')).toBeEmptyDOMElement();
    expect(master()).toBeDisabled();
    expect(disconnectButton()).toBeDisabled();
    // someone else turned it off meanwhile: the read-back counts, not the click
    await act(async () => change.resolve({ ok: true, state: OFF }));
    expect(theSwitch()).toHaveAttribute('aria-checked', 'false');
    for (const el of [theSwitch(), master(), disconnectButton()]) expect(el).toBeEnabled();
  });

  it('waits while the connections switch is saved', async () => {
    const change = pending(mockMaster);
    show(OFF, MASTER_OFF);
    await userEvent.click(master());
    expect(theSwitch()).toBeDisabled();
    await act(async () => change.resolve({ ok: true, state: MASTER_ON }));
    expect(theSwitch()).toBeEnabled();
  });

  it('waits while everybody\'s AI apps are disconnected', async () => {
    const end = pending(mockEnd);
    const now = jest.spyOn(Date, 'now');
    show(OFF);
    now.mockReturnValue(1_000_000);
    await userEvent.click(disconnectButton());
    now.mockReturnValue(1_000_000 + DOUBLE_PRESS_MS);
    await userEvent.click(within(question()!).getByRole('button', { name: 'Disconnect all' }));
    now.mockRestore();
    expect(mockEnd).toHaveBeenCalledTimes(1);
    expect(theSwitch()).toBeDisabled();
    await act(async () => end.resolve({ ok: true, disconnected: 0, people: 0 }));
    expect(theSwitch()).toBeEnabled();
  });

  it.each([
    ['refused', async () => ({ ok: false, error: 'not_allowed' }), 'The change was not saved. Try again.'],
    ['thrown', async () => { throw new Error('boom'); }, 'The change was not saved. Try again.'],
    ['saved but not read back', async () => ({ ok: false, error: SAVED_UNCONFIRMED }), 'Saved, but the new state could not be confirmed. Reload to check.'],
  ])('%s: the previous state stays and its own row says so', async (_w, answer, text) => {
    mockChanges.mockImplementation(answer);
    show(OFF);
    await userEvent.click(theSwitch());
    expect((await within(row()!).findByRole('alert')).textContent).toBe(text);
    expect(screen.getAllByRole('alert')).toHaveLength(1);
    expect(theSwitch()).toHaveAttribute('aria-checked', 'false');
    expect(theSwitch()).toBeEnabled();
  });
});

describe('the database answers', () => {
  const BY = '00000000-0000-4000-8000-000000000001'; // pii-allow-uuid: invented, not from any live row
  const ANSWER = { ok: true, changes_enabled: false, plan_allows: true, updated_by: BY, updated_at: '2026-12-20T14:55:16.976703+00:00' };
  const { changes_enabled: _flag, ...WITHOUT_FLAG } = ANSWER;

  it('the exact answer is a state; nobody ever set it: on, by nobody', () => {
    expect(parseChangesAnswer(ANSWER)).toEqual({ enabled: false, planAllows: true, updatedBy: BY, updatedAt: ANSWER.updated_at });
    expect(parseChangesAnswer({ ...ANSWER, changes_enabled: true, updated_by: null, updated_at: null })).toEqual({ enabled: true, planAllows: true, updatedBy: null, updatedAt: null });
  });

  // [what, the data, the error]
  const NOT_READ: Array<[string, unknown, unknown]> = [
    ['the function is missing', null, { code: 'PGRST202', message: 'Could not find the function' }],
    ['a refusal', { ok: false, error: 'not_allowed' }, null],
    ['the answer of the connections switch', { ...WITHOUT_FLAG, connections_enabled: false }, null],
    ['both flags', { ...ANSWER, connections_enabled: true }, null],
    ['no flag', WITHOUT_FLAG, null],
    ['the caller\'s own answer (get_my_ai_changes_allowed)', { ok: true, allowed: false }, null],
    ['an extra key', { ...ANSWER, organization_id: 'x' }, null],
    ['the flag as text', { ...ANSWER, changes_enabled: 'false' }, null],
    ['the plan as null', { ...ANSWER, plan_allows: null }, null],
    ['who without when', { ...ANSWER, updated_at: null }, null],
    ['an array', [ANSWER], null],
    ['nothing', null, null],
  ];
  it.each(NOT_READ)('%s is not read', async (_w, data, error) => {
    expect(await readAiChangesState({ rpc: async () => ({ data, error }) }, 'org-1')).toBeNull();
  });

  it('a write whose read-back fails logs one line', async () => {
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
    const rpc = async (fn: string) => (fn === 'set_org_ai_changes' ? { data: { ok: true, changes_enabled: false }, error: null } : { data: null, error: { code: '57014' } });
    expect(await writeAiChanges({ rpc }, 'org-1', false)).toEqual({ ok: false, error: SAVED_UNCONFIRMED });
    expect(warn).toHaveBeenCalledTimes(1);
    expect(String(warn.mock.calls[0][0])).toContain('"outcome":"changes_transport"');
    warn.mockRestore();
  });

  /** A client that records its calls; `get` answers the getter. */
  const client = (set: { data: unknown; error: unknown }, get: () => Promise<{ data: unknown; error: unknown }>) => {
    const calls: unknown[][] = [];
    const rpc = async (fn: string, args: Record<string, unknown>) => {
      calls.push([fn, args]);
      return fn === 'set_org_ai_changes' ? set : fn === 'get_org_ai_changes' ? get() : { data: null, error: null };
    };
    return { rpc, calls };
  };
  const NOBODY = { ...ANSWER, updated_by: null };
  const STATE = { enabled: false, planAllows: true, changedBy: null, changedAt: ANSWER.updated_at };

  it('a write sets, then reads back; the answer is the read', async () => {
    const c = client({ data: { ok: true, changes_enabled: true }, error: null }, async () => ({ data: NOBODY, error: null }));
    expect(await writeAiChanges(c, 'org-1', true)).toEqual({ ok: true, state: expect.objectContaining({ enabled: false, planAllows: true }) });
    expect(c.calls.slice(0, 2)).toEqual([
      ['set_org_ai_changes', { p_org: 'org-1', p_enabled: true }],
      ['get_org_ai_changes', { p_org: 'org-1' }],
    ]);
  });

  it.each<[string, { data: unknown; error: unknown }, () => Promise<{ data: unknown; error: unknown }>, unknown, number]>([
    ['refused by the plan: read again', { data: { ok: false, error: 'not_in_plan' }, error: null }, async () => ({ data: NOBODY, error: null }), { ok: false, error: 'not_in_plan', state: STATE }, 2],
    ['refused by the plan, read fails', { data: { ok: false, error: 'not_in_plan' }, error: null }, async () => { throw new Error('x'); }, { ok: false, error: 'not_in_plan' }, 2],
    ['another refusal: not read', { data: { ok: false, error: 'not_allowed' }, error: null }, async () => ({ data: NOBODY, error: null }), { ok: false, error: 'not_allowed' }, 1],
    ['the function is missing', { data: null, error: { code: 'PGRST202' } }, async () => ({ data: NOBODY, error: null }), { ok: false, error: 'failed' }, 1],
    ['saved, read fails', { data: { ok: true, changes_enabled: false }, error: null }, async () => { throw new Error('x'); }, { ok: false, error: SAVED_UNCONFIRMED }, 2],
  ])('%s', async (_w, set, get, expected, calls) => {
    const c = client(set, get);
    expect(await writeAiChanges(c, 'org-1', false)).toEqual(expected);
    expect(c.calls).toHaveLength(calls);
  });
});
