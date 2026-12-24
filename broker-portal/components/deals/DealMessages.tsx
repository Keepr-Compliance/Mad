'use client';

/**
 * My deals (BACKLOG-4295 PR-2b): a deal's emails and texts, with the review page's Messages card, conversation cards and
 * conversation window (ConversationParts.tsx). Three things differ, because the reader answers a page of at most 50 rows
 * with a short text each:
 * - counts, and filtering here in the browser, only when every message is on the page; otherwise the pills are links
 *   that ask the reader for that channel, and the card says there is more;
 * - an open conversation says at its start or end that it may go on, on the next page (earlier messages) or the
 *   previous one (later messages): the reader does not say whether it does;
 * - View Full on a message goes to the message's own page, which reads its whole body.
 * The labels are each message's own on THIS deal (needs review, hidden from export).
 */

import { useMemo, useState } from 'react';
import { MessageLabels } from '@/components/deals/DealsParts';
import { ConversationNote, ConversationWindow, MessagesCard, ThreadCard, ThreadScroll } from '@/components/submission/ConversationParts';
import { PaginationBar } from '@/components/submission/SubmissionPagination';
import { EmptyMessages } from '@/components/ui/EmptyState';
import { cursorLinks, withQuery } from '@/lib/deals/listUrl';
import { toThreadMessage } from '@/lib/deals/messages';
import { DEALS_TEXT } from '@/lib/deals/text';
import type { MessageChannel, MessagesFrame } from '@/lib/deals/webReads';
import { MESSAGE_FILTERS, groupMessagesIntoThreads, type FilterType, type Thread } from '@/lib/submissions/threads';

export function DealMessages({
  base,
  frame,
  channel,
  cursor,
  trail,
}: {
  /** The deal page's path. */
  base: string;
  frame: MessagesFrame;
  /** The channel the reader was asked for; null for both. */
  channel: MessageChannel | null;
  cursor: string | null;
  trail: string | null;
}) {
  const [picked, setPicked] = useState<FilterType>('all');
  const [openId, setOpenId] = useState<string | null>(null);

  const next = frame.page?.next_cursor ?? null;
  // Every message of this deal (or of this channel) is on this page.
  const whole = !cursor && !next;
  const local = whole && channel === null;
  const filter = local ? picked : channel ?? 'all';

  const rows = useMemo(() => Object.fromEntries(frame.messages.map((m) => [m.message_id, m])), [frame]);
  const shown = useMemo(() => frame.messages.filter((m) => filter === 'all' || m.channel === filter), [frame, filter]);
  const threads = useMemo(() => groupMessagesIntoThreads(shown.map(toThreadMessage)), [shown]);
  const open = threads.find((t) => t.id === openId) ?? null;

  if (frame.messages_hidden === true) {
    return (
      <MessagesCard tabs={[]} filter="all" onFilter={() => {}}>
        <p className="px-6 py-6 text-sm text-gray-500" data-testid="messages-hidden">
          {DEALS_TEXT.messagesHidden}
        </p>
      </MessagesCard>
    );
  }

  const count = (value: FilterType) => frame.messages.filter((m) => value === 'all' || m.channel === value).length;
  const tabs = MESSAGE_FILTERS.map((t) =>
    local ? { ...t, count: count(t.value) } : { ...t, href: withQuery(base, { messages: t.value === 'all' ? null : t.value }) }
  );
  /** One of each label a conversation's messages carry. */
  const threadLabels = (t: Thread) => ({
    review_state: t.messages.some((m) => rows[m.id].review_state === 'needs_review') ? 'needs_review' : 'linked',
    hidden_from_export: t.messages.some((m) => rows[m.id].hidden_from_export),
  });

  return (
    <>
      <MessagesCard
        counts={whole ? { messages: shown.length, threads: threads.length } : undefined}
        tabs={tabs}
        filter={filter}
        onFilter={setPicked}
      >
        <ThreadScroll>
          {threads.length === 0 ? (
            <EmptyMessages description="" />
          ) : (
            threads.map((thread) => (
              <ThreadCard
                key={thread.id}
                thread={thread}
                onViewFull={() => setOpenId(thread.id)}
                badges={<MessageLabels link={threadLabels(thread)} />}
                unknownDate={DEALS_TEXT.unknownDate}
              />
            ))
          )}
        </ThreadScroll>
        {whole ? null : (
          <PaginationBar
            label={DEALS_TEXT.messagesMore}
            {...cursorLinks(base, { messages: channel }, { cursor, trail, next })}
            prefetch={false}
          />
        )}
      </MessagesCard>
      {open ? (
        <ConversationWindow
          thread={open}
          onClose={() => setOpenId(null)}
          // oldest first: earlier messages would come before the first bubble, later ones after the last
          start={
            <>
              <ConversationNote>{DEALS_TEXT.messagesShort}</ConversationNote>
              {next ? <ConversationNote>{DEALS_TEXT.messagesEarlier}</ConversationNote> : null}
            </>
          }
          end={cursor ? <ConversationNote>{DEALS_TEXT.messagesLater}</ConversationNote> : null}
          badges={(m) => <MessageLabels link={rows[m.id]} />}
          messageHref={(m) => `${base}/messages/${m.id}`}
          unknownDate={DEALS_TEXT.unknownDate}
        />
      ) : null}
    </>
  );
}
