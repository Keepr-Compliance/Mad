# BACKLOG-4293 P4 kit: the group rule in the reports and in the AI team tools

A proof, not a change: there is no migration here. The kit runs on a database that already HOLDS 20261229100000 (BACKLOG-4276 q30),
20261230100000 (P1) and 20261230110000 (P2), and refuses on any other. The `.sql` files and `manifest.txt` are written by
`gen_p4.py`; do not hand-edit them. This README is hand-written. Structure, judge and static rules follow
`../backlog-4293/gen_p2.py`.

Checks: `python3 -I gen_p4.py check`, `python3 -I gen_p4.py selftest` and the negative control
`python3 -I gen_p4.py selftest --control-green-ok` (must exit 1). All three run in CI (Harness Python Gates, part `rest`).

**State: WRITTEN, NOT SENT.** Nothing here has run on a database. Every wanted answer and every "must go red" comes from a model
of the owner's rules (`sees()` in the generator, checked against P2's model) until the calls are sent and judged.

## What is proved

| Reader | Name in the checks | How its rows are narrowed |
|---|---|---|
| `broker_report_submissions_rows_multi` (the report) | `RM_`, and `RD_` through a report the admin shared with the brokerage | runs as the signed-in person |
| `broker_report_submissions_rows` (its old single-value form; no caller in the portal, still executable) | `RS_` | runs as the signed-in person |
| `mcp_team_list_submissions` | `TL_` | reader owned by `mcp_reader` (does not skip row security), the person's id in the claims |
| `mcp_team_get_submission` | `TG_` | the same; every deal of the brokerage is asked for, by every person |
| `mcp_team_list_missing_items` | `TI_` | the same |
| `mcp_team_report` | `TR_` | the same |

Every row, count, total, sum, median and "next page" value a reader returns is compared with the wanted one. The tools are
called as the portal calls them (role `anon`, portal secret, access token). `mcp_team_list_brokerages` names no deal; it is
checked for answering the same as today (`TX_*_brokerages`).

Other families: `TX_` refusals (an agent who once connected as a broker, an agent who tries to connect, a person of another
brokerage); `Z_` / `ZE_` the brokerage without groups: today's truth table, and every answer byte for byte as before any group
existed; `Q_` the admin and the IT admin of the brokerage with groups, byte for byte as before; `B_` before the groups exist
the same brokers read the whole brokerage, so the narrowing is the groups' doing and not the fixture's.

Two things that are as today and not about groups: an IT admin's `mcp_team_get_submission` shows 0 notes on other people's
deals (the notes policy names broker and admin only); a group broker's report still carries the scope label `all`.

## Send order

| Order | Call | File | Units |
|---|---|---|---|
| 1 | s0 | `harness-4293p4-s0-pins.sql` | read-only: ledger, function bodies, owners and modes, the policy set and row security of six tables, the roles |
| 2 | c1 | `harness-4293p4-controls-1.sql` | clean_truth, clean_zero, M_zero_arm_lost |
| 3 | c2 | `harness-4293p4-controls-2.sql` | clean, M_submitters_all, M_full_brokers, M_visible_definer |
| 4 | c3 | `harness-4293p4-controls-3.sql` | clean, M_readers_bypass, M_rows_definer, M_rows_single_definer, M_rows_total_orgwide |
| 5 | c4 | `harness-4293p4-controls-4.sql` | clean, M_report_total_orgwide, M_missing_more_orgwide, M_get_count_unbound, M_team_org_agent, M_scope_any_caller, M_scope_own |
| 6 | k | `harness-4293p4-cost.sql` | cost_groups, cost_zero |

`manifest.txt` holds the same order with each file's md5. Hosted test database only, never production. From the repo root, one
call at a time, each answer saved to its own file exactly as the sender writes it (output and error output):

1. `python3 -I supabase/tests/backlog-4293-p4/gen_p4.py check`
2. send the file; then `python3 -I supabase/tests/backlog-4293-p4/gen_p4.py judge <saved file> <call>`
3. go on only when it prints `P4 <call>: OK`.

Each call is one transaction whose last statement always raises: the expected answer is HTTP 400, SQLSTATE `P0001`, with
`GROUPS4-ANSWER {...}`. A mutation unit's answer carries `MUTATION APPLIED <unit>: <the changed text, read back>`.

