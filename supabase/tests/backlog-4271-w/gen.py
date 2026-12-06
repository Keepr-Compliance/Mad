"""BACKLOG-4273 (K5): the database-side controls of the four todo write tools (update_todo, add_todo, remove_todo,
restore_todo). No migration belongs to this folder: every stage runs on 20261119100000, 20261203100000 (M1) and
20261203110000 (M2) committed. The stage machinery is ../backlog-4271-common/stagekit.py (shared with the other step-1
folders); this file holds the folder's configuration, its offline checks and its entry points. Writes:

  harness-wr-<stage>.sql   one call per stage (fixtures, structure, controls-1..4, mutants-1..4)
  catalog-facts.json       the planned ids, the stage of each, the estimates, md5s of every generated file
  README.md                the stage table (class, budget, locks), the derived C2 list and the call classes

  python3 gen.py              write the files
  python3 gen.py check        regenerate in memory; exit 1 if a written file differs, a stage rule, the partition or a
                              static check of this folder is red, or a call class differs from the README's
  python3 gen.py check --pr   also red while a hosted-bound stage has no dry-run measurement or a mutant is UNEXECUTED
  python3 gen.py selftest     this folder's cases (each through applied(): a case whose input equals the unmutated one
                              is a hard failure), then the kit's selftest on this folder
  python3 gen.py selftest --control-green-ok   the selftest's own control: it must exit 1
  python3 gen.py report <out> <mode>          one call's output: last line OK / CUT / NOT OK (exit 0 / 2 / 1)
  python3 gen.py verdict <out>...             several outputs: every stage of each family given is present once
"""
import hashlib
import importlib.util as _ilu
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4271-w'
VERSION = '20261203110000'
# The kit's version for this folder: a version with no migration file, just after M2. The folder has no migration of its
# own; the kit derives the trapping list and the body pins up to this version (so M2 included) and would otherwise take
# M2's file for this folder's own migration (its K-G selftest builds a synthetic one under the folder's version).
KIT_VERSION = '20261203110001'
MIG_DIR = os.path.join(REPO, 'supabase', 'migrations')
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()


def _load(name, path):
    spec = _ilu.spec_from_file_location(name, path)
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _load('model4271w', os.path.join(HERE, 'model.py'))
K = _load('stagekit4271w', os.path.join(HERE, '..', 'backlog-4271-common', 'stagekit.py'))
FX = _load('fixture4271w', os.path.join(HERE, 'fixture.py'))
MU = _load('mutants4271w', os.path.join(HERE, 'mutants.py'))
call_shape = K.call_shape
FILE_PREFIX = 'harness-wr-'
UNIT_BODY = open(os.path.join(HERE, 'lib', 'unit-placeholder.sql'), encoding='utf-8').read()


class NotApplied(Exception):
    pass


def applied(name, before, after):
    """THE selftest helper (m2's rule): every case builds its input through it; an input equal to the unmutated one is a
    hard failure (counted neither red nor green); otherwise it prints MUTATION APPLIED"""
    if before == after:
        raise NotApplied(name)
    print(f'MUTATION APPLIED {name}')
    return after


# ---------------------------------------------------------------------------------------------------- bodies
PINS = {re.match(r'public\.(\w+)\(', s).group(1): m for s, m in M.FIXTURE_PRODUCERS.items()}
FIXTURE_BODIES, FX_UNITS, CONTROLS = FX.build(M)
MU._CONTROL_OF = {k: v[0] for k, v in M.MUTANT_RESULTS.items()}
MUT_UNITS, MUT_BODIES, DECLARED, ANCHORS, COMMITTED = MU.build(FX, CONTROLS, MIG_DIR, PINS)
# The stages whose fixture and unit bodies are written (the build order of plan R2.8; a stage not listed keeps the
# kit's placeholders, and its report reads NOT OK)
BUILT = ['fixtures', 'structure', 'controls-1', 'controls-2', 'controls-3', 'controls-4', 'controls-5', 'controls-6', 'mutants-1', 'mutants-2', 'mutants-3', 'mutants-4', 'mutants-5']
_ALL_UNITS = {**FX_UNITS, **MUT_UNITS}
# the fixture is written with the fixtures stage (every stage builds the same fixture; structure a minimal one)
M.FIXTURE_BODY = FIXTURE_BODIES if 'fixtures' in BUILT else {}
UNIT_BODIES = {None: UNIT_BODY, **{u: b for u, b in _ALL_UNITS.items()
                                   if any(u in M.STAGE_UNITS[s] or (u == M.NEG and K.is_mutants(s)) for s in BUILT)}}

