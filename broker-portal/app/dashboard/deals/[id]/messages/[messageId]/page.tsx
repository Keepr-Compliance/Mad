/**
 * One email or text on a deal, in full — BACKLOG-4295 PR-2b. Read with web_get_message only (session client,
 * lib/deals/webReads.ts). The body is plain text; a long body comes in parts (?part=), one part per page. Laid out as
 * the desktop's email view: subject, date, From:, To:, then the body.
 * Labels (q18): THIS deal's own entry in message.deals (needs review, hidden from export); when that entry was cut
 * from the answer (more than 20 deals), the page says the labels are not shown rather than showing none.
 */

import { DetailRow, DetailSection } from '@keepr/ui';
import { CHANNEL_TAB, otherParty, sentDay } from '@/components/deals/DealMessages';
import { DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import { BackLink, DEALS_BASE, DealRefusal, MessageLabels, withQuery } from '@/components/deals/DealsParts';
import { DEALS_TEXT } from '@/lib/deals/text';
import { getMessage, linkForDeal, openDealsReader } from '@/lib/deals/webReads';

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

  // A message that is not on THIS deal (unlinked since the list loaded, or an edited link) is not shown under it.
  const link = answer.ok ? linkForDeal(answer.result.message, id) : null;
  if (!answer.ok || link === null) {
    return (
      <div className="max-w-5xl mx-auto">
        <BackLink href={`${DEALS_BASE}/${id}`} />
        <DealRefusal refusal={answer.ok ? 'not_found' : answer.refusal} />
      </div>
    );
  }

  const m = answer.result.message;
  const isEmail = m.channel === 'email';
  const here = `${DEALS_BASE}/${id}/messages/${messageId}`;
  // The row value is one line and truncated; addresses wrap instead.
  const people = (text: string) => <span className="whitespace-normal break-words">{text}</span>;

  return (
    <div className="max-w-5xl mx-auto space-y-4">
      <DealsAutoRefresh />
      <BackLink href={withQuery(`${DEALS_BASE}/${id}`, { tab: CHANNEL_TAB[isEmail ? 'email' : 'text'] })} />
      <div>
        <h1 className="text-lg font-semibold text-gray-900 break-words">
          {isEmail ? m.subject || DEALS_TEXT.noSubject : otherParty(m)}
        </h1>
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-sm text-gray-500" data-testid="message-labels">
          <span>{sentDay(m.sent_at)}</span>
          <MessageLabels link={link} />
        </div>
      </div>
      <DetailSection>
        <DetailRow label={DEALS_TEXT.messageFrom} value={people(m.from || DEALS_TEXT.unknownSender)} />
        {m.to.length ? <DetailRow label={DEALS_TEXT.messageTo} value={people(m.to.join(', '))} /> : null}
        {m.cc.length ? <DetailRow label={DEALS_TEXT.messageCc} value={people(m.cc.join(', '))} /> : null}
      </DetailSection>
      <div className="rounded-lg border border-gray-200 bg-white px-4 py-3">
        {m.body_text ? (
          <p className="whitespace-pre-wrap break-words text-sm text-gray-900" data-testid="message-body">
            {m.body_text}
          </p>
        ) : (
          <p className="text-sm text-gray-500">{isEmail ? DEALS_TEXT.emailNoBody : DEALS_TEXT.textNoBody}</p>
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
