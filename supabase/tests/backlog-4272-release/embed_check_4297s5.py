#!/usr/bin/env python3
"""BACKLOG-4297 card, sittings 5A and 5B: each apply file of the card against the file the hosted test database ran. No database access.

For each of the six migrations: the file is read out of the commit it was sent from, its md5 is compared with the one the tracker row of
that apply names, and the file in this tree must be that text plus ONLY the named lines, byte for byte. Needs the full git history.

Usage: embed_check_4297s5.py [selftest]     exit 0: every file proven; 1: a difference; 3: proven except the ones that wait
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
    # not run yet: no commit and no tracker row; the md5 is the kit's, commit dd0314b708
    '20270110100000': (f'{T}/backlog-4305/apply-20270110100000.sql', None, None, None, '656c04662d69d8d310cdd69134f85708', ''),
}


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


def main(read=tree_file, only=None, quiet=False):
    red = waits = 0
    for v, (path, commit, row, row_md5, full, added) in RAN.items():
        if only and v != only:
            continue
        if commit is None:
            waits += 1
            if not quiet:
                there = os.path.exists(os.path.join(REPO, path))
                print(f"{v}  PENDING  the hosted test database has not run this apply yet; the kit's file "
                      + (f"has md5 {md5(read(path))}, {'the expected one, nothing added' if md5(read(path)) == full else 'NOT the expected ' + full}" if there else 'is not in this tree'))
                red += there and md5(read(path)) != full
            continue
        ran, card = git_file(commit, path), read(path)
        bad = problems(ran, card, row_md5, full, added)
        red += bool(bad)
        if not quiet:
            print(f"{v}  {'RED   ' + '; '.join(bad) if bad else 'equal'}\n   ran:  {md5(ran)}  {len(ran)} bytes  row {row}, commit {commit[:9]}\n   card: {md5(card)}  {len(card)} bytes  "
                  + (f'added at the end of line 1: {added.strip()!r}, {len(added)} bytes' if added else 'nothing added'))
    return 1 if red else 3 if waits else 0


def selftest():
    """one character added at the start, on line 1, in the middle, at the end; one removed; the marker twice; another marker"""
    wrong = 0
    for v, (path, commit, row, row_md5, full, added) in RAN.items():
        if commit is None:
            continue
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
    print('selftest:', 'OK' if not wrong else f'{wrong} WRONG')
    return 1 if wrong else 0


if __name__ == '__main__':
    sys.exit(selftest() if sys.argv[1:] == ['selftest'] else main())
