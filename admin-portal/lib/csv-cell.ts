/**
 * One CSV cell. Every CSV this portal writes builds its cells here.
 *
 * - null / undefined: an empty cell.
 * - string: text. A value whose first character is `=`, `+`, `-`, `@`, a tab, a
 *   carriage return or a line feed gets a leading apostrophe, so it opens as text.
 * - number / bigint / boolean: written as is. The JS type decides, not the
 *   characters: the string "-5" is text, the number -5 stays a number.
 * - object: its JSON, always quoted.
 *
 * Only the first character counts. A value that starts with a space is written
 * unchanged.
 */

const LEADING_CHARACTERS = new Set(['=', '+', '-', '@', '\t', '\r', '\n']);

function asText(value: string): string {
  return LEADING_CHARACTERS.has(value.charAt(0)) ? `'${value}` : value;
}

function quote(value: string): string {
  return `"${value.replace(/"/g, '""')}"`;
}

export function toCsvCell(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'object') return quote(JSON.stringify(value));

  const cell = typeof value === 'string' ? asText(value) : String(value);
  return /[",\n\r]/.test(cell) ? quote(cell) : cell;
}
