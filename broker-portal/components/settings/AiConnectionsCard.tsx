'use client';

/**
 * The two AI app connections cards on organization settings. The second, in every plan, ends every connection of the brokerage
 * (BACKLOG-4305, components/settings/AiDisconnectPart.tsx). Above it, the brokerage switch (BACKLOG-4297): off means nobody in the
 * brokerage can use an AI app with Keepr. While one of the two is at work the other waits.
 * The switch card has the pattern of AiTeamToolsCard, with these differences:
 *   - an admin and an IT admin both change it, so there is no read-only form; the page passes a state to no one else
 *   - the switch is shown when the plan includes it OR it is off, so a brokerage that is off can always turn itself
 *     back on. Decided when the card is mounted: turning it on without the plan does not make the switch vanish under
 *     the person's hand; it then shows on, and cannot be turned off again. Without the switch, and when it could not be
 *     read (initial null), there is only the second card
 *   - turning it off asks first, in the page, with Cancel as the filled button; turning it on does not
 *
 * The second switch of the switch card: whether AI apps can make changes (off: they can only read). The same pattern, with:
 *   - shown only when it could be read (`changes`), and by the same rule: the plan includes it OR it is off
 *   - the switch card is there also while changes are off, so a brokerage that turned them off and then lost the plan can
 *     always turn them back on
 *   - its question has the normal buttons
 *   - while connections are off it says so in a note, like AiTeamToolsCard, and can still be changed
 * While one of the two switches or the disconnect card is at work the others wait.
 *
 * No optimistic flip: a change disables the switch until the action answers, and the card then shows the database's read
 * (lib/actions/aiConnections.ts reads the switch back after writing it). A refused or failed change leaves the previous
 * state and says so; a refusal because of the plan shows the state read after it. Never rendered in a support session.
 */

import { useState } from 'react';
import { Alert, Card, CardContent, CardHeader } from '@keepr/design-system';
import { ConfirmationDialog } from '@keepr/ui';
import { useImpersonation } from '@/components/providers/ImpersonationProvider';
import { setAiChangesEnabled, setAiConnectionsEnabled } from '@/lib/actions/aiConnections';
import type { AiChangesState } from '@/lib/aiApps/changesSwitch';
import type { AiConnectionsState } from '@/lib/aiApps/connectionsSwitch';
import { AiDisconnectPart } from './AiDisconnectPart';
import { SwitchButton } from './SwitchButton';
import { SWITCH_TEXT } from '@/lib/aiApps/switchTexts';
import { SAVED_UNCONFIRMED } from '@/lib/aiApps/teamToolsSwitch';
import { formatAuditDate } from '@/lib/checklists/audit';
import { PROVIDER_SHORT_NAMES } from '@/lib/mcp/account/messages';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';

const TITLE = PENDING_WORDING.ai_conn_switch_title.text;
/** The line under the title and the body of the question are this one text. {list}: the AI apps Keepr supports. */
const LINE_TEMPLATE = PENDING_WORDING.ai_conn_switch_line.text;
const ASK_TITLE = PENDING_WORDING.ai_conn_switch_off_title.text;
const ASK_CONFIRM = PENDING_WORDING.ai_conn_switch_off_confirm.text;
const NOT_IN_PLAN = PENDING_WORDING.ai_conn_switch_not_in_plan.text;

const CHANGES_TITLE = PENDING_WORDING.changes_switch_title.text;
/** The line under the title and the body of the question. */
const CHANGES_LINE = PENDING_WORDING.changes_switch_line.text;
const CHANGES_ASK_TITLE = PENDING_WORDING.changes_switch_off_title.text;
const CHANGES_ASK_CONFIRM = PENDING_WORDING.changes_switch_off_confirm.text;
const CHANGES_CONNECTIONS_OFF_NOTE = PENDING_WORDING.changes_switch_connections_off.text;
const CHANGES_NOT_IN_PLAN = PENDING_WORDING.changes_switch_not_in_plan.text;

