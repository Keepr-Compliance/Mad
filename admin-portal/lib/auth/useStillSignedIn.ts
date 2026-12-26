'use client';

/** True once the browser is known to hold a session; asked only when `ask` is true. BACKLOG-4303. */

import { useEffect, useState } from 'react';

export function useStillSignedIn(ask: boolean): boolean {
  const [signedIn, setSignedIn] = useState(false);
  useEffect(() => {
    if (!ask) return;
    let live = true;
    const check = async () => {
      try {
        const { createClient } = await import('@/lib/supabase/client');
        const { data } = await createClient().auth.getUser();
        if (live) setSignedIn(data.user !== null);
      } catch {
        // Not known: the page stays as it is for a signed-out person.
      }
    };
    void check();
    return () => {
      live = false;
    };
  }, [ask]);
  return ask && signedIn;
}
