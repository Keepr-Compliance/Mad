/**
 * Messages grouped into conversations: the types, the grouping and the formatting behind the review page's Messages
 * card. Moved here from components/submission/MessageList.tsx (BACKLOG-4295), unchanged, so My deals groups a deal's
 * messages the same way. Pure: safe for server and client code.
 */

import type { MessageAttachment } from '@/lib/submissions/attachmentKinds';

/** What a message with no text shows. */
export const NO_CONTENT = '[No content]';

/** BACKLOG-3748: submission_messages.id -> the files that came with it (groupAttachmentsByMessage). */
export type AttachmentsByMessage = Record<string, MessageAttachment[]>;

/** Message type values matching desktop app */
type MessageType = 'text' | 'voice_message' | 'location' | 'attachment_only' | 'system' | 'unknown';

export interface Message {
  id: string;
  channel: string;
  direction: string;
  subject: string | null;
  body_text: string | null;
  sent_at: string;
  has_attachments: boolean;
  attachment_count: number;
  thread_id?: string | null;
  /** Message type: text, voice_message, location, attachment_only, system, unknown */
  message_type?: MessageType | string | null;
  participants?: {
    from?: string;
    to?: string | string[];
    cc?: string[];
    bcc?: string[];
    chat_members?: string[];
    // Resolved names from contact lookup
    from_name?: string;
    to_names?: Record<string, string>;
    chat_member_names?: Record<string, string>;
  } | null;
}

export type FilterType = 'all' | 'email' | 'text';

/** The filter pills of the Messages card. */
export const MESSAGE_FILTERS: { value: FilterType; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'email', label: 'Emails' },
  { value: 'text', label: 'Texts' },
];

export interface Thread {
  id: string;
  messages: Message[];
  channel: string;
  subject: string | null;
  firstDate: string;
  lastDate: string;
  participantDisplay: string;
  totalAttachments: number;
  /** Number of unique participants (excluding user) - used for group chat detection */
  uniqueParticipantCount: number;
  /** Primary contact name for 1-on-1 chats */
  primaryContactName: string | null;
  /** Primary phone number for display */
  primaryPhone: string | null;
}

/**
 * Normalize a participant identifier for consistent grouping
 */
function normalizeParticipant(participant: string): string {
  if (!participant) return '';
  const digits = participant.replace(/\D/g, '');
  if (digits.length >= 10) {
    return digits.slice(-10);
  }
  return participant.toLowerCase().trim();
}

/**
 * Generate a thread key for grouping messages
 */
function getThreadKey(msg: Message): string {
  // Use thread_id if available (for texts/iMessage)
  if (msg.thread_id) {
    return msg.thread_id;
  }

  // For emails, group by subject (normalized)
  if (msg.channel === 'email' && msg.subject) {
    // Remove Re: Fwd: etc. prefixes
    const normalizedSubject = msg.subject
      .replace(/^(re:|fwd?:|fw:)\s*/gi, '')
      .trim()
      .toLowerCase();
    return `email-${normalizedSubject}`;
  }

  // Fallback: group by participants
  if (msg.participants) {
    const participants = msg.participants;
    const allParticipants = new Set<string>();

    if (participants.from) {
      allParticipants.add(normalizeParticipant(participants.from));
    }
    if (participants.to) {
      const toList = Array.isArray(participants.to) ? participants.to : [participants.to];
      toList.forEach((p) => allParticipants.add(normalizeParticipant(p)));
    }

    if (allParticipants.size > 0) {
      return `participants-${Array.from(allParticipants).sort().join('|')}`;
    }
  }

  // Last resort: use message id
  return `msg-${msg.id}`;
}

/**
 * Participant info extracted from thread messages
 */
interface ParticipantInfo {
  /** Display string for participants */
  display: string;
  /** Number of unique participants (for group chat detection) */
  count: number;
  /** Primary contact name (resolved if available) */
  primaryName: string | null;
  /** Primary phone number */
  primaryPhone: string | null;
}

/**
 * Get all unique participants from thread messages
 * Returns both phone numbers and resolved names
 */
function getThreadParticipants(messages: Message[]): {
  phones: Set<string>;
  names: Map<string, string>; // phone -> name
} {
  const phones = new Set<string>();
  const names = new Map<string, string>();

  for (const msg of messages) {
    if (!msg.participants) continue;

    // Collect from chat_members (authoritative for group chats)
    if (msg.participants.chat_members && Array.isArray(msg.participants.chat_members)) {
      const memberNames = msg.participants.chat_member_names || {};
      msg.participants.chat_members.forEach((phone) => {
        if (phone && phone !== 'me' && phone !== 'unknown') {
          phones.add(phone);
          if (memberNames[phone]) {
            names.set(phone, memberNames[phone]);
          }
        }
      });
    }

    // Collect from from/to fields
    if (msg.direction === 'inbound' && msg.participants.from) {
      const from = msg.participants.from;
      if (from !== 'me' && from !== 'unknown') {
        phones.add(from);
        if (msg.participants.from_name) {
          names.set(from, msg.participants.from_name);
        }
      }
    }

    if (msg.direction === 'outbound' && msg.participants.to) {
      const toList = Array.isArray(msg.participants.to)
        ? msg.participants.to
        : [msg.participants.to];
      const toNames = msg.participants.to_names || {};
      toList.forEach((phone) => {
        if (phone && phone !== 'me' && phone !== 'unknown') {
          phones.add(phone);
          if (toNames[phone]) {
            names.set(phone, toNames[phone]);
          }
        }
      });
    }
  }

  return { phones, names };
}