WHAT = {
    'fixtures': 'the fixture alone (users A, F, G; deals and todos through their producers; connections KX revoked, KR read, KT, KF, KG through the real path).',
    'structure': 'the reader role layer (OW4) and the trigger pin of the traced write set (reads the catalogue only).',
    'controls-1': 'who may write: C-W3, C-W8, the C-W3x boundaries (revoked, wrong secret, resource, expired and refresh tokens, foreign item and token, an org member), OW5.',
    'controls-2': 'what one write writes: C-W4 (history, label, two apps, the pull), C-W4b (table counters against the traced write set), C-WA.',
    'controls-3': 'replay (C-WR), removed and purged deals (C-WD), the inactive computer (C-W5d-x), turn-off (C-W5e-r), not_entitled.',
    'controls-4': 'bounds (C-W7: titles, notes, day cap) and the AI-only refusals (C-WL locked, C-WU unconfirmed, C-WN shortened note).',
    'controls-5': 'the claim side of C-W4b: the global notice claim after an applied write (DRY-RUN ONLY, review M6.4).',
    'controls-6': ('the busy bounds (C-WB1..3), the lock order (C-W5a-o, C-W5e-o) and the purged item (DRY-RUN ONLY: observer triggers, '
                   'substitute lock errors, and the daily purge, which acts on EVERY user\'s eligible rows inside the rolled-back call).'),
}
README_PARTS = {
    'title': 'BACKLOG-4273 (K5): database-side controls of the four todo write tools',
    'header_id': 'BACKLOG-4273 K5 write controls',
    'not_yet': ('No migration belongs to this folder (the kit runs it at the pseudo-version 20261203110001, just after M2): every stage requires 20261119100000, 20261203100000 and 20261203110000 in the\n'
                'ledger (else not_applicable) and the pinned bodies of the write path (`model.FIXTURE_PRODUCERS`; else the fixture\n'
                'fails before any unit). Built offline only (RUN A, RUN B): no stage has been sent anywhere, no mutant has run\n'
                '(`model.MUTANT_RESULTS`: all UNEXECUTED), and `gen.py check --pr` is red until the dry-run window records them.\n'
                'RUN B added the busy-bound controls C-WB1..3, the lock-order observers C-W5a-o and C-W5e-o and the purged-item unit\n'
                '(controls-6, DRY-RUN ONLY) with their mutants (mutants-5), the offline alias check AL1, and the two-session pair WB-P\n'
                'with its two twins (`two-session/`, DRY-RUN ONLY, outside CI\'s database calls: its own README). The coordinator\n'
                'condition W5 ("an AI write waits at most 2 s, then answers busy and writes nothing") counts as met only when C-WB1,\n'
                'C-WB2, C-WB3, WB-P and both twins are recorded.\n\n'
                'Every control has a mutant that names it (`model.MUTANT_RESULTS`; some repeat an existing install against another\n'
                'control: `mutants.SAME_INSTALL`) or is one of at most five recorded pins of current behaviour with no mutant\n'
                '(`model.PINNED_NO_MUTANT`, each with its reason); `gen.py check` (MUT2) is red otherwise.\n\n'
                '`ledger_version` reads 0 in every stage answer of this folder, and that is not "M2 not applied": the kit counts\n'
                'the ledger rows of its own version, and this folder runs at the pseudo-version 20261203110001, which has no\n'
                'migration file and so no ledger row. Nothing reads the field; the guard checks the three real ledger rows.\n\n'
                'The write path has no impersonation check by design: the guard is at consent (`mcp_authorize_view` and\n'
                '`mcp_authorize_approve` refuse `impersonating`, 20261118130000:765, :821). Whether an impersonated session presents\n'
                'the target\'s uid is NOT ESTABLISHED.'),
    'jest': 'electron/services/cloudSync/__tests__/cloudSyncTodoPull-4263.test.ts',
    'fixture_users': ('Fixture users and connections (invented, created and deleted inside each rolled-back call): A (owner), F (another\n'
                      'organisation), G (A\'s organisation, not the owner of A\'s rows); KX (revoked), KR (`mcp:read`: requested\n'
                      '`mcp:todos` while the write switch was off), KT (`mcp:todos`, openai; its client registered the name "You"), KF, KG.\n'
                      'A user holds at most two live connections through the real path (two allow-listed redirect URIs; an exchange replaces\n'
                      'the user\'s other connection on the same URI): the second app KT2 is built inside the one unit that needs it.\n\n'
                      'Fixture producers (real, through the kit\'s helper library): assign_member_addon (service_role), set_my_cloud_autosave,\n'
                      'cloud_upsert_deal, cloud_delete_deal, cloud_todo_push (the desktop), cloud_claim_install, mcp_register_client,\n'
                      'mcp_authorize_begin, mcp_exchange_code (anon), mcp_authorize_view, mcp_authorize_approve, mcp_disconnect (the user).\n'
                      'Units also call cloud_purge_deal_now, cloud_todo_pull, _mcp_bump_n (the day counter), _cloud_todo_apply (OW5, as\n'
                      'postgres with the claims of F, then A) and _cloud_todo_deal_locked (the lock sweep). Written directly (no SQL\n'
                      'producer): the users, organizations, memberships and plans, the release and write switches, the MCP settings for the\n'
                      'call (`model.DIRECT_TABLES`).\n\n'
                      'SUBSTITUTE rows (no real producer can make them; each for the reviewer to rule):\n\n'
                      '| # | Row | Why | Where |\n|---|---|---|---|\n'
                      '| S-W3 | an access token whose expires_at is in the past | now() is fixed inside one call; no producer ages a token | CB_expired_token: UPDATE mcp_tokens.expires_at |\n'
                      '| S-W4 | transaction_submissions rows (submitted, under_review, needs_changes, resubmitted, approved, uploading) | the agent\'s RLS insert and the broker\'s updates are not a SQL producer a stage can call | CWL_lock_state_sweep: INSERT |\n'
                      '| S-W1 | removed_at of two removed items moved back (31 days; 29 days 23 hours) | now() is fixed inside one call; no producer ages a removal | CWP_purged_item_not_restorable: UPDATE, then the real daily purge |\n'
                      '| S-W2 | a trigger raising lock_not_available (55P03) at the item write or the day-counter upsert | one session cannot wait on its own lock; it stands in for a lock wait at a DML point only (LOCK:settings_first is WB-P\'s) | CWB2, CWB3: observer triggers |\n'
                      '| S-W5 | WB-P\'s OAuth client, connection and access token | session 2 must know the token digest; the real exchange makes a random token and a connect notice row | two-session/wbp-setup.sql: INSERT |\n'
                      '| S-W6 | G\'s settings row deleted and inserted again with the same values | the fixture\'s set_my_cloud_autosave keeps its own FOR UPDATE lock on the row\'s new version (PG source knowledge, UNTRACED), which would hide the call\'s lock; the unit asserts the row is unlocked before the call | CW5e_settings_locked_before_connection_row: DELETE, INSERT |\n\n'
                      'Mutant results (`model.MUTANT_RESULTS`): each names the unit it must turn red; every one is UNEXECUTED.'),
}


# ---------------------------------------------------------------------------------------------------- static checks
OW2_FILE = 'supabase/migrations/20261118130000_backlog_4263_mcp_todo_write_tools.sql'
OW2_FUNCS = ('mcp_write_access', 'mcp_update_todo', 'mcp_add_todo', 'mcp_remove_todo', 'mcp_restore_todo')
OW2_MARK = '-- Intentionally callable by anon'


