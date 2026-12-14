import React from "react";
import ReactDOM from "react-dom/client";
import * as Sentry from "@sentry/electron/renderer";
import App from "./App";
import { AuthProvider, NetworkProvider, PlatformProvider, useAuth, LicenseProvider, useLicense } from "./contexts";
import { StrictFeatureProvider } from "./contexts/StrictFeatureContext";
import ErrorBoundary from "./components/ErrorBoundary";
import { WindowLockBoundary } from "./components/lockScreen/WindowLockBoundary";
import {
  FeatureFlaggedProvider,
  LoadingOrchestrator,
} from "./appCore/state/machine";
import { clearCorruptedSession } from "./utils/clearCorruptedSession";
import { installRendererStallLogger } from "./utils/rendererStallLogger";
import { buildRendererSentryOptions } from "./utils/sentryRendererBreadcrumbs";
import "./index.css";

// Initialize Sentry in the renderer process (TASK-1967)
// Renderer inherits DSN and configuration from the main process via IPC.
// BACKLOG-4049: breadcrumbs and scope data are allow-listed before they are
// forwarded to the main process; see src/utils/sentryRendererBreadcrumbs.ts.
// The init argument stays an object literal with named keys (BACKLOG-3801
// checks it carries no dsn or transport).
const rendererSentryOptions = buildRendererSentryOptions(Sentry);
Sentry.init({
  beforeBreadcrumb: rendererSentryOptions.beforeBreadcrumb,
  integrations: rendererSentryOptions.integrations,
});

// BACKLOG-3884: log every renderer main-thread stall of >= 1 s to main.log.
installRendererStallLogger();

// BACKLOG-1632: Clear corrupted Supabase session data from localStorage
// before the SDK can attempt to parse it. Reports to Sentry if corruption found.
const corruptedKeys = clearCorruptedSession();
if (corruptedKeys.length > 0) {
  Sentry.captureMessage("Corrupted Supabase session cleared from localStorage", {
    level: "warning",
    tags: {
      component: "clearCorruptedSession",
      issue: "BACKLOG-1632",
    },
    extra: {
      corruptedKeys,
      count: corruptedKeys.length,
    },
  });
}

// Capture unhandled promise rejections in the renderer (BACKLOG-1119)
window.addEventListener('unhandledrejection', (event: PromiseRejectionEvent) => {
  Sentry.captureException(
    event.reason instanceof Error
      ? event.reason
      : new Error(String(event.reason ?? 'Unhandled promise rejection')),
    { tags: { mechanism: 'unhandledrejection' } }
  );
});

/**
 * Wrapper component that provides LicenseProvider with userId from AuthContext.
 * Must be rendered inside AuthProvider.
 */
function LicenseProviderWithAuth({ children }: { children: React.ReactNode }) {
  const { currentUser } = useAuth();
  return (
    <LicenseProvider userId={currentUser?.id ?? null}>
      <StrictFeatureProviderWithSession>{children}</StrictFeatureProviderWithSession>
    </LicenseProvider>
  );
}

/**
 * BACKLOG-3476: the session's strict plan answer for checklists, resolved once
 * above the transaction modal. Must be rendered inside LicenseProvider.
 */
function StrictFeatureProviderWithSession({ children }: { children: React.ReactNode }) {
  const { currentUser } = useAuth();
  const { organizationId } = useLicense();
  return (
    <StrictFeatureProvider userId={currentUser?.id ?? null} organizationId={organizationId}>
      {children}
    </StrictFeatureProvider>
  );
}

const rootElement = document.getElementById("root");

if (!rootElement) {
  throw new Error("Root element not found");
}

ReactDOM.createRoot(rootElement).render(
  <React.StrictMode>
    <ErrorBoundary>
      <PlatformProvider>
        <NetworkProvider>
          {/* BACKLOG-4274 (L3): a locked window shows the lock screen and mounts nothing below. */}
          <WindowLockBoundary>
            <AuthProvider>
              <LicenseProviderWithAuth>
                <FeatureFlaggedProvider>
                  <LoadingOrchestrator>
                    <App />
                  </LoadingOrchestrator>
                </FeatureFlaggedProvider>
              </LicenseProviderWithAuth>
            </AuthProvider>
          </WindowLockBoundary>
        </NetworkProvider>
      </PlatformProvider>
    </ErrorBoundary>
  </React.StrictMode>,
);
