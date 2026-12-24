/**
 * My deals — BACKLOG-4295 PR-2. The signed-in person's own deals saved to Keepr Cloud, read-only.
 *
 * Every read is web_list_deals through the session client (lib/deals/webReads.ts); the database decides who may read
 * (not_signed_in, impersonating, not_entitled, the read budget) and this page shows its refusal in words. A support
 * session is refused before any call. Re-read on focus and every 60 s (DealsAutoRefresh); nothing is cached.
 *
 * Laid out as the desktop's Transactions list: one card per deal at every width (address, then status and type), and
 * the filters Active, Closed, All in that order. Unlike the desktop the page opens on All, so a person whose deals are
 * all closed does not meet the "no deals yet" text.
 */

import { PageHeader } from '@keepr/design-system';
import { ListCard, SegmentedTabs } from '@keepr/ui';
import { EmptyState, InboxIcon } from '@/components/ui/EmptyState';
import { DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import { CursorPaging, DEALS_BASE, DealRefusal, StatusTag, TypeTag, addressLabel, withQuery } from '@/components/deals/DealsParts';
import { DEALS_TEXT } from '@/lib/deals/text';
import { listDeals, openDealsReader } from '@/lib/deals/webReads';
import { formatRelativeTime } from '@/lib/utils';

interface PageProps {
  searchParams: Promise<{ status?: string; cursor?: string }>;
}

const STATUSES = ['active', 'closed'] as const;

export default async function MyDealsPage({ searchParams }: PageProps) {
  const { status: statusParam, cursor: cursorParam } = await searchParams;
  const status = STATUSES.find((s) => s === statusParam) ?? null;
  const cursor = typeof cursorParam === 'string' && cursorParam ? cursorParam : null;

  const reader = await openDealsReader();
  const answer = reader.ok ? await listDeals(reader.client, { status, cursor }) : reader;

  // The same deal saved from two computers is two rows; their computer number tells them apart. With one computer
  // (copy.computers, reader 20261118160000:76) there is nothing to tell apart, so nothing extra is shown.
  const showSavedFrom = answer.ok && (answer.result.copy?.computers ?? 0) > 1;

  const filters = [
    ...STATUSES.map((s) => ({ value: s as string, label: DEALS_TEXT.status[s], href: withQuery(DEALS_BASE, { status: s }) })),
    { value: 'all', label: DEALS_TEXT.statusAll, href: DEALS_BASE },
  ];

  return (
    <div className="max-w-7xl mx-auto">
      <DealsAutoRefresh />
      <PageHeader phoneHideTitle title={DEALS_TEXT.title} subtitle={DEALS_TEXT.subtitle} />
      {!answer.ok ? (
        <DealRefusal refusal={answer.refusal} />
      ) : (
        <div className="space-y-4">
          <SegmentedTabs items={filters} value={status ?? 'all'} ariaLabel={DEALS_TEXT.statusName} />
          {answer.result.deals.length === 0 ? (
            <div className="rounded-lg border border-gray-200 bg-white">
              <EmptyState title={DEALS_TEXT.empty} icon={<InboxIcon />} />
            </div>
          ) : (
            <ul className="flex flex-col gap-2 md:gap-3" data-testid="deals-list">
              {answer.result.deals.map((d) => (
                <li key={d.deal_id}>
                  <ListCard
                    href={`${DEALS_BASE}/${d.deal_id}`}
                    title={addressLabel(d.address)}
                    secondary={
                      <>
                        <span className="flex flex-wrap items-center gap-1.5" data-testid="deal-status-type">
                          <StatusTag status={d.status} />
                          <TypeTag type={d.transaction_type} />
                        </span>
                        {d.todos_open_required ? <span className="mt-1 block">{DEALS_TEXT.openTodos(d.todos_open_required)}</span> : null}
                        {d.saved_at ? <span className="mt-1 block">{DEALS_TEXT.savedAt(formatRelativeTime(d.saved_at))}</span> : null}
                        {showSavedFrom && typeof d.saved_from === 'number' ? (
                          <span className="block" data-testid="deal-saved-from">
                            {DEALS_TEXT.savedFrom(d.saved_from)}
                          </span>
                        ) : null}
                      </>
                    }
                  />
                </li>
              ))}
            </ul>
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
