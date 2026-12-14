// BACKLOG-2709: point userData at a development directory BEFORE anything reads
// it. This import MUST stay first — `app.requestSingleInstanceLock()` below
// writes SingletonLock inside userData, and the `log.*` calls further down pick
// a log path on first write. tsconfig.electron.json emits CommonJS, which
// preserves statement order, so import position IS execution position here.
import "./bootstrap/installAppDataPaths";
// BACKLOG-4052: remove four CA roots from Node's default trust store before
// anything can open a connection (the change only reaches later connections).
// MUST stay directly after the import above (it writes to the log path that
// one sets) and before installSentry. Pinned by nodeCaDenylist-4052.test.ts.
import "./bootstrap/installNodeCaDenylist";
// BACKLOG-4274: the window-lock gate on ipcMain. Before installSentry (whose
// init registers ipcMain listeners) and before the reply-size patch and every
// handler module. Pinned by ipcLockWiring-4274.test.ts.
import { guardMainWindow, reportIpcLockGateCoverage } from "./bootstrap/installIpcLockGate";
// BACKLOG-2962: Sentry BEFORE the composition root, so a capability missing at
// launch reaches Sentry before the app exits. It must stay AFTER the import
// above (its offline queue path is read from `userData` at init) and BEFORE the
// one below (whose fatal path calls `Sentry.captureException`). The dotenv
// block that populates SENTRY_DSN moved with it. Both placements are traced in
// that file's header and pinned by `bootstrap/__tests__/installSentry.test.ts`.
import "./bootstrap/installSentry";
import { devToolsPreference, installApplicationMenu } from "./bootstrap/appMenu";
// BACKLOG-2962: the Electron shell's composition root for native capabilities.
// Core services depend on the SecretStore *interface*; this is the one place
// that says the implementation is Electron's safeStorage. It must run before
// anything calls the store. Nothing calls it during module construction today,
// but installing first is what keeps that cheap to stay true.
import "./bootstrap/installNativeCapabilities";
// BACKLOG-3799: axios in main goes over Electron net.fetch (OS certificate
// store), so TLS-inspecting antivirus / proxies do not break Outlook, Gmail
// token calls or address verification. Before any handler is registered.
import "./bootstrap/installMainNetAxios";
// BACKLOG-3785: measure ipcMain.handle replies during a sync. Must patch
// ipcMain.handle before ANY handler registers, so it stays above every handler import.
import "./bootstrap/installIpcReplySizeLog";
// BACKLOG-3884: log when the main event loop is blocked for 1 s or more, naming
// the last IPC channel started. Reads the activity the import above records.
import "./bootstrap/installMainLagMonitor";
// BACKLOG-4052: a client-certificate request from no window gets no certificate.
import "./bootstrap/installClientCertPolicy";
import {
  app,
  BrowserWindow,
  dialog,
  session,
  ipcMain,
  protocol,
  net,
  powerMonitor,
} from "electron";
import path from "path";
import log from "electron-log";
import { isRcsLinkDeepLink, isRcsOpenDeepLink } from "./utils/rcsLinkDeepLink";
import { bringAppToFront, bringAppToFrontOrFlash } from "./utils/bringAppToFront";
import {
  buildFirstRunNotice,
  getAppliedAppDataPaths,
} from "./bootstrap/appDataPaths";
import { getStartupFailure } from "./bootstrap/startupFailure";
import { getMainWindow, setMainWindow } from "./windowRegistry";
import { attachWindowRecovery, type WindowRecoveryDeps } from "./bootstrap/attachWindowRecovery";
import { attachHideOnClose } from "./bootstrap/hideOnClose";
import { clearQuitting, isQuitting, markQuitting } from "./bootstrap/quitState";
import {
  createSealQuitPrompt,
  installSealQuitPrompt,
  noteSystemQuit,
  SEAL_QUIT_KEEP_RUNNING,
  SEAL_QUIT_PROMPT_DETAIL,
  SEAL_QUIT_QUIT_ANYWAY,
  sealQuitPromptHeading,
} from "./utils/sealQuitPrompt";
import { redactId } from "./utils/redactSensitive";

// ==========================================
// DEEP LINK PROTOCOL REGISTRATION (TASK-1500)
// ==========================================
// Register keepr:// protocol handler at runtime
// This is needed for development mode and as a fallback for production
if (process.defaultApp) {
  // In development, register with the full path to the project directory
  // This ensures macOS can launch the app correctly via deep link
  const appPath = path.resolve(__dirname, '..');
  log.info('[DeepLink] Dev mode - registering protocol with path:', appPath);
  log.info('[DeepLink] Electron binary:', process.execPath);
  app.setAsDefaultProtocolClient('keepr', process.execPath, [appPath]);
} else {
  // In production, electron-builder handles registration via package.json protocols config
  app.setAsDefaultProtocolClient('keepr');
}

// ==========================================
// CUSTOM APP PROTOCOL REGISTRATION (TASK-2051)
// ==========================================
// Register custom app:// protocol scheme for production content loading.
// This MUST be called before app.whenReady() per Electron docs.
// Enables disabling GrantFileProtocolExtraPrivileges fuse for security hardening.
protocol.registerSchemesAsPrivileged([
  {
    scheme: 'app',
    privileges: {
      standard: true,      // Enables relative URL resolution (href="./style.css")
      secure: true,        // Treated as secure context (like https://)
      supportFetchAPI: true,
      corsEnabled: false,
      stream: true,
    },
  },
  // BACKLOG-3816: encrypted attachments are served to the renderer through this
  // scheme (decrypted in the main process). The handler is registered in whenReady.
  {
    scheme: 'keepr-attachment',
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: false,
      stream: true,
    },
  },
]);

// ==========================================
// BACKLOG-1940: E2E-only "serve built assets" hook (dev-only, ship-guarded)
// ==========================================
// The reliable QA driver launches the app UNPACKAGED via Playwright's
// `_electron.launch()` (node_modules electron + the built dist-electron/main.js).
// In that mode `app.isPackaged` is FALSE, so the normal load path (main.ts) would
// point the renderer at the Vite dev server (http://localhost:5173) — which is NOT
// running under the driver, yielding a stale/blank page. This flag makes an
// UNPACKAGED build load the already-built `dist/` assets via the app:// protocol
// instead, so the driver gets a deterministic renderer with NO dev server.
//
// SAFETY — this can NEVER be active in a shipped build:
//   - It is DOUBLE-gated: `!app.isPackaged` AND `process.env.KEEPR_E2E === '1'`.
//   - A packaged/notarized artifact always has `app.isPackaged === true`, so the
//     branch is dead code there regardless of the env var.
//   - It only changes WHICH already-built local asset source is loaded (dev server
//     vs the bundled dist/ files). It injects no auth, unlocks nothing, and adds no
//     IPC. Auth for the driver is provided entirely as an out-of-process fixture
//     (a seeded session.json + local DB rows), not by any app-code path.
function isE2EServeDistMode(): boolean {
  return !app.isPackaged && process.env.KEEPR_E2E === "1";
}

// ==========================================
// SINGLE INSTANCE LOCK (TASK-1500)
// ==========================================
// Ensure only one instance of the app is running
// This is required for deep link handling on Windows
const gotTheLock = app.requestSingleInstanceLock();

// BACKLOG-2962: when the composition root recorded a startup failure, its
// pending Sentry flush ends in `app.exit(1)`; a graceful `app.quit()` here
// would end the process first, with exit code 0 and the event unsent.
if (!gotTheLock && !getStartupFailure()) {
  // Another instance is running, quit this one
  // The other instance will handle the deep link via second-instance event
  app.quit();
}
import { autoUpdater } from "electron-updater";
// BACKLOG-1903: pure updater-failure telemetry helpers (fingerprint + field
// extraction + URL sanitization). No Electron/Sentry deps — safe to import here.
import {
  extractUpdaterDiagnostics,
  type UpdaterUpdateInfoLike,
} from "./services/updateDiagnostics";
import { setLastUpdaterFailure } from "./services/updaterFailureStore";
// BACKLOG-1905: pure self-recovery decision (checksum full-download fallback +
// bounded network retry). No Electron/autoUpdater deps — safe to import here.
import {
  createRetryState,
  decideRecovery,
  executeRecovery,
  type RetryState,
} from "./services/updaterRetryPolicy";
// BACKLOG-3469: the Settings auto-download switch drives autoUpdater.autoDownload.
import {
  recoveryMayDownload,
  runStartupUpdateCheck,
} from "./services/updateDownloadPolicy";
// BACKLOG-4245: the beta-updates preference drives autoUpdater.allowPrerelease.
import {
  applyBetaUpdatesOff,
  installBetaUpdatesSessionReset,
} from "./services/updateChannelPolicy";
import {
  registerBetaUpdatesHandlers,
  runAfterBetaEligibility,
} from "./handlers/betaUpdatesHandlers";
// Import constants
import {
  WINDOW_CONFIG,
  DEV_SERVER_URL,
  UPDATE_CHECK_DELAY,
  UPDATE_CHECK_INTERVAL,
  DOWNLOAD_STALL_TIMEOUT_MS,
} from "./constants";

// Import handler registration functions
import { registerAuthHandlers } from "./handlers/authHandlers";
import { registerTransactionCrudHandlers } from "./handlers/transactionCrudHandlers";
import { registerTransactionExportHandlers, cleanupTransactionHandlers } from "./handlers/transactionExportHandlers";
import { registerTransactionSearchHandlers } from "./handlers/transactionSearchHandlers";
import { registerEmailSyncHandlers } from "./handlers/emailSyncHandlers";
import { registerEmailLinkingHandlers } from "./handlers/emailLinkingHandlers";
import { registerEmailAutoLinkHandlers } from "./handlers/emailAutoLinkHandlers";
import { registerReviewQueueHandlers } from "./handlers/reviewQueueHandlers";
import { registerHiddenTextHandlers } from "./handlers/hiddenTextHandlers";
import { registerTransactionOpenHandlers } from "./handlers/transactionOpenHandlers";
import { registerChecklistHandlers } from "./handlers/checklistHandlers";
import {
  registerRcsImportHandlers,
  startRcsExtensionBridge,
  stopRcsExtensionBridge,
  rcsLinkCodeForDeepLink,
} from "./handlers/rcsImportHandlers";
import { registerAttachmentHandlers } from "./handlers/attachmentHandlers";
import { registerContactHandlers } from "./handlers/contactHandlers";
import { registerAddressHandlers } from "./handlers/addressHandlers";
import { registerFeedbackHandlers } from "./handlers/feedbackHandlers";
import { registerSystemHandlers } from "./handlers/systemHandlers";
import { registerDiagnosticHandlers } from "./handlers/diagnosticHandlers";
import { registerUserSettingsHandlers } from "./handlers/userSettingsHandlers";
import { registerPreferenceHandlers } from "./handlers/preferenceHandlers";
import {
  registerDeviceHandlers,
  cleanupDeviceHandlers,
} from "./handlers/deviceHandlers";
import { registerBackupHandlers } from "./handlers/backupHandlers";
import {
  registerSyncHandlers,
  cleanupSyncHandlers,
  stopBackupForQuit,
} from "./handlers/syncHandlers";
import { createBackupStopOnQuit } from "./utils/backupStopOnQuit";
import { waitForLinksToFinish } from "./utils/linkInFlight";
import { registerDriverHandlers } from "./handlers/driverHandlers";
import { registerLLMHandlers } from "./handlers/llmHandlers";
import { registerLicenseHandlers } from "./handlers/licenseHandlers";
import { registerFeatureGateHandlers } from "./handlers/featureGateHandlers";
// BACKLOG-4120: Learn mode ("Help Keepr learn"). Separate from AI detection.
import { registerLearnModeHandlers } from "./handlers/learnModeHandlers";
import { installCloudSync } from "./handlers/cloudSyncHandlers";
import { registerLearnSuppressHandlers } from "./handlers/learnSuppressHandlers";
import { openQuestionAttachment } from "./services/learnAttachmentDownload";
import { registerEntitlementHandlers } from "./handlers/entitlementHandlers";
import { startSenderRuleSetRefresher } from "./services/senderRuleSetRefresher";
import {
  createLearnPilotReportService,
  startLearnPilotReportService,
} from "./services/learnPilotReportService";
import { registerPaymentHandlers } from "./handlers/paymentHandlers";
import { registerBillingHandlers } from "./handlers/billingHandlers";
import { sanitizeSessionId } from "./services/paymentService";
import { registerPreAuthValidationHandler } from "./handlers/preAuthValidationHandler";
import { registerSupportTicketHandlers } from "./handlers/supportTicketHandlers";
import { registerSupportAccessHandlers } from "./handlers/supportAccessHandlers";
import { initializeSupportAccess } from "./services/supportAccess";
import { LLMConfigService } from "./services/llm/llmConfigService";

