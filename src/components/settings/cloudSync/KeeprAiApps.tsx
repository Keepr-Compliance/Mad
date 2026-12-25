/**
 * Settings › Keepr Cloud › AI apps — BACKLOG-4285.
 *
 * One row per app, built from the same ConnectionControl / ConnectionMenu as Emails › Sources: a blue "Connect" while
 * not connected, a green dot + "Connected" and a menu (Disconnect, Manage on the Keepr website) while connected.
 * Connect opens a panel with the Keepr address, Copy, and "Open <app>"; after Open the block waits for the app.
 * Gemini is a disabled "Coming soon". State: useAiApps. Wording: keeprCloudCopy.ts.
 */
import React, { useState } from "react";
import { ConnectionControl } from "../ConnectionControl";
import { SettingsConfirm } from "./SettingsConfirm";
import { KEEPR_CLOUD_COPY as C } from "./keeprCloudCopy";
import { aiBlockReason, aiRowState, useAiApps, type AiRowState, type UseAiApps } from "./useAiApps";
import type { AiAppId, CloudSyncView } from "../../../../electron/types/ipc/window-api-cloud-sync";

const APPS: readonly AiAppId[] = ["claude", "chatgpt"];

const BLOCK_LINE: Record<Exclude<ReturnType<typeof aiBlockReason>, null>, string> = {
  off: C.aiOff,
  brokerage_off: C.aiBrokerageOff,
  needs_cloud: C.aiNeedsCloud,
  cloud_not_ready: C.aiCloudNotReady,
  unreachable: C.aiUnreachable,
};

const BLUE_BUTTON =
  "px-3 py-2 bg-blue-500 hover:bg-blue-600 text-white text-sm font-medium rounded transition-all disabled:opacity-50 disabled:cursor-not-allowed";

function AppTile({ name }: { name: string }): React.ReactElement {
  return (
    <span
      className="w-5 h-5 rounded bg-gray-200 text-gray-500 text-[11px] font-semibold flex items-center justify-center"
      aria-hidden="true"
    >
      {name.charAt(0)}
    </span>
  );
}

