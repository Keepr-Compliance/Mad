/**
 * Who-did-what wording for a decision LIST row (BACKLOG-4292), in one place so the card
 * status line and the table's "Last by" cannot disagree.
 *
 * What a list row carries (pm_decision_json, migration 20261222120000 :269-282):
 *  - last_activity_by: the KIND of the last writer ('owner' | 'agent'), never who;
 *  - last_activity_kind: created | edited | answered | answer_changed | reopened | withdrawn | comment;
 *  - created_by_kind, created_by_label, caller_id (the creator's signed-in user id, owner or not);
 *  - answered_by (the answering user id), answer_source;
 *  - last_comments: at most two, each with author_kind, author_label and caller_id (the
 *    commenter's signed-in user id).
 * The row does NOT carry the owner list, nor the id of whoever made an edit, a reopen or a
 * withdrawal. So an id is known for: a comment (its caller_id), a creation (the row's
 * caller_id) and an answer (answered_by), and for nothing else.
 *
 * Rules:
 *  - "You" is written only when the viewer's id equals an id the row proves belongs to the
 *    actor. Otherwise the neutral word: "Owner", "Updated", "the owner".
 *  - "Waiting on you" is written only when the row proves the viewer is an owner: the
 *    viewer's id is one the row shows against an owner action (an owner comment, an
 *    owner-created decision, an owner answer). A viewer the row does not identify reads
 *    "Waiting on the owner".
 *  - A name is written only when the last activity's kind lets the row attribute it
 *    (a comment or the creation) AND that attribution agrees with last_activity_by.
 */

import { actorDisplay, actorText, type ActorDisplay } from './pm-decision-display';
import type { PmDecision } from './pm-types';

type Row = PmDecision;

/**
 * The actor of the last activity when the row can name one: the newest comment's author
 * for a comment, the creator for a creation. Null for every other kind (the row has only
 * the writer's kind), and null when the named actor's kind disagrees with last_activity_by
 * (two concurrent comments can commit out of order, so the two columns can come from
 * different writers).
 */
export function lastActor(d: Row): ActorDisplay | null {
  let who: ActorDisplay | null = null;
  if (d.last_activity_kind === 'comment' && d.last_comments.length > 0) {
    const c = d.last_comments[d.last_comments.length - 1];
    who = actorDisplay(c.author_kind, c.author_label, c.caller_id);
  } else if (d.last_activity_kind === 'created') {
    who = actorDisplay(d.created_by_kind, d.created_by_label, d.caller_id);
  }
  if (!who) return null;
  return (who.mark === 'owner') === (d.last_activity_by === 'owner') ? who : null;
}

/** The signed-in user id behind the last activity, when the row carries it; else null. */
export function lastActorId(d: Row): string | null {
  if (!lastActor(d)) return null;
  if (d.last_activity_kind === 'comment') return d.last_comments[d.last_comments.length - 1].caller_id ?? null;
  if (d.last_activity_kind === 'created') return d.caller_id;
  return null;
}

/** Ids the row shows against an OWNER action. */
export function ownerIdsOnRow(d: Row): Set<string> {
  const ids = new Set<string>();
  if (d.created_by_kind === 'owner') {
    if (d.created_by_id) ids.add(d.created_by_id);
    if (d.caller_id) ids.add(d.caller_id);
  }
  if (d.answer_source === 'owner_portal' && d.answered_by) ids.add(d.answered_by);
  for (const c of d.last_comments) if (c.author_kind === 'owner' && c.caller_id) ids.add(c.caller_id);
  return ids;
}

export function viewerIsOwnerOnRow(d: Row, viewerId: string | null): boolean {
  return !!viewerId && ownerIdsOnRow(d).has(viewerId);
}

/**
 * The database's answer to "is the viewer a listed decision owner": true, false, or null when
 * unknown (loading, an error, not a boolean). For wording only; never gates a control.
 */
export type ViewerOwner = boolean | null;

/**
 * Whether an OPEN decision that waits on the owner side waits on THIS viewer, and whether the
 * phrase can be written at all. A true read says "you"; a false read says "the owner" even if
 * the row once showed this viewer against an owner action. While the read is unknown the row
 * may prove "you"; otherwise no phrase is written (null), never "the owner".
 */
function ownerSide(d: Row, viewerId: string | null, viewerOwner: ViewerOwner): 'you' | 'the owner' | null {
  if (viewerOwner === null) return viewerIsOwnerOnRow(d, viewerId) ? 'you' : null;
  return viewerOwner ? 'you' : 'the owner';
}

/** "N waiting on you" / "N waiting on the owner" / "N open" (subtitle and item panel). */
export function waitingCountPhrase(viewerOwner: ViewerOwner, n: number): string {
  if (viewerOwner === true) return `${n} waiting on you`;
  if (viewerOwner === false) return `${n} waiting on the owner`;
  return `${n} open`;
}

/** The sidebar pill's title. */
export function waitingPillTitle(viewerOwner: ViewerOwner): string {
  if (viewerOwner === true) return 'Decisions waiting on you';
  if (viewerOwner === false) return 'Decisions waiting on the owner';
  return 'Open decisions';
}

/** "Waiting on <x>" for an open decision (detail header, item panel). */
export function waitingPhrase(
  d: Row,
  viewerId: string | null,
  viewerOwner: ViewerOwner
): { text: string; onViewer: boolean } | null {
  const w = openWording(d, viewerId, '', viewerOwner);
  if (w.waitingOn === null) return null;
  return { text: `Waiting on ${w.waitingOn}`, onViewer: w.onViewer };
}

const verbFor = (d: Row) => (d.last_activity_kind === 'comment' ? 'replied' : 'updated');

export interface OpenWording {
  /** "you", or the name of the side the decision waits on; null when it cannot be said yet (read unknown). */
  waitingOn: string | null;
  /** True when the decision waits on the viewer himself. */
  onViewer: boolean;
  /** "<who> replied/updated <rel>", or "Updated <rel>". */
  activity: string;
}

/** The two halves of an OPEN decision's status line. `rel` is the formatted last-activity time. */
export function openWording(d: Row, viewerId: string | null, rel: string, viewerOwner: ViewerOwner = null): OpenWording {
  const side = ownerSide(d, viewerId, viewerOwner);
  const actorId = lastActorId(d);
  const viewerActed = !!viewerId && actorId === viewerId;
  if (d.last_activity_by === 'owner') {
    // The owner wrote last: it waits on whoever created it, or on the owner side if the owner created it.
    let waitingOn: string | null;
    let onViewer = false;
    if (d.created_by_kind === 'owner') {
      onViewer = side === 'you';
      waitingOn = side;
    } else {
      const creator = actorDisplay(d.created_by_kind, d.created_by_label, d.caller_id);
      // An internal creator waited on for a reply: "your reply", never the owner prompt.
      const creatorIsViewer = creator.mark === 'internal' && !!viewerId && d.caller_id === viewerId;
      waitingOn = creatorIsViewer ? 'your reply' : actorText(creator);
    }
    return { waitingOn, onViewer, activity: `${viewerActed ? 'You' : 'Owner'} ${verbFor(d)} ${rel}` };
  }
  const who = lastActor(d);
  const name = who ? (viewerActed ? 'You' : actorText(who)) : null;
  return {
    waitingOn: side,
    onViewer: side === 'you',
    activity: name ? `${name} ${verbFor(d)} ${rel}` : `Updated ${rel}`,
  };
}