// Import license and device services for deep link auth validation (TASK-1507)
import { validateLicense, createUserLicense, ensurePersonalOrganization } from "./services/licenseService";
import { registerDevice } from "./services/deviceService";
import supabaseService from "./services/supabaseService";
import { deepLinkSessionErrorToPayload } from "./services/supabaseNetError";
import databaseService from "./services/databaseService";
import { initializationBroadcaster } from "./services/initializationBroadcaster";
import { atRestStartup } from "./services/atRest/startup";
import { getBackupAtRest } from "./services/atRest/backupAtRest";
import { registerAtRestHandlers } from "./handlers/atRestHandlers";
import { registerWindowLockHandlers } from "./handlers/windowLockHandlers";
import {
  accountFromAccessToken,
  finishLockedSignIn,
  lockedSignInError,
  restoreLockedSdkSession,
} from "./services/windowLock/unlockSignIn";
import { beginSignInCallback } from "./services/windowLock/signInCallbackLock";
import sessionService from "./services/sessionService";
import submissionService from "./services/submissionService";
import {
  CURRENT_TERMS_VERSION,
  CURRENT_PRIVACY_POLICY_VERSION,
} from "./constants/legalVersions";
import type { OAuthProvider, SubscriptionTier, SubscriptionStatus, User } from "./types";
import {
  provisionDeepLinkSignIn,
  recordDeepLinkSignInFailure,
  type DeepLinkProvisionResult,
} from "./services/loginProvisioningService";
import {
  noteSignIn,
  saveSignInSession,
  setPendingDeepLinkUser,
  type PendingDeepLinkUser,
} from "./services/signInState";

export { getAndClearPendingDeepLinkUser } from "./services/signInState";
import { signInEmails } from "./services/accountIdentity";

import { applyLogFileConfig } from "./config/logFileConfig";

// Import extracted handlers from handlers/ directory
import {
  registerPermissionHandlers,
  registerConversationHandlers,
  registerMessageImportHandlers,
  registerOutlookHandlers,
  registerUpdaterHandlers,
  registerErrorLoggingHandlers,
  registerResetHandlers,
  registerAppCleanupHandlers,
  registerBackupRestoreHandlers,
  registerCcpaHandlers,
  registerDiagnosticLogHandlers,
  registerFailureLogHandlers,
} from "./handlers";
// BACKLOG-4274 P5a: the menu-bar icon.
import { installMenuBar } from "./bootstrap/installMenuBar";
import { installActivateTimingLog, installLoginItem } from "./bootstrap/installLoginItem";

// Configure logging for auto-updater.
// BACKLOG-2898: capacity is explicit — the inherited 1 MB default rotated 19
// of the founder's 24 backup minutes away before anyone could read them. See
// electron/config/logFileConfig.ts for the measurement behind the number.
applyLogFileConfig(log.transports.file);

// ==========================================
// SENTRY ERROR TRACKING (TASK-1967)
// ==========================================
// `Sentry.init` lives in ./bootstrap/installSentry (BACKLOG-2962) and runs
// from the import near the top of this file, before the composition root.
// This import only binds the namespace for the calls below.
import * as Sentry from "@sentry/electron/main";
import { isCrashReportingEnabled } from "./services/crashReportingPreference";
import { runStartupHealthChecks } from "./services/startupHealthCheck";
import { getInstallMode } from "./services/diagnostics/installMode";
import { getHostArchitecture } from "./services/diagnostics/hostArchitecture";
import { WINDOWS_ARM64_ARGV_TOKEN } from "./utils/windowsArm64";
import { STORE_BUILD_ARGV_TOKEN } from "./utils/distributionChannel";
import { isStoreBuild } from "./services/distributionChannelService";
import { checkForUpdatesUnlessStore } from "./services/selfUpdatePolicy";
import sessionSecurityService from "./services/sessionSecurityService";
import {
  WindowResponsivenessTracker,
  attachResponsivenessTracking,
} from "./services/windowResponsivenessTracker";
import { createWindowFreezeReporter, currentScreenName } from "./services/rendererFreezeProfiler";
import { syncTimeline } from "./services/syncTimeline";
import { startAttachmentOcr, stopAttachmentOcr } from "./services/ocr/attachmentOcrQueue";
import { normalizeOAuthProvider } from "./utils/normalizeOAuthProvider";
import { buildDeepLinkAuthPayload } from "./utils/deepLinkAuthPayload";
import { licenseBlockedPayload } from "./utils/deepLinkLicenseBlockedPayload";
import { deviceLimitPayload } from "./utils/deepLinkDeviceLimitPayload";

// BACKLOG-3432: which installer this build came from, as a derived value only.
// The Windows one-click installer migrates a prior per-machine install to
// per-user; a user who declines the elevation prompt stays where they were and
// is told nothing. This value is what makes that user findable afterwards
// instead of invisible. NEVER report process.execPath -- a per-user path
// contains the Windows account name. See services/diagnostics/installMode.ts.
const installMode = getInstallMode(app.isPackaged);

// TASK-2330: Set auto-updater context immediately after Sentry.init()
// so all subsequent events/breadcrumbs carry version + platform info
Sentry.setContext("auto-updater", {
  currentVersion: app.getVersion(),
  platform: process.platform,
  arch: process.arch,
  feedRepo: "Keepr-Compliance/keepr-releases",
  installMode,
});

// A context field is not searchable in Sentry issue search; a tag is. The tag
// is what turns "somebody may be stuck" into the list of who.
Sentry.setTag("install_mode", installMode);
// Logged as well so the value is observable locally, without waiting for a
// Sentry event to fire.
log.info(`[Startup] Install mode: ${installMode}`);

// BACKLOG-3363: record the four raw inputs behind the Windows-on-ARM decision,
// not just the derived boolean, so the first real ARM PC run is a measurement.
const hostArchitecture = getHostArchitecture();
Sentry.setContext("host_architecture", { ...hostArchitecture });
Sentry.setTag("windows_arm64", String(hostArchitecture.windows_arm64));
Sentry.setTag(
  "arm64_translation",
  String(hostArchitecture.running_under_arm64_translation),
);
log.info(`[Startup] Host architecture: ${JSON.stringify(hostArchitecture)}`);

// Global error handlers - must be registered early, before any async operations
// These catch uncaught exceptions and unhandled promise rejections to prevent silent crashes
process.on("uncaughtException", (error: Error) => {
  Sentry.captureException(error);
  console.error("[FATAL] Uncaught Exception:", error);
  log.error("[FATAL] Uncaught Exception:", error);
  // Do NOT call process.exit() - let Electron handle graceful shutdown
  // Do NOT show dialog here - it may not be ready at startup
});

process.on("unhandledRejection", (reason: unknown) => {
  Sentry.captureException(reason);
  console.error("[ERROR] Unhandled Rejection:", reason);
  log.error("[ERROR] Unhandled Rejection:", reason);
  // Log but do not crash - unhandled rejections are often recoverable
});

let mainWindow: BrowserWindow | null = null;

// ==========================================
// DEEP LINK URL REDACTION (TASK-1939)
// ==========================================
/**
 * Redact sensitive OAuth tokens/codes from deep link URLs before logging.
 * Prevents credential leakage in log files.
 */
function redactDeepLinkUrl(url: string): string {
  return url.replace(
    /(?:code|token|access_token|refresh_token|claim)=[^&#]+/gi,
    (match) => {
      const key = match.split("=")[0];
      return `${key}=[REDACTED]`;
    },
  );
}

// ==========================================
// DEEP LINK HANDLER (TASK-1500, enhanced TASK-1507, BACKLOG-1603)
// ==========================================

/**
 * BACKLOG-1603: Claim tokens from the claim-tokens edge function.
 * Called when the deep link contains a claim ID instead of raw tokens.
 *
 * The edge function does NOT require user auth (chicken-and-egg: the tokens
 * are what we're trying to get). The claim UUID itself is the security factor
 * (unguessable, 60s TTL, single-use). The Supabase anon key authenticates
 * the request to the API gateway.
 *
 * @returns The token payload, or null if claim failed
 */
async function claimTokensFromEdgeFunction(claimId: string): Promise<{
  access_token: string;
  refresh_token: string;
  provider_token?: string;
  provider_refresh_token?: string;
} | null> {
  const supabaseUrl = process.env.SUPABASE_URL;
  const supabaseAnonKey = process.env.SUPABASE_ANON_KEY;

  if (!supabaseUrl || !supabaseAnonKey) {
    log.error("[DeepLink] Cannot claim tokens: missing SUPABASE_URL or SUPABASE_ANON_KEY");
    return null;
  }

  try {
    log.info("[DeepLink] Claiming tokens from edge function...");
    const response = await net.fetch(`${supabaseUrl}/functions/v1/claim-tokens`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "apikey": supabaseAnonKey,
        "Authorization": `Bearer ${supabaseAnonKey}`,
      },
      body: JSON.stringify({ claim_id: claimId }),
    });

    if (!response.ok) {
      const errorBody = await response.text();
      log.error("[DeepLink] Claim failed:", response.status, errorBody);
      return null;
    }

    const data = await response.json() as {
      payload?: {
        access_token?: string;
        refresh_token?: string;
        provider_token?: string;
        provider_refresh_token?: string;
      };
      provider?: string;
    };

    if (!data.payload?.access_token || !data.payload?.refresh_token) {
      log.error("[DeepLink] Claim response missing tokens in payload");
      return null;
    }

    log.info("[DeepLink] Tokens claimed successfully");
    return {
      access_token: data.payload.access_token,
      refresh_token: data.payload.refresh_token,
      provider_token: data.payload.provider_token,
      provider_refresh_token: data.payload.provider_refresh_token,
    };
  } catch (error) {
    log.error("[DeepLink] Failed to claim tokens:", error);
    return null;
  }
}

/**
 * Handle incoming deep link authentication callback
 * Parses the URL, validates license, registers device, and sends result to renderer
 *
 * TASK-1507: Enhanced to validate license and register device before completing auth
 * BACKLOG-1603: Support claim-code flow (keepr://callback?claim=UUID)
 *   - New format: keepr://callback?claim=UUID (tokens claimed via HTTPS)
 *   - Old format: keepr://callback?access_token=...&refresh_token=... (deprecated)
 *
 * @param url - The deep link URL to process
 */
