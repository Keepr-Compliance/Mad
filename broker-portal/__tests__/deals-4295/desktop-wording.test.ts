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
/** The file with every line trimmed (any line ending), so a text alone on its line is "\ntext\n". */
const read = (file: string) =>
  `\n${readFileSync(path.join(REPO, file), 'utf8').split(/\r?\n/).map((l) => l.trim()).join('\n')}\n`;
/** `${x}`, {x} -> {} so the desktop's template and the registry's placeholders compare. */
const blank = (s: string) => s.replace(/\$?\{[^{}]*\}/g, '{}');
const W = PENDING_WORDING as Record<string, PendingText>;

describe('texts reused from the desktop app', () => {
  it.each(Object.entries(DESKTOP_SOURCES))('%s is still the desktop string', (key, [file, snippet]) => {
    expect([file, read(file).includes(snippet)]).toEqual([file, true]);
    // the whole literal (between quotes, tags or line ends), not a part of it
    const pieces = blank(snippet).split(/["`<>\n]/);
    expect(pieces).toContain(blank(W[key].text));
  });

  /** New texts: the desktop has none for these. A new deals_* entry must be added here or to desktopSources.ts. */
  const NEW = [
    'deals_title', 'deals_subtitle', 'deals_empty', 'deals_next_page', 'deals_first_page', 'deals_open_todos',
    'deals_contact_withheld', 'deals_contacts_more', 'deals_checklist_more', 'deals_refused_not_signed_in',
    'deals_refused_impersonating', 'deals_refused_not_entitled', 'deals_refused_rate_limited', 'deals_refused_not_found',
    'deals_refused_busy', 'deals_refused_error', 'deals_saved_from',
    'deals_tab_messages',
    'deals_messages_empty',
    'deals_channel_email',
    'deals_channel_text',
    'deals_label_needs_review',
    'deals_label_hidden',
    'deals_label_unknown',
    'deals_no_subject',
    'deals_message_from',
    'deals_message_to',
    'deals_message_cc',
    'deals_message_sent',
    'deals_message_no_body',
    'deals_message_part',
    'deals_message_prev_part',
    'deals_message_next_part',
    'deals_messages_hidden',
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
    const src = read('src/constants/contactRoles.ts');
    const values = Object.fromEntries(
      [...src.split('SPECIFIC_ROLES')[1].split('};')[0].split('} as const')[0].matchAll(/^([A-Z_]+): "([a-z_]+)"/gm)].map((m) => [m[1], m[2]])
    );
    const map = src.split('export const ROLE_DISPLAY_NAMES')[1].split('\n};')[0];
    const names = [...map.matchAll(/^(?:\[SPECIFIC_ROLES\.([A-Z_]+)\]|([a-z_]+)): "([^"]+)"/gm)].map((m) => [m[1] ? values[m[1]] : m[2], m[3]]);
    expect(names.length).toBeGreaterThanOrEqual(21);
    for (const [role, name] of names) expect([role, roleLabel(role, 'other')]).toEqual([role, name]);
  });

  it('client and agent follow the deal type (getRoleDisplayName)', () => {
    expect([roleLabel('client', 'purchase'), roleLabel('client', 'sale')]).toEqual(['Seller (Client)', 'Buyer (Client)']);
    expect([roleLabel('agent', 'purchase'), roleLabel('agent', 'sale')]).toEqual(["Buyer's Agent", 'Listing Agent']);
    expect([roleLabel(null, 'sale'), roleLabel('escrow', 'sale'), roleLabel('constructor', 'sale')]).toEqual(['Unknown Role', 'Escrow', 'Constructor']);
  });
});
