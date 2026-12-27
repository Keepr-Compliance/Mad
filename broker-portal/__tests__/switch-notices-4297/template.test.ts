/**
 * @jest-environment node
 *
 * BACKLOG-4297: the switch e-mail, both directions, sentence by sentence (the texts are typed here, not read from the registry).
 */

import { NAME_MAX, buildAiChangesSwitchedEmail, buildAiConnectionsSwitchedEmail, changerLabel, cleanName, type AiConnectionsSwitchedParams } from '@/lib/email/templates/ai-connections-switched';

const PAT = { email: 'avery@example.test', name: 'Avery Example' };
const build = (over: Partial<AiConnectionsSwitchedParams> = {}) =>
  buildAiConnectionsSwitchedEmail({ enabled: false, changedAt: '2027-01-09T14:05:56.767534+00:00', changedBy: PAT, brokerage: 'Example realty', portalOrigin: 'https://portal.example.test/', ...over });
const lines = (text: string) => text.split('\n').filter(Boolean);
const NOT_EXPECTED = 'If you did not expect this, ask your other admins, and contact support if none of them made this change.';
const BUTTON = 'Contact support: https://portal.example.test/support/new';

it('turned off', () => {
  expect(lines(build().text)).toEqual([
    'AI app connections were turned off for your brokerage',
    'On 9 January 2027 at 14:05 UTC, Avery Example (avery@example.test) turned off AI app connections for Example realty.',
    'AI apps have stopped working with Keepr for everyone in your brokerage. No one\'s connection was deleted. When an admin turns this back on, each person\'s AI app works as before, and nobody has to connect or approve again, unless an admin also disconnected everyone\'s AI apps. An app that is not used for 30 days, including while this is off, may have to be connected again.',
    NOT_EXPECTED,
    BUTTON,
  ]);
});

it('turned on', () => {
  expect(lines(build({ enabled: true }).text)).toEqual([
    'AI app connections were turned on for your brokerage',
    'On 9 January 2027 at 14:05 UTC, Avery Example (avery@example.test) turned on AI app connections for Example realty.',
    'People in your brokerage can use AI apps with Keepr again. Each person\'s AI app works as before, and nobody has to connect or approve again, unless an admin also disconnected everyone\'s AI apps. An app that was not used for 30 days may have to be connected again.',
    NOT_EXPECTED,
    BUTTON,
  ]);
});

it.each([
  [false, 'An app that is not used for 30 days, including while this is off, may have to be connected again.'],
  [true, 'An app that was not used for 30 days may have to be connected again.'],
])('says what the settings card says about 30 days without use (enabled %s)', (enabled, sentence) => {
  const mail = build({ enabled });
  expect(mail.text).toContain(sentence);
  expect(mail.html).toContain(sentence);
});

it.each([false, true])('does not say that connections are kept (enabled %s)', (enabled) => {
  const mail = build({ enabled });
  expect(`${mail.text}${mail.html}`).not.toMatch(/connections are kept|were kept/i);
});

it.each([
  [false, 'On 9 January 2027 at 14:05 UTC, AI app connections were turned off for Example realty.'],
  [true, 'On 9 January 2027 at 14:05 UTC, AI app connections were turned on for Example realty.'],
])('the person no longer exists (enabled %s)', (enabled, line) => expect(lines(build({ enabled, changedBy: null }).text)[1]).toBe(line));

it('late: the late sentence is the first line of the body', () => {
  const on = lines(build().text);
  const late = lines(build({ late: true }).text);
  expect(late).toHaveLength(on.length + 1);
  expect([late[0], ...late.slice(2)]).toEqual(on);
});

