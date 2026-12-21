# backlog-4272-release

`RELEASE-LIST.txt` names the files `scripts/prod-sql/keepr-prod-apply.js` may send, in order. The sender sends one entry per
`next`: the first entry with no `ok` result. Kinds are `apply` and `read` only. Every entry is sent when its turn comes, so a
file that must not be sent is not listed.

Entries 001-076 are the BACKLOG-4272 release. This file covers entries 077-084.

## Entries 077-084: migrations 20261217100000 and 20261217110000

| entry | kind | file |
|---|---|---|
| 077 | read | `state-read-4284.sql`: state read before the first apply |
| 078 | read | `../backlog-4263-prod/postcheck-final-4268.sql`: starting-state check |
| 079 | apply | `../backlog-4284/apply-20261217100000.sql` |
| 080 | read | `../backlog-4263-prod/postcheck-20261217100000.sql`: post-check of 079 |
| 081 | apply | `../backlog-4284/apply-20261217110000.sql` |
| 082 | read | `../backlog-4263-prod/postcheck-20261217110000.sql`: post-check of 081 |
| 083 | read | `../backlog-4263-prod/postcheck-final-4284w.sql`: final |
| 084 | read | `state-read-4284.sql`: state read after the last apply |

- `state-read-4284.sql` reports values and pins none; it is the same file at 077 and 084. The tool CHECK on `mcp_call_log`
  is read with `pg_get_constraintdef` and reported as text and md5. The pin on it is the pre-check inside migration
  20261217100000, which refuses with nothing changed when the text differs.
- A post-check or final whose MUST HOLD assertions fail raises an error, so the sender records `refused` and deletes the arm.
  A non-empty `report_only` comes back as `ok`; the sender does not read it, the operator does.
- **A red POST-CHECK (080, 082): stop.** No rollback until the coordinator has read the answer.
- **A red FINAL (078, 083): hold and read.** No rollback; report it.
- No rollback-and-re-apply rehearsal on production.

### Rollback files (not list entries)

Rollbacks are not listed, because the sender would send them in turn. Sending one needs its own list change, review and arm.
Order, newest first:

1. `../backlog-4284/rollback-20261217110000.sql` (md5 `3a1b1eebacc934f77990af7f6c1cc618`)
2. `../backlog-4284/rollback-20261217100000.sql` (md5 `0c9b1b393b3e96895502beff48d43f55`)

### Held and never listed

- **Migration 20261217120000 is held** until a portal with approval page 3 is live in production. None of its files
  (`apply-20261217120000.sql`, `postcheck-20261217120000.sql`, `postcheck-final-4284c.sql`, `rollback-20261217120000.sql`)
  is a list entry. `scripts/__tests__/prodApply-4272.test.ts` fails if any listed path names it.
- `harness-4284-g2-cold.sql` is never listed. The same test fails if it is.
