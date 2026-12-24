/**
 * One email or text on a deal, in full — BACKLOG-4295 PR-2. Read with web_get_message only (session client,
 * lib/deals/webReads.ts). The body is plain text; a long body comes in parts (?part=), one part per page.
 * Labels (q18): THIS deal's own entry in message.deals (needs review, hidden from export); when that entry was cut
 * from the answer (more than 20 deals), the page says the labels are not shown rather than showing none.
 */

import { DetailRow, DetailSection, StatusPill } from '@keepr/ui';
import { DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import { BackLink, DEALS_BASE, DealRefusal, MessageLabels, withQuery } from '@/components/deals/DealsParts';
import { DEALS_TEXT } from '@/lib/deals/text';
import { getMessage, linkForDeal, openDealsReader } from '@/lib/deals/webReads';
import { formatDate } from '@/lib/utils';

interface PageProps {
  params: Promise<{ id: string; messageId: string }>;
  searchParams: Promise<{ part?: string }>;
}

const partLink =
  'inline-flex min-h-11 items-center rounded-md border border-gray-300 bg-white px-4 text-sm font-medium text-gray-700 [@media(hover:hover)]:hover:bg-gray-50';

export default async function MyDealMessagePage({ params, searchParams }: PageProps) {
  const { id, messageId } = await params;
  const { part: partParam } = await searchParams;
  const part = Math.min(100000, Math.max(1, Math.floor(Number(partParam)) || 1));

  const reader = await openDealsReader();
  const answer = reader.ok ? await getMessage(reader.client, messageId, part) : reader;
  const back = withQuery(`${DEALS_BASE}/${id}`, { tab: 'messages' });

  // A message that is not on THIS deal (unlinked since the list loaded, or an edited link) is not shown under it.
  const link = answer.ok ? linkForDeal(answer.result.message, id) : null;
  if (!answer.ok || link === null) {
    return (
      <div className="max-w-5xl mx-auto">
        <BackLink href={back}>{DEALS_TEXT.messageBack}</BackLink>
        <DealRefusal refusal={answer.ok ? 'not_found' : answer.refusal} />
      </div>
    );
  }

  const m = answer.result.message;
  const here = `${DEALS_BASE}/${id}/messages/${messageId}`;
  const people = (list: string[]) => (list.length ? list.join(', ') : '-');

  return (
    <div className="max-w-5xl mx-auto space-y-4">
      <DealsAutoRefresh />
      <BackLink href={back}>{DEALS_TEXT.messageBack}</BackLink>
      <div className="flex flex-wrap items-center gap-1.5" data-testid="message-labels">
        <StatusPill hue={m.channel === 'email' ? 'blue' : 'purple'}>{DEALS_TEXT.channel[m.channel] ?? m.channel}</StatusPill>
        <MessageLabels link={link} />
      </div>
      <h1 className="text-lg font-semibold text-gray-900 break-words">
        {m.subject ?? (m.channel === 'email' ? DEALS_TEXT.noSubject : formatDate(m.sent_at))}
      </h1>
      <DetailSection>
        <DetailRow label={DEALS_TEXT.messageFrom} value={m.from ?? '-'} />
        <DetailRow label={DEALS_TEXT.messageTo} value={people(m.to)} />
        {m.cc.length ? <DetailRow label={DEALS_TEXT.messageCc} value={people(m.cc)} /> : null}
        <DetailRow label={DEALS_TEXT.messageSent} value={formatDate(m.sent_at)} />
      </DetailSection>
      <div className="rounded-lg border border-gray-200 bg-white px-4 py-3">
        {m.body_text ? (
          <p className="whitespace-pre-wrap break-words text-sm text-gray-900" data-testid="message-body">
            {m.body_text}
          </p>
        ) : (
          <p className="text-sm text-gray-500">{DEALS_TEXT.messageNoBody}</p>
        )}
      </div>
      {m.parts > 1 ? (
        <nav className="flex flex-wrap items-center gap-2" data-testid="message-parts">
          <span className="text-sm text-gray-500">{DEALS_TEXT.messagePart(m.part, m.parts)}</span>
          {m.part > 1 ? (
            <a href={withQuery(here, { part: String(m.part - 1) })} className={partLink}>
              {DEALS_TEXT.messagePrevPart}
            </a>
          ) : null}
          {m.part < m.parts ? (
            <a href={withQuery(here, { part: String(m.part + 1) })} className={partLink}>
              {DEALS_TEXT.messageNextPart}
            </a>
          ) : null}
        </nav>
      ) : null}
    </div>
  );
}
