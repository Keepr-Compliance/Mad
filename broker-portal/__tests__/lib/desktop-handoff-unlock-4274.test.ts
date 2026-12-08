/**
 * BACKLOG-4274 (L3p): the unlock marker (notePurpose / arrivedForUnlock).
 *
 *  - `from=desktop&purpose=unlock` sets it;
 *  - a re-entry with no `from` (stale-session bounce, "Try Again") leaves it;
 *  - a fresh `from=desktop` without `purpose=unlock` removes it;
 *  - storage that throws reads as false.
 */

import {
  UNLOCK_PURPOSE_STORAGE_KEY,
  arrivedForUnlock,
  notePurpose,
} from '@/lib/desktop-handoff';

beforeEach(() => {
  window.sessionStorage.clear();
  jest.restoreAllMocks();
});

describe('unlock marker', () => {
  it('is set by from=desktop&purpose=unlock', () => {
    notePurpose('desktop', 'unlock');
    expect(arrivedForUnlock()).toBe(true);
    expect(window.sessionStorage.getItem(UNLOCK_PURPOSE_STORAGE_KEY)).toBe('1');
  });

  it('survives a re-entry without any parameter', () => {
    notePurpose('desktop', 'unlock');
    notePurpose(null, null);
    expect(arrivedForUnlock()).toBe(true);
  });

  it('is removed by a fresh from=desktop without purpose', () => {
    notePurpose('desktop', 'unlock');
    notePurpose('desktop', null);
    expect(arrivedForUnlock()).toBe(false);
  });

  it('is removed by a fresh from=desktop with another purpose value', () => {
    notePurpose('desktop', 'unlock');
    notePurpose('desktop', 'something-else');
    expect(arrivedForUnlock()).toBe(false);
  });

  it('is not set by purpose=unlock without from=desktop', () => {
    notePurpose(null, 'unlock');
    expect(arrivedForUnlock()).toBe(false);
  });

  it('reads false when storage throws', () => {
    window.sessionStorage.setItem(UNLOCK_PURPOSE_STORAGE_KEY, '1');
    jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(arrivedForUnlock()).toBe(false);
  });

  it('a write that throws does not throw out of notePurpose', () => {
    jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(() => notePurpose('desktop', 'unlock')).not.toThrow();
  });
});
