/**
 * BACKLOG-4297: the brokerage switch card for AI app connections (organization settings).
 *
 *   - the switch, the line, who/when; shown when the plan includes it OR the switch is off (the disconnect card below it is
 *     always there: ai-disconnect-4305.test.tsx); a question before
 *     turning it off, none before turning it on; no optimistic flip (the card shows the action's answer, the database's
 *     read after the write); saving, refused, failed and unconfirmed changes say so; never in a support session
 *   - the parser: only the exact answer of the contract (lib/aiApps/connectionsSwitch.ts) is a state. A missing function,
 *     a refusal and the getter of migration 20270101100000 (no plan_allows) are "not read": there is no switch card
 *
 * The contract's getter does not exist yet; ANSWER below follows the contract, it was not captured from a database.
 */

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';

let mockImpersonating = false;
jest.mock('@/components/providers/ImpersonationProvider', () => ({
  useImpersonation: () => ({ isImpersonating: mockImpersonating }),
}));
jest.mock('@/lib/actions/scim', () => ({
  getConsentStatus: async () => ({ organizationId: 'org-1', tenantId: null, consentGranted: false, consentGrantedAt: null }),
  getRetentionPolicy: async () => ({ retentionYears: 7 }),
  getJitStatus: async () => ({ enabled: false }),
  updateRetentionPolicy: async () => ({ success: true }),
  updateJitStatus: async () => ({ success: true }),
}));
const mockSet = jest.fn();
jest.mock('@/lib/actions/aiConnections', () => ({ setAiConnectionsEnabled: (enabled: boolean) => mockSet(enabled), disconnectOrgAiApps: jest.fn() }));
jest.mock('@/lib/actions/aiTeamTools', () => ({ setAiTeamToolsEnabled: jest.fn() }));

import OrgSettingsClient from '@/app/dashboard/settings/OrgSettingsClient';
import { AiConnectionsCard } from '@/components/settings/AiConnectionsCard';
import { parseConnectionsAnswer, readAiConnectionsState, writeAiConnections, type AiConnectionsState } from '@/lib/aiApps/connectionsSwitch';
import { SAVED_UNCONFIRMED } from '@/lib/aiApps/teamToolsSwitch';
import { PROVIDER_SHORT_NAMES } from '@/lib/mcp/account/messages';
import type { OrgSettingsFeatureView } from '@/lib/org-settings-access';

const FEATURES: OrgSettingsFeatureView = {
  retention: { policy: 'hidden', unlockLabel: null },
  scim: { policy: 'hidden', unlockLabel: null },
  jit: { policy: 'hidden', unlockLabel: null },
};
const ON: AiConnectionsState = { enabled: true, planAllows: true, changedBy: 'Casey Can', changedAt: '2026-12-20T14:55:16.976703+00:00' };
const OFF: AiConnectionsState = { enabled: false, planAllows: true, changedBy: 'Morgan Moved', changedAt: '2026-12-21T09:00:00Z' };
const TITLE = 'Allow AI app connections';
const LINE = 'Turning this off pauses every AI app\'s access to Keepr (the Keepr Cloud MCP connection) right away for everyone in your brokerage, including for their own deals. It does not delete anyone\'s connection. When you turn it back on, each person\'s AI app (Claude, ChatGPT) works as before, and nobody has to connect or approve again, unless an admin also disconnects everyone\'s AI apps. An app that is not used for 30 days, including while this is off, may have to be connected again.';
const SAVING = 'Saving…';
const NOT_SAVED = 'The change was not saved. Try again.';

// by test id: while the question is open the page behind it is hidden from the accessibility tree
const theSwitch = () => screen.getByTestId('ai-connections-switch');
const question = () => screen.queryByRole('alertdialog');
const confirmButton = () => within(question()!).getByRole('button', { name: 'Turn off AI connections' });
/** A change the test settles itself. */
function pendingChange() {
  const settle = { resolve: (_v: unknown) => {}, reject: (_e: Error) => {} };
  mockSet.mockImplementation(
    () =>
      new Promise((resolve, reject) => {
        settle.resolve = resolve;
        settle.reject = reject;
      }),
  );
  return settle;
}