export function AiConnectionsCard({
  initial,
  changes = null,
  onEnabledChange,
}: {
  /** The switch as the page read it; null when it could not be read. */
  initial: AiConnectionsState | null;
  /** The second switch as the page read it; null when it could not be read: the card is then as it is without one. */
  changes?: AiChangesState | null;
  /** Called with the switch's value each time a change answers with the state read from the database. */
  onEnabledChange?: (_enabled: boolean) => void;
}) {
  const { isImpersonating } = useImpersonation();
  // decided when the card is mounted, see above
  const [first] = useState(initial);
  const [firstChanges] = useState(changes);
  if (isImpersonating) return null;
  if (first && (first.planAllows || !first.enabled || firstChanges?.enabled === false)) {
    const second = firstChanges && (firstChanges.planAllows || !firstChanges.enabled) ? firstChanges : null;
    return <SwitchCard initial={first} changes={second} onEnabledChange={onEnabledChange} />;
  }
  return <AiDisconnectPart switchOn={first?.enabled === true} />;
}

type Failure = null | 'failed' | 'unconfirmed' | 'plan';

/** One brokerage switch: what the database holds, the question before turning it off, saving, and why a change was refused. */
function useBrokerageSwitch(
  initial: AiConnectionsState,
  save: typeof setAiConnectionsEnabled,
  { onState, onBusyChange }: { onState?: (_enabled: boolean) => void; onBusyChange?: (_busy: boolean) => void } = {},
) {
  const [state, setState] = useState<AiConnectionsState>(initial);
  const [asking, setAsking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState<Failure>(null);

  async function change(enabled: boolean) {
    setAsking(false);
    setSaving(true);
    onBusyChange?.(true);
    setFailed(null);
    try {
      const res = await save(enabled);
      if (res.state) {
        setState(res.state);
        onState?.(res.state.enabled);
      }
      if (!res.ok) setFailed(res.error === SAVED_UNCONFIRMED ? 'unconfirmed' : res.error === 'not_in_plan' ? 'plan' : 'failed');
    } catch {
      setFailed('failed');
    } finally {
      setSaving(false);
      onBusyChange?.(false);
    }
  }

  return {
    state,
    asking,
    saving,
    failed,
    /** On without the plan: it cannot be turned off. */
    locked: state.enabled && !state.planAllows,
    press: () => (state.enabled ? setAsking(true) : void change(true)),
    confirmOff: () => void change(false),
    cancel: () => setAsking(false),
  };
}
type BrokerageSwitch = ReturnType<typeof useBrokerageSwitch>;

/** The title and the switch, in one row. `id` starts the test ids. */
function TitleRow({ of, id, title, heading: Heading, disabled }: { of: BrokerageSwitch; id: string; title: string; heading: 'h2' | 'h3'; disabled: boolean }) {
  return (
    <div className="flex items-center justify-between gap-4" data-testid={`${id}-header-row`}>
      <Heading className="min-w-0 text-lg font-semibold text-gray-900">{title}</Heading>
      <div className="flex flex-shrink-0 items-center gap-2">
        {/* Always mounted, so screen readers announce the text when it appears. */}
        <span className="text-sm text-gray-500" aria-live="polite" data-testid={`${id}-saving`}>
          {of.saving ? SWITCH_TEXT.saving : ''}
        </span>
        <SwitchButton on={of.state.enabled} disabled={disabled || of.saving || of.locked} busy={of.saving} label={title} onClick={of.press} testId={`${id}-switch`} />
      </div>
    </div>
  );
}

const hasStatus = ({ state, failed }: BrokerageSwitch) => Boolean((state.changedBy && state.changedAt) || failed);

/** Who changed it last, and why a change was not made. */
function Status({ of: { state, failed }, id, notInPlan }: { of: BrokerageSwitch; id: string; notInPlan: string }) {
  return (
    <div className="space-y-1">
      {state.changedBy && state.changedAt && (
        <p className="text-sm text-gray-700" data-testid={`${id}-last-change`}>
          {SWITCH_TEXT.lastChange.replace('{who}', state.changedBy).replace('{when}', formatAuditDate(state.changedAt))}
        </p>
      )}
      {failed && (
        <p className="text-sm text-red-600" role="alert">
          {failed === 'unconfirmed' ? SWITCH_TEXT.unconfirmed : failed === 'plan' ? notInPlan : SWITCH_TEXT.failed}
        </p>
      )}
    </div>
  );
}

/** The switch card, and the disconnect card below it: siblings, so the page spaces them like its other cards. */
function SwitchCard({
  initial,
  changes,
  onEnabledChange,
}: {
  initial: AiConnectionsState;
  changes: AiChangesState | null;
  onEnabledChange?: (_enabled: boolean) => void;
}) {
  const connections = useBrokerageSwitch(initial, setAiConnectionsEnabled, { onState: onEnabledChange });
  // the second switch, or the disconnect card, is at work
  const [changing, setChanging] = useState(false);
  const [ending, setEnding] = useState(false);

  const line = LINE_TEMPLATE.replace('{list}', Object.values(PROVIDER_SHORT_NAMES).join(', '));
  const status = hasStatus(connections);
  const hasBody = status || changes !== null;

  return (
    <>
      <Card padding="none">
        {/* w-full: the header row spans the card whatever the length of the line under it. With nothing under the
            header there is no body, and no divider. */}
        <CardHeader className={hasBody ? '[&>div]:w-full' : 'border-b-0 [&>div]:w-full'}>
          <TitleRow of={connections} id="ai-connections" title={TITLE} heading="h2" disabled={changing || ending} />
          <p className="mt-1 text-sm text-gray-500">{line}</p>
        </CardHeader>
        {hasBody && (
          <CardContent>
            {status && <Status of={connections} id="ai-connections" notInPlan={NOT_IN_PLAN} />}
            {changes && (
              <div className={status ? 'mt-4 border-t border-gray-200 pt-4' : ''} data-testid="ai-changes-row">
                <ChangesRow initial={changes} connectionsOff={!connections.state.enabled} blocked={connections.saving || ending} onBusyChange={setChanging} />
              </div>
            )}
          </CardContent>
        )}
        <ConfirmationDialog
          open={connections.asking}
          title={ASK_TITLE}
          description={line}
          confirmLabel={ASK_CONFIRM}
          emphasizeCancel
          onConfirm={connections.confirmOff}
          onCancel={connections.cancel}
        />
      </Card>
      <AiDisconnectPart switchOn={connections.state.enabled} blocked={connections.saving || changing} onBusyChange={setEnding} />
    </>
  );
}

/** The second switch: whether AI apps can make changes. */
function ChangesRow({
  initial,
  connectionsOff,
  blocked,
  onBusyChange,
}: {
  initial: AiChangesState;
  /** Shows a note; changes nothing else. */
  connectionsOff: boolean;
  blocked: boolean;
  onBusyChange: (_busy: boolean) => void;
}) {
  const changes = useBrokerageSwitch(initial, setAiChangesEnabled, { onBusyChange });
  return (
    <>
      <TitleRow of={changes} id="ai-changes" title={CHANGES_TITLE} heading="h3" disabled={blocked} />
      <p className="mt-1 text-sm text-gray-500">{CHANGES_LINE}</p>
      {connectionsOff && (
        <Alert variant="info" className="mt-3">
          {CHANGES_CONNECTIONS_OFF_NOTE}
        </Alert>
      )}
      {hasStatus(changes) && (
        <div className="mt-2">
          <Status of={changes} id="ai-changes" notInPlan={CHANGES_NOT_IN_PLAN} />
        </div>
      )}
      <ConfirmationDialog
        open={changes.asking}
        title={CHANGES_ASK_TITLE}
        description={CHANGES_LINE}
        confirmLabel={CHANGES_ASK_CONFIRM}
        onConfirm={changes.confirmOff}
        onCancel={changes.cancel}
      />
    </>
  );
}
