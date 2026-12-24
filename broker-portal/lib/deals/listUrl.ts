/**
 * My deals (BACKLOG-4295): the list's address, and paging by cursor. The reader gives only the next page's cursor, so the
 * cursors already used travel in ?trail= and Previous goes back one of them. Pure: safe for client components.
 */

export const DEALS_BASE = '/dashboard/deals';
export const DEAL_STATUSES = ['active', 'pending', 'closed'] as const;
export type DealStatus = (typeof DEAL_STATUSES)[number];

export function withQuery(path: string, q: Record<string, string | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v) p.set(k, v);
  const s = p.toString();
  return s ? `${path}?${s}` : path;
}

export const oneParam = (v: string | string[] | undefined): string | null => (typeof v === 'string' && v ? v : null);

export function parseStatus(v: string | null): DealStatus | null {
  return DEAL_STATUSES.find((s) => s === v) ?? null;
}

/** The reader takes 2 to 100 characters; anything else is no search. */
export function parseSearch(v: string | null): string | null {
  const s = (v ?? '').replace(/\s+/g, ' ').trim();
  return s.length >= 2 && s.length <= 100 ? s : null;
}

const SEP = '~';

/** Previous and Next for a page reached with `cursor` through `trail`; null when there is no such page. */
export function cursorLinks(
  path: string,
  query: Record<string, string | null | undefined>,
  at: { cursor: string | null; trail: string | null; next: string | null }
): { previousHref: string | null; nextHref: string | null } {
  const used = at.trail ? at.trail.split(SEP) : [];
  return {
    previousHref: at.cursor
      ? withQuery(path, { ...query, cursor: used[used.length - 1], trail: used.slice(0, -1).join(SEP) })
      : null,
    nextHref: at.next
      ? withQuery(path, { ...query, cursor: at.next, trail: (at.cursor ? [...used, at.cursor] : []).join(SEP) })
      : null,
  };
}
