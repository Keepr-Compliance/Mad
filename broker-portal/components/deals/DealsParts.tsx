/**
 * My deals (BACKLOG-4295): the refusal notice, the status words and colours, and date-only formatting. Server-renderable.
 */

import { Alert } from '@keepr/design-system';
import { StatusPill } from '@keepr/ui';
import { DEALS_TEXT, REFUSAL_TEXT } from '@/lib/deals/text';
import type { WebRefusal } from '@/lib/deals/types';
import type { MessageLink } from '@/lib/deals/webReads';
import { formatUsAddress } from '@/lib/submissions/formatUsAddress';
import { getStatusColor } from '@/lib/utils';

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

/** Street and city line, by the Submissions list's rule; a trailing country is dropped as the desktop does. */
export function dealAddress(d: { address: string | null; city: string | null; state: string | null }) {
  return formatUsAddress(d.address?.replace(/,\s*(USA|US)$/i, ''), d.city, d.state);
}

export function dealStatusLabel(status: string | null): string {
  return (status && DEALS_TEXT.status[status]) || status || '-';
}

/** The review page's pill colours (lib/utils getStatusColor) for a deal's own statuses, matched to the desktop's hues. */
export function dealStatusClass(status: string | null): string {
  return getStatusColor(status === 'active' ? 'approved' : status === 'pending' ? 'under_review' : '');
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
