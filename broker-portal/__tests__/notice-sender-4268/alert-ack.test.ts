/**
 * @jest-environment node
 *
 * BACKLOG-4268 PR-2, C-ACK-TRANSPORT: a give-up counts as alerted only when the REAL Sentry SDK's transport answered
 * 2xx for that exact event, with a DSN set. Re-measured here with @sentry/nextjs (the portal's own copy, version
 * pinned below) and a fake transport built with @sentry/core createTransport: no real DSN, no network (the DSN host
 * is under .invalid, default integrations are off, and a socket trap fails the suite on any connection attempt).
 *
 * Each case loads a fresh SDK: @sentry/nextjs keeps its client on globalThis.__SENTRY__ and ignores a second init,
 * so the carrier is deleted and the modules are loaded in jest.isolateModules.
 *
 * Measured with the planner's table (plan rev 3 §C.9): flush() answers true in every case below, which is why the
 * acknowledgement never uses it.
 */

import net from 'node:net';
import type { GiveUpGroup } from '@/lib/aiApps/noticeAlert';

const DSN = 'https://public@o0.ingest.sentry.invalid/1';
const G1: GiveUpGroup = { kind: 'connect', code: 'attempts', ids: ['00000000-0000-4000-8000-0000426899a1'] }; // pii-allow-uuid: invented fixture id
const G2: GiveUpGroup = { kind: 'move', code: 'no_address', ids: ['00000000-0000-4000-8000-0000426899b2'] }; // pii-allow-uuid: invented fixture id
const CONFIRM_MS = 300;

type Answer = number | 'throw';
interface Loaded {
  Sentry: typeof import('@sentry/nextjs');
  alert: typeof import('@/lib/aiApps/noticeAlert');
  requests: number;
  offCalls: number;
}

/** A fresh SDK whose transport answers `answers` in order (the last one repeats). */
function load(answers: Answer[], opts: { dsn?: string; beforeSend?: (e: { event_id?: string; message?: string }) => unknown } = {}): Loaded {
  delete (globalThis as { __SENTRY__?: unknown }).__SENTRY__;
  const out = { requests: 0, offCalls: 0 } as Loaded;
  jest.isolateModules(() => {
    out.Sentry = require('@sentry/nextjs');
    out.alert = require('@/lib/aiApps/noticeAlert');
    const core = require('@sentry/core');
    out.Sentry.init({
      dsn: opts.dsn,
      defaultIntegrations: false,
      beforeSend: opts.beforeSend as never,
      transport: (o: unknown) =>
        core.createTransport(o, async () => {
          const a = answers[Math.min(out.requests, answers.length - 1)];
          out.requests += 1;
          if (a === 'throw') throw new Error('connect ECONNREFUSED');
          return { statusCode: a };
        }),
    });
    const client = out.Sentry.getClient()!;
    const on = client.on.bind(client);
    jest.spyOn(client, 'on').mockImplementation(((hook: string, cb: never) => {
      const off = on(hook as never, cb);
      return () => {
        out.offCalls += 1;
        off();
      };
    }) as never);
  });
  return out;
}

let connects = 0;
const realConnect = net.Socket.prototype.connect;

