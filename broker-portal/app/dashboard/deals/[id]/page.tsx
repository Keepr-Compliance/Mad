/**
 * One deal — BACKLOG-4295 PR-2. Details, people, checklists and todos, and the emails and texts on the deal;
 * read-only. Tabs are links (?tab=), so each tab reads only what it shows, one call after another:
 *   details / people / todos: web_get_deal (plus one re-call per checklist when checklists.more is true);
 *   messages: web_get_deal (the heading), then web_list_deal_messages.
 * Every read goes through lib/deals/webReads.ts (session client, web_* only); refusals are shown in words.
 */

import { DetailRow, DetailSection, ListCard, SegmentedTabs, StatusPill } from '@keepr/ui';
import { EmptyState, InboxIcon } from '@/components/ui/EmptyState';
import { DealsAutoRefresh } from '@/components/deals/DealsAutoRefresh';
import {
  BackLink,
  CursorPaging,
  DEALS_BASE,
  DealRefusal,
  MessageLabels,
  StatusTag,
  formatDay,
  withQuery,
} from '@/components/deals/DealsParts';
import { DEALS_TEXT } from '@/lib/deals/text';
import {
  getDeal,
  listDealMessages,
  openDealsReader,
  type DealView,
  type MessagesFrame,
  type WebAnswer,
} from '@/lib/deals/webReads';
import { formatCurrency, formatDate, formatStatus } from '@/lib/utils';

interface PageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ tab?: string; cursor?: string }>;
}

const TABS = ['details', 'people', 'todos', 'messages'] as const;
type Tab = (typeof TABS)[number];

function Empty({ text }: { text: string }) {
  return (
    <div className="rounded-lg border border-gray-200 bg-white">
      <EmptyState title={text} icon={<InboxIcon />} />
    </div>
  );
}

function Details({ view }: { view: DealView }) {
  const { deal } = view.deal;
  const d = deal.details ?? {};
  const money = (v: unknown) => (typeof v === 'number' ? formatCurrency(v) : '-');
  const f = DEALS_TEXT.field;
  return (
    <DetailSection>
      <DetailRow label={f.status} value={<StatusTag status={deal.status} />} />
      <DetailRow label={f.type} value={deal.transaction_type ? formatStatus(deal.transaction_type) : '-'} />
      <DetailRow label={f.salePrice} value={money(d.sale_price)} />
      <DetailRow label={f.listingPrice} value={money(d.listing_price)} />
      <DetailRow label={f.accepted} value={formatDay(d.mutual_acceptance_date)} />
      <DetailRow label={f.inspection} value={formatDay(d.inspection_deadline)} />
      <DetailRow label={f.financing} value={formatDay(d.financing_deadline)} />
      <DetailRow label={f.closing} value={formatDay(d.closing_deadline)} />
    </DetailSection>
  );
}

