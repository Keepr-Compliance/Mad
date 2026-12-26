/**
 * BACKLOG-4305: "Disconnect everyone's AI apps", the last part of the AI app connections card (organization settings).
 *
 *   - shown whenever the card is: with the switch, outside the plan, and when the switch could not be read; never in a support
 *     session (who gets the card at all is in ai-disconnect-access-4305.test.tsx)
 *   - a question before it, in the page; one call per confirmed question
 *   - every answer has its sentence; an answer that is lost or unknown says "could not confirm", never a success
 *   - the texts for a switch that is off, or not known, do not promise connecting again now
 *
 * The sentences are typed here as they were approved (pm_comments 705225e1).
 */

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
const mockSet = jest.fn();
const mockEnd = jest.fn();
jest.mock('@/lib/actions/aiConnections', () => ({
  setAiConnectionsEnabled: (enabled: boolean) => mockSet(enabled),
  disconnectOrgAiApps: (...args: unknown[]) => mockEnd(...args),
}));
jest.mock('@/lib/actions/aiTeamTools', () => ({ setAiTeamToolsEnabled: jest.fn() }));

import OrgSettingsClient from '@/app/dashboard/settings/OrgSettingsClient';
import { AiConnectionsCard } from '@/components/settings/AiConnectionsCard';
import type { AiConnectionsState } from '@/lib/aiApps/connectionsSwitch';
import type { OrgSettingsFeatureView } from '@/lib/org-settings-access';

const HIDDEN = { policy: 'hidden' as const, unlockLabel: null };
const FEATURES: OrgSettingsFeatureView = { retention: HIDDEN, scim: HIDDEN, jit: HIDDEN };
const ON: AiConnectionsState = { enabled: true, planAllows: true, changedBy: 'Casey Can', changedAt: '2026-12-20T14:55:16.976703+00:00' };
const OFF: AiConnectionsState = { ...ON, enabled: false };
const NO_PLAN: AiConnectionsState = { enabled: true, planAllows: false, changedBy: null, changedAt: null };

const LINE_ON = 'End every AI app connection in your brokerage. Each person has to connect and approve again.';
const LINE_OFF = 'End every AI app connection in your brokerage. After AI app connections are turned back on, each person has to connect and approve again.';
const ASK_ON =
  'Every AI app loses access to Keepr right away for everyone in your brokerage, including for their own deals. To use one again, each person has to connect and approve it again. What the apps already received is not deleted.';
const ASK_OFF =
  'Every AI app connection ends for everyone in your brokerage, including for their own deals. After AI app connections are turned back on, each person has to connect and approve again. What the apps already received is not deleted.';
const NOT_DONE = 'Nothing was disconnected. Try again.';
const RATE_LIMITED = 'This was used too many times in the last hour. Try again later.';
const UNCONFIRMED = 'Keepr could not confirm this. Reload the page and try again.';

const part = () => screen.getByTestId('ai-disconnect-part');
// by text: while the question is open the page behind it is hidden from the accessibility tree
const theButton = () => within(part()).getByText("Disconnect everyone's AI apps").closest('button')!;
const question = () => screen.queryByRole('alertdialog');
const confirmButton = () => within(question()!).getByRole('button', { name: 'Disconnect all' });
const done = () => screen.getByTestId('ai-disconnect-done').textContent;
async function press() {
  await userEvent.click(theButton());
  await userEvent.click(confirmButton());
}
function pending() {
  const settle = { resolve: (_v: unknown) => {}, reject: (_e: Error) => {} };
  mockEnd.mockImplementation(() => new Promise((resolve, reject) => Object.assign(settle, { resolve, reject })));
  return settle;
}

beforeEach(() => {
  mockImpersonating = false;
  mockSet.mockReset();
  mockEnd.mockReset().mockResolvedValue({ ok: true, disconnected: 9, people: 8 });
});