### Stop conditions

| What is seen | Meaning | Do |
|---|---|---|
| judge: `PROBLEM HTTP 200: a call COMMITTED` | something persisted | stop the sitting, report, change nothing |
| judge: `PROBLEM s0: ... not as pinned: [...]` | the database is not the one this kit describes | stop; the list names what differs |
| `P0001: FIXTURE ... failed` | a precondition or a fixture step (the text names it) | stop; nothing was judged |
| `55P03` (as the error, or in `T_applied FAIL: ERR 55P03`) | a lock was not free within 3 s | nothing was judged; read who holds it, send the same call once more later |
| `57014` | a statement ran over 30 s | stop; do not send again, split the call |
| judge: `... SKIPPED: the call has run` | the call is too long for its units | stop; split the call |
| judge: `c1/clean_truth` or `c1/clean_zero` ... `not PASS` | a reader gives a person too much, or too little | stop the sitting: this is a finding about the product or the fixture |
| judge: `the mutation stays green on [...]` | that check cannot see that fault | finish the call, stop, report: the reader is not proven |
| judge: `the reader did not answer` / `answered ..., the mutant gives ...` | the red is not proven: the reader broke, or gave another answer | as above |
| judge: `red where the mutant should change nothing` | it is not the mutant it claims to be | as above |
| any other SQLSTATE | a defect of the kit | stop, report the line |

`judge` exits 1 when it prints a `PROBLEM`. The line `note: N live groups of other brokerages existed` is not a stop: the
comparison is then "no group in the fixture's brokerages" and not "the group tables empty".

## Controls

Each mutation unit makes the groups, changes the product text inside its own subtransaction (undone at the end of the unit), reads the
changed text back, and only then runs the probes. "Stays" are answers that must not move: they show that the unit ran the reader and that the mutant is the one described.

**When a red counts.** Only when the reader ANSWERED, and with exactly the wrong answer the mutant must give (for example a total of 9,
not 4): the generator holds that answer for every named check. No value, null, an SQL error, a refusal, or any other wrong value is a `PROBLEM`,
and so is a failing check outside the named ones whose reader did not answer. `not_found` counts as an answer only where the
mutant must give it (M_zero_arm_lost).

No unit changes the SELECT policy: ALTER POLICY locks the table. The two mutants at the top of the table name the same 26 checks on
the same seven readers, s0 pins the policy's text, and P2's s0 has already run the policy mutant on this database.

