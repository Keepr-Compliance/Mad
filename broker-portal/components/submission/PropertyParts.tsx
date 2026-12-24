/**
 * The top of the review page: back link, address card with the status pill, and the grid of details. Moved here from
 * app/dashboard/submissions/[id]/page.tsx (BACKLOG-4295) so My deals shows a deal with the same parts. Server-renderable.
 */

import type { ReactNode } from 'react';
import Link from 'next/link';
import { ArrowLeft } from 'lucide-react';

/** The names of the details both pages show. */
export const DETAIL_LABELS = {
  type: 'Transaction Type',
  listingPrice: 'Listing Price',
  salePrice: 'Sale Price',
  started: 'Started',
  closed: 'Closed',
  commissionOffered: 'Commission Offered',
  commissionActual: 'Commission Actual',
} as const;

export function PageBackLink({ href, prefetch, children }: { href: string; prefetch?: false; children: ReactNode }) {
  return (
    <Link href={href} prefetch={prefetch} className="inline-flex items-center text-sm text-gray-500 hover:text-gray-700">
      <ArrowLeft className="h-4 w-4 mr-1" />
      {children}
    </Link>
  );
}

export function PropertyHeader({
  heading,
  line,
  status,
  statusClass,
  children,
}: {
  /** The page's own h1. */
  heading: ReactNode;
  line: ReactNode;
  status: string;
  statusClass: string;
  /** DetailItem cells. */
  children: ReactNode;
}) {
  return (
    <div className="bg-white shadow-sm border border-gray-200 rounded-lg overflow-hidden">
      <div className="px-6 py-5 border-b border-gray-200">
        <div className="flex justify-between items-start">
          <div>
            {heading}
            <p className="mt-1 text-sm text-gray-500">{line}</p>
          </div>
          <span className={`inline-flex items-center px-3 py-1 rounded-full text-sm font-medium ${statusClass}`}>{status}</span>
        </div>
      </div>

      {/* Transaction Details */}
      <div className="px-6 py-5 grid grid-cols-2 md:grid-cols-4 gap-6">{children}</div>
    </div>
  );
}

export function DetailItem({ label, value }: { label: string; value: string | null }) {
  return (
    <div>
      <dt className="text-sm font-medium text-gray-500">{label}</dt>
      <dd className="mt-1 text-sm text-gray-900 capitalize">{value || '-'}</dd>
    </div>
  );
}
