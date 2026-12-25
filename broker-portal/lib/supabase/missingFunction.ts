/**
 * Whether an rpc() error means "this database does not have that function".
 *
 * PostgREST answers PGRST202 (HTTP 404) when the function and argument names
 * are not in its schema cache, before anything runs: src/PostgREST/Error.hs,
 * `code NoRpc{} = "PGRST202"` (the same in v12, v13 and v14). An error raised
 * while a function runs carries its own SQLSTATE, 42883 included, so only this
 * code counts. The message is not read.
 *
 * Wrong argument names give the same code, so the callers' argument names are
 * pinned to the migrations in __tests__/brokerage-groups-4293.
 */
export const MISSING_FUNCTION_CODE = 'PGRST202';

export function isMissingFunction(error: unknown): boolean {
  return (error as { code?: unknown } | null)?.code === MISSING_FUNCTION_CODE;
}