async function handleDeepLinkCallback(url: string): Promise<void> {
  // BACKLOG-4274 (L3b): the lock is read once, here; every lock decision below uses this value.
  const signInLock = beginSignInCallback();
  try {
    const parsed = new URL(url);

    // BACKLOG-2015: payment-callback branch. Fired after the browser returns from
    // Stripe Checkout / SCA (keepr://payment-callback?session=<id>). Mirror the
    // auth multi-format host/pathname check. The sessionId is UNTRUSTED input
    // (any local app can fire keepr://) — sanitize it and forward to the renderer
    // to poke the JWT-authed /status self-heal; the unlock decision is the
    // authoritative gate re-read (never trusts this URL).
    const isPaymentCallback =
      parsed.pathname === "//payment-callback" ||
      parsed.pathname === "/payment-callback" ||
      parsed.host === "payment-callback";

    if (isPaymentCallback) {
      const rawSession = parsed.searchParams.get("session");
      const sessionId = sanitizeSessionId(rawSession);
      log.info("[DeepLink] Payment callback received", { hasSession: !!sessionId });
      sendToRenderer("payment:deep-link-callback", { sessionId });
      focusMainWindow();
      return;
    }

    // C1 (UX redesign): keepr://link — ONLY opens Keepr's "Enter the code from
    // your browser" screen. Any parameters are ignored (any local app can
    // fire keepr://); nothing is read from the URL.
    if (isRcsLinkDeepLink(url)) {
      // Founder (2026-10-06): the code "Copy code and open Keepr" copied —
      // Windows only, while a link is waiting, exactly the code (never logged).
      const code = await rcsLinkCodeForDeepLink();
      log.info("[DeepLink] Link screen requested", { codeFromClipboard: code !== null });
      sendToRenderer("rcs-import:open-link-screen", code ? { code } : {});
      focusMainWindow();
      return;
    }

    // Live (founder): keepr://open — the extension's "Open Keepr" fallback.
    // ONLY shows + focuses the main window (flashes the taskbar on Windows if
    // focus is refused); nothing is read from the URL.
    if (isRcsOpenDeepLink(url)) {
      log.info("[DeepLink] Open requested");
      bringAppToFrontOrFlash(mainWindow);
      return;
    }

    // Support multiple path formats: //callback, /callback, or host=callback
    const isCallback =
      parsed.pathname === "//callback" ||
      parsed.pathname === "/callback" ||
      parsed.host === "callback";

    if (isCallback) {
      // BACKLOG-1603: Check for claim-code format first (new secure flow)
      const claimId = parsed.searchParams.get("claim");

      let accessToken: string | null = null;
      let refreshToken: string | null = null;
      const hashParams = parsed.hash ? new URLSearchParams(parsed.hash.slice(1)) : null;

      if (claimId) {
        // New claim-code flow: retrieve tokens via HTTPS edge function
        log.info("[DeepLink] Claim-code format detected, claiming tokens securely");
        const claimed = await claimTokensFromEdgeFunction(claimId);
        if (!claimed) {
          const isOnline = net.isOnline();
          Sentry.captureException(new Error(`Deep link auth: token claim failed${!isOnline ? " (device offline)" : ""}`), {
            tags: { component: "deep-link", action: "auth-callback", error_code: "CLAIM_FAILED", networkOnline: isOnline },
          });
          sendToRenderer("auth:deep-link-error", {
            error: !isOnline
              ? "Authentication failed — you appear to be offline"
              : "Failed to retrieve authentication tokens. The claim may have expired (60s TTL). Please try signing in again.",
            code: "CLAIM_FAILED",
          });
          return;
        }
        accessToken = claimed.access_token;
        refreshToken = claimed.refresh_token;
      } else {
        // BACKLOG-4274 (L3): while the window is locked only the claim-code format is accepted.
        if (signInLock.refusesLegacyFormat()) {
          log.warn("[DeepLink] Callback in the legacy format refused while the window is locked");
          sendToRenderer("auth:deep-link-error", lockedSignInError("legacy_format"));
          return;
        }
        // Legacy flow: tokens embedded directly in URL (deprecated)
        // TASK-1508A: Parse tokens from both query params AND URL fragment
        // Supabase OAuth returns tokens in fragment (#access_token=...) not query params (?access_token=...)
        accessToken = parsed.searchParams.get("access_token") || hashParams?.get("access_token") || null;
        refreshToken = parsed.searchParams.get("refresh_token") || hashParams?.get("refresh_token") || null;

        if (accessToken) {
          // BACKLOG-1603: Deprecation warning for direct token passing
          log.warn("[DeepLink] DEPRECATED: Received tokens directly in URL. Update broker portal to use claim-code flow.");
        }

        // Log which format was detected for debugging
        log.info("[DeepLink] Parsing callback URL (legacy format)", {
          hasQueryParams: !!parsed.searchParams.get("access_token"),
          hasHashParams: !!hashParams?.get("access_token"),
        });
      }

      // Extract OAuth error information if present (provider tells us exactly why auth failed)
      const oauthError = parsed.searchParams.get("error") || hashParams?.get("error");
      const oauthErrorDescription = parsed.searchParams.get("error_description") || hashParams?.get("error_description");

      if (!accessToken || !refreshToken) {
        // Missing tokens - send error to renderer
        log.error("[DeepLink] Callback missing tokens after claim/parse");
        if (oauthError) {
          // OAuth provider explicitly returned an error
          Sentry.captureException(new Error(`Deep link auth: OAuth error (${oauthError})`), {
            tags: { component: "deep-link", action: "auth-callback", error_code: "OAUTH_ERROR", oauthError, oauth_reason: oauthErrorDescription || "none" },
            extra: { callback_path: redactDeepLinkUrl(url) },
          });
          sendToRenderer("auth:deep-link-error", {
            error: oauthErrorDescription || `OAuth error: ${oauthError}`,
            code: "OAUTH_ERROR",
          });
        } else {
          // No OAuth error but tokens missing — could be corrupted URL or incomplete redirect
          const isOnline = net.isOnline();
          Sentry.captureException(new Error(`Deep link auth: missing tokens${!isOnline ? " (device offline)" : ""}`), {
            tags: { component: "deep-link", action: "auth-callback", error_code: "MISSING_TOKENS", networkOnline: isOnline },
            extra: { callback_path: redactDeepLinkUrl(url) },
          });
          sendToRenderer("auth:deep-link-error", {
            error: !isOnline ? "Authentication failed — you appear to be offline" : "Missing tokens in callback URL",
            code: "MISSING_TOKENS",
          });
        }
        return;
      }

      // From here on, the flow is identical regardless of how tokens were obtained
      // (claim-code or direct URL)

      // TASK-1507: Step 1 - Verify tokens and establish session using setSession()
      // Per SR Engineer review: Use setSession() instead of getUser() for proper session establishment
      // BACKLOG-4274 (L3) check 1: while locked, only the locked account may sign in.
      const lockedRefusal = await signInLock.refuse(accountFromAccessToken(accessToken));
      if (lockedRefusal) {
        log.warn("[DeepLink] Sign-in refused while the window is locked:", lockedRefusal);
        sendToRenderer("auth:deep-link-error", lockedSignInError(lockedRefusal));
        return;
      }
      const lockedSdkSnapshot = await signInLock.snapshotSdkSession();

      log.info("[DeepLink] Setting session with tokens...");
      // BACKLOG-3555: before main's identity changes (see signInState.ts).
      noteSignIn();
      const { data: sessionData, error: sessionError } = await supabaseService
        .getClient()
        .auth.setSession({
          access_token: accessToken,
          refresh_token: refreshToken,
        });

      if (sessionError || !sessionData?.user) {
        // BACKLOG-3768: a network/TLS failure (AuthRetryableFetchError) is
        // CONNECTION_FAILED with retryable copy; only a genuine rejection is
        // INVALID_TOKENS.
        const failure = deepLinkSessionErrorToPayload(sessionError);
        log.error("[DeepLink] Failed to set session:", sessionError);
        Sentry.captureException(sessionError || new Error("Deep link auth: session data missing user"), {
          tags: { component: "deep-link", action: "auth-callback", error_code: failure.code, networkOnline: net.isOnline(), session_failure: sessionError?.message || "no user data", auth_step: "setSession", cause_code: failure.causeCode, tls_intercept: String(failure.tlsIntercept) },
          extra: { callback_path: redactDeepLinkUrl(url) },
        });
        sendToRenderer("auth:deep-link-error", {
          error: failure.error,
          code: failure.code,
        });
        return;
      }

      const user = sessionData.user;
      // BACKLOG-4040 S3: id only — the scope is persisted to sentry/scope_v3.json in plaintext.
      Sentry.setUser({ id: user.id });
      log.info("[DeepLink] Session established for user:", redactId(user.id));
      // BACKLOG-3956: one helper normalizes here AND for the renderer payload below.
      const provider = (normalizeOAuthProvider(user.app_metadata?.provider) || "google") as OAuthProvider;
      // BACKLOG-4277: identityEmail (user.email only) finds or creates the local
      // user; displayEmail (falls back to user_metadata.email) goes to the renderer.
      const { identityEmail, displayEmail: userEmail } = signInEmails(user);
      // BACKLOG-3340: who a sign-in denied below is recorded against. Built from
      // the same two consts as deepLinkUserData, so the failure lookup finds the
      // row provisioning writes.
      const signInIdentity = { supabaseId: user.id, email: identityEmail, provider };

      // TASK-1507: Step 2 - Validate license
      log.info("[DeepLink] Validating license for user:", redactId(user.id));
      let licenseStatus = await validateLicense(user.id);

      // TASK-1507: Step 3 - Create trial license if needed
      if (licenseStatus.blockReason === "no_license") {
        log.info("[DeepLink] Creating trial license for new user:", redactId(user.id));
        licenseStatus = await createUserLicense(user.id);
      }

      // TASK-1507: Step 4 - Check if license blocks access (expired/suspended)
      if (!licenseStatus.isValid && licenseStatus.blockReason !== "no_license") {
        log.warn("[DeepLink] License blocked for user:", redactId(user.id), "reason:", licenseStatus.blockReason);
        Sentry.captureException(new Error("Deep link auth: license blocked"), {
          tags: { component: "deep-link", action: "auth-callback", error_code: "LICENSE_BLOCKED", block_reason: licenseStatus.blockReason || "unknown" },
        });
        recordDeepLinkSignInFailure(signInIdentity, "license_blocked");
        // BACKLOG-4041: user id and block reason only. The Supabase client
        // keeps the session set above (setSession), which the blocked
        // screen's contact lookup (sessionHandlers handleGetUserContact) reads.
        sendToRenderer(
          "auth:deep-link-license-blocked",
          licenseBlockedPayload(user.id, licenseStatus.blockReason),
        );
        focusMainWindow();
        return;
      }

      // BACKLOG-3364: Step 4.5 - the personal organization a solo user's plan
      // is recorded against. Placed after the block check rather than directly
      // after the licence step so that it fires on exactly the same condition
      // as the `license:validate` handler does — a licence that is not
      // blocking. It never throws and never stops sign-in; a failure here
      // leaves the user exactly as they were before personal organizations
      // existed, and the next launch asks again.
      if (licenseStatus.isValid) {
        await ensurePersonalOrganization(user.id);
      }

      // TASK-1507: Step 5 - Register device
      log.info("[DeepLink] Registering device for user:", redactId(user.id));
      const deviceResult = await registerDevice(user.id, "login");

      if (!deviceResult.success && deviceResult.error === "device_limit_reached") {
        log.warn("[DeepLink] Device limit reached for user:", redactId(user.id));
        Sentry.captureException(new Error("Deep link auth: device limit exceeded"), {
          tags: { component: "deep-link", action: "auth-callback", error_code: "DEVICE_LIMIT" },
        });
        recordDeepLinkSignInFailure(signInIdentity, "device_limit");
        sendToRenderer(
          "auth:deep-link-device-limit",
          deviceLimitPayload(user.id, licenseStatus),
        );
        focusMainWindow();
        return;
      }

      // TASK-1507D: Step 5.5 - Create local SQLite user
      // This is required for FK constraints (mailbox connection, audit logs, contacts)
      // (`provider` and `userEmail` are derived above, before the licence step.)

      // Map license type to subscription tier
      // licenseType: 'trial' | 'individual' | 'team' -> subscriptionTier: 'free' | 'pro' | 'enterprise'
      const mapLicenseToTier = (lt: string): SubscriptionTier => {
        if (lt === "individual") return "pro";
        if (lt === "team") return "enterprise";
        return "free"; // trial or unknown
      };

      // Map trial status to subscription status
      // trialStatus: 'active' | 'expired' | 'converted' -> subscriptionStatus: 'trial' | 'active' | 'cancelled' | 'expired'
      const mapTrialToStatus = (ts?: string, lt?: string): SubscriptionStatus => {
        if (lt === "individual" || lt === "team") return "active"; // Paid plan
        if (ts === "expired") return "expired";
        if (ts === "converted") return "active";
        return "trial"; // Default for trial license
      };

      const deepLinkUserData: PendingDeepLinkUser = {
        supabaseId: user.id,
        email: identityEmail,
        displayName: user.user_metadata?.full_name,
        avatarUrl: user.user_metadata?.avatar_url,
        provider,
        subscriptionTier: mapLicenseToTier(licenseStatus.licenseType),
        subscriptionStatus: mapTrialToStatus(licenseStatus.trialStatus, licenseStatus.licenseType),
      };

      // TASK-1507F: Track local user ID for renderer callback
      // The renderer needs the LOCAL SQLite user ID (not Supabase UUID) for FK constraints
      let localUserId = user.id; // Default to Supabase UUID as fallback
      let localUser: User | null = null; // Hoisted for session save logic
      let lockedSignInSaved = false; // BACKLOG-4274 (L3)

      if (databaseService.isInitialized()) {
        // BACKLOG-4274 (L3) check 2: the verified account, before anything is written.
        const refusedBeforeSave = await signInLock.refuse({ id: user.id });
        if (refusedBeforeSave) {
          log.warn("[DeepLink] Sign-in refused before save while the window is locked:", refusedBeforeSave);
          await restoreLockedSdkSession(lockedSdkSnapshot);
          sendToRenderer("auth:deep-link-error", lockedSignInError(refusedBeforeSave));
          return;
        }
        // Database is ready - provision the user row and session row now, in
        // one transaction (BACKLOG-3322; the same call the deferred-DB drain makes).
        log.info("[DeepLink] Database initialized, creating local user");
        let provisioned: DeepLinkProvisionResult | null = null;
        try {
          provisioned = await provisionDeepLinkSignIn(deepLinkUserData);
        } catch (provisionError) {
          // Auth still succeeds. The provisioning transaction rolled back, so no
          // user row is left without its session row; the next sign-in retries.
          log.error("[DeepLink] Failed to create local user and session:", provisionError);
        }
        if (provisioned) {
          localUser = provisioned.user;
          localUserId = localUser.id;
          log.info("[DeepLink] Using local user ID:", redactId(localUserId));

          // Save session to disk for persistence across app restarts
          try {
            const sessionToken = provisioned.sessionToken;

            // Build full Subscription object from license status
            const subscriptionTier = deepLinkUserData.subscriptionTier || "free";
            const subscriptionStatus = deepLinkUserData.subscriptionStatus || "trial";
            const isTrial = subscriptionStatus === "trial";
            const isActive = subscriptionStatus === "active" || subscriptionStatus === "trial";

            const subscription = {
              tier: subscriptionTier,
              status: subscriptionStatus,
              isActive,
              isTrial,
              trialEnded: subscriptionStatus === "expired",
              trialDaysRemaining: licenseStatus.trialDaysRemaining ?? 0,
            };

            const saved = await saveSignInSession({
              user: localUser,
              sessionToken,
              provider,
              subscription,
              expiresAt: Date.now() + sessionService.getSessionExpirationMs(),
              createdAt: Date.now(),
              // Store Supabase tokens for SDK session restoration (BACKLOG-546 T&C fix)
              // Required for RLS-protected operations on app restart
              supabaseTokens: {
                access_token: accessToken,
                refresh_token: refreshToken,
              },
            }, { keepPreviousFileOnFailure: signInLock.keepPreviousFileOnFailure() }); // BACKLOG-4274 (L3): see signInState.ts
            lockedSignInSaved = saved;
            if (saved) {
              log.info("[DeepLink] Session saved successfully with Supabase tokens");
            } else {
              // The writer has already logged and reported why (sessionService).
              log.error(
                "[DeepLink] Session NOT saved: the session file was not written. Reads stay refused until a write succeeds or the app relaunches",
              );
            }
          } catch (sessionError) {
            log.error("[DeepLink] Failed to save session:", sessionError);
          }
        } else {
          log.warn("[DeepLink] Local user not provisioned, using Supabase ID");
        }
      } else {
        // BACKLOG-4274 (L3) check 3: while locked, nothing is deferred to the database open.
        const refusedBeforeDefer = await signInLock.refuse({ id: user.id }, { databaseOpen: false });
        if (refusedBeforeDefer) {
          log.warn("[DeepLink] Sign-in refused (database closed) while the window is locked:", refusedBeforeDefer);
          await restoreLockedSdkSession(lockedSdkSnapshot);
          sendToRenderer("auth:deep-link-error", lockedSignInError(refusedBeforeDefer));
          return;
        }
        // Database not ready yet - store for later
        // User will be created after DB initialization in system-handlers.ts
        log.info("[DeepLink] Database not initialized, storing pending user");
        setPendingDeepLinkUser(deepLinkUserData);
        log.info("[DeepLink] Stored pending user for later creation:", redactId(deepLinkUserData.supabaseId));
        // Note: localUserId remains as Supabase UUID since we can't query local DB yet
        // The renderer will need to handle this case (existing flow before TASK-1507F)
      }

      // BACKLOG-4274 (L3): a sign-in at the lock screen ends here. Only a saved
      // session ends the lock (main reloads the window, which then restores it).
      if (signInLock.locked) {
        finishLockedSignIn(lockedSignInSaved, sendToRenderer);
        return;
      }

      // BACKLOG-546: Check if user needs to accept terms
      // Fetch from Supabase to get terms acceptance status
      // BACKLOG-614: Default to false - don't show T&C unless we confirm they haven't accepted
      // This prevents returning users from seeing T&C again due to fetch failures
      let needsTermsAcceptance = false;
      try {
        const cloudUser = await supabaseService.getUserById(user.id);
        if (!cloudUser?.terms_accepted_at) {
          // No terms acceptance record - they need to accept
          needsTermsAcceptance = true;
        } else if (cloudUser.terms_version_accepted || cloudUser.privacy_policy_version_accepted) {
          // Has versioned acceptance - check if current versions match
          const termsOutdated = cloudUser.terms_version_accepted !== CURRENT_TERMS_VERSION;
          const privacyOutdated = cloudUser.privacy_policy_version_accepted !== CURRENT_PRIVACY_POLICY_VERSION;
          needsTermsAcceptance = termsOutdated || privacyOutdated;
        }
        // else: has terms_accepted_at but no version = legacy acceptance, they're good
        log.info("[DeepLink] Terms acceptance check:", { needsTermsAcceptance, termsAcceptedAt: cloudUser?.terms_accepted_at });
      } catch (termsCheckError) {
        // BACKLOG-614: If fetch fails, DON'T show T&C - better UX for returning users
        // They'll see T&C on next successful check if actually needed
        log.warn("[DeepLink] Failed to check terms acceptance, skipping T&C screen:", termsCheckError);
      }

      // TASK-1507: Step 6 - Success! Send all data to renderer
      // TASK-1507F: Use local user ID instead of Supabase UUID for FK constraint compatibility
      // BACKLOG-546: Include isNewUser based on terms acceptance, not transaction count
      log.info("[DeepLink] Auth complete, sending success event for user:", redactId(localUserId));
      // BACKLOG-3956: payload built by a tested helper; `provider` is normalized
      // (azure -> microsoft) — the renderer's contact-source defaults compare to "microsoft".
      sendToRenderer(
        "auth:deep-link-callback",
        buildDeepLinkAuthPayload({
          accessToken,
          refreshToken,
          localUserId,
          userEmail,
          supabaseUser: user,
          licenseStatus,
          device: deviceResult.device,
          isNewUser: needsTermsAcceptance, // BACKLOG-546: Based on terms, not transactions
          localUser, // BACKLOG-4148: carries this sign-in's last-login stamp
        }),
      );

      focusMainWindow();

      // BACKLOG-2149: The two post-login consumers below read the local DB
      // (getOAuthToken / preference reads). Under memory pressure the OAuth
      // callback can return BEFORE DatabaseService.initialize() completes, so
      // firing them here unconditionally threw "Database is not initialized".
      // Defer them behind the existing db-ready signal: run once the DB is
      // queryable, or skip (best-effort) if it never becomes ready in time.
      // We DON'T await the DB-ready gate on the callback path itself — the
      // renderer success event has already been sent — so login stays snappy.
      void runAfterDbReady("post-login-consumers", async () => {
        // BACKLOG-1559: Start email precache immediately after login.
        // Don't wait for renderer/dashboard — start in the main process.
        try {
          const { default: emailSyncService } = await import("./services/emailSyncService");
          const hasMailbox = await databaseService.getOAuthToken(localUserId, "microsoft", "mailbox")
            || await databaseService.getOAuthToken(localUserId, "google", "mailbox");
          if (hasMailbox) {
            log.info("[DeepLink] Starting email precache after login");
            emailSyncService.precacheEmails(localUserId).then(() => {
              log.info("[DeepLink] Email precache completed");
            }).catch((err: unknown) => {
              log.warn("[DeepLink] Email precache failed (non-fatal):", err);
            });
          }
        } catch (precacheErr) {
          log.warn("[DeepLink] Email precache setup failed (non-fatal):", precacheErr);
        }

        // BACKLOG-1831: additive-only SHADOW-mode Outlook delta sync. Flag-gated
        // (env KEEPR_SHADOW_DELTA_SYNC=1 or pref shadowDeltaSync.enabled), default
        // OFF; logic + flag/mailbox gating live in the shared helper, which is also
        // called from the restored-session boot path (sessionHandlers) so returning
        // users start the poller too. start() is idempotent.
        try {
          const { maybeStartShadowDeltaSync } = await import("./services/shadowDeltaSyncService");
          await maybeStartShadowDeltaSync(localUserId);
        } catch (shadowErr) {
          log.warn("[DeepLink] Shadow delta sync setup failed (non-fatal):", shadowErr);
        }
      });
    }
  } catch (error) {
    // Invalid URL format or unexpected error
    log.error("[DeepLink] Failed to handle callback:", error);
    Sentry.captureException(error, {
      tags: { component: "deep-link", action: "auth-callback", error_code: "UNKNOWN_ERROR" },
    });
    sendToRenderer("auth:deep-link-error", {
      error: "Authentication failed",
      code: "UNKNOWN_ERROR",
    });
  } finally {
    signInLock.end();
  }
}

