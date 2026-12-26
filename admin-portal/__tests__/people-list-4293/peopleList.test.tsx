// @vitest-environment jsdom
/**
 * The office and IT provider windows of the admin portal's People card (BACKLOG-4293), compared with what they
 * said, offered and sent before they used AccessList. Steps, fixtures and what is recorded:
 * packages/ui/test/org-people-story.ts. peopleList.recorded.json was RECORDED on that older code
 * (int-portal/ai-access-controls at 6e9dfc548) by this file run with RECORD_PEOPLE=1.
 * Changed on purpose since, and recorded again: "Add a person" and the phones are off while a save
 * runs, and after a removal focus goes to the next person or to "Add a person".
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { afterAll, afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render } from '@testing-library/react';
import { STORIES, playStory, type FakePeople } from '../../../packages/ui/test/org-people-story';

const server = vi.hoisted(() => ({}) as { people: FakePeople });
vi.mock('@/lib/actions/orgContacts', () => ({
  listOrgContactsAction: async () => server.people.view(),
  saveOrgContactAction: (_org: string, input: Record<string, unknown>) => server.people.save(input),
  removeOrgContactAction: (_org: string, id: string) => server.people.remove(id),
  invitePersonAction: (_org: string, { slot, ...input }: { slot: string }) => server.people.invite(slot, input),
}));

import { OrgPeopleCard } from '@/app/dashboard/organizations/[id]/components/OrgPeopleCard';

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
    server.people = STORIES[title].people();
    render(<OrgPeopleCard organizationId="org-1" />);
    const now = await playStory(title, server.people, { act, fireEvent });
    const key = `${width}: ${title}`;
    if (RECORD) recorded[key] = now;
    expect(now).toEqual(recorded[key]);
  });
});