beforeAll(() => {
  delete process.env.SENTRY_DSN;
  delete process.env.NEXT_PUBLIC_SENTRY_DSN;
  net.Socket.prototype.connect = function trap(this: net.Socket) {
    connects += 1;
    throw new Error('net trap: no network in this suite');
  } as never;
});
afterAll(() => {
  net.Socket.prototype.connect = realConnect;
});
beforeEach(() => {
  for (const level of ['warn', 'error'] as const) jest.spyOn(console, level).mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

describe('the socket trap works (shown red once)', () => {
  it('a connection attempt throws and is counted', () => {
    const before = connects;
    expect(() => net.connect({ host: '192.0.2.1', port: 9 })).toThrow('net trap: no network in this suite');
    expect(connects).toBe(before + 1);
    connects = 0;
  });
});

describe('C-ACK-TRANSPORT: the six cases of plan rev 3 §C.9, with the real SDK', () => {
  it('the SDK is the portal one, 10.76.2', () => {
    const { Sentry } = load([200], { dsn: DSN });
    expect(Sentry.SDK_VERSION).toBe('10.76.2');
  });

  it.each([
    ['200', [200] as Answer[], {}, [G1]],
    ['429', [429] as Answer[], {}, []],
    ['500', [500] as Answer[], {}, []],
    ['connection refused (the transport throws)', ['throw'] as Answer[], {}, []],
    ['beforeSend drops the event', [200] as Answer[], { beforeSend: () => null }, []],
  ])('%s -> acknowledged: %j', async (_l, answers, extra, want) => {
    const l = load(answers, { dsn: DSN, ...extra });
    const got = await l.alert.sendGiveUpAlerts([G1], 'run-1', CONFIRM_MS);
    expect(got).toEqual(want);
    expect(await l.Sentry.flush(500)).toBe(true);
    expect(connects).toBe(0);
  });

  it('no DSN -> nothing acknowledged, even though the transport would answer 200', async () => {
    const l = load([200], {});
    expect(l.Sentry.getClient()?.getDsn()).toBeUndefined();
    expect(await l.alert.sendGiveUpAlerts([G1], 'run-1', CONFIRM_MS)).toEqual([]);
    expect(await l.Sentry.flush(500)).toBe(true);
  });
});

describe("the portal's own server Sentry options (sentry.server.config.ts beforeSend scrubber)", () => {
  /** The options sentry.server.config.ts passes to init, captured without initialising anything. */
  function portalOptions(): Record<string, unknown> {
    let captured: Record<string, unknown> = {};
    jest.isolateModules(() => {
      jest.doMock('@sentry/nextjs', () => ({ ...jest.requireActual('@sentry/nextjs'), init: (o: Record<string, unknown>) => (captured = o) }));
      require('../../sentry.server.config');
      jest.dontMock('@sentry/nextjs');
    });
    return captured;
  }

  it('the fatal give-up event survives the portal scrubber and a 200 acknowledges it', async () => {
    const opts = portalOptions();
    expect(typeof opts.beforeSend).toBe('function');
    const kept: unknown[] = [];
    const l = load([200], {
      dsn: DSN,
      beforeSend: (e) => {
        const out = (opts.beforeSend as (x: unknown, h: unknown) => unknown)(e, {});
        kept.push(out);
        return out;
      },
    });
    expect(await l.alert.sendGiveUpAlerts([G1], 'run-1', CONFIRM_MS)).toEqual([G1]);
    expect(kept).toHaveLength(1);
    expect(kept[0]).not.toBeNull();
  });
});

describe('matching event_id', () => {
  it('two groups, 200 then 429 -> exactly the first group', async () => {
    const l = load([200, 429], { dsn: DSN });
    expect(await l.alert.sendGiveUpAlerts([G1, G2], 'run-1', CONFIRM_MS)).toEqual([G1]);
    expect(l.requests).toBe(2);
  });

  it('an unrelated event answered 2xx during the wait does not acknowledge ours', async () => {
    const l = load([200], { dsn: DSN, beforeSend: (e) => (e.message?.startsWith('security notice gave up') ? null : e) });
    const p = l.alert.sendGiveUpAlerts([G1], 'run-1', CONFIRM_MS);
    l.Sentry.captureMessage('something else entirely');
    expect(await p).toEqual([]);
    expect(l.requests).toBe(1);
  });

  it('the event is fatal, fingerprinted (gave_up, kind, code, run), and carries a count only', async () => {
    const seen: Array<Record<string, unknown>> = [];
    const l = load([200], { dsn: DSN, beforeSend: (e) => (seen.push(e as Record<string, unknown>), e) });
    await l.alert.sendGiveUpAlerts([G1], 'run-1', CONFIRM_MS);
    expect(seen).toHaveLength(1);
    expect([seen[0].level, seen[0].fingerprint, seen[0].extra, seen[0].tags]).toEqual([
      'fatal',
      ['security_notice_gave_up', 'connect', 'attempts', 'run-1'],
      { count: 1 },
      { notice_signal: 'gave_up', notice_kind: 'connect', notice_code: 'attempts' },
    ]);
    expect(JSON.stringify(seen[0])).not.toContain(G1.ids[0]);
  });

  it('the listener is removed when the wait ends (answered or not)', async () => {
    const a = load([200], { dsn: DSN });
    await a.alert.sendGiveUpAlerts([G1], 'run-1', CONFIRM_MS);
    expect(a.offCalls).toBe(1);
    const b = load([200], { dsn: DSN, beforeSend: () => null });
    await b.alert.sendGiveUpAlerts([G1], 'run-1', CONFIRM_MS);
    expect(b.offCalls).toBe(1);
  });
});
