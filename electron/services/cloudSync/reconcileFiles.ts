/**
 * Keepr Cloud daily comparison of files (BACKLOG-4275): the files this computer believes to be online against the
 * server's list of them, with its own due marker and its own wait after a failure. Called by the attachments step, so a
 * list that fails stops neither the comparison of deals and people nor the uploads of the same pass.
 *
 * It only MARKS (cloudSyncFilesDb, CHECK AGAIN): a file whose online row is gone or different is sent again with the
 * blob it was saved with, and the server's answer to that decides. A list says "something differs" and no more: a lost
 * answer looks the same as a file taken away for the storage limit. So nothing here forgets a file's bytes, deletes
 * anything on this computer or changes anything online.
 *
 * An ok answer with no rows is a real answer: every file is marked, none is read, and the server answers "unchanged" for
 * what it still has. A failed call, an answer without rows or the page limit is no answer: nothing is marked.
 *
 * ACID: the marks and the marker are one local transaction, after a check that nothing changed since the list was read.
 * A crash or a lost list before it leaves everything as it was and the comparison due; after it, the marked files are
 * sent by the next pass. A repeat marks only records that say "saved" again.
 */
import type { SqlDb } from "../db/cloudSyncSqlDb";
import * as filesDb from "../db/cloudSyncFilesDb";
import { StopPass } from "./passCommon";
import { RECONCILE_MAX_PAGES, RECONCILE_PAGE_SIZE } from "./reconcileDeals";
import type { CloudSyncRunner } from "./runner";
import type { SessionUser } from "./session";

/** Every file row the server lists for this computer, by its online id, or null when the list could not be read. */
async function listFiles(runner: CloudSyncRunner, pinned: SessionUser, installId: string): Promise<Map<string, { hash: string | null; removed: boolean }> | null> {
  const online = new Map<string, { hash: string | null; removed: boolean }>();
  let after: string | null = null;
  for (let page = 0; page < RECONCILE_MAX_PAGES; page++) {
    runner.guard(pinned);
    // This call names only files of deals this computer sent. Once deals sent by another computer are kept here too,
    // the comparison must cover only deals the answer names, or their files would read as gone every day.
    const res = await runner.deps.client.listInstallRows(pinned.userId, installId, "file", after, RECONCILE_PAGE_SIZE);
    runner.stopOn(res);
    if (res.kind !== "ok" || !Array.isArray(res.body.rows)) {
      runner.log.warn("[CloudSync] File comparison read failed", { code: res.kind === "ok" ? "no_rows" : res.code });
      return null;
    }
    for (const r of res.body.rows as Array<Record<string, unknown>>) {
      if (!r || typeof r !== "object" || typeof r.cloud_id !== "string") continue;
      online.set(r.cloud_id, { hash: typeof r.content_hash === "string" ? r.content_hash : null, removed: r.removed === true });
    }
    after = typeof res.body.next_after === "string" ? res.body.next_after : null;
    if (!after) return online;
  }
  runner.log.warn("[CloudSync] File comparison stopped at the page limit", {});
  return null;
}

/** Runs the comparison when it is due and a record says bytes are online. Throws only the pass's own stops. */
export async function reconcileFiles(runner: CloudSyncRunner, db: SqlDb, pinned: SessionUser, installId: string): Promise<void> {
  const { projectRef } = runner.deps;
  let before: ReturnType<typeof filesDb.readFileReconcileMarker> = null;
  try {
    before = filesDb.readFileReconcileMarker(db, projectRef, pinned.userId);
    if (!filesDb.fileReconcileDue(before, runner.now())) return;
    const records = filesDb.savedFileRecords(db, projectRef, pinned.userId);
    if (records.length === 0) return;
    const online = await listFiles(runner, pinned, installId);
    if (!online) {
      filesDb.recordFileReconcileFailure(db, projectRef, pinned.userId, before, runner.now());
      return;
    }
    runner.guard(pinned);
    const marks: Array<{ record: filesDb.SavedFileRecord; rowOnline: boolean }> = [];
    for (const record of records) {
      const row = record.cloudId ? online.get(record.cloudId) : undefined;
      if (row && !row.removed && row.hash === record.hash) continue;
      marks.push({ record, rowOnline: !!row && !row.removed });
    }
    const written = filesDb.applyFileReconcile(db, projectRef, pinned.userId, before, marks, runner.now());
    if (written && marks.length > 0) runner.log.info("[CloudSync] Files to check again", { count: marks.length });
  } catch (error) {
    if (error instanceof StopPass) throw error;
    runner.log.warn("[CloudSync] File comparison failed", { class: (error instanceof Error ? error.name : typeof error).slice(0, 64) });
    try {
      filesDb.recordFileReconcileFailure(db, projectRef, pinned.userId, before, runner.now()); // its wait, not a list every pass
    } catch {
      /* the database cannot be written: the next pass tries again */
    }
  }
}
