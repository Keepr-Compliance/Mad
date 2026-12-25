'use client';

/**
 * DecisionTable - the list page's Table view (BACKLOG-4292), as in the approved mock:
 * ID, Title, Backlog item, Status, Answer, Last activity, Last by, Msgs. ID, Backlog
 * item and Last activity headers set the shared sort (no direction toggle; the mock's
 * rule). Below md the rows become stacked link cards, as in the mock.
 * Same rows, same order as the Cards view: both render the list response as given.
 */

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ChevronDown, ChevronsUpDown, MessageSquare } from 'lucide-react';
import { Table, TableBody, TableHead } from '@keepr/design-system';
import type { DecisionSort, PmDecision } from '@/lib/pm-types';
import { itemRef } from '@/lib/pm-decision-display';
import { formatDate } from '../../components/TaskTableHeader';
import { TaskStatusBadge } from '../../components/TaskStatusBadge';
import { DecisionStatusBadge } from './DecisionStatusBadge';
import { DecisionChosen, DecisionLastBy } from './DecisionListParts';

interface DecisionTableProps {
  decisions: PmDecision[];
  sort: DecisionSort;
  onSort: (sort: DecisionSort) => void;
}

function SortHead({ label, sortKey, sort, onSort }: { label: string; sortKey: DecisionSort; sort: DecisionSort; onSort: (s: DecisionSort) => void }) {
  const on = sort === sortKey;
  return (
    <th
      scope="col"
      aria-sort={on ? (sortKey === 'item' ? 'ascending' : 'descending') : undefined}
      className={`px-4 py-3 text-left text-xs font-medium uppercase tracking-wider whitespace-nowrap cursor-pointer select-none hover:bg-gray-100 transition-colors ${
        on ? 'text-primary-600' : 'text-gray-500'
      }`}
    >
      <button type="button" className="inline-flex items-center uppercase tracking-wider" onClick={() => onSort(sortKey)}>
        {label}
        {on ? (
          <ChevronDown className="h-3.5 w-3.5 ml-1 text-primary-600" />
        ) : (
          <ChevronsUpDown className="h-3.5 w-3.5 ml-1 text-gray-400" />
        )}
      </button>
    </th>
  );
}

function PlainHead({ label }: { label: string }) {
  return (
    <th scope="col" className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
      {label}
    </th>
  );
}

function ItemCell({ d }: { d: PmDecision }) {
  return (
    <>
      <div className="flex items-center gap-2">
        <span className="font-mono text-xs text-gray-500 whitespace-nowrap">{itemRef(d.item)}</span>
        <TaskStatusBadge status={d.item.status} />
      </div>
      <div className="text-xs text-gray-500 truncate max-w-[16rem] mt-0.5">{d.item.title}</div>
    </>
  );
}

function Msgs({ d }: { d: PmDecision }) {
  return (
    <span className="inline-flex items-center gap-1">
      <MessageSquare className="h-3.5 w-3.5 text-gray-400" />
      {d.comment_count}
    </span>
  );
}

export function DecisionTable({ decisions, sort, onSort }: DecisionTableProps) {
  const router = useRouter();
  const href = (d: PmDecision) => `/dashboard/pm/decisions/${d.id}`;
  return (
    <>
      <div className="hidden md:block bg-white rounded-lg border border-gray-200 overflow-hidden">
        <div className="overflow-x-auto">
          <Table>
            <TableHead>
              <tr>
                <SortHead label="ID" sortKey="number" sort={sort} onSort={onSort} />
                <PlainHead label="Title" />
                <SortHead label="Backlog item" sortKey="item" sort={sort} onSort={onSort} />
                <PlainHead label="Status" />
                <PlainHead label="Answer" />
                <SortHead label="Last activity" sortKey="activity" sort={sort} onSort={onSort} />
                <PlainHead label="Last by" />
                <PlainHead label="Msgs" />
              </tr>
            </TableHead>
            <TableBody>
              {decisions.map((d) => (
                <tr
                  key={d.id}
                  data-testid="decision-row"
                  className="hover:bg-gray-50 cursor-pointer transition-colors"
                  onClick={() => router.push(href(d))}
                >
                  <td className="px-4 py-3 whitespace-nowrap text-sm text-gray-500 font-mono">D-{d.decision_number}</td>
                  <td className="px-4 py-3 text-sm text-gray-900 font-medium min-w-[16rem] max-w-sm">
                    <Link href={href(d)} className="hover:text-primary-600 hover:underline line-clamp-2" onClick={(e) => e.stopPropagation()}>
                      {d.title}
                    </Link>
                  </td>
                  <td className="px-4 py-3 min-w-[14rem]">
                    <ItemCell d={d} />
                  </td>
                  <td className="px-4 py-3 whitespace-nowrap">
                    <DecisionStatusBadge status={d.status} />
                  </td>
                  <td className="px-4 py-3 text-sm max-w-[14rem] truncate">
                    <DecisionChosen decision={d} />
                  </td>
                  <td className="px-4 py-3 whitespace-nowrap text-sm text-gray-500">{formatDate(d.last_activity_at)}</td>
                  <td className="px-4 py-3 whitespace-nowrap" data-testid="row-last-by">
                    <DecisionLastBy decision={d} />
                  </td>
                  <td className="px-4 py-3 whitespace-nowrap text-sm text-gray-500">
                    <Msgs d={d} />
                  </td>
                </tr>
              ))}
            </TableBody>
          </Table>
        </div>
      </div>
      <div className="md:hidden space-y-3">
        {decisions.map((d) => (
          <Link
            key={d.id}
            href={href(d)}
            className="block bg-white rounded-lg border border-gray-200 p-4 hover:bg-gray-50"
          >
            <div className="flex items-center justify-between gap-2 mb-1">
              <span className="text-sm text-gray-500 font-mono">D-{d.decision_number}</span>
              <DecisionStatusBadge status={d.status} />
            </div>
            <p className="text-sm font-medium text-gray-900">{d.title}</p>
            <div className="mt-2 pt-2 border-t border-gray-100">
              <ItemCell d={d} />
            </div>
            {d.status === 'answered' && (
              <div className="mt-2 text-sm">
                <DecisionChosen decision={d} />
              </div>
            )}
            <div className="mt-3 flex items-center gap-2 text-xs text-gray-500 flex-wrap">
              <DecisionLastBy decision={d} />
              <span>{formatDate(d.last_activity_at)}</span>
              <span className="ml-auto">
                <Msgs d={d} />
              </span>
            </div>
          </Link>
        ))}
      </div>
    </>
  );
}