| Unit | What it breaks | Must go red on | Stays |
|---|---|---|---|
| M_submitters_all | `my_reviewable_submitters()` returns every member | all seven: RM RS RD TL TG TI TR | the admin, one check per reader |
| M_full_brokers | brokers added to the roles that review the whole brokerage | all seven | the admin, one check per reader |
| M_zero_arm_lost | a brokerage without groups loses today's behaviour | Z, ZE | the admin |
| M_rows_definer / M_rows_single_definer | the report rows run as the table owner | RM RD TL / RS | the admin |
| M_visible_definer | the tools' shown set runs as the table owner, and the team report takes its total from it (alone, the shown set leaks nothing: every reader's own read is still under row security) | TR total | by_status, by_agent |
| M_readers_bypass | the four tool readers run as `postgres`, which skips row security | TL TG TI TR | the admin |
| M_team_org_agent | the brokerage check lets an agent in | TX (the agent's refusals) | another brokerage's refusal; a broker's own brokerage list |
| M_scope_any_caller | the report scope forgets the caller | TX (another brokerage's refusal) | the admin's report |
| M_scope_own | the scope narrows everyone to his own deals | RM RS RD TL (too little is a failure too) | a broker who only has his own deal |
| **M_rows_total_orgwide** | **right rows, but the report's total and the list's total and next page count the whole brokerage** | the totals and pages of RM RS RD TL | the rows |
| **M_report_total_orgwide** | right breakdown, but the team report's totals count the whole brokerage | TR total, agents_total | by_status, by_agent |
| **M_missing_more_orgwide** | right deals, but "has more" is decided on the whole brokerage | TI page | TI rows |
| M_get_count_unbound | one deal's message count taken over every deal the person reads | TG | another group's deal; a broker with one deal |

The three in bold are the likeliest wrong state: rows scoped, a number not. The readers' own role cannot be changed on this
database (`mcp_reader` cannot give a function to `postgres`), so M_readers_bypass builds the four readers a second time as
`postgres` and points the tool runner at them. In the product `_mcp_reader_ok` refuses a reader with another owner.
`can_review_submission` answers a yes or no and is covered by the P1 and P2 kits.

## Cost (call k)

2,194 deals in each brokerage (P2's size and its list builder, `gen_p2.k_grow`), every fifth added deal with a checklist of two unchecked items. For a group broker (BA), a
brokerage admin (AD) and a broker of the brokerage without groups (BZ): `LIST`, the read P2 measured, and `RM` by EXPLAIN
ANALYZE as the person; the four tools by wall time of the whole call, fastest of two. The judge prints the numbers beside
P2's (today's policy 256 to 259 ms; the group rule 4.10 ms as BA, 2.99 ms as AD) and sets **no limit**. It does refuse a cell
that answered with the wrong count, because its time would be of another question. The old single-value form is not timed: it
has no caller. No measured time exists for this kit; the answers carry `total_s`, `fixture_ms` and `unit_ms`.

## Locks, and what other sessions wait for

**The kit takes no table-level lock** beyond the ROW EXCLUSIVE of an ordinary write: no LOCK, no ALTER, no policy, index, trigger or
table statement, stored or not. A static rule refuses each of them.

Read before sending. The waits below last from the fixture to the end of the call, in c1 to c4 and k (s0 reads only):

- **A real AI app registering** on this database waits 1 s and is refused `busy`: the kit's own registration holds the shared daily counter row
  `reg_all` in `public.mcp_rate_counters`. It works again when the call has ended.
- **A real AI app sign-in start may wait** for the call to end, or for its own timeout: the product's clean-up in the kit's sign-ins deletes expired
  rows of `public.mcp_authorization_requests` (undone), and another start may pick the same rows.
- **The one row of `public.mcp_settings`** is updated (this call's portal secret) and held. Reading it does not wait; another UPDATE of it does (the master
  switch, a secret rotation, a migration that changes it).
- Up to 200 counter rows older than a day may be pruned by the product and are held; other sessions skip them.
- **Run no migration during c2 or c4**: one unit of c2 and three of c4 grant and revoke CREATE on schema `public` for `mcp_reader`, as the BACKLOG-4276 migration does.
- `CREATE OR REPLACE FUNCTION` in c1 to c4 locks no table: other sessions keep using the committed text. The other rows written are the kit's own.
- lock_timeout 3 s, statement_timeout 30 s, idle_in_transaction_session_timeout 60 s.

## Numbers and arguments the SR listed as unprobed

| What | Now |
|---|---|
| a deal's `required_total` and summary text | probed (`TG_`); every fixture deal has one optional item, so the two totals differ |
| the call log's `rows_returned` | probed for `list_team_submissions` (`TL_BA_logged`, `TL_BN_logged`); the other tools log the length of the list they returned, which is compared itself |
| the old form's agent filter | probed (`RS_BA_filter_other_*`) |
| status and date filters | probed through `list_team_submissions` (`TL_BA_status_*`, `TL_BA_from_*`), which calls the report function itself, and the team report (`TR_BA_from_total`) |
| offsets above 0 | probed: a second page of the list and of the missing items (`TL_BA_page2_*`, `TI_BA_page2_*`) |

Still not probed: the end date (`to`), the status filter of `list_missing_items`, and the old form's own status, date and offset arguments. Each is one more AND, or a cut, on the rows the same
statement has already read under row security, in the pinned text; none has a read or a count of its own.

`python3 -I gen_p4.py footprint` lists the tables written. Fixture ids are `00000000-0000-4293-8004-*`; addresses are
`fx4293p4-*@example.test`.

## If team connections change

Everything that makes a team connection sits in ONE helper, `pg_temp.team_connect` in `gen_p4.py` (it calls the approval chain
of `../backlog-4276/harness_t1.py` through the product functions). BACKLOG-4276's follow-up will change how a team connection is
stored: change that helper, and nothing else here. A static rule refuses a second place.
