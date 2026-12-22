/**
 * Display helpers for owner decisions (BACKLOG-4292).
 *
 * Attribution rule: "Owner" comes ONLY from a *_kind column that the database sets
 * (created_by_kind, author_kind, actor_kind, last_activity_by) or from
 * answer_source = 'owner_portal'. Labels are free text written by agents and are
 * never read to decide who acted.
 */

import type {
  DecisionActorKind,
  DecisionStatus,
  PmDecision,
  PmDecisionEvent,
  DecisionStatusValue,
} from './pm-types';

export const DECISION_STATUS_LABELS: Record<DecisionStatus, string> = {
  open: 'Open',
  answered: 'Answered',
  withdrawn: 'Withdrawn',
};

export const DECISION_STATUS_COLORS: Record<DecisionStatus, string> = {
  open: 'bg-amber-100 text-amber-800',
  answered: 'bg-green-100 text-green-800',
  withdrawn: 'bg-gray-100 text-gray-500',
};

export const UNKNOWN_USER = 'unknown user';

/** Owner refusal from pm_decision_owner_call_begin (rpcs :59), as returned. */
export const NOT_OWNER_MESSAGE = 'Access denied: not on the decision owner list';

/** Who acted, from the kind column only. The label is shown only for agents. */
export interface ActorDisplay {
  isOwner: boolean;
  /** Agent label as written (free text); null for the owner. */
  label: string | null;
}

export function actorDisplay(kind: DecisionActorKind, label: string | null | undefined): ActorDisplay {
  if (kind === 'owner') return { isOwner: true, label: null };
  const text = (label ?? '').trim();
  return { isOwner: false, label: text.length > 0 ? text : 'agent' };
}

/** Name for a user id, or "unknown user". Never the raw id. */
export function userName(
  id: string | null | undefined,
  users: ReadonlyMap<string, { display_name: string | null; email: string }>
): string {
  if (!id) return UNKNOWN_USER;
  const u = users.get(id);
  if (!u) return UNKNOWN_USER;
  return u.display_name?.trim() || u.email || UNKNOWN_USER;
}

/**
 * The message of an error thrown by a pm-queries wrapper. supabase-js returns
 * `error` as a plain object ({ message, code, details, hint }), not an Error, so
 * `instanceof Error` would hide the database's refusal text.
 */
export function errorMessage(err: unknown, fallback = 'Something went wrong'): string {
  if (err && typeof err === 'object' && 'message' in err) {
    const m = (err as { message: unknown }).message;
    if (typeof m === 'string' && m.trim().length > 0) return m;
  }
  if (typeof err === 'string' && err.trim().length > 0) return err;
  return fallback;
}

export function isNotOwnerRefusal(message: string | null): boolean {
  return message === NOT_OWNER_MESSAGE;
}

/** "BACKLOG-123", or "#123" when the item has no legacy id. */
export function itemRef(item: { legacy_id: string | null; item_number: number }): string {
  return item.legacy_id ?? `#${item.item_number}`;
}

/** Answered on the owner path: answer_source is set to 'owner_portal' only there (T:454). */
export function answeredByOwner(d: Pick<PmDecision, 'status' | 'answer_source'>): boolean {
  return d.status === 'answered' && d.answer_source === 'owner_portal';
}

function isStatusValue(v: unknown): v is DecisionStatusValue {
  return !!v && typeof v === 'object' && 'status' in v;
}

function answerText(v: unknown): string {
  if (!isStatusValue(v) || !v.answer) return '';
  const a = v.answer;
  if (a.choice === 'other') return 'Other';
  return a.label ? `${a.choice}, ${a.label}` : a.choice;
}

/** One-line text for an event pill, without the actor. */
export function eventDescription(e: PmDecisionEvent): string {
  switch (e.event_type) {
    case 'created':
      return 'Created';
    case 'edited':
      return 'Edited';
    case 'answered':
      return `Answered: ${answerText(e.new_value)}`;
    case 'answer_changed':
      return `Answer changed to ${answerText(e.new_value)}`;
    case 'reopened':
      return 'Reopened';
    case 'withdrawn':
      return 'Withdrawn';
    default:
      return e.event_type;
  }
}

export function eventSymbol(e: PmDecisionEvent): string {
  if (e.event_type === 'answered' || e.event_type === 'answer_changed') return '✓';
  if (e.event_type === 'reopened') return '↺';
  return '+';
}

/** Same format as TaskActivityTimeline's comment timestamp. */
export function formatDecisionTimestamp(dateStr: string): string {
  return new Date(dateStr).toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

/** Same format as TaskActivityTimeline's event time. */
export function formatDecisionEventTime(dateStr: string): string {
  return new Date(dateStr).toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}
