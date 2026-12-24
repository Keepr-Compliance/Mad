/**
 * My deals (BACKLOG-4295 PR-2b): a message of the list reader. Pure: no client, no cookies, safe for client components.
 */

import { DEALS_TEXT } from '@/lib/deals/text';

/** Who a message is with: the recipients of one the person sent, the sender of any other. */
export function otherParty(m: { direction: string | null; from: string | null; to: string[] }): string {
  return (m.direction === 'outbound' ? m.to.join(', ') : m.from) || DEALS_TEXT.unknownSender;
}