function People({ view }: { view: DealView }) {
  const { people, people_total, people_returned } = view.deal;
  if (people.length === 0) return <Empty text={DEALS_TEXT.peopleEmpty} />;
  return (
    <div className="space-y-3">
      <ul className="grid gap-2 md:grid-cols-2">
        {people.map((p) => (
          <li key={p.person_id} className="rounded-lg border border-gray-200 bg-white px-4 py-3">
            <div className="text-sm font-medium text-gray-900">{p.name ?? (p.role ? formatStatus(p.role) : '-')}</div>
            <div className="text-xs text-gray-500">
              {[p.role ? formatStatus(p.role) : null, p.company].filter(Boolean).join(' · ')}
            </div>
            {p.details_withheld ? (
              <p className="mt-1 text-xs text-gray-500">{DEALS_TEXT.peopleWithheld}</p>
            ) : (
              <div className="mt-1 flex flex-col">
                {p.phones.map((ph) =>
                  ph.e164 ? (
                    <a key={ph.e164} href={`tel:${ph.e164}`} className="inline-flex min-h-11 items-center text-sm text-primary-600">
                      {ph.display ?? ph.e164}
                    </a>
                  ) : null
                )}
                {p.emails.map((em) =>
                  em.email ? (
                    <a key={em.email} href={`mailto:${em.email}`} className="inline-flex min-h-11 items-center break-all text-sm text-primary-600">
                      {em.email}
                    </a>
                  ) : null
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
      {people_returned < people_total ? <p className="text-sm text-gray-500">{DEALS_TEXT.peopleMore}</p> : null}
    </div>
  );
}

function Todos({ view }: { view: DealView }) {
  const lists = view.checklists.checklists;
  if (lists.length === 0) return <Empty text={DEALS_TEXT.todosEmpty} />;
  return (
    <div className="space-y-4">
      {view.todosCut ? (
        <p className="text-sm text-gray-500" data-testid="todos-cut">
          {DEALS_TEXT.todosMore}
        </p>
      ) : null}
      {lists.map((cl) => (
        <section key={cl.checklist_id} className="space-y-2">
          <h3 className="flex items-center gap-2 px-1 text-xs font-medium uppercase tracking-wider text-gray-500">
            {cl.name ?? '-'}
            {cl.private ? <StatusPill hue="gray">{DEALS_TEXT.todosPrivate}</StatusPill> : null}
          </h3>
          <ul className="divide-y divide-gray-200 overflow-hidden rounded-lg border border-gray-200 bg-white">
            {cl.items.map((it) => (
              <li key={it.item_id} className="flex min-h-11 flex-col gap-1 px-4 py-2" data-testid="todo-item">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`text-sm ${it.done ? 'text-gray-500' : 'text-gray-900'}`}>{it.title ?? '-'}</span>
                  {it.done ? <StatusPill hue="green">{DEALS_TEXT.todosDone}</StatusPill> : null}
                  {it.required ? <StatusPill hue="blue">{DEALS_TEXT.todosRequired}</StatusPill> : null}
                </div>
                {it.note ? <p className="whitespace-pre-wrap break-words text-xs text-gray-600">{it.note}</p> : null}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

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
        <Empty text={DEALS_TEXT.messagesEmpty} />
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
  const tab: Tab = TABS.find((t) => t === tabParam) ?? 'details';
  const cursor = tab === 'messages' && typeof cursorParam === 'string' && cursorParam ? cursorParam : null;

  // One call after another: the read budget answers `busy` to a second call made at the same time.
  const reader = await openDealsReader();
  const deal = reader.ok ? await getDeal(reader.client, id, { recall: tab === 'todos' }) : reader;
  let messages: WebAnswer<MessagesFrame> | null = null;
  if (reader.ok && deal.ok && tab === 'messages') messages = await listDealMessages(reader.client, id, cursor);

  const base = `${DEALS_BASE}/${id}`;
  const tabs = TABS.map((t) => ({
    value: t,
    label: DEALS_TEXT.tabs[t],
    href: t === 'details' ? base : withQuery(base, { tab: t }),
  }));

  return (
    <div className="max-w-5xl mx-auto">
      <DealsAutoRefresh />
      <BackLink href={DEALS_BASE}>{DEALS_TEXT.back}</BackLink>
      {!deal.ok ? (
        <DealRefusal refusal={deal.refusal} />
      ) : (
        <div className="space-y-4">
          {/* The record's own heading, as on My Transactions [id]; the phone top bar shows the section title. */}
          <div>
            <h1 className="text-2xl font-bold text-gray-900 break-words">{deal.result.deal.deal.address ?? '-'}</h1>
            <p className="mt-1 text-sm text-gray-500">{DEALS_TEXT.savedAt(formatDate(deal.result.deal.deal.saved_at))}</p>
          </div>
          <SegmentedTabs items={tabs} value={tab} ariaLabel={DEALS_TEXT.title} fill />
          {tab === 'details' ? <Details view={deal.result} /> : null}
          {tab === 'people' ? <People view={deal.result} /> : null}
          {tab === 'todos' ? <Todos view={deal.result} /> : null}
          {tab === 'messages' && messages ? (
            messages.ok ? (
              <Messages dealId={id} frame={messages.result} cursor={cursor} />
            ) : (
              <DealRefusal refusal={messages.refusal} />
            )
          ) : null}
        </div>
      )}
    </div>
  );
}
