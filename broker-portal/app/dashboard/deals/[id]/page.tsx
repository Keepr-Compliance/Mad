/**
 * One deal — BACKLOG-4295 PR-2, read-only, laid out as the desktop's transaction details: an Overview tab (Summary,
 * the checklist line, Key Contacts), then Texts, Emails and Checklist. Tabs are links (?tab=): each reads web_get_deal
 * (Checklist: plus one re-call per checklist when checklists.more is true; Texts and Emails: then
 * web_list_deal_messages for that channel), one after another.
 * Every read goes through lib/deals/webReads.ts (session client, web_* only); refusals are shown in words.
 */

import { SegmentedTabs } from '@keepr/ui';
import { DealChecklists } from '@/components/deals/DealChecklists';
import { DealMessages } from '@/components/deals/DealMessages';
import { DealOverview } from '@/components/deals/DealOverview';
import { DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import { BackLink, DEALS_BASE, DealRefusal, StatusTag, addressLabel, withQuery } from '@/components/deals/DealsParts';
import { DEALS_TEXT } from '@/lib/deals/text';
import { getDeal, listDealMessages, openDealsReader, type MessageChannel, type MessagesFrame, type WebAnswer } from '@/lib/deals/webReads';
import { formatRelativeTime } from '@/lib/utils';

interface PageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ tab?: string; cursor?: string }>;
}

const TABS = ['overview', 'texts', 'emails', 'checklist'] as const;
type Tab = (typeof TABS)[number];

export default async function MyDealPage({ params, searchParams }: PageProps) {
  const { id } = await params;
  const { tab: tabParam, cursor: cursorParam } = await searchParams;
  const tab: Tab = TABS.find((t) => t === tabParam) ?? 'overview';
  const channel: MessageChannel | null = tab === 'texts' ? 'text' : tab === 'emails' ? 'email' : null;
  const cursor = channel && typeof cursorParam === 'string' && cursorParam ? cursorParam : null;

  // One call after another: the read budget answers `busy` to a second call made at the same time.
  const reader = await openDealsReader();
  const deal = reader.ok ? await getDeal(reader.client, id, { recall: tab === 'checklist' }) : reader;
  let messages: WebAnswer<MessagesFrame> | null = null;
  if (reader.ok && deal.ok && channel) messages = await listDealMessages(reader.client, id, channel, cursor);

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
          {channel && messages ? (
            messages.ok ? (
              <DealMessages base={base} channel={channel} frame={messages.result} cursor={cursor} />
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
