/**
 * The texts the two brokerage switch cards share (components/settings/AiTeamToolsCard.tsx, BACKLOG-4276, and
 * components/settings/AiConnectionsCard.tsx, BACKLOG-4297): who changed the switch last, saving, not saved, not confirmed.
 */

import { PENDING_WORDING } from '@/lib/wording/pendingWording';

export const SWITCH_TEXT = {
  /** {who} a name, {when} a date */
  lastChange: PENDING_WORDING.ai_team_switch_last_change.text,
  unconfirmed: PENDING_WORDING.ai_team_switch_unconfirmed.text,
  failed: PENDING_WORDING.ai_team_switch_failed.text,
  saving: PENDING_WORDING.ai_team_switch_saving.text,
} as const;
