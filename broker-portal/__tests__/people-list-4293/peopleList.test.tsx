/**
 * The office and IT provider windows of the broker portal's People card (BACKLOG-4293), compared with what they
 * said, offered and sent before they used AccessList. Steps, fixtures and what is recorded:
 * packages/ui/test/org-people-story.ts. peopleList.recorded.json was RECORDED on that older code
 * (int-portal/ai-access-controls at 6e9dfc548) by this file run with RECORD_PEOPLE=1.
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { act, cleanup, fireEvent, render } from '@testing-library/react';
import '@testing-library/jest-dom';
import { STORIES, playStory, type FakePeople } from '../../../packages/ui/test/org-people-story';

const mockServer: { people: FakePeople } = {} as never;
jest.mock('@/lib/actions/orgContacts', () => ({
  listOrgContacts: async () => ({ ok: true, view: mockServer.people.view() }),
  saveOrgContact: (_org: string, input: Record<string, unknown>) => mockServer.people.save(input),
  removeOrgContact: (_org: string, id: string) => mockServer.people.remove(id),
  invitePerson: jest.fn(),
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
