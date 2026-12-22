/**
 * Saved views for the decisions list (BACKLOG-4292), first version: kept in this browser
 * (localStorage), one key per signed-in user, no database. Modelled on
 * projects/[id]/lib/projectViewPreference.ts: every storage access sits in a try/catch, and
 * unreadable JSON or a non-array counts as "nothing stored" and a malformed entry is skipped,
 * so the page works with storage blocked or full.
 *
 * A view is a name plus the three filter lists of the list page (statuses, itemIds, lastBy).
 * Sort and search are not saved.
 *
 * Two separate checks:
 * - readSavedViews checks SHAPE only (JSON, array, a 1-60 character name, three string
 *   arrays; entries that fail are skipped, the first 30 kept). A well-shaped view keeps whatever values it holds.
 * - sanitizeViewFilters checks VALUES, once, when a view is loaded: statuses and lastBy keep
 *   only known values, itemIds keep only well-formed uuids (pm_list_decisions takes uuid[];
 *   one bad id fails the whole call).
 */

import { KNOWN_KINDS, type DecisionActorKind, type DecisionStatus } from '@/lib/pm-types';
import { UUID_SHAPE } from './decisionsListView';

export interface DecisionSavedView {
  name: string;
  statuses: string[];
  itemIds: string[];
  lastBy: string[];
}

export interface DecisionViewFilters {
  statuses: DecisionStatus[];
  itemIds: string[];
  lastBy: DecisionActorKind[];
}

export const SAVED_VIEWS_KEY_PREFIX = 'decisions-saved-views:';
export const MAX_SAVED_VIEWS = 30;
export const MAX_VIEW_NAME_LENGTH = 60;

/** The statuses pm_list_decisions accepts (T:236). */
export const KNOWN_STATUSES: readonly DecisionStatus[] = ['open', 'answered', 'withdrawn'];

/** Minimal storage surface, so tests and the component can pass their own. */
export type ViewStorage = Pick<Storage, 'getItem' | 'setItem'>;

export function savedViewsKey(userId: string): string {
  return `${SAVED_VIEWS_KEY_PREFIX}${userId}`;
}

/** window.localStorage, or null when the browser refuses access (the property read itself can throw). */
export function browserStorage(): ViewStorage | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage;
  } catch {
    return null;
  }
}

/** A trimmed name of 1-60 characters, or null. */
export function cleanViewName(name: unknown): string | null {
  if (typeof name !== 'string') return null;
  const t = name.trim();
  return t.length >= 1 && t.length <= MAX_VIEW_NAME_LENGTH ? t : null;
}

const isStringArray = (v: unknown): v is string[] => Array.isArray(v) && v.every((x) => typeof x === 'string');

function shapeOf(raw: unknown): DecisionSavedView | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const r = raw as Record<string, unknown>;
  const name = cleanViewName(r.name);
  if (name === null || !isStringArray(r.statuses) || !isStringArray(r.itemIds) || !isStringArray(r.lastBy)) {
    return null;
  }
  return { name, statuses: [...r.statuses], itemIds: [...r.itemIds], lastBy: [...r.lastBy] };
}

/**
 * The views stored for this user: malformed entries are skipped, the first 30 well-shaped
 * ones are kept; [] for no user, no storage, unreadable JSON or a non-array.
 */
export function readSavedViews(storage: ViewStorage | null, userId: string | null): DecisionSavedView[] {
  if (!storage || !userId) return [];
  try {
    const text = storage.getItem(savedViewsKey(userId));
    if (text === null) return [];
    const parsed: unknown = JSON.parse(text);
    if (!Array.isArray(parsed)) return [];
    const views: DecisionSavedView[] = [];
    for (const entry of parsed) {
      const v = shapeOf(entry);
      if (v) views.push(v);
    }
    return views.slice(0, MAX_SAVED_VIEWS);
  } catch {
    return [];
  }
}

/** Writes the whole list; false when there is no user, no storage, or the write throws. */
export function writeSavedViews(
  storage: ViewStorage | null,
  userId: string | null,
  views: DecisionSavedView[]
): boolean {
  if (!storage || !userId) return false;
  try {
    storage.setItem(savedViewsKey(userId), JSON.stringify(views));
    return true;
  } catch {
    return false;
  }
}

const sameName = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

export function findViewByName(views: DecisionSavedView[], name: string): DecisionSavedView | undefined {
  return views.find((v) => sameName(v.name, name));
}

export type SaveViewResult =
  | { ok: true; views: DecisionSavedView[] }
  | { ok: false; reason: 'name' | 'cap' | 'storage' };

/**
 * Adds a view, or replaces the one with the same name (case-insensitive) in place. The
 * caller asks before replacing. A new name at 30 views is refused.
 */
export function saveSavedView(
  storage: ViewStorage | null,
  userId: string | null,
  name: string,
  filters: DecisionViewFilters
): SaveViewResult {
  const clean = cleanViewName(name);
  if (clean === null) return { ok: false, reason: 'name' };
  const current = readSavedViews(storage, userId);
  const view: DecisionSavedView = {
    name: clean,
    statuses: [...filters.statuses],
    itemIds: [...filters.itemIds],
    lastBy: [...filters.lastBy],
  };
  const at = current.findIndex((v) => sameName(v.name, clean));
  let next: DecisionSavedView[];
  if (at >= 0) {
    next = current.map((v, i) => (i === at ? view : v));
  } else {
    if (current.length >= MAX_SAVED_VIEWS) return { ok: false, reason: 'cap' };
    next = [...current, view];
  }
  return writeSavedViews(storage, userId, next) ? { ok: true, views: next } : { ok: false, reason: 'storage' };
}

/** Removes the view with this name; the new list, or null when the write failed. */
export function removeSavedView(
  storage: ViewStorage | null,
  userId: string | null,
  name: string
): DecisionSavedView[] | null {
  const next = readSavedViews(storage, userId).filter((v) => !sameName(v.name, name));
  return writeSavedViews(storage, userId, next) ? next : null;
}

const STATUS_SET: ReadonlySet<string> = new Set(KNOWN_STATUSES);
const KIND_SET: ReadonlySet<string> = new Set(KNOWN_KINDS);

const unique = <T>(list: T[]): T[] => Array.from(new Set(list));

/** The only place stored filter values are checked before they reach the list call. */
export function sanitizeViewFilters(view: DecisionSavedView): DecisionViewFilters {
  return {
    statuses: unique(view.statuses.filter((s) => STATUS_SET.has(s))) as DecisionStatus[],
    itemIds: unique(view.itemIds.filter((s) => UUID_SHAPE.test(s))),
    lastBy: unique(view.lastBy.filter((s) => KIND_SET.has(s))) as DecisionActorKind[],
  };
}
