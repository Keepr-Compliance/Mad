/**
 * BACKLOG-4273 (D1) — the dashboard's Recent and Todo panels read again when a Keepr Cloud pass changed todos on this
 * computer (`cloud-todos:changed`, deal-less on purpose: the dashboard shows every deal). Before, they read only on
 * mount and when the transactions view closed, so an AI app's add showed only after leaving the screen.
 *
 * Wrong implementation this catches: no subscription (the panels stay stale until a remount).
 */
import React from "react";
import { act, render, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";
import { DashboardPanels } from "../DashboardPanels";

/* eslint-disable @typescript-eslint/no-explicit-any */
const api = () => (window as any).api;
let todoListeners: Set<() => void>;

beforeEach(() => {
  jest.clearAllMocks();
  todoListeners = new Set();
  api().featureGate.strictState.mockResolvedValue("allowed");
  api().transactions.getRecentlyOpened.mockResolvedValue({ success: true, transactions: [] });
  api().checklists.listOpenRequired.mockResolvedValue({ success: true, result: { totalCount: 0, items: [] } });
  api().preferences.get.mockResolvedValue({ success: true, preferences: { dashboard: { showTodo: true } }, source: "cloud" });
  api().cloudTodos = {
    onChanged: jest.fn((cb: () => void) => {
      todoListeners.add(cb);
      return () => void todoListeners.delete(cb);
    }),
  };
});

afterEach(() => {
  delete api().cloudTodos;
});

it("D1: cloud-todos:changed re-reads both Recent and Todo", async () => {
  render(<DashboardPanels userId="user-1" onOpenTransaction={jest.fn()} onViewTransactions={jest.fn()} />);
  await waitFor(() => expect(api().transactions.getRecentlyOpened).toHaveBeenCalled());
  await waitFor(() => expect(api().checklists.listOpenRequired).toHaveBeenCalled());
  await act(async () => void (await new Promise((r) => setTimeout(r, 30))));
  const recent = api().transactions.getRecentlyOpened.mock.calls.length;
  const todo = api().checklists.listOpenRequired.mock.calls.length;
  expect(todoListeners.size).toBeGreaterThan(0);
  await act(async () => {
    for (const cb of Array.from(todoListeners)) cb();
  });
  await waitFor(() => expect(api().transactions.getRecentlyOpened.mock.calls.length).toBe(recent + 1));
  await waitFor(() => expect(api().checklists.listOpenRequired.mock.calls.length).toBe(todo + 1));
});

it("unmounting unsubscribes", async () => {
  const view = render(<DashboardPanels userId="user-1" onOpenTransaction={jest.fn()} onViewTransactions={jest.fn()} />);
  await waitFor(() => expect(todoListeners.size).toBeGreaterThan(0));
  view.unmount();
  expect(todoListeners.size).toBe(0);
});
