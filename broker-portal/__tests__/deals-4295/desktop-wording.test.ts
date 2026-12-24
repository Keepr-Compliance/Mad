/**
 * @jest-environment node
 *
 * BACKLOG-4295 (owner ruling of 2026-12-24: reuse the desktop app's wording): every My deals text taken from the Keepr
 * desktop app is still the desktop's string. Reads the desktop source files as text; nothing is imported from them.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { roleLabel, typeLabel } from '@/lib/deals/text';
import { PENDING_WORDING, type PendingText } from '@/lib/wording/pendingWording';
import { DESKTOP_SOURCES } from './desktopSources';

const REPO = path.resolve(__dirname, '../../..');
/** Line breaks and indentation do not count: runs of white space are one space, and none beside a tag's < or >. */
const squash = (s: string) => s.replace(/\s+/g, ' ').replace(/ ?([<>]) ?/g, '$1');
const read = (file: string) => readFileSync(path.join(REPO, file), 'utf8');
/** `${x}`, {x} -> {} so the desktop's template and the registry's placeholders compare. */
const blank = (s: string) => s.replace(/\$?\{[^{}]*\}/g, '{}');
const W = PENDING_WORDING as Record<string, PendingText>;

describe('texts reused from the desktop app', () => {
  it.each(Object.entries(DESKTOP_SOURCES))('%s is still the desktop string', (key, [file, snippet]) => {
    expect([file, squash(read(file)).includes(squash(snippet))]).toEqual([file, true]);
    // the whole literal (between quotes, tags or line ends), not a part of it
    const pieces = blank(snippet).split(/["`<>]/);
    expect(pieces).toContain(blank(W[key].text));
  });

  it('a reflowed tag is the same text, and another text is not', () => {
    expect(squash('<b>\n  Key Contacts\n</b>')).toBe(squash('<b>Key Contacts</b>'));
    expect(squash('<b>Key People</b>')).not.toContain('>Key Contacts<');
  });

  /** New texts: the desktop has none for these. A new deals_* entry must be added here or to desktopSources.ts. */
  const NEW = [
    'deals_title', 'deals_subtitle', 'deals_empty', 'deals_empty_line', 'deals_empty_filtered', 'deals_back',
    'deals_open_todos', 'deals_contact_withheld', 'deals_contacts_more', 'deals_checklist_more',
    'deals_refused_not_signed_in', 'deals_refused_impersonating', 'deals_refused_not_entitled',
    'deals_refused_rate_limited', 'deals_refused_not_found', 'deals_refused_busy', 'deals_refused_error', 'deals_saved_from',
    'deals_label_unknown', 'deals_message_part', 'deals_messages_hidden', 'deals_messages_more', 'deals_messages_short',
    'deals_messages_earlier', 'deals_messages_later',
  ];
  it('every deals_* entry is either from the desktop or named as new', () => {
    const keys = Object.keys(W).filter((k) => k.startsWith('deals_'));
    expect([...Object.keys(DESKTOP_SOURCES), ...NEW].sort()).toEqual([...keys].sort());
  });
});

describe('names of stored values, against the desktop maps', () => {
  it('deal types', () => {
    expect([typeLabel('purchase'), typeLabel('sale'), typeLabel('other'), typeLabel(null)]).toEqual(['Listing', 'Sale', 'Other', 'Other']);
  });

  it('every role of ROLE_DISPLAY_NAMES reads as it does on the desktop', () => {
    const src = read('src/constants/contactRoles.ts').replace(/\r\n/g, '\n');
    const values = Object.fromEntries(
      [...src.split('SPECIFIC_ROLES')[1].split('};')[0].split('} as const')[0].matchAll(/^\s*([A-Z_]+): "([a-z_]+)"/gm)].map((m) => [m[1], m[2]])
    );
    const map = src.split('export const ROLE_DISPLAY_NAMES')[1].split('\n};')[0];
    const names = [...map.matchAll(/^\s*(?:\[SPECIFIC_ROLES\.([A-Z_]+)\]|([a-z_]+)): "([^"]+)"/gm)].map((m) => [m[1] ? values[m[1]] : m[2], m[3]]);
    expect(names.length).toBeGreaterThanOrEqual(21);
    for (const [role, name] of names) expect([role, roleLabel(role, 'other')]).toEqual([role, name]);
  });

  it('client and agent follow the deal type (getRoleDisplayName)', () => {
    expect([roleLabel('client', 'purchase'), roleLabel('client', 'sale')]).toEqual(['Seller (Client)', 'Buyer (Client)']);
    expect([roleLabel('agent', 'purchase'), roleLabel('agent', 'sale')]).toEqual(["Buyer's Agent", 'Listing Agent']);
    expect([roleLabel(null, 'sale'), roleLabel('escrow', 'sale'), roleLabel('constructor', 'sale')]).toEqual(['Unknown Role', 'Escrow', 'Constructor']);
  });
});
