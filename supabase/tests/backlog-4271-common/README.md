# Step-1 message harnesses: shared stage machinery

`stagekit.py` is imported by file location by each step-1 harness folder's `gen.py` (`backlog-4271-m1`, and later the
m2 and w folders), so their stage files, rules, reporter and selftest cannot drift. A folder keeps its own `model.py`
(planned ids, stages, locks, declarations), its unit bodies and its texts.

- `python3 stagekit.py selftest`: the kit's selftest on a small built-in model (no file is written): every stage-text
  and stage-data mutation must turn its named rule red; then the reporter and the verdict on canned outputs.
- `python3 stagekit.py selftest --control-green-ok`: its control; it must exit 1.

This folder holds no `.sql` file and nothing is sent to a database from it.
