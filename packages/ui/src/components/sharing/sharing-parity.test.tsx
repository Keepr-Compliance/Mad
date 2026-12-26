import * as React from 'react';
import * as fs from 'fs';
import * as path from 'path';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { SharingDialog } from './sharing-dialog';
import type { SharingDialogProps } from './types';

/**
 * BACKLOG-4293: the Share dialog, state by state, as RECORDED on the code before AccessList was
 * taken out of it (int-portal/ai-access-controls at 96abbb253), by this file run with
 * RECORD_SHARING=1. Each step holds the whole document, every stop of the Tab order with its name
 * and state, the menu's items, where focus went since the step before, and the calls made.
 *
 * Fixtures: the props its three producers pass, captured by running each producer on the raw
 * replies its own test transcribes from the migrations:
 *   broker      BrokerReportShareButton (broker-portal __tests__/reports-3513/share-dialog.test.tsx)
 *   adminReport ReportShareButton (admin-portal __tests__/report-access-4144/share-button.test.tsx)
 *   adminView   useReportViewSharing, on eight report pages (admin-portal
 *               lib/reports/__tests__/report-share-4087.test.tsx)
 * `capped` adds `maxLevel`, which the kit supports and no producer sends today.
 *
 * The people's ids are shortened to `user-<tail>`.
 * Changed on purpose since: the arrow keys stop on greyed-out menu items (`capped`, "down" steps).
 * Recording again keeps the old lines and their order, so the diff shows only what changed.
 * Generated ids are renamed in order of appearance, one new name per id, never dropped.
 */
const uid = (tail: string) => `user-${tail}`;
const levels = (viewer: string, editor: string): SharingDialogProps['levels'] => [
  { value: 'viewer', label: 'Can view', description: viewer },
  { value: 'editor', label: 'Can edit', description: editor },
];
type Fixture = Omit<
  SharingDialogProps,
  'open' | 'onOpenChange' | 'onGrant' | 'onChangeLevel' | 'onRemove' | 'onTransferOwnership' | 'generalAccess'
> & {
  generalAccess?: Omit<NonNullable<SharingDialogProps['generalAccess']>, 'onChange'>;
  transfer?: boolean;
};

const [AVERY, BO, CAL, DEE] = ['3513b2', '3513b3', '3513b4', '3513b5'].map(uid);
const BROKER: Fixture = {
  name: 'Q4 deals',
  description: 'People you add can open this report.',
  levels: levels('Opens the report', 'Also edits and shares it'),
  candidates: [
    { id: AVERY, kind: 'person', name: 'Avery Quinn', detail: 'Broker' },
    { id: BO, kind: 'person', name: 'Bo Larkspur', detail: 'Agent' },
    { id: CAL, kind: 'person', name: 'Cal Moreno', detail: 'Broker' },
    { id: DEE, kind: 'person', name: 'Dee Okafor', detail: 'IT Admin' },
    { id: 'agent', kind: 'role', name: 'All agents', detail: '3 people' },
    { id: 'broker', kind: 'role', name: 'All brokers', detail: '2 people' },
    { id: 'admins', kind: 'role', name: 'All admins', detail: '2 people' },
  ],
  entries: [
    { id: 'admins', kind: 'role', name: 'All admins', level: 'viewer' },
    { id: BO, kind: 'person', name: 'Bo Larkspur', detail: 'Agent', level: 'viewer' },
  ],
  owner: { id: AVERY, name: 'Avery Quinn', isYou: true, detail: 'Broker' },
  error: null,
  transfer: true,
  generalAccess: {
    value: 'restricted',
    options: [
      { value: 'restricted', label: 'Only people added' },
      {
        value: 'organization',
        label: 'Everyone in Maple Realty',
        description: 'Anyone in Maple Realty can view it. Agents see only their own rows.',
      },
    ],
    disabled: false,
  },
  extraSection: {
    title: 'What each person sees',
    content: (
      <fieldset className="flex flex-col gap-2" aria-label="What each person sees">
        {['All rows they can already see', 'Only their own'].map((label, i) => (
          <label key={label} className="flex items-start gap-2 text-sm text-gray-900">
            <input type="radio" name="row-scope" value={String(i)} checked={i === 0} onChange={() => undefined} className="mt-0.5" />
            <span>{label}</span>
          </label>
        ))}
      </fieldset>
    ),
  },
};
const FIXTURES: Record<string, Fixture> = {
  broker: BROKER,
  adminReport: {
    name: 'Paywall Funnel',
    description: 'People you add can open this report.',
    levels: levels('Opens the report', 'Also shares saved views on it'),
    candidates: [
      { id: uid('1'), kind: 'person', name: 'Avery Quinn' },
      { id: uid('2'), kind: 'person', name: 'Bo Larkspur' },
    ],
    entries: [{ id: uid('2'), kind: 'person', name: 'Bo Larkspur', level: 'viewer' }],
    error: null,
  },
  adminView: {
    name: 'Mine',
    description: 'People you add see this view under “Shared with you”.',
    levels: levels('Opens the view', 'Also updates its filters and metric'),
    owner: { id: uid('900'), name: 'Robin Sample', isYou: true },
    candidates: [
      { id: uid('101'), kind: 'person', name: 'Avery Example' },
      { id: uid('102'), kind: 'person', name: 'Blake Builder' },
    ],
    entries: [{ id: uid('101'), kind: 'person', name: 'Avery Example', level: 'editor' }],
    error: null,
  },
  capped: { ...BROKER, entries: BROKER.entries!.map((e) => ({ ...e, maxLevel: 'viewer' as const })) },
};