/**
 * Helper: Send event to renderer process safely
 * @param channel - IPC channel name
 * @param data - Data to send
 */
function sendToRenderer(channel: string, data: unknown): void {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send(channel, data);
  }
}

/**
 * Helper: Focus the main window (brings app to foreground)
 */
function focusMainWindow(): void {
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    if (!mainWindow.isVisible()) mainWindow.show();
    mainWindow.focus();
  }
}

/**
 * BACKLOG-2149: Run a best-effort, DB-dependent task once the local database is
 * queryable. If the DB is already initialized the task runs on the next tick;
 * otherwise we await the shared db-ready signal (with a timeout backstop). If
 * the DB never becomes ready (timeout) or init failed, the task is SKIPPED with
 * a warning rather than throwing "Database is not initialized" — every caller
 * here is non-fatal background work that a returning user re-triggers anyway.
 *
 * The returned promise never rejects, so callers can safely `void` it.
 *
 * @param label Short identifier for logs.
 * @param task  The DB-dependent work to run once the DB is ready.
 */
async function runAfterDbReady(label: string, task: () => Promise<void>): Promise<void> {
  try {
    if (!databaseService.isInitialized()) {
      const result = await initializationBroadcaster.whenDbReady();
      if (!result.ready) {
        log.warn(
          `[DeepLink] Skipping ${label}: database not ready` +
            `${result.timedOut ? " (timed out)" : ""}` +
            `${result.error ? ` (${result.error.message})` : ""}`,
        );
        return;
      }
      log.info(`[DeepLink] Database ready — running deferred ${label}`);
    }
    await task();
  } catch (err) {
    log.warn(`[DeepLink] Deferred ${label} failed (non-fatal):`, err);
  }
}

// ==========================================
// MACOS DEEP LINK HANDLER (TASK-1500)
// ==========================================
// Handle deep links on macOS via open-url event
// This fires when the app is already running and a deep link is clicked
app.on("open-url", (event, url) => {
  event.preventDefault();
  log.info("[DeepLink] Received URL (macOS):", redactDeepLinkUrl(url));
  handleDeepLinkCallback(url);
});

// ==========================================
// WINDOWS DEEP LINK HANDLER (TASK-1500)
// ==========================================
// Handle deep links on Windows via second-instance event
// On Windows, deep links are passed as command line args to a new instance
// Since we have single-instance lock, the existing instance gets this event
app.on("second-instance", (_event, commandLine) => {
  // Find the deep link URL in command line args
  const url = commandLine.find((arg) => arg.startsWith("keepr://"));
  if (url) {
    log.info("[DeepLink] Received URL (Windows):", redactDeepLinkUrl(url));
    handleDeepLinkCallback(url);
  }

  // Focus main window when second instance is attempted: restored, shown,
  // focused — and on Windows the taskbar flashes if focus is refused.
  if (mainWindow && !mainWindow.isDestroyed()) bringAppToFrontOrFlash(mainWindow);
});

/**
 * Configure Content Security Policy for the application
 * This prevents the "unsafe-eval" security warning and restricts connections
 * to known, trusted domains only.
 *
 * Development vs Production CSP differences:
 * - script-src: Dev uses 'unsafe-inline' for Vite HMR (Hot Module Replacement).
 *   Vite injects inline scripts for HMR updates. Cannot be removed without breaking HMR.
 *   See: https://vitejs.dev/guide/features.html#content-security-policy
 * - style-src: Both use 'unsafe-inline' for CSS-in-JS and dynamic styling.
 * - connect-src: Dev allows localhost:5173 (Vite dev server) + ws:// for HMR websocket.
 *   Both dev and production restrict connections to specific whitelisted domains.
 *
 * Whitelisted external domains (connect-src):
 * - *.supabase.co           -- Supabase backend (auth, database, edge functions)
 * - graph.microsoft.com     -- Microsoft Graph API (Outlook mail/contacts)
 * - login.microsoftonline.com -- Microsoft OAuth2 authentication
 * - accounts.google.com     -- Google OAuth2 authentication
 * - *.googleapis.com        -- Google APIs (Gmail, userinfo, token, Maps)
 * - www.apple.com           -- Apple iTunes driver downloads (Windows only)
 */
