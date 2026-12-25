import Link from 'next/link';
import { paginationButtonClasses } from '@keepr/design-system';

interface SubmissionPaginationProps {
  currentPage: number;
  totalPages: number;
  baseUrl: string;
}

/**
 * Build the href for a specific page number.
 * If the baseUrl already has query params (e.g., ?status=submitted),
 * append &page=N. Otherwise, append ?page=N.
 * Page 1 omits the page param entirely for cleaner URLs.
 */
function buildPageUrl(baseUrl: string, page: number): string {
  if (page <= 1) {
    return baseUrl;
  }
  const separator = baseUrl.includes('?') ? '&' : '?';
  return `${baseUrl}${separator}page=${page}`;
}

/**
 * Server-rendered pagination component for the submission list.
 * Uses Next.js Link for server-side navigation (no client state).
 */
export function SubmissionPagination({
  currentPage,
  totalPages,
  baseUrl,
}: SubmissionPaginationProps) {
  return (
    <PaginationBar
      label={`Page ${currentPage} of ${totalPages}`}
      previousHref={currentPage > 1 ? buildPageUrl(baseUrl, currentPage - 1) : null}
      nextHref={currentPage < totalPages ? buildPageUrl(baseUrl, currentPage + 1) : null}
    />
  );
}

/** Previous / Next, each a link or, with no page there, its disabled look. `label` is the text on the left. */
export function PaginationBar({
  label,
  previousHref,
  nextHref,
  prefetch,
}: {
  label?: string;
  previousHref: string | null;
  nextHref: string | null;
  prefetch?: false;
}) {
  const button = (href: string | null, text: string) =>
    href ? (
      <Link href={href} prefetch={prefetch} className={paginationButtonClasses}>
        {text}
      </Link>
    ) : (
      <span className={`${paginationButtonClasses} opacity-50 cursor-not-allowed pointer-events-none`}>{text}</span>
    );
  return (
    <div className="flex items-center justify-between px-4 py-3 bg-gray-50 border-t border-gray-200">
      <span className="text-sm text-gray-600">{label}</span>
      <div className="flex gap-2">
        {button(previousHref, 'Previous')}
        {button(nextHref, 'Next')}
      </div>
    </div>
  );
}
