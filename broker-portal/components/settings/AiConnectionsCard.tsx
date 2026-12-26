'use client';

/**
 * The AI app connections card on organization settings. Its last part, in every plan, ends every connection of the brokerage
 * (BACKLOG-4305, components/settings/AiDisconnectPart.tsx). Above it, the brokerage switch (BACKLOG-4297): off means nobody in the
 * brokerage can use an AI app with Keepr. The pattern of AiTeamToolsCard, with these differences:
 *   - an admin and an IT admin both change it, so there is no read-only form; the page passes a state to no one else
 *   - the switch is shown when the plan includes it OR it is off, so a brokerage that is off can always turn itself
 *     back on. Decided when the card is mounted: turning it on without the plan does not make the switch vanish under
 *     the person's hand; it then shows on, and cannot be turned off again. Without the switch, and when it could not be
 *     read (initial null), the card has another title and the disconnect part only
 *   - turning it off asks first, in the page; turning it on does not
 *
 * No optimistic flip: a change disables the switch until the action answers, and the card then shows the database's read
 * (lib/actions/aiConnections.ts reads the switch back after writing it). A refused or failed change leaves the previous
 * state and says so; a refusal because of the plan shows the state read after it. Never rendered in a support session.
 */

import { useState } from 'react';
import { Card, CardContent, CardHeader } from '@keepr/design-system';
import { ConfirmationDialog } from '@keepr/ui';
import { useImpersonation } from '@/components/providers/ImpersonationProvider';
import { setAiConnectionsEnabled } from '@/lib/actions/aiConnections';
import type { AiConnectionsState } from '@/lib/aiApps/connectionsSwitch';
import { AiDisconnectPart } from './AiDisconnectPart';
import { SWITCH_TEXT } from '@/lib/aiApps/switchTexts';
import { SAVED_UNCONFIRMED } from '@/lib/aiApps/teamToolsSwitch';
import { formatAuditDate } from '@/lib/checklists/audit';
import { PROVIDER_SHORT_NAMES } from '@/lib/mcp/account/messages';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';

/** The card's title when it has no switch. */
const TITLE_WITHOUT_SWITCH = PENDING_WORDING.ai_disc_title.text;
const TITLE = PENDING_WORDING.ai_conn_switch_title.text;
/** The line under the title and the body of the question are this one text. {list}: the AI apps Keepr supports. */
const LINE_TEMPLATE = PENDING_WORDING.ai_conn_switch_line.text;
const ASK_TITLE = PENDING_WORDING.ai_conn_switch_off_title.text;
const ASK_CONFIRM = PENDING_WORDING.ai_conn_switch_off_confirm.text;
const NOT_IN_PLAN = PENDING_WORDING.ai_conn_switch_not_in_plan.text;

export function AiConnectionsCard({
  initial,
  onEnabledChange,
}: {
  /** The switch as the page read it; null when it could not be read. */
  initial: AiConnectionsState | null;
  /** Called with the switch's value each time a change answers with the state read from the database. */
  onEnabledChange?: (_enabled: boolean) => void;
}) {
  const { isImpersonating } = useImpersonation();
  // decided when the card is mounted, see above
  const [first] = useState(initial);
  if (isImpersonating) return null;
  if (first && (first.planAllows || !first.enabled)) return <SwitchCard initial={first} onEnabledChange={onEnabledChange} />;
  return (
    <Card padding="none">
      <CardHeader className="border-b-0">
        <h2 className="text-lg font-semibold text-gray-900">{TITLE_WITHOUT_SWITCH}</h2>
      </CardHeader>
      <AiDisconnectPart switchOn={first?.enabled === true} />
    </Card>
  );
}

function SwitchCard({ initial, onEnabledChange }: { initial: AiConnectionsState; onEnabledChange?: (_enabled: boolean) => void }) {
  const [state, setState] = useState<AiConnectionsState>(initial);
  const [asking, setAsking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState<null | 'failed' | 'unconfirmed' | 'plan'>(null);
  // the disconnect part is at work
  const [ending, setEnding] = useState(false);

  const disabled = saving || ending || (state.enabled && !state.planAllows);

  const line = LINE_TEMPLATE.replace('{list}', Object.values(PROVIDER_SHORT_NAMES).join(', '));

  async function change(enabled: boolean) {
    setAsking(false);
    setSaving(true);
    setFailed(null);
    try {
      const res = await setAiConnectionsEnabled(enabled);
      if (res.state) {
        setState(res.state);
        onEnabledChange?.(res.state.enabled);
      }
      if (!res.ok) setFailed(res.error === SAVED_UNCONFIRMED ? 'unconfirmed' : res.error === 'not_in_plan' ? 'plan' : 'failed');
    } catch {
      setFailed('failed');
    } finally {
      setSaving(false);
    }
  }

  const hasBody = Boolean((state.changedBy && state.changedAt) || failed);

  return (
    <Card padding="none">
      {/* w-full: the header row spans the card whatever the length of the line under it. With nothing under the
          header there is no body, and no divider. */}
      <CardHeader className={hasBody ? '[&>div]:w-full' : 'border-b-0 [&>div]:w-full'}>
        <div className="flex items-center justify-between gap-4" data-testid="ai-connections-header-row">
          <h2 className="min-w-0 text-lg font-semibold text-gray-900">{TITLE}</h2>
          <div className="flex flex-shrink-0 items-center gap-2">
            {/* Always mounted, so screen readers announce the text when it appears. */}
            <span className="text-sm text-gray-500" aria-live="polite" data-testid="ai-connections-saving">
              {saving ? SWITCH_TEXT.saving : ''}
            </span>
            <button
              type="button"
              onClick={() => (state.enabled ? setAsking(true) : void change(true))}
              disabled={disabled}
              className={`relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-primary-500 focus:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 ${
                state.enabled ? 'bg-primary-600' : 'bg-gray-200'
              }`}
              role="switch"
              aria-checked={state.enabled}
              aria-busy={saving}
              aria-label={TITLE}
              data-testid="ai-connections-switch"
            >
              <span
                className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                  state.enabled ? 'translate-x-5' : 'translate-x-0'
                }`}
              />
            </button>
          </div>
        </div>
        <p className="mt-1 text-sm text-gray-500">{line}</p>
      </CardHeader>
      {hasBody && (
        <CardContent>
          <div className="space-y-1">
            {state.changedBy && state.changedAt && (
              <p className="text-sm text-gray-700" data-testid="ai-connections-last-change">
                {SWITCH_TEXT.lastChange.replace('{who}', state.changedBy).replace('{when}', formatAuditDate(state.changedAt))}
              </p>
            )}
            {failed && (
              <p className="text-sm text-red-600" role="alert">
                {failed === 'unconfirmed' ? SWITCH_TEXT.unconfirmed : failed === 'plan' ? NOT_IN_PLAN : SWITCH_TEXT.failed}
              </p>
            )}
          </div>
        </CardContent>
      )}
      <AiDisconnectPart switchOn={state.enabled} blocked={saving} onBusyChange={setEnding} />
      <ConfirmationDialog
        open={asking}
        title={ASK_TITLE}
        description={line}
        confirmLabel={ASK_CONFIRM}
        onConfirm={() => void change(false)}
        onCancel={() => setAsking(false)}
      />
    </Card>
  );
}
