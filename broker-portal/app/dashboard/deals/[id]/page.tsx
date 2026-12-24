/**
 * One deal — BACKLOG-4295 PR-2, read-only, laid out as the desktop's transaction details: an Overview tab (Summary,
 * the checklist line, Key Contacts), a Messages tab and a Checklist tab. Tabs are links (?tab=): each reads web_get_deal
 * (Checklist: plus one re-call per checklist when checklists.more is true; Messages: then web_list_deal_messages), one
 * after another.
 * Every read goes through lib/deals/webReads.ts (session client, web_* only); refusals are shown in words.
 */

import { ListCard, SegmentedTabs, StatusPill } from '@keepr/ui';
import { EmptyState, InboxIcon } from '@/components/ui/EmptyState';
import { DealChecklists } from '@/components/deals/DealChecklists';
import { DealOverview } from '@/components/deals/DealOverview';
import { DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import { BackLink, CursorPaging, DEALS_BASE, DealRefusal, MessageLabels, StatusTag, addressLabel, withQuery } from '@/components/deals/DealsParts';
import { DEALS_TEXT } from '@/lib/deals/text';
import { getDeal, listDealMessages, openDealsReader, type MessagesFrame, type WebAnswer } from '@/lib/deals/webReads';
import { formatDate, formatRelativeTime } from '@/lib/utils';

interface PageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ tab?: string; cursor?: string }>;
}

const TABS = ['overview', 'messages', 'checklist'] as const;
type Tab = (typeof TABS)[number];

function Messages({ dealId, frame, cursor }: { dealId: string; frame: MessagesFrame; cursor: string | null }) {
  const base = `${DEALS_BASE}/${dealId}`;
  const paging = (
    <CursorPaging
      firstHref={cursor ? withQuery(base, { tab: 'messages' }) : null}
      nextHref={frame.page?.next_cursor ? withQuery(base, { tab: 'messages', cursor: frame.page.next_cursor }) : null}
    />
  );
  if (frame.messages_hidden === true) {
    return (
      <p className="rounded-lg border border-gray-200 bg-white px-4 py-3 text-sm text-gray-600" data-testid="messages-hidden">
        {DEALS_TEXT.messagesHidden}
      </p>
    );
  }
  if (frame.messages.length === 0) {
    return (
      <>
        <div className="rounded-lg border border-gray-200 bg-white">
          <EmptyState title={DEALS_TEXT.messagesEmpty} icon={<InboxIcon />} />
        </div>
        {paging}
      </>
    );
  }
  return (
    <>
      <ul className="flex flex-col gap-2" data-testid="deal-messages">
        {frame.messages.map((m) => (
          <li key={m.message_id} data-testid="deal-message">
            <ListCard
              href={`${base}/messages/${m.message_id}`}
              title={m.subject ?? (m.channel === 'email' ? DEALS_TEXT.noSubject : m.snippet ?? '-')}
              meta={
                <>
                  <StatusPill hue={m.channel === 'email' ? 'blue' : 'purple'}>{DEALS_TEXT.channel[m.channel] ?? m.channel}</StatusPill>
                  <MessageLabels link={m} />
                  <span>{formatDate(m.sent_at)}</span>
                </>
              }
              secondary={[m.from, m.subject ? m.snippet : null].filter(Boolean).join(' · ')}
            />
          </li>
        ))}
      </ul>
      {paging}
    </>
  );
}

export default async function MyDealPage({ params, searchParams }: PageProps) {
  const { id } = await params;
  const { tab: tabParam, cursor: cursorParam } = await searchParams;
  const tab: Tab = TABS.find((t) => t === tabParam) ?? 'overview';
  const cursor = tab === 'messages' && typeof cursorParam === 'string' && cursorParam ? cursorParam : null;

  // One call after another: the read budget answers `busy` to a second call made at the same time.
  const reader = await openDealsReader();
  const deal = reader.ok ? await getDeal(reader.client, id, { recall: tab === 'checklist' }) : reader;
  let messages: WebAnswer<MessagesFrame> | null = null;
  if (reader.ok && deal.ok && tab === 'messages') messages = await listDealMessages(reader.client, id, cursor);

  const base = `${DEALS_BASE}/${id}`;
  const tabs = TABS.map((t) => ({
    value: t,
    label: DEALS_TEXT.tabs[t],
    href: t === 'overview' ? base : withQuery(base, { tab: t }),
  }));

  return (
    <div className="max-w-5xl mx-auto">
      <DealsAutoRefresh />
      <BackLink href={DEALS_BASE} />
      {!deal.ok ? (
        <DealRefusal refusal={deal.refusal} />
      ) : (
        <div className="space-y-4">
          {/* The record's own heading, as on My Transactions [id]; the phone top bar shows the section title. */}
          <div>
            <h1 className="text-2xl font-bold text-gray-900 break-words">{addressLabel(deal.result.deal.deal.address)}</h1>
            <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-gray-500">
              <StatusTag status={deal.result.deal.deal.status} />
              {deal.result.deal.deal.saved_at ? (
                <span>{DEALS_TEXT.savedAt(formatRelativeTime(deal.result.deal.deal.saved_at))}</span>
              ) : null}
            </div>
          </div>
          <SegmentedTabs items={tabs} value={tab} ariaLabel={DEALS_TEXT.title} fill />
          {tab === 'overview' ? <DealOverview view={deal.result} checklistHref={withQuery(base, { tab: 'checklist' })} /> : null}
          {tab === 'messages' && messages ? (
            messages.ok ? (
              <Messages dealId={id} frame={messages.result} cursor={cursor} />
            ) : (
              <DealRefusal refusal={messages.refusal} />
            )
          ) : null}
          {tab === 'checklist' ? <DealChecklists view={deal.result} /> : null}
        </div>
      )}
    </div>
  );
}
