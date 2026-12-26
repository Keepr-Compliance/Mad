'use client';

/**
 * The card below the AI app connections switch (BACKLOG-4305): one button that ends every AI app connection of the brokerage,
 * after a question in the page. Rendered by AiConnectionsCard.tsx, for whoever it is shown to (an admin or IT admin), in every plan.
 *
 * It has its own busy state and its own answer line, apart from the switch above it: ending connections does not change the
 * switch. While one of the two is at work the other waits. One call per confirmed question.
 *
 * What the line says is what the action answered (lib/aiApps/disconnectEveryone.ts); an answer that never came, or that is
 * none of the known ones, is "could not confirm", never a success.
 */

import { useRef, useState } from 'react';
import { Button, Card, CardContent, CardHeader } from '@keepr/design-system';
import { ConfirmationDialog } from '@keepr/ui';
import { disconnectOrgAiApps } from '@/lib/actions/aiConnections';
import type { DisconnectResult } from '@/lib/aiApps/disconnectEveryone';
import { SWITCH_TEXT } from '@/lib/aiApps/switchTexts';
import { PENDING_WORDING } from '@/lib/wording/pendingWording';

const TITLE = PENDING_WORDING.ai_disc_card_title.text;
const TEXT_ON = PENDING_WORDING.ai_disc_line.text;
const TEXT_OFF = PENDING_WORDING.ai_disc_line_off.text;
const BUTTON = PENDING_WORDING.ai_disc_button.text;
const ASK_TITLE = PENDING_WORDING.ai_disc_ask_title.text;
const ASK_ON = PENDING_WORDING.ai_disc_ask_line.text;
const ASK_OFF = PENDING_WORDING.ai_disc_ask_line_off.text;
const ASK_CONFIRM = PENDING_WORDING.ai_disc_ask_confirm.text;
const DONE = PENDING_WORDING.ai_disc_done;
const DONE_ONE_PERSON = PENDING_WORDING.ai_disc_done_one_person.text;
const DONE_NONE = PENDING_WORDING.ai_disc_done_none.text;
const FAILED = {
  not_done: PENDING_WORDING.ai_disc_not_done.text,
  rate_limited: PENDING_WORDING.ai_disc_rate_limited.text,
  unavailable: PENDING_WORDING.ai_disc_unconfirmed.text,
  unconfirmed: PENDING_WORDING.ai_disc_unconfirmed_mail.text,
} as const;

/**
 * On a phone the button can be exactly where "Disconnect all" appears (measured at 375 px), so the second half of a double
 * click or double tap would confirm a question nobody read. Presses this soon after the question opens are ignored; it stays open.
 */
export const DOUBLE_PRESS_MS = 500;

function doneText(disconnected: number, people: number): string {
  if (disconnected === 0) return DONE_NONE;
  const form = people > 1 ? DONE.text : disconnected > 1 ? DONE_ONE_PERSON : (DONE.one ?? DONE.text);
  return form.replace('{n}', String(disconnected)).replace('{m}', String(people));
}

export function AiDisconnectPart({
  switchOn,
  blocked = false,
  onBusyChange,
}: {
  /** True only when the switch is known to be on. Off, or not known: the texts that do not promise connecting again now. */
  switchOn: boolean;
  /** The switch above is being changed. */
  blocked?: boolean;
  onBusyChange?: (_busy: boolean) => void;
}) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<DisconnectResult | null>(null);
  // state is a render behind: a second click in the same moment must not send a second call
  const sent = useRef(false);
  const askedAt = useRef(0);

  function ask() {
    askedAt.current = Date.now();
    setAsking(true);
  }

  async function confirm() {
    const open = Date.now() - askedAt.current;
    if (sent.current || (open >= 0 && open < DOUBLE_PRESS_MS)) return;
    sent.current = true;
    setAsking(false);
    setAnswer(null);
    setBusy(true);
    onBusyChange?.(true);
    try {
      setAnswer((await disconnectOrgAiApps()) ?? { ok: false, error: 'unconfirmed' });
    } catch {
      // the answer was lost; the connections may have ended
      setAnswer({ ok: false, error: 'unconfirmed' });
    } finally {
      sent.current = false;
      setBusy(false);
      onBusyChange?.(false);
    }
  }

  return (
    <Card padding="none">
      <CardHeader>
        <h2 className="text-lg font-semibold text-gray-900">{TITLE}</h2>
      </CardHeader>
      <CardContent>
        <div data-testid="ai-disconnect-part">
          <p className="text-sm text-gray-500">{switchOn ? TEXT_ON : TEXT_OFF}</p>
          <div className="mt-3 sm:flex sm:items-center">
            <Button variant="dangerOutline" className="w-full sm:w-auto" onClick={ask} disabled={busy || blocked} aria-busy={busy}>
              {BUTTON}
            </Button>
            {/* Always mounted, so screen readers announce the text when it appears; takes no room while it is empty. */}
            <span className={busy ? 'mt-2 block text-sm text-gray-500 sm:ml-3 sm:mt-0' : ''} aria-live="polite" data-testid="ai-disconnect-busy">
              {busy ? SWITCH_TEXT.saving : ''}
            </span>
          </div>
          <div role="status" data-testid="ai-disconnect-done">
            {answer?.ok === true && <p className="mt-3 text-sm text-gray-700">{doneText(answer.disconnected, answer.people)}</p>}
          </div>
          {answer && answer.ok !== true && (
            <p className="mt-3 text-sm text-red-600" role="alert" data-testid="ai-disconnect-failed">
              {FAILED[answer.error] ?? FAILED.unconfirmed}
            </p>
          )}
        </div>
      </CardContent>
      <ConfirmationDialog
        open={asking}
        title={ASK_TITLE}
        description={switchOn ? ASK_ON : ASK_OFF}
        confirmLabel={ASK_CONFIRM}
        isDestructive
        emphasizeCancel
        onConfirm={() => void confirm()}
        onCancel={() => setAsking(false)}
      />
    </Card>
  );
}
