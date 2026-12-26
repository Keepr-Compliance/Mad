"""BACKLOG-4305: three pieces of the committed SQL, cut out of the text and run on SQLite: who loses connections, who is told, and the order of the claim.

A mutated statement gives a mutated model. It is not PostgreSQL: locks, tries, grants, the job's states and the rollback are decided on a database only."""
import functools
import random
import re
import sqlite3

STATUS = ['pending', 'active', 'suspended', 'expired', 'unassigned', None]
ROLES = ['agent', 'broker', 'admin', 'it_admin']


def lite(sql):
    sql = re.sub(r'/\*.*?\*/', ' ', sql)
    for a, b in (('public.member_status_grants_access(m.license_status)', "coalesce(m.license_status = 'active', 0)"), ('public.member_status_grants_access(y.license_status)', "coalesce(y.license_status = 'active', 0)"),
                 ('NOT public.member_status_is_deactivated(m.license_status)', "NOT coalesce(m.license_status IN ('suspended', 'expired'), 0)"), ('public.', ''), ('v.done_by', ':presser'), ('v.kind', "'everyone'")):
        sql = sql.replace(a, b)
    return sql


def members_db():
    """brokerage 1: every role with every status, one person each, and an invited row without an account; brokerage 2: one agent; person 1 presses"""
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE organization_members (organization_id, user_id, role, license_status)')
    db.execute('CREATE TABLE organizations (id, slug)')
    db.executemany('INSERT INTO organizations VALUES (?, ?)', [(1, 'fx4305-a'), (2, 'fx4305-b')])
    people = [(r, s) for r in reversed(ROLES) for s in STATUS]
    people.sort(key=lambda p: p != ('admin', 'active'))
    db.executemany('INSERT INTO organization_members VALUES (1, ?, ?, ?)', [(i, r, s) for i, (r, s) in enumerate(people, 1)])
    db.executemany('INSERT INTO organization_members VALUES (?, ?, ?, ?)', [(1, None, 'agent', 'pending'), (2, 99, 'agent', 'active')])
    return db, dict(enumerate(people, 1))


@functools.lru_cache(maxsize=None)
def loses(fn):
    """the committed member list: must be exactly the accounts of brokerage 1"""
    m = re.search(r'v_members := ARRAY\((SELECT DISTINCT.*?)\);', fn, re.S)
    if not m:
        return False
    db, people = members_db()
    got = {r[0] for r in db.execute(lite(m.group(1)).replace('p_org', '1').replace('v_uid', '1').replace(' IN (SELECT o.id', ' IN (SELECT o.id'))}
    return got == set(people)


@functools.lru_cache(maxsize=None)
def told(fn):
    """people 1 (admin, active, presses), an active agent and a suspended admin lost a connection: the active admins and these three, each once"""
    m = re.search(r'SELECT z\.user_id, bool_or.*?GROUP BY z\.user_id', fn, re.S)
    db, people = members_db()
    who = {v: k for k, v in people.items()}
    lost = [1, who[('agent', 'active')], who[('admin', 'suspended')]]
    q = lite(m.group(0)).replace('bool_or', 'max').replace('v.organization_id', '1').replace('unnest(v.affected) x(user_id)', '(SELECT value AS user_id FROM json_each(:lost)) x')
    db.execute('CREATE TABLE mcp_connections (user_id)')
    got = {r[0]: (bool(r[1]), bool(r[2])) for r in db.execute(q, {'presser': 1, 'lost': str(lost)})}
    admins = {1, who[('it_admin', 'active')]}
    return got == {p: (p in admins, p in lost) for p in admins | set(lost)}


@functools.lru_cache(maxsize=None)
def order(fn, seed=0):
    """the order clauses of the claim, over brokerages of 1 to 6 events at tied and different times: 24 cases, random ids"""
    turn = re.search(r'row_number\(\) OVER \((.*?)\) AS turn\s+/\*FAIR:turn', fn).group(1)
    pick = re.search(r'(ORDER BY [^\n]*?)\s+/\*FAIR:claim', fn).group(1)
    final = re.search(r'(ORDER BY [^\n]*?)\), \'\[\]\'::jsonb\)\s+/\*FAIR:answer', fn).group(1)
    rnd, ok = random.Random(seed), True
    for many in (1, 2, 5, 6):
        for shift in (-3600, 0, 3600):
            for tied in (True, False):
                db = sqlite3.connect(':memory:')
                db.execute('CREATE TABLE x (id, organization_id, is_admin, done_at)')
                rows = [(rnd.random(), 1, a, 0 if tied else g) for g in range(many) for a in (1, 1, 1, 0)] + [(rnd.random(), 2, a, shift) for a in (1, 0)]
                db.executemany('INSERT INTO x VALUES (?, ?, ?, ?)', rows)
                got = db.execute(f"WITH r AS (SELECT x.id, row_number() OVER ({turn.replace('v.', 'x.')}) AS turn FROM x), u AS (SELECT x.*, r.turn FROM x JOIN r ON r.id = x.id {pick} LIMIT 20) SELECT u.id FROM u {final}").fetchall()
                place = {i: n for o in (1, 2) for n, i in enumerate([r[0] for r in sorted((r for r in rows if r[1] == o), key=lambda r: (-r[2], r[3], r[0]))])}
                at = {r[0]: r[3] for r in rows}
                ok &= [g[0] for g in got] == sorted(place, key=lambda i: (place[i], at[i], i))[:20]
    return ok


def checks(F, Q, C):
    return {'everybody with an account loses the connections': loses(F), 'the right people are told once': told(Q), 'the order, 24 cases': all(order(C, s) for s in range(3))}
