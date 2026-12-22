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
import { useAuth } from '@/components/providers/AuthProvider';
import { getViewerIsDecisionOwner } from '@/lib/pm-queries';
import type { ViewerOwner } from '@/lib/pm-decision-wording';

/**
 * The last good value, for one signed-in user id. A later mount starts from it, so the phrase
 * does not flicker after the first read and the sites do not each start empty. It is replaced by
 * every read, cleared by an error, and cleared when the signed-in user id changes or is gone.
 */
let cache: { userId: string; value: boolean } | null = null;

/** For tests. */
export function resetViewerOwnerCache(): void {
  cache = null;
}

function cachedFor(userId: string | null): ViewerOwner {
  if (!userId) {
    cache = null;
    return null;
  }
  if (!cache) return null;
  if (cache.userId !== userId) {
    cache = null;
    return null;
  }
  return cache.value;
}

export function useViewerIsDecisionOwner(enabled = true, routeKey = ''): ViewerOwner {
  const { user } = useAuth();
  const userId = user?.id ?? null;
  const [value, setValue] = useState<ViewerOwner>(() => cachedFor(userId));

  const load = useCallback(
    async (live: () => boolean) => {
      try {
        const r = await getViewerIsDecisionOwner();
        if (!live()) return;
        cache = userId && r !== null ? { userId, value: r } : null;
        setValue(r);
      } catch {
        if (!live()) return;
        cache = null;
        setValue(null);
      }
    },
    [userId]
  );

  useEffect(() => {
    // A different (or no) signed-in user: nothing known about this one yet.
    setValue(cachedFor(userId));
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
  }, [enabled, routeKey, load, userId]);

  return value;
}
