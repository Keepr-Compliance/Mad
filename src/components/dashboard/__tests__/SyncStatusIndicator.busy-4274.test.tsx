/**
 * BACKLOG-4274 PR-B review MF3 — the dashboard offers no "Adjust Limits" button beside a busy
 * line. A busy leg is a check that did not stop; the import filters have nothing to do with it.
 *
 * Queue items transcribed from `SyncOrchestratorService.busy-4274.test.ts` (the real legs
 * through the real `startSync`): texts `{ status: 'complete', warning: 'Keepr is checking your texts in the background. Try again in a minute.',
 * busy: true }`, email `{ status: 'complete', warning: 'Keepr is checking your email in the background. Try again in a minute.', busy: true }`.
 * Harness: `SyncStatusIndicator.orchestratorSurfaces-2794.test.tsx`.
 *
 * The amber line still renders (its title/wording is the owner's, not decided here).
 */

import { render, screen, act } from "@testing-library/react";
import { SyncStatusIndicator } from "../SyncStatusIndicator";
import type { SyncItem, SyncType } from "../../../services/SyncOrchestratorService";

const mockIsAllowed = jest.fn();
jest.mock("../../../hooks/useFeatureGate", () => ({
  useFeatureGate: () => ({
    isAllowed: mockIsAllowed,
    features: {},
    loading: false,
    refresh: jest.fn(),
  }),
}));

const mockUseSyncOrchestrator = jest.fn();
jest.mock("../../../hooks/useSyncOrchestrator", () => ({
  useSyncOrchestrator: () => mockUseSyncOrchestrator(),
}));

const syncItem = (
  type: SyncType,
  status: SyncItem["status"],
  extra: Partial<SyncItem> = {},
): SyncItem => ({ type, status, progress: status === "running" ? 50 : 100, ...extra });

const orchestratorState = (queue: SyncItem[], isRunning: boolean) => ({
  state: {
    isRunning,
    queue,
    currentSync: queue.find((i) => i.status === "running")?.type ?? null,
    overallProgress: 0,
    pendingRequest: null,
    externalCancelCount: 0,
  },
  isRunning,
  queue,
  currentSync: queue.find((i) => i.status === "running")?.type ?? null,
  overallProgress: 0,
  pendingRequest: null,
  externalCancelCount: 0,
  requestSync: jest.fn(),
  forceSync: jest.fn(),
  acceptPending: jest.fn(),
  rejectPending: jest.fn(),
  cancel: jest.fn(),
  markCancelRequested: jest.fn(),
  getQueueItem: jest.fn(),
});

function finishSyncWith(finished: SyncItem[], running: SyncItem[]) {
  mockUseSyncOrchestrator.mockReturnValue(orchestratorState(running, true));
  const { rerender } = render(<SyncStatusIndicator onOpenSettings={jest.fn()} />);
  mockUseSyncOrchestrator.mockReturnValue(orchestratorState(finished, false));
  act(() => {
    rerender(<SyncStatusIndicator onOpenSettings={jest.fn()} />);
  });
}

const S1 = "Keepr is checking your texts in the background. Try again in a minute.";
const S2 = "Keepr is checking your email in the background. Try again in a minute.";
const CAP = "645,576 messages excluded by import limit. Adjust in Settings.";

beforeEach(() => {
  jest.clearAllMocks();
  jest.useFakeTimers();
  mockIsAllowed.mockImplementation((key: string) => key !== "ai_detection");
  mockUseSyncOrchestrator.mockReturnValue(orchestratorState([], false));
});

afterEach(() => {
  jest.useRealTimers();
});

describe("BACKLOG-4274 PR-B MF3 — a busy leg on the dashboard", () => {
  it("texts busy: the S1 line renders, with no Adjust Limits button", () => {
    finishSyncWith(
      [syncItem("messages", "complete", { warning: S1, busy: true })],
      [syncItem("messages", "running")],
    );
    expect(screen.getByTestId("sync-status-complete")).toHaveTextContent(S1);
    expect(screen.queryByRole("button", { name: "Adjust Limits" })).not.toBeInTheDocument();
  });

  it("email busy: the S2 line renders, with no Adjust Limits button", () => {
    finishSyncWith(
      [syncItem("emails", "complete", { warning: S2, busy: true }), syncItem("messages", "complete", { importedCount: 3 })],
      [syncItem("emails", "running"), syncItem("messages", "pending")],
    );
    expect(screen.getByTestId("sync-status-complete")).toHaveTextContent(S2);
    expect(screen.queryByRole("button", { name: "Adjust Limits" })).not.toBeInTheDocument();
  });

  it("CONTROL: a cap warning still shows the Adjust Limits button", () => {
    finishSyncWith(
      [syncItem("messages", "complete", { importedCount: 48_781, warning: CAP })],
      [syncItem("messages", "running")],
    );
    expect(screen.getByTestId("sync-status-complete")).toHaveTextContent("645,576");
    expect(screen.getByRole("button", { name: "Adjust Limits" })).toBeInTheDocument();
  });
});
