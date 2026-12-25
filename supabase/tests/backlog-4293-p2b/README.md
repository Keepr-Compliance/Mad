# BACKLOG-4293 P2b kit: the review scope of one member, for a server-side caller

Generated files are written by `gen_p2b.py`; do not hand-edit them. This README is hand-written. The generator imports P1's and
P2's (`../backlog-4293/gen.py`, `gen_p2.py`) for the fixture people, the group setup, the model and the pins, and never writes
their files.

| Migration | Apply file | Rollback | Post-check |
|---|---|---|---|
| 20270102100000 `backlog_4293_review_scope_for` | `apply-20270102100000.sql` | `rollback-20270102100000.sql` | `postcheck-20270102100000.sql` |

Checks: `python3 -I gen_p2b.py check`, `python3 -I gen_p2b.py selftest` and the negative control
`python3 -I gen_p2b.py selftest --control-green-ok` (must exit 1). All three run in CI (Harness Python Gates, part `rest`).
Text checks in jest: `broker-portal/__tests__/migrations/review-scope-for-4293-p2b.test.ts`, and the apply file in
`apply-wrappers-4263.test.ts`.

**State: nothing here has run on a database.** The files parse with the PostgreSQL parser (offline); times are unmeasured.

## The function

`public.group_review_scope_for(p_viewer uuid, p_org uuid) RETURNS jsonb`, SECURITY DEFINER, `search_path ''`, EXECUTE for
`service_role` only. The contract (keys, refusal codes, how to read them, the truth table) is pm_comments 3048bb6e.

- `{"ok": true, "has_groups", "whole_org", "submitters"}`; with `whole_org` true, `submitters` is not the full list.
- `{"ok": false, "reason"}`: `not_service_role`, `missing_argument`, `not_a_member`, `unreadable`.

The answer is read from P2's `my_fully_reviewed_organizations()` and `my_reviewable_submitters()`. They answer for
`auth.uid()`, so an inner block sets the three request-claim settings to the viewer, reads both in one statement and ends in an
exception it catches itself: the settings go back on every path. No existing function, policy, table or grant changes.

## Order

Precondition on the hosted test database: 20261230100000 and 20261230110000 in the ledger, 20270102100000 not, the helpers at
their pinned bodies. The kit refuses otherwise (`FIXTURE ... failed`, no `GROUPSCOPE-ANSWER`). P1's and P2's own harness calls
have the opposite precondition and cannot run there any more.

| Order | File | Units |
|---|---|---|
| 1 | `harness-4293p2b-s0-structure.sql` | clean, M_whole_for_nonreviewer |
| 2 | `harness-4293p2b-controls-1.sql` | clean and seven mutants |
| 3 | `harness-4293p2b-controls-2.sql` | clean and eight mutants |

One call at a time, hosted test database only, from the repo root:

1. `python3 -I supabase/tests/backlog-4293-p2b/gen_p2b.py check` must exit 0.
2. Send s0, save the answer as `kt-sql` wrote it, then `python3 -I supabase/tests/backlog-4293-p2b/gen_p2b.py judge <file> s0`.
   Go on only if the last line is `s0: structure OK`.
3. Send c1; `judge <file> c1`; go on only if the last line is `P2b c1: OK`. The same for c2.
4. The real apply, on its own go: `apply-20270102100000.sql`, one call, then `postcheck-20270102100000.sql`.
   Pass: one row, `all_ok` true, `checks` 14, `failed` empty.

**Stop, send nothing more and report** when any of these holds:

- a harness call answers HTTP 200: it committed;
- the last line of `judge` is not the OK line named above;
- a call reports `total_s` of 30 or more, a unit is `SKIPPED`, or the call ends in a timeout;
- the answer holds no `GROUPSCOPE-ANSWER` (a refused precondition, or an error before the units);
- `judge` names a ledger version it does not know;
- after the apply, the post-check row is not exactly the pass above. Then the rollback file, on its own go.

A lock timeout (SQLSTATE 55P03, 3 s) before any answer changed nothing: send the same file once more; stop if it repeats.

Marker of every harness answer: `ERROR P0001 GROUPSCOPE-ANSWER {json}` with HTTP 400. The json holds `meta.total_s`,
`meta.unit_ms`, `meta.fixture_ms` and `meta.later_versions`. `judge` prints a `MODE` line from the last one: which of
20261231100000 (web wrappers) and 20270101100000 (master switch) are in the ledger. Neither is on this branch, both are on the
hosted test database; the kit runs with or without them.

## What a unit does

In a subtransaction that is always undone: the migration, its ledger row, the mutant (then proven in place by the body's md5 or
the grant), and all 212 checks:

- `Z_OG_*`: the brokerage OG before any group exists; `T_<org>_<person>`: with groups A and B live and C archived (OG), only
  an archived group (OZ), never a group (OE), service off (OV), an unknown brokerage (XO). XX is an unknown person. OM and ON
  are two brokerages with one live group each: BM reviews both, ZM is an agent in OM and reviews in ON. Asking for one must
  never return a person who is only reviewable in the other.
- `E_*`: the "one rule" proof, one per cell above. The same person is signed in and asks P2's two sets directly; `whole_org` and
  `submitters` must be the same, and where the function says `not_a_member` the sets must be empty.