function setupContentSecurityPolicy(): void {
  const isDevelopment =
    process.env.NODE_ENV === "development" || !app.isPackaged;

  // Whitelisted external domains the app connects to.
  // Adding a new API integration? Add its domain here or requests will be blocked by CSP.
  const allowedConnectDomains = [
    "https://*.supabase.co", // Supabase backend (URL from SUPABASE_URL env var)
    "https://graph.microsoft.com", // Microsoft Graph API (mail, contacts)
    "https://login.microsoftonline.com", // Microsoft OAuth2 (all tenants)
    "https://accounts.google.com", // Google OAuth2 authentication
    "https://*.googleapis.com", // Google APIs (oauth2, www, maps)
    "https://www.apple.com", // Apple iTunes driver download (Windows)
  ].join(" ");

  // Log CSP mode on startup for debugging
  if (isDevelopment) {
    log.info("[CSP] Development mode - tightened CSP active");
  }

  session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    // Configure CSP based on environment
    // Development: Allow localhost dev server and inline styles for HMR
    // Production: Strict CSP without unsafe-eval, connections restricted to whitelist
    const cspDirectives = isDevelopment
      ? [
          "default-src 'self'",
          // NOTE: 'unsafe-inline' required for Vite HMR - cannot be removed without
          // breaking hot module replacement. Production does not use this directive.
          "script-src 'self' 'unsafe-inline'",
          // NOTE: 'unsafe-inline' required for CSS-in-JS and dynamic styling.
          // This is also needed in production for the same reason.
          "style-src 'self' 'unsafe-inline'",
          "img-src 'self' data: cid: https: keepr-attachment:",
          "font-src 'self' data:",
          // Tightened: Specific port 5173 for Vite dev server + whitelisted external domains
          // Port 5173 is Vite's default dev server port (see vite.config.js and package.json)
          `connect-src 'self' http://localhost:5173 ws://localhost:5173 ${allowedConnectDomains}`,
          "media-src 'self' keepr-attachment:",
          "object-src 'none'",
          "base-uri 'self'",
          "form-action 'self'",
          "frame-ancestors 'none'",
          "worker-src 'self' blob:",
          "upgrade-insecure-requests",
        ]
      : [
          "default-src 'self'",
          "script-src 'self'",
          // NOTE: 'unsafe-inline' required for CSS-in-JS and dynamic styling
          "style-src 'self' 'unsafe-inline'",
          "img-src 'self' data: cid: https: keepr-attachment:",
          "font-src 'self' data:",
          // Tightened: Only whitelisted external domains (no https: wildcard)
          `connect-src 'self' ${allowedConnectDomains}`,
          "media-src 'self' keepr-attachment:",
          "object-src 'none'",
          "base-uri 'self'",
          "form-action 'self'",
          "frame-ancestors 'none'",
          "worker-src 'self' blob:",
        ];

    callback({
      responseHeaders: {
        ...details.responseHeaders,
        "Content-Security-Policy": [cspDirectives.join("; ")],
      },
    });
  });
}

/**
 * Set up permission handlers to deny all web permissions by default,
 * whitelisting only the permissions the app actually needs.
 *
 * This prevents the Electron app from granting permissions that could
 * be exploited (camera, microphone, geolocation, etc.) while allowing
 * clipboard and notification access needed for normal operation.
 */
function setupPermissionHandlers(): void {
  const allowedPermissions = new Set([
    "clipboard-read",
    "clipboard-sanitized-write",
    "notifications",
  ]);

  session.defaultSession.setPermissionRequestHandler(
    (_webContents, permission, callback) => {
      const allowed = allowedPermissions.has(permission);
      if (!allowed) {
        log.debug(
          `[Permissions] Denied permission request: ${permission}`
        );
      }
      callback(allowed);
    }
  );

  session.defaultSession.setPermissionCheckHandler(
    (_webContents, permission) => {
      return allowedPermissions.has(permission);
    }
  );

  log.info(
    "[Permissions] Permission handlers configured (deny-by-default, allowed: clipboard-read, clipboard-sanitized-write, notifications)"
  );
}

/**
 * BACKLOG-3816: the quit prompt while the kept iPhone backup is being secured. Checked
 * first in before-quit and, on Windows, in the main window's close.
 */
const sealQuitPrompt = installSealQuitPrompt(
  createSealQuitPrompt({
    app,
    sealPercent: () => getBackupAtRest().sealPassPercent(),
    ask: async (percent, signal) => {
      const heading = sealQuitPromptHeading(percent);
      // macOS shows no title in a message box, so the heading is the message there too.
      const options: Electron.MessageBoxOptions = {
        type: "warning",
        buttons: [SEAL_QUIT_KEEP_RUNNING, SEAL_QUIT_QUIT_ANYWAY],
        defaultId: 0,
        cancelId: 0,
        title: heading,
        message: heading,
        detail: SEAL_QUIT_PROMPT_DETAIL,
        signal,
      };
      const parent = getMainWindow();
      const { response } =
        parent && !parent.isDestroyed() && parent.isVisible()
          ? await dialog.showMessageBox(parent, options)
          : await dialog.showMessageBox(options);
      return response === 1 ? "quit" : "keep";
    },
    log: (message, meta) => log.info(message, meta),
  }),
);

// BACKLOG-3456: what attachWindowRecovery needs from the main process (TASK-1968
// crash dialog, BACKLOG-3784/3785/3884 freeze tracking).
const windowRecoveryDeps: WindowRecoveryDeps = {
  isPackaged: () => app.isPackaged,
  showCrashDialog: async (reason) =>
    (
      await dialog.showMessageBox({
        type: "error",
        title: "Application Error",
        message: "The application encountered an error.",
        detail: `Reason: ${reason}`,
        buttons: ["Reload", "Quit"],
        defaultId: 0,
        cancelId: 1,
      })
    ).response,
  promptUnresponsive: async () =>
    (
      await dialog.showMessageBox({
        type: "warning",
        title: "Application Not Responding",
        message: "The application is not responding.",
        detail: "Would you like to wait or reload?",
        buttons: ["Wait", "Reload", "Quit"],
        defaultId: 0,
        cancelId: 0,
      })
    ).response,
  reportCrash: (details) => {
    // Capture crash in Sentry (TASK-1967)
    Sentry.captureMessage(`Renderer process gone: ${details.reason}`, {
      level: "fatal",
      extra: { reason: details.reason, exitCode: details.exitCode },
    });
  },
  logError: (line, details) => {
    console.error(line, details.reason, details.exitCode);
    log.error(line, details.reason, details.exitCode);
  },
  warn: (line) => {
    console.warn(line);
    log.warn(line);
  },
  createTracker: () =>
    new WindowResponsivenessTracker({
      log: (line) => log.info(line),
      capture: (message, context) => {
        Sentry.captureMessage(message, context);
      },
      getPhase: () => syncTimeline.currentPhase(),
      getScreen: () => currentScreenName(),
      onFreeze: createWindowFreezeReporter(),
    }),
  attachTracking: attachResponsivenessTracking,
  noteUserReload: () => sessionSecurityService.noteUserReload(),
  quit: () => app.quit(),
};

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: WINDOW_CONFIG.DEFAULT_WIDTH,
    height: WINDOW_CONFIG.DEFAULT_HEIGHT,
    webPreferences: {
      devTools: devToolsPreference(), // BACKLOG-3830
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, "preload.js"),
      // BACKLOG-3363: synchronous flag for the preload (process.argv), present
      // only on Windows on ARM. Read on every createWindow() (macOS activate
      // re-creates the window).
      // BACKLOG-3927: likewise, a token present only in the Microsoft Store build.
      additionalArguments: [
        ...(getHostArchitecture().windows_arm64 ? [WINDOWS_ARM64_ARGV_TOKEN] : []),
        ...(isStoreBuild() ? [STORE_BUILD_ARGV_TOKEN] : []),
      ],
    },
    titleBarStyle: WINDOW_CONFIG.TITLE_BAR_STYLE as
      | "default"
      | "hidden"
      | "hiddenInset"
      | "customButtonsOnHover",
    backgroundColor: WINDOW_CONFIG.BACKGROUND_COLOR,
  });

  // BACKLOG-3454: hand the new window to the registry every handler's sender
  // reads. On macOS `activate` (the Dock icon) calls createWindow() again after
  // the user closes the window, and `register*Handlers(mainWindow!)` ran once in
  // `whenReady` — so without this line every main->renderer push after a reopen
  // goes to the destroyed first window and is dropped in silence. THE SOLE
  // WRITER: `windowRecreation-3454.test.ts` fails if this call leaves.
  setMainWindow(mainWindow);
  guardMainWindow(mainWindow); // BACKLOG-4274: push filter + window-open handler

  // BACKLOG-3456: crash / unresponsive recovery for THIS window. Here, not in
  // whenReady, so a window macOS `activate` rebuilds after the last one closed
  // gets it too.
  attachWindowRecovery(mainWindow, windowRecoveryDeps);

  // BACKLOG-3283: on macOS closing the window hides it (a quit lets it close).
  attachHideOnClose(mainWindow, process.platform);

  // BACKLOG-3816: Windows ends the session through the window; not the user's quit.
  mainWindow.on("query-session-end", () => noteSystemQuit("os-shutdown"));
  mainWindow.on("session-end", () => noteSystemQuit("os-shutdown"));
  // BACKLOG-3816: on Windows closing the window quits the app. Ask here, while the
  // window is still open, so "Keep running" leaves it open (in before-quit it is gone).
  if (process.platform !== "darwin") {
    mainWindow.on("close", (e) => {
      if (submissionService.isSubmitting) return; // the submission dialog asks instead
      sealQuitPrompt.check(e);
    });
  }

  // Prevent closing while a submission is uploading
  mainWindow.on("close", (e) => {
    // BACKLOG-3283: on macOS a close that is not a quit only hides; the upload goes on.
    if (process.platform === "darwin" && !isQuitting()) return;
    if (submissionService.isSubmitting) {
      e.preventDefault();
      // The quit this close belonged to is cancelled; no Electron event says so.
      const wasQuitting = isQuitting();
      clearQuitting();
      if (mainWindow && !mainWindow.isVisible()) mainWindow.show();
      dialog
        .showMessageBox(mainWindow!, {
          type: "warning",
          buttons: ["Keep Uploading", "Quit Anyway"],
          defaultId: 0,
          cancelId: 0,
          title: "Submission In Progress",
          message: "A transaction is being submitted to your broker.",
          detail:
            "Closing now will result in an incomplete submission. Are you sure you want to quit?",
        })
        .then(({ response }) => {
          if (response === 1) {
            // User chose "Quit Anyway" — force close
            mainWindow?.destroy();
            if (wasQuitting) app.quit();
          }
        });
    }
  });

  // Load the app
  if (isE2EServeDistMode()) {
    // BACKLOG-1940: unpackaged QA-driver run — load the BUILT dist/ assets via the
    // app:// protocol (registered below), NOT the Vite dev server. Deterministic,
    // no dev server needed. Dev-only + double-gated (see isE2EServeDistMode).
    log.info("[E2E] KEEPR_E2E=1 (unpackaged) — loading built dist/ via app:// protocol");
    mainWindow.loadURL('app://./index.html');
  } else if (process.env.NODE_ENV === "development" || !app.isPackaged) {
    mainWindow.loadURL(DEV_SERVER_URL);
    mainWindow.webContents.openDevTools();
  } else {
    // TASK-2051: Use custom app:// protocol instead of file:// for security hardening.
    // This allows GrantFileProtocolExtraPrivileges fuse to be disabled.
    mainWindow.loadURL('app://./index.html');

    // Check for updates after window loads (only in production)
    // macOS App Translocation: When the app is run from a quarantined/translocated
    // path (e.g., /private/var/folders/.../AppTranslocation/...), Squirrel.Mac cannot
    // write to the app bundle, causing "Cannot update while running on a read-only volume".
    // Detect this and skip auto-update, notifying the user to move to /Applications.
    if (process.platform === "darwin" && process.execPath.includes("/AppTranslocation/")) {
      log.warn("[AutoUpdater] App Translocation detected — skipping auto-update. Path:", process.execPath);
      setTimeout(() => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send("app-translocation-detected");
        }
      }, UPDATE_CHECK_DELAY);
    } else {
      setTimeout(() => {
        // BACKLOG-1903/1905 (B2, organic path): autoDownload defaults to true
        // (AppUpdater.js:109), so a successful check immediately kicks off
        // downloadUpdate() and exposes its promise ONLY on the returned
        // UpdateCheckResult.downloadPromise. If that promise (or the check
        // promise, which re-throws after emitting "error" at AppUpdater.js:264-272)
        // rejects UNHANDLED, it reaches process.on("unhandledRejection")
        // (main.ts) and is captured WITHOUT the `component: auto-updater` tag,
        // so scrubUpdaterEventPII never runs and a raw signed-URL token
        // (X-Amz-Signature) ships. Attach no-op catches to BOTH: the real,
        // user-facing surfacing already happens via the tagged autoUpdater
        // "error" event → handleUpdaterError → surfaceUpdaterError. These
        // catches ONLY prevent the untagged/unscrubbed duplicate capture.
        // BACKLOG-3927: no feed contact in the Store build.
        // BACKLOG-3469: the stored auto-download value is applied BEFORE the
        // check runs (electron-updater reads autoDownload inside the check).
        runStartupUpdateCheck(autoUpdater, () =>
          checkForUpdatesUnlessStore(autoUpdater, "startup")
            ?.then((result) => {
              result?.downloadPromise?.catch(() => {
                /* surfaced via the tagged autoUpdater "error" event */
              });
            })
            .catch(() => {
              /* surfaced via the tagged autoUpdater "error" event */
            }),
        ).catch(() => {
          /* surfaced via the tagged autoUpdater "error" event */
        });
      }, UPDATE_CHECK_DELAY);
    }
  }
}