function AppRow({
  app,
  state,
  ai,
  onAskDisconnect,
  onManage,
}: {
  app: AiAppId;
  state: AiRowState;
  ai: UseAiApps;
  onAskDisconnect: (app: AiAppId) => void;
  onManage: () => void;
}): React.ReactElement {
  const name = C.appNames[app];
  const panelOpen = state === "panel_open" || state === "waiting";
  const control =
    state === "checking" ? "checking" : state === "connected" ? "connected" : "disconnected";
  const message = ai.message && ai.message.app === app ? ai.message.kind : null;
  return (
    <div className="p-3 rounded border bg-white border-gray-200" data-testid={`ai-app-${app}`}>
      <div className={`flex items-center justify-between${panelOpen || message ? " mb-2" : ""}`}>
        <div className="flex items-center gap-2">
          <AppTile name={name} />
          <h4 className="text-sm font-medium text-gray-900">{name}</h4>
        </div>
        <ConnectionControl
          state={control}
          testIdBase={`ai-app-${app}`}
          connectLabel={C.connectApp(name)}
          onConnect={() => ai.togglePanel(app)}
          connectDisabled={state === "blocked"}
          checkingContent={C.checking}
          connectedLabel={C.connected}
          menuAriaLabel={C.menuAria(name)}
          menuItems={[
            {
              label: C.disconnect,
              ariaLabel: C.disconnectAria(name),
              onSelect: () => onAskDisconnect(app),
              testId: `ai-app-${app}-disconnect`,
              disabled: ai.disconnecting !== null,
              tone: "destructive",
            },
            {
              label: C.manageOnWebsite,
              ariaLabel: C.manageOnWebsite,
              onSelect: onManage,
              testId: `ai-app-${app}-manage`,
            },
          ]}
        />
      </div>
      {message && (
        <p className="text-xs text-red-700" data-testid={`ai-app-${app}-message`}>
          {message === "support_session" ? C.disconnectSupportSession : C.disconnectFailed}
        </p>
      )}
      {panelOpen && (
        <div className="space-y-2" data-testid={`ai-app-${app}-panel`}>
          <div className="flex items-center gap-2">
            <input
              type="text"
              readOnly
              value={ai.status?.address ?? ""}
              aria-label={C.addressLabel}
              className="min-w-0 flex-1 px-3 py-2 border border-gray-300 rounded text-sm font-mono text-gray-900 bg-white"
            />
            <button
              type="button"
              onClick={() => void ai.copyAddress(app)}
              disabled={!ai.status?.address}
              className="px-3 py-2 bg-white border border-gray-300 text-gray-700 hover:bg-gray-50 text-sm font-medium rounded transition-all disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {ai.copied === app ? C.copied : C.copy}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <button type="button" onClick={() => ai.openApp(app)} className={BLUE_BUTTON}>
              {C.openApp(name)}
            </button>
            <p className="text-xs text-gray-600">{app === "claude" ? C.stepClaude : C.stepChatGpt}</p>
          </div>
          {state === "waiting" && (
            <p className="flex items-center gap-2 text-xs text-gray-500" role="status" data-testid={`ai-app-${app}-waiting`}>
              <span className="w-3 h-3 border-2 border-blue-500 border-t-transparent rounded-full animate-spin motion-reduce:animate-none" />
              {C.waiting(name)}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

/**
 * @param view the Keepr Cloud view (status gates Connect; aiAppsAvailable gates every call).
 * @param onManage opens the portal's AI apps page (the existing `openAiApps`).
 */
export function KeeprAiApps({ view, onManage }: { view: CloudSyncView; onManage: () => void }): React.ReactElement {
  const ai = useAiApps(view.aiAppsAvailable);
  const [confirmApp, setConfirmApp] = useState<AiAppId | null>(null);
  const states = APPS.map((app) => aiRowState(app, view, ai.status, ai.waiting, ai.panels));
  const reason = aiBlockReason(view, ai.status);
  // the brokerage's line also shows when every app is connected: those apps are refused too
  const showLine = reason === "brokerage_off" || (reason !== null && states.some((s) => s === "blocked"));
  const confirmName = confirmApp ? C.appNames[confirmApp] : "";

  return (
    <div id="settings-ai-apps" data-testid="cloud-ai-apps">
      <h3 className="text-lg font-semibold text-gray-900 mb-4">{C.aiAppsTitle}</h3>
      <div className="p-4 bg-gray-50 rounded-lg border border-gray-200">
        <p className="text-xs font-medium text-gray-500 uppercase tracking-wide mb-2">{C.aiAppsEyebrow}</p>
        {showLine && reason && (
          <p className="text-xs text-gray-600 mb-2" data-testid="ai-apps-line">
            {BLOCK_LINE[reason]}
          </p>
        )}
        <div className="space-y-2">
          {APPS.map((app, i) => (
            <AppRow key={app} app={app} state={states[i]} ai={ai} onAskDisconnect={setConfirmApp} onManage={onManage} />
          ))}
          <div className="p-3 rounded border bg-white border-gray-200" data-testid="ai-app-gemini">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <AppTile name={C.appNames.gemini} />
                <h4 className="text-sm font-medium text-gray-900">{C.appNames.gemini}</h4>
              </div>
              <button type="button" disabled className={BLUE_BUTTON}>
                {C.comingSoon}
              </button>
            </div>
          </div>
        </div>
      </div>

      <SettingsConfirm
        open={confirmApp !== null}
        title={C.disconnectConfirmTitle(confirmName)}
        description={C.disconnectConfirm(confirmName)}
        confirmLabel={C.disconnectButton}
        cancelLabel={C.cancel}
        isDestructive
        loading={ai.disconnecting !== null}
        onCancel={() => setConfirmApp(null)}
        onConfirm={() => {
          if (confirmApp) void ai.disconnect(confirmApp).finally(() => setConfirmApp(null));
        }}
      />
    </div>
  );
}
