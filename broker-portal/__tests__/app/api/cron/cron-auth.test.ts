/**
 * @jest-environment node
 *
 * Cron route authorization (BACKLOG-3928).
 *
 * Every scheduled route must refuse every request when CRON_SECRET is not
 * configured, and otherwise accept only `Bearer <CRON_SECRET>`.
 */

import { existsSync, readdirSync } from 'node:fs';
import path from 'node:path';

const mockDrain = jest.fn();
const mockLimit = jest.fn();
const mockRpc = jest.fn();
const mockLookup = jest.fn();

jest.mock('@/lib/email/queue', () => ({
  drainEmailQueue: (...args: unknown[]) => mockDrain(...args),
}));

jest.mock('@/lib/domain/doh', () => ({
  lookupClaimTxt: (...args: unknown[]) => mockLookup(...args),
}));

jest.mock('@/lib/supabase/service', () => {
  // payment-reconcile filters on status and stripe_mode (BACKLOG-3845), so eq chains.
  const filter: Record<string, unknown> = {};
  filter.eq = () => filter;
  filter.lt = () => ({
    limit: (...args: unknown[]) => mockLimit(...args),
  });
  return {
    createServiceClient: () => ({
      from: () => ({
        select: () => filter,
      }),
      // BACKLOG-3962: domain-recheck and domain-capture-switch start with rpc.
      rpc: (...args: unknown[]) => mockRpc(...args),
    }),
  };
});

jest.mock('@/lib/billing/mode', () => ({
  currentStripeMode: () => 'test',
}));

jest.mock('@/lib/stripe', () => ({
  getStripe: () => ({}),
}));

jest.mock('@/lib/payments/fulfillment', () => ({
  fulfillPaidUnlock: jest.fn(),
  emitPaymentSucceeded: jest.fn(),
}));

import { GET as emailRetry } from '../../../../app/api/cron/email-retry/route';
import { GET as paymentReconcile } from '../../../../app/api/cron/payment-reconcile/route';
import { GET as domainRecheck } from '../../../../app/api/cron/domain-recheck/route';
import { GET as domainCaptureSwitch } from '../../../../app/api/cron/domain-capture-switch/route';
import { GET as aiAppNotices } from '../../../../app/api/cron/ai-app-notices/route';
import { GET as cloudNotices } from '../../../../app/api/cron/cloud-notices/route';
import { GET as aiConnectionNotices } from '../../../../app/api/cron/ai-connection-notices/route';
import { GET as aiDisconnectNotices } from '../../../../app/api/cron/ai-disconnect-notices/route';
import { isAuthorizedCronRequest } from '../../../../lib/auth/cronAuth';

const ORIGINAL = process.env.CRON_SECRET;
const CRON_DIR = path.resolve(__dirname, '../../../../app/api/cron');
const HTTP_METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'];

function req(auth?: string): Request {
  return new Request('https://x/api/cron/test', {
    method: 'GET',
    headers: auth !== undefined ? { authorization: auth } : {},
  });
}

beforeEach(() => {
  jest.clearAllMocks();
  mockDrain.mockResolvedValue({ scanned: 0, sent: 0, retryScheduled: 0, deadLettered: 0 });
  mockLimit.mockResolvedValue({ data: [], error: null });
  mockRpc.mockResolvedValue({ data: [], error: null });
  mockLookup.mockResolvedValue({ resolverOk: true, answers: [] });
});

afterAll(() => {
  if (ORIGINAL === undefined) delete process.env.CRON_SECRET;
  else process.env.CRON_SECRET = ORIGINAL;
});

