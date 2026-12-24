/**
 * BACKLOG-4292: saved views for the decisions list, the storage module
 * (decisionsSavedViews.ts). Kept in this browser, one key per user; anything unreadable
 * JSON or a non-array is "nothing stored", a malformed entry is skipped; storage that throws never crashes, and a failed save
 * or delete is reported to the caller.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { id } from './fixtures';
import {
  MAX_SAVED_VIEWS,
  browserStorage,
  readSavedViews,
  removeSavedView,
  sanitizeViewFilters,
  saveSavedView,
  savedViewsKey,
  writeSavedViews,
  type DecisionSavedView,
  type ViewStorage,
} from '@/app/dashboard/pm/decisions/decisionsSavedViews';

const A = id(901);
const B = id(902);

function memoryStorage(): ViewStorage & { data: Map<string, string> } {
  const data = new Map<string, string>();
  return {
    data,
    getItem: (k) => (data.has(k) ? (data.get(k) as string) : null),
    setItem: (k, v) => {
      data.set(k, String(v));
    },
  };
}

const view = (name: string, over: Partial<DecisionSavedView> = {}): DecisionSavedView => ({
  name,
  statuses: ['open'],
  itemIds: [id(2)],
  lastBy: ['owner'],
  ...over,
});

const filters = { statuses: ['open' as const], itemIds: [id(2)], lastBy: ['agent' as const] };

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('saved views storage: round trip', () => {
  it('save then read returns the view under the per-user key', () => {
    const s = memoryStorage();
    const r = saveSavedView(s, A, '  Open, mine  ', filters);
    expect(r).toEqual({ ok: true, views: [{ name: 'Open, mine', ...filters }] });
    expect(s.data.has(`decisions-saved-views:${A}`)).toBe(true);
    expect(savedViewsKey(A)).toBe(`decisions-saved-views:${A}`);
    expect(readSavedViews(s, A)).toEqual([{ name: 'Open, mine', ...filters }]);
  });

  it('a second user reads none of the first user’s views', () => {
    const s = memoryStorage();
    saveSavedView(s, A, 'Mine', filters);
    expect(readSavedViews(s, B)).toEqual([]);
    expect(readSavedViews(s, null)).toEqual([]);
  });

  it('a same name (any case) replaces in place; the list keeps its order', () => {
    const s = memoryStorage();
    saveSavedView(s, A, 'One', filters);
    saveSavedView(s, A, 'Two', filters);
    const r = saveSavedView(s, A, 'one', { statuses: [], itemIds: [], lastBy: [] });
    expect(r.ok).toBe(true);
    expect(readSavedViews(s, A)).toEqual([
      { name: 'one', statuses: [], itemIds: [], lastBy: [] },
      { name: 'Two', ...filters },
    ]);
  });

  it('remove drops the named view', () => {
    const s = memoryStorage();
    saveSavedView(s, A, 'One', filters);
    saveSavedView(s, A, 'Two', filters);
    expect(removeSavedView(s, A, 'One')).toEqual([{ name: 'Two', ...filters }]);
    expect(readSavedViews(s, A)).toEqual([{ name: 'Two', ...filters }]);
  });

  it('names: trimmed, 1-60 characters', () => {
    const s = memoryStorage();
    expect(saveSavedView(s, A, '   ', filters)).toEqual({ ok: false, reason: 'name' });
    expect(saveSavedView(s, A, 'x'.repeat(61), filters)).toEqual({ ok: false, reason: 'name' });
    expect(saveSavedView(s, A, 'x'.repeat(60), filters).ok).toBe(true);
  });

  it('cap 30: a new name is refused, replacing one is not', () => {
    const s = memoryStorage();
    for (let i = 0; i < MAX_SAVED_VIEWS; i++) expect(saveSavedView(s, A, `v${i}`, filters).ok).toBe(true);
    expect(saveSavedView(s, A, 'one more', filters)).toEqual({ ok: false, reason: 'cap' });
    expect(saveSavedView(s, A, 'v3', { statuses: [], itemIds: [], lastBy: [] }).ok).toBe(true);
    expect(readSavedViews(s, A)).toHaveLength(30);
  });
});

describe('saved views storage: unreadable is nothing stored, a bad entry is skipped', () => {
  const stored = (text: string) => {
    const s = memoryStorage();
    s.data.set(savedViewsKey(A), text);
    return readSavedViews(s, A);
  };

  it.each([
    ['malformed JSON', '[{"name":'],
    ['non-array object', JSON.stringify({ name: 'x', statuses: [], itemIds: [], lastBy: [] })],
    ['a string', JSON.stringify('views')],
    ['null', 'null'],
    ['an entry missing lastBy', JSON.stringify([{ name: 'x', statuses: [], itemIds: [] }])],
    ['a numeric name', JSON.stringify([{ name: 5, statuses: [], itemIds: [], lastBy: [] }])],
    ['an empty name', JSON.stringify([{ name: '  ', statuses: [], itemIds: [], lastBy: [] }])],
    ['a 61-character name', JSON.stringify([view('x'.repeat(61))])],
    ['a non-string in a list', JSON.stringify([{ ...view('x'), itemIds: [5] }])],
    ['a list that is not an array', JSON.stringify([{ ...view('x'), statuses: 'open' }])],
  ])('%s', (_label, text) => {
    expect(stored(text)).toEqual([]);
  });

  it('one bad entry among good ones: only the good ones are read', () => {
    const got = stored(JSON.stringify([view('ok'), null, { name: 5 }, view('ok2')]));
    expect(got.map((v) => v.name)).toEqual(['ok', 'ok2']);
  });

  it('a store with one bad entry and two good ones: saving a third keeps all three good ones, the bad one gone', () => {
    const s = memoryStorage();
    s.data.set(savedViewsKey(A), JSON.stringify([view('One'), { name: 'bad' }, view('Two')]));
    expect(saveSavedView(s, A, 'Three', filters).ok).toBe(true);
    const names = JSON.parse(s.data.get(savedViewsKey(A)) as string).map((v: DecisionSavedView) => v.name);
    expect(names).toEqual(['One', 'Two', 'Three']);
  });

  it('a store with one bad entry and two good ones: deleting one keeps the other good one', () => {
    const s = memoryStorage();
    s.data.set(savedViewsKey(A), JSON.stringify([view('One'), { name: 'bad' }, view('Two')]));
    expect(removeSavedView(s, A, 'One')?.map((v) => v.name)).toEqual(['Two']);
    expect(JSON.parse(s.data.get(savedViewsKey(A)) as string).map((v: DecisionSavedView) => v.name)).toEqual(['Two']);
  });

  it('31 good entries read as the first 30', () => {
    const got = stored(JSON.stringify(Array.from({ length: 31 }, (_, i) => view(`v${i}`))));
    expect(got).toHaveLength(30);
    expect(got[29].name).toBe('v29');
  });

  it('exactly 30 well-shaped views are read', () => {
    expect(stored(JSON.stringify(Array.from({ length: 30 }, (_, i) => view(`v${i}`))))).toHaveLength(30);
  });

  it('well-shaped views keep unknown VALUES (checked on load, not on read)', () => {
    const odd = { name: 'Odd', statuses: ['bogus'], itemIds: ['x'], lastBy: ['nobody'] };
    expect(stored(JSON.stringify([odd]))).toEqual([odd]);
  });
});

describe('saved views storage: storage that throws', () => {
  const throwing = (on: 'get' | 'set'): ViewStorage => ({
    getItem: (k) => {
      if (on === 'get') throw new Error('blocked');
      return k === savedViewsKey(A) ? JSON.stringify([view('One')]) : null;
    },
    setItem: () => {
      if (on === 'set') throw new Error('quota');
    },
  });

  it('getItem throws: nothing stored, no crash', () => {
    expect(readSavedViews(throwing('get'), A)).toEqual([]);
  });

  it('setItem throws: write, save and remove report failure', () => {
    const s = throwing('set');
    expect(writeSavedViews(s, A, [view('One')])).toBe(false);
    expect(saveSavedView(s, A, 'Two', filters)).toEqual({ ok: false, reason: 'storage' });
    expect(removeSavedView(s, A, 'One')).toBeNull();
  });

  it('no storage or no user: nothing read, nothing written', () => {
    expect(readSavedViews(null, A)).toEqual([]);
    expect(writeSavedViews(null, A, [])).toBe(false);
    expect(writeSavedViews(memoryStorage(), null, [])).toBe(false);
  });

  it('reading window.localStorage itself throws: browserStorage is null', () => {
    vi.stubGlobal('window', {
      get localStorage(): Storage {
        throw new Error('SecurityError');
      },
    });
    expect(browserStorage()).toBeNull();
  });
});

describe('a loaded view is validated before it reaches the filters', () => {
  it('keeps only known statuses, known kinds and well-formed uuids', () => {
    expect(
      sanitizeViewFilters({
        name: 'Mixed',
        statuses: ['open', 'bogus', 'withdrawn', 'open'],
        itemIds: ['x', id(2), `${id(3)}; drop`, id(2)],
        lastBy: ['agent', 'nobody', 'owner'],
      })
    ).toEqual({ statuses: ['open', 'withdrawn'], itemIds: [id(2)], lastBy: ['agent', 'owner'] });
  });

  it('all invalid: three empty lists', () => {
    expect(sanitizeViewFilters({ name: 'Bad', statuses: ['bogus'], itemIds: ['x'], lastBy: ['nobody'] })).toEqual({
      statuses: [],
      itemIds: [],
      lastBy: [],
    });
  });
});
