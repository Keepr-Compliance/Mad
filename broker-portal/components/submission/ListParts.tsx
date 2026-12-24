/**
 * The pieces of the Submissions list that another list can share: the phone card's body, the md+ table and its property
 * cell. Moved here from SubmissionCard.tsx and app/dashboard/submissions/page.tsx (BACKLOG-4295) so My deals lists deals
 * with the same parts. Server-renderable.
 */

import type { ReactNode } from 'react';
import Link from 'next/link';

/** The frame around the table; below md the cards sit straight on the page background when there are rows. */
export function listFrameClass(hasRows: boolean): string {
  return `bg-white rounded-lg shadow-sm border border-gray-200 overflow-hidden md:overflow-x-auto${
    hasRows ? ' max-md:overflow-visible max-md:rounded-none max-md:border-0 max-md:bg-transparent max-md:shadow-none' : ''
  }`;
}

export function ListTable({ headers, children }: { headers: string[]; children: ReactNode }) {
  return (
    <table className="min-w-full divide-y divide-gray-200 max-md:hidden">
      <thead className="bg-gray-50">
        <tr>
          {headers.map((h) => (
            <th key={h} className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="bg-white divide-y divide-gray-200">{children}</tbody>
    </table>
  );
}

/** The names of the columns both lists show. */
export const LIST_HEADERS = { property: 'Property', type: 'Type', status: 'Status' } as const;

/** Every row of either table. */
export const LIST_ROW_CLASS = 'hover:bg-gray-50 transition-colors cursor-pointer group';

/** The street is the row's keyboard stop and accessible name (the row itself is a <tr>, which cannot be a link). */
export function PropertyCell({
  href,
  prefetch,
  street,
  cityLine,
  children,
}: {
  href: string;
  prefetch?: false;
  street: string;
  cityLine: string | null;
  /** More lines under the address. */
  children?: ReactNode;
}) {
  return (
    <td className="px-6 py-4 whitespace-nowrap">
      <div className="text-sm font-medium text-gray-900">
        <Link
          href={href}
          prefetch={prefetch}
          className="rounded-sm hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 focus-visible:ring-offset-1"
        >
          {street}
        </Link>
      </div>
      {cityLine && <div className="text-sm text-gray-500">{cityLine}</div>}
      {children}
    </td>
  );
}

export function StatusCell({ label, colorClass }: { label: string; colorClass: string }) {
  return (
    <td className="px-6 py-4 whitespace-nowrap">
      <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${colorClass}`}>{label}</span>
    </td>
  );
}

/** The phone card: address on the left, status pill (over a price, when the list has one) on the right, a line underneath. */
export function PropertyCard({
  href,
  prefetch,
  slot,
  street,
  cityLine,
  status,
  statusClass,
  price,
  meta,
}: {
  href: string;
  prefetch?: false;
  slot: string;
  street: string;
  cityLine: string | null;
  status: string;
  statusClass: string;
  price?: string;
  meta: ReactNode;
}) {
  return (
    <Link
      href={href}
      prefetch={prefetch}
      data-slot={slot}
      className="grid grid-cols-[minmax(0,1fr)_auto] grid-rows-[auto_auto_1fr_auto] gap-x-3 rounded-[10px] border border-gray-200 bg-white p-3 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 focus-visible:ring-offset-2 [@media(hover:hover)]:hover:bg-gray-50"
    >
      <div className="col-start-1 row-span-3 row-start-1 min-w-0">
        <div className="text-[15px] font-semibold leading-[1.3] text-gray-900">{street}</div>
        {cityLine && <div className="mt-[3px] text-[13px] text-gray-500">{cityLine}</div>}
      </div>
      <div className="col-start-2 row-start-1 self-start justify-self-end">
        <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${statusClass}`}>{status}</span>
      </div>
      {price !== undefined && (
        <div className="col-start-2 row-start-2 mt-[3px] justify-self-end text-[13px] font-semibold text-gray-900">{price}</div>
      )}
      <div className="col-start-1 row-start-4 mt-[3px] min-w-0 truncate text-xs text-gray-500">{meta}</div>
    </Link>
  );
}
