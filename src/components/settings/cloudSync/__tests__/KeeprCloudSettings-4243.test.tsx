/**
 * BACKLOG-4243 PR-1 — Settings › Keepr Cloud (C1.2 UI half, C1.6, C1.7, tab
 * gating) and the R10 gate that no code reads cloud_* tables directly.
 */
import React from "react";
import fs from "fs";
import path from "path";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { KeeprCloudSettings } from "../KeeprCloudSettings";
import { KEEPR_CLOUD_COPY as C, NOTICE_TEXTS } from "../keeprCloudCopy";
import type { UseKeeprCloudSettings } from "../useKeeprCloudSettings";
import { visibleSettingsTabs } from "../../settingsTabs";
import type { CloudSyncView } from "../../../../../electron/types/ipc/window-api-cloud-sync";

const VIEW: CloudSyncView = {
  engineInstalled: true,
  status: "off",
  pausedReason: null,
  noticeVersion: 1,
  pendingDeals: 0,
  notSavedDeals: 0,
  onlineNotHereDeals: 0,
  otherInstalls: null,
  lastSavedAt: null,
  aiAppsAvailable: true,
};

function fakeCloud(view: CloudSyncView | null): UseKeeprCloudSettings {
  return {
    view,
    viewRead: true,
    busy: false,
    message: null,
    refresh: jest.fn(),
    turnOn: jest.fn().mockResolvedValue(true),
    confirmComputer: jest.fn().mockResolvedValue(true),
    turnOff: jest.fn().mockResolvedValue(true),
    forgetOtherProject: jest.fn().mockResolvedValue(true),
    retry: jest.fn().mockResolvedValue(true),
    openAiApps: jest.fn().mockResolvedValue(true),
    deleteOnlineNotHere: jest.fn().mockResolvedValue(true),
    deleteOldInstalls: jest.fn().mockResolvedValue(true),
    reclaimInstall: jest.fn().mockResolvedValue(true),
    useThisComputer: jest.fn().mockResolvedValue(true),
  };
}

