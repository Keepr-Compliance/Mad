/**
 * BACKLOG-4300: a numeric limit and the switch that lifts it, shown as one row on the
 * plan page. Limit key -> unlimited key. A new pair is one line here.
 */
export const LIMIT_TO_UNLIMITED_KEY: Readonly<Record<string, string>> = {
  max_transaction_size: 'unlimited_transactions',
};