// TASK-2330: Download stall detection timer
// If no download-progress event fires within DOWNLOAD_STALL_TIMEOUT_MS during
// an active download, we report a stall to Sentry so we can diagnose stuck updates.
let downloadStallTimer: ReturnType<typeof setTimeout> | null = null;

// ==========================================
// BACKLOG-1903: Auto-updater failure telemetry state
// ==========================================
// The last UpdateInfo seen from `update-available` — read by the error handler
// to enrich diagnostics with targetVersion / expected sha512+size.
let lastUpdateInfo: UpdaterUpdateInfoLike | null = null;
// Whether the in-flight download was a differential (blockmap) download.
let differentialDownloadInFlight = false;
// Ensures the "download started" breadcrumb fires only once per download cycle.
let downloadStartBreadcrumbEmitted = false;

// ==========================================
// BACKLOG-1905: Auto-update self-recovery state
// ==========================================
// Per-check-cycle attempt counters that drive the retry/fallback policy. Reset
// on `checking-for-update` alongside the 1903 telemetry state above. Recovery is
// keyed on errorType (see updaterRetryPolicy.decideRecovery):
//   - checksum_mismatch : force ONE full (non-differential) re-download, then surface.
//   - network_timeout   : retry the download up to N=2 (3 total) with backoff, then surface.
//   - everything else   : surface immediately.
let updaterRetryState: RetryState = createRetryState();

// BACKLOG-1905 (B3): whether the DOWNLOAD phase is reachable THIS check cycle.
// Set on `update-available` (guarantees updateInfoAndProvider != null), reset on
// `checking-for-update` alongside the retry-state reset. Recovery re-issues
// downloadUpdate(), which only makes sense once an update is available — a
// `network_timeout` from the CHECK phase (offline; updateInfoAndProvider null)
// would otherwise trigger a re-download that synchronously rejects with
// "Please check update first" (AppUpdater.js:437-440), re-enter here
// misclassified as `unknown`, and lose the original offline error. Keying on
// `update-available` (rather than the first `download-progress`) also restores
// the retry affordance for pre-first-byte download failures.
let updaterDownloadStarted = false;

/**
 * Whether Sentry is actually reporting in this process. Mirrors the init gate
 * at Sentry.init() in ./bootstrap/installSentry.ts (app.isPackaged ||
 * SENTRY_DSN present), plus the user's "Send crash reports" switch
 * (BACKLOG-3801) — with it off nothing is sent, so no id is real. When disabled,
 * Sentry.captureException() returns a synthetic id we must NOT treat as a real
 * event_id (BACKLOG-1903 REQUIRED change #4).
 */
function isSentryEnabled(): boolean {
  return (app.isPackaged || !!process.env.SENTRY_DSN) && isCrashReportingEnabled();
}

/**
 * BACKLOG-1903: Enriched auto-updater error handler.
 *
 * Shared by the real `autoUpdater.on("error")` listener AND the dev-only
 * "simulate update error" IPC so QA can deterministically drive each fingerprint
 * class through the EXACT production path.
 *
 * Responsibilities:
 * - Fingerprint the error (checksum/signature/network/…): Sentry groups by type
 *   via `fingerprint` + an indexed `errorType` tag.
 * - Attach structured, PII-safe diagnostics (targetVersion, feed/manifest URL,
 *   expected/actual sha512 + size, downloadMode). All URLs/strings are
 *   query-stripped and free of local paths (see updateDiagnostics.ts).
 * - Record a linkable snapshot (Sentry event_id + type) for support tickets.
 * - Forward a structured `{ message, errorType, sentryEventId }` payload to the
 *   renderer (still resilient to plain-string consumers during transition).
 */
function handleUpdaterError(err: Error): void {
  log.error("Error in auto-updater:", err);

  // FF3: clear the download-stall timer immediately on ANY updater error. The
  // clear in surfaceUpdaterError() is not reached when self-recovery early-returns
  // below, which would leave the 60s timer armed and fire a spurious
  // "download stalled" captureMessage after we've already handled the error.
  if (downloadStallTimer) {
    clearTimeout(downloadStallTimer);
    downloadStallTimer = null;
  }

  // Sanitize the feed URL (best-effort — getFeedURL may throw before configure).
  let rawFeedUrl: string | undefined;
  try {
    rawFeedUrl = autoUpdater.getFeedURL() ?? undefined;
  } catch {
    rawFeedUrl = undefined;
  }

  const diagnostics = extractUpdaterDiagnostics(err, lastUpdateInfo ?? undefined, {
    feedUrl: rawFeedUrl,
    differential: differentialDownloadInFlight,
  });
  const errorType = diagnostics.errorType;
  // Keep the historical field name used by prior handler + tests.
  const sanitizedMessage = diagnostics.sanitizedMessage;

  // ==========================================
  // BACKLOG-1905: self-recovery BEFORE surfacing
  // ==========================================
  // Consult the pure retry policy. For checksum_mismatch we force ONE clean full
  // (non-differential) re-download; for network_timeout we retry the download up
  // to N=2 with backoff. In both cases we emit a Sentry breadcrumb and RETURN
  // early WITHOUT capturing an exception or forwarding update-error to the
  // renderer — the user should never see a failure card while we're still
  // recovering. If the recovery attempt itself fails, autoUpdater fires `error`
  // again and we re-enter here with the counter advanced, eventually surfacing.
  //
  // NOTE: the dev-only simulate hook drives this branch so the breadcrumbs are
  // observable, but the REAL disableDifferentialDownload + downloadUpdate()
  // re-attempt is proven by a mocked-autoUpdater unit test
  // (executeRecovery in updaterRetryPolicy.test.ts).
  // BACKLOG-3469: with the auto-download switch off, recovery never downloads.
  const decision = decideRecovery(
    errorType,
    updaterRetryState,
    recoveryMayDownload(autoUpdater, updaterDownloadStarted),
  );
  const recovered = executeRecovery(decision, updaterRetryState, autoUpdater, {
    onAttempt: (d) => {
      log.warn(`[AutoUpdater] self-recovery: ${d.reason}`);
      Sentry.addBreadcrumb({
        category: "auto-updater",
        message: `Self-recovery: ${d.reason}`,
        level: "info",
        data: {
          errorType,
          action: d.action,
          backoffMs: d.backoffMs,
          targetVersion: diagnostics.targetVersion,
        },
      });
    },
    onError: (retryErr) => {
      // B2: the DEFERRED recovery download rejected. Only LOG here — do NOT
      // Sentry.captureException(): a capture from this context would lack the
      // `component: auto-updater` tag and bypass scrubUpdaterEventPII (which is
      // tag-scoped), leaking raw X-Amz-Signature tokens. When the recovery
      // downloadUpdate() truly fails, electron-updater emits its own
      // autoUpdater "error", which re-enters handleUpdaterError and surfaces via
      // the tagged/scrubbed surfaceUpdaterError path.
      log.error("[AutoUpdater] Recovery download rejected:", retryErr);
    },
  });

  // If a recovery action was taken, do NOT surface yet — the user should never
  // see a failure card while we're still recovering. autoUpdater will fire
  // `error` again if the recovery attempt itself fails, re-entering here with the
  // counter advanced, so we eventually surface.
  if (recovered) return;

  // Recovery exhausted / not applicable — surface the failure (1903 behavior).
  surfaceUpdaterError(err, diagnostics, sanitizedMessage);
}

/**
 * BACKLOG-1903/1905: surface a FINAL (unrecoverable) updater failure — capture
 * to Sentry with a stable fingerprint, record a linkable snapshot for support
 * tickets, and forward a structured `update-error` payload to the renderer.
 *
 * Extracted from handleUpdaterError so the self-recovery path (1905) can decide
 * whether to recover first and only call this once recovery is exhausted.
 */
function surfaceUpdaterError(
  err: Error,
  diagnostics: ReturnType<typeof extractUpdaterDiagnostics>,
  sanitizedMessage: string,
): void {
  const errorType = diagnostics.errorType;

  // Build PII-safe structured context/extra. Undefined fields are dropped so we
  // never write empty/placeholder values or raw local paths into Sentry.
  const failureContext: Record<string, unknown> = {
    errorType,
    currentVersion: app.getVersion(),
    platform: process.platform,
    arch: process.arch,
    downloadMode: diagnostics.downloadMode,
  };
  if (diagnostics.targetVersion) failureContext.targetVersion = diagnostics.targetVersion;
  if (diagnostics.feedUrl) failureContext.feedUrl = diagnostics.feedUrl;
  if (diagnostics.manifestUrl) failureContext.manifestUrl = diagnostics.manifestUrl;
  if (diagnostics.expectedSha512) failureContext.expectedSha512 = diagnostics.expectedSha512;
  if (diagnostics.actualSha512) failureContext.actualSha512 = diagnostics.actualSha512;
  if (typeof diagnostics.expectedSize === "number") failureContext.expectedSize = diagnostics.expectedSize;
  if (typeof diagnostics.actualSize === "number") failureContext.actualSize = diagnostics.actualSize;

  // Context is searchable-per-event; also stamp it globally so any concurrent
  // event carries the same failure snapshot.
  Sentry.setContext("auto-updater-failure", failureContext);

  // Capture with a stable fingerprint so failures GROUP by errorType instead of
  // collapsing into the single generic "failed to verify" issue.
  const sentryEventId = Sentry.captureException(err, {
    fingerprint: ["auto-updater", errorType],
    tags: {
      component: "auto-updater",
      errorType,
      currentVersion: app.getVersion(),
      platform: process.platform,
      arch: process.arch,
      downloadMode: diagnostics.downloadMode,
    },
    extra: { ...failureContext, sanitizedMessage },
  });

  // REQUIRED #4: only treat the id as real when Sentry is actually enabled.
  const linkableEventId = isSentryEnabled() ? sentryEventId : null;

  // Record a linkable snapshot for support-ticket correlation (10-min window).
  setLastUpdaterFailure({
    sentryEventId: linkableEventId,
    errorType,
    targetVersion: diagnostics.targetVersion,
    at: Date.now(),
  });

  // TASK-2330: Clear stall timer on error to prevent stale fire.
  if (downloadStallTimer) {
    clearTimeout(downloadStallTimer);
    downloadStallTimer = null;
  }

  // macOS: Classify "read-only volume" errors as App Translocation issues and
  // surface actionable guidance instead of a generic error. Translocation takes
  // precedence over the generic error banner.
  const errMsg = err?.message?.toLowerCase() ?? "";
  const isTranslocationError =
    process.platform === "darwin" &&
    (errMsg.includes("read-only volume") || errMsg.includes("readonly"));

  if (mainWindow && !mainWindow.isDestroyed()) {
    if (isTranslocationError) {
      log.warn("[AutoUpdater] Read-only volume error — likely App Translocation");
      mainWindow.webContents.send("app-translocation-detected");
    } else {
      // BACKLOG-1641/1903: Forward a STRUCTURED error payload so the UI can show
      // an error state (and 1905 can act on errorType). The renderer keeps a
      // string-or-object guard, so this stays backward compatible.
      mainWindow.webContents.send("update-error", {
        message: sanitizedMessage,
        errorType,
        sentryEventId: linkableEventId,
      });
    }
  }
}

