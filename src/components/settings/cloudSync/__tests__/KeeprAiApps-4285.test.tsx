/**
 * BACKLOG-4285: Settings › Keepr Cloud › AI apps (KeeprAiApps + useAiApps). The renderer service is mocked; its
 * answers use the AiAppsStatus shape main returns (electron/types/ipc/window-api-cloud-sync.ts, built in
 * electron/services/cloudSync/aiApps.ts). Fake timers drive the poller.
 */
import React from "react";
import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { KeeprAiApps } from "../KeeprAiApps";
import { useAiApps } from "../useAiApps";
import { KEEPR_CLOUD_COPY as C } from "../keeprCloudCopy";
import type { AiAppsStatus, CloudSyncStatus, CloudSyncView } from "../../../../../electron/types/ipc/window-api-cloud-sync";

jest.mock("@/services/cloudSyncService", () => ({
  __esModule: true,
  default: {
    aiAppsStatus: jest.fn(),
    aiAppsDisconnect: jest.fn(),
    aiAppsOpen: jest.fn(),
  },
}));
// eslint-disable-next-line @typescript-eslint/no-require-imports
const svc = require("@/services/cloudSyncService").default as Record<"aiAppsStatus" | "aiAppsDisconnect" | "aiAppsOpen", jest.Mock>;

const VIEW: CloudSyncView = {
  engineInstalled: true,
  status: "on",
  pausedReason: null,
  noticeVersion: 1,
  pendingDeals: 0,
  notSavedDeals: 0,
  onlineNotHereDeals: 0,
  otherInstalls: null,
  lastSavedAt: null,
  aiAppsAvailable: true,
};

// Differs from the portal address on purpose: the Copy must write the status's own address.
const ADDRESS = "https://mcp.keeprcompliance.com/api/mcp";
const NONE: AiAppsStatus = { success: true, service: "on", address: ADDRESS, connected: { claude: false, chatgpt: false } };
const CLAUDE: AiAppsStatus = { ...NONE, connected: { claude: true, chatgpt: false } };
const BOTH: AiAppsStatus = { ...NONE, connected: { claude: true, chatgpt: true } };
const UNKNOWN: AiAppsStatus = { success: true, service: "unreachable", address: null, connected: null };

const calls = () => svc.aiAppsStatus.mock.calls.length;

async function settle() {
  await act(async () => {
    for (let i = 0; i < 5; i++) await Promise.resolve();
  });
}

async function advance(ms: number) {
  for (let t = 0; t < ms; t += 1_000) {
    await act(async () => {
      jest.advanceTimersByTime(1_000);
    });
    await settle();
  }
}

async function mount(view: CloudSyncView = VIEW, onManage = jest.fn()) {
  const r = render(<KeeprAiApps view={view} onManage={onManage} />);
  await settle();
  return { ...r, onManage };
}

const connectBtn = (name: string) => screen.getByRole("button", { name: C.connectApp(name) });
const waitingLine = (name: string) => screen.queryByText(C.waiting(name));

async function openClaude() {
  fireEvent.click(connectBtn("Claude"));
  fireEvent.click(screen.getByRole("button", { name: C.openApp("Claude") }));
  await settle();
}

beforeEach(() => {
  jest.useFakeTimers();
  svc.aiAppsStatus.mockReset().mockResolvedValue(NONE);
  svc.aiAppsDisconnect.mockReset().mockResolvedValue({ success: true });
  svc.aiAppsOpen.mockReset().mockResolvedValue({ success: true });
});

afterEach(() => {
  jest.useRealTimers();
});

