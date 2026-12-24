/**
 * My deals — BACKLOG-4295 PR-2. The signed-in person's own deals saved to Keepr Cloud, read-only.
 *
 * Every read is web_list_deals through the session client (lib/deals/webReads.ts); the database decides who may read
 * (not_signed_in, impersonating, not_entitled, the read budget) and this page shows its refusal in words. A support
 * session is refused before any call. Phone: one card per deal (md:hidden); wide: a table (hidden md:block); both
 * render the same rows. Re-read on focus and every 60 s (DealsAutoRefresh); nothing is cached.
 */

import { PageHeader } from '@keepr/design-system';
import { ListCard, SegmentedTabs } from '@keepr/ui';
import { EmptyState, InboxIcon } from '@/components/ui/EmptyState';
import { DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import { CursorPaging, DEALS_BASE, DealRefusal, StatusTag, formatDay, withQuery } from '@/components/deals/DealsParts';
import { DEALS_TEXT } from '@/lib/deals/text';
import { listDeals, openDealsReader, type DealRow } from '@/lib/deals/webReads';
import { formatDate } from '@/lib/utils';

interface PageProps {
  searchParams: Promise<{ status?: string; cursor?: string }>;
}

const STATUSES = ['active', 'pending', 'closed'] as const;

function DealsTable({ rows, showSavedFrom }: { rows: DealRow[]; showSavedFrom: boolean }) {
  const th = 'px-6 py-3 text-left text-xs font-medium uppercase tracking-wider text-gray-500';
  return (
    <table className="min-w-full divide-y divide-gray-200">
      <thead className="bg-gray-50">
        <tr>
          <th className={th}>{DEALS_TEXT.field.address}</th>
          <th className={th}>{DEALS_TEXT.field.status}</th>
          <th className={th}>{DEALS_TEXT.field.closing}</th>
          <th className={th}>{DEALS_TEXT.tabs.todos}</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-gray-200 bg-white">
        {rows.map((d) => (
          <tr key={d.deal_id} className="hover:bg-gray-50">
            <td className="px-6 py-4">
              <a href={`${DEALS_BASE}/${d.deal_id}`} className="text-sm font-medium text-primary-600 hover:underline">
                {d.address ?? '-'}
              </a>
              <div className="text-xs text-gray-500">{DEALS_TEXT.savedAt(formatDate(d.saved_at))}</div>
              {showSavedFrom && typeof d.saved_from === 'number' ? (
                <div className="text-xs text-gray-500" data-testid="deal-saved-from">{DEALS_TEXT.savedFrom(d.saved_from)}</div>
              ) : null}
            </td>
            <td className="px-6 py-4 whitespace-nowrap">
              <StatusTag status={d.status} />
            </td>
            <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-700">{formatDay(d.deadlines?.closing_deadline)}</td>
            <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-700">
              {d.todos_open_required ? DEALS_TEXT.openTodos(d.todos_open_required) : '-'}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default async function MyDealsPage({ searchParams }: PageProps) {
  const { status: statusParam, cursor: cursorParam } = await searchParams;
  const status = STATUSES.find((s) => s === statusParam) ?? null;
  const cursor = typeof cursorParam === 'string' && cursorParam ? cursorParam : null;

  const reader = await openDealsReader();
  const answer = reader.ok ? await listDeals(reader.client, { status, cursor }) : reader;

  // The same deal saved from two computers is two rows; their computer number tells them apart. With one computer
  // (copy.computers, reader 20261118160000:76) there is nothing to tell apart, so nothing extra is shown.
  const showSavedFrom = answer.ok && (answer.result.copy?.computers ?? 0) > 1;

  const tabs = [
    { value: 'all', label: DEALS_TEXT.statusAll, href: DEALS_BASE },
    ...STATUSES.map((s) => ({ value: s, label: DEALS_TEXT.status[s], href: withQuery(DEALS_BASE, { status: s }) })),
  ];

  return (
    <div className="max-w-7xl mx-auto">
      <DealsAutoRefresh />
      <PageHeader phoneHideTitle title={DEALS_TEXT.title} subtitle={DEALS_TEXT.subtitle} />
      {!answer.ok ? (
        <DealRefusal refusal={answer.refusal} />
      ) : (
        <div className="space-y-4">
          <SegmentedTabs items={tabs} value={status ?? 'all'} ariaLabel={DEALS_TEXT.field.status} />
          {answer.result.deals.length === 0 ? (
            <div className="rounded-lg border border-gray-200 bg-white">
              <EmptyState title={DEALS_TEXT.empty} icon={<InboxIcon />} />
            </div>
          ) : (
            <>
              <ul className="flex flex-col gap-2 md:hidden" data-testid="deals-phone-list">
                {answer.result.deals.map((d) => (
                  <li key={d.deal_id}>
                    <ListCard
                      href={`${DEALS_BASE}/${d.deal_id}`}
                      title={d.address ?? '-'}
                      meta={<StatusTag status={d.status} />}
                      secondary={
                        <>
                          <span className="block">
                            {d.todos_open_required ? DEALS_TEXT.openTodos(d.todos_open_required) : DEALS_TEXT.savedAt(formatDate(d.saved_at))}
                          </span>
                          {showSavedFrom && typeof d.saved_from === 'number' ? (
                            <span className="block" data-testid="deal-saved-from">{DEALS_TEXT.savedFrom(d.saved_from)}</span>
                          ) : null}
                        </>
                      }
                    />
                  </li>
                ))}
              </ul>
              <div
                className="hidden md:block overflow-hidden rounded-lg border border-gray-200 bg-white shadow-sm"
                data-testid="deals-wide-list"
              >
                <DealsTable rows={answer.result.deals} showSavedFrom={showSavedFrom} />
              </div>
            </>
          )}
          <CursorPaging
            firstHref={cursor ? withQuery(DEALS_BASE, { status }) : null}
            nextHref={answer.result.page?.next_cursor ? withQuery(DEALS_BASE, { status, cursor: answer.result.page.next_cursor }) : null}
          />
        </div>
      )}
    </div>
  );
}
