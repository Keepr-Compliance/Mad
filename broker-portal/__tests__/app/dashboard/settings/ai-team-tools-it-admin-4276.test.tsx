/**
 * BACKLOG-4276 q27: IT admins see the brokerage's AI tools switch card read-only (on/off, who changed it, when).
 *
 *   - the settings client, as the page builds it for an IT admin (aiTeamToolsCanChange false): the card with the
 *     approved title, line and last-change line, the switch showing the state, disabled, and a click calls nothing
 *   - for an admin (aiTeamToolsCanChange true) the same card is operable (unchanged)
 *   - without the flag the card is read-only (fail closed)
 *   - narrow and wide: one layout, no width class hides the switch or the last-change line
 *
 * No new wording: every text on the card is an approved TEAM-S entry.
 */

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';

jest.mock('@/components/providers/ImpersonationProvider', () => ({
  useImpersonation: () => ({ isImpersonating: false }),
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
import type { AiTeamToolsState } from '@/lib/aiApps/teamToolsSwitch';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';
import type { OrgSettingsFeatureView } from '@/lib/org-settings-access';

const FEATURES: OrgSettingsFeatureView = {
  retention: { policy: 'hidden', unlockLabel: null },
  scim: { policy: 'hidden', unlockLabel: null },
  jit: { policy: 'hidden', unlockLabel: null },
};
const ON: AiTeamToolsState = { enabled: true, planAllows: true, changedBy: 'Casey Can', changedAt: '2026-12-20T14:55:16.976703+00:00' };
const OFF: AiTeamToolsState = { enabled: false, planAllows: true, changedBy: 'Morgan Moved', changedAt: '2026-12-21T09:00:00Z' };
const TITLE = PENDING_WORDING.ai_team_switch_title.text;

beforeEach(() => {
  mockSet.mockReset();
  mockSet.mockResolvedValue({ ok: true, state: OFF });
});

describe('IT admin: the card is read-only', () => {
  it('on: title, line, state and last change; the switch is disabled and a click calls nothing', async () => {
    render(<OrgSettingsClient features={FEATURES} aiTeamTools={ON} aiTeamToolsCanChange={false} />);
    expect(await screen.findByRole('heading', { name: TITLE })).toBeInTheDocument();
    expect(screen.getByText(PENDING_WORDING.ai_team_switch_line.text)).toBeInTheDocument();
    expect(screen.getByTestId('ai-team-tools-last-change')).toHaveTextContent('Last changed by Casey Can on Dec 20, 2026.');
    const sw = screen.getByRole('switch', { name: TITLE });
    expect(sw).toHaveAttribute('aria-checked', 'true');
    expect(sw).toBeDisabled();
    expect(sw).toHaveAttribute('aria-readonly', 'true');
    // the same look as the settings page's other switches when they cannot be changed (the JIT switch in a support session)
    expect(sw.className.split(/\s+/)).toEqual(expect.arrayContaining(['disabled:opacity-50', 'disabled:cursor-not-allowed']));
    expect(sw.className.split(/\s+/)).not.toContain('cursor-pointer');
    await userEvent.click(sw);
    expect(mockSet).not.toHaveBeenCalled();
    expect(sw).toHaveAttribute('aria-checked', 'true');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('off: the switch shows off, still disabled, with the last change', async () => {
    render(<OrgSettingsClient features={FEATURES} aiTeamTools={OFF} aiTeamToolsCanChange={false} />);
    const sw = await screen.findByRole('switch', { name: TITLE });
    expect(sw).toHaveAttribute('aria-checked', 'false');
    expect(sw).toBeDisabled();
    expect(screen.getByTestId('ai-team-tools-last-change')).toHaveTextContent('Last changed by Morgan Moved on Dec 21, 2026.');
  });

  it('a click dispatched on the element directly (not through the disabled attribute) still calls nothing', () => {
    render(<AiTeamToolsCard initial={ON} canChange={false} />);
    const sw = screen.getByRole('switch', { name: TITLE });
    sw.removeAttribute('disabled');
    sw.click();
    expect(mockSet).not.toHaveBeenCalled();
  });

  it('no flag at all: read-only (fail closed)', () => {
    render(<AiTeamToolsCard initial={ON} />);
    expect(screen.getByRole('switch', { name: TITLE })).toBeDisabled();
  });

  it('the plan does not include it: no card for an IT admin either', () => {
    const { container } = render(<AiTeamToolsCard initial={{ ...ON, planAllows: false }} canChange={false} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe('admin: the card is operable (unchanged)', () => {
  it('enabled, no aria-readonly, a click calls the action', async () => {
    render(<OrgSettingsClient features={FEATURES} aiTeamTools={ON} aiTeamToolsCanChange />);
    const sw = await screen.findByRole('switch', { name: TITLE });
    expect(sw).toBeEnabled();
    expect(sw).not.toHaveAttribute('aria-readonly');
    expect(sw.className.split(/\s+/)).toContain('cursor-pointer');
    await userEvent.click(sw);
    expect(mockSet).toHaveBeenCalledWith(false);
  });
});

describe('narrow and wide', () => {
  it.each([
    ['IT admin', false],
    ['admin', true],
  ])('%s: one row for both widths; no width class hides the switch or the last-change line', (_who, canChange) => {
    render(<AiTeamToolsCard initial={ON} canChange={canChange} />);
    const sw = screen.getByRole('switch', { name: TITLE });
    const line = screen.getByTestId('ai-team-tools-last-change');
    const row = sw.parentElement as HTMLElement;
    expect(row.className.split(/\s+/)).toEqual(expect.arrayContaining(['flex', 'items-center', 'justify-between']));
    expect(sw.className.split(/\s+/)).toContain('flex-shrink-0');
    const hiding = /^(max-|min-)?(sm|md|lg|xl):hidden$|^hidden$/;
    for (const el of [sw, line, row, line.parentElement as HTMLElement]) {
      expect(el.className.split(/\s+/).filter((c) => hiding.test(c))).toEqual([]);
    }
  });
});
