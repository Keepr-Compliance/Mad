/**
 * BACKLOG-4274 — the "Sync now" row of Settings › Keepr Cloud. The renderer service is mocked at its module boundary;
 * main's answers are the shapes of electron/types/ipc/window-api-cloud-sync.ts (what main answers when:
 * electron/services/cloudSync/__tests__/cloudSyncSyncNow-4274.test.ts).
 */
import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { KeeprCloudSync, syncedLabel } from "../KeeprCloudSync";
import { SYNC_STATUS_POLL_MS } from "../useKeeprCloudSync";
import { KEEPR_CLOUD_COPY as C } from "../keeprCloudCopy";
import type { CloudSyncCannotSyncReason, CloudSyncNowResult, CloudSyncStatus } from "../../../../../electron/types/ipc/window-api-cloud-sync";

jest.mock("@/services/cloudSyncService", () => ({ __esModule: true, default: { syncNow: jest.fn(), syncStatus: jest.fn() } }));
// eslint-disable-next-line @typescript-eslint/no-require-imports
const svc = require("@/services/cloudSyncService").default as { syncNow: jest.Mock; syncStatus: jest.Mock };

const NOW = Date.parse("2026-12-10T12:00:00.000Z");
const S = 1_000;
const MIN = 60 * S;
const H = 60 * MIN;
const D = 24 * H;
const ago = (ms: number) => new Date(NOW - ms).toISOString();

const flush = () => act(async () => { for (let i = 0; i < 10; i++) await Promise.resolve(); });
const label = () => screen.getByTestId("cloud-last-synced").textContent;
const line = () => screen.getByTestId("cloud-sync-result").textContent;
const button = () => screen.getByRole("button");

async function show(props: Partial<React.ComponentProps<typeof KeeprCloudSync>> = {}) {
  const onEnded = jest.fn(async () => undefined);
  const el = (p: Partial<React.ComponentProps<typeof KeeprCloudSync>>) => <KeeprCloudSync status="on" busy={false} onEnded={onEnded} {...p} />;
  const r = render(el(props));
  await flush();
  return { onEnded, update: (p: Partial<React.ComponentProps<typeof KeeprCloudSync>>) => r.rerender(el(p)) };
}

/** Clicks; the pass ends when `end` is called. */
async function click() {
  let end: (r: CloudSyncNowResult) => void = () => undefined;
  svc.syncNow.mockImplementationOnce(() => new Promise((resolve) => (end = resolve)));
  fireEvent.click(button());
  await flush();
  return async (r: CloudSyncNowResult) => {
    await act(async () => end(r));
    await flush();
  };
}

beforeEach(() => {
  jest.useFakeTimers({ now: NOW });
  svc.syncNow.mockReset();
  svc.syncStatus.mockReset().mockResolvedValue({ lastSyncedAt: ago(8 * MIN), waitMs: 0 });
});
afterEach(() => jest.useRealTimers());

describe("the label's words", () => {
  it.each([
    [0, "Synced just now"],
    [59 * S, "Synced just now"],
    [60 * S - 1, "Synced just now"],
    [60 * S, "Synced 1 minute ago"],
    [2 * MIN - 1, "Synced 1 minute ago"],
    [2 * MIN, "Synced 2 minutes ago"],
    [59 * MIN, "Synced 59 minutes ago"],
    [60 * MIN - 1, "Synced 59 minutes ago"],
    [60 * MIN, "Synced 1 hour ago"],
    [2 * H, "Synced 2 hours ago"],
    [23 * H, "Synced 23 hours ago"],
    [24 * H - 1, "Synced 23 hours ago"],
    [24 * H, "Synced yesterday"],
    [2 * D - 1, "Synced yesterday"],
    [2 * D, "Synced 2 days ago"],
    [7 * D - 1, "Synced 6 days ago"],
    [7 * D, `Synced on ${new Date(NOW - 7 * D).toLocaleDateString()}`],
    // Two processes' clocks a moment apart; further ahead, the clock was set back after the pass.
    [-1, "Synced just now"],
    [-MIN, "Synced just now"],
    [-MIN - 1, "Not synced yet"],
    [-3 * D, "Not synced yet"],
  ])("%d ms ago: %s", (ms, want) => {
    expect(syncedLabel(ago(ms), NOW)).toBe(want);
  });

  it("no time, or one that cannot be read: Not synced yet", () => {
    expect(syncedLabel(null, NOW)).toBe("Not synced yet");
    expect(syncedLabel("", NOW)).toBe("Not synced yet");
  });
});

