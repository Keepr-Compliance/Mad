/**
 * BACKLOG-4273 F1 — an open deal shows a todo that a Keepr Cloud pull wrote here, on any tab, without leaving it.
 *
 * Main (electron/services/cloudSync/runner.ts, cloudSyncHandlers.ts) now sends, after a pass whose pull wrote or
 * deleted local checklist rows, `cloud-todos:changed` (deal-less, as before) AND `transaction-checklists-changed`
 * once per deal it wrote. The deal screen already re-reads its one checklist instance on the per-deal signal
 * (TransactionDetails.tsx); the Checklist tab's provider no longer re-reads the checklists on the deal-less one
 * (CloudTodosContext.tsx), so one pass costs one checklists:get.
 *
 * Envelopes are producer output: fixtures/checklistFixtures-4273.json, written by
 * electron/services/db/__tests__/checklistRendererFixtures-4273.test.ts (a real pulled row through applyTodoPage,
 * then checklists:get). The pulled row is from after the BACKLOG-4273 server change (stage R6, the producer's header):
 * the AI-added item is required, so it joins the counts (My items 0 of 1 -> 0 of 2, the deal 0 of 2 -> 0 of 3) and a
 * desktop tick moves them (1 of 2, 1 of 3: the producer's `ticked`).
 *
 * Harness copied from TransactionDetails-3595-checklist-refresh.test.tsx (the real tree: list -> card -> details).
 *
 * Wrong implementations this suite catches (controls run, pm_comments on BACKLOG-4273):
 *   T2  main sends only the deal-less signal (unfixed main): the Overview-then-Checklist path stays stale;
 *       and (BACKLOG-4273 F2) an AI-added item pulled as not required: the counts do not move
 *   T3  the provider keeps its own checklists re-read: two reads per pass
 *   T5  a bare deal-less listener added to TransactionDetails: every deal re-reads on every todo change
 *   T6  the per-deal listener without its id check
 */
import React from "react";
import { render as rtlRender, screen, waitFor, act, within, fireEvent } from "@testing-library/react";
import "@testing-library/jest-dom";
import { NotificationProvider } from "../../contexts/NotificationContext";
import TransactionList from "../TransactionList";
import type { Transaction } from "../../../electron/types/models";
import type { ChecklistsForTransaction } from "../../../electron/types/checklist";
import type { CloudTodosForDeal } from "../../../electron/types/ipc/window-api-cloud-todos";
import { fixtureAttachments } from "../transactionDetailsModule/components/checklist/__tests__/checklistFixture";
import produced from "../transactionDetailsModule/components/checklist/__tests__/fixtures/checklistFixtures-4273.json";

const render = (ui: Parameters<typeof rtlRender>[0], options?: Parameters<typeof rtlRender>[1]) =>
  rtlRender(ui, { wrapper: NotificationProvider, ...options });

jest.mock("../../contexts/StrictFeatureContext", () => ({
  ...jest.requireActual("../../contexts/StrictFeatureContext"),
  useSessionStrictFeatureState: () => "allowed",
}));
jest.mock("../../contexts/AuthContext", () => ({
  ...jest.requireActual("../../contexts/AuthContext"),
  useAuth: () => ({ currentUser: { id: "user-4273", email: "t@t.com" } }),
}));
jest.mock("../../contexts/NetworkContext", () => ({
  useNetwork: () => ({
    isOnline: true,
    isChecking: false,
    lastOnlineAt: null,
    lastOfflineAt: null,
    connectionError: null,
    checkConnection: jest.fn(),
    clearError: jest.fn(),
    setConnectionError: jest.fn(),
  }),
}));
jest.mock("../../appCore", () => ({
  ...jest.requireActual("../../appCore"),
  useAppStateMachine: () => ({ isDatabaseInitialized: true }),
}));
jest.mock("../../contexts/LicenseContext", () => ({
  useLicense: () => ({
    licenseType: "individual" as const,
    hasAIAddon: true,
    organizationId: null,
    canExport: true,
    canSubmit: false,
    canAutoDetect: true,
    canCreateTransaction: true,
    transactionCount: 0,
    transactionLimit: 100,
    isLoading: false,
    refresh: jest.fn(),
  }),
}));
jest.mock("@/hooks/useFeatureGate", () => ({
  useFeatureGate: () => ({ isAllowed: () => true, features: {}, loading: false, hasInitialized: true, refresh: jest.fn() }),
}));

const clone = <T,>(v: unknown): T => JSON.parse(JSON.stringify(v)) as T;
const BEFORE = () => clone<ChecklistsForTransaction>(produced.before);
const AFTER = () => clone<ChecklistsForTransaction>(produced.after);
const TICKED = () => clone<ChecklistsForTransaction>(produced.ticked);
const TXN_A = produced.transactionId;
const TXN_B = "txn-4273-b";
const AI = produced.aiItemId;
const AI_TITLE = "Order the appraisal";
const USER_ID = "user-4273";
const ADDR_A = "12 Main St, Springfield";
const ADDR_B = "9 Other Court";