beforeEach(() => {
  mockImpersonating = false;
  mockSet.mockReset();
});

describe('the card', () => {
  it('shows the switch, the line and who changed it last (date in UTC)', async () => {
    render(<OrgSettingsClient features={FEATURES} aiConnections={ON} />);
    expect(await screen.findByRole('heading', { name: TITLE })).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: TITLE })).toBe(theSwitch());
    expect(theSwitch()).toHaveAttribute('aria-checked', 'true');
    expect(theSwitch()).toBeEnabled();
    expect(screen.getByText(LINE)).toBeInTheDocument();
    expect(screen.getByTestId('ai-connections-last-change').textContent).toBe('Last changed by Casey Can on Dec 20, 2026.');
  });

  it('the switch is in the header row with the title; the line and who changed it are below that row', () => {
    render(<AiConnectionsCard initial={ON} />);
    const row = screen.getByTestId('ai-connections-header-row');
    expect(row).toContainElement(screen.getByRole('heading', { name: TITLE }));
    expect(row).toContainElement(theSwitch());
    expect(row).not.toContainElement(screen.getByText(LINE));
    expect(row).not.toContainElement(screen.getByTestId('ai-connections-last-change'));
  });

  it('the line names the AI apps from the list: a third one appears without editing the sentence', () => {
    const names = PROVIDER_SHORT_NAMES as Record<string, string>;
    names.third = 'Third App';
    try {
      render(<AiConnectionsCard initial={ON} />);
      expect(screen.getByText(LINE.replace('(Claude, ChatGPT)', '(Claude, ChatGPT, Third App)'))).toBeInTheDocument();
    } finally {
      delete names.third;
    }
  });

  it('nobody changed it yet: no last-change line', () => {
    render(<AiConnectionsCard initial={{ ...ON, changedBy: null, changedAt: null }} />);
    expect(theSwitch()).toBeEnabled();
    expect(screen.queryByTestId('ai-connections-last-change')).toBeNull();
  });

  it('no state from the page: no card, nothing said', async () => {
    render(<OrgSettingsClient features={FEATURES} />);
    await screen.findByText('Manage your organization settings');
    expect(screen.queryByTestId('ai-disconnect-part')).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('a support session: no card, on the page and when the card is mounted on its own', async () => {
    mockImpersonating = true;
    render(<OrgSettingsClient features={FEATURES} aiConnections={OFF} />);
    await screen.findByText('Read-only during support session');
    expect(screen.queryByTestId('ai-disconnect-part')).toBeNull();
    const { container } = render(<AiConnectionsCard initial={OFF} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe('the note on the AI team tools card', () => {
  const NOTE = 'AI app connections are off for your brokerage. This setting takes effect when they are turned back on.';
  const TEAM = { enabled: true, planAllows: true, changedBy: null, changedAt: null };
  const teamSwitch = () => screen.getByTestId('ai-team-tools-switch');

  it('shown while connections are off; the team switch stays changeable', async () => {
    render(<OrgSettingsClient features={FEATURES} aiConnections={OFF} aiTeamTools={TEAM} aiTeamToolsCanChange />);
    expect(await screen.findByText(NOTE)).toBeInTheDocument();
    expect(teamSwitch()).toBeEnabled();
  });

  it.each([
    ['on', ON],
    ['on, outside the plan (no switch)', { ...ON, planAllows: false }],
    ['unknown', null],
  ])('not shown when connections are %s', async (_w, connections) => {
    render(<OrgSettingsClient features={FEATURES} aiConnections={connections} aiTeamTools={TEAM} aiTeamToolsCanChange />);
    expect(await screen.findByTestId('ai-team-tools-switch')).toBeInTheDocument();
    expect(screen.queryByText(NOTE)).toBeNull();
  });

  /** Turns the master switch off on the page, with the team card next to it, and waits for the answer's message. */
  async function turnOffOnThePage(answer: unknown, connections: AiConnectionsState = ON) {
    mockSet.mockResolvedValue(answer);
    render(<OrgSettingsClient features={FEATURES} aiConnections={connections} aiTeamTools={TEAM} aiTeamToolsCanChange />);
    await screen.findByTestId('ai-team-tools-switch');
    await userEvent.click(theSwitch());
    await userEvent.click(confirmButton());
    return screen.findByRole('alert');
  }

  it.each([
    ['not saved', { ok: false, error: 'failed' }],
    ['refused for the plan, the switch read back as on', { ok: false, error: 'not_in_plan', state: { ...ON, planAllows: false } }],
  ])('a turn-off that was %s: no note', async (_w, answer) => {
    await turnOffOnThePage(answer);
    expect(screen.queryByText(NOTE)).toBeNull();
  });

  it('refused for the plan but the switch read back as already off: the note appears', async () => {
    await turnOffOnThePage({ ok: false, error: 'not_in_plan', state: { ...OFF, planAllows: false } });
    expect(screen.getByText(NOTE)).toBeInTheDocument();
  });

  it('a brokerage that never changed the switch still sees that the change was not saved', async () => {
    const alert = await turnOffOnThePage({ ok: false, error: 'failed' }, { ...ON, changedBy: null, changedAt: null });
    expect(alert).toHaveTextContent(NOT_SAVED);
  });

  it('appears when connections are turned off on the page, and goes when they are turned back on', async () => {
    mockSet.mockResolvedValueOnce({ ok: true, state: OFF }).mockResolvedValueOnce({ ok: true, state: ON });
    render(<OrgSettingsClient features={FEATURES} aiConnections={ON} aiTeamTools={TEAM} aiTeamToolsCanChange />);
    await screen.findByTestId('ai-team-tools-switch');
    expect(screen.queryByText(NOTE)).toBeNull();
    await userEvent.click(theSwitch());
    expect(screen.queryByText(NOTE)).toBeNull();
    await userEvent.click(confirmButton());
    expect(await screen.findByText(NOTE)).toBeInTheDocument();
    await userEvent.click(theSwitch());
    await waitFor(() => expect(screen.queryByText(NOTE)).toBeNull());
  });
});

describe('the plan', () => {
  it('not included and on: no switch card, only the disconnect card', () => {
    render(<AiConnectionsCard initial={{ ...ON, planAllows: false }} />);
    expect(screen.queryByTestId('ai-connections-switch')).toBeNull();
    expect(screen.queryByText(LINE)).toBeNull();
    expect(screen.queryByTestId('ai-connections-last-change')).toBeNull();
    expect(screen.getByRole('heading').textContent).toBe("Disconnect everyone's AI apps");
  });

  it('not included and off: the card is there and turns it back on; it stays, on, and cannot be turned off again', async () => {
    mockSet.mockResolvedValue({ ok: true, state: { ...ON, planAllows: false } });
    render(<AiConnectionsCard initial={{ ...OFF, planAllows: false }} />);
    expect(theSwitch()).toBeEnabled();
    await userEvent.click(theSwitch());
    expect(mockSet.mock.calls).toEqual([[true]]);
    await waitFor(() => expect(theSwitch()).toHaveAttribute('aria-checked', 'true'));
    expect(theSwitch()).toBeDisabled();
    await userEvent.click(theSwitch());
    expect(question()).toBeNull();
    expect(mockSet).toHaveBeenCalledTimes(1);
  });
});

describe('the question before turning it off', () => {
  it('the question shows the same sentence as the card', async () => {
    render(<AiConnectionsCard initial={ON} />);
    const onCard = screen.getByTestId('ai-connections-header-row').nextElementSibling!.textContent!;
    expect(onCard).toBe(LINE);
    await userEvent.click(theSwitch());
    expect(within(question()!).getByText(onCard)).toBeInTheDocument();
  });

  it('asks first: nothing is sent and the switch stays on until it is confirmed', async () => {
    mockSet.mockResolvedValue({ ok: true, state: OFF });
    render(<AiConnectionsCard initial={ON} />);
    expect(question()).toBeNull();
    await userEvent.click(theSwitch());
    expect(within(question()!).getByText('Turn off AI app connections?')).toBeInTheDocument();
    expect(within(question()!).getByText(LINE)).toBeInTheDocument();
    expect(mockSet).not.toHaveBeenCalled();
    expect(theSwitch()).toHaveAttribute('aria-checked', 'true');
    await userEvent.click(confirmButton());
    expect(mockSet.mock.calls).toEqual([[false]]);
    await waitFor(() => expect(theSwitch()).toHaveAttribute('aria-checked', 'false'));
    expect(question()).toBeNull();
  });

  it.each([
    ['Cancel', () => userEvent.click(within(question()!).getByRole('button', { name: 'Cancel' }))],
    ['Escape', () => userEvent.keyboard('{Escape}')],
  ])('%s: nothing is sent, still on, no message', async (_how, leave) => {
    render(<AiConnectionsCard initial={ON} />);
    await userEvent.click(theSwitch());
    expect(question()).not.toBeNull();
    await leave();
    await waitFor(() => expect(question()).toBeNull());
    expect(mockSet).not.toHaveBeenCalled();
    expect(theSwitch()).toHaveAttribute('aria-checked', 'true');
    expect(theSwitch()).toBeEnabled();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('Cancel is the filled button and turning off the white one with a border; Cancel is first and has the focus, so Enter cancels', async () => {
    render(<AiConnectionsCard initial={ON} />);
    await userEvent.click(theSwitch());
    const [cancel, turnOff] = within(question()!).getAllByRole('button');
    expect([cancel.textContent, turnOff.textContent]).toEqual(['Cancel', 'Turn off AI connections']);
    expect(cancel).toHaveClass('bg-primary', 'text-primary-foreground');
    expect(cancel).not.toHaveClass('bg-background');
    expect(turnOff).toHaveClass('bg-background', 'text-foreground', 'border', 'border-input');
    expect(turnOff).not.toHaveClass('bg-primary');
    expect(cancel).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    await waitFor(() => expect(question()).toBeNull());
    expect(mockSet).not.toHaveBeenCalled();
  });

  it('is no browser dialog', async () => {
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(true);
    render(<AiConnectionsCard initial={ON} />);
    await userEvent.click(theSwitch());
    expect(confirm).not.toHaveBeenCalled();
    confirm.mockRestore();
  });

  it('turning it on does not ask', async () => {
    mockSet.mockResolvedValue({ ok: true, state: ON });
    render(<AiConnectionsCard initial={OFF} />);
    await userEvent.click(theSwitch());
    expect(question()).toBeNull();
    expect(mockSet.mock.calls).toEqual([[true]]);
  });
});

describe('a change', () => {
  it('no optimistic flip: the old value, disabled and busy, until the answer; then the database\'s state, not the click', async () => {
    const change = pendingChange();
    render(<AiConnectionsCard initial={OFF} />);
    await userEvent.click(theSwitch());
    expect(theSwitch()).toHaveAttribute('aria-checked', 'false');
    expect(theSwitch()).toBeDisabled();
    expect(theSwitch()).toHaveAttribute('aria-busy', 'true');
    // someone else turned it off meanwhile
    await act(async () => change.resolve({ ok: true, state: { ...OFF, changedBy: 'Casey Can', changedAt: '2026-12-22T09:00:00Z' } }));
    expect(theSwitch()).toBeEnabled();
    expect(theSwitch()).toHaveAttribute('aria-busy', 'false');
    expect(theSwitch()).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByTestId('ai-connections-last-change').textContent).toBe('Last changed by Casey Can on Dec 22, 2026.');
  });

  it('turning it off: still shown on until the answer', async () => {
    const change = pendingChange();
    render(<AiConnectionsCard initial={ON} />);
    await userEvent.click(theSwitch());
    await userEvent.click(confirmButton());
    expect(mockSet).toHaveBeenCalledTimes(1);
    expect(theSwitch()).toHaveAttribute('aria-checked', 'true');
    await act(async () => change.resolve({ ok: true, state: OFF }));
    expect(theSwitch()).toHaveAttribute('aria-checked', 'false');
  });

  it('while saving: says so in a polite live region; a second click sends nothing; afterwards the text is gone', async () => {
    const change = pendingChange();
    render(<AiConnectionsCard initial={OFF} />);
    const region = screen.getByTestId('ai-connections-saving');
    expect(region).toHaveAttribute('aria-live', 'polite');
    expect(region).toBeEmptyDOMElement();
    await userEvent.click(theSwitch());
    expect(screen.getByText(SAVING)).toBe(region);
    await userEvent.click(theSwitch());
    expect(mockSet).toHaveBeenCalledTimes(1);
    await act(async () => change.resolve({ ok: true, state: ON }));
    expect(region).toBeEmptyDOMElement();
  });

  it.each<[string, (c: ReturnType<typeof pendingChange>) => void, string]>([
    ['refused', (c) => c.resolve({ ok: false, error: 'not_allowed' }), NOT_SAVED],
    ['thrown', (c) => c.reject(new Error('boom')), NOT_SAVED],
    ['saved but not read back', (c) => c.resolve({ ok: false, error: SAVED_UNCONFIRMED }), 'Saved, but the new state could not be confirmed. Reload to check.'],
  ])('%s: the previous state stays and the card says so; the next change clears it', async (_w, finish, text) => {
    const change = pendingChange();
    render(<AiConnectionsCard initial={OFF} />);
    await userEvent.click(theSwitch());
    await act(async () => finish(change));
    expect(screen.getByRole('alert').textContent).toBe(text);
    expect(screen.queryByText(SAVING)).toBeNull();
    expect(theSwitch()).toHaveAttribute('aria-checked', 'false');
    expect(theSwitch()).toBeEnabled();
    await userEvent.click(theSwitch());
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('turning it off, refused by the plan', () => {
  // the setter refuses `not_in_plan` only when turning OFF; a fresh page disables that click, so this is a page that was
  // loaded before the plan changed
  it('read after the refusal, still on: the switch locks and the card says the plan does not include it', async () => {
    mockSet.mockResolvedValue({ ok: false, error: 'not_in_plan', state: { ...ON, planAllows: false } });
    render(<AiConnectionsCard initial={ON} />);
    await userEvent.click(theSwitch());
    await userEvent.click(confirmButton());
    expect((await screen.findByRole('alert')).textContent).toBe('Your plan does not include turning AI app connections off.');
    expect(theSwitch()).toHaveAttribute('aria-checked', 'true');
    expect(theSwitch()).toBeDisabled();
    await userEvent.click(theSwitch());
    expect(question()).toBeNull();
    expect(mockSet).toHaveBeenCalledTimes(1);
  });

  it('read after the refusal, already turned off by another admin: shows off, and it can be turned on', async () => {
    mockSet.mockResolvedValue({ ok: false, error: 'not_in_plan', state: { ...OFF, planAllows: false } });
    render(<AiConnectionsCard initial={ON} />);
    await userEvent.click(theSwitch());
    await userEvent.click(confirmButton());
    expect((await screen.findByRole('alert')).textContent).toBe('Your plan does not include turning AI app connections off.');
    expect(theSwitch()).toHaveAttribute('aria-checked', 'false');
    expect(theSwitch()).toBeEnabled();
    expect(screen.getByTestId('ai-connections-last-change').textContent).toBe('Last changed by Morgan Moved on Dec 21, 2026.');
    mockSet.mockResolvedValue({ ok: true, state: { ...ON, planAllows: false } });
    await userEvent.click(theSwitch());
    expect(mockSet.mock.calls).toEqual([[false], [true]]);
    await waitFor(() => expect(theSwitch()).toHaveAttribute('aria-checked', 'true'));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('not read after the refusal: the previous state stays, the switch stays enabled; the next change clears the sentence', async () => {
    mockSet.mockResolvedValue({ ok: false, error: 'not_in_plan' });
    render(<AiConnectionsCard initial={ON} />);
    await userEvent.click(theSwitch());
    await userEvent.click(confirmButton());
    expect(mockSet.mock.calls).toEqual([[false]]);
    expect((await screen.findByRole('alert')).textContent).toBe('Your plan does not include turning AI app connections off.');
    expect(theSwitch()).toHaveAttribute('aria-checked', 'true');
    expect(theSwitch()).toBeEnabled();
    mockSet.mockResolvedValue({ ok: true, state: OFF });
    await userEvent.click(theSwitch());
    await userEvent.click(confirmButton());
    await waitFor(() => expect(theSwitch()).toHaveAttribute('aria-checked', 'false'));
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('narrow and wide', () => {
  it('one row for both widths; no width class hides the switch or the last-change line', () => {
    render(<AiConnectionsCard initial={ON} />);
    const line = screen.getByTestId('ai-connections-last-change');
    const group = theSwitch().parentElement as HTMLElement;
    const row = group.parentElement as HTMLElement;
    expect(row.className.split(/\s+/)).toEqual(expect.arrayContaining(['flex', 'items-center', 'justify-between']));
    expect(theSwitch().className.split(/\s+/)).toContain('flex-shrink-0');
    const hiding = /^(max-|min-)?(sm|md|lg|xl):hidden$|^hidden$/;
    for (const el of [theSwitch(), line, group, row, line.parentElement as HTMLElement]) {
      expect(el.className.split(/\s+/).filter((c) => hiding.test(c))).toEqual([]);
    }
  });
});

describe('the database answers', () => {
  const ANSWER = {
    ok: true,
    connections_enabled: false,
    plan_allows: true,
    updated_by: '00000000-0000-4000-8000-000000000001', // pii-allow-uuid: invented, not from any live row
    updated_at: '2026-12-20T14:55:16.976703+00:00',
  };
  const { plan_allows: _plan, ...PHASE_1 } = ANSWER;

  it('the exact answer is a state', () => {
    expect(parseConnectionsAnswer(ANSWER)).toEqual({ enabled: false, planAllows: true, updatedBy: ANSWER.updated_by, updatedAt: ANSWER.updated_at });
    expect(parseConnectionsAnswer({ ...ANSWER, connections_enabled: true, updated_by: null, updated_at: null })).toEqual({
      enabled: true,
      planAllows: true,
      updatedBy: null,
      updatedAt: null,
    });
    // the person who changed it last was deleted
    expect(parseConnectionsAnswer({ ...ANSWER, updated_by: null })).toEqual({ enabled: false, planAllows: true, updatedBy: null, updatedAt: ANSWER.updated_at });
  });

  // [what, the data, the error]
  const NO_SWITCH: Array<[string, unknown, unknown]> = [
    ['the function is missing', null, { code: 'PGRST202', message: 'Could not find the function' }],
    ['a failure', null, { code: 'XX000', message: 'boom' }],
    ['the getter of migration 20270101100000 (no plan_allows)', PHASE_1, null],
    ['a refusal', { ok: false, error: 'not_allowed' }, null],
    ['a support-session refusal', { ok: false, error: 'impersonating' }, null],
    ['an extra key', { ...ANSWER, organization_id: 'x' }, null],
    ['a flag as text', { ...ANSWER, connections_enabled: 'false' }, null],
    ['the plan as null', { ...ANSWER, plan_allows: null }, null],
    ['who without when', { ...ANSWER, updated_at: null }, null],
    ['a person that is not an id', { ...ANSWER, updated_by: 'Casey' }, null],
    ['no answer', null, null],
  ];
  it.each(NO_SWITCH)('%s: no state, so no switch and no message', async (_w, data, error) => {
    expect(error === null ? parseConnectionsAnswer(data) : null).toBeNull();
    const state = await readAiConnectionsState({ rpc: async () => ({ data, error }) }, 'org-1');
    expect(state).toBeNull();
    render(<OrgSettingsClient features={FEATURES} aiConnections={state} />);
    await screen.findByText('Manage your organization settings');
    expect(screen.queryByTestId('ai-connections-switch')).toBeNull();
    expect(screen.queryByRole('switch', { name: TITLE })).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('read: the getter with the organization only; the name is resolved', async () => {
    const rpc = jest.fn(async () => ({ data: ANSWER, error: null }));
    const usersIn = async () => ({ data: [{ id: ANSWER.updated_by, email: 'd@example.test', display_name: 'Casey Can', first_name: null, last_name: null }], error: null });
    const client = { rpc, from: () => ({ select: () => ({ in: usersIn }) }) };
    expect(await readAiConnectionsState(client, 'org-1')).toEqual({ enabled: false, planAllows: true, changedBy: 'Casey Can', changedAt: ANSWER.updated_at });
    expect(rpc.mock.calls).toEqual([['get_org_ai_connections', { p_org: 'org-1' }]]);
  });

  it('write: the setter, then the getter; the answer is what the database read back', async () => {
    const rpc = jest.fn();
    const client = { rpc, from: () => ({ select: () => ({ in: async () => ({ data: [], error: null }) }) }) };
    rpc.mockResolvedValueOnce({ data: { ok: true, connections_enabled: true }, error: null }).mockResolvedValueOnce({ data: ANSWER, error: null });
    expect(await writeAiConnections(client, 'org-1', true)).toEqual({
      ok: true,
      state: { enabled: false, planAllows: true, changedBy: 'a former member', changedAt: ANSWER.updated_at },
    });
    expect(rpc.mock.calls).toEqual([
      ['set_org_ai_connections', { p_org: 'org-1', p_enabled: true }],
      ['get_org_ai_connections', { p_org: 'org-1' }],
    ]);
  });

  it.each<[string, { data: unknown; error: unknown }, string]>([
    ['a refusal other than the plan', { data: { ok: false, error: 'not_allowed' }, error: null }, 'not_allowed'],
    ['a missing function', { data: null, error: { code: 'PGRST202' } }, 'failed'],
    ['no answer', { data: null, error: null }, 'failed'],
  ])('write, %s from the setter: an error, and no read', async (_w, answer, error) => {
    const rpc = jest.fn(async () => answer);
    expect(await writeAiConnections({ rpc }, 'org-1', false)).toEqual({ ok: false, error });
    expect(rpc).toHaveBeenCalledTimes(1);
  });

  // the setter refuses with not_in_plan; the getter then answers with the plan as it is now
  const REFUSED = { data: { ok: false, error: 'not_in_plan' }, error: null };
  it.each<[string, boolean, string | null]>([
    ['still on', true, null],
    ['turned off meanwhile', false, ANSWER.updated_at],
  ])('write, refused by the plan, %s: one read, returned beside the refusal', async (_w, enabled, at) => {
    const rpc = jest
      .fn()
      .mockResolvedValueOnce(REFUSED)
      .mockResolvedValueOnce({ data: { ...ANSWER, connections_enabled: enabled, plan_allows: false, updated_by: null, updated_at: at }, error: null });
    expect(await writeAiConnections({ rpc }, 'org-1', false)).toEqual({
      ok: false,
      error: 'not_in_plan',
      state: { enabled, planAllows: false, changedBy: null, changedAt: at },
    });
    expect(rpc.mock.calls).toEqual([
      ['set_org_ai_connections', { p_org: 'org-1', p_enabled: false }],
      ['get_org_ai_connections', { p_org: 'org-1' }],
    ]);
  });

  it.each<[string, () => Promise<{ data: unknown; error: unknown }>]>([
    ['fails', async () => ({ data: null, error: { message: 'boom' } })],
    ['throws', async () => { throw new Error('network'); }],
  ])('write, refused by the plan and the read %s: the refusal alone', async (_w, second) => {
    const rpc = jest.fn().mockResolvedValueOnce(REFUSED).mockImplementationOnce(second);
    expect(await writeAiConnections({ rpc }, 'org-1', false)).toStrictEqual({ ok: false, error: 'not_in_plan' });
    expect(rpc).toHaveBeenCalledTimes(2);
  });

  it.each<[string, () => Promise<{ data: unknown; error: unknown }>]>([
    ['fails', async () => ({ data: null, error: { message: 'boom' } })],
    ['throws', async () => { throw new Error('network'); }],
  ])('write, saved but the read-back %s: unconfirmed, never "failed"', async (_w, second) => {
    const rpc = jest.fn().mockResolvedValueOnce({ data: { ok: true, connections_enabled: false }, error: null }).mockImplementationOnce(second);
    expect(await writeAiConnections({ rpc }, 'org-1', false)).toEqual({ ok: false, error: SAVED_UNCONFIRMED });
  });
});
