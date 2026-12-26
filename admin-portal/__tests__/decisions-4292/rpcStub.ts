/**
 * Shared stub for '@/lib/supabase/client' in the BACKLOG-4292 tests: records every
 * rpc call (name + params) and answers from a per-test table. Errors are returned
 * as supabase-js returns them: `{ data: null, error: <plain object> }`.
 */

export type RpcAnswer = { data: unknown; error: unknown };
export type RpcHandler = (params: Record<string, unknown> | undefined) => RpcAnswer;

/** What `auth.getSession()` answers with; null = the client has no session. */
export const SIGNED_IN = { access_token: 'token-test' };

export const rpcState: {
  session: { access_token: string } | null;
  calls: Array<{ fn: string; params: Record<string, unknown> | undefined }>;
  handlers: Record<string, RpcHandler>;
} = { session: SIGNED_IN, calls: [], handlers: {} };

export function resetRpc(handlers: Record<string, RpcHandler> = {}) {
  rpcState.calls.length = 0;
  rpcState.session = SIGNED_IN;
  rpcState.handlers = handlers;
}

export const ok = (data: unknown): RpcHandler => () => ({ data, error: null });
export const fail = (error: unknown): RpcHandler => () => ({ data: null, error });

export function stubClient() {
  return {
    auth: { getSession: async () => ({ data: { session: rpcState.session }, error: null }) },
    rpc: async (fn: string, params?: Record<string, unknown>) => {
      rpcState.calls.push({ fn, params });
      // Ends an endless retry with a failing test instead of a hanging run.
      if (rpcState.calls.length > 300) return { data: null, error: { message: 'stub: more than 300 calls' } };
      const h = rpcState.handlers[fn];
      return h ? h(params) : { data: null, error: null };
    },
  };
}

export const callNames = () => rpcState.calls.map((c) => c.fn);
