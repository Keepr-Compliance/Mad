/**
 * @jest-environment node
 *
 * BACKLOG-4274 P3 (PR-A) — C-SRC-OFFER: "Update now" imports THIS Mac's Messages,
 * so the coverage results offer it (`messagesImporterAvailable`) only when the
 * renderer-sent chosen source is this Mac, or none was sent. Another chosen source
 * is not offered it and the Full Disk Access probe is not run for it.
 *
 * Mocked suite (no native driver). The database reads are answered per SQL
 * statement with the row shapes those statements select
 * (`TRANSACTION_WINDOW_SQL`: started_at, created_at, closed_at, status;
 * `MESSAGES_FLOOR_SQL`: floor). The source-floor worker answers null (the
 * documented "pending" result).
 */
jest.mock("@sentry/electron/main", () => ({ captureException: jest.fn(), addBreadcrumb: jest.fn() }));
jest.mock("../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
jest.mock("../db/core/dbConnection", () => ({ dbGet: jest.fn(), dbAll: jest.fn(() => []), dbRun: jest.fn() }));
jest.mock("../db/messageImportStateService", () => ({
  isExpansionStale: jest.fn(() => false),
  getDeepestImportStart: jest.fn(() => null),
}));
jest.mock("../db/rcsCacheRunsDbService", () => ({ getRcsCacheRun: jest.fn(() => null) }));
jest.mock("../db/rcsChatCoverageDbService", () => ({ getChatCoverage: jest.fn(() => []), linkedChatHashes: jest.fn(() => []) }));
jest.mock("../permissionService", () => ({
  __esModule: true,
  default: { checkFullDiskAccess: jest.fn() },
}));
jest.mock("../sourceCoverageFloors", () => ({
  getSourceFloorsWaitMs: jest.fn(() => 0),
  readSourceFloors: jest.fn(async () => null),
}));
jest.mock("../iphoneCoverageService", () => ({
  getIphoneDealCoverage: jest.fn(() => null),
  getIphoneUserCoverage: jest.fn(() => null),
}));

import os from "os";
import { dbGet } from "../db/core/dbConnection";
import { MESSAGES_FLOOR_SQL, TRANSACTION_WINDOW_SQL } from "../db/auditCoverageSql";
import permissionService from "../permissionService";
import { checkExportCompleteness, getAuditCoverage } from "../auditCoverageService";
import type { TextSource } from "../../types/auditCoverage";

const USER = "user-4274-offer";
const TXN = "txn-4274-offer";
const FLOOR = "2026-01-01T00:00:00.000Z";
const GAP_START = "2025-06-01T00:00:00.000Z";

const fda = permissionService.checkFullDiskAccess as jest.Mock;
let txnStatus = "active";

beforeEach(() => {
  jest.clearAllMocks();
  jest.spyOn(os, "platform").mockReturnValue("darwin");
  fda.mockResolvedValue({ hasPermission: true });
  txnStatus = "active";
  (dbGet as jest.Mock).mockImplementation((sql: string) => {
    if (sql === TRANSACTION_WINDOW_SQL) {
      return { started_at: GAP_START, created_at: GAP_START, closed_at: null, status: txnStatus };
    }
    if (sql === MESSAGES_FLOOR_SQL) return { floor: FLOOR };
    return undefined;
  });
});
afterEach(() => {
  jest.restoreAllMocks();
});

const NOT_MAC: TextSource[] = ["iphone", "android_companion", "google_messages"];

describe("C-SRC-OFFER: Update now is offered only for a Mac source", () => {
  describe.each(NOT_MAC)("chosen %s, Full Disk Access granted", (chosen) => {
    it("export gate: not offered, and the probe is not run", async () => {
      const r = await checkExportCompleteness(TXN, USER, chosen);
      expect(r.messagesImporterAvailable).toBe(false);
      expect(fda).not.toHaveBeenCalled();
    });

    it("export gate, a dead deal (the early return): not offered", async () => {
      txnStatus = "rejected";
      const r = await checkExportCompleteness(TXN, USER, chosen);
      expect(r.complete).toBe(true);
      expect(r.messagesImporterAvailable).toBe(false);
    });

    it("create dialog: not offered", async () => {
      const r = await getAuditCoverage(USER, GAP_START, chosen);
      expect(r.messagesImporterAvailable).toBe(false);
      expect(fda).not.toHaveBeenCalled();
    });
  });

  // Paired positives: the same calls for a Mac source (and none sent) are offered.
  describe.each<[string, TextSource | null]>([
    ["mac", "mac"],
    ["none sent", null],
  ])("chosen %s, Full Disk Access granted", (_label, chosen) => {
    it("export gate: offered", async () => {
      const r = await checkExportCompleteness(TXN, USER, chosen);
      expect(r.messagesImporterAvailable).toBe(true);
      expect(fda).toHaveBeenCalledTimes(1);
    });

    it("create dialog: offered", async () => {
      const r = await getAuditCoverage(USER, GAP_START, chosen);
      expect(r.messagesImporterAvailable).toBe(true);
    });

    it("without Full Disk Access: not offered (unchanged)", async () => {
      fda.mockResolvedValue({ hasPermission: false });
      const r = await checkExportCompleteness(TXN, USER, chosen);
      expect(r.messagesImporterAvailable).toBe(false);
    });
  });
});
