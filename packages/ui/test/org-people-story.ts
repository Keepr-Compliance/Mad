/**
 * The "Edit office contacts" and "Edit IT provider" windows of OrgPeoplePanel, step by step
 * (BACKLOG-4293). Both portals play this through their own People card and compare with their own
 * recording, made on the code before the windows used AccessList:
 *   broker-portal/__tests__/people-list-4293/peopleList.test.tsx
 *   admin-portal/__tests__/people-list-4293/peopleList.test.tsx
 *
 * A step holds what a person meets and what is sent: every text, every Tab stop with its name,
 * value and state, every offered person with the reason they cannot be picked, focus, and the
 * calls. It leaves out markup, classes and the round initials, which change on purpose.
 *
 * FakePeople answers like the database: the view has the shape org_contacts_list returns (migration
 * 20261020200000), names, addresses and phones invented (555-01xx). It stores what a save or a
 * remove changes, so a re-read after a failed save shows what was saved before it.
 */
type Json = Record<string, unknown>;
interface Member extends Json { member_id: string; name: string; email: string; role: string; phone: string | null }
interface Contact extends Json { id: string; role: string; member_id: string; phone: string | null; company_name: string | null }

const NAMES = {
  avery: 'Avery Stone',
  blake: 'Blake Morgan',
  casey: 'Casey Quinn',
  drew: 'Drew Parker',
  jordan: 'Jordan Wells',
  riley: 'Riley Hart',
  sam: 'Sam Lowell',
};
const member = (id: keyof typeof NAMES, role: string, more: Json = {}): Member => ({
  member_id: `m-${id}`, user_id: `u-${id}`, role, license_status: 'active', billing_only: false, name: NAMES[id],
  email: `${id}@example.test`, phone: null, idp_managed: false, pending: false, ...more,
});
const MEMBERS = [
  member('avery', 'agent', { phone: '+12025550131' }),
  member('blake', 'broker'),
  member('casey', 'admin', { phone: '+12025550170' }),
  member('drew', 'agent', { user_id: null, pending: true, license_status: 'pending' }),
  member('jordan', 'it_admin'),
  member('riley', 'agent', { license_status: 'unassigned' }),
  member('sam', 'agent', { idp_managed: true }),
];

type Answer = { ok: true } | { ok: false; error: string; role?: string };
export class FakePeople {
  calls: string[] = [];
  /** Answers for the next saves and removes, in order; then every one is `{ ok: true }`. 'wait': never answers. */
  answers: (Answer | 'wait')[] = [];
  constructor(private contacts: Contact[], private flags: Json = {}) {}

  view() {
    const contacts = this.contacts.map((c) => {
      const m = MEMBERS.find((x) => x.member_id === c.member_id)!;
      return { ...c, name: m.name, email: m.email, login: m.role, login_claimed: m.user_id !== null };
    });
    const flags = { can_edit: true, can_edit_billing: true, can_edit_it: true, can_edit_phone: true, deal_status: 'active' };
    return JSON.parse(JSON.stringify({ ...flags, ...this.flags, contacts, members: MEMBERS }));
  }
  private async answer(apply: () => void): Promise<Answer> {
    const next = this.answers.shift() ?? { ok: true };
    if (next === 'wait') return new Promise(() => undefined);
    if (next.ok) apply();
    return next;
  }
  save = (input: Json): Promise<Answer> => {
    this.calls.push(`save ${JSON.stringify(input)}`);
    return this.answer(() => {
      const digits = String(input.phone ?? '').replace(/\D/g, '');
      const stored = { phone: digits ? `+1${digits}` : null, company_name: (input.company_name as string) ?? null };
      const old = this.contacts.find((c) => c.id === input.id);
      if (old) Object.assign(old, stored);
      else this.contacts.push({ id: `c-${input.member_id}`, role: String(input.role), member_id: String(input.member_id), ...stored });
    });
  };
  /** org_people_invite: answers whether the e-mail went out. */
  invite = async (slot: string, input: Json) => {
    this.calls.push(`invite ${slot} ${JSON.stringify(input)}`);
    const r = await this.answer(() => undefined);
    return r.ok ? { ok: true as const, emailSent: true, inviteLink: null } : r;
  };
  remove = (id: string): Promise<Answer> => {
    this.calls.push(`remove ${id}`);
    return this.answer(() => (this.contacts = this.contacts.filter((c) => c.id !== id)));
  };
}
const contact = (id: string, role: string, who: string, more: Partial<Contact> = {}): Contact => ({
  id, role, member_id: `m-${who}`, phone: null, company_name: null, ...more,
});
export const OFFICE = () => [
  contact('o1', 'office', 'avery', { phone: '+12025550131' }),
  contact('o2', 'office', 'blake'),
  contact('o3', 'office', 'drew'),
];
export const ONE_EACH = () => [contact('b1', 'billing', 'casey', { phone: '+12025550170' }), contact('i1', 'it', 'jordan')];
export const MSP = () => [contact('p1', 'msp', 'jordan', { company_name: 'Northwind IT' })];