describe("KeeprCloudSettings", () => {
  it("renders nothing when hidden or unreachable", () => {
    const { container, rerender } = render(<KeeprCloudSettings cloud={fakeCloud({ ...VIEW, status: "hidden" })} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<KeeprCloudSettings cloud={fakeCloud(null)} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("C1.7: no switch when the engine is not installed; positive: installed → switch", () => {
    const { rerender } = render(<KeeprCloudSettings cloud={fakeCloud({ ...VIEW, engineInstalled: false })} />);
    expect(screen.queryByRole("switch")).toBeNull();
    rerender(<KeeprCloudSettings cloud={fakeCloud(VIEW)} />);
    expect(screen.getByRole("switch", { name: C.switchLabel })).toBeInTheDocument();
  });

  it("BACKLOG-4274: no Sync now row while off or turning off, or without the engine; every other state has it", () => {
    const { rerender } = render(<KeeprCloudSettings cloud={fakeCloud(VIEW)} />);
    const shown = (view: Partial<CloudSyncView>) => {
      rerender(<KeeprCloudSettings cloud={fakeCloud({ ...VIEW, ...view })} />);
      return screen.queryByTestId("cloud-sync-row") !== null;
    };
    const EVERY: Record<CloudSyncView["status"], boolean> = {
      hidden: false, off: false, turning_off: false,
      on: true, error: true, paused: true, needs_confirmation: true, not_active: true, update_needed: true, other_computer: true,
    };
    for (const [status, want] of Object.entries(EVERY)) expect([status, shown({ status: status as CloudSyncView["status"] })]).toEqual([status, want]);
    expect(shown({ status: "on", engineInstalled: false })).toBe(false);
  });

  it("the other-account state is said once, by the section", () => {
    render(<KeeprCloudSettings cloud={fakeCloud({ ...VIEW, status: "paused", pausedReason: "identity" })} />);
    expect(screen.getByTestId("cloud-status")).toHaveTextContent(C.pausedOther);
  });

  it("C1.2: the switch shows the notice; Cancel sends nothing; Turn on sends the shown version", async () => {
    const cloud = fakeCloud(VIEW);
    render(<KeeprCloudSettings cloud={cloud} />);
    fireEvent.click(screen.getByRole("switch"));
    expect(await screen.findByText(NOTICE_TEXTS[1])).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: C.cancel }));
    expect(cloud.turnOn).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("switch"));
    fireEvent.click(await screen.findByRole("button", { name: C.turnOn }));
    await waitFor(() => expect(cloud.turnOn).toHaveBeenCalledWith(1));
  });

  it("notice v1 is the approved wording, sentence for sentence (BACKLOG-4245; BACKLOG-4263 Q4 (b) for the AI-app sentences)", () => {
    expect(NOTICE_TEXTS[1]).toBe(
      "Keepr Cloud keeps a copy of your data online (contacts, transaction details and communication). " +
        "AI apps you connect, like Claude or ChatGPT, can read this copy and change your todos. What they read is sent to that app's company. " +
        "Turning Keepr Cloud off deletes the online copy and disconnects every AI app.",
    );
  });

  it("notice v1 does not mention \"not uploaded\" or the contact list (BACKLOG-4245, BACKLOG-4274)", async () => {
    expect(NOTICE_TEXTS[1]).not.toContain("not uploaded");
    expect(NOTICE_TEXTS[1]).not.toContain("contact list");
    expect(NOTICE_TEXTS[1]).not.toMatch(/upload[a-z]* your [^.]*contact list/i);
    expect(NOTICE_TEXTS[1]).not.toContain("your contact list (");
    render(<KeeprCloudSettings cloud={fakeCloud(VIEW)} />);
    fireEvent.click(screen.getByRole("switch"));
    const shown = await screen.findByText(NOTICE_TEXTS[1]);
    expect(shown.textContent).not.toContain("not uploaded");
  });

  it("on: the switch asks to turn off; confirming calls turnOff", async () => {
    const cloud = fakeCloud({ ...VIEW, status: "on" });
    render(<KeeprCloudSettings cloud={cloud} />);
    expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("switch"));
    fireEvent.click(await screen.findByRole("button", { name: C.turnOffConfirmButton }));
    await waitFor(() => expect(cloud.turnOff).toHaveBeenCalled());
  });

  it("BACKLOG-4294: this version is too old for the account: the line says so and the switch can still turn Keepr Cloud off", () => {
    render(<KeeprCloudSettings cloud={fakeCloud({ ...VIEW, status: "on", pendingDeals: 3, tooOld: true })} />);
    expect(screen.getByTestId("cloud-status")).toHaveTextContent("Update Keepr to keep saving to Keepr Cloud. Until then, your changes stay on this computer.");
    expect(screen.getByRole("switch")).toBeChecked();
    expect(screen.getByRole("switch")).toBeEnabled();
  });

  it("update needed: the switch cannot turn on", () => {
    render(<KeeprCloudSettings cloud={fakeCloud({ ...VIEW, status: "update_needed", noticeVersion: null })} />);
    expect(screen.getByRole("switch")).toBeDisabled();
    expect(screen.getByText(C.updateNeeded)).toBeInTheDocument();
  });

  it("needs confirmation: one solid button saves this computer's deals", () => {
    const cloud = fakeCloud({ ...VIEW, status: "needs_confirmation" });
    render(<KeeprCloudSettings cloud={cloud} />);
    fireEvent.click(screen.getByRole("button", { name: C.saveThisComputer }));
    expect(cloud.confirmComputer).toHaveBeenCalled();
  });

  it("deals that could not be saved get their own status line, not 'Saving'", () => {
    render(<KeeprCloudSettings cloud={fakeCloud({ ...VIEW, status: "on", pendingDeals: 0, notSavedDeals: 2 })} />);
    expect(screen.getByTestId("cloud-not-saved")).toHaveTextContent(C.statusNotSaved(2));
    expect(screen.queryByText(/Saving/)).toBeNull();
  });

    it("D3: deals that could not be saved stay visible while others are still saving", () => {
    render(<KeeprCloudSettings cloud={fakeCloud({ ...VIEW, status: "on", pendingDeals: 3, notSavedDeals: 2 })} />);
    expect(screen.getByTestId("cloud-status")).toHaveTextContent(C.statusSaving(3));
    expect(screen.getByTestId("cloud-not-saved")).toHaveTextContent(C.statusNotSaved(2));
  });

  it("online-copy lines: 'saved online but not on this computer' and old installs, each with a solid Delete button", async () => {
    const cloud = fakeCloud({ ...VIEW, status: "on", onlineNotHereDeals: 3, otherInstalls: { deals: 214, lastSavedAt: "2026-11-03T10:00:00.000Z" } });
    render(<KeeprCloudSettings cloud={cloud} />);
    expect(screen.getByTestId("cloud-online-not-here")).toHaveTextContent(C.onlineNotHere(3));
    expect(screen.getByTestId("cloud-other-installs")).toHaveTextContent("Deals saved from another computer or an earlier install: 214");
    const buttons = screen.getAllByRole("button", { name: C.deleteThem });
    expect(buttons).toHaveLength(2);
    for (const b of buttons) expect(b.className).toContain("bg-sky-700");
    fireEvent.click(buttons[0]);
    fireEvent.click(await screen.findByRole("button", { name: C.deleteButton }));
    await waitFor(() => expect(cloud.deleteOnlineNotHere).toHaveBeenCalled());
    expect(cloud.deleteOldInstalls).not.toHaveBeenCalled();
  });

  it("N6: the old-installs Delete says the other computers' online copies are deleted", async () => {
    const cloud = fakeCloud({ ...VIEW, status: "on", otherInstalls: { deals: 5, lastSavedAt: "2026-09-03T10:00:00.000Z" } });
    render(<KeeprCloudSettings cloud={cloud} />);
    fireEvent.click(screen.getByRole("button", { name: C.deleteThem }));
    expect(await screen.findByText(C.deleteInstallsConfirm)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: C.deleteButton }));
    await waitFor(() => expect(cloud.deleteOldInstalls).toHaveBeenCalled());
  });

  // BACKLOG-4285: the "Manage AI apps" row became the AI apps block (KeeprAiApps-4285.test.tsx covers it, including
  // "Manage on the Keepr website" through cloud.openAiApps). Here: the block renders inside the section.
  it("AI apps block renders inside the Keepr Cloud section", async () => {
    const { container } = render(<KeeprCloudSettings cloud={fakeCloud(VIEW)} />);
    const block = container.querySelector("#settings-cloud #settings-ai-apps");
    expect(block).not.toBeNull();
    expect(screen.getByRole("heading", { name: C.aiAppsTitle })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId("ai-app-claude-checking")).toBeNull());
  });

  it("the tab shows only when main reports the section visible", () => {
    expect(visibleSettingsTabs(false, false, false).some((t) => t.id === "settings-cloud")).toBe(false);
    expect(visibleSettingsTabs(false, false, true).some((t) => t.id === "settings-cloud")).toBe(true);
  });
});

