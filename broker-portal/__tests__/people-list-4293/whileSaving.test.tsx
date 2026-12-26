/**
 * No window of the People card takes input while it saves (BACKLOG-4293): it closes when the save
 * ends, or goes back to what it held at Save, so input in between would be lost. One test per
 * window; each failed on the code before the windows were switched off (at b7364dd6c). The office
 * window: peopleList.test.tsx. The panel is shared with the admin portal, whose recordings show
 * the same fields off.
 */
import { act, cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { STORIES, type FakePeople } from '../../../packages/ui/test/org-people-story';

const mockServer: { people: FakePeople } = {} as never;
let mockAnswered: Promise<void>;
let answer = () => {};
jest.mock('@/lib/actions/orgContacts', () => ({
  listOrgContacts: async () => ({ ok: true, view: mockServer.people.view() }),
  saveOrgContact: async (_org: string, input: Record<string, unknown>) => {
    await mockAnswered;
    return mockServer.people.save(input);
  },
  removeOrgContact: async (_org: string, id: string) => {
    await mockAnswered;
    return mockServer.people.remove(id);
  },
  invitePerson: async (_org: string, { slot, ...input }: { slot: string }) => {
    await mockAnswered;
    return mockServer.people.invite(slot, input);
  },
}));

import { PeopleCard } from '@/components/settings/PeopleCard';

Object.assign(window.HTMLElement.prototype, { scrollIntoView: () => undefined, hasPointerCapture: () => false, releasePointerCapture: () => undefined });

/** The database answers the save that is on its way. */
const finish = () =>
  act(async () => {
    answer();
    await new Promise((r) => setTimeout(r, 25));
  });
const click = (role: string, name: string | RegExp) => userEvent.click(screen.getByRole(role, { name }));
const field = (name: string | RegExp) => screen.getByLabelText(name) as HTMLInputElement;

async function open(window_: string, story: keyof typeof STORIES) {
  mockServer.people = STORIES[story].people();
  mockAnswered = new Promise((resolve) => (answer = resolve));
  render(<PeopleCard organizationId="org-1" />);
  await userEvent.click(await screen.findByRole('button', { name: `Edit ${window_}` }));
}
afterEach(cleanup);

it('IT provider: the company name', async () => {
  await open('IT provider (MSP)', 'IT provider: while saving');
  await userEvent.type(field(/^IT provider company/), ' East');
  await click('button', 'Save');
  await userEvent.type(field(/^IT provider company/), ' and West');
  expect(field(/^IT provider company/)).toHaveValue('Northwind IT East');
  await finish();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(mockServer.people.view().contacts[0].company_name).toBe('Northwind IT East');
});

it.each([
  ['Billing contact', 'billing contact: while saving', 'Casey Quinn'],
  ['IT contact', 'IT contact: while saving', 'Jordan Wells'],
])('%s: the person', async (window_, story, held) => {
  await open(window_, story);
  await click('button', 'Save');
  await userEvent.click(document.getElementById('op-user')!);
  expect(screen.queryAllByRole('option')).toEqual([]);
  expect(document.getElementById('op-user')).toHaveTextContent(held);
  await finish();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(mockServer.people.calls).toHaveLength(1);
});

it('invite: e-mail and names; refused, they open again with what was typed, and the invite can be corrected and sent', async () => {
  await open('IT provider (MSP)', 'invite: while sending');
  await click('tab', 'Invite new person');
  await userEvent.type(field(/^Work email/), 'new@example.test');
  await userEvent.type(field('First name'), 'Nico');
  await click('button', 'Send invite');
  await userEvent.type(field(/^Work email/), 'x');
  await userEvent.type(field('First name'), 'x');
  await userEvent.type(field('Last name'), 'x');
  const values = () => [field(/^Work email/).value, field('First name').value, field('Last name').value];
  expect(values()).toEqual(['new@example.test', 'Nico', '']);

  mockServer.people.answers = [{ ok: false, error: 'already_member' }];
  await finish();
  expect(screen.getByText('This person is already a member. Pick them from the list.')).toBeInTheDocument();
  expect(values()).toEqual(['new@example.test', 'Nico', '']);
  await userEvent.type(field('Last name'), 'Vale');
  expect(values()).toEqual(['new@example.test', 'Nico', 'Vale']);
  await click('button', 'Send invite');
  await finish();
  expect(mockServer.people.calls[1]).toContain('"lastName":"Vale"');
});

it('the "Choose / Invite" switch: the window stays on what is being saved', async () => {
  await open('Billing contact', 'billing contact: while saving');
  await click('button', 'Save');
  await click('tab', 'Invite new person');
  expect(screen.getByRole('tab', { name: 'Choose a user' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.queryByLabelText(/^Work email/)).toBeNull();
  await finish();
  expect(mockServer.people.calls).toHaveLength(1);
});
