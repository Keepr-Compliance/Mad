# backlog-4298-del

Turns Keepr Cloud off for one account and deletes its online copy, by calling `public.set_my_cloud_autosave(..., false)`,
the function behind the app's "Turn off and delete online copy". **Permanent once committed.** Kept: the account, sign-in,
roles, submitted deals. The function also disconnects the account's AI apps.

`gen.py` writes every SQL file and `REMOVAL-LIST.txt` from `pins.json`. Do not edit those by hand.

| file | kind | what it does |
|---|---|---|
| `preread.sql` | read | checks the pins, the one account and quiet; reports counts; raises on a mismatch |
| `apply.sql` | apply | checks again under the account's row lock, calls the function, checks the result, or rolls back |
| `postread.sql` | read | the verdict: `running`, `applied`, `not_applied` or `unclear`; counts |
| `vacuum-read.sql` | read | database size; size, dead rows and vacuum times per table; sent before and after |
| `vacuum-analyze-*.sql` | optional | one plain `VACUUM (ANALYZE)` each; cannot go through the sender |
| `rehearse.py` | test only | writes the keepr-test calls: full size, and the controls |

## Which account

Exactly one user may hold exactly the pinned number of cloud deals, messages and links, and that user must have Keepr
Cloud on and hold an `internal_roles` row. Anything else raises. No identifier is in these files and none is printed.

The rule proves the counts, not the name. So before arming, the operator also runs one read outside the repo that matches
the account by the address the owner gave, and answers only true or false: the account selected by this rule is that one.

## TODO-PINs

A `null` in `pins.json` is a TODO-PIN. `preread.sql` lists the value found under `todo`; `apply.sql` refuses while one is
left. For functions, `equals_main` says whether the body is the one in the migrations on main; investigate a `false`, do
not pin it. Then `python3 -I gen.py write` and `python3 -I gen.py check` (exit 0), commit, and a review of the new md5s.

## How it is sent

`keepr-prod-apply.js` reads only `RELEASE-LIST.txt`; its list path and log folder are constants. `REMOVAL-LIST.txt` is for
review. To send, the coordinator decides one of: append the output of `gen.py list-lines <next number>` to
`RELEASE-LIST.txt`, or change the sender.

## Procedure

1. Owner: open Keepr on the computer that saves to Keepr Cloud, let it finish saving, then quit Keepr on every computer.
2. Send `preread.sql` as a read-only query outside the sender, fill the TODO-PINs, commit, review.
3. Do the true/false account check above. Run `preread.sql` again: ok, and `todo` empty.
4. Arm. Send the list: `preread.sql`, `vacuum-read.sql`, `apply.sql`, `postread.sql`, `vacuum-read.sql`, one `next` each.
5. `verdict` must be `applied`. Each emptied table's `totals` value equals `others` from step 4's pre-read.

`preread.sql` and `postread.sql` are one SELECT each, so they also pass the operator's SQL guard outside the sender.
`vacuum-read.sql` does not (size functions): it goes through the sender.

If a count moved after step 2, the entry refuses and nothing changes: pin again.

BACKLOG-4275 migration 20261221115000 replaces the function. If it is applied first, the pre-read refuses; read the new
body, move the pin and rehearse again.

## The owner's computers

The desktop follows the server. At its next pass it reads "not on", turns itself off locally and uploads nothing
(`electron/services/cloudSync/runner.ts:614-620`). It does not ask and does not turn itself back on.

- Local deals, emails and texts stay.
- Unsent todo changes and the 30-day archive for restoring deleted deals are cleared on that computer
  (`electron/services/db/cloudSyncDbService.ts:269-280`, `:310-324`). Restore any deleted deal he wants before step 1.
- Turning Keepr Cloud on again uploads everything again.
- AI apps must be connected again if he turns it back on.

## Time

| measure | value |
|---|---|
| keepr-test, 2026-12-24, one run, 7 deals + 34,616 messages + 118,237 links, rolled back | function 1,276 ms; checks 165 ms |
| keepr-test, earlier kit `backlog-4271-s3a-vol`, 100,000 messages + 100,000 links, committed rows | 3,081 ms |
| the second figure by rows (152,853) | about 2,350 ms |
| production at 15 to 30 times keepr-test | **19 to 71 s, an estimate; never measured** |

The rehearsal rows were written in the same transaction, so they were in memory: 1,276 ms is a low figure.

Limits: `apply.sql` sets 150 s for the statement. The sender stops waiting at 170 s. Supabase documents 60 s as the
longest dashboard and client timeout; whether that cuts this route is not known. So the delete fits its own limit, but the
answer may be lost. At the statement limit PostgreSQL cancels the call and nothing has changed.

If it is cancelled at 150 s: stop. Do not send it again. The fallback is one entry per deal with the existing
`cloud_delete_deal` and `cloud_purge_deal_now`, then this function for the rest. It is not built or measured. The largest
deal alone holds about a quarter of the links, so its entry is only a few times shorter.

## Lost answer

A lost answer is not "not run". Never send `apply.sql` again on one. The sender has deleted the arm, and `next` refuses, so
the judge read goes outside the sender.

1. Send the bytes of `postread.sql` as one read-only query by the route the operator uses for quiet reads.
2. `running`: wait 30 s and read again.
3. `applied`: Keepr Cloud is off and 0 rows are left. This is final.
4. `not_applied`: final only when 3 minutes have passed since the send (the statement limit is 150 s). Read again then.
   Still `not_applied`: it was rolled back. Report; no new send without a new go.
5. `unclear`: stop and report.
6. To record it, the sender needs a new arm, then `state` (the session probe, logged after the attempt), then
   `resolve <seq> applied --read <that state answer>` or `not-applied`. After `applied`, `next` sends `postread.sql`.

## Locks

- `FOR UPDATE` on the account's settings row and feed head; row locks on every row deleted; a key-share lock on its
  `auth.users` row.
- ROW EXCLUSIVE on the tables written (measured: nothing stronger). Reads and writes of other accounts do not wait. DDL on
  those tables does.
- `lock_timeout` 3 s.
- A write by another account in a compared table during the call makes the check fail and rolls everything back.

## After

DELETE does not shrink the files. The dead rows (about 118,237 and 34,616) are over the default autovacuum trigger of both
tables, so autovacuum should free the space for reuse; read `vacuum-read.sql` after some minutes. If it has not run, the
coordinator may allow the two `vacuum-analyze-*.sql` files, each sent alone outside a transaction. Never `VACUUM FULL`
without its own notice.

## Controls (keepr-test, 2026-12-24, all rolled back)

`rehearse.py <dir> controls` writes the call; `rehearse.py <answer> judge` compares the answer. 16 of 16 as expected.

| case | result |
|---|---|
| clean pre-read; clean apply, then post-read; post-read before the apply | ok; `applied`; `not_applied` |
| post-read while a session carries the apply's name | `running` |
| C1, C1b: one character of a function pin changed | pre-read and apply refuse |
| C2, C2b, C2c: a count off by one | refuse, nothing deleted |
| C3, C3b: another account's row deleted, or updated | rolled back |
| C3c: a submission deleted | rolled back |
| C4: the function call removed | rolled back, rows left |
| C5: the active computer not passed | rolled back, `install_required` |
| C6: a TODO-PIN left | refuses |
| C7: the account has no internal role | refuses |
