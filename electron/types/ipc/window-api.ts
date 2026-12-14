/**
 * WindowApi interface composition
 * Assembles the full WindowApi from domain sub-interfaces
 */

import type { IpcInvoke } from "./channels";
import type { ExportProgress, UpdateInfo, UpdateProgress, ConversationSummary } from "./common";
import type { WindowApiAuth } from "./window-api-auth";
import type { WindowApiSystem } from "./window-api-system";
import type { WindowApiContacts } from "./window-api-contacts";
import type { WindowApiTransactions } from "./window-api-transactions";
import type { WindowApiMessages, WindowApiOutlook } from "./window-api-messages";
import type { WindowApiDevice, WindowApiBackup, WindowApiDrivers, WindowApiSync } from "./window-api-platform";
import type {
  WindowApiPreferences,
  WindowApiLlm,
  WindowApiFeedback,
  WindowApiUser,
  WindowApiAddress,
  WindowApiShell,
  WindowApiNotification,
  WindowApiUpdate,
  WindowApiErrorLogging,
  WindowApiApp,
  WindowApiAppCleanup,
} from "./window-api-services";
import type { WindowApiChecklists } from "./window-api-checklists";
import type { WindowApiLearn } from "./window-api-learn";
import type { WindowApiCloudSync } from "./window-api-cloud-sync";
import type { WindowApiCloudTodos } from "./window-api-cloud-todos";
import type { WindowApiRcsImport } from "./window-api-rcs-import";
import type { WindowApiAtRest } from "./window-api-at-rest";
import type { WindowApiLock } from "./window-api-lock";
import type { WindowApiEntitlement } from "./window-api-entitlement";
import type { WindowApiPayment } from "./window-api-payment";
import type { WindowApiBilling } from "./window-api-billing";
import type {
  WindowApiLicense,
  WindowApiDatabaseBackup,
  WindowApiPrivacy,
  WindowApiFailureLog,
  WindowApiFeatureGate,
  WindowApiSupport,
} from "./window-api-license";
import type { WindowApiEvents } from "./window-api-events";

/**
 * Window API exposed to renderer process via contextBridge
 */
export interface WindowApi extends WindowApiEvents {
  // IPC invoke
  invoke: IpcInvoke;

  // Event listeners
  on: (channel: string, callback: (...args: unknown[]) => void) => void;
  off: (channel: string, callback: (...args: unknown[]) => void) => void;
  once: (channel: string, callback: (...args: unknown[]) => void) => void;

  // Platform info
  platform: NodeJS.Platform;
  versions: {
    node: string;
    chrome: string;
    electron: string;
  };

  // Domain sub-objects
  auth: WindowApiAuth;
  system: WindowApiSystem;
  preferences: WindowApiPreferences;
  llm: WindowApiLlm;
  feedback: WindowApiFeedback;
  user: WindowApiUser;
  contacts: WindowApiContacts;
  transactions: WindowApiTransactions;
  address: WindowApiAddress;
  shell: WindowApiShell;
  notification: WindowApiNotification;
  messages: WindowApiMessages;
  outlook: WindowApiOutlook;
  update: WindowApiUpdate;
  device?: WindowApiDevice;
  backup?: WindowApiBackup;
  drivers?: WindowApiDrivers;
  sync?: WindowApiSync;
  errorLogging: WindowApiErrorLogging;
  app: WindowApiApp;
  appCleanup: WindowApiAppCleanup;
  license: WindowApiLicense;
  databaseBackup: WindowApiDatabaseBackup;
  privacy: WindowApiPrivacy;
  failureLog: WindowApiFailureLog;
  featureGate: WindowApiFeatureGate;
  checklists: WindowApiChecklists;
  /** Learn mode, "Help Keepr learn" (BACKLOG-4120). */
  learn: WindowApiLearn;
  /** Keepr Cloud (BACKLOG-4243). */
  cloudSync: WindowApiCloudSync;
  /** Keepr Cloud todo screens (BACKLOG-4263 PR-6). */
  cloudTodos: WindowApiCloudTodos;
  rcsImport: WindowApiRcsImport;
  entitlement: WindowApiEntitlement;
  payment: WindowApiPayment;
  billing: WindowApiBilling;
  support: WindowApiSupport;
  atRest?: WindowApiAtRest;
  /** Window lock (BACKLOG-4274 L3). Optional: an older preload has no bridge. */
  lock?: WindowApiLock;
}

// Note: The global Window augmentation (declare global) lives in src/window.d.ts
// which imports WindowApi and wires it into Window.api for the renderer process.
