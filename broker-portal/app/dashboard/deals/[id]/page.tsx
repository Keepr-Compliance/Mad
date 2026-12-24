/**
 * One deal — BACKLOG-4295 PR-2, read-only: one page laid out as the submission review page and built from its parts
 * (components/submission/PropertyParts.tsx, ChecklistParts.tsx, ConversationParts.tsx): the address card with
 * its details, the checklists, the messages, then the contacts, which the review page does not have. What belongs to a review (status history, versions, the decision
 * bar, a broker's ticks) has no counterpart on a person's own deal and is not here.
 *
 * Reads, one after another: web_get_deal, plus one re-call per checklist when checklists.more is true, then one page of
 * web_list_deal_messages (at most 12 in all). The database answers `busy` to two at once. Every read goes through
 * lib/deals/webReads.ts (session client, web_* only); refusals are shown in words.
 */

import { DealChecklists } from '@/components/deals/DealChecklists';
import { DealContacts } from '@/components/deals/DealContacts';
import { DealMessages } from '@/components/deals/DealMessages';
import { DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import { DealRefusal, dealAddress, dealStatusClass, dealStatusLabel, formatDay } from '@/components/deals/DealsParts';
import { DETAIL_LABELS, DetailItem, PageBackLink, PropertyHeader } from '@/components/submission/PropertyParts';
import { DEALS_BASE, oneParam } from '@/lib/deals/listUrl';
import { DEALS_TEXT, typeLabel } from '@/lib/deals/text';
import {
  getDeal,
  listDealMessages,
  openDealsReader,
  type DealFrame,
  type MessageChannel,
  type MessagesFrame,
  type WebAnswer,
} from '@/lib/deals/webReads';
import { actualCell, offeredCell, readCommission } from '@/lib/submissions/commission';
import { formatCurrency, formatRelativeTime } from '@/lib/utils';

interface PageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

function Header({ deal }: { deal: DealFrame['deal'] }) {
  const { street, cityLine } = dealAddress(deal);
  const d = deal.details ?? {};
  const commission = readCommission(d);
  const money = (v: unknown) => formatCurrency(typeof v === 'number' ? v : null);
  return (
    <PropertyHeader
      heading={<h1 className="text-2xl font-bold text-gray-900 break-words">{street}</h1>}
      line={
        <>
          {cityLine ? <span className="block">{cityLine}</span> : null}
          {deal.saved_at ? <span className="block">{DEALS_TEXT.savedAt(formatRelativeTime(deal.saved_at))}</span> : null}
        </>
      }
      status={dealStatusLabel(deal.status)}
      statusClass={dealStatusClass(deal.status)}
    >
      <DetailItem label={DETAIL_LABELS.type} value={typeLabel(deal.transaction_type)} />
      <DetailItem label={DETAIL_LABELS.listingPrice} value={money(d.listing_price)} />
      <DetailItem label={DETAIL_LABELS.salePrice} value={money(d.sale_price)} />
      <DetailItem label={DETAIL_LABELS.started} value={formatDay(deal.started_on)} />
      <DetailItem label={DETAIL_LABELS.closed} value={formatDay(deal.closed_on)} />
      <DetailItem label={DETAIL_LABELS.commissionOffered} value={offeredCell(commission)} />
      <DetailItem label={DETAIL_LABELS.commissionActual} value={actualCell(commission)} />
      <DetailItem label={DEALS_TEXT.closingDate} value={formatDay(d.closing_deadline)} />
    </PropertyHeader>
  );
}

export default async function MyDealPage({ params, searchParams }: PageProps) {
  const { id } = await params;
  const q = await searchParams;
  const channel: MessageChannel | null = q.messages === 'email' || q.messages === 'text' ? q.messages : null;
  const cursor = oneParam(q.cursor);

  const reader = await openDealsReader();
  const deal = reader.ok ? await getDeal(reader.client, id) : reader;
  let messages: WebAnswer<MessagesFrame> | null = null;
  if (reader.ok && deal.ok) messages = await listDealMessages(reader.client, id, channel, cursor);

  return (
    <div className="max-w-7xl mx-auto space-y-6 pb-24">
      <DealsAutoRefresh />
      <PageBackLink href={DEALS_BASE} prefetch={false}>
        {DEALS_TEXT.back}
      </PageBackLink>
      {!deal.ok ? (
        <DealRefusal refusal={deal.refusal} />
      ) : (
        <>
          <Header deal={deal.result.deal.deal} />
          <DealChecklists checklists={deal.result.checklists.checklists} cut={deal.result.todosCut} />
          {messages?.ok ? (
            <DealMessages
              key={`${channel}|${cursor}`}
              base={`${DEALS_BASE}/${id}`}
              frame={messages.result}
              channel={channel}
              cursor={cursor}
              trail={oneParam(q.trail)}
            />
          ) : messages ? (
            <DealRefusal refusal={messages.refusal} />
          ) : null}
          <DealContacts frame={deal.result.deal} />
        </>
      )}
    </div>
  );
}
