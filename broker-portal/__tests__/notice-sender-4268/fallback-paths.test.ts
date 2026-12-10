/**
 * @jest-environment node
 *
 * BACKLOG-4268 PR-2, review condition C1: only a MISSING give-up list function (PGRST202/42883) selects the old
 * behaviour (generic e-mail queue). A list call that times out, throws or answers an invalid shape keeps the new
 * behaviour: a transient send failure is recorded as done('due', 'send_failed') and enqueueEmail is never called.
 * The wrong build this catches: "anything wrong with the list -> old mode", which on a slow database would park
 * transiently failed notices in the daily queue as 'queued' for good.
 *
 * The real sendEmail runs (its Graph SDK replaced, answering 503); enqueueEmail is a mock; the database is the fake of
 * ./fixtures.ts; fake timers drive the list timeout.
 */

import { ADDRESS_A, BASE, FN, ID, MIN, USER_A, makeFakeDb, missingFunction, never, userAnswer, type FakeDb } from './fixtures';
import { makeSentryFake } from './sentryFake';

let db: FakeDb;
const mockSentry = makeSentryFake();
const mockPost = jest.fn();
const mockEnqueue = jest.fn();

jest.mock('@/lib/supabase/service', () => ({ createServiceClient: () => db.service }));
jest.mock('@azure/identity', () => ({ ClientSecretCredential: jest.fn() }));
jest.mock('@microsoft/microsoft-graph-client', () => ({
  Client: { initWithMiddleware: () => ({ api: () => ({ post: (...a: unknown[]) => mockPost(...a) }) }) },
}));
jest.mock('@microsoft/microsoft-graph-client/authProviders/azureTokenCredentials', () => ({ TokenCredentialAuthenticationProvider: jest.fn() }));
jest.mock('@/lib/email/queue', () => ({ enqueueEmail: (...a: unknown[]) => mockEnqueue(...a) }));
jest.mock('@sentry/nextjs', () => {
  const call = (k: string) => (...a: unknown[]) => (mockSentry.module[k] as (...x: unknown[]) => unknown)(...a);
  return { captureMessage: call('captureMessage'), captureException: call('captureException'), addBreadcrumb: call('addBreadcrumb'), getClient: call('getClient'), flush: call('flush') };
});

import { GET } from '@/app/api/cron/ai-app-notices/route';

const SECRET = 'cron-secret-value';

async function run(): Promise<void> {
  let done = false;
  const p = GET(new Request('https://x/api/cron/ai-app-notices', { headers: { authorization: `Bearer ${SECRET}` } })).then(() => {
    done = true;
  });
  for (let i = 0; i < 2400 && !done; i += 1) await jest.advanceTimersByTimeAsync(50);
  if (!done) throw new Error('run did not settle');
  await p;
}

const doneCalls = () => db.calls.filter((c) => c.fn === FN.done.connect).map((c) => c.args);

beforeEach(() => {
  jest.useFakeTimers({ now: BASE });
  db = makeFakeDb();
  Object.defineProperty(db, 'now', { get: () => Date.now(), set: () => {}, configurable: true });
  db.users[USER_A] = userAnswer(ADDRESS_A);
  db.add('connect', ID.c1, USER_A, BASE - MIN);
  mockSentry.reset();
  mockPost.mockReset();
  mockPost.mockRejectedValue(Object.assign(new Error('HTTP 503'), { statusCode: 503 }));
  mockEnqueue.mockReset();
  mockEnqueue.mockResolvedValue(true);
  process.env.CRON_SECRET = SECRET;
  process.env.EMAIL_SENDER_ADDRESS = 'sender@example.test';
  for (const k of ['AZURE_TENANT_ID', 'AZURE_CLIENT_ID', 'AZURE_CLIENT_SECRET']) process.env[k] = 'set-for-test';
  for (const level of ['log', 'info', 'warn', 'error'] as const) jest.spyOn(console, level).mockImplementation(() => {});
});

afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

const NEW_BEHAVIOUR = [{ p_id: ID.c1, p_attempts: 1, p_status: 'due', p_error: 'send_failed' }];

describe('C1: a list problem other than a missing function keeps the new behaviour', () => {
  it('the list call times out -> done(due, send_failed), enqueueEmail never called', async () => {
    db.override[FN.list] = never;
    await run();
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockEnqueue).not.toHaveBeenCalled();
    expect(doneCalls()).toEqual(NEW_BEHAVIOUR);
  });

  it('the list call throws -> done(due, send_failed), enqueueEmail never called', async () => {
    db.override[FN.list] = () => {
      throw new Error('fetch failed');
    };
    await run();
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockEnqueue).not.toHaveBeenCalled();
    expect(doneCalls()).toEqual(NEW_BEHAVIOUR);
  });

  it('the list answers an invalid shape -> done(due, send_failed), enqueueEmail never called', async () => {
    db.override[FN.list] = () => ({ data: { connect: [], move: [] }, error: null });
    await run();
    expect(mockPost).toHaveBeenCalledTimes(1);
    expect(mockEnqueue).not.toHaveBeenCalled();
    expect(doneCalls()).toEqual(NEW_BEHAVIOUR);
  });

  it('control: a missing list function -> old behaviour, the send is enqueued and recorded queued', async () => {
    db.override[FN.list] = () => ({ data: null, error: missingFunction(FN.list) });
    await run();
    expect(mockEnqueue).toHaveBeenCalledTimes(1);
    expect(doneCalls()).toEqual([{ p_id: ID.c1, p_attempts: 1, p_status: 'queued', p_error: null }]);
  });
});
