/** BACKLOG-4298: the shared CSV cell writer. */

import { describe, it, expect } from 'vitest';
import { toCsvCell } from '@/lib/csv-cell';

// [name, character, whether the finished cell needs quotes because of it]
const LEADING: Array<[string, string, boolean]> = [
  ['equals', '=', false],
  ['plus', '+', false],
  ['minus', '-', false],
  ['at', '@', false],
  ['tab', '\t', false],
  ['carriage return', '\r', true],
  ['line feed', '\n', true],
];

const wrap = (value: string, quoted: boolean) => (quoted ? `"${value}"` : value);

describe('toCsvCell: strings', () => {
  it.each(LEADING)('%s first: gets an apostrophe', (_name, ch, quoted) => {
    expect(toCsvCell(`${ch}1+1`)).toBe(wrap(`'${ch}1+1`, quoted));
  });

  it.each(LEADING)('%s alone: gets an apostrophe', (_name, ch, quoted) => {
    expect(toCsvCell(ch)).toBe(wrap(`'${ch}`, quoted));
  });

  it.each(LEADING)('%s second: unchanged', (_name, ch, quoted) => {
    expect(toCsvCell(`a${ch}1`)).toBe(wrap(`a${ch}1`, quoted));
  });

  it.each(LEADING)('%s after a space: unchanged', (_name, ch, quoted) => {
    expect(toCsvCell(` ${ch}1+1`)).toBe(wrap(` ${ch}1+1`, quoted));
  });

  it.each(LEADING)('%s first, with a comma, a quote and a line break: apostrophe inside the quotes', (_name, ch) => {
    expect(toCsvCell(`${ch}a,"b"\nc`)).toBe(`"'${ch}a,""b""\nc"`);
  });

  it('every other printable ASCII first character is left alone', () => {
    const changed = Array.from({ length: 95 }, (_, i) => String.fromCharCode(32 + i)).filter((ch) =>
      toCsvCell(`${ch}x`).replace(/^"/, '').startsWith("'") && ch !== "'",
    );
    expect(changed).toEqual(['+', '-', '=', '@']);
  });

  it('a number typed as text is text', () => {
    expect(toCsvCell('-5')).toBe("'-5");
    expect(toCsvCell('+15550100')).toBe("'+15550100");
    expect(toCsvCell('5')).toBe('5');
  });

  it('quotes only for a comma, a quote or a line break', () => {
    expect(toCsvCell('a,b')).toBe('"a,b"');
    expect(toCsvCell('a"b')).toBe('"a""b"');
    expect(toCsvCell('a\nb')).toBe('"a\nb"');
    expect(toCsvCell('a\rb')).toBe('"a\rb"');
    expect(toCsvCell('a,"b"\nc')).toBe('"a,""b""\nc"');
    expect(toCsvCell('plain text')).toBe('plain text');
  });
});

describe('toCsvCell: everything else', () => {
  it('empty string, null and undefined are empty cells', () => {
    expect(toCsvCell('')).toBe('');
    expect(toCsvCell(null)).toBe('');
    expect(toCsvCell(undefined)).toBe('');
  });

  it('numbers and booleans are written as they are', () => {
    expect(toCsvCell(-5)).toBe('-5');
    expect(toCsvCell(-0.25)).toBe('-0.25');
    expect(toCsvCell(0)).toBe('0');
    expect(toCsvCell(false)).toBe('false');
  });

  it('objects and arrays are quoted JSON', () => {
    expect(toCsvCell({ note: '=1+1' })).toBe('"{""note"":""=1+1""}"');
    expect(toCsvCell(['-5', -5])).toBe('"[""-5"",-5]"');
  });
});
