/**
 * @jest-environment node
 */

/**
 * BACKLOG-4284 — the organization pick, desktop side of the parity corpus.
 *
 * supabase/tests/backlog-4284/org-pick-corpus.json is run on both sides:
 *   - here, through the REAL `getActiveOrganizationMembershipOutcome`, against a mocked client that answers like
 *     PostgREST: it applies the `.eq()` filters and the `.order()` calls it is given (ASC = NULLs last, as PostgreSQL
 *     sorts ascending), and this test asserts which filters and orders the method sent;
 *   - in the database, through `public._mcp_pick_org_from` (supabase/tests/backlog-4284/harness-4284-pick.sql; its
 *     saved answer is compared with the same `expected` by broker-portal/__tests__/migrations/org-pick-parity-4284.test.ts).
 * This file sits in electron/ because the broker-portal jest config (rootDir broker-portal/) cannot load the desktop
 * service.
 *
 * The corpus check at the end runs wrong pickers (personal first, no id tie-break, NULLs first, no active filter, a
 * case-blind active filter, latest first): each must disagree with `expected` on at least one case, so no branch of
 * the rule is untested.
 */

import { readFileSync } from "fs";
import { join } from "path";

type Row = {
  organization_id: string;
  member_id: string;
  created_at: string | null;
  license_status: string;
  is_personal: boolean;
};
type Case = { name: string; rows: Row[]; expected: string | null };

/** the corpus writes ids short ('a1'): the uuid is four zero groups and the id left-padded to 12 */
const xid = (t: string): string => `${["00000000", "0000", "0000", "0000"].join("-")}-${t.padStart(12, "0")}`;

const CORPUS = JSON.parse(
  readFileSync(join(__dirname, "../../../supabase/tests/backlog-4284/org-pick-corpus.json"), "utf8")
) as { user_id: string; cases: Case[] };

type Call = { op: string; args: unknown[] };
let calls: Call[] = [];
let tableRows: Record<string, unknown>[] = [];

/** PostgreSQL ascending order for one column: NULLs last; timestamps by instant; uuids by lowercase text. */
function cmp(a: unknown, b: unknown, col: string): number {
  if (a === b) return 0;
  if (a === null || a === undefined) return 1;
  if (b === null || b === undefined) return -1;
  if (col === "created_at") return Date.parse(String(a)) - Date.parse(String(b));
  return String(a).toLowerCase() < String(b).toLowerCase() ? -1 : 1;
}

function builder() {
  const eqs: [string, unknown][] = [];
  const orders: [string, boolean][] = [];
  const b = {
    select(cols: string) {
      calls.push({ op: "select", args: [cols] });
      return b;
    },
    eq(col: string, v: unknown) {
      calls.push({ op: "eq", args: [col, v] });
      eqs.push([col, v]);
      return b;
    },
    order(col: string, opts: { ascending?: boolean; nullsFirst?: boolean }) {
      calls.push({ op: "order", args: [col, opts] });
      if (opts?.nullsFirst !== undefined) throw new Error("this mock models only the default NULLs placement");
      orders.push([col, opts?.ascending !== false]);
      return b;
    },
    then(resolve: (v: unknown) => unknown) {
      const data = tableRows
        .filter((r) => eqs.every(([c, v]) => r[c] === v))
        .sort((x, y) => {
          for (const [c, asc] of orders) {
            const d = cmp(x[c], y[c], c);
            if (d !== 0) return asc ? d : -d;
          }
          return 0;
        })
        .map((r) => ({ organization_id: r.organization_id, organizations: r.organizations }));
      return Promise.resolve({ data, error: null }).then(resolve);
    },
  };
  return b;
}

const mockSupabaseClient = {
  from: (table: string) => {
    calls.push({ op: "from", args: [table] });
    return builder();
  },
  rpc: jest.fn(),
  auth: {
    getSession: jest.fn().mockResolvedValue({ data: { session: null }, error: null }),
    onAuthStateChange: jest.fn(() => ({ data: { subscription: { unsubscribe: jest.fn() } } })),
  },
};

jest.mock("@supabase/supabase-js", () => ({ createClient: jest.fn(() => mockSupabaseClient) }));
jest.mock("@sentry/electron/main", () => ({
  captureException: jest.fn(),
  captureMessage: jest.fn(),
  setUser: jest.fn(),
  setTag: jest.fn(),
  addBreadcrumb: jest.fn(),
  withScope: jest.fn((cb: (scope: unknown) => void) => cb({ setTag: jest.fn(), setExtra: jest.fn() })),
}));
jest.mock("../sessionService", () => ({
  __esModule: true,
  default: { updateSession: jest.fn().mockResolvedValue(true) },
}));

process.env.SUPABASE_URL = "https://test.supabase.co";
process.env.SUPABASE_ANON_KEY = "test-anon-key";

