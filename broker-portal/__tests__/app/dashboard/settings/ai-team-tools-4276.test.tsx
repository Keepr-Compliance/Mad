/**
 * BACKLOG-4276 PR-4: the brokerage switch card for AI team tools (organization settings).
 *
 *   - the card: switch, line, who/when, the plan note; hidden during a support session; no optimistic flip (the card
 *     shows the action's answer, which is the database's read after the write); a failed change says so; while the
 *     change is being saved the card says so and the switch is disabled and busy
 *   - the page: reads the state for role 'admin' (can change it) and 'it_admin' (read-only, q27); see
 *     ai-team-tools-access-4276.test.tsx and ai-team-tools-it-admin-4276.test.tsx
 *   - the action: refuses a support session and every role but admin before any database call; the organization comes
 *     from the server, never from the browser
 *   - the parser: only the getter's exact answer is a state (a refusal or any other rpc's answer is "no card")
 *
 * The getter answer below is TRANSCRIBED from get_org_ai_team_tools's RETURN (migration 20261220180000, keys ok,
 * team_tools_enabled, plan_allows, updated_by, updated_at; refusals ok + error). No database has run it yet.
 */

import { render, screen, waitFor, act } from '@testing-library/react';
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
jest.mock('@/lib/actions/aiTeamTools', () => ({
  setAiTeamToolsEnabled: (enabled: boolean) => mockSet(enabled),
}));

import OrgSettingsClient from '@/app/dashboard/settings/OrgSettingsClient';
import { AiTeamToolsCard } from '@/components/settings/AiTeamToolsCard';
import { parseGetterAnswer, readAiTeamToolsState, writeAiTeamTools, SAVED_UNCONFIRMED, type AiTeamToolsState } from '@/lib/aiApps/teamToolsSwitch';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';
import type { OrgSettingsFeatureView } from '@/lib/org-settings-access';

const FEATURES: OrgSettingsFeatureView = {
  retention: { policy: 'hidden', unlockLabel: null },
  scim: { policy: 'hidden', unlockLabel: null },
  jit: { policy: 'hidden', unlockLabel: null },
};
const ON: AiTeamToolsState = { enabled: true, planAllows: true, changedBy: 'Casey Can', changedAt: '2026-12-20T14:55:16.976703+00:00' };
const OFF: AiTeamToolsState = { enabled: false, planAllows: true, changedBy: null, changedAt: null };
const TITLE = PENDING_WORDING.ai_team_switch_title.text;
const SAVING = PENDING_WORDING.ai_team_switch_saving.text;

beforeEach(() => {
  mockImpersonating = false;
  mockSet.mockReset();
});