/**
 * Extract participant info from thread messages
 * Properly counts unique participants for group chat detection
 */
function getParticipantInfo(messages: Message[]): ParticipantInfo {
  const { phones, names } = getThreadParticipants(messages);

  // Normalize phones and deduplicate by resolved name
  const normalizePhone = (phone: string): string => {
    const digits = phone.replace(/\D/g, '');
    return digits.length >= 10 ? digits.slice(-10) : digits;
  };

  // Build set of unique resolved identities
  const uniqueIdentities = new Set<string>();
  const displayList: string[] = [];

  Array.from(phones).forEach((phone) => {
    // Get resolved name or use phone as identity
    const resolvedName = names.get(phone);
    const identity = resolvedName || normalizePhone(phone);

    if (!uniqueIdentities.has(identity)) {
      uniqueIdentities.add(identity);
      displayList.push(resolvedName || phone);
    }
  });

  // Get primary contact (first resolved name, or first phone)
  const primaryPhone = phones.size > 0 ? Array.from(phones)[0] : null;
  const primaryName = primaryPhone ? (names.get(primaryPhone) || null) : null;

  // Format display string
  let display: string;
  if (displayList.length === 0) {
    display = 'Unknown';
  } else if (displayList.length === 1) {
    display = displayList[0];
  } else if (displayList.length <= 3) {
    display = displayList.join(', ');
  } else {
    display = `${displayList.slice(0, 2).join(', ')} +${displayList.length - 2} more`;
  }

  return {
    display,
    count: uniqueIdentities.size,
    primaryName,
    primaryPhone,
  };
}

/**
 * Get initials for avatar display
 */
export function getAvatarInitial(name: string): string {
  if (!name || name.trim().length === 0) return '#';
  // Check if it looks like a phone number
  if (/^[\d\s\-+()]+$/.test(name)) return '#';
  return name.trim().charAt(0).toUpperCase();
}

/**
 * Format date range for display
 */
export function formatDateRange(firstDate: string, lastDate: string): string {
  const first = new Date(firstDate);
  const last = new Date(lastDate);
  const formatOpts: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric', year: 'numeric' };

  if (first.toDateString() === last.toDateString()) {
    return first.toLocaleDateString(undefined, formatOpts);
  }
  return `${first.toLocaleDateString(undefined, formatOpts)} - ${last.toLocaleDateString(undefined, formatOpts)}`;
}

/**
 * BACKLOG-3748: the real attachment count for one message. `has_attachments`
 * alone is not trustworthy — Apple sets it true for link-preview texts with
 * `attachment_count` 0. Matched rows (from `groupAttachmentsByMessage`) are
 * authoritative when present; otherwise fall back to `attachment_count`.
 */
export function realAttachmentCount(msg: Message, inline: MessageAttachment[]): number {
  return inline.length > 0 ? inline.length : msg.attachment_count;
}

/**
 * Group messages into threads
 */
export function groupMessagesIntoThreads(
  messages: Message[],
  attachmentsByMessage?: AttachmentsByMessage
): Thread[] {
  const threadMap = new Map<string, Message[]>();

  // Group messages by thread key
  for (const msg of messages) {
    const key = getThreadKey(msg);
    const existing = threadMap.get(key) || [];
    existing.push(msg);
    threadMap.set(key, existing);
  }

  // Convert to Thread objects and sort messages within each thread
  const threads: Thread[] = Array.from(threadMap.entries()).map(([id, msgs]) => {
    // Sort by sent_at ascending (oldest first within thread)
    const sortedMsgs = msgs.sort(
      (a, b) => new Date(a.sent_at).getTime() - new Date(b.sent_at).getTime()
    );

    const firstMsg = sortedMsgs[0];
    const lastMsg = sortedMsgs[sortedMsgs.length - 1];

    // Get participant info with proper counting
    const participantInfo = getParticipantInfo(sortedMsgs);

    return {
      id,
      messages: sortedMsgs,
      channel: firstMsg.channel,
      subject: firstMsg.subject,
      firstDate: firstMsg.sent_at,
      lastDate: lastMsg.sent_at,
      participantDisplay: participantInfo.display,
      totalAttachments: sortedMsgs.reduce(
        (sum, m) => sum + realAttachmentCount(m, attachmentsByMessage?.[m.id] ?? []),
        0
      ),
      uniqueParticipantCount: participantInfo.count,
      primaryContactName: participantInfo.primaryName,
      primaryPhone: participantInfo.primaryPhone,
    };
  });

  // Sort threads by most recent message (newest first)
  return threads.sort((a, b) => new Date(b.lastDate).getTime() - new Date(a.lastDate).getTime());
}

/**
 * Format timestamp for message display
 */
export function formatMessageTime(dateStr: string): string {
  const date = new Date(dateStr);
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

/**
 * Get display info for special message types
 * @param messageType - The message type from the database
 * @returns Display configuration for the message type
 */
export function getMessageTypeDisplay(messageType: string | null | undefined): {
  indicator: string | null;
  icon: 'mic' | 'map-pin' | 'paperclip' | null;
} {
  switch (messageType) {
    case 'voice_message':
      return { indicator: 'Voice Message', icon: 'mic' };
    case 'location':
      return { indicator: 'Location Shared', icon: 'map-pin' };
    case 'attachment_only':
      return { indicator: 'Media Attachment', icon: 'paperclip' };
    case 'system':
      return { indicator: 'System', icon: null };
    default:
      return { indicator: null, icon: null };
  }
}