// ---------------------------------------------------------------- source gates
const ROOT = path.join(__dirname, "..", "..", "..", "..", "..");

function walk(dir: string, out: string[] = []): string[] {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) {
      if (e.name === "node_modules" || e.name === "__tests__") continue;
      walk(p, out);
    } else if (/\.(ts|tsx)$/.test(e.name) && !/\.test\.tsx?$/.test(e.name)) out.push(p);
  }
  return out;
}

describe("source gates", () => {
  const WINDOW_API = /window\.api/;
  const DIRECT_CLOUD_TABLE = /from\(\s*['"`]cloud_/;

  it("C1.6: no window.api in the Keepr Cloud components; positive: the renderer service has it", () => {
    const files = walk(path.join(ROOT, "src", "components", "settings", "cloudSync"));
    expect(files.length).toBeGreaterThan(2);
    expect(files.filter((f) => WINDOW_API.test(fs.readFileSync(f, "utf8")))).toEqual([]);
    expect(WINDOW_API.test(fs.readFileSync(path.join(ROOT, "src", "services", "cloudSyncService.ts"), "utf8"))).toBe(true);
  });

  it("R10: no code in electron/ or src/ reads a cloud_* table directly; positive: the pattern hits a planted line", () => {
    const files = [...walk(path.join(ROOT, "electron")), ...walk(path.join(ROOT, "src"))];
    expect(files.length).toBeGreaterThan(500);
    expect(files.filter((f) => DIRECT_CLOUD_TABLE.test(fs.readFileSync(f, "utf8")))).toEqual([]);
    expect(DIRECT_CLOUD_TABLE.test(`supabase.from('cloud_deals').select('id')`)).toBe(true);
    expect(DIRECT_CLOUD_TABLE.test(`client.from("cloud_deal_parties")`)).toBe(true);
  });
});