const appStartTime = Date.now();
app.whenReady().then(async () => {
  // BACKLOG-2962: a capability is missing and the composition root is about to
  // show "Keepr cannot start" and exit 1 once its Sentry flush settles. Nothing
  // below may run meanwhile — `runStartupHealthChecks()` would demand the very
  // capability that is missing, and `createWindow()` would open a window.
  if (getStartupFailure()) return;
  log.debug(`[PERF] app.whenReady: ${Date.now() - appStartTime}ms`);

  // BACKLOG-3816: an OS shutdown / restart / logout (macOS, Linux) is not the user's
  // quit — the "securing your iPhone backup" quit prompt is not shown for it.
  powerMonitor.on("shutdown", () => noteSystemQuit("os-shutdown"));

  // BACKLOG-3943: let the OCR queue run (image-only PDF attachments). The post-sync
  // drain is skipped while the machine is on battery power.
  startAttachmentOcr({ isOnBatteryPower: () => powerMonitor.isOnBatteryPower() });

  // BACKLOG-2709: on the FIRST launch against a new development directory, say
  // so before the window appears. The app is about to open an empty database on
  // a machine where the real one still exists, and a silently blank contact
  // list is indistinguishable from data loss.
  //
  // Blocking on purpose: this is the one moment the message has to land.
  // Suppressed under KEEPR_E2E (a modal would hang the Playwright driver) and
  // when the caller chose the directory explicitly via KEEPR_USER_DATA_DIR.
  const appDataPaths = getAppliedAppDataPaths();
  if (
    appDataPaths?.isFirstRun &&
    !appDataPaths.isExplicitOverride &&
    process.env.KEEPR_E2E !== "1"
  ) {
    const notice = buildFirstRunNotice(appDataPaths);
    log.info("[AppData] First run in development directory", {
      dir: appDataPaths.dir,
    });
    try {
      await dialog.showMessageBox({
        type: "info",
        buttons: ["Continue"],
        defaultId: 0,
        title: notice.title,
        message: notice.message,
        detail: notice.detail,
      });
    } catch (error) {
      // Never block startup on the notice itself.
      log.warn("[AppData] First-run notice failed to display", error);
    }
  }

  // Configure auto-updater after app is ready
  autoUpdater.logger = log;
  // BACKLOG-4245: prereleases off and downgrades off before any update check
  // (startup, periodic or manual) can run. The stored beta-updates preference
  // is applied later by the startup read and by preferences:get / :update.
  applyBetaUpdatesOff(autoUpdater);
  // BACKLOG-4245: sign-out or a different user's session turns prereleases off.
  installBetaUpdatesSessionReset(autoUpdater);
  // BACKLOG-4245: beta eligibility reads and the Settings switch state.
  registerBetaUpdatesHandlers(autoUpdater);

  // Auto-updater event handlers (TASK-2330: comprehensive Sentry monitoring)
  autoUpdater.on("checking-for-update", () => {
    log.info("Checking for update...");
    // BACKLOG-1903: reset per-check failure-context state so a stale differential
    // flag from a previous cycle can't leak into a new failure's diagnostics.
    differentialDownloadInFlight = false;
    downloadStartBreadcrumbEmitted = false;
    // BACKLOG-1905: reset self-recovery counters for the new cycle, and clear the
    // differential-download override so a fresh check starts on the efficient
    // (blockmap) path again rather than being permanently forced to full.
    updaterRetryState = createRetryState();
    // BACKLOG-1905 (B3): a new cycle has no download in flight yet.
    updaterDownloadStarted = false;
    autoUpdater.disableDifferentialDownload = false;
    Sentry.addBreadcrumb({
      category: "auto-updater",
      message: "Checking for update",
      level: "info",
      data: { currentVersion: app.getVersion() },
    });
  });

  autoUpdater.on("update-available", (info) => {
    log.info("Update available:", info);
    // BACKLOG-1903: store the UpdateInfo so the error handler can enrich
    // diagnostics with targetVersion / expected sha512 + size.
    lastUpdateInfo = {
      version: info.version,
      files: Array.isArray(info.files)
        ? info.files.map((f) => ({ url: f.url, sha512: f.sha512, size: f.size }))
        : undefined,
      sha512: (info as { sha512?: string }).sha512,
    };
    // BACKLOG-1905 (B3): mark the download phase as reachable this cycle. Keyed on
    // `update-available` (not the first `download-progress`) because that event
    // guarantees `updateInfoAndProvider != null` — the true invariant recovery
    // needs: re-issuing downloadUpdate() is now safe (won't hit the offline
    // "Please check update first" path, AppUpdater.js:437-440). This restores the
    // retry affordance for PRE-first-byte failures (connection refused / DNS /
    // 403 on the signed URL / blockmap fetch) that never emit download-progress,
    // while still preserving the check-phase gate: an offline check never fires
    // `update-available`, so the flag stays false and the failure surfaces at once.
    updaterDownloadStarted = true;
    Sentry.addBreadcrumb({
      category: "auto-updater",
      message: `Update available: ${info.version}`,
      level: "info",
      data: {
        version: info.version,
        fileCount: Array.isArray(info.files) ? info.files.length : 0,
        expectedSize: lastUpdateInfo.files?.find((f) => typeof f.size === "number")?.size,
      },
    });
    if (mainWindow && !mainWindow.isDestroyed()) {
      // BACKLOG-3469: tell the renderer whether a download starts by itself
      // (switch on) or waits for the user's Download click (switch off).
      mainWindow.webContents.send("update-available", {
        ...info,
        autoDownload: autoUpdater.autoDownload,
      });
    }
  });

  autoUpdater.on("update-not-available", (info) => {
    log.info("Update not available:", info);
    Sentry.addBreadcrumb({ category: "auto-updater", message: `Update not available (current: ${info.version})`, level: "info" });
  });

  autoUpdater.on("error", (err) => handleUpdaterError(err));

  autoUpdater.on("download-progress", (progressObj) => {
    const message = `Download speed: ${progressObj.bytesPerSecond} - Downloaded ${progressObj.percent.toFixed(2)}%`;
    log.info(message);
    // BACKLOG-1905 (B3): the download-phase gate (updaterDownloadStarted) is now
    // set on `update-available` — which always precedes download-progress and
    // guarantees updateInfoAndProvider != null — so no set is needed here.
    // BACKLOG-1903: emit a one-time "download started" breadcrumb so a later
    // failure's Sentry trail shows: check → available(version) → download → error.
    // electron-updater's ProgressInfo does not expose differential-vs-full, so
    // downloadMode is authoritatively derived at error time from the message.
    if (!downloadStartBreadcrumbEmitted) {
      downloadStartBreadcrumbEmitted = true;
      Sentry.addBreadcrumb({
        category: "auto-updater",
        message: "Download in progress",
        level: "info",
        data: {
          version: lastUpdateInfo?.version,
          totalBytes: progressObj.total,
        },
      });
    }
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send("update-progress", progressObj);
    }
    // TASK-2330: Reset download stall detection timer on each progress event.
    // If no progress fires within DOWNLOAD_STALL_TIMEOUT_MS, report a stall.
    if (downloadStallTimer) {
      clearTimeout(downloadStallTimer);
    }
    downloadStallTimer = setTimeout(() => {
      Sentry.captureMessage("Auto-update download stalled — no progress for 60s", {
        level: "warning",
        tags: {
          component: "auto-updater",
          currentVersion: app.getVersion(),
        },
        extra: {
          lastPercent: progressObj.percent,
          lastBytesPerSecond: progressObj.bytesPerSecond,
        },
      });
      downloadStallTimer = null;
    }, DOWNLOAD_STALL_TIMEOUT_MS);
  });

  autoUpdater.on("update-downloaded", (info) => {
    log.info("Update downloaded:", info);
    Sentry.addBreadcrumb({ category: "auto-updater", message: `Update downloaded: ${info.version}`, level: "info" });
    // TASK-2330: Clear stall timer — download completed successfully
    if (downloadStallTimer) {
      clearTimeout(downloadStallTimer);
      downloadStallTimer = null;
    }
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send("update-downloaded", info);
    }
  });

  // ==========================================
  // CUSTOM APP PROTOCOL HANDLER (TASK-2051)
  // ==========================================
  // Register the app:// protocol handler to serve renderer content from dist/.
  // This replaces file:// protocol usage, allowing GrantFileProtocolExtraPrivileges
  // fuse to be disabled for security hardening.
  // Only needed in production -- dev mode uses Vite dev server (http://localhost:5173).
  // BACKLOG-1940: also register it for the unpackaged E2E-driver mode, which loads the
  // built dist/ assets via app:// (see isE2EServeDistMode). Dev-only + double-gated.
  if (app.isPackaged || isE2EServeDistMode()) {
    protocol.handle('app', (request) => {
      const url = new URL(request.url);
      // Decode URI-encoded characters in the pathname (e.g., %20 -> space)
      let pathname = decodeURIComponent(url.pathname);
      // Remove leading slash on Windows paths (app://./file -> /file -> file)
      if (process.platform === 'win32' && pathname.startsWith('/')) {
        pathname = pathname.slice(1);
      }
      // Resolve the file path relative to the dist/ directory
      // path.normalize prevents path traversal (../../etc/passwd -> etc/passwd)
      const normalizedPath = path.normalize(pathname);
      const distDir = path.join(__dirname, '..', 'dist');
      const filePath = path.join(distDir, normalizedPath);
      // Security: Ensure the resolved path is within the dist/ directory
      if (!filePath.startsWith(distDir)) {
        log.warn('[Protocol] Blocked path traversal attempt:', request.url);
        return new Response('Forbidden', { status: 403 });
      }
      return net.fetch(`file://${filePath}`);
    });
    log.info('[Protocol] app:// protocol handler registered for production');
  }

  // BACKLOG-3816: keepr-attachment:// placeholder. Registered in every mode (dev
  // included) so the scheme always resolves; it answers 404 until the reader slice
  // (S2) replaces this body with the decrypting handler.
  protocol.handle('keepr-attachment', () => new Response('Not Found', { status: 404 }));

  // BACKLOG-3816: at-rest encryption background jobs. Runs once, after the local
  // database is open (DB init is renderer-triggered, after this point).
  atRestStartup.scheduleAfterDbReady(() => databaseService.isInitialized());

  // Set up Content Security Policy
  setupContentSecurityPolicy();

  // Set up permission handlers (deny-by-default)
  setupPermissionHandlers();

  // Database initialization is now ALWAYS deferred to the renderer process
  // This allows us to show an explanation screen (KeychainExplanation) before the keychain prompt
  //
  // The renderer will call 'system:initialize-secure-storage' which handles:
  // 1. Database initialization (triggers keychain prompt)
  // 2. Clearing sessions/tokens for session-only OAuth

  // ==========================================
  // PRE-AUTH HEALTH CHECKS (TASK-2101)
  // ==========================================
  // Run system-level health checks before creating the window.
  // Critical failures (P0/P1) show a dialog and quit the app.
  // Warnings (P2) are logged to Sentry but don't block startup.
  const healthResult = await runStartupHealthChecks();
  if (!healthResult.passed) {
    log.error("[HealthCheck] Pre-auth health checks failed, quitting app");
    app.quit();
    return;
  }
  log.debug(`[PERF] post-healthChecks: ${Date.now() - appStartTime}ms`);

  log.debug(`[PERF] pre-createWindow: ${Date.now() - appStartTime}ms`);
  installApplicationMenu(); // BACKLOG-3830
  createWindow();
  log.debug(`[PERF] post-createWindow: ${Date.now() - appStartTime}ms`);

  // RENDERER CRASH RECOVERY (TASK-1968) is attached per window inside
  // createWindow() — BACKLOG-3456.

  // ==========================================
  // COLD START DEEP LINK HANDLING (TASK-1500)
  // ==========================================
  // Handle deep link when app is cold started via URL
  // On macOS: URL comes through 'open-url' event, not command line
  // On Windows: URL is in process.argv
  if (process.platform === "win32") {
    const deepLinkUrl = process.argv.find((arg) => arg.startsWith("keepr://"));
    if (deepLinkUrl) {
      log.info("[DeepLink] Cold start with URL (Windows):", redactDeepLinkUrl(deepLinkUrl));
      // Wait for window to be ready before processing
      mainWindow?.webContents.once("did-finish-load", () => {
          handleDeepLinkCallback(deepLinkUrl);
      });
    }
  }
  // On macOS, cold start URLs come through the 'open-url' event which is already registered

  // Register existing handler modules
  registerAuthHandlers();
  registerTransactionCrudHandlers();
  registerTransactionExportHandlers({ startSubmissionSync: true });
  registerTransactionSearchHandlers();
  registerEmailSyncHandlers();
  registerEmailLinkingHandlers();
  registerEmailAutoLinkHandlers();
  registerReviewQueueHandlers();
  // BACKLOG-3366: hide / unhide individual texts from a transaction's export.
  registerHiddenTextHandlers();
  // BACKLOG-3965: when each deal was last opened (the Dashboard's Recent panel).
  registerTransactionOpenHandlers();
  // BACKLOG-3475: transaction checklists — broker templates, items, evidence links.
  registerChecklistHandlers();
  // BACKLOG-3619: RCS import from the Chrome extension. The loopback bridge
  // never throws; a taken port leaves it "unavailable" and the app runs on.
  registerRcsImportHandlers();
  registerAtRestHandlers();
  registerWindowLockHandlers(); // BACKLOG-4274 (L3)
  void startRcsExtensionBridge();
  registerAttachmentHandlers();
  registerContactHandlers();
  registerAddressHandlers();
  registerFeedbackHandlers();
  registerSystemHandlers();
  registerDiagnosticHandlers();
  registerUserSettingsHandlers();
  registerPreferenceHandlers();
  registerDeviceHandlers();
  registerBackupHandlers();
  registerSyncHandlers();
  registerDriverHandlers();

  // Initialize LLM services and register handlers
  const llmConfigService = new LLMConfigService();
  registerLLMHandlers(llmConfigService);

  // Register license handlers
  registerLicenseHandlers();

  // Register feature gate handlers (SPRINT-122)
  registerFeatureGateHandlers();
  // BACKLOG-4120 PR3: the one-attachment downloader is injected, so the Learn
  // handlers keep no static edge to the mail provider services.
  // BACKLOG-4219: the pilot report send / withdraw is injected, so the Learn
  // handlers keep no static edge to it; its startup and sign-in check starts here.
  const learnPilotReport = createLearnPilotReportService();
  registerLearnModeHandlers({ openQuestionAttachment, pilotReport: learnPilotReport });
  // BACKLOG-4212 PR3: "Senders you marked as newsletters" (own file: R5).
  registerLearnSuppressHandlers();
  startLearnPilotReportService(learnPilotReport);
  // BACKLOG-4243: Keepr Cloud channels and engine root. Makes no network call
  // and starts no timer unless Keepr Cloud is on for a user of this computer.
  // installCloudSync never throws (it logs and returns null); guarded here too
  // so nothing in it can stop the registrations below.
  try {
    installCloudSync();
  } catch {
    log.warn("[CloudSync] install threw");
  }
  // BACKLOG-4274 P5a: the menu-bar icon (macOS; shown while Keepr Cloud is on here). Never throws.
  installMenuBar({ createWindow });
  // BACKLOG-4274 P5a PR B: "open Keepr at login" (macOS): the ask at turn-on, the menu item, removal on turn-off. Never throws.
  installLoginItem();

  // Register per-transaction paywall entitlement handlers (BACKLOG-2006a)
  registerEntitlementHandlers();

  // BACKLOG-4175 PR4: sender rule-set download (main only; consumers read the store).
  startSenderRuleSetRefresher();

  // Register PAYG card-purchase handlers (BACKLOG-2015)
  registerPaymentHandlers();
  registerBillingHandlers(); // BACKLOG-3863

  // TASK-2086: Register pre-DB auth validation handler (SOC 2 CC6.1)
  registerPreAuthValidationHandler();

  // Register extracted handlers from handlers/ directory
  registerPermissionHandlers();
  registerConversationHandlers();
  registerMessageImportHandlers();
  registerOutlookHandlers();
  registerUpdaterHandlers();
  registerErrorLoggingHandlers();
  registerResetHandlers();
  registerAppCleanupHandlers();
  registerBackupRestoreHandlers();
  registerCcpaHandlers();
  registerDiagnosticLogHandlers();
  registerFailureLogHandlers();
  registerSupportTicketHandlers();
  registerSupportAccessHandlers();
  // BACKLOG-2430: the keychain gate is unlocked from inside
  // initializeSupportAccess(), not from here. It used to be a line in this
  // file, and deleting that line turned nothing red — the P0 this PR fixes was
  // itself unguarded, which is the same defect one level up. Nothing in
  // main.ts is reachable from a test, so the call lives in the module that is.
  // BACKLOG-2393: load the persisted support access window. There is nothing to
  // "restore" about the deadline itself — it is an absolute instant on disk, so
  // it is already correct before this runs. This reads it, closes the window if
  // the clock passed it while the app was shut, and restarts the upload
  // schedule if it is still open. Fire-and-forget: a diagnostics feature must
  // never be able to hold up startup.
  void initializeSupportAccess().catch((error) => {
    log.warn(`[SupportAccess] Initialization failed: ${String(error)}`);
  });

  // DEV-ONLY: Manual deep link handler for testing when protocol handler fails
  // Usage from DevTools console: window.api.system.manualDeepLink("keepr://callback?access_token=...&refresh_token=...")
  if (process.defaultApp) {
    ipcMain.handle("system:manual-deep-link", async (_event, url: string) => {
      log.info("[DeepLink] Manual trigger from DevTools:", redactDeepLinkUrl(url));
      await handleDeepLinkCallback(url);
      return { success: true };
    });
  }

  // ==========================================
  // BACKLOG-1903: DEV-ONLY updater-error simulation hook
  // ==========================================
  // Lets QA deterministically drive each fingerprint class through the SAME
  // production `handleUpdaterError` path so we can verify Sentry grouping,
  // structured fields, breadcrumbs, and ticket linkage without a real feed.
  // GATED on !app.isPackaged — this IPC is NOT registered in packaged builds.
  if (!app.isPackaged) {
    ipcMain.handle(
      "app:__simulate-update-error",
      async (_event, errorClass?: string) => {
        // Realistic electron-updater error strings per fingerprint class. The
        // signed-token URL below verifies the [SECURITY] sanitization path.
        const samples: Record<string, string> = {
          checksum_mismatch:
            "Error: sha512 checksum mismatch, expected Zm9vYmFyYmF6cXV4c3R1dg==, got YmFyYmF6cXV4c3R1dmZvbw== for https://objects.githubusercontent.com/asset/keepr.exe?X-Amz-Signature=deadbeef",
          signature_codesign:
            "Error: New version 2.99.0 is not signed by the application owner: SignerCertificate mismatch",
          network_timeout: "Error: net::ERR_CONNECTION_RESET",
          disk_space: "Error: ENOSPC: no space left on device, write",
          permission:
            "Error: EACCES: permission denied, open '/Applications/Keepr.app/Contents/Info.plist'",
          manifest_parse:
            "Error: Cannot parse latest.yml: unexpected token at line 3",
          feed_not_found:
            "HttpError: 404 Not Found while fetching latest.yml",
          unknown: "Error: something completely unexpected happened",
        };
        const key = errorClass && errorClass in samples ? errorClass : "unknown";
        const simulated = new Error(samples[key]);
        // Prime a target version so diagnostics carry targetVersion even without
        // a real update-available event in this simulated run.
        if (!lastUpdateInfo) {
          lastUpdateInfo = { version: "2.99.0" };
        }
        // BACKLOG-1905 (B3): the sim drives the DOWNLOAD-phase recovery path, so
        // mark a download as in flight — otherwise decideRecovery would treat
        // every simulated failure as a check-phase (offline) error and surface
        // immediately, defeating the point of the QA hook.
        updaterDownloadStarted = true;
        log.warn(`[AutoUpdater][DEV] Simulating update error: ${key}`);
        handleUpdaterError(simulated);
        return { success: true, simulated: key };
      },
    );
    log.info("[AutoUpdater][DEV] Registered app:__simulate-update-error IPC (dev only)");
  }
  reportIpcLockGateCoverage(); // BACKLOG-4274: every listener registered so far went through the gate

  // ==========================================
  // PERIODIC UPDATE CHECKS (TASK-1970)
  // ==========================================
  // Check for updates every 4 hours (production only)
  if (app.isPackaged) {
    const updateInterval = setInterval(() => {
      // BACKLOG-3927: no feed contact in the Store build.
      // BACKLOG-4245: a stored-on beta user's eligibility is re-read first
      // (bounded); everyone else checks at once.
      runAfterBetaEligibility(() => checkForUpdatesUnlessStore(autoUpdater, "periodic"))
        ?.then((result) => {
          // BACKLOG-1903/1905 (B2, organic path): also handle the auto-download
          // promise rejection so a failed periodic download can't leak a raw
          // signed-URL token via the untagged unhandledRejection capture. The
          // failure is still surfaced through the tagged autoUpdater "error"
          // event → handleUpdaterError → surfaceUpdaterError.
          result?.downloadPromise?.catch(() => {
            /* surfaced via the tagged autoUpdater "error" event */
          });
        })
        .catch((err: Error) => {
          console.warn("[Update] Periodic check failed:", err.message);
        });
    }, UPDATE_CHECK_INTERVAL);

    // Clean up interval on quit (prevent memory leak)
    app.on("before-quit", () => {
      clearInterval(updateInterval);
    });
  }
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

