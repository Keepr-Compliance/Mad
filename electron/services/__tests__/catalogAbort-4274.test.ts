/**
 * @jest-environment node
 */
/**
 * BACKLOG-4274 R1 (C-R1-CAT, MF-5) — the folder / label catalogue refresh after
 * a store honours the run's abort, and an aborted run does not use up the
 * 10-minute throttle.
 *
 * The real mailFolderCaptureService; the db writers and both fetch services are
 * mocked. Source fixtures transcribed from folderCaptureStorePath-3926 (the
 * `listFolderCatalogSource` answer) and the Gmail labels.list item shape
 * (`{ id, name, type }`).
 */

const mockReplaceRefs = jest.fn();
const mockReplaceCatalog = jest.fn(() => true);
jest.mock("../db/mailFolderDb", () => ({
  replaceMailFolderRefs: (...a: unknown[]) => mockReplaceRefs(...a),
  replaceMailFolderCatalog: (...a: unknown[]) => mockReplaceCatalog(...(a as [])),
}));
jest.mock("../logService", () => ({
  __esModule: true,
  default: { info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() },
}));
const mockListFolders = jest.fn();
jest.mock("../outlookFetchService", () => ({
  __esModule: true,
  default: {
    listFolderCatalogSource: (...a: unknown[]) => mockListFolders(...a),
    peekFolderCatalogSource: jest.fn(() => null),
  },
}));
const mockListLabels = jest.fn();
jest.mock("../gmailFetchService", () => ({
  __esModule: true,
  default: {
    listLabelCatalogSource: (...a: unknown[]) => mockListLabels(...a),
    peekLabelCatalogSource: jest.fn(() => null),
  },
}));

import {
  __resetMailFolderCaptureForTests,
  recordMailFoldersForFetchedEmails,
  refreshMailFolderCatalog,
} from "../mailFolderCaptureService";
import { FetchCancelledError } from "../../utils/fetchCancellation";

const USER = "user-4274c";
const ACCT = "acct-4274c";
const FOLDERS = {
  folders: [
    { id: "FA", displayName: "Folder A" },
    { id: "FB", displayName: "Folder B" },
  ],
  systemFolderIds: [],
};
const LABELS = [{ id: "Label_1", name: "Deals", type: "user" }];
const EMAILS = [{ id: "m1", parentFolderId: "FA" }];

beforeEach(() => {
  jest.clearAllMocks();
  __resetMailFolderCaptureForTests();
  mockListFolders.mockResolvedValue(FOLDERS);
  mockListLabels.mockResolvedValue(LABELS);
});

describe("BACKLOG-4274 R1 — catalogue refresh after an abort", () => {
  it("C-R1-CAT: an aborted run still records the local folder ids but makes no catalogue request (Outlook and Gmail)", async () => {
    const ctrl = new AbortController();
    ctrl.abort();
    await recordMailFoldersForFetchedEmails({
      provider: "outlook",
      userId: USER,
      accountId: ACCT,
      emails: EMAILS,
      signal: ctrl.signal,
    });
    await recordMailFoldersForFetchedEmails({
      provider: "gmail",
      userId: USER,
      accountId: "acct-4274g",
      emails: [{ id: "g1", labels: ["Label_1"] }],
      signal: ctrl.signal,
    });
    expect(mockReplaceRefs).toHaveBeenCalledTimes(2);
    expect(mockListFolders).not.toHaveBeenCalled();
    expect(mockListLabels).not.toHaveBeenCalled();
    expect(mockReplaceCatalog).not.toHaveBeenCalled();
  });

  it("C-R1-CAT (MF-5): an un-aborted store 1 minute after an aborted one does refresh", async () => {
    const t0 = 1_800_000_000_000;
    const ctrl = new AbortController();
    ctrl.abort();
    await refreshMailFolderCatalog("outlook", USER, ACCT, t0, { signal: ctrl.signal });
    await refreshMailFolderCatalog("outlook", USER, ACCT, t0 + 60_000, {
      signal: new AbortController().signal,
    });
    expect(mockListFolders).toHaveBeenCalledTimes(1);
    expect(mockReplaceCatalog).toHaveBeenCalledTimes(1);
  });

  it("the live signal reaches the source request; a cancel in flight leaves the throttle unused", async () => {
    const t0 = 1_800_000_000_000;
    const ctrl = new AbortController();
    // Read outside the mock: an expect() inside it would be swallowed by the
    // refresh's own catch, which never throws.
    let received: AbortSignal | undefined;
    mockListLabels.mockImplementationOnce(async (_maxAge: number, signal?: AbortSignal) => {
      received = signal;
      ctrl.abort();
      throw new FetchCancelledError("gmail:throttledCall");
    });
    await refreshMailFolderCatalog("gmail", USER, ACCT, t0, { signal: ctrl.signal });
    expect(received).toBe(ctrl.signal);
    expect(mockReplaceCatalog).not.toHaveBeenCalled();
    await refreshMailFolderCatalog("gmail", USER, ACCT, t0 + 60_000);
    expect(mockListLabels).toHaveBeenCalledTimes(2);
    expect(mockReplaceCatalog).toHaveBeenCalledTimes(1);
  });

  it("the live signal reaches the Outlook folder source too", async () => {
    const ctrl = new AbortController();
    await refreshMailFolderCatalog("outlook", USER, ACCT, 1_800_000_000_000, { signal: ctrl.signal });
    expect(mockListFolders).toHaveBeenCalledWith(expect.any(Number), ctrl.signal);
  });

  it("no signal: the throttle still holds a second refresh within 10 minutes (unchanged)", async () => {
    const t0 = 1_800_000_000_000;
    await refreshMailFolderCatalog("outlook", USER, ACCT, t0);
    await refreshMailFolderCatalog("outlook", USER, ACCT, t0 + 60_000);
    expect(mockListFolders).toHaveBeenCalledTimes(1);
  });
});