/** The testing library of the portal that plays the story (each has its own React). */
export interface Tools {
  act: (f: () => Promise<void>) => Promise<unknown>;
  fireEvent: { click: (e: Element) => unknown; change: (e: Element, init: object) => unknown; blur: (e: Element) => unknown };
}
const dialog = () => document.querySelector('[role=dialog]');
const named = (name: string) =>
  Array.from(document.querySelectorAll<HTMLElement>('button, input')).find((e) => nameOf(e) === name) as HTMLElement;
function nameOf(e: Element): string {
  const by = e.getAttribute('aria-labelledby');
  if (by) return by.split(' ').map((id) => document.getElementById(id)?.textContent ?? '').join(' ').trim();
  const label = e.id ? document.querySelector(`label[for="${e.id}"]`)?.textContent : null;
  return (e.getAttribute('aria-label') ?? label ?? e.textContent ?? '').trim();
}
/** Off by itself, or because the fieldset it is in is off. */
const isOff = (e: Element) => (e as HTMLButtonElement).disabled === true || e.closest('fieldset[disabled]') !== null;
const say = (e: Element | null) => {
  if (!e || e === document.body) return 'page';
  const value = e instanceof HTMLInputElement ? ` = "${e.value}"` : '';
  return `${e.getAttribute('role') ?? e.tagName.toLowerCase()} ${nameOf(e)}${value}${isOff(e) ? ' (off)' : ''}${e.getAttribute('aria-invalid') === 'true' ? ' (invalid)' : ''}`;
};
const texts = (root: Element) =>
  Array.from(root.querySelectorAll('*'))
    .filter((e) => !e.closest('[data-slot=sharing-avatar]'))
    .map((e) => Array.from(e.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent).join('').trim())
    .filter(Boolean);

export interface Step { texts: string[]; tabStops: string[]; offered: string[]; focus: string; calls: string[] }
export type Stories = Record<string, { people: () => FakePeople; steps: (s: FakePeople, t: Tools) => [string, () => unknown][] }>;

const type = (t: Tools, field: string, value: string) => t.fireEvent.change(named(field), { target: { value } });
const press = (t: Tools, name: string) => {
  named(name).focus();
  t.fireEvent.click(named(name));
};
const edit = (t: Tools, role: string) => () => press(t, `Edit ${role}`);
const openAdd = (t: Tools) => () => t.fireEvent.click(document.getElementById('op-add')!);
const pick = (t: Tools, who: string) => () =>
  t.fireEvent.click(Array.from(document.querySelectorAll('[role=option]')).find((o) => o.textContent!.startsWith(who))!);

