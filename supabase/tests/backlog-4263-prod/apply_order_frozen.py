"""BACKLOG-4284: apply-order.txt may grow, but only after the rows frozen in apply-order-2.50.txt.

apply-order-2.50.txt is a byte-for-byte copy of apply-order.txt as the 2.50.0 release shipped it (39 data rows at file
lines 8-46). The release kits that describe that runbook (backlog-4272-held-prod, backlog-4272-rehearsal) read the
frozen copy. gen.py keeps writing apply-order.txt from supabase/migrations, so a later migration adds a row to it.

This check holds the two together:
  1. apply-order-2.50.txt is unchanged (its md5 is pinned below; it has 39 data rows at file lines 8-46);
  2. apply-order.txt starts with the whole text of apply-order-2.50.txt, byte for byte (so its lines 1-46 are the same
     lines, and "apply-order line N" means the same row in both files for N <= 46);
  3. every line after that is a data row, and the versions of those rows rise strictly, each after the last frozen row.

Usage (from the repo root):
  python3 supabase/tests/backlog-4263-prod/apply_order_frozen.py check
  python3 supabase/tests/backlog-4263-prod/apply_order_frozen.py selftest
  python3 supabase/tests/backlog-4263-prod/apply_order_frozen.py selftest --control-green-ok   one case expects the
      wrong answer, so the selftest must FAIL (exit 1)
"""
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REL = 'supabase/tests/backlog-4263-prod'
LIVE = os.path.join(HERE, 'apply-order.txt')
FROZEN = os.path.join(HERE, 'apply-order-2.50.txt')
# FROZEN_MD5 must never move: a different md5 means the shipped 2.50 runbook changed. The kits' own 39-row pins
# (backlog-4272-held-prod, backlog-4272-rehearsal) are the second layer; neither is to be loosened.
FROZEN_MD5 = 'c665b9331237ad1b9d768d7dfce1d658'
FROZEN_ROWS = 39
FROZEN_LINES = (8, 46)
ROW = re.compile(r'^(\d{14}) \| ')

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()


def data_rows(text):
    """(file line number, version) of every data row"""
    return [(n, m.group(1)) for n, l in enumerate(text.split('\n'), 1) for m in [ROW.match(l)] if m]


def problems(live, frozen, frozen_md5=FROZEN_MD5):
    """every way live/frozen break the rule; [] when they hold. Also returns the number of rows after the frozen ones."""
    bad = []
    if md5(frozen) != frozen_md5:
        bad.append(f'apply-order-2.50.txt changed: md5 {md5(frozen)}, pinned {frozen_md5}')
    rows = data_rows(frozen)
    if len(rows) != FROZEN_ROWS or not rows or (rows[0][0], rows[-1][0]) != FROZEN_LINES:
        bad.append(f'apply-order-2.50.txt: {len(rows)} data rows at lines {rows[0][0] if rows else "-"}-{rows[-1][0] if rows else "-"}, '
                   f'expected {FROZEN_ROWS} at lines {FROZEN_LINES[0]}-{FROZEN_LINES[1]}')
    if not frozen.endswith('\n'):
        bad.append('apply-order-2.50.txt does not end with a newline')
    if not live.startswith(frozen):
        a, b = live.split('\n'), frozen.split('\n')
        first = next((i + 1 for i in range(min(len(a), len(b))) if a[i] != b[i]), min(len(a), len(b)) + 1)
        bad.append(f'apply-order.txt does not start with apply-order-2.50.txt: first differing line {first}')
        return bad, 0
    tail = live[len(frozen):]
    if tail and not tail.endswith('\n'):
        bad.append('apply-order.txt does not end with a newline')
    after = tail.split('\n')[:-1] if tail else []
    last = rows[-1][1] if rows else '0' * 14
    for i, line in enumerate(after, len(frozen.split('\n'))):
        m = ROW.match(line)
        if not m:
            bad.append(f'apply-order.txt line {i}: not a data row after the frozen rows')
            continue
        if m.group(1) <= last:
            bad.append(f'apply-order.txt line {i}: version {m.group(1)} does not sort after {last}')
        last = max(last, m.group(1))
    return bad, len(after)


def check():
    live = open(LIVE, encoding='utf-8', newline='').read()
    frozen = open(FROZEN, encoding='utf-8', newline='').read()
    bad, n = problems(live, frozen)
    print('\n'.join(bad) if bad else
          f'check: OK; apply-order-2.50.txt md5 {FROZEN_MD5}, {FROZEN_ROWS} rows at lines {FROZEN_LINES[0]}-{FROZEN_LINES[1]}; '
          f'apply-order.txt starts with it and has {n} later row(s), versions rising')
    return 1 if bad else 0