describe('where it is shown', () => {
  it.each<[string, AiConnectionsState | null, string, string, boolean]>([
    ['the switch on', ON, 'Allow AI app connections', LINE_ON, true],
    ['the switch off', OFF, 'Allow AI app connections', LINE_OFF, true],
    ['the switch off, outside the plan', { ...OFF, planAllows: false }, 'Allow AI app connections', LINE_OFF, true],
    ['outside the plan, on', NO_PLAN, 'AI app connections', LINE_ON, false],
    ['the switch could not be read', null, 'AI app connections', LINE_OFF, false],
  ])('%s', async (_w, state, title, line, hasSwitch) => {
    render(<OrgSettingsClient features={FEATURES} aiConnections={state} />);
    const card = (await screen.findByTestId('ai-disconnect-part')).parentElement!;
    expect(within(card).getByRole('heading').textContent).toBe(title);
    expect(within(card).queryAllByRole('switch')).toHaveLength(hasSwitch ? 1 : 0);
    expect(part().querySelector('p')!.textContent).toBe(line);
    expect(theButton()).toBeEnabled();
    // the last thing on the card
    expect(card.lastElementChild).toBe(part());
  });

  it('no state from the page (a support session, or a role without the card): no card', async () => {
    render(<OrgSettingsClient features={FEATURES} />);
    await screen.findByText('Manage your organization settings');
    expect(screen.queryByTestId('ai-disconnect-part')).toBeNull();
  });

  it.each([['a state', ON], ['no switch', null]])('a support session, with %s: nothing, on the page and on its own', async (_w, state) => {
    mockImpersonating = true;
    render(<OrgSettingsClient features={FEATURES} aiConnections={state} />);
    await screen.findByText('Read-only during support session');
    expect(screen.queryByTestId('ai-disconnect-part')).toBeNull();
    expect(render(<AiConnectionsCard initial={state} />).container).toBeEmptyDOMElement();
  });

  it('a destructive button with a visible border, as wide as a narrow page', () => {
    render(<AiConnectionsCard initial={ON} />);
    expect(theButton().className.split(/\s+/)).toEqual(expect.arrayContaining(['bg-white', 'border', 'border-red-300', 'text-red-700', 'w-full', 'sm:w-auto']));
  });
});

describe('the question', () => {
  it.each<[string, AiConnectionsState | null, string]>([
    ['on', ON, ASK_ON],
    ['off', OFF, ASK_OFF],
    ['outside the plan, on', NO_PLAN, ASK_ON],
    ['not known', null, ASK_OFF],
  ])('the switch %s: asks first, and nothing is sent until it is confirmed', async (_w, state, text) => {
    render(<AiConnectionsCard initial={state} />);
    expect(question()).toBeNull();
    await userEvent.click(theButton());
    expect(within(question()!).getByText("Disconnect everyone's AI apps?")).toBeInTheDocument();
    expect(within(question()!).getByText(text)).toBeInTheDocument();
    expect(mockEnd).not.toHaveBeenCalled();
    await userEvent.click(confirmButton());
    expect(mockEnd.mock.calls).toEqual([[]]);
    expect(question()).toBeNull();
  });

  it.each([
    ['Cancel', () => userEvent.click(within(question()!).getByRole('button', { name: 'Cancel' }))],
    ['Escape', () => userEvent.keyboard('{Escape}')],
  ])('%s: nothing is sent, nothing is said', async (_how, leave) => {
    render(<AiConnectionsCard initial={ON} />);
    await userEvent.click(theButton());
    await leave();
    await waitFor(() => expect(question()).toBeNull());
    expect(mockEnd).not.toHaveBeenCalled();
    expect(done()).toBe('');
    expect(screen.queryByRole('alert')).toBeNull();
    expect(theButton()).toBeEnabled();
  });

  it('is no browser dialog', async () => {
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(true);
    render(<AiConnectionsCard initial={ON} />);
    await userEvent.click(theButton());
    expect(confirm).not.toHaveBeenCalled();
    expect(mockEnd).not.toHaveBeenCalled();
    confirm.mockRestore();
  });

  it('two clicks on confirm in the same moment: one call', async () => {
    const call = pending();
    render(<AiConnectionsCard initial={ON} />);
    await userEvent.click(theButton());
    const confirm = confirmButton();
    // both before React renders in between
    act(() => {
      fireEvent.click(confirm);
      fireEvent.click(confirm);
    });
    expect(mockEnd).toHaveBeenCalledTimes(1);
    await act(async () => call.resolve({ ok: true, disconnected: 1, people: 1 }));
    // the next question sends the next call
    await press();
    expect(mockEnd).toHaveBeenCalledTimes(2);
  });
});