export const STORIES: Stories = {
  'office: remove, phone, add, Save': {
    people: () => new FakePeople(OFFICE()),
    steps: (_s, t) => [
      ['open', edit(t, 'Office contacts')],
      ['remove the first', () => press(t, 'Remove Avery Stone')],
      ['remove the last', () => press(t, 'Remove Drew Parker')],
      ['type a phone', () => type(t, 'Phone for Blake Morgan', '2025550144')],
      ['who can be added', openAdd(t)],
      ['add', pick(t, 'Casey Quinn')],
      ['Save', () => press(t, 'Save')],
    ],
  },
  'office: remove and add again keeps the saved contact': {
    people: () => new FakePeople(OFFICE()),
    steps: (_s, t) => [
      ['open', edit(t, 'Office contacts')],
      ['remove', () => press(t, 'Remove Avery Stone')],
      ['list', openAdd(t)],
      ['add again', pick(t, 'Avery Stone')],
      ['another phone', () => type(t, 'Phone for Avery Stone', '2025550155')],
      ['Save', () => press(t, 'Save')],
    ],
  },
  'office: Cancel sends nothing': {
    people: () => new FakePeople(OFFICE()),
    steps: (_s, t) => [['open', edit(t, 'Office contacts')], ['remove', () => press(t, 'Remove Avery Stone')], ['Cancel', () => press(t, 'Cancel')]],
  },
  'office: the second change fails, then Save again': {
    people: () => new FakePeople(OFFICE()),
    steps: (s, t) => [
      ['open', edit(t, 'Office contacts')],
      ['remove', () => press(t, 'Remove Avery Stone')],
      ['phone', () => type(t, 'Phone for Blake Morgan', '2025550144')],
      ['Save fails', () => { s.answers = [{ ok: true }, { ok: false, error: 'contact_not_found' }]; press(t, 'Save'); }],
      ['Save again', () => press(t, 'Save')],
    ],
  },
  'office: while saving': {
    people: () => new FakePeople(OFFICE()),
    steps: (s, t) => [
      ['open', edit(t, 'Office contacts')],
      ['phone', () => type(t, 'Phone for Blake Morgan', '2025550144')],
      ['Save, no answer yet', () => { s.answers = ['wait']; press(t, 'Save'); }],
    ],
  },
  'office: a wrong phone': {
    people: () => new FakePeople(OFFICE()),
    steps: (_s, t) => [
      ['open', edit(t, 'Office contacts')],
      ['wrong', () => { type(t, 'Phone for Blake Morgan', '202555'); t.fireEvent.blur(named('Phone for Blake Morgan')); }],
      ['right', () => type(t, 'Phone for Blake Morgan', '2025550144')],
    ],
  },
  'office: nobody yet, and no right to phones': {
    people: () => new FakePeople([], { can_edit_phone: false }),
    steps: (_s, t) => [['open', edit(t, 'Office contacts')], ['list', openAdd(t)], ['add', pick(t, 'Avery Stone')], ['Save', () => press(t, 'Save')]],
  },
  'IT provider: company, reasons, an agent becomes an IT admin': {
    people: () => new FakePeople(MSP()),
    steps: (s, t) => [
      ['open', edit(t, 'IT provider (MSP)')],
      ['company', () => type(t, 'IT provider company *', 'Harbor IT')],
      ['who can be added', openAdd(t)],
      ['someone who cannot', pick(t, 'Riley Hart')],
      ['add an agent', pick(t, 'Avery Stone')],
      ['Save asks', () => { s.answers = [{ ok: true }, { ok: false, error: 'role_change_needs_confirm', role: 'agent' }]; press(t, 'Save'); }],
      ['a removal takes the question back', () => press(t, 'Remove Avery Stone')],
      ['list', openAdd(t)],
      ['add again', pick(t, 'Avery Stone')],
      ['Save asks again', () => { s.answers = [{ ok: false, error: 'role_change_needs_confirm', role: 'agent' }]; press(t, 'Save'); }],
      ['confirmed', () => press(t, 'Make IT admin')],
    ],
  },
  'IT provider: while saving': {
    people: () => new FakePeople(MSP()),
    steps: (s, t) => [
      ['open', edit(t, 'IT provider (MSP)')],
      ['company', () => type(t, 'IT provider company *', 'Harbor IT')],
      ['Save, no answer yet', () => { s.answers = ['wait']; press(t, 'Save'); }],
    ],
  },
  'billing contact: while saving': {
    people: () => new FakePeople(ONE_EACH()),
    steps: (s, t) => [
      ['open', edit(t, 'Billing contact')],
      ['Save, no answer yet', () => { s.answers = ['wait']; press(t, 'Save'); }],
    ],
  },
  'IT contact: while saving': {
    people: () => new FakePeople(ONE_EACH()),
    steps: (s, t) => [
      ['open', edit(t, 'IT contact')],
      ['Save, no answer yet', () => { s.answers = ['wait']; press(t, 'Save'); }],
    ],
  },
  'invite: while sending': {
    people: () => new FakePeople(MSP()),
    steps: (s, t) => [
      ['open', edit(t, 'IT provider (MSP)')],
      ['invite', () => press(t, 'Invite new person')],
      ['e-mail', () => type(t, 'Work email *', 'new@example.test')],
      ['Send, no answer yet', () => { s.answers = ['wait']; press(t, 'Send invite'); }],
    ],
  },
  'invite: refused, then sent': {
    people: () => new FakePeople(ONE_EACH()),
    steps: (s, t) => [
      ['open', edit(t, 'Billing contact')],
      ['invite', () => press(t, 'Invite new person')],
      ['e-mail', () => type(t, 'Work email *', 'new@example.test')],
      ['phone', () => type(t, 'Phone *', '2025550166')],
      ['refused', () => { s.answers = [{ ok: false, error: 'already_member' }]; press(t, 'Send invite'); }],
      ['sent', () => press(t, 'Send invite')],
    ],
  },
  'IT provider: the last one removed': {
    people: () => new FakePeople(MSP()),
    steps: (_s, t) => [['open', edit(t, 'IT provider (MSP)')], ['remove', () => press(t, 'Remove Jordan Wells')], ['Save', () => press(t, 'Save')]],
  },
};

export async function playStory(title: string, people: FakePeople, t: Tools): Promise<Record<string, Step>> {
  const settle = () => t.act(async () => { await new Promise((r) => setTimeout(r, 25)); });
  const out: Record<string, Step> = {};
  await settle();
  for (const [name, run] of STORIES[title].steps(people, t)) {
    await t.act(async () => { run(); });
    await settle();
    const box = dialog();
    out[name] = {
      texts: box ? texts(box) : texts(document.querySelector('[data-testid=org-people]')!),
      tabStops: Array.from((box ?? document.body).querySelectorAll('button, input, a')).map(say),
      offered: Array.from(document.querySelectorAll('[role=option]')).map((o) => `${texts(o).join(' / ')}${o.getAttribute('aria-disabled') === 'true' ? ' (off)' : ''}`),
      focus: say(document.activeElement),
      calls: people.calls.splice(0),
    };
  }
  return out;
}
