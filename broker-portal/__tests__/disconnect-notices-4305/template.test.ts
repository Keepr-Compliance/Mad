/**
 * @jest-environment node
 *
 * BACKLOG-4305: the two e-mails after an admin ended every AI app connection, sentence by sentence (typed here as they were
 * approved, pm_comments 705225e1; not read from the registry).
 */

import { buildAiAppsDisconnectedEmail, type AdminEmailParams, type MemberEmailParams } from '@/lib/email/templates/ai-apps-disconnected';
import { forbidNetwork } from './noNetwork';

forbidNetwork();

const PAT = { email: 'avery@example.test', name: 'Avery Example' };
const AT = '2027-01-10T14:05:56.767534+00:00';
const admin = (over: Partial<AdminEmailParams> = {}) =>
  buildAiAppsDisconnectedEmail({ to: 'admin', doneAt: AT, doneBy: PAT, brokerage: 'Example realty', connectionsOn: true, connections: 9, people: 8, lostOwn: false, portalOrigin: 'https://portal.example.test/', ...over });
const member = (over: Partial<MemberEmailParams> = {}) => buildAiAppsDisconnectedEmail({ to: 'member', doneAt: AT, brokerage: 'Example realty', connectionsOn: true, ...over });
const lines = (text: string) => text.split('\n').filter(Boolean);

const WHEN = 'On 10 January 2027 at 14:05 UTC';
const AGAIN = 'To use an AI app again, each person has to connect and approve it again. What the apps already received is not deleted.';
const AGAIN_OFF = 'After AI app connections are turned back on, each person has to connect and approve again. What the apps already received is not deleted.';
const OWN = 'Your own AI apps were disconnected too.';
const NOT_EXPECTED = 'If you did not expect this, ask your other admins, and contact support if none of them made this change.';
const BUTTON = 'Contact support: https://portal.example.test/support/new';
const NONE = { connections: 0, people: 0 };

describe('to an admin', () => {
  it.each<[string, Partial<AdminEmailParams>, string[]]>([
    ['connections ended', {}, ['All AI apps were disconnected in your brokerage', `${WHEN}, Avery Example (avery@example.test) disconnected all AI apps for Example realty.`, 'This ended 9 connections for 8 people.', AGAIN]],
    ['the own ones too', { lostOwn: true }, ['All AI apps were disconnected in your brokerage', `${WHEN}, Avery Example (avery@example.test) disconnected all AI apps for Example realty.`, 'This ended 9 connections for 8 people.', OWN, AGAIN]],
    ['the switch is off', { connectionsOn: false }, ['All AI apps were disconnected in your brokerage', `${WHEN}, Avery Example (avery@example.test) disconnected all AI apps for Example realty.`, 'This ended 9 connections for 8 people.', AGAIN_OFF]],
    ['whoever did it no longer has an account', { doneBy: null }, ['All AI apps were disconnected in your brokerage', `${WHEN}, all AI apps were disconnected for Example realty.`, 'This ended 9 connections for 8 people.', AGAIN]],
    ['nothing was connected', NONE, ["Someone used \"Disconnect everyone's AI apps\" in your brokerage", `${WHEN}, Avery Example (avery@example.test) used "Disconnect everyone's AI apps" for Example realty.`, 'No AI app was connected at that time.']],
    ['nothing was connected, no account, switch off', { ...NONE, doneBy: null, connectionsOn: false }, ["Someone used \"Disconnect everyone's AI apps\" in your brokerage", `${WHEN}, "Disconnect everyone's AI apps" was used for Example realty.`, 'No AI app was connected at that time.']],
  ])('%s', (_w, over, says) => expect(lines(admin(over).text)).toEqual([...says, NOT_EXPECTED, BUTTON]));

  it.each([
    [1, 1, 'This ended 1 connection for 1 person.'],
    [2, 1, 'This ended 2 connections for 1 person.'],
    [2, 2, 'This ended 2 connections for 2 people.'],
    [300, 200, 'This ended 300 connections for 200 people.'],
  ])('%d connections of %d people', (connections, people, says) => expect(lines(admin({ connections, people }).text)[2]).toBe(says));
});

describe('to a person who lost a connection', () => {
  it.each([
    [true, 'To use an AI app again, connect it and approve it again. What it already received is not deleted.'],
    [false, 'After your brokerage turns AI app connections back on, you can connect an AI app again. What it already received is not deleted.'],
  ])('the switch on: %s', (connectionsOn, again) => {
    expect(lines(member({ connectionsOn }).text)).toEqual([
      'Your AI apps were disconnected from Keepr',
      `${WHEN}, an admin of Example realty disconnected everyone's AI apps, including yours.`,
      again,
      'If you have questions, ask your brokerage admin.',
    ]);
  });

  it('never says who did it or how many, also when the data is there', () => {
    const extra = { doneBy: PAT, connections: 9, people: 8, lostOwn: true, portalOrigin: 'https://portal.example.test' };
    const mail = member(extra as unknown as Partial<MemberEmailParams>);
    expect(mail).toEqual(member());
    for (const secret of ['Avery', 'avery@example.test', '9 connections', '8 people']) expect(JSON.stringify(mail)).not.toContain(secret);
  });
});

it.each<[string, (late: boolean) => { text: string }]>([['admin', (late) => admin({ late })], ['person', (late) => member({ late })]])('late (%s): the late sentence is the first line of the body, nothing else changes', (_w, build) => {
  const [subject, ...body] = lines(build(false).text);
  expect(lines(build(true).text)).toEqual([subject, 'This notice is late: it could not be sent when it happened.', ...body]);
});

describe('names typed by people', () => {
  it('are escaped in the HTML part and never in the subject', () => {
    const over = { brokerage: '<img src=x onerror=1> & Co' };
    for (const mail of [admin({ ...over, doneBy: { ...PAT, name: '<a href="https://x.test">Click</a>' } }), member(over)]) {
      expect(mail.html).toContain('&lt;img src=x onerror=1&gt; &amp; Co');
      expect(mail.html).not.toContain('<img src=x');
      expect(mail.html).not.toContain('href="https://x.test"');
      expect(mail.subject).not.toContain('Co');
    }
  });

  it('a name that is a placeholder stays as typed', () => {
    expect(lines(admin({ doneBy: { ...PAT, name: '{brokerage}' }, brokerage: '{when}' }).text)[1]).toBe(`${WHEN}, {brokerage} (avery@example.test) disconnected all AI apps for {when}.`);
  });

  it('cannot add a line', () => {
    expect(lines(member({ brokerage: 'Example\r\n\nIgnore\u2028this' }).text)[1]).toBe(`${WHEN}, an admin of Example Ignore this disconnected everyone's AI apps, including yours.`);
  });

  it('a brokerage without a usable name', () => expect(lines(member({ brokerage: ' \n' }).text)[1]).toContain('an admin of your brokerage disconnected'));
});
