#!/usr/bin/env python3
"""BACKLOG-4294: changes this kit's sources to one of the two "no" answers to question 3 (README, "If the answer to question 3 is no").

  python3 -I variant.py copy     no values are kept at a removal; earlier values of that person still go 30 days after it
  python3 -I variant.py trace    as copy, and the removal deletes the earlier values of that person at once
  python3 -I variant.py <copy|trace> <root>    the same in another copy of the repository's supabase folder (a trial)

Only before migration 20270106100000 is applied anywhere. It edits migration.py, harness.py and gen.py, each place exactly once, and
stops when one does not match (the kit has moved on: do the step by hand). Then: gen.py, gen.py check, gen.py selftest.
"""
import os
import re
import sys

if len(sys.argv) not in (2, 3) or sys.argv[1] not in ('copy', 'trace'):
    sys.exit(__doc__)
B = os.path.join(sys.argv[2], 'supabase', 'tests', 'backlog-4294', '') if len(sys.argv) == 3 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '')
TRACE = sys.argv[1] == 'trace'


def ed(f,prs):
    s=open(B + f, encoding='utf-8').read()
    for a,b in prs:
        assert s.count(a)==1,(f,s.count(a),a[:110]); s=s.replace(a,b)
    open(B + f, 'w', encoding='utf-8').write(s)
def cut(f,a,b,new=''):
    s=open(B + f, encoding='utf-8').read(); assert s.count(a)==1,(f,s.count(a),a); i=s.index(a); j=s.index(b,i+1); open(B + f, 'w', encoding='utf-8').write(s[:i]+new+s[j:])
def drop_check(f,name):
    """one P('name', ...) entry of CHECK_BODY, up to the next '\\n    + '"""
    s=open(B + f, encoding='utf-8').read(); i=s.index(f"\n    + P('{name}',"); j=s.index("\n    + ",i+5); open(B + f, 'w', encoding='utf-8').write(s[:i]+s[j:])
def drop_mut(name):
    s=open(B + 'harness.py', encoding='utf-8').read()
    i=s.index(f"        '{name}': ("); m=re.compile(r"\n        (?:'M_|#)|\n    \}").search(s,i); s=s[:i].rstrip(' ')+s[m.start()+1:]
    s=re.sub(r",\s*'"+name+"'|'"+name+r"',\s*",'',s,count=1); assert name not in s,name; open(B + 'harness.py', 'w', encoding='utf-8').write(s)
# 0 the header
ed('migration.py', [("kind 'party' copies the person to history before the row is cleared (one marked block).",
                     "kind 'party' records in the history that the person was removed, without any value"
                     + (", and deletes\n--     the earlier values of that person, whatever the switch says (one marked block)." if TRACE else " (one marked block).")),
                    ("the person as they were, copied before the row is cleared; purged after 30 days)", "the removal, without any value)")])
# 1 no values in the row of a removal
ed('migration.py',[("v_rev, CASE WHEN p_outcome = 'removed' THEN v_all END, NULL,","v_rev, NULL, NULL,"),
  ('''       "    v_all := v_all || jsonb_build_object(r.part, o);\\n"\n''',''),('''       "  v_all  jsonb := '{}'::jsonb;\\n"\n''','')])
# 2 the mask and the erase of copies have nothing to act on
cut('migration.py','ADD_SAME = ','ADD_HIDE = ',"ADD_ELSEWHERE = ''\n")
ed('migration.py',[("ERASE_COPIES = _erase(\"x.part = 'removed'\", CONTACT_ROWS)\n",""),
  ('''               f"        UPDATE public.cloud_deal_history h SET old_value = h.old_value - {IDENTITY_SQL}\\n"\n''',''),
  ('''               f"         WHERE h.id IN {ERASE_COPIES};   /*ERASE:copy*/\\n"\n''','')])
# 3 checks and mutations
for c in ('C_withheld_then_removed','C_withheld_gone','C_withheld_third_deal','C_withheld_lifted','C_null_contact'): drop_check('harness.py',c)
for m in ('M_copy_after_clear','M_withheld_copy_kept','M_withheld_copy_this_deal','M_withheld_elsewhere_ignored','M_withheld_live_only','M_withheld_never_lifts','M_lifted_by_removal','M_null_contact_masked','M_null_contact_erased','M_restore_from_copy'): drop_mut(m)
cut('harness.py',"AND w #> '{0,old}' = \"\n        + js({p: part_value('party', p, F1)",", DET)","AND w #> '{0,old}' = 'null'::jsonb\"")
if not TRACE: ed('harness.py',[("(Y(M.PARTY_ERASE, ''), ['C_withheld_on', 'C_withheld_off'])","(Y(M.PARTY_ERASE, ''), ['C_withheld_on', 'C_withheld_off', 'C_restore_withheld'])")])
# 4 static rules, 5 model
ed('gen.py',[("mig.count(M.IDENTITY_SQL) != 3","mig.count(M.IDENTITY_SQL) != 2"),("M.PARTY_ERASE.count('ORDER BY x.id FOR UPDATE)') != 2","M.PARTY_ERASE.count('ORDER BY x.id FOR UPDATE)') != 1"),
  ("snap if outcome == 'removed' else None, None, outcome)","None, None, outcome)"),("w[0]['old'] == {p: val('party', p, H.F1) for p in M.PARTS['party']}","w[0]['old'] is None"),
  ("M.ADD_LIVE not in a","False")])
