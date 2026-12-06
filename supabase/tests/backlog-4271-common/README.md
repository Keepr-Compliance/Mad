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
- Race sessions (K-H; replaced by K-I below): the derived keys, the pg_locks decode and the rule that advisory locks and
  pg_locks reads appear only in declared race files are kept. The `RACES` / `RACE_SETUP` declarations, the hold
  (`pg_sleep`, hold_ms), the `proceeds` / `times_out` expectations, the idle bound, the shared setup fingerprint
  (SETUP_CHANGED) and the one-unit-per-file limit are removed by K-I.

K-I (m1-sr-review.md "K1 at 662c5646c - phase A done; K-H; the race design", section 1 R8e and "What K1 must build" 1):

- A race pair is declared in the model's `RACE_PAIRS = {stage: {'session1': 'races/<stage>-a.sql', 'copy', 'pre_state_sql',
  'fingerprint_sql', 'session1_body', 'outcome': (unit, plain words, exact assertion, 'PASS' | 'CAUGHT'), 'blocked_on',
  'twin' | 'twin_of'}}`. A declared pair is DRY-RUN ONLY, has one unit, and names its twin, which uses a disjoint copy.
- Session 1 (`races/<stage>-a.sql`) is the one kind of harness file that COMMITS, declared by name. It commits by ending
  without an error (the transport wraps the call in one transaction): it holds no COMMIT statement (call shape
  `commits`). Its text: lock_timeout 3s and the guard (refuse the hosted test database, require the dry-run marker)
  under statement_timeout 3s; then, under 25s, one block: refuse unless READ COMMITTED and the copy's pre-state holds
  (`RACE_REFUSED`); the folder's work (`/*S1:begin*/ ... /*S1:end*/`); `pg_advisory_xact_lock(k1)`; a poll every 0.05 s,
  up to 15 s, for session 2's pid (the holder of k2) and `pg_backend_pid() = ANY (pg_blocking_pids(<session 2>))`; not
  seen: `RACE_BLOCK_NOT_SEEN` raised (nothing committed); seen: the `RACE_BLOCKED_SEEN <stage> waited_ms=... session2=...
  tuple_lock_on=<relations of session 2's granted tuple locks>` line, the call's last row (`SELECT`), because a committed
  answer carries no NOTICE. Static rules: no DDL, no installed body, no copy slot and no mutant anchor ("mutant anchor") anywhere in it; only
  the derived k1; the bounded wait and its raise; the isolation and pre-state refusals; direct writes only to
  DIRECT_TABLES. A committing text under any other file name falls to the ordinary rules and is red (call shape).
- Session 2 (`races/<stage>-b.sql`) is an ordinary rolled-back stage. Its one unit: what precedes `/*RACE:go*/` (a mutant
  install) first; `pg_advisory_xact_lock(k2)`; a poll up to 15 s for k1 held by another backend (overlap false
  otherwise); the rest under lock_timeout 20s (above session 1's bound), timed, 55P03 recorded. It must hold the
  declared outcome assertion exactly once.
- The precondition (`races/<stage>-pre.sql`, read only, sent alone before the pair): 0 other active client backends,
  READ COMMITTED, the copy's pre-state, the copy's fingerprint. `gen.py pre <out> <stage> <setup out>` compares it with
  the `RACE_SETUP_FP <copy> <md5>` row the committed setup printed for that copy.
- Reporter: `gen.py pair <stage> <session 1 out> <session 2 out>` judges session 1 first: HTTP 200 with exactly one
  `RACE_BLOCKED_SEEN` row = committed; any error answer = NO RESULT (nothing committed), whatever session 2 says; HTTP 200
  without the row = NOT OK. Then session 2 against the declared answer; session 2 blocked on a relation other than the
  declared `blocked_on` = NOT OK. A plain pair's OK carries the line "CONDITION: counts only with its twin read OK
  (CAUGHT) in the same window". An HTTP 200 from any call that is not a declared session 1 stays NOT OK.

K-J (m1-sr-review.md "K1 at 7be4bc974 - K-I and the R8e pair; window D2", section 1.3 and 1.4):

- `SLOT_SOURCES = {path relative to the folder: md5 of the whole file}` declares more of the folder's own files as whole-copy
  slot sources (the race setup, teardown and session 1 texts for the rehearsal call R0). A `FIXTURE_COPIES` entry may copy such
  a file under the K-G rule (start at offset 0, only trailing whitespace left out, no substitution, md5-pinned); the whole file
  must also have its declared md5. Any other folder file stays refused.
- `UCOPY_EDITS = {name: (source copy, [(old, new), ...], md5)}` declares an edit copy: built and checked exactly like a declared
  mutant copy (each anchor once, result md5-pinned), named for what it is (for example session 1 without its wait). A name
  declared both as an edit and as a mutant is refused. A committing file still carries no copy slot of any kind.
- The pair reporter: session 1 committed with `tuple_lock_on=none` (session 2 held no granted tuple lock, so it did not wait
  on the declared row) reads NO RESULT; a session 2 unit whose answer holds `ERR 55P03` (a lock timeout swallowed by
  `pg_temp.call_as`) reads NO RESULT, not FAIL. Both say that session 1 committed, so the copy is consumed, and name the path
  (teardown, FP-db equal, a new setup, the precondition, that pair only).
