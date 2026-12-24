# backlog-4298-del

Turns Keepr Cloud off for one account and deletes its online copy, by calling `public.set_my_cloud_autosave(..., false)`,
the function behind the app's "Turn off and delete online copy". **Permanent once committed.** Kept: the account, sign-in,
roles, submitted deals. The function also disconnects the account's AI apps.

`gen.py` writes every SQL file and `REMOVAL-LIST.txt` from `pins.json`. Do not edit those by hand.

| file | kind | what it does |
|---|---|---|
| `pins-read.sql` | never listed | read-only: returns the value of every pin, for `gen.py fill-pins` |
| `preread.sql` | read | checks the pins, the one account and quiet; reports counts; raises on a mismatch |
| `apply.sql` | apply | checks again under the account's row lock, calls the function, checks the result, or rolls back |
| `postread.sql` | read | the verdict: `running`, `applied`, `not_applied` or `unclear`; counts |
| `vacuum-read.sql` | read | database size; size, dead rows and vacuum times per table |
| `vacuum-analyze-*.sql` | optional | one plain `VACUUM (ANALYZE)` each; cannot go through the sender |
| `rehearse.py` | test only | writes the keepr-test calls: full size, and the controls |

## Which account

Exactly one user may hold exactly the pinned number of cloud deals, messages and links, and that user must have Keepr
Cloud on and hold an `internal_roles` row. Anything else raises. No identifier is in these files and none is printed.

The rule proves the counts, not the name. So before arming, the operator also runs one read outside the repo that matches
the account by the address the owner gave, and answers only true or false: the account selected by this rule is that one.

Verified on production on 2026-12-24 (coordinating session, counts only): exactly 1 account matches the pinned counts, it
holds an internal role, Keepr Cloud is on, and the address check answered true.

## Pins

All pins are filled, from a production read on 2026-12-24 at about 09:15 UTC. That read was an abridged `pins-read.sql`
(md5 `3723121b`): comments removed, and the seven counts left out that do not reach its output. **`preread.sql` is the
authority:** it runs whole, through the sender, and checks every pin on production before the apply. `apply.sql` checks them
once more under the account's row lock.

Counts that may move before the send:

- `cloud_todo_history`, `cloud_todo_ops`, `cloud_deal_checklists`, `cloud_deal_checklist_items`: any todo change, from a
  computer or an AI app. Quitting Keepr does not stop an AI app.
- `cloud_messages`, `cloud_message_links`, `cloud_deals`, `cloud_deal_parties`: any save from the computer.
- `mcp_connections`: an AI app connected or disconnected. `transaction_submissions`: a deal submitted.
- The daily purge job (04:37 UTC) can lower the todo counts, and the deal counts when a removed deal has passed 30 days.

A moved count makes `preread.sql` refuse. Nothing is sent or changed. Then pin again:

1. Set the moved pins to `null` in `pins.json`. If deals, messages or links moved, set those by hand from a count-only read
   first: the account is found by them.
2. `python3 -I gen.py write`. Run `pins-read.sql` as one read-only query outside the sender and save its row as JSON.
3. `python3 -I gen.py fill-pins <file>`. It writes nothing if a key is missing or unknown, a pinned value differs, a function
   body is not the one on main, or not exactly one account matched. Investigate a refusal; do not pin around it.
4. `gen.py write`, `gen.py write-list`, `gen.py check` (exit 0), `gen.py selftest`. Commit. The new md5s need a review.

main has no text for `auth.uid()` and `auth.role()` (the platform owns them), so those two are taken as read.

## How it is sent

Through `RELEASE-LIST.txt`, after entry 448, armed from a commit that holds these entries. The sender is not changed.

| entry | kind | file |
|---|---|---|
| 449 | read | `preread.sql` |
| 450 | apply | `apply.sql` |
| 451 | read | `postread.sql` |
| 452 | read | `vacuum-read.sql` |

`python3 -I gen.py write-list` writes these lines; entries 001-448 stay byte for byte. Each line holds its file's md5, so
the lines and the pins change in the same commit. `REMOVAL-LIST.txt` is for review only.

VACUUM cannot go through the sender, which sends every file inside a transaction. It is left to autovacuum unless the
coordinator arranges otherwise.

**Order: this entry must be sent BEFORE BACKLOG-4275 migration 20261221115000 reaches production.** That migration replaces
`set_my_cloud_autosave`, so the pin on that body would no longer match and both `preread.sql` and `apply.sql` would refuse.

## Procedure

1. Owner: open Keepr on the computer that saves to Keepr Cloud, let it finish saving, then quit Keepr on every computer.
2. Pins filled, committed and reviewed (above).
3. Do the true/false account check again. Run `preread.sql` outside the sender: `preread` is `ok`.
4. Arm. Send the four entries, one `next` each.
5. `verdict` must be `applied`. Each emptied table's `totals` value equals `others` from step 4's pre-read.

`preread.sql` and `postread.sql` are one SELECT each, so they also pass the operator's SQL guard outside the sender.
`vacuum-read.sql` does not (size functions): it goes through the sender.

If a count moved after step 2, the entry refuses and nothing changes: pin again.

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

Limits: `apply.sql` sets `statement_timeout` to 150 s, under the sender's 170 s cap. The coordinator granted this one entry an
exception to the 30 s figure for a send. Supabase documents 60 s as the
longest dashboard and client timeout; whether that cuts this route is not known. So the delete fits its own limit, but the
answer may be lost. At the statement limit PostgreSQL cancels the call and nothing has changed.

If it is cancelled at 150 s: stop. Do not send it again. The fallback is one entry per deal with the existing
`cloud_delete_deal` and `cloud_purge_deal_now`, then this function for the rest. It is not built or measured. The largest
deal alone holds about a quarter of the links, so its entry is only a few times shorter.

## Lost answer

**A lost answer is judged by `postread.sql` only: Keepr Cloud off and 0 rows = applied; anything else = report. Never
re-send.** The sender has deleted the arm and `next` refuses, so this read goes outside the sender.

1. Send the bytes of `postread.sql` as one read-only query by the route the operator uses for quiet reads.
2. `running`: wait 30 s and read again.
3. `applied`: Keepr Cloud is off and 0 rows are left. This is final.
4. `not_applied`: final only when 3 minutes have passed since the send (the statement limit is 150 s). Read again then.
   Still `not_applied`: report.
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