def st_OW2(text=None):
    """OW2: each of the five anon-callable functions has the marker comment on the line directly above its CREATE"""
    text = open(os.path.join(REPO, OW2_FILE), encoding='utf-8').read() if text is None else text
    lines, p = text.split('\n'), []
    for fn in OW2_FUNCS:
        at = [i for i, ln in enumerate(lines) if ln.startswith(f'CREATE OR REPLACE FUNCTION public.{fn}(')]
        if len(at) != 1 or at[0] == 0 or not lines[at[0] - 1].startswith(OW2_MARK):
            p.append(f'OW2: {fn}: the line above its CREATE is not "{OW2_MARK} ..."')
    return p


def derive_triggers(tables, mig_dir=MIG_DIR, upto=VERSION):
    """{table: sorted trigger names}: every CREATE [OR REPLACE] [CONSTRAINT] TRIGGER and DROP TRIGGER on the table, in version order"""
    cre = re.compile(r'(?is)CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\s+"?(\w+)"?\s+.*?\bON\s+(?:"?public"?\.)?"?(\w+)"?')
    drp = re.compile(r'(?is)DROP\s+TRIGGER\s+(?:IF\s+EXISTS\s+)?"?(\w+)"?\s+ON\s+(?:"?public"?\.)?"?(\w+)"?')
    st = {t.split('.', 1)[1]: set() for t in tables}
    for f in sorted(x for x in os.listdir(mig_dir) if x.endswith('.sql') and x[:14] <= upto):
        s = re.sub(r'--[^\n]*', '', open(os.path.join(mig_dir, f), encoding='utf-8').read())
        ev = [(m.start(), 'c', m.group(1), m.group(2)) for m in cre.finditer(s)] + [(m.start(), 'd', m.group(1), m.group(2)) for m in drp.finditer(s)]
        for _p, k, n, t in sorted(ev):
            if t in st:
                (st[t].add if k == 'c' else st[t].discard)(n)
    return {f'public.{t}': sorted(v) for t, v in st.items()}


def st_PIN1(kit=None, triggers=None):
    """PIN1: the guard's pinned bodies equal the derivation (kit K-F), and the trigger pin equals the migration scan"""
    kit = KIT if kit is None else kit
    trg = M.WRITE_SET_TRIGGERS if triggers is None else triggers
    p = [f'PIN1: {x}' for x in kit.producer_pin_problems()]
    d = derive_triggers(list(trg))
    if {k: sorted(v) for k, v in trg.items()} != d:
        p.append(f'PIN1: WRITE_SET_TRIGGERS differs from the migration scan: {d}')
    return p


def st_MUT1(results=None, anchors=None):
    """MUT1: every mutant and equivalence unit has exactly one MUTANT_RESULTS entry naming a control unit of a controls or
    structure stage; every function mutant's anchors were applied exactly once (MU.build raises otherwise)"""
    res = M.MUTANT_RESULTS if results is None else results
    anc = ANCHORS if anchors is None else anchors
    muts = {u for u, v in M.PLANNED.items() if v[0] in ('mutant', 'equivalent')}
    ctl = {u for s in M.STAGES if not K.is_mutants(s) for u in M.STAGE_UNITS[s]}
    p = [f'MUT1: {u} has no MUTANT_RESULTS entry' for u in sorted(muts - set(res))]
    p += [f'MUT1: MUTANT_RESULTS names {u}, which is not a planned mutant' for u in sorted(set(res) - muts)]
    p += [f'MUT1: {u} names control {v[0]}, which is not a control of this folder' for u, v in sorted(res.items()) if v[0] not in ctl]
    p += [f'MUT1: {u} has no applied anchor' for u in sorted(muts) if not anc.get(u)]
    return p


def st_MUT2(units=None, pins=None):
    """MUT2 (build review B1): every control unit (kind 'control', hosted-bound or DRY-RUN ONLY) is named by a BUILT mutant
    unit placed in a mutants stage (derived from the unit text: its comment names the control and the body holds the
    control's own condition), or is recorded in PINNED_NO_MUTANT with a reason; at most five pins; a pin for a control that
    a mutant names is stale"""
    units = MUT_UNITS if units is None else units
    pins = M.PINNED_NO_MUTANT if pins is None else pins
    placed = {u for s in M.STAGES if K.is_mutants(s) for u in M.STAGE_UNITS[s] if M.PLANNED.get(u, ('',))[0] == 'mutant'}
    named = {}
    for u, body in units.items():
        m = re.search(r'; its control (\w+)\n', body)
        if u in placed and m and m.group(1) in CONTROLS and CONTROLS[m.group(1)][1] in body:
            named.setdefault(m.group(1), []).append(u)
    p = []
    for c in sorted(u for u, v in M.PLANNED.items() if v[0] == 'control'):
        where = 'DRY-RUN ONLY' if any(c in M.STAGE_UNITS[s] for s in M.DRY_RUN_ONLY_BY_RULING) else 'hosted-bound'
        if c not in named and not str(pins.get(c, '')).strip():
            p.append(f'MUT2: {c} ({where}) has no built mutant unit naming it and no recorded pin (PINNED_NO_MUTANT)')
        if c in named and c in pins:
            p.append(f'MUT2: {c} is pinned with no mutant, but {", ".join(sorted(named[c]))} names it: a stale pin')
    p += [f'MUT2: PINNED_NO_MUTANT names {c}, which is not a control of this folder' for c in sorted(pins) if M.PLANNED.get(c, ('',))[0] != 'control']
    if len(pins) > 5:
        p.append(f'MUT2: {len(pins)} pins without a mutant (at most 5, build review B1)')
    return p


STATIC_CHECKS = {'OW2_anon_markers_above_the_five_functions': 'OW2', 'PIN1_guard_pins_equal_derivation': 'PIN1',
                 'MUT1_every_mutant_applies_once': 'MUT1', 'AL1_no_table_alias_is_a_variable': 'AL1',
                 'MUT2_every_control_has_a_mutant_or_pin': 'MUT2'}