- `H_*`: `has_groups` against the no-groups term of P1's `_org_group_clause`.
- `R_anon`, `R_authenticated`: permission denied. `R_inside_*`: run as the function owner, which is what a SECURITY DEFINER
  caller runs as, with claims other than service_role, or none: `not_service_role`. `R_no_viewer`, `R_no_org`.
- `J_*`: only `request.jwt.claims` set, the two per-claim settings empty, as PostgREST calls. `J_ok`, `J_refused` (as database
  role service_role): the same answer as with all three settings. `J_authenticated`: `not_service_role`.
- `C_kept_*`: the caller's claims are the same afterwards. `U_unreadable`: one of the two sets raises: `unreadable`, claims kept.
- `G_*`: body, mode, exact grants, pins of 14 helpers, the post-check file. `RB_*`: a second run refuses; the rollback drops the
  function and its ledger row and keeps every group row.

| Mutant | Breaks | Must go red (and names cells that must stay green) |
|---|---|---|
| M_whole_for_nonreviewer (s0) | the likeliest wrong build: right for brokers, the whole brokerage for an agent or an outsider | T_OG_SA, T_OG_BZ, T_OG_XX, T_OE_AE, E_T_OG_SA, E_T_OG_BZ |
| M_whole_for_group_broker | `whole_org` true for a group broker | T_OG_BA, T_OG_BB, E_T_OG_BA |
| M_submitters_ignore_groups | `submitters` = every member | T_OG_BA, T_OG_BN, E_T_OG_BN |
| M_clause_alone | `whole_org` from `_org_group_clause` without the reviewer check | T_OE_AE, T_OG_ADS, T_OV_BV, E_T_OE_AE |
| M_role_check_removed | no role check inside | R_inside_authenticated, R_inside_anon, R_inside_no_claims (R_authenticated stays green: the missing grant refuses first) |
| M_role_check_null_unsafe | `<>` in place of IS DISTINCT FROM | R_inside_no_claims |
| M_grant_authenticated | EXECUTE for authenticated | R_authenticated, G_grants, G_postcheck |
| M_member_check_dropped | an outsider gets an empty ok answer | T_OG_BZ, T_OG_XX, T_OG_SL, C_kept_refused |
| M_error_is_empty | a failed read answers ok | U_unreadable |
| M_claims_left | the block is not undone | C_kept_ok, C_kept_refused |
| M_claims_not_set | the claims do not name the viewer | T_OG_AD, T_OG_BA, C_kept_ok |
| M_own_lost | the viewer's own id lost | T_OG_BN, T_OG_BC, E_T_OG_BN |
| M_submitters_any_org | `submitters` without the brokerage filter | T_OM_BM, T_ON_BM, T_OM_ZM, E_T_OM_BM, E_T_ON_BM, E_T_OM_ZM |
| M_role_from_claim_only | the role read from the per-claim setting only | J_ok, J_refused |
| M_archived_counts | an archived group counts | T_OZ_BZ, H_OZ |
| M_rb_keeps_fn | the rollback keeps the function | RB_gone, RB_ran |

Every mutant also has a model of its wrong answers in `gen_p2b.py` (`KNOBS`). `check` and `selftest` fail when a mutant changes no
behaviour cell, when a check it names red would not change, or when one it names green would. The body and grant pins do not count
as cells there: they go red on any edit. The model is written by hand beside the mutated SQL; only the calls show that the two agree.

## Locks and rows

No `LOCK TABLE` and no DDL on a table or policy, so no lock that makes readers wait. For the length of a call: ROW EXCLUSIVE on
the tables written and row locks on fixture rows (`auth.users`, `public.users`, `public.organizations`,
`public.organization_members`, one `public.org_deals` row, the two group tables, one ledger row). `lock_timeout` 3 s. Fixture ids
are `00000000-0000-4293-8003-*`. The apply writes one function and one ledger row; the rollback removes them.

## Cumulative post-checks (`../backlog-4263-prod`)

That generator also selects the three groups versions (20261230100000, 20261230110000 and this one). For this version it writes
`postcheck-20270102100000.sql` (named in this version's line of `apply-order.txt`), its facts in `expected.json`, and the named
final `postcheck-final-4293p2b.sql`: the state after every version it selects through this one, the groups objects included.

`postcheck-final-4295w1.sql` and `postcheck-final-4297p1.sql` cover the first two groups versions, which sort before them. They
assert nothing about `group_review_scope_for` or the ledger row 20270102100000.

The post-check in this folder has its own checks and stays the first read after the apply.

## Production list

An entry of the production release list, sitting 4: `../backlog-4272-release/gen_4293s4.py`. The marker at the end of line 1 of
`apply-20270102100000.sql` was added for that list; without it the file is the one sent on the hosted test database. `postcheck-20270102100000.sql` of
this folder is not listed: it returns a row and does not raise. The list has a read that asks its terms and raises.
`DRAFT-ROLLBACK-LIST-20270102100000.txt` is made by the same generator. Its rollback does not look whether a brokerage has a live group; the read before it in the draft rollback
lists does and refuses.
