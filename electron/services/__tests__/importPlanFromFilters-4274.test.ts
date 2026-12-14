/**
 * @jest-environment node
 *
 * BACKLOG-4274 P2 (X1): `resolveImportPlanFromFilters` — the plan from filters the
 * caller already holds, with the audit spans derived on every call.
 *
 * Proves: (1) no preferences read (no network) on this path; (2) the same plan
 * `resolveImportPlanForUser` resolves when the cloud returns the same filters,
 * across a corpus of filters and deals; (3) a deal added between two calls
 * widens the second plan (spans are not cached).
 *
 * The deals reach `deriveAuditSpans` through the real SQL text's reader
 * (`dbAll`), stubbed to return rows of `TransactionDateRow`'s shape.
 */
const mockDeals: Array<{ started_at: string | null; created_at: string | null; closed_at: string | null }> = [];
jest.mock("../db/core/dbConnection", () => ({
  dbAll: jest.fn(() => mockDeals.map((d) => ({ ...d }))),
}));
jest.mock("../supabaseService", () => ({
  __esModule: true,
  default: { getPreferences: jest.fn() },
}));
jest.mock("../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));

import supabaseService from "../supabaseService";
import { resolveImportPlanForUser, resolveImportPlanFromFilters } from "../importPlanInputs";
import type { StoredImportFilters } from "../importPlan";

const getPreferences = supabaseService.getPreferences as jest.Mock;
const USER = "user-p2-plan-4274";
const NOW = new Date("2026-12-01T12:00:00.000Z");

const FILTERS: Array<[string, StoredImportFilters | null]> = [
  ["nothing stored", null],
  ["empty object", {}],
  ["3 months", { lookbackMonths: 3 }],
  ["All time", { lookbackMonths: null }],
  ["cap 500", { lookbackMonths: 12, maxMessages: 500 }],
  ["Unlimited", { maxMessages: null }],
  ["skip attachments", { lookbackMonths: 6, skipAttachments: true }],
];
const DEALS: Array<[string, typeof mockDeals]> = [
  ["no deals", []],
  ["one open deal inside the lookback", [{ started_at: "2026-10-01", created_at: "2026-10-01T00:00:00Z", closed_at: null }]],
  ["an old closed deal", [{ started_at: "2024-02-01", created_at: "2024-02-01T00:00:00Z", closed_at: "2024-05-01" }]],
];

beforeEach(() => {
  mockDeals.length = 0;
  getPreferences.mockReset();
});

describe("resolveImportPlanFromFilters", () => {
  describe.each(DEALS)("%s", (_d, deals) => {
    it.each(FILTERS)("filters %s: same plan as resolveImportPlanForUser, and no preferences read", async (_f, filters) => {
      mockDeals.push(...deals);
      getPreferences.mockResolvedValue(filters === null ? {} : { messageImport: { filters } });
      const viaUser = await resolveImportPlanForUser({ userId: USER, mode: "delta" }, NOW);
      expect(getPreferences).toHaveBeenCalledTimes(1);

      getPreferences.mockClear();
      const viaFilters = resolveImportPlanFromFilters({ userId: USER, mode: "delta", storedFilters: filters }, NOW);
      expect(getPreferences).not.toHaveBeenCalled();
      expect(viaFilters).toEqual(viaUser);
    });
  });

  it("spans are derived on every call: a deal added between two calls widens the second plan", () => {
    const filters = { lookbackMonths: 3 };
    const before = resolveImportPlanFromFilters({ userId: USER, mode: "delta", storedFilters: filters }, NOW);
    mockDeals.push({ started_at: "2025-01-15", created_at: "2025-01-15T00:00:00Z", closed_at: null });
    const after = resolveImportPlanFromFilters({ userId: USER, mode: "delta", storedFilters: filters }, NOW);
    expect(after).not.toEqual(before);
    expect(after.cutoffNano).not.toBeNull();
    expect(before.cutoffNano).not.toBeNull();
    expect(after.cutoffNano as number).toBeLessThan(before.cutoffNano as number);
  });

  it("a requested start earlier than the lookback reaches the plan, through both entry points", async () => {
    const filters = { lookbackMonths: 3 };
    const requestedStartISO = "2025-03-01T00:00:00.000Z";
    getPreferences.mockResolvedValue({ messageImport: { filters } });
    const plain = resolveImportPlanFromFilters({ userId: USER, mode: "delta", storedFilters: filters }, NOW);
    const viaFilters = resolveImportPlanFromFilters({ userId: USER, mode: "delta", storedFilters: filters, requestedStartISO }, NOW);
    const viaUser = await resolveImportPlanForUser({ userId: USER, mode: "delta", requestedStartISO }, NOW);
    expect(viaFilters.cutoffNano as number).toBeLessThan(plain.cutoffNano as number);
    expect(viaUser).toEqual(viaFilters);
  });

  it("the filters passed are the ones used: changing them changes the plan", () => {
    const a = resolveImportPlanFromFilters({ userId: USER, mode: "delta", storedFilters: { lookbackMonths: 3 } }, NOW);
    const b = resolveImportPlanFromFilters({ userId: USER, mode: "delta", storedFilters: { lookbackMonths: 12 } }, NOW);
    expect(b.cutoffNano as number).toBeLessThan(a.cutoffNano as number);
  });
});
