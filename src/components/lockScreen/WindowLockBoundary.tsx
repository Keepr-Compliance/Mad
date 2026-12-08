/**
 * BACKLOG-4274 (L3): the outermost piece of the window. Asks main once, at
 * start, whether the window is locked.
 *
 * - Not locked (or no answer): renders the app (`children`) as before.
 * - Locked: opens the database first (the key-store check, then the open —
 *   work that runs while locked needs it), then shows the lock screen. The
 *   app tree is never mounted, so a locked window holds no records.
 *
 * The lock never changes under a running document: main reloads the window
 * when it locks and when it unlocks, and this component asks again.
 */
import { useEffect, useState } from "react";
import { LoadingScreen } from "../../appCore/state/machine/components/LoadingScreen";
import { windowLockService } from "../../services/windowLockService";
import { LockScreen } from "./LockScreen";

type BoundaryState =
  | { status: "checking" }
  | { status: "unlocked" }
  | { status: "opening-database" }
  | { status: "locked"; accountName?: string };

export function WindowLockBoundary({ children }: { children: React.ReactNode }): React.ReactElement {
  const [state, setState] = useState<BoundaryState>({ status: "checking" });

  useEffect(() => {
    let cancelled = false;
    const run = async () => {
      const view = await windowLockService.getState();
      if (cancelled) return;
      if (!view.locked) {
        setState({ status: "unlocked" });
        return;
      }
      setState({ status: "opening-database" });
      await windowLockService.openDatabaseForLockedStart();
      if (cancelled) return;
      setState({ status: "locked", accountName: view.account?.name });
    };
    void run();
    return () => {
      cancelled = true;
    };
  }, []);

  if (state.status === "unlocked") return <>{children}</>;
  if (state.status === "locked") return <LockScreen accountName={state.accountName} />;
  return <LoadingScreen phase={state.status === "checking" ? "checking-storage" : "initializing-db"} />;
}