# AL1 (RUN A issue 4): a table alias with the name of a PL/pgSQL variable in scope is an ambiguity PL/pgSQL reports only
# when the statement first runs (variable_conflict = error), so no other offline check sees it. Per DO block of a
# generated file: dollar-quoted texts other than the block's own (EXECUTEd DDL, function bodies: a scope of their own),
# string literals and comments are blanked; the block is cut at its unit markers (/*UNIT:...*/, /*FIXTURE:body*/); a
# segment's variables are the block's header DECLAREs plus the segment's own; every FROM / JOIN / UPDATE / INTO item's
# alias (relation, function call or subquery) that equals one of them is a problem. Deliberately wider than the error
# (a qualified alias.col on a scalar variable does not raise): a rename is cheap, a run-time error costs a send.
AL_KEYWORDS = {'where', 'on', 'using', 'join', 'inner', 'left', 'right', 'full', 'cross', 'natural', 'order', 'group',
               'having', 'limit', 'offset', 'union', 'except', 'intersect', 'window', 'for', 'set', 'values', 'returning',
               'select', 'from', 'into', 'as', 'lateral', 'only', 'and', 'or', 'not', 'then', 'when', 'else', 'end', 'loop',
               'is', 'in', 'with', 'default', 'do', 'conflict', 'tablesample', 'fetch', 'strict', 'begin', 'if', 'case',
               'perform', 'execute', 'raise', 'return', 'exception', 'nothing', 'update', 'delete', 'insert', 'like', 'ilike',
               'between', 'outer', 'all', 'distinct', 'asc', 'desc', 'nulls', 'first', 'last', 'by', 'skip', 'locked',
               'nowait', 'share', 'key', 'no'}
_AL_TOK = re.compile(r'"(?:[^"]|"")*"|[A-Za-z_][A-Za-z0-9_$]*|\d+|::|:=|[(),.;\[\]]|\S')


def _al_blank(t):
    return re.sub(r'[^\n]', ' ', t)


def al_strip(body):
    """body of one DO block (inside its own delimiters): nested dollar quotes, string literals and comments blanked"""
    out, i, n = [], 0, len(body)
    while i < n:
        m = re.compile(r"\$([A-Za-z_][A-Za-z_0-9]*)?\$|'|--|/\*").search(body, i)
        if not m:
            out.append(body[i:])
            break
        out.append(body[i:m.start()])
        tok = m.group(0)
        if tok.startswith('$'):
            end = body.find(tok, m.end())
            end = n if end < 0 else end + len(tok)
        elif tok == "'":
            j = m.end()
            while True:
                j = body.find("'", j)
                if j < 0:
                    j = n
                    break
                if body[j + 1:j + 2] == "'":
                    j += 2
                    continue
                j += 1
                break
            end = j
        elif tok == '--':
            end = body.find('\n', m.end())
            end = n if end < 0 else end
        else:
            if body.startswith('/*UNIT:', m.start()) or body.startswith('/*FIXTURE:body*/', m.start()):
                end = body.find('*/', m.end()) + 2
                out.append(body[m.start():end])
                i = end
                continue
            end = body.find('*/', m.end())
            end = n if end < 0 else end + 2
        out.append(_al_blank(body[m.start():end]))
        i = end
    return ''.join(out)


def al_decls(seg):
    """the variable names declared in every DECLARE section of a (stripped) segment"""
    names = set()
    for m in re.finditer(r'(?is)\bDECLARE\b(.*?)\bBEGIN\b', seg):
        for part in m.group(1).split(';'):
            w = re.match(r'\s*([A-Za-z_][A-Za-z0-9_]*)\s+(?!:=)', part)
            if w and w.group(1).lower() not in AL_KEYWORDS:
                names.add(w.group(1).lower())
    return names


def al_aliases(seg):
    """[(alias, context)] of every FROM / JOIN / UPDATE / INTO item of a (stripped) segment"""
    toks = _AL_TOK.findall(seg)
    out, i = [], 0

    def skip_parens(j):
        d = 0
        while j < len(toks):
            d += toks[j] == '('
            d -= toks[j] == ')'
            j += 1
            if d == 0:
                return j
        return j
    while i < len(toks):
        k = toks[i].lower()
        if k in ('from', 'join', 'update', 'into'):
            j = i + 1
            while True:
                while j < len(toks) and toks[j].lower() in ('lateral', 'only'):
                    j += 1
                if j >= len(toks):
                    break
                start = j
                if toks[j] == '(':
                    j = skip_parens(j)
                elif re.match(r'[A-Za-z_"]', toks[j]) and toks[j].lower() not in AL_KEYWORDS:
                    j += 1
                    while j + 1 < len(toks) and toks[j] == '.':
                        j += 2
                    if j < len(toks) and toks[j] == '(':
                        j = skip_parens(j)
                else:
                    break
                if j < len(toks) and toks[j].lower() == 'as':
                    j += 1
                if j < len(toks) and re.match(r'[A-Za-z_]', toks[j]) and toks[j].lower() not in AL_KEYWORDS:
                    out.append((toks[j].lower(), ' '.join(toks[max(0, start - 1):j + 1])[:120]))
                    j += 1
                if k == 'from' and j < len(toks) and toks[j] == ',':
                    j += 1
                    continue
                break
            i = max(j, i + 1)
            continue
        i += 1
    return out


def alias_problems(h=None):
    """AL1 over every generated stage file (or the texts given)"""
    h = HARNESSES if h is None else h
    p = []
    for f, text in sorted(h.items()):
        for m in re.finditer(r'(?s)\bDO\s+(\$[A-Za-z_0-9]*\$)(.*?)\1', text):
            body = al_strip(m.group(2))
            cuts = [x.start() for x in re.finditer(r'/\*(?:UNIT:[^*]*|FIXTURE:body)\*/', body)]
            head = body[:cuts[0]] if cuts else body
            outer = al_decls(head)
            segs = [(head, 'header', False)]
            for a, b in zip(cuts, cuts[1:] + [len(body)]):
                name = re.match(r'/\*(UNIT:[^*]*|FIXTURE:body)\*/', body[a:]).group(1)
                undo = re.search(r'RAISE\s+EXCEPTION\s*;\s*EXCEPTION\s+WHEN\s+OTHERS\s+THEN', body[a:b])
                own = body[a:a + undo.start()] if undo and name.startswith('UNIT:') else body[a:b]
                segs.append((own, name, True))
                if len(own) < b - a:
                    segs.append((body[a + len(own):b], 'after ' + name, False))
            for seg, name, scoped in segs:
                scope = outer | (al_decls(seg) if scoped else set())
                for al, ctx in al_aliases(seg):
                    if al in scope:
                        p.append(f'AL1: {f} {m.group(1)} {name}: table alias "{al}" is also a variable in scope ({ctx})')
    return p


