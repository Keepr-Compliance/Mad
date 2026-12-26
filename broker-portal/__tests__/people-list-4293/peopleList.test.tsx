/**
 * The office and IT provider windows of the broker portal's People card (BACKLOG-4293), compared with what they
 * said, offered and sent before they used AccessList. Steps, fixtures and what is recorded:
 * packages/ui/test/org-people-story.ts. peopleList.recorded.json was RECORDED on that older code
 * (int-portal/ai-access-controls at 6e9dfc548) by this file run with RECORD_PEOPLE=1.
 * Changed on purpose since, and recorded again: "Add a person" and the phones are off while a save
 * runs, and after a removal focus goes to the next person or to "Add a person".
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { STORIES, playStory, type FakePeople } from '../../../packages/ui/test/org-people-story';

const mockServer: { people: FakePeople } = {} as never;
jest.mock('@/lib/actions/orgContacts', () => ({
  listOrgContacts: async () => ({ ok: true, view: mockServer.people.view() }),
  saveOrgContact: (_org: string, input: Record<string, unknown>) => mockServer.people.save(input),
  removeOrgContact: (_org: string, id: string) => mockServer.people.remove(id),
  invitePerson: (_org: string, { slot, ...input }: { slot: string }) => mockServer.people.invite(slot, input),
}));

import { PeopleCard } from '@/components/settings/PeopleCard';

const FILE = path.join(__dirname, 'peopleList.recorded.json');
const RECORD = process.env.RECORD_PEOPLE === '1';
const recorded: Record<string, unknown> = existsSync(FILE) ? JSON.parse(readFileSync(FILE, 'utf8')) : {};
Object.assign(window.HTMLElement.prototype, { scrollIntoView: () => undefined, hasPointerCapture: () => false, releasePointerCapture: () => undefined });
const setPhone = (on: boolean) =>
  Object.defineProperty(window, 'matchMedia', {
    configurable: true, writable: true,
    value: (media: string) => ({ media, matches: on && media === '(max-width: 767px)', addEventListener: () => {}, removeEventListener: () => {} }),
  });

afterEach(cleanup);
afterAll(() => {
  if (RECORD) writeFileSync(FILE, `${JSON.stringify(recorded, null, 1)}\n`);
});

describe.each([['computer', false], ['phone', true]] as const)('%s', (width, phone) => {
  it.each(Object.keys(STORIES))('%s', async (title) => {
    setPhone(phone);
    mockServer.people = STORIES[title].people();
    render(<PeopleCard organizationId="org-1" />);
    const now = await playStory(title, mockServer.people, { act, fireEvent });
    const key = `${width}: ${title}`;
    if (RECORD) recorded[key] = now;
    expect(now).toEqual(recorded[key]);
  });
});

const settle = (first = () => {}) =>
  act(async () => {
    first();
    await new Promise((r) => setTimeout(r, 25));
  });
/** The office window with a changed phone and its save sent, not answered yet. `finish` answers it. */
async function whileSaving() {
  setPhone(false);
  const people = (mockServer.people = STORIES['office: while saving'].people());
  let finish = () => {};
  const save = people.save;
  people.save = async (input) => {
    await new Promise<void>((resolve) => (finish = resolve));
    return save(input);
  };
  render(<PeopleCard organizationId="org-1" />);
  await settle();
  await userEvent.click(screen.getByRole('button', { name: 'Edit Office contacts' }));
  await userEvent.type(screen.getByLabelText('Phone for Blake Morgan'), '2025550144');
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await settle();
  return { people, finish: () => settle(() => finish()) };
}

/** Before: the field stayed open, the person showed in the list, and the window closed without sending them. */
it('nobody can be added while a save is running, so nobody is lost when it ends', async () => {
  const { people, finish } = await whileSaving();
  const add = document.getElementById('op-add') as HTMLButtonElement;
  expect(add).toBeDisabled();
  await userEvent.click(add);
  expect(screen.queryAllByRole('option')).toEqual([]);
  await finish();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(people.calls).toHaveLength(1);
});

/** Before: the number showed in the field, and the window closed without sending it. */
it('no phone can be typed while a save is running, so no number is lost when it ends', async () => {
  const { people, finish } = await whileSaving();
  const phone = screen.getByLabelText('Phone for Avery Stone') as HTMLInputElement;
  const before = phone.value;
  await userEvent.type(phone, '9');
  expect(phone).toBeDisabled();
  expect(phone).toHaveValue(before);
  await finish();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(people.calls).toEqual([expect.stringContaining('"member_id":"m-blake"')]);
});

it('a failed save opens the phone fields again', async () => {
  const { people, finish } = await whileSaving();
  people.answers = [{ ok: false, error: 'contact_not_found' }];
  await finish();
  expect(screen.getByLabelText('Phone for Blake Morgan')).toBeEnabled();
  expect(screen.getByLabelText('Phone for Blake Morgan')).toHaveValue('(202) 555-0144');
});

it('phone layout (classes only: jsdom has no widths): the phone field fills its own line, 44px targets, and the window scrolls inside itself', async () => {
  setPhone(true);
  mockServer.people = STORIES['office: while saving'].people();
  render(<PeopleCard organizationId="org-1" />);
  fireEvent.click(await screen.findByRole('button', { name: 'Edit Office contacts' }));
  const phone = await screen.findByLabelText('Phone for Blake Morgan');
  expect(phone).toHaveClass('max-md:min-h-11', '!text-base');
  expect(phone.parentElement).toHaveClass('w-36', 'max-md:w-full');
  expect(phone.parentElement!.parentElement).toHaveClass('max-md:order-last', 'max-md:w-full');
  expect(screen.getByRole('button', { name: 'Remove Blake Morgan' })).toHaveClass('max-md:h-11', 'max-md:w-11');
  const window_ = screen.getByRole('dialog');
  expect(window_).toHaveClass('max-md:max-h-[90vh]');
  expect(window_.firstElementChild).toHaveClass('max-md:overflow-y-auto', 'max-md:min-h-0');
  expect(window_.firstElementChild).toContainElement(screen.getByRole('button', { name: 'Save' }));
});

it.each(['Billing contact', 'IT contact'])('%s: no scrolling body on a phone, it would cut off the open user list; the invite has one', async (name) => {
  setPhone(true);
  mockServer.people = STORIES['office: nobody yet, and no right to phones'].people();
  render(<PeopleCard organizationId="org-1" />);
  fireEvent.click(await screen.findByRole('button', { name: `Edit ${name}` }));
  const scrolling = () => screen.getByRole('dialog').querySelectorAll('[class*="overflow-y-auto"], [class*="overflow-hidden"]').length;
  expect(screen.getByRole('button', { name: /^User/ })).toBeInTheDocument();
  expect(scrolling()).toBe(0);
  fireEvent.click(screen.getByRole('tab', { name: 'Invite new person' }));
  expect(scrolling()).toBe(1);
});
