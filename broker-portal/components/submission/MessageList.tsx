'use client';

/**
 * MessageList - Displays messages grouped by conversation threads
 *
 * Groups messages by thread_id (for texts) or subject (for emails)
 * Shows compact thread cards that open into a phone-style conversation modal
 *
 * Design based on desktop app's TransactionMessagesTab/MessageThreadCard
 *
 * The grouping is lib/submissions/threads.ts and the look ConversationParts.tsx (BACKLOG-4295); this file adds the
 * files shown in a bubble and their viewer.
 */

import { useState, useMemo } from 'react';
import { EmptyMessages } from '@/components/ui/EmptyState';
import { AttachmentViewerModal } from './AttachmentViewerModal';
import { ConversationWindow, MessagesCard, ThreadCard, ThreadScroll } from './ConversationParts';
import { InlineMessageAttachments } from './InlineMessageAttachments';
import type { MessageAttachment } from '@/lib/submissions/attachmentKinds';
import { MESSAGE_FILTERS, groupMessagesIntoThreads, type AttachmentsByMessage, type FilterType, type Message, type Thread } from '@/lib/submissions/threads';

export { groupMessagesIntoThreads };
export type { AttachmentsByMessage, Message, Thread };

interface MessageListProps {
  messages: Message[];
  /** BACKLOG-3748: files shown inside their message's bubble. Omitted = none. */
  attachmentsByMessage?: AttachmentsByMessage;
}

/**
 * Phone-style conversation modal. Exported for the checklist chips'
 * View action (BACKLOG-3477), which opens the same viewer as View Full.
 */
export function ConversationModal({
  thread,
  onClose,
  attachmentsByMessage,
}: {
  thread: Thread;
  onClose: () => void;
  /** BACKLOG-3748: files shown inside their message's bubble. Omitted = none. */
  attachmentsByMessage?: AttachmentsByMessage;
}) {
  const [viewing, setViewing] = useState<MessageAttachment | null>(null);

  return (
    <>
    <ConversationWindow
      thread={thread}
      onClose={onClose}
      attachmentsByMessage={attachmentsByMessage}
      renderFiles={(files) => <InlineMessageAttachments attachments={files} onOpen={setViewing} />}
    />
    {/* BACKLOG-3748: a sibling of the backdrop, so clicking the viewer's own
        backdrop closes the viewer and not the conversation behind it. */}
    <AttachmentViewerModal
      attachment={viewing}
      open={!!viewing}
      onClose={() => setViewing(null)}
    />
    </>
  );
}

export function MessageList({ messages, attachmentsByMessage }: MessageListProps) {
  const [filter, setFilter] = useState<FilterType>('all');
  const [selectedThread, setSelectedThread] = useState<Thread | null>(null);

  // Filter messages first
  const filteredMessages = messages.filter((msg) => {
    if (filter === 'all') return true;
    if (filter === 'email') return msg.channel === 'email';
    if (filter === 'text') return msg.channel === 'sms' || msg.channel === 'imessage';
    return true;
  });

  // Group filtered messages into threads
  const threads = useMemo(
    () => groupMessagesIntoThreads(filteredMessages, attachmentsByMessage),
    [filteredMessages, attachmentsByMessage]
  );

  const emailCount = messages.filter((m) => m.channel === 'email').length;
  const textCount = messages.filter((m) => m.channel !== 'email').length;

  const counts: Record<FilterType, number> = { all: messages.length, email: emailCount, text: textCount };
  const tabs = MESSAGE_FILTERS.map((t) => ({ ...t, count: counts[t.value] }));

  return (
    <>
      <MessagesCard
        counts={{ messages: filteredMessages.length, threads: threads.length }}
        tabs={tabs}
        filter={filter}
        onFilter={setFilter}
      >
        <ThreadScroll>
          {threads.length === 0 ? (
            <EmptyMessages />
          ) : (
            threads.map((thread) => (
              <ThreadCard
                key={thread.id}
                thread={thread}
                onViewFull={() => setSelectedThread(thread)}
              />
            ))
          )}
        </ThreadScroll>
      </MessagesCard>

      {/* Conversation Modal */}
      {selectedThread && (
        <ConversationModal
          thread={selectedThread}
          onClose={() => setSelectedThread(null)}
          attachmentsByMessage={attachmentsByMessage}
        />
      )}
    </>
  );
}
