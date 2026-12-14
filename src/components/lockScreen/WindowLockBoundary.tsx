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
 *
 * BACKLOG-4274 (L3b): the start waits for main's answer at most
 * LOCK_STATE_START_TIMEOUT_MS, then renders the app (a start is never held up
 * or refused because the answer was unknown). If main is in fact locked, the
 * app is replaced by the lock screen — the app tree unmounted — as soon as
 * either main's late answer says locked, or main pushes `lock:refused` (it
 * refused one of the app's requests). Neither can happen while main is not
 * locked.
 *
 * BACKLOG-4274 (L2a): on `lock:refused` the app is unmounted AT ONCE (the
 * plain loading screen the start uses) and main is asked again (same bound).
 * Locked -> the lock screen, with `signOutOnly` and the account name. A real
 * "not locked" answer is main's state -> the app is mounted again. No answer
 * (a failed call, or none in time) -> the lock screen, with Sign in.
 */
import { useEffect, useState } from "react";
import { LoadingScreen } from "../../appCore/state/machine/components/LoadingScreen";
import { windowLockService, type WindowLockView } from "../../services/windowLockService";
import { LockScreen } from "./LockScreen";

type BoundaryState =
  | { status: "checking" }
  | { status: "unlocked" }
  | { status: "opening-database" }
  | { status: "locked"; accountName?: string; signOutOnly?: boolean };

export function WindowLockBoundary({ children }: { children: React.ReactNode }): React.ReactElement {
  const [state, setState] = useState<BoundaryState>({ status: "checking" });

  useEffect(() => {
    let cancelled = false;
    let switching = false;
    let refusing = false;
    let unsubscribe: () => void = () => undefined;

    const showLockScreen = async (view: WindowLockView) => {
      if (cancelled || switching) return;
      switching = true;
      unsubscribe();
      setState({ status: "opening-database" });
      await windowLockService.openDatabaseForLockedStart();
      if (cancelled) return;
      setState({ status: "locked", accountName: view.account?.name, signOutOnly: view.signOutOnly === true });
    };

    const showApp = () => {
      setState({ status: "unlocked" });
      unsubscribe = windowLockService.onRefused(() => {
        void showAfterRefusal();
      });
    };

    // A refusal: take the app off screen at once, then ask main again.
    const showAfterRefusal = async () => {
      if (cancelled || switching || refusing) return;
      refusing = true;
      unsubscribe();
      setState({ status: "checking" });
      const reread = await windowLockService.readStateBounded();
      if (cancelled || switching) return;
      if (reread && !reread.locked) {
        refusing = false;
        showApp();
        return;
      }
      await showLockScreen(reread ?? { locked: true });
    };

    const run = async () => {
      const start = await windowLockService.getStartState();
      if (cancelled) return;
      if (start.view.locked) {
        await showLockScreen(start.view);
        return;
      }
      showApp();
      if (start.lateAnswer) {
        void start.lateAnswer.then((late) => {
          if (late.locked) void showLockScreen(late);
        });
      }
    };
    void run();
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, []);

  if (state.status === "unlocked") return <>{children}</>;
  if (state.status === "locked") return <LockScreen accountName={state.accountName} signOutOnly={state.signOutOnly} />;
  return <LoadingScreen phase={state.status === "checking" ? "checking-storage" : "initializing-db"} />;
}
