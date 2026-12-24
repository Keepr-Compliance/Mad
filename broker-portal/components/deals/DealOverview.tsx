/**
 * My deals (BACKLOG-4295): a deal's Overview, in the desktop's order (TransactionDetailsTab.tsx): Summary (type, audit
 * period, closing), the checklist line, Key Contacts. The two prices are not on the desktop's Overview; they follow in
 * their own block under the names its forms use. Server-renderable.
 */

import { DetailRow, DetailSection, StatusPill } from '@keepr/ui';
import { EmptyState, InboxIcon } from '@/components/ui/EmptyState';
import { checklistCounts } from '@/components/deals/DealChecklists';
import { formatDay } from '@/components/deals/DealsParts';
import { DEALS_TEXT, roleLabel, typeLabel } from '@/lib/deals/text';
import type { DealPerson, DealView } from '@/lib/deals/webReads';
import { formatCurrency } from '@/lib/utils';

const heading = 'text-lg font-semibold text-gray-900';

/** The desktop's audit period: start - end, "- Ongoing" with no end, "Through" with no start, nothing with neither. */
function auditPeriod(start: string | null, end: string | null): string | null {
  if (start && end) return `${formatDay(start)} - ${formatDay(end)}`;
  if (start) return DEALS_TEXT.auditOngoing(formatDay(start));
  return end ? DEALS_TEXT.auditThrough(formatDay(end)) : null;
}

/** What a contact is called, by the desktop's chain (contactDisplayLabel.ts): name, company, phone, email, "No name". */
export function contactName(p: DealPerson): string {
  const name = (p.name ?? '').trim();
  const real = ['unknown', 'unknown contact'].includes(name.toLowerCase()) ? '' : name;
  const phone = p.phones.find((ph) => ph.display || ph.e164);
  return real || p.company?.trim() || phone?.display || phone?.e164 || p.emails.find((e) => e.email)?.email || DEALS_TEXT.contactNoName;
}

function Contact({ p, type }: { p: DealPerson; type: string | null }) {
  const link = 'inline-flex min-h-11 items-center break-all text-primary-600';
  return (
    <li className="rounded-lg border border-gray-200 bg-white px-4 py-3 text-sm" data-testid="deal-contact">
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="font-semibold text-gray-900 break-words">{contactName(p)}</span>
          {p.is_primary ? <StatusPill hue="blue">{DEALS_TEXT.contactPrimary}</StatusPill> : null}
          {p.contact_deleted ? <StatusPill hue="gray">{DEALS_TEXT.contactDeleted}</StatusPill> : null}
        </div>
        <StatusPill hue="green">{roleLabel(p.specific_role || p.role, type)}</StatusPill>
      </div>
      {p.details_withheld ? (
        <p className="mt-1 text-xs text-gray-500">{DEALS_TEXT.contactWithheld}</p>
      ) : (
        <div className="flex flex-col md:flex-row md:flex-wrap md:gap-x-4">
          {p.emails.map((em) =>
            em.email ? (
              <a key={em.email} href={`mailto:${em.email}`} className={link}>
                {em.email}
              </a>
            ) : null
          )}
          {p.phones.map((ph) =>
            ph.e164 ? (
              <a key={ph.e164} href={`tel:${ph.e164}`} className={link}>
                {ph.display ?? ph.e164}
              </a>
            ) : null
          )}
        </div>
      )}
      {p.company ? <div className="text-xs text-gray-500">{p.company}</div> : null}
    </li>
  );
}

export function DealOverview({ view, checklistHref }: { view: DealView; checklistHref: string }) {
  const { deal, people, people_total, people_returned } = view.deal;
  const d = deal.details ?? {};
  const f = DEALS_TEXT.field;
  const period = auditPeriod(deal.started_on, deal.closed_on);
  const prices = ([[f.listingPrice, d.listing_price], [f.salePrice, d.sale_price]] as const).filter(([, v]) => typeof v === 'number');
  const lists = view.checklists.checklists;
  const { done, total } = checklistCounts(lists);
  return (
    <div className="space-y-6">
      <section className="space-y-2">
        <h2 className={heading}>{DEALS_TEXT.summary}</h2>
        <DetailSection>
          <DetailRow label={f.type} value={typeLabel(deal.transaction_type)} />
          {period ? <DetailRow label={f.auditPeriod} value={period} /> : null}
          {d.closing_deadline ? <DetailRow label={f.closing} value={formatDay(d.closing_deadline)} /> : null}
        </DetailSection>
        {prices.length ? (
          <DetailSection>
            {prices.map(([label, v]) => (
              <DetailRow key={label} label={label} value={formatCurrency(v as number)} />
            ))}
          </DetailSection>
        ) : null}
      </section>
      {lists.length ? (
        <section className="space-y-2" data-testid="overview-checklist">
          <h2 className={heading}>{lists.length === 1 ? DEALS_TEXT.tabs.checklist : DEALS_TEXT.checklists}</h2>
          <div className="flex flex-wrap items-center justify-between gap-x-3 rounded-lg border border-gray-200 bg-white px-4 py-1 text-sm">
            {/* Counts only when every item was returned; the Checklist tab says when some were not. */}
            {view.todosCut ? null : <span className="font-medium text-gray-700">{DEALS_TEXT.progress(done, total)}</span>}
            <a href={checklistHref} className="inline-flex min-h-11 items-center font-medium text-primary-600">
              {DEALS_TEXT.openChecklist}
            </a>
          </div>
          {view.todosCut ? null : (
            <p className="text-xs text-gray-500">
              {lists.length === 1
                ? `${lists[0].name ?? '-'} · ${DEALS_TEXT.checklistItems(lists[0].items.length)}`
                : DEALS_TEXT.checklistCount(lists.length)}
            </p>
          )}
        </section>
      ) : null}
      <section className="space-y-2">
        <h2 className={heading}>{DEALS_TEXT.keyContacts}</h2>
        {people.length === 0 ? (
          <div className="rounded-lg border border-gray-200 bg-white">
            <EmptyState title={DEALS_TEXT.contactsEmpty} icon={<InboxIcon />} />
          </div>
        ) : (
          <ul className="space-y-2">
            {people.map((p) => (
              <Contact key={p.person_id} p={p} type={deal.transaction_type} />
            ))}
          </ul>
        )}
        {people_returned < people_total ? <p className="text-sm text-gray-500">{DEALS_TEXT.contactsMore}</p> : null}
      </section>
    </div>
  );
}
