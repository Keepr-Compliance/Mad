/**
 * BACKLOG-4274 P4: the `$filter` + `$skip` path of `searchEmails` (the one every
 * precache round takes: no `query`, no `contactEmails`).
 *
 * Part 1 pins what EXISTING callers receive, byte for byte, for four response
 * shapes. The digests were recorded against the fetch code before the
 * "more available" report was added, and must not change with it.
 *
 * Response shapes: Graph's `GraphApiResponse` (`value`, `@odata.count`,
 * `@odata.nextLink`, outlookFetchService.ts:87-91); message objects follow
 * `graphMsg()` in outlookFetchService.pagination.test.ts.
 */
import { createHash } from "crypto";
import outlookFetchService from "../outlookFetchService";
import databaseService from "../databaseService";
import axios from "axios";

jest.mock("../databaseService");
jest.mock("../microsoftAuthService");
jest.mock("axios");
jest.mock("@sentry/electron/main", () => ({
  captureException: jest.fn(),
  captureMessage: jest.fn(),
  addBreadcrumb: jest.fn(),
}));

const mockDatabaseService = databaseService as jest.Mocked<typeof databaseService>;
const mockAxios = axios as jest.MockedFunction<typeof axios>;

const USER = "user-4274-outlook";
const TOKEN = {
  id: "token-4274",
  user_id: USER,
  provider: "microsoft" as const,
  purpose: "mailbox" as const,
  access_token: "test-access-token",
  refresh_token: "test-refresh-token",
  token_expires_at: "2099-01-01T00:00:00.000Z",
  connected_email_address: "agent@example.com",
  mailbox_connected: true,
  token_refresh_failed_count: 0,
  is_active: true,
  created_at: "2026-01-01T00:00:00.000Z",
  updated_at: "2026-01-01T00:00:00.000Z",
};

function graphMsg(id: string, minute: number) {
  const received = new Date(Date.UTC(2026, 6, 1, 12, 0, 0) - minute * 60_000).toISOString();
  return {
    id,
    conversationId: `conv-${id}`,
    subject: `Subject ${id}`,
    from: { emailAddress: { address: "sender@example.com", name: "Sender" } },
    toRecipients: [{ emailAddress: { address: "agent@example.com" } }],
    ccRecipients: [],
    bccRecipients: [],
    receivedDateTime: received,
    sentDateTime: received,
    hasAttachments: false,
    body: { content: "body", contentType: "text" },
    bodyPreview: "preview",
  };
}

const page = (n: number, from: number) => Array.from({ length: n }, (_, i) => graphMsg(`m-${from + i}`, from + i));
const skipOf = (url: string): number => Number(/\$skip=(\d+)/.exec(url)?.[1] ?? 0);
const NEXT = "https://graph.microsoft.com/v1.0/me/messages?$skip=SKIPTOKEN";

/** A page source keyed by `$skip`; the `$count` request answers `count`. */
function serve(count: number, pages: Record<number, { value: unknown[]; next?: boolean }>, fallback?: (skip: number) => { value: unknown[]; next?: boolean }) {
  mockAxios.mockImplementation((config: unknown) => {
    const url = (config as { url: string }).url;
    if (url.includes("$count=true")) return Promise.resolve({ data: { value: [], "@odata.count": count } }) as never;
    const skip = skipOf(url);
    const p = pages[skip] ?? fallback?.(skip) ?? { value: [] };
    return Promise.resolve({ data: { value: p.value, ...(p.next ? { "@odata.nextLink": NEXT } : {}) } }) as never;
  });
}

const SHAPES: Record<string, () => void> = {
  "a full page, then a short final page": () => serve(130, { 0: { value: page(100, 0), next: true }, 100: { value: page(30, 100) } }),
  "exactly one full page, no continuation": () => serve(100, { 0: { value: page(100, 0) }, 100: { value: [] } }),
  "an empty result": () => serve(0, { 0: { value: [] } }),
  "the page cap reached": () => serve(5000, {}, (skip) => ({ value: page(100, skip), next: true })),
};

/** Recorded against the fetch code before the report existed (f177cb203). */
const DIGESTS: Record<string, { length: number; sha256: string }> = {
  "a full page, then a short final page": { length: 130, sha256: "d0e1ad46165f2cb7ca930bce9ecabe7da80d97df1135c271d2b31f45a86ae5c1" },
  "exactly one full page, no continuation": { length: 100, sha256: "c42f92cabe8edd0969c6ef9c7b1b5126d7f2960e8a3e1bed9ce0f149c47d6314" },
  "an empty result": { length: 0, sha256: "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945" },
  "the page cap reached": { length: 1000, sha256: "7ca0d1d9177a223f4c1b6b44b0176f7a1cc348e450452fdc3732eff940df542b" },
};

const digest = (v: unknown): string => createHash("sha256").update(JSON.stringify(v)).digest("hex");

beforeEach(async () => {
  jest.clearAllMocks();
  mockDatabaseService.getOAuthToken.mockResolvedValue(TOKEN as never);
  await outlookFetchService.initialize(USER);
});

describe("searchEmails $filter path — what existing callers receive is unchanged", () => {
  for (const [name, arrange] of Object.entries(SHAPES)) {
    it(`${name}: same array, byte for byte`, async () => {
      arrange();
      const out = await outlookFetchService.searchEmails({ after: new Date("2026-06-01T00:00:00.000Z") });
      expect({ length: out.length, sha256: digest(out) }).toEqual(DIGESTS[name]);
    });
  }
});

describe("searchEmails $filter path — reports whether Graph has more (onPagingEnd)", () => {
  const run = async (signal?: AbortSignal) => {
    const ends: Array<{ moreAvailable: boolean }> = [];
    const out = await outlookFetchService.searchEmails({
      after: new Date("2026-06-01T00:00:00.000Z"),
      signal,
      onPagingEnd: (e) => ends.push(e),
    });
    return { out, ends };
  };

  it("a short page WITH a continuation → more available; the array is what the loop returned (30)", async () => {
    serve(500, { 0: { value: page(30, 0), next: true } });
    const { out, ends } = await run();
    expect(out).toHaveLength(30);
    expect(ends).toEqual([{ moreAvailable: true }]);
  });

  it("a full page, then a short final page WITHOUT a continuation → nothing more", async () => {
    SHAPES["a full page, then a short final page"]();
    const { out, ends } = await run();
    expect({ length: out.length, sha256: digest(out) }).toEqual(DIGESTS["a full page, then a short final page"]);
    expect(ends).toEqual([{ moreAvailable: false }]);
  });

  it("exactly one full page, no continuation → nothing more", async () => {
    SHAPES["exactly one full page, no continuation"]();
    const { ends } = await run();
    expect(ends).toEqual([{ moreAvailable: false }]);
  });

  it("an empty result → nothing more", async () => {
    SHAPES["an empty result"]();
    const { ends } = await run();
    expect(ends).toEqual([{ moreAvailable: false }]);
  });

  it("the page cap reached → more available, even when the 10th page carries no continuation", async () => {
    serve(5000, {}, (skip) => ({ value: page(100, skip), next: false }));
    const { out, ends } = await run();
    expect(out).toHaveLength(1000);
    expect(ends).toEqual([{ moreAvailable: true }]);
  });

  it("a cancel stops the paging → reported as more available (unknown)", async () => {
    SHAPES["a full page, then a short final page"]();
    const ac = new AbortController();
    ac.abort();
    const { ends } = await run(ac.signal);
    expect(ends).toEqual([{ moreAvailable: true }]);
  });
});