describe("KeeprAiApps", () => {
  it("R1: Connect opens the panel; pressed again it closes", async () => {
    await mount();
    expect(screen.queryByLabelText(C.addressLabel)).toBeNull();
    fireEvent.click(connectBtn("Claude"));
    expect(screen.getByLabelText(C.addressLabel)).toHaveValue(ADDRESS);
    expect(screen.getByText(C.stepClaude)).toBeInTheDocument();
    fireEvent.click(connectBtn("Claude"));
    expect(screen.queryByLabelText(C.addressLabel)).toBeNull();
  });

  it("R2: Copy writes the status address, then reads Copied", async () => {
    const writeText = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await mount();
    fireEvent.click(connectBtn("Claude"));
    fireEvent.click(screen.getByRole("button", { name: C.copy }));
    await settle();
    expect(writeText).toHaveBeenCalledWith(ADDRESS);
    expect(screen.getByRole("button", { name: C.copied })).toBeInTheDocument();
  });

  it("R3: waiting polls every 5 s; Connected when true; then no further call over 60 s", async () => {
    await mount();
    expect(calls()).toBe(1);
    await openClaude();
    expect(svc.aiAppsOpen).toHaveBeenCalledWith("claude");
    expect(waitingLine("Claude")).toBeInTheDocument();
    await advance(5_000);
    expect(calls()).toBe(2);
    await advance(5_000);
    expect(calls()).toBe(3);
    svc.aiAppsStatus.mockResolvedValue(CLAUDE);
    await advance(5_000);
    expect(calls()).toBe(4);
    expect(screen.getByTestId("ai-app-claude-status")).toHaveTextContent(C.connected);
    expect(waitingLine("Claude")).toBeNull();
    await advance(60_000);
    expect(calls()).toBe(4);
  });

  it("R3b: after Connected then Disconnect, the row shows Connect with its panel closed", async () => {
    await mount();
    await openClaude();
    svc.aiAppsStatus.mockResolvedValue(CLAUDE);
    await advance(5_000);
    expect(screen.getByTestId("ai-app-claude-status")).toHaveTextContent(C.connected);
    fireEvent.click(screen.getByRole("button", { name: C.menuAria("Claude") }));
    fireEvent.click(screen.getByRole("menuitem", { name: C.disconnectAria("Claude") }));
    svc.aiAppsStatus.mockResolvedValue(NONE);
    fireEvent.click(screen.getByRole("button", { name: C.disconnectButton }));
    await settle();
    expect(connectBtn("Claude")).toBeEnabled();
    expect(screen.queryByTestId("ai-app-claude-panel")).toBeNull();
  });

  it("SF-1 (renderer): the first call and the first call after Open read the address; other polls reuse it", async () => {
    await mount();
    await openClaude();
    await advance(10_000);
    expect(svc.aiAppsStatus.mock.calls.map((c) => c[0])).toEqual([true, true, false]);
  });

  it("R4: no polling without waiting (panel closed, or open without Open) over 120 s", async () => {
    await mount();
    await advance(120_000);
    expect(calls()).toBe(1);
    fireEvent.click(connectBtn("Claude"));
    await advance(120_000);
    expect(calls()).toBe(1);
  });

  it("R5: after 10 minutes of waiting, polling stops and the waiting line goes", async () => {
    await mount();
    await openClaude();
    await advance(600_000);
    expect(waitingLine("Claude")).toBeNull();
    const at = calls();
    expect(at).toBeGreaterThan(100);
    await advance(60_000);
    expect(calls()).toBe(at);
  });

  it("R5b: the 10 minutes count from the LAST press of Open", async () => {
    await mount();
    await openClaude();
    await advance(480_000);
    fireEvent.click(screen.getByRole("button", { name: C.openApp("Claude") }));
    await settle();
    await advance(300_000);
    expect(waitingLine("Claude")).not.toBeNull();
    await advance(300_000);
    expect(waitingLine("Claude")).toBeNull();
  });

  it("R6b: under StrictMode (as production renders) the status answer is applied", async () => {
    render(
      <React.StrictMode>
        <KeeprAiApps view={VIEW} onManage={jest.fn()} />
      </React.StrictMode>,
    );
    await settle();
    expect(calls()).toBeGreaterThanOrEqual(1);
    expect(connectBtn("Claude").hasAttribute("disabled")).toBe(false);
    expect(screen.queryByText(C.checking)).toBeNull();
  });

  it("R6: unmount stops polling", async () => {
    const { unmount } = await mount();
    await openClaude();
    await advance(10_000);
    const at = calls();
    unmount();
    await advance(60_000);
    expect(calls()).toBe(at);
  });

  const STATUSES: Array<[CloudSyncStatus, boolean, string | null]> = [
    ["on", true, null],
    ["error", true, null],
    ["needs_confirmation", true, null],
    ["other_computer", true, null],
    ["off", false, C.aiNeedsCloud],
    ["turning_off", false, C.aiNeedsCloud],
    ["paused", false, C.aiCloudNotReady],
    ["not_active", false, C.aiCloudNotReady],
    ["update_needed", false, C.aiCloudNotReady],
  ];

  it.each(STATUSES)("R7: view.status %s → Connect enabled %s, line %s, one status call", async (status, enabled, line) => {
    await mount({ ...VIEW, status });
    expect(calls()).toBe(1);
    expect(connectBtn("Claude").hasAttribute("disabled")).toBe(!enabled);
    expect(connectBtn("ChatGPT").hasAttribute("disabled")).toBe(!enabled);
    if (line) expect(screen.getByTestId("ai-apps-line")).toHaveTextContent(line);
    else expect(screen.queryByTestId("ai-apps-line")).toBeNull();
  });

  it("R7: the sweep covers every status except hidden (10 values)", () => {
    expect(STATUSES.length + 1).toBe(10);
  });

  it("R7: a connected app stays connected, with its menu, while Keepr Cloud is off", async () => {
    svc.aiAppsStatus.mockResolvedValue(CLAUDE);
    await mount({ ...VIEW, status: "off" });
    expect(screen.getByTestId("ai-app-claude-status")).toHaveTextContent(C.connected);
    expect(screen.getByRole("button", { name: C.menuAria("Claude") })).toBeInTheDocument();
  });

  it("R7/R8: AI apps unavailable in this build → disabled, aiOff, no status call", async () => {
    await mount({ ...VIEW, aiAppsAvailable: false });
    expect(calls()).toBe(0);
    expect(connectBtn("Claude")).toBeDisabled();
    expect(screen.getByTestId("ai-apps-line")).toHaveTextContent(C.aiOff);
  });

  it("R8: service off → disabled, aiOff", async () => {
    svc.aiAppsStatus.mockResolvedValue({ success: true, service: "off", address: null, connected: { claude: false, chatgpt: false } });
    await mount();
    expect(connectBtn("Claude")).toBeDisabled();
    expect(screen.getByTestId("ai-apps-line")).toHaveTextContent(C.aiOff);
  });

  it("R9: Disconnect opens a confirm; Cancel sends nothing; confirm disconnects claude and re-reads", async () => {
    svc.aiAppsStatus.mockResolvedValue(CLAUDE);
    await mount();
    fireEvent.click(screen.getByRole("button", { name: C.menuAria("Claude") }));
    fireEvent.click(screen.getByRole("menuitem", { name: C.disconnectAria("Claude") }));
    expect(svc.aiAppsDisconnect).not.toHaveBeenCalled();
    expect(screen.getByText(C.disconnectConfirm("Claude"))).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: C.cancel }));
    await settle();
    expect(svc.aiAppsDisconnect).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: C.menuAria("Claude") }));
    fireEvent.click(screen.getByRole("menuitem", { name: C.disconnectAria("Claude") }));
    svc.aiAppsStatus.mockResolvedValue(NONE);
    fireEvent.click(screen.getByRole("button", { name: C.disconnectButton }));
    await settle();
    expect(svc.aiAppsDisconnect.mock.calls).toEqual([["claude"]]);
    expect(calls()).toBe(2);
    expect(connectBtn("Claude")).toBeEnabled();
  });

  it("R9: a failed disconnect shows its line; impersonating shows the support-session line", async () => {
    svc.aiAppsStatus.mockResolvedValue(CLAUDE);
    svc.aiAppsDisconnect.mockResolvedValueOnce({ success: false, error: "failed" }).mockResolvedValueOnce({ success: false, error: "impersonating" });
    await mount();
    for (const expected of [C.disconnectFailed, C.disconnectSupportSession]) {
      fireEvent.click(screen.getByRole("button", { name: C.menuAria("Claude") }));
      fireEvent.click(screen.getByRole("menuitem", { name: C.disconnectAria("Claude") }));
      fireEvent.click(screen.getByRole("button", { name: C.disconnectButton }));
      await settle();
      expect(screen.getByTestId("ai-app-claude-message")).toHaveTextContent(expected);
    }
  });

  it("Manage on the Keepr website opens the portal page through the existing action", async () => {
    svc.aiAppsStatus.mockResolvedValue(CLAUDE);
    const { onManage } = await mount();
    fireEvent.click(screen.getByRole("button", { name: C.menuAria("Claude") }));
    fireEvent.click(screen.getByRole("menuitem", { name: C.manageOnWebsite }));
    expect(onManage).toHaveBeenCalledTimes(1);
  });

  it("R10: Gemini is a disabled Coming soon", async () => {
    await mount();
    expect(screen.getByRole("button", { name: C.comingSoon })).toBeDisabled();
  });

  it("R12: an unknown answer shows aiUnreachable and no enabled Connect; while waiting it keeps waiting", async () => {
    svc.aiAppsStatus.mockResolvedValue(UNKNOWN);
    const { unmount } = await mount();
    expect(screen.getByTestId("ai-apps-line")).toHaveTextContent(C.aiUnreachable);
    expect(connectBtn("Claude")).toBeDisabled();
    unmount();

    svc.aiAppsStatus.mockReset().mockResolvedValue(NONE);
    await mount();
    await openClaude();
    svc.aiAppsStatus.mockResolvedValue({ ...UNKNOWN, connected: null, service: "on", address: ADDRESS });
    await advance(5_000);
    expect(waitingLine("Claude")).toBeInTheDocument();
    svc.aiAppsStatus.mockResolvedValue(UNKNOWN);
    await advance(5_000);
    expect(waitingLine("Claude")).toBeInTheDocument();
    expect(screen.getByLabelText(C.addressLabel)).toBeInTheDocument();
  });

  it("R13: a call pending 30 s: no second call across six ticks and three focus events", async () => {
    await mount();
    await openClaude();
    svc.aiAppsStatus.mockImplementation(() => new Promise(() => undefined));
    await advance(5_000);
    expect(calls()).toBe(2);
    for (let i = 0; i < 6; i++) {
      await advance(5_000);
      if (i % 2 === 0) {
        act(() => {
          window.dispatchEvent(new Event("focus"));
        });
        await settle();
      }
    }
    expect(calls()).toBe(2);
  });

  it("R14: both waiting → one call per 5 s; Claude connects, polling continues until ChatGPT connects", async () => {
    await mount();
    await openClaude();
    fireEvent.click(connectBtn("ChatGPT"));
    fireEvent.click(screen.getByRole("button", { name: C.openApp("ChatGPT") }));
    await settle();
    const at = calls();
    await advance(10_000);
    expect(calls()).toBe(at + 2);
    svc.aiAppsStatus.mockResolvedValue(CLAUDE);
    await advance(5_000);
    expect(screen.getByTestId("ai-app-claude-status")).toHaveTextContent(C.connected);
    expect(waitingLine("ChatGPT")).toBeInTheDocument();
    await advance(10_000);
    expect(calls()).toBe(at + 5);
    svc.aiAppsStatus.mockResolvedValue(BOTH);
    await advance(5_000);
    expect(screen.getByTestId("ai-app-chatgpt-status")).toHaveTextContent(C.connected);
    const done = calls();
    await advance(30_000);
    expect(calls()).toBe(done);
  });

  it("R15: Connected, then a focus 30 s later reads false → the row shows Connect", async () => {
    svc.aiAppsStatus.mockResolvedValue(CLAUDE);
    await mount();
    expect(screen.getByTestId("ai-app-claude-status")).toHaveTextContent(C.connected);
    svc.aiAppsStatus.mockResolvedValue(NONE);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await settle();
    expect(calls()).toBe(1);
    await advance(31_000);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await settle();
    expect(calls()).toBe(2);
    expect(connectBtn("Claude")).toBeEnabled();
  });

  it("R16: signed_out during waiting stops polling", async () => {
    await mount();
    await openClaude();
    svc.aiAppsStatus.mockResolvedValue({ success: false, error: "signed_out", service: "unreachable", address: null, connected: null });
    await advance(5_000);
    const at = calls();
    expect(waitingLine("Claude")).toBeNull();
    await advance(60_000);
    expect(calls()).toBe(at);
  });

  it("R17: while a disconnect is pending, a second press sends nothing", async () => {
    svc.aiAppsStatus.mockResolvedValue(CLAUDE);
    let finish: (v: unknown) => void = () => undefined;
    svc.aiAppsDisconnect.mockImplementation(() => new Promise((res) => (finish = res)));
    await mount();
    fireEvent.click(screen.getByRole("button", { name: C.menuAria("Claude") }));
    fireEvent.click(screen.getByRole("menuitem", { name: C.disconnectAria("Claude") }));
    const confirm = screen.getByRole("button", { name: C.disconnectButton });
    fireEvent.click(confirm);
    await settle();
    fireEvent.click(confirm);
    await settle();
    expect(svc.aiAppsDisconnect).toHaveBeenCalledTimes(1);
    expect(confirm).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: C.menuAria("Claude") }));
    expect(screen.getByRole("menuitem", { name: C.disconnectAria("Claude") })).toBeDisabled();
    await act(async () => {
      finish({ success: true });
    });
    await settle();
  });

  it("R17 (hook): a second disconnect while one is pending sends nothing", async () => {
    svc.aiAppsStatus.mockResolvedValue(CLAUDE);
    svc.aiAppsDisconnect.mockImplementation(() => new Promise(() => undefined));
    const { result } = renderHook(() => useAiApps(true));
    await settle();
    act(() => {
      void result.current.disconnect("claude");
    });
    act(() => {
      void result.current.disconnect("claude");
    });
    await settle();
    expect(svc.aiAppsDisconnect).toHaveBeenCalledTimes(1);
  });

  it("closing the panel of the only waiting app stops polling", async () => {
    await mount();
    await openClaude();
    await advance(5_000);
    const at = calls();
    fireEvent.click(connectBtn("Claude"));
    await advance(30_000);
    expect(calls()).toBe(at);
  });

  it("a focus while waiting reads when the last call is 5 s old or more", async () => {
    await mount();
    await advance(10_000);
    expect(calls()).toBe(1);
    await openClaude();
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await settle();
    expect(calls()).toBe(2);
  });

  describe("BACKLOG-4297: the brokerage has turned AI app connections off", () => {
    const LINE = "Your brokerage has turned off AI app connections.";
    const off = (s: AiAppsStatus): AiAppsStatus => ({ ...s, brokerageOff: true });
    const line = () => screen.queryByTestId("ai-apps-line")?.textContent ?? null;

    it("nothing connected: the line, both Connects disabled, a press opens nothing", async () => {
      svc.aiAppsStatus.mockResolvedValue(off(NONE));
      await mount();
      expect(line()).toBe(LINE);
      expect(connectBtn("Claude")).toBeDisabled();
      expect(connectBtn("ChatGPT")).toBeDisabled();
      fireEvent.click(connectBtn("Claude"));
      expect(screen.queryByLabelText(C.addressLabel)).toBeNull();
    });

    it("one or both apps connected: the line shows, the apps stay Connected", async () => {
      svc.aiAppsStatus.mockResolvedValue(off(CLAUDE));
      const { unmount } = await mount();
      expect(line()).toBe(LINE);
      expect(screen.getByTestId("ai-app-claude-status")).toHaveTextContent(C.connected);
      expect(connectBtn("ChatGPT")).toBeDisabled();
      unmount();
      svc.aiAppsStatus.mockResolvedValue(off(BOTH));
      await mount();
      expect(line()).toBe(LINE);
      expect(screen.getByTestId("ai-app-chatgpt-status")).toHaveTextContent(C.connected);
    });

    it("Disconnect still works", async () => {
      svc.aiAppsStatus.mockResolvedValue(off(CLAUDE));
      await mount();
      fireEvent.click(screen.getByRole("button", { name: C.menuAria("Claude") }));
      const item = screen.getByRole("menuitem", { name: C.disconnectAria("Claude") });
      expect(item).toBeEnabled();
      fireEvent.click(item);
      svc.aiAppsStatus.mockResolvedValue(off(NONE));
      fireEvent.click(screen.getByRole("button", { name: C.disconnectButton }));
      await settle();
      expect(svc.aiAppsDisconnect.mock.calls).toEqual([["claude"]]);
      expect(connectBtn("Claude")).toBeDisabled();
      expect(line()).toBe(LINE);
    });

    it.each<CloudSyncStatus>(["on", "off", "turning_off", "paused", "not_active", "update_needed"])("view.status %s: this line, never the Keepr Cloud one", async (status) => {
      svc.aiAppsStatus.mockResolvedValue(off(NONE));
      await mount({ ...VIEW, status });
      expect(line()).toBe(LINE);
    });

    it("it also comes before a list or an address that could not be read", async () => {
      svc.aiAppsStatus.mockResolvedValue(off(UNKNOWN));
      await mount();
      expect(line()).toBe(LINE);
    });

    it("it also comes before the AI connection switched off on the server", async () => {
      svc.aiAppsStatus.mockResolvedValue(off({ ...NONE, service: "off", address: null }));
      await mount();
      expect(line()).toBe(LINE);
    });

    it("AI apps unavailable in this build stays first", async () => {
      await mount({ ...VIEW, aiAppsAvailable: false });
      expect(line()).toBe(C.aiOff);
    });

    it("ends a running wait: no waiting line, no panel, no further poll", async () => {
      await mount();
      await openClaude();
      expect(waitingLine("Claude")).not.toBeNull();
      svc.aiAppsStatus.mockResolvedValue(off(NONE));
      await advance(5_000);
      expect(waitingLine("Claude")).toBeNull();
      expect(screen.queryByTestId("ai-app-claude-panel")).toBeNull();
      expect(connectBtn("Claude")).toBeDisabled();
      const at = calls();
      await advance(60_000);
      expect(calls()).toBe(at);
    });

    it("turned back on, seen at the next focus: Connect is back, with its panel closed", async () => {
      await mount();
      await openClaude();
      svc.aiAppsStatus.mockResolvedValue(off(NONE));
      await advance(5_000);
      svc.aiAppsStatus.mockResolvedValue(NONE);
      await advance(31_000);
      act(() => {
        window.dispatchEvent(new Event("focus"));
      });
      await settle();
      expect(line()).toBeNull();
      expect(connectBtn("Claude")).toBeEnabled();
      expect(screen.queryByTestId("ai-app-claude-panel")).toBeNull();
    });
  });
});