const routes: Array<[string, (r: Request) => Promise<Response>, () => jest.Mock, number]> = [
  ['email-retry', emailRetry, () => mockDrain, 1],
  ['payment-reconcile', paymentReconcile, () => mockLimit, 1],
  ['domain-recheck', domainRecheck, () => mockRpc, 1],
  ['domain-capture-switch', domainCaptureSwitch, () => mockRpc, 1],
  // BACKLOG-4263 PR-10.8: the ai_app_notice_claim rpc; BACKLOG-4268: after the security_notice_gave_up_list rpc.
  ['ai-app-notices', aiAppNotices, () => mockRpc, 2],
  // BACKLOG-4263 K9: the cloud_computer_move_notice_claim rpc; BACKLOG-4268: after the security_notice_gave_up_list rpc.
  ['cloud-notices', cloudNotices, () => mockRpc, 2],
  // BACKLOG-4297: the org_ai_connection_notice_claim rpc, after the org_ai_connection_notice_gave_up_list rpc.
  ['ai-connection-notices', aiConnectionNotices, () => mockRpc, 2],
  // BACKLOG-4305: the org_ai_disconnect_notice_claim rpc, after the org_ai_disconnect_notice_gave_up_list rpc.
  ['ai-disconnect-notices', aiDisconnectNotices, () => mockRpc, 2],
];

describe.each(routes)('GET /api/cron/%s authorization', (_name, GET, work, calls) => {
  describe('secret not configured', () => {
    beforeEach(() => {
      delete process.env.CRON_SECRET;
    });

    it('refuses a request with no header', async () => {
      const res = await GET(req());
      expect(res.status).toBe(401);
      expect(work()).not.toHaveBeenCalled();
    });

    it('refuses when the cron secret is not configured', async () => {
      const res = await GET(req(`Bearer ${process.env.CRON_SECRET}`));
      expect(res.status).toBe(401);
      expect(work()).not.toHaveBeenCalled();
    });

    it('refuses an empty secret with an empty bearer', async () => {
      process.env.CRON_SECRET = '';
      const res = await GET(req('Bearer '));
      expect(res.status).toBe(401);
      expect(work()).not.toHaveBeenCalled();
    });
  });

  describe('secret configured', () => {
    beforeEach(() => {
      process.env.CRON_SECRET = 'cron-secret-value';
    });

    it('refuses a request with no header', async () => {
      const res = await GET(req());
      expect(res.status).toBe(401);
      expect(work()).not.toHaveBeenCalled();
    });

    it('refuses a wrong secret (same length and different length)', async () => {
      expect((await GET(req('Bearer cron-secret-valuX'))).status).toBe(401);
      expect((await GET(req('Bearer wrong'))).status).toBe(401);
      expect((await GET(req('cron-secret-value'))).status).toBe(401);
      expect(work()).not.toHaveBeenCalled();
    });

    it('accepts the configured secret and runs the job', async () => {
      const res = await GET(req('Bearer cron-secret-value'));
      expect(res.status).toBe(200);
      expect(work()).toHaveBeenCalledTimes(calls);
    });
  });
});

it('every cron route exports GET and no other method', () => {
  const names = readdirSync(CRON_DIR).filter((name) => existsSync(path.join(CRON_DIR, name, 'route.ts')));
  const exported = Object.fromEntries(
    names.map((name) => {
      const route = jest.requireActual<Record<string, unknown>>(path.join(CRON_DIR, name, 'route.ts'));
      return [name, HTTP_METHODS.filter((method) => method in route)];
    })
  );
  expect(exported).toEqual(Object.fromEntries(routes.map(([name]) => [name, ['GET']])));
});

describe('isAuthorizedCronRequest', () => {
  it('is false for every header when the secret is unset or empty', () => {
    delete process.env.CRON_SECRET;
    const unsetHeader = `Bearer ${process.env.CRON_SECRET}`;
    const nullHeader = `Bearer ${String(null)}`;
    for (const secret of [undefined, '']) {
      for (const header of [null, '', 'Bearer ', unsetHeader, nullHeader]) {
        expect(isAuthorizedCronRequest(header, secret)).toBe(false);
      }
    }
  });

  it('is true only for the exact bearer value', () => {
    expect(isAuthorizedCronRequest('Bearer s3cret', 's3cret')).toBe(true);
    expect(isAuthorizedCronRequest('Bearer s3creT', 's3cret')).toBe(false);
    expect(isAuthorizedCronRequest('Bearer s3cret ', 's3cret')).toBe(false);
    expect(isAuthorizedCronRequest('bearer s3cret', 's3cret')).toBe(false);
    expect(isAuthorizedCronRequest(null, 's3cret')).toBe(false);
  });
});