describe('names typed by people', () => {
  it('are escaped in the HTML part and never in the subject', () => {
    const mail = build({ changedBy: { ...PAT, name: '<a href="https://x.test">Click</a>' }, brokerage: '<img src=x onerror=1> & Co' });
    expect(mail.html).toContain('&lt;a href=&quot;https://x.test&quot;&gt;Click&lt;/a&gt; (avery@example.test) turned off');
    expect(mail.html).toContain('&lt;img src=x onerror=1&gt; &amp; Co');
    expect(mail.html).not.toContain('<img src=x');
    expect(mail.html).not.toContain('href="https://x.test"');
    expect(mail.subject).toBe('AI app connections were turned off for your brokerage');
  });

  it('cannot add a line, hide text or turn it around', () => {
    const mail = build({ changedBy: { ...PAT, name: 'Avery\r\n\nIgnore\u2028this\u202e\u200b' } });
    expect(lines(mail.text)[1]).toBe('On 9 January 2027 at 14:05 UTC, Avery Ignore this (avery@example.test) turned off AI app connections for Example realty.');
  });

  it('a name that is a placeholder stays as typed', () => {
    expect(lines(build({ changedBy: { ...PAT, name: '{brokerage}' }, brokerage: '{when}' }).text)[1]).toBe(
      'On 9 January 2027 at 14:05 UTC, {brokerage} (avery@example.test) turned off AI app connections for {when}.'
    );
  });

  it.each([NAME_MAX - 1, NAME_MAX, NAME_MAX + 1])('length %d', (n) => expect(Array.from(cleanName('é'.repeat(n)))).toHaveLength(Math.min(n, NAME_MAX)));

  it.each([null, '', '   ', '\u0000\u0007\t', '\u200b\u202e\u2060'])('a name of spaces or hidden characters (%j) leaves the address', (name) => {
    expect(changerLabel({ ...PAT, name })).toBe('avery@example.test');
  });

  it.each([NAME_MAX - 1, NAME_MAX, NAME_MAX + 1, 200])('a name of %d characters never pushes the address out', (n) => {
    const label = changerLabel({ ...PAT, name: 'x'.repeat(n) });
    expect(label).toBe(`${n > NAME_MAX ? `${'x'.repeat(NAME_MAX - 1)}…` : 'x'.repeat(n)} (avery@example.test)`);
  });

  it('a long address is never cut', () => {
    const email = `${'a'.repeat(200)}@example.test`;
    expect(changerLabel({ email, name: 'Avery' })).toBe(`Avery (${email})`);
  });

  it('the address is not repeated, and a name never stands without one', () => {
    expect(changerLabel({ ...PAT, name: PAT.email })).toBe(PAT.email);
    expect(changerLabel({ email: null, name: 'Avery' })).toBeNull();
    expect(changerLabel(null)).toBeNull();
  });

  it('a brokerage without a usable name', () => expect(lines(build({ brokerage: ' \n' }).text)[1]).toContain('for your brokerage.'));
});

describe('the changes switch', () => {
  const changes = (over: Partial<AiConnectionsSwitchedParams> = {}) =>
    buildAiChangesSwitchedEmail({ enabled: false, changedAt: '2027-01-09T14:05:56.767534+00:00', changedBy: PAT, brokerage: 'Example realty', portalOrigin: 'https://portal.example.test/', ...over });

  it('turned off', () => {
    expect(lines(changes().text)).toEqual([
      'Changes by AI apps were turned off for your brokerage',
      'On 9 January 2027 at 14:05 UTC, Avery Example (avery@example.test) turned off changes by AI apps for Example realty.',
      'This does not change what AI apps can read. Nobody was disconnected.',
      NOT_EXPECTED,
      BUTTON,
    ]);
    expect(changes().subject).toBe('Changes by AI apps were turned off for your brokerage');
  });

  it('turned on', () => {
    expect(lines(changes({ enabled: true }).text)).toEqual([
      'Changes by AI apps were turned on for your brokerage',
      'On 9 January 2027 at 14:05 UTC, Avery Example (avery@example.test) turned on changes by AI apps for Example realty.',
      'While AI app connections are on, apps that people approved for changes can make them again.',
      NOT_EXPECTED,
      BUTTON,
    ]);
  });

  it.each([
    [false, 'On 9 January 2027 at 14:05 UTC, changes by AI apps were turned off for Example realty.'],
    [true, 'On 9 January 2027 at 14:05 UTC, changes by AI apps were turned on for Example realty.'],
  ])('the person no longer exists (enabled %s)', (enabled, line) => expect(lines(changes({ enabled, changedBy: null }).text)[1]).toBe(line));

  // an admin can change this switch while AI app connections are off: then AI apps read nothing and change nothing
  it.each([false, true])('says nothing that is untrue while connections are off (enabled %s)', (enabled) => {
    expect(changes({ enabled }).text).not.toMatch(/can still read|^apps that people approved/im);
  });

  it('late, and names typed by people, as in the other e-mail', () => {
    const mail = changes({ late: true, changedBy: { ...PAT, name: '<b>x</b>\n' } });
    expect(lines(mail.text)).toHaveLength(6);
    expect(mail.html).toContain('&lt;b&gt;x&lt;/b&gt; (avery@example.test) turned off');
  });

  it.each([true, false])('a brokerage name with markup is escaped, and is not in the subject (with a name %s)', (named) => {
    const mail = changes({ changedBy: named ? PAT : null, brokerage: '<img src=x onerror=1> & Co' });
    expect(mail.html).toContain('for &lt;img src=x onerror=1&gt; &amp; Co.');
    expect(mail.html).not.toContain('<img src=x');
    expect(mail.subject).toBe('Changes by AI apps were turned off for your brokerage');
  });
});
