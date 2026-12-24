'use client';

/**
 * My deals (BACKLOG-4295): re-reads the page on focus and every 60 s, the way hooks/useNewerVersionPoll.ts listens.
 * No cache and no optimistic state: router.refresh() re-runs the server page, which reads the database again.
 * Single flight: a refresh never starts while one is running (focus and visibilitychange fire together, and two
 * reads at once would answer `busy`); a hidden tab is not refreshed.
 */

import { useEffect, useRef, useTransition } from 'react';
import { useRouter } from 'next/navigation';

export const DEALS_POLL_MS = 60_000;
/** Coming back to the window refreshes at most this often: one refresh can be several reads. */
export const DEALS_FOCUS_FLOOR_MS = 15_000;

export function DealsAutoRefresh() {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const running = useRef(false);
  const last = useRef(0);
  running.current = pending;

  useEffect(() => {
    const refresh = () => {
      if (running.current || document.visibilityState === 'hidden') return;
      running.current = true;
      last.current = Date.now();
      startTransition(() => router.refresh());
    };
    const onReturn = () => {
      if (Date.now() - last.current >= DEALS_FOCUS_FLOOR_MS) refresh();
    };
    const timer = setInterval(refresh, DEALS_POLL_MS);
    window.addEventListener('focus', onReturn);
    document.addEventListener('visibilitychange', onReturn);
    return () => {
      clearInterval(timer);
      window.removeEventListener('focus', onReturn);
      document.removeEventListener('visibilitychange', onReturn);
    };
  }, [router]);

  return null;
}