/** the stored rows of one case: membership rows of the fixture user, stored in reverse (storage order never decides) */
function store(c: Case): Record<string, unknown>[] {
  return [...c.rows].reverse().map((r) => ({
    id: xid(r.member_id),
    user_id: xid(CORPUS.user_id),
    organization_id: xid(r.organization_id),
    created_at: r.created_at,
    license_status: r.license_status,
    organizations: { id: xid(r.organization_id), name: `Org ${r.organization_id}`, personal_owner_user_id: r.is_personal ? xid(CORPUS.user_id) : null },
  }));
}

describe("BACKLOG-4284 — the desktop organization pick against the parity corpus", () => {
  let service: typeof import("../supabaseService")["default"];

  beforeAll(async () => {
    service = (await import("../supabaseService")).default;
  });

  it("the corpus has cases", () => {
    expect(CORPUS.cases.length).toBeGreaterThanOrEqual(10);
  });

  it.each(CORPUS.cases.map((c) => [c.name, c] as const))("%s", async (_name, c) => {
    calls = [];
    tableRows = store(c);
    const out = await service.getActiveOrganizationMembershipOutcome(xid(CORPUS.user_id));
    // the query the method sends: the two filters and the two orders, nothing else
    expect(calls.filter((x) => x.op !== "select")).toEqual([
      { op: "from", args: ["organization_members"] },
      { op: "eq", args: ["user_id", xid(CORPUS.user_id)] },
      { op: "eq", args: ["license_status", "active"] },
      { op: "order", args: ["created_at", { ascending: true }] },
      { op: "order", args: ["id", { ascending: true }] },
    ]);
    const picked = out.status === "member" ? out.organization_id : null;
    if (c.expected === null) expect(out.status).toBe("none");
    expect(picked).toBe(c.expected === null ? null : xid(c.expected));
  });
});

describe("BACKLOG-4284 — every branch of the rule has a case that tells it apart", () => {
  type Picker = (rows: Row[]) => string | null;
  const by =
    (activeOk: (s: string) => boolean, personalFirst: boolean, nullsFirst: boolean, useId: boolean, desc: boolean): Picker =>
    (rows) => {
      const r = rows.filter((x) => activeOk(x.license_status));
      const sorted = [...r].sort((a, b) => {
        if (a.created_at !== b.created_at) {
          if (a.created_at === null) return nullsFirst ? -1 : 1;
          if (b.created_at === null) return nullsFirst ? 1 : -1;
          const d = Date.parse(a.created_at) - Date.parse(b.created_at);
          if (d !== 0) return desc ? -d : d;
        }
        return useId ? (xid(a.member_id) < xid(b.member_id) ? -1 : xid(a.member_id) > xid(b.member_id) ? 1 : 0) : 0;
      });
      const pick = personalFirst ? sorted.find((x) => x.is_personal) ?? sorted[0] : sorted.find((x) => !x.is_personal) ?? sorted[0];
      return pick ? pick.organization_id : null;
    };
  const exact = (s: string) => s === "active";
  const right = by(exact, false, false, true, false);
  const wrong: Record<string, Picker> = {
    "personal first": by(exact, true, false, true, false),
    "no member id tie-break (stored order, reversed)": (rows) => by(exact, false, false, false, false)([...rows].reverse()),
    "NULL created_at first": by(exact, false, true, true, false),
    "no active filter": by(() => true, false, false, true, false),
    "active compared without case": by((s) => s.toLowerCase() === "active", false, false, true, false),
    "latest membership first": by(exact, false, false, true, true),
    "the first row, brokerage or not": (rows) => {
      const r = rows.filter((x) => exact(x.license_status)).sort((a, b) => Date.parse(a.created_at ?? "9999") - Date.parse(b.created_at ?? "9999") || (xid(a.member_id) < xid(b.member_id) ? -1 : 1));
      return r[0]?.organization_id ?? null;
    },
    "created_at compared as text": (rows) => {
      const r = rows.filter((x) => exact(x.license_status)).sort((a, b) => (a.created_at ?? "~") < (b.created_at ?? "~") ? -1 : (a.created_at ?? "~") > (b.created_at ?? "~") ? 1 : xid(a.member_id) < xid(b.member_id) ? -1 : 1);
      return (r.find((x) => !x.is_personal) ?? r[0])?.organization_id ?? null;
    },
  };

  it("the reference picker agrees with expected on every case", () => {
    expect(CORPUS.cases.filter((c) => right(c.rows) !== c.expected).map((c) => c.name)).toEqual([]);
  });

  it.each(Object.keys(wrong))("a wrong picker (%s) disagrees on at least one case", (k) => {
    expect(CORPUS.cases.filter((c) => wrong[k](c.rows) !== c.expected).length).toBeGreaterThan(0);
  });
});