def selftest(green_ok=False):
    frozen = open(FROZEN, encoding='utf-8', newline='').read()
    fl = frozen.split('\n')
    row = lambda v: f'{v} | {v}_x.sql | {"0" * 32} | transport_lock_timeout: true | postcheck: - | creates: (none at top level)'
    first_row, last_row = fl[FROZEN_LINES[0] - 1], fl[FROZEN_LINES[1] - 1]
    last_v = last_row[:14]
    later = str(int(last_v) + 1)
    def swap(text, old, new):
        assert text.count(old) == 1 and old != new, ('the selftest mutation matched no single line', old[:40])
        return text.replace(old, new, 1)

    def md5_char(line):
        """the same row with the first character of its md5 field changed"""
        f = line.split(' | ')
        f[2] = ('0' if f[2][0] != '0' else '1') + f[2][1:]
        return ' | '.join(f)
    mid = '\n'.join(fl[:20] + [row('20261117120001')] + fl[20:])
    cases = [
        # (name, live, frozen, frozen pin or None for the real one, expect OK)
        ('the files as they are', open(LIVE, encoding='utf-8', newline='').read(), frozen, None, True),
        ('live equal to frozen', frozen, frozen, None, True),
        ('one later row appended', frozen + row(later) + '\n', frozen, None, True),
        ('three later rows appended, rising', frozen + ''.join(row(str(int(later) + i)) + '\n' for i in range(3)), frozen, None, True),
        ('one md5 character changed in the last frozen row of the live file', swap(frozen, last_row, md5_char(last_row)) + row(later) + '\n', frozen, None, False),
        ('one md5 character changed in the first live row', swap(frozen, first_row, md5_char(first_row)), frozen, None, False),
        ('a row inserted in the middle of the live file', mid, frozen, None, False),
        ('a row appended whose version sorts before the last frozen row', frozen + row('20261210000000') + '\n', frozen, None, False),
        ('a row appended equal to the last frozen version', frozen + row(last_v) + '\n', frozen, None, False),
        ('later rows out of order', frozen + row(str(int(later) + 5)) + '\n' + row(later) + '\n', frozen, None, False),
        ('a comment line after the frozen rows', frozen + '# note\n', frozen, None, False),
        ('the last live row deleted', '\n'.join(fl[:FROZEN_LINES[1] - 1] + fl[FROZEN_LINES[1]:]), frozen, None, False),
        ('a frozen row changed (pin unchanged)', swap(frozen, last_row, last_row.replace(last_v, later, 1)),
         swap(frozen, last_row, last_row.replace(last_v, later, 1)), None, False),
        ('the last frozen row deleted (pin unchanged)', '\n'.join(fl[:FROZEN_LINES[1] - 1] + fl[FROZEN_LINES[1]:]),
         '\n'.join(fl[:FROZEN_LINES[1] - 1] + fl[FROZEN_LINES[1]:]), None, False),
        ('the last frozen row deleted, pin moved to match: the row count still refuses',
         '\n'.join(fl[:FROZEN_LINES[1] - 1] + fl[FROZEN_LINES[1]:]), '\n'.join(fl[:FROZEN_LINES[1] - 1] + fl[FROZEN_LINES[1]:]),
         md5('\n'.join(fl[:FROZEN_LINES[1] - 1] + fl[FROZEN_LINES[1]:])), False),
        ('live file missing its last newline', frozen + row(later), frozen, None, False),
        # the files are read with newline='' (bytes as on disk): a CRLF copy is a different file
        ('live file with CRLF line ends', frozen.replace('\n', '\r\n'), frozen, None, False),
        ('both files with CRLF line ends (pin unchanged)', frozen.replace('\n', '\r\n'), frozen.replace('\n', '\r\n'), None, False),
    ]
    if green_ok:
        cases[6] = cases[6][:4] + (True,)
    bad = 0
    for name, live, fz, pin, want in cases:
        got_bad, _ = problems(live, fz, pin or FROZEN_MD5)
        got = not got_bad
        print(f"{'ok ' if got == want else 'BAD'} {name}: {'OK' if got else got_bad[0]}")
        bad += got != want
    print(f'selftest: {len(cases)} cases ({sum(1 for c in cases if c[4])} expect OK, {sum(1 for c in cases if not c[4])} expect a refusal), '
          + ('OK' if not bad else f'{bad} FAILED'))
    return 1 if bad else 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['check']:
        sys.exit(check())
    if a[:1] == ['selftest']:
        sys.exit(selftest(green_ok='--control-green-ok' in a[1:]))
    print(__doc__)
    sys.exit(2)
