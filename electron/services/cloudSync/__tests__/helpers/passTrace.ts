/**
 * BACKLOG-4294: one ordered log of what a pass does: each server call and each call into the local database modules
 * named in LOCAL, in the order they happen. The names are the modules' own exports, so the log does not depend on
 * which cloudSync file makes the call.
 */
import type { FakeServer } from "./fakeServer";
import * as store from "../../../db/cloudSyncDbService";
import * as todoStore from "../../../db/cloudSyncTodoDbService";
import * as archive from "../../../db/cloudSyncDealArchive";
import * as messagesDb from "../../../db/cloudSyncMessagesDb";

const LOCAL: Array<[object, string[]]> = [
  [store, ["otherProjectInUse", "movePending", "settleMovePending", "dropOwedTurnOff", "clearTurnOffOwed", "disableForUser", "preparePass", "lastReconcile", "applyReconcile", "selectDueDirty", "recordDealSynced", "countDealsWaitingToRetry"]],
  [todoStore, ["installRemovedAt", "clearInstallRemoved", "recordInstallRemoved"]],
  [archive, ["listOwedDealPurges", "settleDealPurge"]],
  [messagesDb, ["applyMessagesUploadSwitch", "readReconcileMarker", "recordReconcileWaiting", "applyMessageReconcile", "deleteReconcileMarker"]],
];

/** Starts logging. Server calls read `cloud_x` or `cloud_x(kind)`, local calls `db.name`. Undo with jest.restoreAllMocks. */
export function tracePass(server: FakeServer): string[] {
  const log: string[] = [];
  const push = server.calls.push.bind(server.calls);
  server.calls.push = (...calls) => {
    for (const c of calls) log.push(typeof c.args.p_kind === "string" ? `${c.fn}(${c.args.p_kind})` : c.fn);
    return push(...calls);
  };
  for (const [mod, names] of LOCAL) {
    for (const name of names) {
      const m = mod as Record<string, (...a: unknown[]) => unknown>;
      const real = m[name];
      jest.spyOn(m, name).mockImplementation((...a: unknown[]) => {
        log.push(`db.${name}`);
        return real(...a);
      });
    }
  }
  return log;
}
