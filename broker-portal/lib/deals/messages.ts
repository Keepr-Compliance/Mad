/**
 * My deals (BACKLOG-4295 PR-2b): the list reader's messages in the shape the review page's Messages card groups and
 * shows (lib/submissions/threads.ts). Pure: no client, no cookies, safe for client components.
 */

import { DEALS_TEXT } from '@/lib/deals/text';
import type { MessageRow } from '@/lib/deals/webReads';
import type { Message } from '@/lib/submissions/threads';

/** Who a message is with: the recipients of one the person sent, the sender of any other. */
export function otherParty(m: { direction: string | null; from: string | null; to: string[] }): string {
  return (m.direction === 'outbound' ? m.to.join(', ') : m.from) || DEALS_TEXT.unknownSender;
}

/** `Seller Agent <seller@example.test>` as a name and an address; anything else is an address with no name. */
function person(value: string): { address: string; name: string | null } {
  const m = /^\s*"?([^"<]*?)"?\s*<([^<>]+)>\s*$/.exec(value);
  return m ? { address: m[2], name: m[1] || null } : { address: value, name: null };
}

/**
 * The body is the reader's snippet: the first 300 characters, line breaks taken out. The whole body is one read per
 * message, so it stays on the message's own page.
 */
export function toThreadMessage(m: MessageRow): Message {
  const from = m.from ? person(m.from) : null;
  const to = m.to.map(person);
  // Always 0 today: the web functions pass p_files false, so no count is shown (pendingWording.ts, above DEALS-103).
  const files = m.files.length + m.files_more;
  return {
    id: m.message_id,
    channel: m.channel === 'text' ? 'sms' : m.channel,
    direction: m.direction ?? '',
    subject: m.subject,
    body_text: m.snippet,
    sent_at: m.sent_at ?? '',
    has_attachments: files > 0,
    attachment_count: files,
    thread_id: m.thread_key,
    participants: {
      from: from?.address,
      from_name: from?.name ?? undefined,
      to: to.map((p) => p.address),
      to_names: Object.fromEntries(to.flatMap((p) => (p.name ? [[p.address, p.name]] : []))),
    },
  };
}
