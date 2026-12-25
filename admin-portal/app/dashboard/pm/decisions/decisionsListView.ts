/**
 * Decisions list layout preference (BACKLOG-4292), the same way the Reports index
 * remembers its layout (reportsIndexView.ts, BACKLOG-4091): `?view=` first, then the
 * `decisions-list-view` cookie, then Cards. Only 'cards' and 'table' are accepted;
 * any other value counts as absent.
 */

export type DecisionsListView = 'cards' | 'table';

export const DECISIONS_VIEW_COOKIE = 'decisions-list-view';
export const DECISIONS_VIEW_PARAM = 'view';
export const DECISIONS_LIST_PANEL_ID = 'decisions-list-panel';
export const DEFAULT_DECISIONS_LIST_VIEW: DecisionsListView = 'cards';

const COOKIE_PATH = '/dashboard/pm/decisions';
const COOKIE_MAX_AGE_SECONDS = 60 * 60 * 24 * 365;

export function parseDecisionsListView(value: unknown): DecisionsListView | null {
  return value === 'cards' || value === 'table' ? value : null;
}

export function resolveDecisionsListView({ url, cookie }: { url: unknown; cookie: unknown }): DecisionsListView {
  return parseDecisionsListView(url) ?? parseDecisionsListView(cookie) ?? DEFAULT_DECISIONS_LIST_VIEW;
}

/** `document.cookie` assignment string for the chosen layout. */
export function decisionsViewCookie(view: DecisionsListView): string {
  return `${DECISIONS_VIEW_COOKIE}=${view}; path=${COOKIE_PATH}; max-age=${COOKIE_MAX_AGE_SECONDS}; SameSite=Lax`;
}

export const UUID_SHAPE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** ?item values that look like ids (the item page's "View in Decisions"); anything else is ignored. */
export function itemIdsFromParam(value: string | string[] | undefined): string[] {
  const list = Array.isArray(value) ? value : value ? [value] : [];
  return list.filter((v) => UUID_SHAPE.test(v));
}
