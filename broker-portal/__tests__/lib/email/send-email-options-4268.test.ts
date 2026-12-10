/**
 * @jest-environment node
 *
 * BACKLOG-4268: sendEmail's per-call options, as the security notice sender passes them
 * ({ durableQueue: false, reportToSentry: false, inRequestRetries: 0, timeoutMs }). Defaults (no options) are pinned
 * by send-email.test.ts and send-email-retry.test.ts. Graph, the service client, the queue and Sentry are mocked.
 */

const mockPost = jest.fn();
const mockEnqueue = jest.fn();
const mockInsert = jest.fn().mockResolvedValue({ error: null });
const mockBreadcrumb = jest.fn();
const mockException = jest.fn();

jest.mock('@/lib/email/graph-client', () => ({ getGraphClient: () => ({ api: () => ({ post: (...a: unknown[]) => mockPost(...a) }) }) }));
jest.mock('@/lib/supabase/service', () => ({ createServiceClient: () => ({ from: () => ({ insert: mockInsert }) }) }));
jest.mock('@/lib/email/queue', () => ({ enqueueEmail: (...a: unknown[]) => mockEnqueue(...a) }));
jest.mock('@/lib/email/retry', () => ({ ...jest.requireActual('@/lib/email/retry'), sleep: jest.fn().mockResolvedValue(undefined) }));
jest.mock('@sentry/nextjs', () => ({
  addBreadcrumb: (...a: unknown[]) => mockBreadcrumb(...a),
  captureException: (...a: unknown[]) => mockException(...a),
  captureMessage: jest.fn(),
}));

import { sendEmail } from '@/lib/email/send-email';

const TO = 'person@example.test';
const params = { to: TO, subject: 'A subject', html: '<p>x</p>', text: 'x', emailType: 'other' as const };
const NOTICE = { durableQueue: false, reportToSentry: false, inRequestRetries: 0, timeoutMs: 8_000 };
const httpErr = (statusCode: number) => Object.assign(new Error(`HTTP ${statusCode} for ${TO}`), { statusCode });

let logs: unknown[][];
beforeEach(() => {
  process.env.EMAIL_SENDER_ADDRESS = 'sender@example.test';
  mockPost.mockReset();
  mockEnqueue.mockReset().mockResolvedValue(true);
  mockInsert.mockClear();
  mockBreadcrumb.mockReset();
  mockException.mockReset();
  logs = [];
  jest.spyOn(console, 'error').mockImplementation((...a: unknown[]) => void logs.push(a));
});
afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

describe('the notice options', () => {
  it('a 503 -> one Graph call, failed with errorStatus 503, never enqueued', async () => {
    mockPost.mockRejectedValue(httpErr(503));
    const r = await sendEmail(params, NOTICE);
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockEnqueue).not.toHaveBeenCalled();
    expect(r).toEqual({ success: false, error: `HTTP 503 for ${TO}`, outcome: 'failed', errorStatus: 503 });
  });

  it('the same 503 without options -> three Graph calls and the generic queue (today)', async () => {
    mockPost.mockRejectedValue(httpErr(503));
    const r = await sendEmail(params);
    expect(mockPost).toHaveBeenCalledTimes(3);
    expect(mockEnqueue).toHaveBeenCalledTimes(1);
    expect(r.outcome).toBe('queued');
  });

  it('reportToSentry false -> no breadcrumb, no exception, a status-only console line', async () => {
    mockPost.mockRejectedValue(httpErr(429));
    await sendEmail(params, NOTICE);
    expect(mockBreadcrumb).not.toHaveBeenCalled();
    expect(mockException).not.toHaveBeenCalled();
    expect(logs).toEqual([['[Email] Graph API error sending email, status', 429]]);
  });

  it('reportToSentry default -> breadcrumb and exception as today', async () => {
    mockPost.mockRejectedValue(httpErr(400));
    await sendEmail(params);
    expect(mockBreadcrumb).toHaveBeenCalledTimes(1);
    expect(mockException).toHaveBeenCalledTimes(1);
  });

  it('timeoutMs -> a Graph call that never answers ends as a failure with no status at the limit', async () => {
    jest.useFakeTimers();
    mockPost.mockImplementation(() => new Promise(() => {}));
    let r: unknown;
    void sendEmail(params, NOTICE).then((x) => (r = x));
    await jest.advanceTimersByTimeAsync(7_999);
    expect(r).toBeUndefined();
    await jest.advanceTimersByTimeAsync(2);
    expect(r).toEqual({ success: false, error: 'Graph send timed out', outcome: 'failed', errorStatus: null });
    expect(mockEnqueue).not.toHaveBeenCalled();
  });

  it('a sent notice writes its delivery-log row as before', async () => {
    mockPost.mockResolvedValue(undefined);
    expect(await sendEmail(params, NOTICE)).toEqual({ success: true, outcome: 'sent' });
    expect(mockInsert).toHaveBeenCalledWith(expect.objectContaining({ status: 'sent', recipient_email: TO }));
  });
});