// ---------------------------------------------------------------- what is recorded
interface Step {
  focus: string[];
  calls: string[];
  tabStops: string[];
  menu: string[];
  html: string[];
}
/** `lines` holds each distinct line once; a step's lists are indexes into it. */
interface Recording {
  lines: string[];
  steps: Record<string, Record<string, Record<keyof Step, string>>>;
}
const FILE = path.join(__dirname, 'sharing-parity.recorded.json');
const RECORD = process.env.RECORD_SHARING === '1';
const recorded: Recording = fs.existsSync(FILE) ? JSON.parse(fs.readFileSync(FILE, 'utf8')) : { lines: [], steps: {} };
const PARTS = ['focus', 'calls', 'tabStops', 'menu', 'html'] as const;

const indexOfLine = new Map(recorded.lines.map((line, i) => [line, i] as const));
function store(line: string): number {
  if (!indexOfLine.has(line)) indexOfLine.set(line, recorded.lines.push(line) - 1);
  return indexOfLine.get(line)!;
}
const pack = (s: Step) => Object.fromEntries(PARTS.map((k) => [k, s[k].map(store).join(' ')])) as Record<keyof Step, string>;
const unpack = (s: Record<keyof Step, string>) =>
  Object.fromEntries(PARTS.map((k) => [k, s[k] === '' ? [] : s[k].split(' ').map((i) => recorded.lines[Number(i)])])) as unknown as Step;

const say = (el: Element | null): string => {
  if (!el || el === document.body) return 'page';
  const label = el.id ? document.querySelector(`label[for="${el.id}"]`)?.textContent : null;
  const name = el.getAttribute('aria-label') ?? label ?? el.textContent ?? '';
  const state = ['aria-expanded', 'aria-disabled', 'aria-checked', 'tabindex']
    .filter((a) => el.hasAttribute(a))
    .map((a) => `${a}=${el.getAttribute(a)}`);
  if ((el as HTMLButtonElement).disabled) state.push('disabled');
  return [el.getAttribute('role') ?? el.tagName.toLowerCase(), name.trim(), ...state].join(' | ');
};

/** Rows 160px apart in a 600px dialog, so a menu placed from the wrong trigger or box shows. */
function fakeRects() {
  const box = (top: number, bottom: number, right: number) =>
    ({ top, bottom, right, left: 0, width: right, height: bottom - top, x: 0, y: top, toJSON: () => '' }) as DOMRect;
  jest.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const { menuFor, slot } = (this as HTMLElement).dataset;
    if (menuFor) {
      const at = Array.from(document.querySelectorAll('[data-menu-for]')).indexOf(this);
      return box(300 + 160 * at, 332 + 160 * at, 620);
    }
    return slot === 'sharing-dialog' ? box(100, 700, 660) : box(0, 0, 0);
  });
}

async function settle() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 20));
  });
}