describe("the row", () => {
  it("shows no label before the first answer, then keeps it current while the screen is open", async () => {
    let answer: (v: unknown) => void = () => undefined;
    svc.syncStatus.mockImplementationOnce(() => new Promise((r) => (answer = r)));
    await show();
    expect(screen.queryByTestId("cloud-last-synced")).toBeNull();
    await act(async () => answer({ lastSyncedAt: ago(8 * MIN), waitMs: 0 }));
    expect(label()).toBe("Synced 8 minutes ago");
    // Time passes with no new pass; then a background pass succeeds.
    await act(async () => void jest.advanceTimersByTime(MIN));
    expect(label()).toBe("Synced 9 minutes ago");
    svc.syncStatus.mockResolvedValue({ lastSyncedAt: new Date(NOW + MIN).toISOString(), waitMs: 0 });
    await act(async () => void jest.advanceTimersByTime(SYNC_STATUS_POLL_MS));
    expect(label()).toBe("Synced just now");
  });

  it("main cannot be reached: the time stays and still ages", async () => {
    await show();
    svc.syncStatus.mockResolvedValue(null);
    await act(async () => void jest.advanceTimersByTime(MIN));
    expect(label()).toBe("Synced 9 minutes ago");
  });

  it("a click: disabled and Syncing… until the pass ends; success moves the label and re-enables the button", async () => {
    const { onEnded } = await show();
    expect(button()).toHaveTextContent("Sync now");
    const end = await click();
    expect(button()).toBeDisabled();
    expect(button()).toHaveTextContent("Syncing…");
    fireEvent.click(button());
    expect(svc.syncNow).toHaveBeenCalledTimes(1);
    expect(label()).toBe("Synced 8 minutes ago");
    svc.syncStatus.mockResolvedValue({ lastSyncedAt: ago(0), waitMs: 0 });
    await end({ state: "synced" });
    expect(label()).toBe("Synced just now");
    expect(line()).toBe("");
    expect(button()).toBeEnabled();
    expect(button()).toHaveTextContent("Sync now");
    expect(onEnded).toHaveBeenCalledTimes(1);
  });

  it("a failed pass: one sentence, the label stays, the button works again; a later success removes the sentence", async () => {
    await show();
    const end = await click();
    await end({ state: "failed" });
    expect(line()).toBe("Sync did not finish. Keepr will try again soon.");
    expect(label()).toBe("Synced 8 minutes ago");
    expect(button()).toBeEnabled();
    svc.syncStatus.mockResolvedValue({ lastSyncedAt: ago(0), waitMs: 0 });
    await act(async () => void jest.advanceTimersByTime(SYNC_STATUS_POLL_MS));
    expect(line()).toBe("");
  });

  it("a new click removes the earlier sentence; so does another action of the section", async () => {
    const { update } = await show();
    await (await click())({ state: "failed" });
    const end = await click();
    expect(line()).toBe("");
    await end({ state: "failed" });
    expect(line()).toBe(C.syncFailed);
    update({ busy: true });
    expect(button()).toBeDisabled();
    update({ busy: false });
    expect(line()).toBe("");
  });

  it("stopped by a turn-off or sign-out: no sentence", async () => {
    await show();
    await (await click())({ state: "stopped" });
    expect(line()).toBe("");
    expect(button()).toBeEnabled();
  });

  const SENTENCES: Record<CloudSyncCannotSyncReason, string> = {
    // The section says these itself.
    off: "",
    turning_off: "",
    other_account: "",
    needs_confirmation: 'Click "Save this computer\'s deals" first.',
    signed_out: "Sign in to sync.",
    offline: "No internet connection.",
    other_computer: "Keepr Cloud is saving from another computer.",
    install_removed: 'Click "Save this computer\'s deals again" first.',
    other_project: "This profile saves to a different Keepr Cloud.",
    update_needed: "Update Keepr to sync.",
    paused: "Keepr Cloud is paused.",
  };
  it.each(Object.entries(SENTENCES))("cannot run (%s): its sentence, even when the section's status changes with it", async (reason, sentence) => {
    // As Settings does: the section read after the sync brings the new status down as a prop.
    function Section() {
      const [status, setStatus] = React.useState<CloudSyncStatus>("on");
      return <KeeprCloudSync status={status} busy={false} onEnded={async () => setStatus("paused")} />;
    }
    render(<Section />);
    await flush();
    await (await click())({ state: "cannot_run", reason: reason as CloudSyncCannotSyncReason });
    expect(line()).toBe(sentence);
    expect(button()).toBeEnabled();
    expect(label()).toBe("Synced 8 minutes ago");
  });

  it("after a sync the button stays disabled for as long as main says, then works; a reopened screen too", async () => {
    await show();
    const end = await click();
    svc.syncStatus.mockResolvedValue({ lastSyncedAt: ago(0), waitMs: 9_000 });
    await end({ state: "synced" });
    expect(button()).toBeDisabled();
    expect(button()).toHaveTextContent("Sync now");
    await act(async () => void jest.advanceTimersByTime(8_999));
    expect(button()).toBeDisabled();
    await act(async () => void jest.advanceTimersByTime(1));
    expect(button()).toBeEnabled();
  });

  it("a click main refused as too soon: no sentence", async () => {
    await show();
    await (await click())({ state: "recent" });
    expect(line()).toBe("");
  });

  it("the sentences name the buttons as they are written", () => {
    expect(C.cannotSync.needs_confirmation).toContain(`"${C.saveThisComputer}"`);
    expect(C.cannotSync.install_removed).toContain(`"${C.reclaim}"`);
  });

  it("the button is filled and bordered", async () => {
    await show();
    expect(button().className).toMatch(/\bbg-white\b/);
    expect(button().className).toMatch(/\bborder-gray-300\b/);
  });

  it("closing the screen stops the reads", async () => {
    const r = render(<KeeprCloudSync status="on" busy={false} onEnded={jest.fn()} />);
    await flush();
    r.unmount();
    const reads = svc.syncStatus.mock.calls.length;
    jest.advanceTimersByTime(5 * SYNC_STATUS_POLL_MS);
    expect(svc.syncStatus).toHaveBeenCalledTimes(reads);
  });
});
