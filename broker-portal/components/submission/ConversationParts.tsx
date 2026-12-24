'use client';

/**
 * The look of messages on the review page: the Messages card with its filter pills, a conversation's card, and the
 * conversation window. Moved here from MessageList.tsx (BACKLOG-4295) so My deals shows a deal's messages with the same
 * parts. No file viewer here: MessageList adds it, because it loads files through the browser's storage client.
 */

import type { ReactNode } from 'react';
import Link from 'next/link';
import { ChevronRight, MapPin, Mic, Paperclip, Users, X } from 'lucide-react';
import type { MessageAttachment } from '@/lib/submissions/attachmentKinds';
import {
  NO_CONTENT,
  formatDateRange,
  formatMessageTime,
  getAvatarInitial,
  getMessageTypeDisplay,
  realAttachmentCount,
  type AttachmentsByMessage,
  type FilterType,
  type Message,
  type Thread,
} from '@/lib/submissions/threads';

const VIEW_FULL = 'View Full';

/** The formatted date, or `unknown` (when the caller gave one) for a value that is not a date. */
function dated(value: string, unknown: string | undefined, format: () => string): string {
  return unknown !== undefined && Number.isNaN(new Date(value).getTime()) ? unknown : format();
}

/**
 * Icon component for message type indicators (lucide)
 */
function MessageTypeIcon({ icon, className }: { icon: 'mic' | 'map-pin' | 'paperclip'; className?: string }) {
  switch (icon) {
    case 'mic':
      return <Mic className={className} />;
    case 'map-pin':
      return <MapPin className={className} />;
    case 'paperclip':
      return <Paperclip className={className} />;
  }
}

/** A line between messages, in the look of a system message. */
export function ConversationNote({ children }: { children: ReactNode }) {
  return (
    <div className="flex justify-center">
      <p className="text-center text-xs text-gray-500 italic py-1 px-4">{children}</p>
    </div>
  );
}

/**
 * Phone-style conversation window.
 */
