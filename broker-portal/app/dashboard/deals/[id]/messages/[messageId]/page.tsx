/**
 * One email or text on a deal, in full — BACKLOG-4295 PR-2b. Read with web_get_message only (session client,
 * lib/deals/webReads.ts). The body is plain text; a long body comes in parts (?part=), one part per page. Subject,
 * date, From:, To:, then the body, as on the desktop's email view.
 * Labels (q18): THIS deal's own entry in message.deals (needs review, hidden from export); when that entry was cut
 * from the answer (more than 20 deals), the page says the labels are not shown rather than showing none.
 */

import { DetailRow, DetailSection } from '@keepr/ui';
import { DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import { DealRefusal, MessageLabels } from '@/components/deals/DealsParts';
import { PageBackLink } from '@/components/submission/PropertyParts';
import { PaginationBar } from '@/components/submission/SubmissionPagination';
import { DEALS_BASE, withQuery } from '@/lib/deals/listUrl';
import { otherParty } from '@/lib/deals/messages';
import { DEALS_TEXT } from '@/lib/deals/text';
import { getMessage, linkForDeal, openDealsReader } from '@/lib/deals/webReads';
import { NO_CONTENT } from '@/lib/submissions/threads';
import { formatDate } from '@/lib/utils';

interface PageProps {
  params: Promise<{ id: string; messageId: string }>;
  searchParams: Promise<{ part?: string }>;
}

export default async function MyDealMessagePage({ params, searchParams }: PageProps) {
  const { id, messageId } = await params;
  const { part: partParam } = await searchParams;
  const part = Math.min(100000, Math.max(1, Math.floor(Number(partParam)) || 1));

  const back = (
    <PageBackLink href={`${DEALS_BASE}/${id}`} prefetch={false}>
      {DEALS_TEXT.messageBack}
    </PageBackLink>
  );
  const reader = await openDealsReader();
  const answer = reader.ok ? await getMessage(reader.client, messageId, part) : reader;

  // A message that is not on THIS deal (unlinked since the list loaded, or an edited link) is not shown under it.
  const link = answer.ok ? linkForDeal(answer.result.message, id) : null;
  if (!answer.ok || link === null) {
    return (
      <div className="max-w-5xl mx-auto space-y-4">
        {back}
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
      {back}
      <div>
        <h1 className="text-lg font-semibold text-gray-900 break-words">
          {isEmail ? m.subject || DEALS_TEXT.noSubject : otherParty(m)}
        </h1>
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-sm text-gray-500" data-testid="message-labels">
          <span>{m.sent_at ? formatDate(m.sent_at) : DEALS_TEXT.unknownDate}</span>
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
          <p className="text-sm text-gray-500">{NO_CONTENT}</p>
        )}
      </div>
      {m.parts > 1 ? (
        <div className="overflow-hidden rounded-lg border border-gray-200" data-testid="message-parts">
          <PaginationBar
            label={DEALS_TEXT.messagePart(m.part, m.parts)}
            previousHref={m.part > 1 ? withQuery(here, { part: String(m.part - 1) }) : null}
            nextHref={m.part < m.parts ? withQuery(here, { part: String(m.part + 1) }) : null}
            prefetch={false}
          />
        </div>
      ) : null}
    </div>
  );
}
