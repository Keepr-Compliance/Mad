/**
 * My deals — BACKLOG-4295 PR-2. The signed-in person's own deals saved to Keepr Cloud, read-only.
 *
 * Every read is web_list_deals through the session client (lib/deals/webReads.ts); the database decides who may read
 * (not_signed_in, impersonating, not_entitled, the read budget) and this page shows its refusal in words. A support
 * session is refused before any call. Re-read on focus and every 60 s (DealsAutoRefresh); nothing is cached.
 *
 * Laid out as the Submissions list and built from its parts (components/submission/ListParts.tsx): search and status
 * filter, a table from md up, cards below. The reader returns no price and no total, so there is no Price column and
 * paging is Previous / Next without a page count.
 */

import { PageHeader } from '@keepr/design-system';
import { EmptyFiltered, EmptyState, InboxIcon } from '@/components/ui/EmptyState';
import { DealFilters } from '@/components/deals/DealFilters';
import { DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import { DealRefusal, dealAddress, dealStatusClass, dealStatusLabel } from '@/components/deals/DealsParts';
import { LIST_HEADERS, LIST_ROW_CLASS, ListTable, PropertyCard, PropertyCell, StatusCell, listFrameClass } from '@/components/submission/ListParts';
import { PaginationBar } from '@/components/submission/SubmissionPagination';
import { SubmissionRow } from '@/components/submission/SubmissionRow';
import { DEALS_BASE, cursorLinks, oneParam, parseSearch, parseStatus } from '@/lib/deals/listUrl';
import { DEALS_TEXT, typeLabel } from '@/lib/deals/text';
import { listDeals, openDealsReader } from '@/lib/deals/webReads';
import { formatRelativeTime } from '@/lib/utils';

interface PageProps {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

export default async function MyDealsPage({ searchParams }: PageProps) {
  const q = await searchParams;
  const status = parseStatus(oneParam(q.status));
  const search = parseSearch(oneParam(q.search));
  const cursor = oneParam(q.cursor);

  const reader = await openDealsReader();
  const answer = reader.ok ? await listDeals(reader.client, { status, search, cursor }) : reader;

  // The same deal saved from two computers is two rows; their computer number tells them apart. With one computer
  // (copy.computers, reader 20261118160000:76) there is nothing to tell apart, so nothing extra is shown.
  const showSavedFrom = answer.ok && (answer.result.copy?.computers ?? 0) > 1;
  const rows = answer.ok
    ? answer.result.deals.map((d) => ({
        id: d.deal_id,
        href: `${DEALS_BASE}/${d.deal_id}`,
        ...dealAddress(d),
        type: d.transaction_type ? typeLabel(d.transaction_type) : null,
        status: d.status,
        saved: d.saved_at ? formatRelativeTime(d.saved_at) : null,
        todos: d.todos_open_required ? DEALS_TEXT.openTodos(d.todos_open_required) : null,
        savedFrom: showSavedFrom && typeof d.saved_from === 'number' ? DEALS_TEXT.savedFrom(d.saved_from) : null,
      }))
    : [];
  const links = cursorLinks(
    DEALS_BASE,
    { status, search },
    { cursor, trail: oneParam(q.trail), next: answer.ok ? answer.result.page?.next_cursor ?? null : null }
  );

  return (
    <div className="max-w-7xl mx-auto">
      <DealsAutoRefresh />
      <PageHeader phoneHideTitle title={DEALS_TEXT.title} subtitle={DEALS_TEXT.subtitle} />
      {!answer.ok ? (
        <DealRefusal refusal={answer.refusal} />
      ) : (
        <div className="space-y-6 max-md:space-y-3">
          <DealFilters status={status} search={search} />
          <div className={listFrameClass(rows.length > 0)}>
            {rows.length === 0 ? (
              status || search || cursor ? (
                <EmptyFiltered title={DEALS_TEXT.emptyFiltered} />
              ) : (
                <EmptyState icon={<InboxIcon />} title={DEALS_TEXT.empty} description={DEALS_TEXT.emptyLine} />
              )
            ) : (
              <>
                <div className="flex flex-col gap-2 md:hidden" data-testid="deals-phone-list">
                  {rows.map((r) => (
                    <PropertyCard
                      key={r.id}
                      href={r.href}
                      prefetch={false}
                      slot="deal-card"
                      street={r.street}
                      cityLine={r.cityLine}
                      status={dealStatusLabel(r.status)}
                      statusClass={dealStatusClass(r.status)}
                      meta={
                        <>
                          <span className="block truncate">{[r.type, r.saved && DEALS_TEXT.savedAt(r.saved)].filter(Boolean).join(' · ')}</span>
                          {[r.todos, r.savedFrom].filter(Boolean).map((line) => (
                            <span key={line} className="block truncate">
                              {line}
                            </span>
                          ))}
                        </>
                      }
                    />
                  ))}
                </div>
                <div data-testid="deals-wide-list" className="max-md:hidden">
                  <ListTable headers={[LIST_HEADERS.property, LIST_HEADERS.type, LIST_HEADERS.status, DEALS_TEXT.savedOnline]}>
                    {rows.map((r) => (
                      <SubmissionRow key={r.id} href={r.href} className={LIST_ROW_CLASS}>
                        <PropertyCell href={r.href} prefetch={false} street={r.street} cityLine={r.cityLine}>
                          {[r.todos, r.savedFrom].filter(Boolean).map((line) => (
                            <div key={line} className="text-xs text-gray-500">
                              {line}
                            </div>
                          ))}
                        </PropertyCell>
                        <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-700">{r.type ?? '-'}</td>
                        <StatusCell label={dealStatusLabel(r.status)} colorClass={dealStatusClass(r.status)} />
                        <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">{r.saved ?? '-'}</td>
                      </SubmissionRow>
                    ))}
                  </ListTable>
                </div>
              </>
            )}
            {links.previousHref || links.nextHref ? <PaginationBar {...links} prefetch={false} /> : null}
          </div>
        </div>
      )}
    </div>
  );
}
