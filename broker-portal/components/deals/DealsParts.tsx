/**
 * My deals (BACKLOG-4295): the small pieces the three pages share. Server-renderable (no handlers, no function
 * props), so links are plain anchors: a full page load, and no prefetch that would spend the read budget.
 */

import { Alert } from '@keepr/design-system';
import { StatusPill } from '@keepr/ui';
import { DEALS_TEXT, REFUSAL_TEXT, typeLabel } from '@/lib/deals/text';
import type { WebRefusal } from '@/lib/deals/types';
import type { MessageLink } from '@/lib/deals/webReads';

export const DEALS_BASE = '/dashboard/deals';

/** One refusal, in plain words; each code has its own text and test id. */
export function DealRefusal({ refusal }: { refusal: WebRefusal }) {
  return (
    <div data-testid={`deals-refusal-${refusal}`}>
      <Alert variant={refusal === 'busy' || refusal === 'rate_limited' ? 'warning' : 'error'}>
        <p>{REFUSAL_TEXT[refusal]}</p>
        {refusal === 'not_signed_in' ? (
          <a href="/login" className="mt-2 inline-flex min-h-11 items-center font-medium underline">
            {DEALS_TEXT.signIn}
          </a>
        ) : null}
      </Alert>
    </div>
  );
}

/** A date-only value (YYYY-MM-DD) shown as that calendar day, whatever the server's time zone. */
export function formatDay(value: unknown): string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}/.test(value)) return '-';
  return new Intl.DateTimeFormat('en-US', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' }).format(
    new Date(`${value.slice(0, 10)}T00:00:00Z`)
  );
}

export function statusLabel(status: string | null): string {
  return (status && DEALS_TEXT.status[status]) || status || '-';
}

export function StatusTag({ status }: { status: string | null }) {
  const hue = status === 'active' ? 'green' : status === 'pending' ? 'yellow' : 'gray';
  return <StatusPill hue={hue}>{statusLabel(status)}</StatusPill>;
}

/** The deal type beside the status, as on the desktop's deal card; nothing when the deal has no type. */
export function TypeTag({ type }: { type: string | null }) {
  return type ? <span>{typeLabel(type)}</span> : null;
}

/** The desktop drops a trailing ", USA" / ", US" and names a deal with no address (formatAddress, noAddress). */
export function addressLabel(address: string | null): string {
  return (address ?? '').replace(/,\s*(USA|US)$/i, '') || DEALS_TEXT.noAddress;
}

/** The review labels of one message on one deal (q18): needs review and hidden from export, each in words. */
export function MessageLabels({ link }: { link: Pick<MessageLink, 'review_state' | 'hidden_from_export'> | 'unknown' | null }) {
  if (link === 'unknown') return <span className="text-xs text-gray-500">{DEALS_TEXT.labelUnknown}</span>;
  if (!link) return null;
  return (
    <>
      {link.review_state === 'needs_review' ? (
        <StatusPill hue="yellow">
          <span data-testid="label-needs-review">{DEALS_TEXT.labelNeedsReview}</span>
        </StatusPill>
      ) : null}
      {link.hidden_from_export ? (
        <StatusPill hue="gray">
          <span data-testid="label-hidden">{DEALS_TEXT.labelHidden}</span>
        </StatusPill>
      ) : null}
    </>
  );
}

const pagingLink =
  'inline-flex min-h-11 items-center rounded-md border border-gray-300 bg-white px-4 text-sm font-medium text-gray-700 [@media(hover:hover)]:hover:bg-gray-50';

/** Cursor paging: First page (when on a later page) and Next page (when the answer has page.next_cursor). */
export function CursorPaging({ firstHref, nextHref }: { firstHref: string | null; nextHref: string | null }) {
  if (!firstHref && !nextHref) return null;
  return (
    <nav className="flex flex-wrap gap-2 pt-4" data-testid="deals-paging">
      {firstHref ? (
        <a href={firstHref} className={pagingLink}>
          {DEALS_TEXT.firstPage}
        </a>
      ) : null}
      {nextHref ? (
        <a href={nextHref} className={pagingLink} data-testid="deals-next-page">
          {DEALS_TEXT.nextPage}
        </a>
      ) : null}
    </nav>
  );
}

export function BackLink({ href }: { href: string }) {
  return (
    <a href={href} className="mb-4 inline-flex min-h-11 items-center text-sm font-medium text-primary-600 hover:text-primary-700">
      {DEALS_TEXT.back}
    </a>
  );
}

export function withQuery(path: string, q: Record<string, string | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v) p.set(k, v);
  const s = p.toString();
  return s ? `${path}?${s}` : path;
}
