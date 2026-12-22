'use client';

/**
 * Whether the signed-in viewer is a listed decision owner (BACKLOG-4292), for WORDING only
 * ("Waiting on you" vs "Waiting on the owner"). true / false / null (unknown: loading, an
 * error, or an answer that is not a boolean). It is never used to show, hide, disable or enable
 * a control: the answer guard in the database is the only authority, and the value may be stale.
 *
 * Read once per mount, per route change and when the window regains focus (modelled on
 * useDecisionsWaitingCount). No polling.
 */

import { useCallback, useEffect, useState } from 'react';
import { getViewerIsDecisionOwner } from '@/lib/pm-queries';
import type { ViewerOwner } from '@/lib/pm-decision-wording';

export function useViewerIsDecisionOwner(enabled = true, routeKey = ''): ViewerOwner {
  const [value, setValue] = useState<ViewerOwner>(null);

  const load = useCallback(async (live: () => boolean) => {
    try {
      const r = await getViewerIsDecisionOwner();
      if (live()) setValue(r);
    } catch {
      if (live()) setValue(null);
    }
  }, []);

  useEffect(() => {
    if (!enabled) {
      setValue(null);
      return;
    }
    let alive = true;
    const live = () => alive;
    load(live);
    const refresh = () => load(live);
    window.addEventListener('focus', refresh);
    return () => {
      alive = false;
      window.removeEventListener('focus', refresh);
    };
  }, [enabled, routeKey, load]);

  return value;
}
