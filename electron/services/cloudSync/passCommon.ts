/**
 * What the runner and the files of its pass share (BACKLOG-4294): the pass's own stop, the answers that count as saved
 * or gone, and the short id of the log lines.
 */
import type { PassOutcome } from "./runner";

export const SAVED_ROW_STATUSES = ["applied", "unchanged"] as const;
/** A tombstone answer that means the row is gone online. */
export const TOMBSTONE_DONE_STATUSES = ["removed", "unchanged", "not_found"] as const;

export class StopPass extends Error {
  constructor(readonly outcome: PassOutcome) {
    super(outcome);
  }
}

export function shortId(id: string): string {
  return id.slice(0, 8);
}
