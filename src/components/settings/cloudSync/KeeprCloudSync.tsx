/**
 * Settings › Keepr Cloud: when this computer last synced, and "Sync now" — BACKLOG-4274.
 * Not shown while Keepr Cloud is off or turning off. Where no pass can run, one sentence says why.
 */
import React from "react";
import { relativeAgo } from "../../../appCore/shell/syncPillState";
import type { CloudSyncCannotSyncReason, CloudSyncNowResult, CloudSyncStatus } from "../../../../electron/types/ipc/window-api-cloud-sync";
import { KEEPR_CLOUD_COPY as C } from "./keeprCloudCopy";
import { useKeeprCloudSync } from "./useKeeprCloudSync";

/** No sentence where the section itself says it: the switch, or "Paused — Keepr will try again soon" above the row. */
const CANNOT_SYNC_LINE: Readonly<Record<CloudSyncCannotSyncReason, string | null>> = {
  ...C.cannotSync,
  off: null,
  turning_off: null,
  other_account: null,
};

/** The two processes' clocks can differ slightly; a time further ahead than this means the clock was set back. */
const CLOCK_TOLERANCE_MS = 60_000;

/** "Synced 8 minutes ago"; no time, or one ahead of the clock, reads "Not synced yet". */
export function syncedLabel(lastSyncedAt: string | null, now: number): string {
  const at = lastSyncedAt === null ? NaN : Date.parse(lastSyncedAt);
  return Number.isNaN(at) || at - now > CLOCK_TOLERANCE_MS ? C.notSyncedYet : C.synced(relativeAgo(at, now));
}

function resultLine(result: CloudSyncNowResult | null): string | null {
  if (result?.state === "failed") return C.syncFailed;
  if (result?.state === "cannot_run") return CANNOT_SYNC_LINE[result.reason];
  return null;
}

export function KeeprCloudSync({
  status,
  busy,
  onEnded,
}: {
  status: CloudSyncStatus;
  /** Another action of the section is running. */
  busy: boolean;
  /** Reads the section again after a sync. */
  onEnded: () => Promise<void> | void;
}): React.ReactElement {
  const sync = useKeeprCloudSync(status, busy, onEnded);
  const line = resultLine(sync.result);
  return (
    <div className="flex items-center justify-between gap-4 rounded-lg border border-[#E6E4DF] bg-white px-5 py-4" data-testid="cloud-sync-row">
      <div className="flex flex-col gap-0.5">
        {sync.read && (
          <span className="text-[13px] text-gray-700" data-testid="cloud-last-synced">
            {syncedLabel(sync.lastSyncedAt, sync.now)}
          </span>
        )}
        <span role="status" className="text-[13px] text-gray-700" data-testid="cloud-sync-result">
          {line}
        </span>
      </div>
      <button
        type="button"
        className="inline-flex h-9 flex-none items-center rounded-md border border-gray-300 bg-white px-4 text-sm font-semibold text-gray-700 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
        disabled={busy || sync.syncing || sync.waiting}
        onClick={() => void sync.syncNow()}
      >
        {sync.syncing ? C.syncing : C.syncNow}
      </button>
    </div>
  );
}