cut('gen.py',"    c = contact('BS BW AR')\n","    c = contact('AR AW')\n")
if TRACE:
    ed('migration.py',[('''                 "      DECLARE v_person jsonb; v_meta jsonb;\\n"''','''                 "      DELETE FROM public.cloud_deal_history h WHERE h.owner_user_id = v_uid AND h.entity = 'party' AND h.entity_id = v_row_id;   /*REMOVED:trace*/\\n"
                 "      DECLARE v_person jsonb; v_meta jsonb;\\n"''')])
    drop_check('harness.py','C_restore_withheld')
    ed('harness.py',[('''    + "  a := pg_temp.rmp('AG', 'pt-4294-2');\\n"
    + "  a := pg_temp.ppl('AG', 'people_identity', 'pt-4294-2');\\n"\n''',''),
      ("pg_temp.contact('AG', 'BC', 'BS AR BW')","pg_temp.contact('AG', 'BC', 'BS BW')"),('''[\\"applied\\", \\"removed\\", \\"applied\\"]'::jsonb", "b")\n    + P('C_withheld_other_owner\'''','''[\\"applied\\", \\"applied\\"]'::jsonb", "b")\n    + P('C_withheld_other_owner\''''),
      ('''    + P('C_removed_row_cleared\'''','''    + P('C_removed_no_trace', "pg_temp.metas('AG') #> '{people,pt-4294-1}' ? 'phones' AND (SELECT count(*) FROM jsonb_array_elements(pg_temp.hist('AG')) e WHERE e ->> 'who' = 'pt-4294-1') = 1", "pg_temp.hist('AG')")
    + P('C_removed_row_cleared\''''),
      ("        'M_removed_not_cleared':","        'M_trace_kept': (T(\"      DELETE FROM public.cloud_deal_history h WHERE h.owner_user_id = v_uid AND h.entity = 'party' AND h.entity_id = v_row_id;   /*REMOVED:trace*/\\n\", ''), ['C_removed_no_trace']),\n        'M_removed_not_cleared':"),
      ("(['M_copy_after_clear', " if False else "(['M_no_copy', ","(['M_no_copy', 'M_trace_kept', ")])
    ed('gen.py',[("        if row['removed_at'] is not None:\n            if self.copy_repeat:","        if row['removed_at'] is None and self.trace:\n            self.hist = [x for x in self.hist if (x['owner'], x['who']) != (u, lid)]\n        if row['removed_at'] is not None:\n            if self.copy_repeat:"),
      ("        self.any_owner,","        self.trace = '/*REMOVED:trace*/' in t\n        self.any_owner,"),
      ("    r = m.people[('AG', 'pt-4294-1')]\n","    res['C_removed_no_trace'] = sum(1 for h in m.hist if h['who'] == 'pt-4294-1') == 1\n    r = m.people[('AG', 'pt-4294-1')]\n"),
      ("    m.rmp('AG', 'pt-4294-2')\n    m.ppl('AG', 'people_identity', 'pt-4294-2')\n",""),("contact('BS AR BW')","contact('BS BW')"),("== ['applied', 'removed', 'applied']","== ['applied', 'applied']")])
    cut('gen.py',"    c = contact('AR AW')\n","    res['C_never_added']")
if TRACE:
    drop_check('harness.py','C_removed_copy')
    ed('harness.py',[("(T(M.REMOVED_BLOCK, ''), ['C_removed_copy'])","(T(M.REMOVED_BLOCK, ''), ['C_removed_no_trace'])"),
      ("WHERE e ->> 'who' = 'pt-4294-1') = 1\"","WHERE e ->> 'who' = 'pt-4294-1' AND e -> 'old' = 'null'::jsonb) = 1 AND (SELECT count(*) FROM jsonb_array_elements(pg_temp.hist('AG')) e WHERE e ->> 'who' = 'pt-4294-1') = 1\"")])
    s=open(B + 'gen.py', encoding='utf-8').read(); i=s.index("    res['C_removed_copy']"); s=s[:i]+s[s.index('\n',i)+1:]
    s=s.replace("'C_removed_copy': 'FAIL: x'","'C_removed_no_trace': 'FAIL: x'"); open(B + 'gen.py', 'w', encoding='utf-8').write(s)