describe('the card', () => {
  it('shows the switch, the line and who changed it last (date in UTC)', async () => {
    render(<OrgSettingsClient features={FEATURES} aiTeamTools={ON} aiTeamToolsCanChange />);
    const sw = await screen.findByRole('switch', { name: TITLE });
    expect(sw).toHaveAttribute('aria-checked', 'true');
    expect(sw).toBeEnabled();
    expect(screen.getByText(PENDING_WORDING.ai_team_switch_line.text)).toBeInTheDocument();
    expect(screen.getByTestId('ai-team-tools-last-change')).toHaveTextContent('Last changed by Casey Can on Dec 20, 2026.');
  });

  it('the switch is in the header row with the title; the line and who changed it are below that row', () => {
    render(<AiTeamToolsCard initial={ON} canChange />);
    const row = screen.getByTestId('ai-team-tools-header-row');
    expect(row).toContainElement(screen.getByRole('heading', { name: TITLE }));
    expect(row).toContainElement(screen.getByRole('switch', { name: TITLE }));
    expect(row).not.toContainElement(screen.getByText(PENDING_WORDING.ai_team_switch_line.text));
    expect(row).not.toContainElement(screen.getByTestId('ai-team-tools-last-change'));
  });

  it('no state from the page (not an admin, refused, failed): no card', async () => {
    render(<OrgSettingsClient features={FEATURES} />);
    await screen.findByText('Manage your organization settings');
    expect(screen.queryByTestId('ai-team-tools-header-row')).toBeNull();
    expect(screen.queryByRole('switch', { name: TITLE })).toBeNull();
  });

  it('a support session: no card, on the page and when the card is mounted on its own', async () => {
    mockImpersonating = true;
    render(<OrgSettingsClient features={FEATURES} aiTeamTools={ON} />);
    await screen.findByText('Read-only during support session');
    expect(screen.queryByTestId('ai-team-tools-header-row')).toBeNull();
    const { container } = render(<AiTeamToolsCard initial={ON} />);
    expect(container).toBeEmptyDOMElement();
    expect(mockSet).not.toHaveBeenCalled();
  });

  it('the plan does not include it: no card at all, whether the switch is off or on', async () => {
    const { container, rerender } = render(<AiTeamToolsCard initial={{ ...OFF, planAllows: false }} />);
    expect(container).toBeEmptyDOMElement();
    expect(screen.queryByRole('switch')).toBeNull();
    rerender(<AiTeamToolsCard initial={{ ...ON, planAllows: false }} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('the plan allows it: the card and its switch are there', async () => {
    render(<AiTeamToolsCard initial={OFF} canChange />);
    expect(screen.getByText(TITLE)).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: TITLE })).toBeEnabled();
  });

  it('no optimistic flip: while the action runs the switch keeps the old value and is disabled; then it shows the answer', async () => {
    let resolve: (v: unknown) => void = () => {};
    mockSet.mockImplementation(() => new Promise((r) => (resolve = r)));
    render(<AiTeamToolsCard initial={OFF} canChange />);
    const sw = screen.getByRole('switch', { name: TITLE });
    await userEvent.click(sw);
    expect(mockSet).toHaveBeenCalledWith(true);
    expect(sw).toHaveAttribute('aria-checked', 'false');
    expect(sw).toBeDisabled();
    // the database answers OFF (someone else turned it off meanwhile): the card shows the database, not the click
    await act(async () => resolve({ ok: true, state: { ...OFF, changedBy: 'Morgan Moved', changedAt: '2026-12-21T09:00:00Z' } }));
    await waitFor(() => expect(sw).toBeEnabled());
    expect(sw).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByTestId('ai-team-tools-last-change')).toHaveTextContent('Last changed by Morgan Moved on Dec 21, 2026.');
  });

  it('while saving: says so in a polite live region, switch disabled and busy; afterwards the text is gone', async () => {
    let resolve: (v: unknown) => void = () => {};
    mockSet.mockImplementation(() => new Promise((r) => (resolve = r)));
    render(<AiTeamToolsCard initial={OFF} canChange />);
    const sw = screen.getByRole('switch', { name: TITLE });
    const region = screen.getByTestId('ai-team-tools-saving');
    expect(region).toHaveAttribute('aria-live', 'polite');
    expect(region).toBeEmptyDOMElement();
    expect(sw).toHaveAttribute('aria-busy', 'false');
    await userEvent.click(sw);
    expect(screen.getByText(SAVING)).toBe(region);
    expect(sw).toBeDisabled();
    expect(sw).toHaveAttribute('aria-busy', 'true');
    await userEvent.click(sw);
    expect(mockSet).toHaveBeenCalledTimes(1);
    await act(async () => resolve({ ok: true, state: ON }));
    expect(screen.queryByText(SAVING)).toBeNull();
    expect(sw).toBeEnabled();
    expect(sw).toHaveAttribute('aria-busy', 'false');
    expect(sw).toHaveAttribute('aria-checked', 'true');
  });

  it.each([
    ['refused', (s: { resolve: (v: unknown) => void }) => s.resolve({ ok: false, error: 'not_allowed' })],
    ['thrown', (s: { reject: (e: Error) => void }) => s.reject(new Error('boom'))],
  ])('a %s change: the saving text goes and the failure text shows', async (_w, finish) => {
    const settle = { resolve: (_v: unknown) => {}, reject: (_e: Error) => {} };
    mockSet.mockImplementation(
      () =>
        new Promise((resolve, reject) => {
          settle.resolve = resolve;
          settle.reject = reject;
        })
    );
    render(<AiTeamToolsCard initial={ON} canChange />);
    const sw = screen.getByRole('switch', { name: TITLE });
    await userEvent.click(sw);
    expect(screen.getByText(SAVING)).toBeInTheDocument();
    await act(async () => finish(settle));
    expect(screen.queryByText(SAVING)).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent(PENDING_WORDING.ai_team_switch_failed.text);
    expect(sw).toHaveAttribute('aria-busy', 'false');
    expect(sw).toHaveAttribute('aria-checked', 'true');
  });

  it('a refused change keeps the previous state and says it was not saved', async () => {
    mockSet.mockResolvedValue({ ok: false, error: 'not_allowed' });
    render(<AiTeamToolsCard initial={ON} canChange />);
    const sw = screen.getByRole('switch', { name: TITLE });
    await userEvent.click(sw);
    expect(await screen.findByRole('alert')).toHaveTextContent(PENDING_WORDING.ai_team_switch_failed.text);
    expect(sw).toHaveAttribute('aria-checked', 'true');
  });

  it('saved but the new state could not be read back: says so (not "not saved") and keeps the previous state', async () => {
    mockSet.mockResolvedValue({ ok: false, error: SAVED_UNCONFIRMED });
    render(<AiTeamToolsCard initial={ON} canChange />);
    const sw = screen.getByRole('switch', { name: TITLE });
    await userEvent.click(sw);
    expect(await screen.findByRole('alert')).toHaveTextContent(PENDING_WORDING.ai_team_switch_unconfirmed.text);
    expect(screen.getByRole('alert')).not.toHaveTextContent(PENDING_WORDING.ai_team_switch_failed.text);
    expect(screen.queryByText(SAVING)).toBeNull();
    expect(sw).toHaveAttribute('aria-checked', 'true');
  });
});

