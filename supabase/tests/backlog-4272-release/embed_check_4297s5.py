#!/usr/bin/env python3
"""BACKLOG-4297 card, sittings 5A and 5B: each apply file of the card against the file the hosted test database ran. No database access.

For each of the six migrations: the file is read out of the commit it was sent from, its md5 is compared with the one the tracker row of
that apply names, and the file in this tree must be that text plus ONLY the named lines, byte for byte. Needs the full git history.

Entry 539 (BACKLOG-4306): the file RELEASE-LIST.txt names there, read out of HEAD, holds the migration text once, and that text has the pinned md5.

Usage: embed_check_4297s5.py [539 | selftest]     exit 0: every file proven (539: only that entry); 1: a difference
"""
import hashlib
import os
import re
import subprocess
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..'))
T = 'supabase/tests'
md5 = lambda b: hashlib.md5(b).hexdigest()
# version: (file, commit it was sent from, tracker row of the apply, md5 as the row names it, md5 in full, text added at the end of line 1)
RAN = {
    '20270103100000': (f'{T}/backlog-4275-trim/apply-20270103100000.sql', '7f463739720d607d67d4165d586d221ea23346c5', '89e6682f', '439710066f5198f28eb0971cc530067b', '439710066f5198f28eb0971cc530067b', ' marker: pre4275trim'),
    '20270105100000': (f'{T}/backlog-4297-p2/apply-20270105100000.sql', '4a1f046bf8a9512b94fcb35b2669d456c867ecad', 'a8072189', '5818845d', '5818845d986597511868c16136e0cc77', ''),
    '20270106100000': (f'{T}/backlog-4294/apply-20270106100000.sql', '34178cc41', 'b340115e', 'd0bc46cb', 'd0bc46cbe9c71100d7b8ac8eea93db02', ' marker: pre4294p1'),
    '20270108100000': (f'{T}/backlog-4294-p2/apply-20270108100000.sql', '4842b72f7', 'c2d8ba4c', '4ac0ce31', '4ac0ce3125c799ee4a4ce529e0a80a8c', ' marker: pre4294p2'),
    '20270109100000': (f'{T}/backlog-4297-notices/apply-20270109100000.sql', '51584c25f', '736e4c88', 'e9f79c88', 'e9f79c88214ac7eb96ec54c4776c7c32', ''),
    '20270110100000': (f'{T}/backlog-4305/apply-20270110100000.sql', '6e9484cd8', 'c20e9d54', '656c0466', '656c04662d69d8d310cdd69134f85708', ''),
}

# entry: (apply, migration, md5 of the migration text, the lines before it and after it that are not comments)
SLICE = {'539': (f'{T}/backlog-4306/apply-20270111100000.sql', 'supabase/migrations/20270111100000_backlog_4306_member_left_ends_ai_apps.sql', '70d86f9328b8234fe4bc2bb254c70fe4',
                 ["SET LOCAL statement_timeout = '10s';"],
                 ['INSERT INTO supabase_migrations.schema_migrations (version, name, statements)', "VALUES ('20270111100000', 'backlog_4306_member_left_ends_ai_apps', ARRAY[]::text[]);"])}
LIST = f'{T}/backlog-4272-release/RELEASE-LIST.txt'


def git_file(commit, path):
    r = subprocess.run(['git', 'show', f'{commit}:{path}'], cwd=REPO, capture_output=True)
    if r.returncode:
        raise SystemExit(f'cannot read {path} at {commit}: {r.stderr.decode().strip()}')
    return r.stdout


def tree_file(path):
    with open(os.path.join(REPO, path), 'rb') as fh:
        return fh.read()


def problems(ran, card, row_md5, full_md5, added):
    """[what is not proven] of one card file"""
    bad = []
    if md5(ran) != full_md5 or not full_md5.startswith(row_md5):
        bad.append(f'the file at that commit has md5 {md5(ran)}, the tracker row names {row_md5}')
    i = ran.index(b'\n')
    want = ran[:i] + added.encode() + ran[i:]
    if card != want:
        n = next((k for k, (a, b) in enumerate(zip(card, want)) if a != b), min(len(card), len(want)))
        bad.append(f'differs from the file that ran plus {added!r} at byte {n}, line {card[:n].count(10) + 1}')
    return bad


def slice_problems(entry, read):
    """[what is not proven] of one entry: read(path) gives the bytes at HEAD. The slice is what stands between the first line of the migration and the ledger
    INSERT; it is cut by the wrapper's own lines, not looked up by the text it should be"""
    path, mig, want, before, after = SLICE[entry]
    card, bad = read(path), []
    row = [l.split('|') for l in read(LIST).decode().split('\n') if l.startswith(f'{entry}|')]
    if [r[1:4] for r in row] != [['apply', path, md5(card)]]:
        bad.append(f'the list names {row}, the file has md5 {md5(card)}')
    head, tail = ('\n'.join(before) + '\n\n').encode(), ('\n' + '\n'.join(after) + '\n').encode()
    if card.count(head) != 1 or card.count(tail) != 1 or not card.endswith(tail):
        return bad + ['the lines around the migration text are not the expected ones, each once']
    i = card.index(head)
    if [l for l in card[:i].split(b'\n') if l and not l.startswith(b'--')]:
        bad.append('a statement stands before the first expected line')
    text = card[i + len(head):-len(tail)]
    if md5(text) != want or text != read(mig):
        bad.append(f'the migration text inside has md5 {md5(text)}, pinned {want}, the migration file {md5(read(mig))}')
    return bad


