/**
 * My deals (BACKLOG-4295 PR-2b): the Texts or the Emails tab of a deal, newest first. As on the desktop a row names the
 * other party (not the person themself), an email leads with its subject, and the review labels are in words. The
 * desktop groups messages into conversations; here each message is a row, because the reader answers one page at a time.
 */

import { ListCard } from '@keepr/ui';
import { EmptyState, InboxIcon } from '@/components/ui/EmptyState';
import { CursorPaging, MessageLabels, withQuery } from '@/components/deals/DealsParts';
import { DEALS_TEXT } from '@/lib/deals/text';
import type { MessageChannel, MessagesFrame } from '@/lib/deals/webReads';
import { formatDate } from '@/lib/utils';

export const CHANNEL_TAB = { text: 'texts', email: 'emails' } as const;

/** Who the message is with: the recipients of one the person sent, the sender of any other. */
export function otherParty(m: { direction: string | null; from: string | null; to: string[] }): string {
  return (m.direction === 'outbound' ? m.to.join(', ') : m.from) || DEALS_TEXT.unknownSender;
}

export function sentDay(sentAt: string | null): string {
  return sentAt ? formatDate(sentAt) : DEALS_TEXT.unknownDate;
}

export function DealMessages(props: { base: string; channel: MessageChannel; frame: MessagesFrame; cursor: string | null }) {
  const { base, channel, frame, cursor } = props;
  const tab = CHANNEL_TAB[channel];
  if (frame.messages_hidden === true) {
    return (
      <p className="rounded-lg border border-gray-200 bg-white px-4 py-3 text-sm text-gray-600" data-testid="messages-hidden">
        {DEALS_TEXT.messagesHidden}
      </p>
    );
  }
  return (
    <>
      {frame.messages.length === 0 ? (
        <div className="rounded-lg border border-gray-200 bg-white">
          <EmptyState title={channel === 'email' ? DEALS_TEXT.emailsEmpty : DEALS_TEXT.textsEmpty} icon={<InboxIcon />} />
        </div>
      ) : (
        <ul className="flex flex-col gap-2" data-testid="deal-messages">
          {frame.messages.map((m) => (
            <li key={m.message_id} data-testid="deal-message">
              <ListCard
                href={`${base}/messages/${m.message_id}`}
                title={channel === 'email' ? m.subject || DEALS_TEXT.noSubject : otherParty(m)}
                meta={
                  <>
                    <span>{sentDay(m.sent_at)}</span>
                    <MessageLabels link={m} />
                  </>
                }
                secondary={
                  <>
                    {channel === 'email' ? <span className="block break-words">{otherParty(m)}</span> : null}
                    {m.snippet || channel === 'text' ? (
                      <span className="line-clamp-2 break-words">{m.snippet || DEALS_TEXT.textNoBody}</span>
                    ) : null}
                  </>
                }
              />
            </li>
          ))}
        </ul>
      )}
      <CursorPaging
        firstHref={cursor ? withQuery(base, { tab }) : null}
        nextHref={frame.page?.next_cursor ? withQuery(base, { tab, cursor: frame.page.next_cursor }) : null}
      />
    </>
  );
}