def mutant_pr_lines(results=None):
    res = M.MUTANT_RESULTS if results is None else results
    return [f'mutant {u} is {v[2]} (must turn {v[0]} red: {v[1]}); run it on the dry-run database (review M10)'
            for u, v in sorted(res.items()) if str(v[2]).startswith('UNEXECUTED')]


# ---------------------------------------------------------------------------------------------------- the kit
ARGS = dict(here=HERE, rel=REL, version=KIT_VERSION, label='harness-wr', tag='4273w', result_marker='M4273W_RESULT',
            file_prefix=FILE_PREFIX, model=M, unit_body=UNIT_BODIES, what=WHAT, readme_parts=README_PARTS,
            static_checks=STATIC_CHECKS, migration_exists=True, dbwide_bodies={'ai_app_notice_claim': K.last_bodies(MIG_DIR, VERSION)['ai_app_notice_claim'][1]}, extra_classes={},
            generated_bodies=list(MUT_BODIES) + list(FX.OBS_BODIES), declared_mutants=tuple(DECLARED))
KIT = K.Kit(**ARGS)
HARNESSES, OUTS = KIT.HARNESSES, KIT.outs()
CLASSES = {f'{FILE_PREFIX}{s}.sql': 'rolled_back' for s in M.STAGES}


def static_problems():
    return st_OW2() + st_PIN1() + st_MUT1() + st_MUT2() + alias_problems()


def comment_line_problems(h=None):
    """CM2: every comment fixture.sql_comment made is one whole line of a generated stage file"""
    h = HARNESSES if h is None else h
    lines = {ln for t in h.values() for ln in t.split('\n')}
    used = [v for v in UNIT_BODIES.values()] + [v for v in M.FIXTURE_BODY.values()]   # comments of the bodies written (BUILT)
    return [f'CM2: a built comment is not one whole line: {c.strip()[:100]}' for c in FX.COMMENTS
            if c not in lines and any(c + '\n' in b for b in used)]


def measured_text_problems(measured=None, sent=None, h=None):
    """every measured or sent stage's text still equals the md5 it was sent with (the standing rule: a generator change
    leaves every measured stage byte-identical); empty today (RUN A sends nothing)"""
    h = HARNESSES if h is None else h
    p = []
    for s, e in dict(M.MEASURED_MS if measured is None else measured).items():
        # a hosted-kind send substitutes the hosted marker, so e[2] (sent) differs from the repo text by design: compare the
        # repo md5 the calls.log line names (as m2 does; found when the first real lines were recorded)
        f = f'{FILE_PREFIX}{s}.sql'
        m = re.search(r'\trepo ([0-9a-f]{32})\t', e[1])
        if f in h and (not m or md5(h[f]) != m.group(1)) and s not in M.RESEND:
            p.append(f'measured text: {f} is {md5(h[f])}, sent at repo {m.group(1) if m else None}')
    for s, line in dict(M.SENT_DRYRUN if sent is None else sent).items():
        f = f'{FILE_PREFIX}{s}.sql'
        m = re.search(r'repo ([0-9a-f]{32})', line)
        if f in h and (not m or md5(h[f]) != m.group(1)) and s not in M.RESEND:
            p.append(f'sent text: {f} differs from its last dry-run send')
    return p


def pr_problems():
    """`check --pr` only: no measurement yet for a hosted-bound stage with real units (R2.D7; the kit's answer rule), every
    mutant still UNEXECUTED, a scaffold, a stale stage"""
    return (KIT.answer_problems() + mutant_pr_lines() + KIT.pr_problems()
            + [f'stale stage text: {s} (RESEND)' for s in M.RESEND])


