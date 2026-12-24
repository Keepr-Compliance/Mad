'use client';

/**
 * The sidebar's "waiting on you" count (BACKLOG-4292): pm_decisions_waiting_count().open
 * on the signed-in browser client, modelled on useHasReports.
 *
 * Runs only when `enabled` (permissions loaded and PM view held). Refreshes when a
 * decision is written on this page (DECISIONS_CHANGED_EVENT), when the route changes
 * and when the window regains focus. Any error hides the count (null); it never shows
 * a stale or guessed number.
 */

import { useCallback, useEffect, useState } from 'react';
import { getDecisionsWaitingCount } from '@/lib/pm-queries';

/** Fired by useDecisionActions after any decision write. Defined here so the sidebar does not import a page module. */
export const DECISIONS_CHANGED_EVENT = 'pm-decisions-changed';

export function useDecisionsWaitingCount(enabled: boolean, routeKey: string): number | null {
  const [count, setCount] = useState<number | null>(null);

  const load = useCallback(async (live: () => boolean) => {
    try {
      const r = await getDecisionsWaitingCount();
      if (live()) setCount(r.open);
    } catch {
      if (live()) setCount(null);
    }
  }, []);

  useEffect(() => {
    if (!enabled) {
      setCount(null);
      return;
    }
    let alive = true;
    const live = () => alive;
    load(live);
    const refresh = () => load(live);
    window.addEventListener(DECISIONS_CHANGED_EVENT, refresh);
    window.addEventListener('focus', refresh);
    return () => {
      alive = false;
      window.removeEventListener(DECISIONS_CHANGED_EVENT, refresh);
      window.removeEventListener('focus', refresh);
    };
  }, [enabled, routeKey, load]);

  return count;
}
