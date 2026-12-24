/**
 * My deals (BACKLOG-4295): Key Contacts. The review page has no contacts, so what a contact is called, its role and its
 * pills follow the desktop's Overview; the frame is the review page's card. Server-renderable.
 */

import { cardSurfaceClasses } from '@keepr/design-system';
import { StatusPill } from '@keepr/ui';
import { EmptyState, InboxIcon } from '@/components/ui/EmptyState';
import { DEALS_TEXT, roleLabel } from '@/lib/deals/text';
import type { DealFrame, DealPerson } from '@/lib/deals/webReads';

/**
 * What a contact is called, by the desktop's chain (contactDisplayLabel.ts): name, company, phone, email, "No name".
 * A withheld contact's name was blanked when it was saved, so it is said to be withheld, never to have no name.
 */
function contactName(p: DealPerson): string {
  const name = (p.name ?? '').trim();
  const real = ['unknown', 'unknown contact'].includes(name.toLowerCase()) ? '' : name;
  const phone = p.phones.find((ph) => ph.display || ph.e164);
  const known = real || p.company?.trim() || phone?.display || phone?.e164 || p.emails.find((e) => e.email)?.email;
  return known || (p.details_withheld ? DEALS_TEXT.contactWithheld : DEALS_TEXT.contactNoName);
}

function Contact({ p, type }: { p: DealPerson; type: string | null }) {
  const link = 'inline-flex min-h-11 items-center break-all text-primary-600';
  const name = contactName(p);
  return (
    <li className="px-6 py-4 text-sm" data-testid="deal-contact">
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="font-semibold text-gray-900 break-words">{name}</span>
          {p.is_primary ? <StatusPill hue="blue">{DEALS_TEXT.contactPrimary}</StatusPill> : null}
          {p.contact_deleted ? <StatusPill hue="gray">{DEALS_TEXT.contactDeleted}</StatusPill> : null}
        </div>
        <StatusPill hue="green">{roleLabel(p.specific_role || p.role, type)}</StatusPill>
      </div>
      {p.details_withheld ? (
        name === DEALS_TEXT.contactWithheld ? null : (
          <p className="mt-1 text-xs text-gray-500">{DEALS_TEXT.contactWithheld}</p>
        )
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

export function DealContacts({ frame }: { frame: DealFrame }) {
  const { deal, people, people_total, people_returned } = frame;
  return (
    <section className={`${cardSurfaceClasses} overflow-hidden`}>
      <h2 className="border-b border-gray-200 px-6 py-4 text-lg font-semibold text-gray-900">{DEALS_TEXT.keyContacts}</h2>
      {people.length === 0 ? (
        <EmptyState title={DEALS_TEXT.contactsEmpty} icon={<InboxIcon />} />
      ) : (
        <ul className="divide-y divide-gray-200">
          {people.map((p) => (
            <Contact key={p.person_id} p={p} type={deal.transaction_type} />
          ))}
        </ul>
      )}
      {people_returned < people_total ? (
        <p className="border-t border-gray-200 px-6 py-4 text-sm text-gray-500">{DEALS_TEXT.contactsMore}</p>
      ) : null}
    </section>
  );
}
