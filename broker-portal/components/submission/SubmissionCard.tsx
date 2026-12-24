/**
 * The phone card for one submission, shared by the Submissions list and the
 * dashboard's Recent Submissions (BACKLOG-3904). Street / city line on the
 * left, status pill over price on the right, "agent · type · date" underneath.
 *
 * The whole card is one link: one tab stop, named by its content. A plain
 * <Link> click already starts the top loading bar (NavigationProgress listens
 * for anchor clicks). Hover colour applies only where a pointer can hover.
 * Callers show it below md only (their wrapper is md:hidden).
 */

import { PropertyCard } from './ListParts';
import { formatCurrency, formatRelativeTime, getStatusColor, formatStatus } from '@/lib/utils';
import { formatUsAddress } from '@/lib/submissions/formatUsAddress';

export interface SubmissionCardData {
  id: string;
  property_address: string;
  property_city: string | null;
  property_state: string | null;
  transaction_type: string;
  listing_price: number | null;
  sale_price: number | null;
  status: string;
  created_at: string;
}

function capitalize(text: string | null | undefined): string {
  const t = (text ?? '').trim();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

export function SubmissionCard({ submission, agent }: { submission: SubmissionCardData; agent?: string | null }) {
  const { street, cityLine } = formatUsAddress(
    submission.property_address,
    submission.property_city,
    submission.property_state
  );
  const meta = [agent, capitalize(submission.transaction_type), formatRelativeTime(submission.created_at)]
    .filter(Boolean)
    .join(' · ');

  return (
    <PropertyCard
      href={`/dashboard/submissions/${submission.id}`}
      slot="submission-card"
      street={street}
      cityLine={cityLine}
      status={formatStatus(submission.status)}
      statusClass={getStatusColor(submission.status)}
      price={formatCurrency(submission.sale_price || submission.listing_price)}
      meta={meta}
    />
  );
}
