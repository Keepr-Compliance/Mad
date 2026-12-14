/**
 * BACKLOG-4274 PR-B review MF3 — a texts click refused because a background check would not
 * stop is not a success on the Settings → Messages strip.
 *
 * The queue item is the one the orchestrator writes for that reply. Fixture transcribed from
 * `SyncOrchestratorService.busy-4274.test.ts` (the real `messages` leg through the real
 * `startSync`): `{ type: 'messages', status: 'complete', progress: 100, warning: 'Keepr is checking your texts in the background. Try again in a minute.',
 * busy: true }` — no `importedCount`, no `coalesced`, no `error`.
 *
 * Template: `MacOSMessagesImportSettings.coalesced-2794.test.tsx` (the same branch, ahead of the
 * success sentence, for the same reason).
 */

import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";
import { MacOSMessagesImportSettings } from "../MacOSMessagesImportSettings";
import type { SyncItem } from "../../../services/SyncOrchestratorService";

jest.mock("../../../contexts/PlatformContext", () => ({
  usePlatform: jest.fn(() => ({ isMacOS: true })),
}));

let mockQueue: SyncItem[] = [];
const mockRequestSync = jest.fn();

jest.mock("../../../hooks/useSyncOrchestrator", () => ({
  useSyncOrchestrator: jest.fn(() => ({
    queue: mockQueue,
    requestSync: mockRequestSync,
    markCancelRequested: jest.fn(),
    getQueueItem: (type: string) => mockQueue.find((item) => item.type === type),
  })),
}));

const mockGetPreferences = jest.fn();
const mockUpdatePreferences = jest.fn();
jest.mock("../../../services", () => ({
  systemService: {
    checkMessagesPermission: jest
      .fn()
      .mockResolvedValue({ success: true, data: { hasPermission: true } }),
    openFullDiskAccessSettings: jest.fn().mockResolvedValue({ success: true }),
    relaunchApp: jest
      .fn()
      .mockResolvedValue({ success: true, data: { relaunched: true } }),
  },
  settingsService: {
    getPreferences: (...args: unknown[]) => mockGetPreferences(...args),
    updatePreferences: (...args: unknown[]) => mockUpdatePreferences(...args),
  },
}));

const USER_ID = "user-p3-busy-strip";
const S1 = "Keepr is checking your texts in the background. Try again in a minute.";

/** The busy item, as the orchestrator writes it (see the header). */
const BUSY_ITEM = {
  type: "messages",
  status: "complete",
  progress: 100,
  warning: S1,
  busy: true,
} as SyncItem;

const renderStrict = (ui: React.ReactElement) =>
  render(<React.StrictMode>{ui}</React.StrictMode>);

beforeEach(() => {
  jest.clearAllMocks();
  mockQueue = [];
  mockUpdatePreferences.mockResolvedValue({ success: true });
  mockGetPreferences.mockResolvedValue({
    success: true,
    data: { messageImport: { filters: { lookbackMonths: 3, maxMessages: 50000 } } },
  });
});

describe("BACKLOG-4274 PR-B MF3 — a busy texts click on the Settings strip", () => {
  it("shows the S1 placeholder once, in the yellow strip, and no success sentence or coverage line", async () => {
    mockQueue = [BUSY_ITEM];
    renderStrict(<MacOSMessagesImportSettings userId={USER_ID} />);

    const result = await screen.findByTestId("import-result");
    expect(result).toHaveTextContent(S1);
    expect(result.textContent!.split(S1)).toHaveLength(2); // exactly once
    expect(result).not.toHaveTextContent("Successfully imported");
    expect(result).not.toHaveTextContent("Import failed");
    expect(result.className).toContain("bg-yellow-50");
    expect(result.className).not.toContain("bg-green-50");
    expect(screen.queryByTestId("import-coverage")).not.toBeInTheDocument();
    expect(screen.queryByTestId("import-warning")).not.toBeInTheDocument();
  });

  it("re-enables the controls after a busy click", async () => {
    mockQueue = [BUSY_ITEM];
    renderStrict(<MacOSMessagesImportSettings userId={USER_ID} />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Import Messages" })).toBeEnabled()
    );
  });

  it("CONTROL: a real completion with a warning still reads as a success with the amber warning line", async () => {
    mockQueue = [
      {
        type: "messages",
        status: "complete",
        progress: 100,
        importedCount: 1_204,
        warning: "Attachments were skipped: not enough free disk space.",
      } as SyncItem,
    ];
    renderStrict(<MacOSMessagesImportSettings userId={USER_ID} />);

    const result = await screen.findByTestId("import-result");
    expect(result).toHaveTextContent("Successfully imported");
    expect(result).toHaveTextContent("1,204");
    expect(result.className).toContain("bg-green-50");
    expect(screen.getByTestId("import-warning")).toHaveTextContent("Attachments were skipped");
  });
});