describe('the getter answer', () => {
  const ANSWER = {
    ok: true,
    team_tools_enabled: true,
    plan_allows: true,
    updated_by: '00000000-0000-4000-8000-000000000001', // pii-allow-uuid: invented, not from any live row
    updated_at: '2026-12-20T14:55:16.976703+00:00',
  };
  it('the exact getter answer is a state', () => {
    expect(parseGetterAnswer(ANSWER)).toEqual({ enabled: true, planAllows: true, updatedBy: ANSWER.updated_by, updatedAt: ANSWER.updated_at });
    expect(parseGetterAnswer({ ...ANSWER, team_tools_enabled: false, updated_by: null, updated_at: null })).toEqual({
      enabled: false,
      planAllows: true,
      updatedBy: null,
      updatedAt: null,
    });
    // the person who changed it last was deleted (updated_by ON DELETE SET NULL): still a state, without a name
    expect(parseGetterAnswer({ ...ANSWER, updated_by: null })).toEqual({ enabled: true, planAllows: true, updatedBy: null, updatedAt: ANSWER.updated_at });
  });
  it.each([
    ['a refusal', { ok: false, error: 'not_allowed' }],
    ['a support-session refusal', { ok: false, error: 'impersonating' }],
    ['another rpc answer (the features object)', { scim_provisioning: { enabled: true } }],
    ['an extra key', { ...ANSWER, organization_id: 'x' }],
    ['a missing key', { ok: true, team_tools_enabled: true, plan_allows: true, updated_by: null }],
    ['a string flag', { ...ANSWER, team_tools_enabled: 'true' }],
    ['who without when', { ...ANSWER, updated_at: null }],
    ['null', null],
  ])('%s is not a state', (_w, v) => {
    expect(parseGetterAnswer(v)).toBeNull();
  });

  it('read: refused or erroring rpc -> null; a state resolves the name; the getter is called with the organization only', async () => {
    const rpc = jest.fn();
    const usersIn = jest.fn(async () => ({ data: [{ id: ANSWER.updated_by, email: 'd@example.test', display_name: 'Casey Can', first_name: null, last_name: null }], error: null }));
    const client = { rpc, from: () => ({ select: () => ({ in: usersIn }) }) };
    rpc.mockResolvedValueOnce({ data: { ok: false, error: 'not_allowed' }, error: null });
    expect(await readAiTeamToolsState(client, 'org-1')).toBeNull();
    rpc.mockResolvedValueOnce({ data: null, error: { message: 'boom' } });
    expect(await readAiTeamToolsState(client, 'org-1')).toBeNull();
    rpc.mockResolvedValueOnce({ data: ANSWER, error: null });
    expect(await readAiTeamToolsState(client, 'org-1')).toEqual({ enabled: true, planAllows: true, changedBy: 'Casey Can', changedAt: ANSWER.updated_at });
    expect(rpc).toHaveBeenLastCalledWith('get_org_ai_team_tools', { p_org: 'org-1' });
  });

  it('write: the setter, then the getter; a refused setter is an error and no read', async () => {
    const rpc = jest.fn();
    const client = { rpc, from: () => ({ select: () => ({ in: async () => ({ data: [], error: null }) }) }) };
    rpc.mockResolvedValueOnce({ data: { ok: false, error: 'not_allowed' }, error: null });
    expect(await writeAiTeamTools(client, 'org-1', true)).toEqual({ ok: false, error: 'not_allowed' });
    expect(rpc).toHaveBeenCalledTimes(1);
    rpc.mockReset();
    rpc.mockResolvedValueOnce({ data: { ok: true, team_tools_enabled: true }, error: null });
    rpc.mockResolvedValueOnce({ data: { ...ANSWER, team_tools_enabled: false }, error: null });
    const res = await writeAiTeamTools(client, 'org-1', true);
    expect(rpc.mock.calls).toEqual([
      ['set_org_ai_team_tools', { p_org: 'org-1', p_enabled: true }],
      ['get_org_ai_team_tools', { p_org: 'org-1' }],
    ]);
    // what the database read back, not what was asked for
    expect(res).toEqual({ ok: true, state: { enabled: false, planAllows: true, changedBy: 'a former member', changedAt: ANSWER.updated_at } });
    // the setter succeeded but the read-back fails (error, then a refusal): saved but unconfirmed, not "failed"
    rpc.mockReset();
    rpc.mockResolvedValueOnce({ data: { ok: true, team_tools_enabled: true }, error: null });
    rpc.mockResolvedValueOnce({ data: null, error: { message: 'boom' } });
    expect(await writeAiTeamTools(client, 'org-1', true)).toEqual({ ok: false, error: SAVED_UNCONFIRMED });
    rpc.mockReset();
    rpc.mockResolvedValueOnce({ data: { ok: true, team_tools_enabled: true }, error: null });
    rpc.mockResolvedValueOnce({ data: { ok: false, error: 'not_allowed' }, error: null });
    expect(await writeAiTeamTools(client, 'org-1', true)).toEqual({ ok: false, error: SAVED_UNCONFIRMED });
  });
});