def slices(only=None, read=None, quiet=False):
    red = 0
    for entry in SLICE:
        if only in (None, entry):
            bad = slice_problems(entry, read or (lambda p: git_file('HEAD', p)))
            red += bool(bad)
            if not quiet:
                print(f"{entry}  {'RED   ' + '; '.join(bad) if bad else f'the migration text inside {SLICE[entry][0]} has md5 {SLICE[entry][2]}'}")
    return 1 if red else 0


def main(read=tree_file, only=None, quiet=False):
    red = 0
    for v, (path, commit, row, row_md5, full, added) in RAN.items():
        if only and v != only:
            continue
        ran, card = git_file(commit, path), read(path)
        bad = problems(ran, card, row_md5, full, added)
        red += bool(bad)
        if not quiet:
            print(f"{v}  {'RED   ' + '; '.join(bad) if bad else 'equal'}\n   ran:  {md5(ran)}  {len(ran)} bytes  row {row}, commit {commit[:9]}\n   card: {md5(card)}  {len(card)} bytes  "
                  + (f'added at the end of line 1: {added.strip()!r}, {len(added)} bytes' if added else 'nothing added'))
    return 1 if red else 0


def selftest():
    """one character added at the start, on line 1, in the middle, at the end; one removed; the marker twice; another marker"""
    wrong = 0
    for v, (path, commit, row, row_md5, full, added) in RAN.items():
        card = tree_file(path)
        nl, mid = card.index(b'\n'), len(card) // 2
        for what, x in (('a space before the first byte', b' ' + card), ('a character at the end of line 1', card[:nl] + b'.' + card[nl:]), ('a space in the middle', card[:mid] + b' ' + card[mid:]),
                        ('a line end at the end', card + b'\n'), ('the last character gone', card[:-1]), ('the marker twice', card[:nl] + (added or ' marker: x').encode() + card[nl:])):
            assert x != card
            got = main(read=lambda p, y=x: y, only=v, quiet=True)
            wrong += got != 1
            print(f"MUTATION APPLIED {v}: {what} ({len(card)} -> {len(x)} bytes): {'red' if got == 1 else 'NOT RED'}")
        got = main(only=v, quiet=True)
        wrong += got != 0
        print(f"as it is {v}: {'equal' if got == 0 else 'NOT EQUAL'}")
    for entry, (path, mig, *_) in SLICE.items():
        f = {p: git_file('HEAD', p) for p in (path, mig, LIST)}
        other = f[path].replace(b'interval \'5 seconds\'', b'interval \'6 seconds\'', 1)
        relist = lambda x: f[LIST].replace(md5(f[path]).encode(), md5(x).encode())
        for what, y in (('another migration text, the list and the migration file with it', {path: other, LIST: relist(other), mig: f[mig].replace(b'interval \'5 seconds\'', b'interval \'6 seconds\'', 1)}),
                        ('another migration text, the list with it', {path: other, LIST: relist(other)}), ('a file the list does not name', {path: f[path] + b'\n'}),
                        ('a statement before the limit', (lambda x: {path: x, LIST: relist(x)})(b'SELECT 1;\n' + f[path])), ('a statement after the ledger row', (lambda x: {path: x, LIST: relist(x)})(f[path] + b'SELECT 1;\n')),
                        ('no limit', (lambda x: {path: x, LIST: relist(x)})(f[path].replace(b"SET LOCAL statement_timeout = '10s';\n\n", b'')))):
            assert y[path] != f[path]
            got = slices(entry, lambda p, y=y: y.get(p, f[p]), quiet=True)
            wrong += got != 1
            print(f"MUTATION APPLIED {entry}: {what}: {'red' if got == 1 else 'NOT RED'}")
        got = slices(entry, quiet=True)
        wrong += got != 0
        print(f"as it is {entry}: {'equal' if got == 0 else 'NOT EQUAL'}")
    print('selftest:', 'OK' if not wrong else f'{wrong} WRONG')
    return 1 if wrong else 0


if __name__ == '__main__':
    if sys.argv[1:] == ['selftest']:
        sys.exit(selftest())
    if sys.argv[1:] and sys.argv[1] in SLICE and len(sys.argv) == 2:
        sys.exit(slices(sys.argv[1]))
    if sys.argv[1:]:
        print(__doc__)
        sys.exit(2)
    sys.exit(max(main(), slices()))