// BACKLOG-3598: a quit during an iPhone backup first stops idevicebackup2 (bounded).
const deferQuitForBackupStop = createBackupStopOnQuit(app, stopBackupForQuit);

// BACKLOG-3785: a quit while chats are being attached waits (bounded) for the link to
// finish instead of exiting between two write chunks.
const deferQuitForLink = createBackupStopOnQuit(app, () =>
  waitForLinksToFinish(undefined, () =>
    console.warn("[Quit] link still running after the max wait; quitting anyway"),
  ),
);

// BACKLOG-3816: a quit while the kept iPhone backup's index files are unsealed (a sync,
// or a seal still running) seals Manifest.db and the root plists first (bounded); the
// launch job seals the rest. Runs after the backup process has been stopped.
const deferQuitForBackupSeal = createBackupStopOnQuit(app, () => getBackupAtRest().sealIndexForQuit());

app.on("before-quit", (event) => {
  // BACKLOG-3816: first, a user quit while the iPhone backup is being secured asks.
  // "Keep running" cancels it here, before the deferrals below pause anything.
  if (sealQuitPrompt.check(event)) return;
  // BACKLOG-3598: must run before cleanupSyncHandlers() drops the orchestrator. When a
  // backup is running this defers the quit and returns; the rest of this handler then
  // runs once, on the re-quit.
  if (deferQuitForBackupStop(event)) return;
  if (deferQuitForLink(event)) return;
  if (deferQuitForBackupSeal(event)) return;
  // BACKLOG-3283: set only once nothing above held the quit.
  markQuitting();
  // BACKLOG-3943: clear the OCR queue and stop the running OCR child; the job in
  // flight writes nothing, so its row is picked up again after the next sync.
  stopAttachmentOcr();
  // TASK-1956: Shutdown persistent contact worker pool
  try {
    const { shutdownPool } = require("./workers/contactWorkerPool");
    shutdownPool();
  } catch { /* pool may not have been imported */ }
  // Clean up device detection polling
  cleanupDeviceHandlers();
  // Clean up sync handlers
  cleanupSyncHandlers();
  // Clean up transaction handlers (submission sync)
  cleanupTransactionHandlers();
  // BACKLOG-3619: close the RCS import bridge.
  void stopRcsExtensionBridge();
  // BACKLOG-1831: stop the shadow delta sync poller timers (interval hygiene)
  try {
    const { default: shadowDeltaSyncService } = require("./services/shadowDeltaSyncService");
    shadowDeltaSyncService.stop();
  } catch { /* service may never have been imported/started */ }
  // BACKLOG-2474: drop any scheduled contact-linking pass. The timers are
  // unref'd so they cannot hold the app open, but a pass firing into a
  // tearing-down process would run against a database on its way out.
  try {
    const { cancelPendingContactLinking } = require("./services/contactLinkingScheduler");
    cancelPendingContactLinking();
  } catch { /* service may never have been imported */ }
});

// BACKLOG-4274 P5a PR B (review MF-8): logs each activate's timing for the real-build measurement. Logs only.
installActivateTimingLog(app, () => getMainWindow() !== null, appStartTime);

app.on("activate", () => {
  // BACKLOG-2962: see the guard at the top of `whenReady` — `activate` fires
  // on first launch on macOS and would open a window during the fatal path.
  if (getStartupFailure()) return;
  // BACKLOG-3283: closing the window on macOS hides it; show that window.
  const existing = getMainWindow();
  if (existing) {
    bringAppToFront(existing);
    return;
  }
  createWindow();
});
