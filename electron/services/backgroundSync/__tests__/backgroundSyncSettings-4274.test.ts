/**
 * @jest-environment node
 *
 * BACKLOG-4274 contract C1: the background sync settings parser, defaults, the
 * derived email cadence and the hand-off counter.
 */
import {
  backgroundSyncChangeCount,
  emailMinutes,
  handOffBackgroundSyncSettings,
  namesBackgroundSync,
  noteBackgroundSyncChange,
  parseBackgroundSyncSettings,
  setBackgroundSyncSettingsSink,
  type SettingsHandOff,
} from "../backgroundSyncSettings";

describe("background sync settings (BACKLOG-4274 C1)", () => {
  it("absent bag, absent key, or a non-object section → both defaults (check 1, upload 1)", () => {
    for (const bag of [undefined, null, {}, [], "x", 3, { backgroundSync: null }, { backgroundSync: [] }, { backgroundSync: "5" }]) {
      expect(parseBackgroundSyncSettings(bag)).toEqual({ checkMinutes: 1, uploadMinutes: 1 });
    }
  });

  it("every allowed value is kept, per key", () => {
    for (const c of [0, 1, 5, 15]) {
      expect(parseBackgroundSyncSettings({ backgroundSync: { checkMinutes: c } }).checkMinutes).toBe(c);
    }
    for (const u of [1, 5]) {
      expect(parseBackgroundSyncSettings({ backgroundSync: { uploadMinutes: u } }).uploadMinutes).toBe(u);
    }
  });

  it("a value outside the allowed set falls back to that key's default only (the other key is kept)", () => {
    for (const bad of [2, 10, 60, -1, "5", true, null, 0.5, 30]) {
      expect(parseBackgroundSyncSettings({ backgroundSync: { checkMinutes: bad, uploadMinutes: 5 } })).toEqual({
        checkMinutes: 1,
        uploadMinutes: 5,
      });
    }
    for (const bad of [0, 15, 2, "1", null]) {
      expect(parseBackgroundSyncSettings({ backgroundSync: { checkMinutes: 0, uploadMinutes: bad } })).toEqual({
        checkMinutes: 0,
        uploadMinutes: 1,
      });
    }
  });

  it("Off (0) is a real value, not 'absent': it is never replaced by the default", () => {
    expect(parseBackgroundSyncSettings({ backgroundSync: { checkMinutes: 0 } })).toEqual({ checkMinutes: 0, uploadMinutes: 1 });
  });

  it("emailMinutes = max(checkMinutes, 5), and 0 when the check is off (boundary sweep)", () => {
    expect(emailMinutes({ checkMinutes: 0, uploadMinutes: 1 })).toBe(0);
    expect(emailMinutes({ checkMinutes: 1, uploadMinutes: 1 })).toBe(5);
    expect(emailMinutes({ checkMinutes: 5, uploadMinutes: 1 })).toBe(5);
    expect(emailMinutes({ checkMinutes: 15, uploadMinutes: 5 })).toBe(15);
  });

  it("namesBackgroundSync: only a partial that carries the key", () => {
    expect(namesBackgroundSync({ backgroundSync: { checkMinutes: 0 } })).toBe(true);
    expect(namesBackgroundSync({ backgroundSync: undefined })).toBe(true);
    expect(namesBackgroundSync({ updates: { autoDownload: false } })).toBe(false);
    expect(namesBackgroundSync(null)).toBe(false);
    expect(namesBackgroundSync([])).toBe(false);
  });

  it("hand-off reaches the registered sink; a throwing sink never throws to the caller; unsubscribe stops it", () => {
    const got: SettingsHandOff[] = [];
    const off = setBackgroundSyncSettingsSink((h) => got.push(h));
    handOffBackgroundSyncSettings({ userId: "u1", bag: { backgroundSync: { checkMinutes: 0 } }, source: "cloud" });
    expect(got).toHaveLength(1);
    off();
    handOffBackgroundSyncSettings({ userId: "u1", bag: {}, source: "cloud" });
    expect(got).toHaveLength(1);
    setBackgroundSyncSettingsSink(() => {
      throw new Error("boom");
    });
    expect(() => handOffBackgroundSyncSettings({ userId: "u1", bag: {}, source: "write" })).not.toThrow();
    setBackgroundSyncSettingsSink(null);
  });

  it("the change counter moves on every noted change", () => {
    const before = backgroundSyncChangeCount();
    noteBackgroundSyncChange();
    noteBackgroundSyncChange();
    expect(backgroundSyncChangeCount()).toBe(before + 2);
  });
});