const txn = (id: string, address: string): Transaction =>
  ({
    id,
    user_id: USER_ID,
    property_address: address,
    transaction_type: "purchase",
    status: "active",
    detection_status: "confirmed",
    submission_status: "not_submitted",
  }) as unknown as Transaction;

describe("BACKLOG-4273: a pulled todo reaches the open deal", () => {
  const dealListeners = new Set<(d: { transactionId: string }) => void>();
  const todoListeners = new Set<() => void>();
  type Mocks = Record<string, jest.Mock>;
  const api = () => window.api as unknown as { transactions: Mocks; checklists: Mocks; cloudTodos: Mocks };
  let envelopes: Map<string, ChecklistsForTransaction>;
  let cloudAnswer: CloudTodosForDeal;

  /** What main sends after a pass that wrote deal A (runner.ts emitTodoActivity -> cloudSyncHandlers.ts). */
  const mainPass = async (deals: string[]) => {
    await act(async () => {
      for (const cb of Array.from(todoListeners)) cb();
      for (const id of deals) for (const cb of Array.from(dealListeners)) cb({ transactionId: id });
    });
  };
  /** The pull wrote the AI app's add on deal A; the marker comes with it. */
  const pullLands = () => {
    envelopes.set(TXN_A, AFTER());
    cloudAnswer = { on: true, online: true, notices: [], markers: { [AI]: { kind: "added", who: "Claude", at: "2026-12-07T10:00:34.608Z" } } };
  };
  const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 80))));
  const modal = () => within(screen.getByTestId("transaction-details-modal"));

  beforeEach(() => {
    jest.clearAllMocks();
    dealListeners.clear();
    todoListeners.clear();
    envelopes = new Map([
      [TXN_A, BEFORE()],
      [TXN_B, BEFORE()],
    ]);
    cloudAnswer = { on: true, online: true, notices: [], markers: {} };
    const rows = new Map([
      [TXN_A, txn(TXN_A, ADDR_A)],
      [TXN_B, txn(TXN_B, ADDR_B)],
    ]);
    const detail = (id: string) => {
      const row = rows.get(id);
      return row ? { success: true, transaction: { ...row, communications: [], contact_assignments: [] } } : { success: false };
    };
    api().transactions.onSubmissionStatusChanged.mockImplementation(() => () => undefined);
    api().transactions.onChecklistsChanged.mockImplementation((cb: (d: { transactionId: string }) => void) => {
      dealListeners.add(cb);
      return () => void dealListeners.delete(cb);
    });
    jest.mocked(window.api.onTransactionScanProgress).mockReturnValue(jest.fn());
    api().transactions.getAll.mockImplementation(async () => ({ success: true, transactions: Array.from(rows.values()) }));
    api().transactions.getOverview = jest.fn(async (id: string) => detail(id));
    api().transactions.getDetails.mockImplementation(async (id: string) => detail(id));
    api().transactions.getAllAttachments?.mockResolvedValue?.({ success: true, attachments: fixtureAttachments() });
    api().checklists.get.mockImplementation(async ({ transactionId }: { transactionId: string }) => {
      await new Promise((r) => setTimeout(r, 20));
      return { success: true, checklists: envelopes.get(transactionId) };
    });
    (window.api as unknown as { cloudTodos: Mocks }).cloudTodos = {
      getForDeal: jest.fn(async () => cloudAnswer),
      dismissNotice: jest.fn().mockResolvedValue({ success: true }),
      history: jest.fn().mockResolvedValue({ success: true, rows: [] }),
      listRemoved: jest.fn().mockResolvedValue({ success: true, items: [] }),
      restore: jest.fn().mockResolvedValue({ success: true }),
      onChanged: jest.fn((cb: () => void) => {
        todoListeners.add(cb);
        return () => void todoListeners.delete(cb);
      }),
    };
    // BACKLOG-4273 F3: main's answer to a requested pull (cloudSyncService.requestPull).
    (window.api as unknown as { cloudSync: Mocks }).cloudSync = { pullNow: jest.fn(async () => ({ accepted: true })) };
  });

  const openDeal = async (address = ADDR_A) => {
    render(<TransactionList userId={USER_ID} provider="google" onClose={jest.fn()} />);
    await waitFor(() => expect(screen.getAllByText(address).length).toBeGreaterThan(0));
    fireEvent.click(screen.getAllByText(address)[0]);
    await screen.findByTestId("transaction-details-modal");
    await settle();
  };
  const openChecklistTab = async () => {
    fireEvent.click(screen.getByTestId("tab-checklist"));
    await waitFor(() => expect(modal().getAllByText("Call lender").length).toBeGreaterThan(0));
    await settle();
  };

  it("T2: Overview open while the pull lands, then Checklist: the AI app's row, its marker, and the counts that include it", async () => {
    await openDeal();
    const overview = () => within(screen.getByTestId("overview-checklist"));
    expect(overview().getByText("0 of 2 required done")).toBeInTheDocument();
    pullLands();
    await mainPass([TXN_A]);
    await settle();
    expect(overview().getByText("0 of 3 required done")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("tab-checklist"));
    await waitFor(() => expect(modal().getAllByText(AI_TITLE).length).toBeGreaterThan(0));
    await waitFor(() => expect(screen.getByTestId(`checklist-marker-${AI}`)).toBeInTheDocument());
    expect(screen.getByTestId("my-items-count")).toHaveTextContent("0 of 2 done");
    expect(modal().getAllByText("0 of 3 required done").length).toBeGreaterThan(0);
    expect(modal().getByText("includes 0 of 2 of your items")).toBeInTheDocument();
  });

  it("T3: Checklist open, one pass (both signals): exactly one checklists:get, the row appears in place", async () => {
    await openDeal();
    await openChecklistTab();
    expect(todoListeners.size).toBeGreaterThan(0);
    const gets = api().checklists.get.mock.calls.length;
    const modalBefore = screen.getByTestId("transaction-details-modal");
    pullLands();
    await mainPass([TXN_A]);
    await waitFor(() => expect(modal().getAllByText(AI_TITLE).length).toBeGreaterThan(0));
    await settle();
    expect(api().checklists.get.mock.calls.length - gets).toBe(1);
    expect(screen.getByTestId("transaction-details-modal")).toBe(modalBefore);
  });

  it("T10: Checklist open with the AI app's item pulled, a pulled tick on the other My item moves both counts", async () => {
    envelopes.set(TXN_A, AFTER());
    await openDeal();
    await openChecklistTab();
    expect(screen.getByTestId("my-items-count")).toHaveTextContent("0 of 2 done");
    expect(modal().getAllByText("0 of 3 required done").length).toBeGreaterThan(0);
    envelopes.set(TXN_A, TICKED());
    await mainPass([TXN_A]);
    await settle();
    expect(screen.getByTestId("my-items-count")).toHaveTextContent("1 of 2 done");
    expect(modal().getAllByText("1 of 3 required done").length).toBeGreaterThan(0);
    expect(modal().getByText("includes 1 of 2 of your items")).toBeInTheDocument();
  });

  it("T5: Checklist open, the deal-less signal alone: no checklists:get, the Keepr Cloud parts re-read", async () => {
    await openDeal();
    await openChecklistTab();
    expect(todoListeners.size).toBeGreaterThan(0);
    const gets = api().checklists.get.mock.calls.length;
    const reads = api().cloudTodos.getForDeal.mock.calls.length;
    await mainPass([]);
    await settle();
    expect(api().cloudTodos.getForDeal.mock.calls.length).toBeGreaterThan(reads);
    expect(api().checklists.get.mock.calls.length).toBe(gets);
  });

  it("T6: a per-deal signal for another deal re-reads nothing here", async () => {
    await openDeal();
    await openChecklistTab();
    const gets = api().checklists.get.mock.calls.length;
    pullLands();
    await mainPass([TXN_B]);
    await settle();
    expect(api().checklists.get.mock.calls.length).toBe(gets);
    expect(modal().queryAllByText(AI_TITLE)).toHaveLength(0);
  });

  // BACKLOG-4273 F3: opening a deal asks main for one Keepr Cloud pass now. The screen does not wait for it: it
  // renders the local database, and the pass's own signals (T2) bring the change in.
  it("T11: opening a deal asks for one pass (no arguments), and the deal renders without waiting for it", async () => {
    const pullNow = (window.api as unknown as { cloudSync: Mocks }).cloudSync.pullNow;
    pullNow.mockImplementation(() => new Promise(() => undefined));
    await openDeal();
    expect(pullNow).toHaveBeenCalledTimes(1);
    expect(pullNow.mock.calls[0]).toEqual([]);
    expect(within(screen.getByTestId("overview-checklist")).getByText("0 of 2 required done")).toBeInTheDocument();
    pullLands();
    await mainPass([TXN_A]);
    await settle();
    expect(within(screen.getByTestId("overview-checklist")).getByText("0 of 3 required done")).toBeInTheDocument();
    await openChecklistTab();
    expect(pullNow).toHaveBeenCalledTimes(1);
  });

  it("T12: leaving the deal and coming back asks again (each open is one ask; main applies the 15 s limit)", async () => {
    const pullNow = (window.api as unknown as { cloudSync: Mocks }).cloudSync.pullNow;
    await openDeal();
    expect(pullNow).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getAllByTestId("transaction-details-close")[0]);
    await waitFor(() => expect(screen.queryByTestId("transaction-details-modal")).not.toBeInTheDocument());
    fireEvent.click(screen.getAllByText(ADDR_A)[0]);
    await screen.findByTestId("transaction-details-modal");
    await settle();
    expect(pullNow).toHaveBeenCalledTimes(2);
  });
});