describe('while it is at work', () => {
  it('says so, waits, and the switch waits too; the switch itself does not change', async () => {
    const call = pending();
    render(<AiConnectionsCard initial={ON} />);
    const region = screen.getByTestId('ai-disconnect-busy');
    expect(region).toHaveAttribute('aria-live', 'polite');
    expect(region).toBeEmptyDOMElement();
    await press();
    expect(region.textContent).toBe('Saving…');
    expect(theButton()).toBeDisabled();
    expect(theButton()).toHaveAttribute('aria-busy', 'true');
    expect(screen.getByTestId('ai-connections-switch')).toBeDisabled();
    // the switch's own saving text is not used for this
    expect(screen.getByTestId('ai-connections-saving')).toBeEmptyDOMElement();
    await act(async () => call.resolve({ ok: true, disconnected: 9, people: 8 }));
    expect(region).toBeEmptyDOMElement();
    expect(theButton()).toBeEnabled();
    expect(screen.getByTestId('ai-connections-switch')).toBeEnabled();
    expect(screen.getByTestId('ai-connections-switch')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('ai-connections-last-change').textContent).toBe('Last changed by Casey Can on Dec 20, 2026.');
    expect(mockSet).not.toHaveBeenCalled();
  });

  it('while the switch is being saved the button waits', async () => {
    let finish = (_v: unknown) => {};
    mockSet.mockImplementation(() => new Promise((resolve) => (finish = resolve)));
    render(<AiConnectionsCard initial={OFF} />);
    await userEvent.click(screen.getByTestId('ai-connections-switch'));
    expect(theButton()).toBeDisabled();
    await act(async () => finish({ ok: true, state: ON }));
    expect(theButton()).toBeEnabled();
    // and its text follows the switch
    expect(part().querySelector('p')!.textContent).toBe(LINE_ON);
  });
});

describe('what it says afterwards', () => {
  it.each<[number, number, string]>([
    [9, 8, 'Disconnected 9 AI apps for 8 people.'],
    [2, 2, 'Disconnected 2 AI apps for 2 people.'],
    [2, 1, 'Disconnected 2 AI apps for 1 person.'],
    [1, 1, 'Disconnected 1 AI app for 1 person.'],
    [0, 0, 'No AI apps were connected.'],
  ])('%s of %s people', async (disconnected, people, text) => {
    mockEnd.mockResolvedValue({ ok: true, disconnected, people });
    render(<AiConnectionsCard initial={ON} />);
    await press();
    expect(done()).toBe(text);
    expect(screen.getByTestId('ai-disconnect-done')).toHaveAttribute('role', 'status');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it.each<[string, () => Promise<unknown>, string]>([
    ['refused or busy', async () => ({ ok: false, error: 'not_done' }), NOT_DONE],
    ['too many uses', async () => ({ ok: false, error: 'rate_limited' }), RATE_LIMITED],
    ['not known', async () => ({ ok: false, error: 'unconfirmed' }), UNCONFIRMED],
    ['a code this page does not know', async () => ({ ok: false, error: 'something_new' }), UNCONFIRMED],
    ['the call is lost', async () => { throw new Error('network'); }, UNCONFIRMED],
  ])('%s: the sentence, as an alert, and no success; the next try clears it', async (_w, answer, text) => {
    mockEnd.mockImplementationOnce(answer);
    render(<AiConnectionsCard initial={ON} />);
    await press();
    expect((await screen.findByRole('alert')).textContent).toBe(text);
    expect(done()).toBe('');
    expect(theButton()).toBeEnabled();
    const call = pending();
    await press();
    expect(screen.queryByRole('alert')).toBeNull();
    await act(async () => call.resolve({ ok: true, disconnected: 1, people: 1 }));
    expect(done()).toBe('Disconnected 1 AI app for 1 person.');
  });

  it.each([['undefined', undefined], ['null', null], ['an empty object', {}]])('no answer object (%s): "could not confirm", never silence', async (_w, answer) => {
    mockEnd.mockResolvedValue(answer);
    render(<AiConnectionsCard initial={ON} />);
    await press();
    expect((await screen.findByRole('alert')).textContent).toBe(UNCONFIRMED);
    expect(done()).toBe('');
  });

  it('a failure of the switch and an answer of the button stand apart', async () => {
    mockSet.mockResolvedValue({ ok: false, error: 'failed' });
    render(<AiConnectionsCard initial={OFF} />);
    await userEvent.click(screen.getByTestId('ai-connections-switch'));
    await press();
    expect(screen.getByRole('alert').textContent).toBe('The change was not saved. Try again.');
    expect(part()).not.toContainElement(screen.getByRole('alert'));
    expect(done()).toBe('Disconnected 9 AI apps for 8 people.');
  });
});
