/**
 * A recording stand-in for '@sentry/nextjs' (BACKLOG-4268 driver tests). Nothing is sent anywhere.
 * `answer` decides what the transport "answered" for each captured event: a response object (delivered to every
 * afterSendEvent listener on a later microtask), or null (never answered, as when beforeSend drops the event).
 * The real SDK's behaviour (afterSendEvent per status, flush always true) is measured in alert-ack.test.ts.
 */

export interface Captured {
  id: string;
  message: string;
  ctx: Record<string, unknown>;
}

type Listener = (event: { event_id?: string }, response: { statusCode?: number }) => void;

export interface SentryFake {
  events: Captured[];
  exceptions: unknown[][];
  breadcrumbs: unknown[];
  dsn: boolean;
  answer: (c: Captured) => { statusCode?: number } | null;
  listeners: Set<Listener>;
  flushes: number;
  flush: () => Promise<boolean>;
  captureThrows: boolean;
  reset(): void;
  module: Record<string, unknown>;
}

let n = 0;

export function makeSentryFake(): SentryFake {
  const f: SentryFake = {
    events: [],
    exceptions: [],
    breadcrumbs: [],
    dsn: true,
    answer: () => ({ statusCode: 200 }),
    listeners: new Set(),
    flushes: 0,
    flush: async () => true,
    captureThrows: false,
    reset() {
      f.events = [];
      f.exceptions = [];
      f.breadcrumbs = [];
      f.dsn = true;
      f.answer = () => ({ statusCode: 200 });
      f.listeners = new Set();
      f.flushes = 0;
      f.flush = async () => true;
      f.captureThrows = false;
    },
    module: {},
  };
  f.module = {
    captureMessage: (message: string, ctx: Record<string, unknown>) => {
      if (f.captureThrows) throw new Error('sdk failure');
      n += 1;
      const id = `0000000000000000000000000000${String(n).padStart(4, '0')}`;
      const c = { id, message, ctx };
      f.events.push(c);
      const a = f.answer(c);
      if (a) void Promise.resolve().then(() => f.listeners.forEach((l) => l({ event_id: id }, a)));
      return id;
    },
    captureException: (...a: unknown[]) => void f.exceptions.push(a),
    addBreadcrumb: (b: unknown) => void f.breadcrumbs.push(b),
    getClient: () => ({
      getDsn: () => (f.dsn ? { host: 'sentry.invalid' } : undefined),
      on: (_hook: string, cb: Listener) => {
        f.listeners.add(cb);
        return () => void f.listeners.delete(cb);
      },
    }),
    flush: () => {
      f.flushes += 1;
      return f.flush();
    },
  };
  return f;
}
