'use client';

/**
 * The brokerage switch for AI team tools (BACKLOG-4276 PR-4), on organization settings. The page passes a state for
 * role 'admin' and 'it_admin' only, and OrgSettingsClient renders nothing during a support session. The card also
 * refuses to render during one, in case it is mounted elsewhere.
 *
 * canChange (q27): true for an admin only, set server-side; false by default. When false (an IT admin) the card shows
 * the same title, line, state and last change, and the switch is disabled with no click handler: nothing on the card
 * can call the action (which refuses an IT admin anyway, as does the database setter).
 *
 * No optimistic flip: a click disables the switch until the action answers, and the card then shows the database's
 * read (lib/actions/aiTeamTools.ts reads the switch back after writing it). A refused or failed change leaves the
 * previous state and says so. While the action runs, the card says it is saving.
 *
 * The plan: when it does not include ai_team_tools, the card renders nothing (BACKLOG-4276 follow-up).
 */

import { useState } from 'react';
import { Alert, Card, CardContent, CardHeader } from '@keepr/design-system';
import { useImpersonation } from '@/components/providers/ImpersonationProvider';
import { setAiTeamToolsEnabled } from '@/lib/actions/aiTeamTools';
import { SWITCH_TEXT } from '@/lib/aiApps/switchTexts';
import { SAVED_UNCONFIRMED, type AiTeamToolsState } from '@/lib/aiApps/teamToolsSwitch';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';

const TITLE = PENDING_WORDING.ai_team_switch_title.text;
const LINE = PENDING_WORDING.ai_team_switch_line.text;
const CONNECTIONS_OFF_NOTE = PENDING_WORDING.ai_conn_team_tools_note.text;
const { lastChange: LAST_CHANGE, unconfirmed: UNCONFIRMED, failed: FAILED, saving: SAVING } = SWITCH_TEXT;

/** Date only, in UTC, so the server render and the browser render match. */
function formatDay(at: string): string {
  return new Date(at).toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' });
}

export function AiTeamToolsCard({
  initial,
  canChange = false,
  connectionsOff = false,
}: {
  initial: AiTeamToolsState;
  canChange?: boolean;
  /** True only when the AI app connections switch is known to be off. Shows a note; changes nothing else. */
  connectionsOff?: boolean;
}) {
  const { isImpersonating } = useImpersonation();
  const [state, setState] = useState<AiTeamToolsState>(initial);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState<null | 'failed' | 'unconfirmed'>(null);

  if (isImpersonating) return null;
  // The plan does not allow the feature: no card at all (no admin sees unapproved text or a dead switch).
  if (!state.planAllows) return null;

  const disabled = saving || !canChange;

  async function toggle() {
    if (!canChange) return;
    setSaving(true);
    setFailed(null);
    try {
      const res = await setAiTeamToolsEnabled(!state.enabled);
      if (res.ok) setState(res.state);
      else setFailed(res.error === SAVED_UNCONFIRMED ? 'unconfirmed' : 'failed');
    } catch {
      setFailed('failed');
    } finally {
      setSaving(false);
    }
  }

  const hasBody = Boolean((state.changedBy && state.changedAt) || failed);

  return (
    <Card padding="none" data-testid="ai-team-tools-card">
      {/* w-full: the header row spans the card whatever the length of the line under it. With nothing under the
          header there is no body, and no divider. */}
      <CardHeader className={hasBody ? '[&>div]:w-full' : 'border-b-0 [&>div]:w-full'}>
        <div className="flex items-center justify-between gap-4" data-testid="ai-team-tools-header-row">
          <h2 className="min-w-0 text-lg font-semibold text-gray-900">{TITLE}</h2>
          <div className="flex flex-shrink-0 items-center gap-2">
            {/* Always mounted, so screen readers announce the text when it appears. */}
            <span className="text-sm text-gray-500" aria-live="polite" data-testid="ai-team-tools-saving">
              {saving ? SAVING : ''}
            </span>
            <button
              type="button"
              onClick={canChange ? toggle : undefined}
              disabled={disabled}
              className={`relative inline-flex h-6 w-11 flex-shrink-0 rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-primary-500 focus:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 ${
                canChange ? 'cursor-pointer' : ''
              } ${state.enabled ? 'bg-primary-600' : 'bg-gray-200'}`}
              role="switch"
              aria-checked={state.enabled}
              aria-readonly={canChange ? undefined : true}
              aria-busy={saving}
              aria-label={TITLE}
              data-testid="ai-team-tools-switch"
            >
              <span
                className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                  state.enabled ? 'translate-x-5' : 'translate-x-0'
                }`}
              />
            </button>
          </div>
        </div>
        <p className="mt-1 text-sm text-gray-500">{LINE}</p>
        {connectionsOff && (
          <Alert variant="info" className="mt-3">
            {CONNECTIONS_OFF_NOTE}
          </Alert>
        )}
      </CardHeader>
      {hasBody && (
        <CardContent>
          <div className="space-y-1">
            {state.changedBy && state.changedAt && (
              <p className="text-sm text-gray-700" data-testid="ai-team-tools-last-change">
                {LAST_CHANGE.replace('{who}', state.changedBy).replace('{when}', formatDay(state.changedAt))}
              </p>
            )}
            {failed && (
              <p className="text-sm text-red-600" role="alert">
                {failed === 'unconfirmed' ? UNCONFIRMED : FAILED}
              </p>
            )}
          </div>
        </CardContent>
      )}
    </Card>
  );
}
