/**
 * Shared stub for '@/lib/supabase/client' in the BACKLOG-4292 tests: records every
 * rpc call (name + params) and answers from a per-test table. Errors are returned
 * as supabase-js returns them: `{ data: null, error: <plain object> }`.
 */

export type RpcAnswer = { data: unknown; error: unknown };
export type RpcHandler = (params: Record<string, unknown> | undefined) => RpcAnswer;

export const rpcState: {
  calls: Array<{ fn: string; params: Record<string, unknown> | undefined }>;
  handlers: Record<string, RpcHandler>;
} = { calls: [], handlers: {} };

export function resetRpc(handlers: Record<string, RpcHandler> = {}) {
  rpcState.calls.length = 0;
  rpcState.handlers = handlers;
}

export const ok = (data: unknown): RpcHandler => () => ({ data, error: null });
export const fail = (error: unknown): RpcHandler => () => ({ data: null, error });

export function stubClient() {
  return {
    rpc: async (fn: string, params?: Record<string, unknown>) => {
      rpcState.calls.push({ fn, params });
      const h = rpcState.handlers[fn];
      return h ? h(params) : { data: null, error: null };
    },
  };
}

export const callNames = () => rpcState.calls.map((c) => c.fn);
