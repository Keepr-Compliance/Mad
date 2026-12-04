# Step-1 message harnesses: shared stage machinery

`stagekit.py` is imported by file location by each step-1 harness folder's `gen.py` (`backlog-4271-m1`, and later the
m2 and w folders), so their stage files, rules, reporter and selftest cannot drift. A folder keeps its own `model.py`
(planned ids, stages, locks, declarations), its unit bodies and its texts.

- `python3 stagekit.py selftest`: the kit's selftest on a small built-in model (no file is written): every stage-text
  and stage-data mutation must turn its named rule red; then the reporter and the verdict on canned outputs.
- `python3 stagekit.py selftest --control-green-ok`: its control; it must exit 1.

This folder holds no `.sql` file and nothing is sent to a database from it.

K-G (m1-sr-review.md "K1 delta at dc8bc71f9", ruling 1 and the follow-up A.2):

- The unit copy slot. A unit body may hold `/*UCOPY:<name>*/`; the kit writes it as
  `/*UCOPY:<name>*/ EXECUTE $uc$<copy>$uc$; /*UCOPY:end*/`. `<name>` is a `FIXTURE_COPIES` entry that copies the folder's
  own migration file or its own rollback file whole (start at offset 0, only trailing whitespace left out, md5-pinned),
  or a mutant declared in `UCOPY_MUTANTS = {name: (source copy, [(anchor, replacement), ...], md5)}` (each anchor once).
  Inside the region only U1, the database-wide call rule, C2 and F2 are skipped. A unit holding a slot may catch around it
  only `raise_exception`, `SQLSTATE 'P0001'` or `unique_violation`.
- The rollback part computes `fp1b` inside `IF fx_ok THEN ... END IF;` only for a stage whose fixture can lack a fixture
  table (derived: `EXCLUDES_LEDGER` non-empty, or its fixture or units copy the folder's own migration); every other
  stage keeps the unguarded line byte for byte.

K-H (m1-sr-review.md "Delta at 895829897 - K-G fix" (2), "K1 at 23f309d18" 2 and 4, "Follow-up ... race pairs" B):

- Every handler clause of a unit holding a slot is read (`(?:\bEXCEPTION|;)\s+WHEN\s+(.+?)\s+THEN\b` over the unit's code),
  not only the first; each one but the kit's undo `OTHERS` must be `raise_exception`, `SQLSTATE 'P0001'` or
  `unique_violation`.
- The folder's own apply file (`apply-<version>.sql`) is a third whole-copy slot source, under the same rule as the
  migration and rollback files (start at offset 0, only trailing whitespace left out, md5-pinned).
- Race sessions. A race stage named in the model's `RACES = {stage: {'expect', 'hold_ms', 'lock_timeout'}}` (only the
  ruled pairs: `proceeds` = 1000 ms / 3s, waited_ms >= 800; `times_out` = 3000 ms / 1s, SQLSTATE 55P03) gets:
  `SET LOCAL idle_in_transaction_session_timeout = '30s'` (allowed only there); the SETUP_CHANGED guard (before the
  fixture section and its helpers, so its expression may not use pg_temp helpers: the model's
  `RACE_SETUP = {'fingerprint_sql', 'value'}`; a mismatch makes the call not applicable and the reporter says
  `SETUP_CHANGED`: stop); session 1 (`-a`, the hold unit): its row locks, `pg_advisory_xact_lock(k1)`, a pg_locks poll
  every 0.05 s up to 15 s for another backend holding k2 (arrived_ms), then pg_sleep(hold_ms); session 2 (`-b`):
  `pg_advisory_xact_lock(k2)`, k1 held by another backend or overlap false, then the racing body under the race's
  lock_timeout, timed (waited_ms), a lock_not_available recorded as 55P03. Keys:
  `hashtextextended('fx4271-race-<stage without races->-s1|s2', 0)`. Transaction-level advisory locks and pg_locks
  anywhere else, or another key, are red. Reporter: any session without proven overlap reads `NO RESULT` (never OK,
  never red); session 2 is judged against its expectation; a twin's mutant unit is judged by its own `CAUGHT` only.
  The pg_locks decode (classid high 32 bits, objid low 32 bits, objsubid 1) was settled on the dry-run database
  (kh-pglocks-probe, 2026-12-04). An undeclared race stage keeps its text byte for byte.
