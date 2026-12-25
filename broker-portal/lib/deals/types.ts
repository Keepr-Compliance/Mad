/**
 * My deals (BACKLOG-4295): the shared types, in a file that imports nothing, so the nav entry (Sidebar, layout) and
 * the wording module can name them without reaching lib/deals/webReads.ts (and through it the session-cookie and
 * support-session modules) in their import graph.
 */

/** What a page can show instead of data. invalid_input reads as not_found; too_large, timeout and no answer as error. */
export type WebRefusal = 'not_signed_in' | 'impersonating' | 'not_entitled' | 'rate_limited' | 'not_found' | 'busy' | 'error';

export interface RpcClient {
  rpc: (fn: string, args: Record<string, unknown>) => PromiseLike<{ data: unknown; error: unknown }>;
}