# ---------------------------------------------------------------------------------------------------- selftest
def folder_selftest(green_ok=False):
    fails = 0

    def red(name, pr, want):
        hit = [x for x in pr if want in x]
        print(('ok   red: ' if hit else 'FAIL not red by its rule: ') + name + (f' -> {hit[0]}' if hit else f' ({len(pr)} other problems)'))
        return 0 if hit else 1
    # OW2: a marker deleted
    src = open(os.path.join(REPO, OW2_FILE), encoding='utf-8').read()
    mk = '-- Intentionally callable by anon: MCP tool call add_todo'
    fails += red('OW2: the add_todo marker deleted', st_OW2(applied('OW2 marker deleted', src, src.replace(mk, '-- add_todo', 1))), 'OW2: mcp_add_todo')
    # PIN1: a trigger added to the pin, and one pinned body changed
    trg = dict(M.WRITE_SET_TRIGGERS)
    trg2 = applied('PIN1 an extra trigger in the pin', trg, {**trg, 'public.cloud_todo_history': ['zz_extra']})
    fails += red('PIN1: an extra trigger in the pin', st_PIN1(triggers=trg2), 'WRITE_SET_TRIGGERS differs')
    fp = dict(M.FIXTURE_PRODUCERS)
    k0 = 'public._mcp_todo_call(text,bytea,text,text,jsonb)'
    fp2 = applied('PIN1 the _mcp_todo_call pin changed', fp, {**fp, k0: '4523f7f6' + fp[k0][8:]})
    kit2 = K.Kit(**{**ARGS, 'model': K._with(M, FIXTURE_PRODUCERS=fp2)})
    fails += red('PIN1: the _mcp_todo_call pin changed', st_PIN1(kit=kit2), 'pinned at 4523f7f6')
    # MUT1: an entry removed; an entry naming a unit that is not a control
    r0 = dict(M.MUTANT_RESULTS)
    r1 = applied('MUT1 an entry removed', r0, {k: v for k, v in r0.items() if k != 'ATm_partial_kept'})
    fails += red('MUT1: an entry removed', st_MUT1(results=r1), 'ATm_partial_kept has no MUTANT_RESULTS entry')
    r2 = applied('MUT1 a control renamed', r0, {**r0, 'ATm_partial_kept': ('CWA_no_such_unit',) + r0['ATm_partial_kept'][1:]})
    fails += red('MUT1: a control that does not exist', st_MUT1(results=r2), 'CWA_no_such_unit')
    # MUT1: an anchor that no longer matches makes the build raise
    old = MU.FN_MUTANTS
    try:
        bad = applied('MUT1 an anchor edited', old, [(u, [(fn, [(e[0] + ' /*x*/', e[1]) if e[0] != 'LINE' else e for e in edits]) for fn, edits in fe])
                                                     if u == 'OWm_secret_ignored' else (u, fe) for u, fe in old])
        MU.FN_MUTANTS = bad
        try:
            MU.build(FX, CONTROLS, MIG_DIR, PINS)
            print('FAIL not red by its rule: MUT1: an anchor that matches nothing')
            fails += 1
        except ValueError as e:
            print(f'ok   red: MUT1: an anchor that matches nothing -> {e}')
    finally:
        MU.FN_MUTANTS = old
    # MUT2: the built state is green; a planted gap is red both ways (a pin removed; a built mutant unit dropped); a sixth
    # pin is red; a pin for a control a mutant names is red
    m2 = st_MUT2()
    print(('ok   ' if not m2 else 'FAIL ') + f'MUT2: the built units and pins leave no control unnamed ({len(m2)})')
    fails += bool(m2)
    pins0 = dict(M.PINNED_NO_MUTANT)
    pins1 = applied('MUT2 the CB_revoked pin removed', pins0, {k: v for k, v in pins0.items() if k != 'CB_revoked'})
    fails += red('MUT2: a control with no mutant and its pin removed', st_MUT2(pins=pins1), 'MUT2: CB_revoked (hosted-bound) has no built mutant unit')
    u1 = applied('MUT2 the built unit RPm_args_dropped dropped', MUT_UNITS, {k: v for k, v in MUT_UNITS.items() if k != 'RPm_args_dropped'})
    fails += red('MUT2: a hosted-bound control whose only mutant unit is not built', st_MUT2(units=u1), 'MUT2: CWR_changed_arguments_new_write (hosted-bound)')
    u2 = applied('MUT2 RPm_args_dropped built without its control\'s condition', MUT_UNITS,
                 {**MUT_UNITS, 'RPm_args_dropped': MUT_UNITS['RPm_args_dropped'].replace(CONTROLS['CWR_changed_arguments_new_write'][1], 'true')})
    fails += red('MUT2: a unit that names a control but does not run its condition', st_MUT2(units=u2), 'MUT2: CWR_changed_arguments_new_write')
    pins2 = applied('MUT2 a sixth pin', pins0, {**pins0, 'CW8_matrix': 'x'})
    p6 = st_MUT2(pins=pins2)
    fails += red('MUT2: six pins', p6, 'MUT2: 6 pins')
    fails += red('MUT2: a stale pin for a named control', p6, 'MUT2: CW8_matrix is pinned with no mutant')
    # OW4 (after the dry-run window: ERROR 21000 on the dry-run database): the condition reads pg_auth_members by EXISTS only,
    # and its property holds on the REAL rows of that database (lib/ow4-members-dryrun.out, copied from the lane's read
    # k5/nas/diag-ow4-members.out: two rows of postgres in mcp_reader, one per grantor). A Python mirror of the two terms
    # (no row inherits; one row has SET) on the real rows is true; on mutated copies it is false
    cond = CONTROLS['OW4_reader_role_layer'][1]
    ok = ('(SELECT NOT m.inherit_option' not in cond and 'AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m' in cond
          and 'AND EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m' in cond and 'm.set_option)' in cond)
    print(('ok   ' if ok else 'FAIL ') + 'OW4: no scalar subquery over pg_auth_members; the no-inherit and the SET terms are EXISTS')
    fails += not ok
    raw = open(os.path.join(HERE, 'lib', 'ow4-members-dryrun.out'), encoding='utf-8').read()

    def ow4_holds(text):
        rows = [r['line'] for r in json.loads(text[:text.index('\nkt-sql: HTTP')])]
        mem = [dict(kv.split('=') for kv in ln.split()[1:]) for ln in rows if ln.split()[0] == 'postgres']
        return len(mem) >= 1 and not any(m['inherit'] == 'true' for m in mem) and any(m['set'] == 'true' for m in mem)
    ok = ow4_holds(raw)
    print(('ok   ' if ok else 'FAIL ') + f'OW4: the property holds on the real dry-run rows ({raw.count("grantor=")} rows)')
    fails += not ok
    for nm, after in (('the postgres-grantor row inherits', raw.replace('inherit=false set=true', 'inherit=true set=true', 1)),
                      ('no row carries SET', raw.replace('set=true', 'set=false', 1))):
        bad = ow4_holds(applied(f'OW4 real rows: {nm}', raw, after))
        print(('ok   red: ' if not bad else 'FAIL not red: ') + f'OW4: {nm}')
        fails += bad
    # AL1: a planted clash (a unit's item alias renamed to the unit variable t) is red; the generated texts are green
    f1 = f'{FILE_PREFIX}controls-1.sql'
    base = HARNESSES[f1]
    a0 = alias_problems({f1: base})
    print(('ok   ' if not a0 else 'FAIL ') + f'AL1: the generated controls-1 text has no clash ({len(a0)})')
    fails += bool(a0)
    one = 'FROM public.cloud_deal_checklist_items ci WHERE ci.id = pg_temp.f(\'iM1\'))'
    planted = applied('AL1 a unit alias renamed to the variable t', base, base.replace(one, one.replace(' ci ', ' t ').replace('ci.id', 't.id'), 1))
    fails += red('AL1: a table alias equal to a unit variable', alias_problems({f1: planted}), 'table alias "t" is also a variable')
    # the same alias in the stage tail (outside every unit, where t is not declared) is not a clash: scope is per unit
    tail = '  r := r || jsonb_build_object(\'tail\', (SELECT count(*) FROM public.cloud_deals t));\n'
    anchor = '  -- CW8_switch_off_read_only\n'
    outside = applied('AL1 the alias t outside every unit', base, base.replace(anchor, tail + anchor, 1))
    a2 = alias_problems({f1: outside})
    print(('ok   ' if not a2 else 'FAIL ') + f'AL1: alias t between two units (t not in scope there) is not flagged ({len(a2)})')
    fails += bool(a2)
    # an alias equal to a variable of the stage block's header (outer scope: na) is red, inside or outside a unit
    hdr = applied('AL1 an alias equal to a header variable', base, base.replace(anchor, tail.replace(' t))', ' na))') + anchor, 1))
    fails += red('AL1: a table alias equal to a header variable', alias_problems({f1: hdr}), 'table alias "na"')
    # the --pr lines: one UNEXECUTED entry is a line; an executed one is not
    unex = sorted(k for k, v in r0.items() if str(v[2]).startswith('UNEXECUTED'))
    pick = unex[0] if unex else 'ATm_partial_kept'
    r3 = applied('--pr an executed result', r0, {**r0, pick: r0[pick][:2] + ('CAUGHT 2026-12-07T00:00:00Z x',)})
    n0, n3 = len(mutant_pr_lines(r0)), len(mutant_pr_lines(r3))
    ok = n0 == len(unex) and n3 == max(n0 - 1, 0)
    print(('ok   ' if ok else 'FAIL ') + f'--pr: {n0} UNEXECUTED lines; one executed result leaves {n3}')
    fails += not ok
    # the answer rule is in --pr: a hosted-bound stage with real units and no measurement
    ap = [x for x in KIT.answer_problems() if 'no measured dry-run time' in x]
    ok = len(ap) == len([s for s in M.STAGES if KIT.stage_class(s) != 'DRY-RUN ONLY' and s not in M.MEASURED_MS])
    print(('ok   ' if ok else 'FAIL ') + f'--pr: every unmeasured hosted-bound stage has the "no measured dry-run time" line ({len(ap)})')
    fails += not ok
    # measured text: a measured stage whose text changed is red
    f0 = f'{FILE_PREFIX}controls-1.sql'
    # the calls.log line shape of nasrun.py (real: k5/nas/calls.log, s6-controls-1): repo md5, then a different sent md5
    ln = f'2026-12-06T23:29:10Z\t1.2s\tMad/scratchpad/4271/k5/nas/files/{f0}\trepo {md5(HARNESSES[f0])}\tsent {"a" * 32}\tkt-sql: HTTP 400\ts6-controls-1'
    meas = applied('measured text: a measurement of controls-1 in the real line shape', {}, {'controls-1': (100, ln, 'a' * 32)})
    mt0 = measured_text_problems(measured=meas)
    print(('ok   ' if not mt0 else 'FAIL ') + f'measured text: an unchanged hosted-kind stage (sent != repo by the substitution) is green ({len(mt0)})')
    fails += bool(mt0)
    h = dict(HARNESSES)
    h[f0] = applied('measured text: controls-1 edited after its send', h[f0], h[f0].replace('-- CB_revoked\n', '-- CB_revoked \n', 1))
    fails += red('measured text: a stage changed after its send', measured_text_problems(measured=meas, h=h), 'measured text: ' + f0)
    # C2 on this folder: the declared calls of a unit removed from CALLS_TRAPPING is red
    pick = 'CW3_read_scope_all_tools_read_only'
    und = K.Kit(**{**ARGS, 'model': K._with(M, CALLS_TRAPPING=applied(f'{pick} removed from CALLS_TRAPPING', M.CALLS_TRAPPING,
                                                                       {k: v for k, v in M.CALLS_TRAPPING.items() if k != pick}))})
    fails += red(f'C2: {pick} undeclared', und.stage_problems(und.HARNESSES), f'unit {pick} calls')
    # a 'timeout' tool outcome reads NOT OK (the canned answer as the stage gives it otherwise reads OK)
    mode = next(m for m in KIT.MODES if pick in KIT.expected_units(m))
    for outcome, want in (('ok', 'OK'), ('timeout', 'NOT OK'), (None, 'NOT OK')):
        r = {'mode': mode, 'scaffold': False, 'rollback_part': 'ok', 'fixture': {'res': 'ok', 'ms': 3}}
        for u in KIT.expected_units(mode):
            r['unit:' + u] = {'res': 'PASS', 'ms': 5}
            if u in KIT.calls_trapping:
                r['unit:' + u]['wrapper_outcome'] = 'ok'
        r0j = json.dumps(r)
        if outcome is None:
            del r['unit:' + pick]['wrapper_outcome']
        else:
            r['unit:' + pick]['wrapper_outcome'] = outcome
        if outcome != 'ok':
            applied(f'{pick} tool outcome {outcome!r} in a canned {mode} answer', r0j, json.dumps(r))
        raw = json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {KIT.result_marker} ' + json.dumps(r) + '\nCONTEXT:  x'}) + '\nkt-sql: HTTP 400\n'
        _l, got = KIT.report(raw, mode)
        want = 'OK' if green_ok and outcome == 'timeout' else want
        print(('ok   ' if got == want else 'FAIL ') + f'report {mode}: {pick} tool outcome {outcome!r}: {got}, expected {want}')
        fails += got != want
    # a mutant unit answering MISSED or NOT_INSTALLED reads NOT OK; CAUGHT reads OK
    mm = next(m for m in KIT.MODES if 'ATm_partial_kept' in KIT.expected_units(m))
    for ans, want in (('CAUGHT', 'OK'), ('MISSED: x', 'NOT OK'), ('NOT_INSTALLED', 'NOT OK')):
        r = {'mode': mm, 'scaffold': False, 'rollback_part': 'ok', 'fixture': {'res': 'ok', 'ms': 3}}
        for u in KIT.expected_units(mm):
            r['unit:' + u] = {'res': 'NOT_APPLIED' if u == M.NEG else ('PASS as classified' if M.PLANNED[u][0] == 'equivalent' else 'CAUGHT'), 'ms': 5}
            if u in KIT.calls_trapping:
                r['unit:' + u]['wrapper_outcome'] = 'ok'
        r['unit:ATm_partial_kept']['res'] = ans
        raw = json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {KIT.result_marker} ' + json.dumps(r) + '\nCONTEXT:  x'}) + '\nkt-sql: HTTP 400\n'
        _l, got = KIT.report(raw, mm)
        print(('ok   ' if got == want else 'FAIL ') + f'report {mm}: ATm_partial_kept {ans!r}: {got}, expected {want}')
        fails += got != want
    return fails


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['check']:
        if a[1:] not in ([], ['--pr']):
            raise SystemExit(f'unknown arguments {a}')
        bad = []
        # the classes as a literal (call-shape-4263.test.ts reads them from this line); equal to CLASSES (one per stage)
        if not call_shape.gen_check(HERE, {'harness-wr-fixtures.sql': 'rolled_back', 'harness-wr-structure.sql': 'rolled_back', 'harness-wr-controls-1.sql': 'rolled_back', 'harness-wr-controls-2.sql': 'rolled_back', 'harness-wr-controls-3.sql': 'rolled_back', 'harness-wr-controls-4.sql': 'rolled_back', 'harness-wr-controls-5.sql': 'rolled_back', 'harness-wr-controls-6.sql': 'rolled_back', 'harness-wr-mutants-1.sql': 'rolled_back', 'harness-wr-mutants-2.sql': 'rolled_back', 'harness-wr-mutants-3.sql': 'rolled_back', 'harness-wr-mutants-4.sql': 'rolled_back', 'harness-wr-mutants-5.sql': 'rolled_back'}):
            bad.append('call shape (folder)')
        if {'harness-wr-fixtures.sql': 'rolled_back', 'harness-wr-structure.sql': 'rolled_back', 'harness-wr-controls-1.sql': 'rolled_back', 'harness-wr-controls-2.sql': 'rolled_back', 'harness-wr-controls-3.sql': 'rolled_back', 'harness-wr-controls-4.sql': 'rolled_back', 'harness-wr-controls-5.sql': 'rolled_back', 'harness-wr-controls-6.sql': 'rolled_back', 'harness-wr-mutants-1.sql': 'rolled_back', 'harness-wr-mutants-2.sql': 'rolled_back', 'harness-wr-mutants-3.sql': 'rolled_back', 'harness-wr-mutants-4.sql': 'rolled_back', 'harness-wr-mutants-5.sql': 'rolled_back'} != CLASSES:
            bad.append('the literal call classes differ from one rolled_back call per stage')
        if KIT.CALL_CLASSES != CLASSES:
            bad.append('CALL_CLASSES differ from the classes written in check')
        disk = {k: open(os.path.join(REPO, k), encoding='utf-8').read() for k in OUTS if os.path.exists(os.path.join(REPO, k))}
        on_disk = {k[len(REL) + 1:]: v for k, v in disk.items() if k[len(REL) + 1:] in HARNESSES}
        sp = (KIT.stage_problems(on_disk) + KIT.stage_problems(HARNESSES) + KIT.partition_problems() + KIT.partition_problems(h=on_disk)
              + KIT.static_problems() + KIT.dbwide_problems() + KIT.body_problems() + KIT.readme_problems() + KIT.folder_problems()
              + static_problems() + comment_line_problems() + measured_text_problems())
        for x in sp:
            print('STAGE ' + x)
        bad += ['stage rules'] if sp else []
        stale = [k for k in OUTS if disk.get(k) != OUTS[k]]
        extra = sorted(f for f in os.listdir(HERE) if f.endswith('.sql') and f not in HARNESSES)
        if extra:
            bad.append(f'.sql files not generated here: {extra}')
        print(f"stages {len(KIT.STAGES)} ({len(HARNESSES)} files); planned ids {len(M.PLANNED)} "
              f"({sum(1 for v in M.PLANNED.values() if v[0] in ('mutant', 'equivalent'))} mutants, {len(M.STAGE_UNITS['static'])} static); "
              f"estimates max {max(KIT.estimate_ms(s) for s in KIT.STAGES)} ms (budget {K.STAGE_BUDGET_MS})")
        for s in KIT.STAGES:
            tr = sorted({fn for u in KIT.units_of(s) for fn in KIT.calls_trapping.get(u, [])})
            print(f'  {s:11} class {KIT.stage_class(s):12} est {KIT.estimate_ms(s):5} ms  units {len(KIT.units_of(s)):2}'
                  + (f'  calls {", ".join(tr)}' if tr else ''))
        print(f"deployed functions that catch 57014 (derived): {len(K.TRAPPING)}")
        print(f'static ids with a check: {len(STATIC_CHECKS)}/{len(M.STAGE_UNITS["static"])}; mutant anchors applied: '
              f'{sum(len(v) for v in ANCHORS.values())} in {len(ANCHORS)} mutants')
        print('differs: ' + ', '.join(stale) if stale else 'all generated files match')
        pr = pr_problems()
        for x in pr:
            print(('PR ' if a[1:] == ['--pr'] else 'WARNING (fails `gen.py check --pr`): ') + x)
        if a[1:] == ['--pr'] and pr:
            bad.append(f'not ready for the PR ({len(pr)} lines)')
        if bad:
            print('NOT OK: ' + '; '.join(bad))
        sys.exit(1 if stale or bad else 0)
    if a[:1] == ['selftest']:
        green_ok = a[1:2] == ['--control-green-ok']
        if a[1:] not in ([], ['--control-green-ok']):
            raise SystemExit(f'unknown arguments {a}')
        try:
            ff = folder_selftest(green_ok)
        except NotApplied as e:
            print(f'FAIL MUTATION NOT APPLIED {e}')
            ff = 1
        kf = KIT.selftest(green_ok=green_ok)
        print(f'folder cases: {"OK" if not ff else f"{ff} FAILED"}')
        sys.exit(1 if ff or kf else 0)
    if a[:1] == ['report']:
        lines, v = KIT.report(open(a[1], encoding='utf-8').read(), a[2] if len(a) > 2 else '')
        print('\n'.join(lines))
        sys.exit({'OK': 0, 'CUT': 2}.get(v, 1))
    if a[:1] == ['verdict']:
        lines, v = KIT.verdict([open(f, encoding='utf-8').read() for f in a[1:]])
        print('\n'.join(lines))
        sys.exit({'OK': 0, 'CUT': 2}.get(v, 1))
    if a:
        raise SystemExit(f'unknown arguments {a}')
    _sp = KIT.stage_problems(HARNESSES) + KIT.partition_problems()
    if _sp:
        raise SystemExit('STAGE CHECKS RED:\n' + '\n'.join(_sp))
    for k, v in OUTS.items():
        with open(os.path.join(REPO, k), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(v)
    print(f'wrote {len(OUTS)} files')