function play(fixture: Fixture) {
  const { transfer, generalAccess, ...rest } = fixture;
  const calls: string[] = [];
  const writes: { resolve: () => void; reject: () => void }[] = [];
  const write = (what: string) => {
    calls.push(what);
    return new Promise<void>((res, rej) => writes.push({ resolve: () => res(), reject: () => rej(new Error('refused')) }));
  };
  let props: SharingDialogProps = {
    ...rest,
    open: true,
    onOpenChange: (o) => void calls.push(`open ${o}`),
    onGrant: (p, l) => void calls.push(`grant ${p.map((x) => x.name).join('+')} ${l}`),
    onChangeLevel: (e, l) => write(`level ${e.name} ${l}`),
    onRemove: (e) => write(`remove ${e.name}`),
    ...(transfer ? { onTransferOwnership: (e) => void calls.push(`owner ${e.name}`) } : {}),
    ...(generalAccess ? { generalAccess: { ...generalAccess, onChange: (v) => void calls.push(`access ${v}`) } } : {}),
  };
  const focus: string[] = [];
  const onFocus = (e: FocusEvent) => focus.push(say(e.target as Element));
  document.addEventListener('focusin', onFocus);
  const view = render(<SharingDialog {...props} />);
  const entries = rest.entries!;
  return {
    calls,
    focus,
    entries,
    names: entries.map((e) => (e.kind === 'role' ? `role ${e.name}` : e.name)),
    /** The producer passes other props: a read came back, a write was refused. */
    pass: (over: Partial<SharingDialogProps>) => {
      props = { ...props, ...over };
      view.rerender(<SharingDialog {...props} />);
    },
    ok: () => act(async () => writes[writes.length - 1].resolve()),
    refuse: () => act(async () => writes[writes.length - 1].reject()),
    end: () => {
      document.removeEventListener('focusin', onFocus);
      view.unmount();
    },
  };
}
type Play = ReturnType<typeof play>;

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const triggerOf = (who: string) => button(new RegExp(`^Access for ${who}: `));
const pickLevel = (name: RegExp) => fireEvent.click(within(screen.getByRole('menu')).getByRole('menuitemradio', { name }));
const pickItem = (name: RegExp) => fireEvent.click(within(screen.getByRole('menu')).getByRole('menuitem', { name }));
const answer = (name: string) =>
  fireEvent.click(within(screen.getByRole('group', { name: /^(Remove access for|Make) / })).getByRole('button', { name }));
const press = (key: string, shiftKey = false) => fireEvent.keyDown(document.activeElement as Element, { key, shiftKey });
const scrollBody = () => fireEvent.scroll(document.querySelector('[data-slot="sharing-body"]') as Element);
const openLast = (p: Play) => () => fireEvent.click(triggerOf(p.names[p.names.length - 1]));

