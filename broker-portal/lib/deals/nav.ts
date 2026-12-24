/**
 * BACKLOG-4295: is the My deals entry shown? Asks cloud_autosave_entitled() (migration 20261112190000, EXECUTE
 * authenticated) with the caller's session client: true only on a plain `true` answer. Any error, or any other
 * answer, hides the entry (fail closed). Presentation only: the pages read through the web_* functions, which refuse
 * on their own.
 */

import type { RpcClient } from '@/lib/deals/webReads';

export async function myDealsNavVisible(client: RpcClient): Promise<boolean> {
  try {
    const { data, error } = await client.rpc('cloud_autosave_entitled', {});
    return !error && data === true;
  } catch {
    return false;
  }
}
