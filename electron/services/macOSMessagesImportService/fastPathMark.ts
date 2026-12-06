/**
 * BACKLOG-4274 P2: where a fast run's mark may move (plan §4, rule 5).
 *
 * The mark is the highest ROWID R such that every row at or below R is stored,
 * already present, or skipped by rule. It is never "the highest ROWID read".
 */
import type { FastRowState } from "./types";

/** Rows re-read below the mark each tick: catches a reused ROWID (plan B2.4). */
export const FAST_PATH_OVERLAP_ROWS = 200;
/** Page limit. A filled page asks the scheduler for a full walk next tick. */
export const FAST_PATH_PAGE_LIMIT = 2000;

export interface FastMarkInput {
  /** The mark the run started from. */
  mark: number;
  /** `MAX(ROWID)` read before the page. Rows above it were dropped from the page. */
  maxRowId: number;
  /** The page filled its limit. */
  filled: boolean;
  /** The highest ROWID the page returned (null: empty page). */
  lastReadRowId: number | null;
  /** States of the rows the store stage processed. */
  rowStates: ReadonlyMap<number, FastRowState>;
}

/**
 * Held or failed ROWIDs above the mark, ascending. A row at or below the mark is
 * re-read in the overlap only: the mark already passed it (stored, present,
 * skipped, or released by D1), so it can no longer hold the mark.
 */
export function blockedRowIds(rowStates: ReadonlyMap<number, FastRowState>, aboveMark: number): number[] {
  const out: number[] = [];
  for (const [id, st] of rowStates) if ((st === "held" || st === "failed") && id > aboveMark) out.push(id);
  return out.sort((a, b) => a - b);
}

/**
 * - a held or failed row `u` → `max(mark, u − 1)` (rows above `u` were stored and re-read as present);
 * - else a filled page → `max(mark, min(last ROWID read, MAX))`;
 * - else `max(mark, MAX)`: rows the SQL filtered out (outside the window, no guid) are passed.
 *
 * The caller applies the result only after `success && !cancelled` (C-FAST-19).
 */
export function computeFastMark(i: FastMarkInput): number {
  const blocked = blockedRowIds(i.rowStates, i.mark);
  if (blocked.length > 0) return Math.max(i.mark, blocked[0] - 1);
  if (i.filled && i.lastReadRowId !== null) return Math.max(i.mark, Math.min(i.lastReadRowId, i.maxRowId));
  return Math.max(i.mark, i.maxRowId);
}