/** Each story is a list of named steps; every step is recorded after effects ran. */
type Story = (p: Play) => [string, () => unknown][];
const STORIES: Record<string, Story> = {
  'every row menu': (p) =>
    p.names.flatMap((who): [string, () => unknown][] => [
      [`${who}: open`, () => fireEvent.click(triggerOf(who))],
      [`${who}: down`, () => press('ArrowDown')],
      [`${who}: down again`, () => press('ArrowDown')],
      [`${who}: end`, () => press('End')],
      [`${who}: Escape`, () => press('Escape')],
      [`${who}: open by key`, () => fireEvent.keyDown(triggerOf(who), { key: 'ArrowDown' })],
      [`${who}: Tab`, () => press('Tab')],
      [`${who}: open 2`, () => fireEvent.click(triggerOf(who))],
      [`${who}: Shift+Tab`, () => press('Tab', true)],
      [`${who}: open 3`, () => fireEvent.click(triggerOf(who))],
      [`${who}: its button again`, () => fireEvent.click(triggerOf(who))],
    ]),
  'what closes an open menu': (p) => [
    ['open', openLast(p)],
    ['scroll', scrollBody],
    ['open 2', openLast(p)],
    ['resize', () => act(() => void window.dispatchEvent(new Event('resize')))],
    ['open 3', openLast(p)],
    ['press outside', () => fireEvent.pointerDown(screen.getByRole('heading'))],
    ['open 4', openLast(p)],
    ['error arrives', () => p.pass({ error: 'That change did not save.' })],
    ['open 5', openLast(p)],
    ['error goes', () => p.pass({ error: null })],
    ['open 6', openLast(p)],
    ['same rows, new array', () => p.pass({ entries: [...p.entries] })],
    ['loading', () => p.pass({ entries: null })],
    ['read back', () => p.pass({ entries: p.entries })],
    ['open 7', openLast(p)],
    ['loading, the picker too', () => p.pass({ entries: null, candidates: null })],
    ['read back 2', () => p.pass({ entries: p.entries, candidates: [] })],
    ['open 8', openLast(p)],
    ['its row is gone', () => p.pass({ entries: p.entries.slice(0, -1) })],
    ['read back 3', () => p.pass({ entries: p.entries })],
    ['open 9', openLast(p)],
    ['closed by the page', () => p.pass({ open: false })],
    ['opened again', () => p.pass({ open: true })],
  ],
  remove: (p) => [
    ['open', openLast(p)],
    ['Remove access', () => pickItem(/^Remove access$/)],
    ['Cancel', () => answer('Cancel')],
    ['open 2', openLast(p)],
    ['Remove access 2', () => pickItem(/^Remove access$/)],
    ['Escape', () => press('Escape')],
    ['open 3', openLast(p)],
    ['Remove access 3', () => pickItem(/^Remove access$/)],
    ['error arrives, question open', () => p.pass({ error: 'That change did not save.' })],
    ['loading, question open', () => p.pass({ entries: null })],
    ['read back, question open', () => p.pass({ entries: p.entries, error: null })],
    ['confirmed: in flight', () => answer('Remove access')],
    ['a click on the busy row', openLast(p)],
    ['refused', p.refuse],
    ['open 4', openLast(p)],
    ['Remove access 4', () => pickItem(/^Remove access$/)],
    ['confirmed again', () => answer('Remove access')],
    ['removed', p.ok],
    ['stale read', () => p.pass({ entries: [...p.entries] })],
    ['fresh read', () => p.pass({ entries: p.entries.slice(0, -1) })],
    ['no row left', () => p.pass({ entries: [] })],
    ['no row and no owner', () => p.pass({ owner: undefined })],
  ],
  'remove the first row': (p) => [
    ['open', () => fireEvent.click(triggerOf(p.names[0]))],
    ['Remove access', () => pickItem(/^Remove access$/)],
    ['confirmed', () => answer('Remove access')],
    ['removed', p.ok],
    ['fresh read', () => p.pass({ entries: p.entries.slice(1) })],
  ],
  'change a level': (p) => {
    const e = p.entries[p.entries.length - 1];
    const [held, other, to] =
      e.level === 'viewer' ? ([/^Can view/, /^Can edit/, 'editor'] as const) : ([/^Can edit/, /^Can view/, 'viewer'] as const);
    const steps: [string, () => unknown][] = [
      ['open', openLast(p)],
      ['the level it has', () => pickLevel(held)],
      ['open 2', openLast(p)],
      ['another level', () => pickLevel(other)],
    ];
    if (e.maxLevel) return steps;
    return [
      ...steps,
      ['refused', p.refuse],
      ['open 3', openLast(p)],
      ['another level again', () => pickLevel(other)],
      ['saved', p.ok],
      ['fresh read', () => p.pass({ entries: [...p.entries.slice(0, -1), { ...e, level: to }] })],
    ];
  },
  'pick and share': () => [
    ['type', () => fireEvent.change(screen.getByRole('combobox', { name: 'Add people or roles' }), { target: { value: 'e' } })],
    ['pick', () => fireEvent.click(screen.getAllByRole('option')[0])],
    ['Share', () => fireEvent.click(button('Share'))],
    ['Done', () => fireEvent.click(button('Done'))],
  ],
};
const MAKE_OWNER: Story = (p) => [
  ['open', openLast(p)],
  ['Make owner', () => pickItem(/^Make owner/)],
  ...(p.entries[p.entries.length - 1].maxLevel
    ? []
    : ([
        ['Cancel', () => answer('Cancel')],
        ['open 2', openLast(p)],
        ['Make owner 2', () => pickItem(/^Make owner/)],
        ['confirmed', () => answer('Make owner')],
      ] as [string, () => unknown][])),
];

beforeEach(fakeRects);
afterEach(() => jest.restoreAllMocks());
afterAll(() => {
  if (RECORD) fs.writeFileSync(FILE, `${JSON.stringify(recorded, null, 1)}\n`);
});

describe.each(Object.keys(FIXTURES))('%s', (who) => {
  const stories: Record<string, Story> = { ...STORIES, ...(FIXTURES[who].transfer ? { 'make owner': MAKE_OWNER } : {}) };
  it.each(Object.keys(stories))('%s: the same dialog as before', async (title) => {
    const p = play(FIXTURES[who]);
    const key = `${who}: ${title}`;
    if (RECORD) recorded.steps[key] = {};
    const ids = new Map<string, string>();
    const steps: [string, () => unknown][] = [['start', () => undefined], ...stories[title](p)];
    for (const [name, run] of steps) {
      await run();
      await settle();
      const html = document.body.innerHTML.replace(/:r[0-9a-z]+:/g, (id) => {
        if (!ids.has(id)) ids.set(id, `:id${ids.size + 1}:`);
        return ids.get(id)!;
      });
      const menu = screen.queryByRole('menu');
      const now: Step = {
        focus: [...p.focus.splice(0), `now: ${say(document.activeElement)}`],
        calls: p.calls.splice(0),
        tabStops: Array.from(document.querySelectorAll('button, input, [tabindex]')).map(say),
        menu: menu ? Array.from(menu.children).map(say) : [],
        html: html.split(/(?<=>)(?=<)/),
      };
      if (RECORD) recorded.steps[key][name] = pack(now);
      expect({ step: name, ...now }).toEqual({ step: name, ...unpack(recorded.steps[key][name]) });
    }
    expect(steps.map(([n]) => n)).toEqual(Object.keys(recorded.steps[key]));
    p.end();
  });
});