export function ConversationWindow({
  thread,
  onClose,
  attachmentsByMessage,
  renderFiles,
  start,
  end,
  badges,
  messageHref,
  unknownDate,
}: {
  thread: Thread;
  onClose: () => void;
  /** BACKLOG-3748: files that came with a message, by message id. Omitted = none. */
  attachmentsByMessage?: AttachmentsByMessage;
  /** Shows a message's files inside its bubble. */
  renderFiles?: (files: MessageAttachment[]) => ReactNode;
  /** Before the first message and after the last one. */
  start?: ReactNode;
  end?: ReactNode;
  /** Labels under a message. */
  badges?: (msg: Message) => ReactNode;
  /** Where a message opens in full: adds a link to every bubble. */
  messageHref?: (msg: Message) => string;
  /** Shown for a message with no date. */
  unknownDate?: string;
}) {
  const isEmail = thread.channel === 'email';
  // Group chat = more than one unique participant (matching desktop logic)
  const isGroupChat = thread.uniqueParticipantCount > 1;

  return (
    <div
      className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50 p-4"
      onClick={onClose}
    >
      <div
        className="bg-gray-100 w-full max-w-md h-[600px] rounded-2xl shadow-2xl flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className={`px-4 py-3 flex items-center gap-3 ${
          isEmail
            ? 'bg-gradient-to-r from-primary-500 to-primary-600'
            : 'bg-gradient-to-r from-green-500 to-teal-600'
        }`}>
          <button
            onClick={onClose}
            className="text-white hover:bg-white hover:bg-opacity-20 rounded-full p-1 transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
          <div className="flex-1 min-w-0">
            <h4 className="text-white font-semibold truncate">
              {isGroupChat ? 'Group Chat' : (thread.primaryContactName || thread.primaryPhone || 'Unknown')}
            </h4>
            {isGroupChat ? (
              <p className="text-white/80 text-xs truncate">{thread.participantDisplay}</p>
            ) : thread.primaryContactName && thread.primaryPhone ? (
              <p className="text-white/80 text-xs truncate">{thread.primaryPhone}</p>
            ) : null}
            {thread.subject && (
              <p className="text-white/80 text-xs truncate">{thread.subject}</p>
            )}
            <p className={`text-xs ${isEmail ? 'text-primary-100' : 'text-green-100'}`}>
              {thread.messages.length} message{thread.messages.length !== 1 ? 's' : ''}
            </p>
          </div>
        </div>

        {/* Messages list */}
        <div className="flex-1 overflow-y-auto p-4 space-y-3">
          {start}
          {thread.messages.map((msg) => {
            const isOutbound = msg.direction === 'outbound';
            const msgText = msg.body_text || '';
            // BACKLOG-3748: matched only by submission_attachments.message_id.
            const inline = attachmentsByMessage?.[msg.id] ?? [];
            const hasInline = inline.length > 0;
            const realCount = realAttachmentCount(msg, inline);
            // A shown file replaces the "Media Attachment" indicator and placeholder.
            const typeDisplay = hasInline && msg.message_type === 'attachment_only'
              ? { indicator: null, icon: null }
              : getMessageTypeDisplay(msg.message_type);
            const isSpecialType = typeDisplay.indicator !== null;

            // System messages get special centered styling
            if (msg.message_type === 'system') {
              return (
                <div key={msg.id} className="flex justify-center">
                  <p className="text-xs text-gray-500 italic py-1 px-4">
                    {msgText || '[System message]'}
                  </p>
                </div>
              );
            }

            return (
              <div
                key={msg.id}
                className={`flex ${isOutbound ? 'justify-end' : 'justify-start'}`}
              >
                <div
                  className={`max-w-[80%] rounded-2xl px-4 py-2 ${
                    isOutbound
                      ? isEmail
                        ? 'bg-primary-500 text-white rounded-br-md'
                        : 'bg-green-500 text-white rounded-br-md'
                      : 'bg-white text-gray-900 rounded-bl-md shadow-sm'
                  }`}
                >
                  {/* Subject for emails (first message only or when subject changes) */}
                  {isEmail && msg.subject && (
                    <p className={`text-xs font-semibold mb-1 ${isOutbound ? 'text-white/80' : 'text-gray-500'}`}>
                      {msg.subject}
                    </p>
                  )}
                  {/* Special message type indicator */}
                  {isSpecialType && typeDisplay.icon && (
                    <div className={`flex items-center gap-1.5 mb-1 italic opacity-90 ${
                      isOutbound ? 'text-white/80' : 'text-gray-600'
                    }`}>
                      <MessageTypeIcon icon={typeDisplay.icon} className="w-4 h-4" />
                      <span className="font-medium text-sm">{typeDisplay.indicator}</span>
                    </div>
                  )}
                  {hasInline && renderFiles?.(inline)}
                  {(msgText || !hasInline) && (
                    <p className={`text-sm whitespace-pre-wrap break-words ${
                      isSpecialType ? 'italic opacity-75' : ''
                    }`}>
                      {msgText || (isSpecialType ? `[${typeDisplay.indicator}]` : NO_CONTENT)}
                    </p>
                  )}
                  <div className={`flex items-center gap-2 mt-1 ${isOutbound ? (isEmail ? 'text-primary-100' : 'text-green-100') : 'text-gray-400'}`}>
                    <span className="text-xs">{dated(msg.sent_at, unknownDate, () => formatMessageTime(msg.sent_at))}</span>
                    {/* BACKLOG-3748: has_attachments lies for link-preview texts
                        (Apple sets it true with attachment_count 0). Gate on a
                        real count, never the flag alone. */}
                    {realCount > 0 && (
                      <span className="flex items-center gap-1 text-xs">
                        <Paperclip className="w-3 h-3" />
                        {realCount}
                      </span>
                    )}
                  </div>
                  {badges && <div className="mt-1 flex flex-wrap gap-1.5 empty:hidden">{badges(msg)}</div>}
                  {messageHref && (
                    <Link
                      href={messageHref(msg)}
                      prefetch={false}
                      className={`inline-flex min-h-11 items-center text-xs font-semibold underline ${isOutbound ? 'text-white' : 'text-primary-600'}`}
                    >
                      {VIEW_FULL}
                    </Link>
                  )}
                </div>
              </div>
            );
          })}
          {end}
        </div>

        {/* Footer */}
        <div className="bg-white border-t border-gray-200 px-4 py-3 flex justify-center">
          <button
            onClick={onClose}
            className="px-6 py-2 bg-gray-200 hover:bg-gray-300 rounded-full text-sm font-medium text-gray-700 transition-all"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}

/**
 * Thread card component (similar to desktop MessageThreadCard)
 */
export function ThreadCard({
  thread,
  onViewFull,
  badges,
  unknownDate,
}: {
  thread: Thread;
  onViewFull: () => void;
  badges?: ReactNode;
  /** Shown for a conversation with no date. */
  unknownDate?: string;
}) {
  const isEmail = thread.channel === 'email';
  // Group chat = more than one unique participant (matching desktop logic)
  const isGroupChat = thread.uniqueParticipantCount > 1;
  // For 1-on-1 chats, use primary contact name or phone for avatar
  const displayName = isGroupChat
    ? thread.participantDisplay
    : (thread.primaryContactName || thread.primaryPhone || thread.participantDisplay);
  const avatarInitial = getAvatarInitial(displayName);

  return (
    <div className="bg-white rounded-lg border border-gray-200 hover:bg-gray-50 transition-colors">
      <div className="px-4 py-3 flex flex-col items-stretch gap-2 md:flex-row md:items-center md:justify-between md:gap-0">
        <div className="flex items-center gap-3 min-w-0 flex-1">
          {/* Avatar */}
          {isGroupChat ? (
            <div className="w-10 h-10 rounded-full flex items-center justify-center flex-shrink-0 bg-purple-100">
              <Users className="w-5 h-5 text-purple-600" />
            </div>
          ) : (
            <div className={`w-10 h-10 rounded-full flex items-center justify-center text-white font-semibold text-sm flex-shrink-0 ${
              isEmail ? 'bg-gradient-to-br from-primary-500 to-primary-600' : 'bg-gradient-to-br from-green-500 to-teal-600'
            }`}>
              {avatarInitial}
            </div>
          )}

          {/* Contact info */}
          <div className="min-w-0 flex-1">
            {isGroupChat ? (
              // Group chat display
              <>
                <div className="flex items-center gap-2 mb-0.5">
                  <span className="font-semibold text-gray-900 truncate">Group Chat</span>
                  <span className="flex-shrink-0 inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-600">
                    {thread.messages.length}
                  </span>
                  {isEmail && (
                    <span className="flex-shrink-0 inline-flex items-center px-1.5 py-0.5 rounded text-xs font-medium bg-primary-100 text-primary-700">
                      Email
                    </span>
                  )}
                </div>
                <p className="text-xs text-gray-500 truncate">{thread.participantDisplay}</p>
              </>
            ) : (
              // 1-on-1 chat display (like desktop: name on top, phone below)
              <>
                <div className="flex items-center gap-2 mb-0.5">
                  <span className="font-semibold text-gray-900 truncate">
                    {thread.primaryContactName || thread.primaryPhone || 'Unknown'}
                  </span>
                  <span className="flex-shrink-0 inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-600">
                    {thread.messages.length}
                  </span>
                  {isEmail && (
                    <span className="flex-shrink-0 inline-flex items-center px-1.5 py-0.5 rounded text-xs font-medium bg-primary-100 text-primary-700">
                      Email
                    </span>
                  )}
                </div>
                {thread.primaryContactName && thread.primaryPhone && (
                  <p className="text-xs text-gray-500 truncate">{thread.primaryPhone}</p>
                )}
              </>
            )}
            {thread.subject && (
              <p className="text-sm text-gray-600 truncate">{thread.subject}</p>
            )}
            <div className="flex items-center gap-3 text-xs text-gray-400 mt-0.5">
              <span>{dated(thread.firstDate, unknownDate, () => dated(thread.lastDate, unknownDate, () => formatDateRange(thread.firstDate, thread.lastDate)))}</span>
              {thread.totalAttachments > 0 && (
                <span className="flex items-center gap-1">
                  <Paperclip className="w-3 h-3" />
                  {thread.totalAttachments}
                </span>
              )}
              {badges}
            </div>
          </div>
        </div>

        {/* View Full button */}
        <button
          onClick={onViewFull}
          className="inline-flex items-center gap-1 text-sm font-medium text-primary-600 hover:text-primary-700 transition-colors whitespace-nowrap flex-shrink-0 self-end md:self-auto md:ml-4"
        >
          {VIEW_FULL}
          <ChevronRight className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
}

export interface MessageTab {
  value: FilterType;
  label: string;
  /** Omitted when it is not known. */
  count?: number;
  /** A link instead of a button. */
  href?: string;
}

export function MessagesCard({
  counts,
  tabs,
  filter,
  onFilter,
  children,
}: {
  /** Messages shown and conversations they make; omitted when there are more than are here. */
  counts?: { messages: number; threads: number };
  tabs: MessageTab[];
  filter: FilterType;
  onFilter: (value: FilterType) => void;
  /** The conversations, or what stands in for them. */
  children: ReactNode;
}) {
  return (
      <div className="bg-white shadow-sm border border-gray-200 rounded-lg overflow-hidden">
        {/* Header with tabs */}
        <div className="px-6 py-4 border-b border-gray-200">
          {/* BACKLOG-3798: below md the title and the filter pills stack and wrap. */}
          <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between md:gap-0">
            <div>
              <h2 className="text-lg font-semibold text-gray-900">Messages{counts && ` (${counts.messages})`}</h2>
              {counts && (
                <p className="text-sm text-gray-500">
                  in {counts.threads} conversation{counts.threads !== 1 ? 's' : ''}
                </p>
              )}
            </div>
            <div className="flex flex-wrap gap-2 md:flex-nowrap">
              {tabs.map(({ value, label, count, href }) => {
                const className = `px-4 py-2 min-h-[36px] md:min-h-0 rounded-full text-sm font-medium transition-colors ${
                  filter === value
                    ? 'bg-primary-600 text-white'
                    : 'bg-white border border-gray-300 text-gray-700 hover:bg-gray-50'
                }`;
                const text = count === undefined ? label : `${label} (${count})`;
                return href ? (
                  <Link key={value} href={href} prefetch={false} scroll={false} aria-current={filter === value ? 'page' : undefined} className={className}>
                    {text}
                  </Link>
                ) : (
                  <button key={value} onClick={() => onFilter(value)} className={className}>
                    {text}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {children}
      </div>
  );
}

/** The scrolling list of conversations. */
export function ThreadScroll({ children }: { children: ReactNode }) {
  return <div className="max-h-[600px] overflow-y-auto p-4 space-y-3">{children}</div>;
}
