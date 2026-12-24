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
export const NOT_OWNER_CODE = '42501';

/** Refusal of an owner answer that did not come from a signed-in portal session. */
export const NOT_PORTAL_MESSAGE = 'Access denied: owner answers are accepted from the admin portal only';
export const NOT_PORTAL_CODE = '42501';

/** Plain sentences for the two access refusals. */
export const NOT_OWNER_TEXT = 'Only the owner can answer this decision.';
export const NOT_PORTAL_TEXT = 'Answers can only be given from the admin portal while signed in.';

/**
 * Who acted, from the kind column only. The one place a rendering decides who acted:
 * the thread, the byline, the event pills and the Created-by row all go through here.
 * An unknown kind is neither Owner nor Agent.
 */
export type ActorMark = 'owner' | 'agent' | 'internal' | 'unknown';

export interface ActorDisplay {
  mark: ActorMark;
  isOwner: boolean;
  /** Agent label as written (free text); null for the owner, an internal user and an unknown kind. */
  label: string | null;
  /** The signed-in user behind an internal-user actor; null otherwise. */
  callerId: string | null;
}

export const UNKNOWN_ACTOR = 'unknown';

/**
 * `callerId` is the database's caller_id: set only for a signed-in portal user who is
 * not the owner (stored as kind 'agent' with the fixed label "internal user"). Such an
 * actor is shown as an internal user and its stored label is never read; an agent
 * without a session (callerId null) keeps its label.
 */
export function actorDisplay(
  kind: DecisionActorKind,
  label: string | null | undefined,
  callerId: string | null | undefined = null
): ActorDisplay {
  switch (kind) {
    case 'owner':
      return { mark: 'owner', isOwner: true, label: null, callerId: null };
    case 'agent': {
      if (callerId) return { mark: 'internal', isOwner: false, label: null, callerId };
      const text = (label ?? '').trim();
      return { mark: 'agent', isOwner: false, label: text.length > 0 ? text : 'agent', callerId: null };
    }
    default: {
      // Adding a kind to KNOWN_KINDS fails type-check here until it has a branch.
      const unhandled: never = kind;
      void unhandled;
      return { mark: 'unknown', isOwner: false, label: null, callerId: null };
    }
  }
}

/**
 * Who acted, as a plain word for a sentence ("Waiting on <x>", "<x> replied"). Built
 * from actorDisplay only: Owner from the kind, an internal user from caller_id, else
 * the agent's label (free text, rendered escaped by React).
 */
export function actorText(actor: ActorDisplay): string {
  switch (actor.mark) {
    case 'owner':
      return 'Owner';
    case 'internal':
      return 'Internal user';
    case 'agent':
      return actor.label ?? 'agent';
    case 'unknown':
      return UNKNOWN_ACTOR;
    default: {
      const unhandled: never = actor.mark;
      void unhandled;
      return UNKNOWN_ACTOR;
    }
  }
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

/** A failed call: the SQLSTATE (when the error carries one) and the database's text. */
export interface Failure {
  code: string | null;
  message: string;
}

export function errorInfo(err: unknown, fallback = 'Something went wrong'): Failure {
  const code =
    err && typeof err === 'object' && 'code' in err && typeof (err as { code: unknown }).code === 'string'
      ? (err as { code: string }).code
      : null;
  return { code, message: errorMessage(err, fallback) };
}

/** Matched on code AND text. */
export function isNotOwnerRefusal(f: Failure | null): boolean {
  return !!f && f.code === NOT_OWNER_CODE && f.message === NOT_OWNER_MESSAGE;
}

export function isNotPortalRefusal(f: Failure | null): boolean {
  return !!f && f.code === NOT_PORTAL_CODE && f.message === NOT_PORTAL_MESSAGE;
}

/** What to show for a failure: a plain sentence for the two access refusals, else the database's text. */
export interface FailureText {
  text: string;
  /** The database's own text, kept for support; null when `text` already is that text. */
  raw: string | null;
}

export function failureText(f: Failure): FailureText {
  if (isNotOwnerRefusal(f)) return { text: NOT_OWNER_TEXT, raw: f.message };
  if (isNotPortalRefusal(f)) return { text: NOT_PORTAL_TEXT, raw: f.message };
  return { text: f.message, raw: null };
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

/**
 * An event pill's wording, as in the approved mock: "Created by <label>",
 * "Owner answered: A, First", "Owner reopened the decision", "<label> withdrew the
 * decision". The actor comes from actor_kind through actorDisplay; the text around
 * it is `before` + actor + `after`.
 */
export interface EventParts {
  actor: ActorDisplay;
  before: string;
  after: string;
}

export function eventParts(e: PmDecisionEvent): EventParts {
  const actor = actorDisplay(e.actor_kind, e.actor_label, e.caller_id);
  switch (e.event_type) {
    case 'created':
      return { actor, before: 'Created by ', after: '' };
    case 'edited':
      return { actor, before: '', after: ' edited the decision' };
    case 'answered':
      return { actor, before: '', after: ` answered: ${answerText(e.new_value)}` };
    case 'answer_changed':
      return { actor, before: '', after: ` changed the answer to: ${answerText(e.new_value)}` };
    case 'reopened':
      return { actor, before: '', after: ' reopened the decision' };
    case 'withdrawn':
      return { actor, before: '', after: ' withdrew the decision' };
    default:
      return { actor, before: '', after: ` recorded ${String(e.event_type)}` };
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
