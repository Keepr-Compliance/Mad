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
