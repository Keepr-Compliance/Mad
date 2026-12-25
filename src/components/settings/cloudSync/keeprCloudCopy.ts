/**
 * Every user-visible string of Settings › Keepr Cloud (BACKLOG-4243, plan §9).
 * One file so the wording can change without touching the component.
 *
 * NOTICE_TEXTS: the notice for each version this build can show. Main holds the
 * same version list (electron/services/cloudSync/notice.ts); a parity test
 * keeps them equal.
 */
export const NOTICE_TEXTS: Readonly<Record<number, string>> = Object.freeze({
  1:
    // The notice text is the owner's wording of 2026-12-13 (BACKLOG-4274 finding F9). v1 kept as the number (no one accepted v1 in production).
    "Keepr Cloud keeps a copy of your data online (contacts, transaction details and communication). " +
    "AI apps you connect, like Claude or ChatGPT, can read this copy and change your todos. What they read is sent to that app's company. " +
    "Turning Keepr Cloud off deletes the online copy and disconnects every AI app.",
});

export const KEEPR_CLOUD_COPY = {
  title: "Keepr Cloud",
  // BACKLOG-4263: the section is listed (session answer) but its own view has not arrived yet.
  loading: "Loading…",
  switchLabel: "Keepr Cloud",
  offDescription:
    "Save a copy of your deals online so AI apps you connect, like Claude or ChatGPT, can answer questions about them.",
  turnOn: "Turn on",
  cancel: "Cancel",
  // A new or reset computer when Keepr Cloud is already on (pending founder answer; default: ask).
  thisComputer: "Keepr Cloud is on for your account. Save this computer's deals too?",
  // BACKLOG-4263 PR-6 (PR-4a review): after a re-link, the online values win.
  thisComputerTodos: "If a todo was changed both here and online, the online version is kept.",
  saveThisComputer: "Save this computer's deals",
  notNow: "Not now",
  statusSaved: (ago: string) => `Saved online · last saved ${ago}`,
  statusSaving: (n: number) => (n === 1 ? "Saving 1 deal" : `Saving ${n} deals`),
  statusOn: "Saved online",
  statusNotSaved: (n: number) => (n === 1 ? "1 deal could not be saved online." : `${n} deals could not be saved online.`),
  pausedSignedOut: "Paused — sign in to continue saving",
  pausedOffline: "Paused — no internet connection",
  pausedNotActive: "Paused — your Keepr Cloud add-on is not active",
  pausedOtherProject: "Paused — this profile saves to a different Keepr Cloud",
  pausedOther: "Paused — Keepr will try again soon",
  errorLine: "Some changes could not be saved.",
  tryAgain: "Try again",
  updateNeeded: "Update Keepr to keep saving",
  turnOff: "Turn off and delete online copy",
  turnOffConfirmTitle: "Turn off Keepr Cloud?",
  turnOffConfirm:
    "Your online copy is deleted from Keepr Cloud for all your computers, and connected AI apps are disconnected. Your deals on this computer are not changed.",
  // BACKLOG-4263 PR-6 (plan §7, F6)
  turnOffLost: "Changes made by AI apps or on other devices that are not on this computer yet are lost.",
  turnOffArchive: "Deals you deleted in the last 30 days can no longer be restored.",
  turnOffTodos: "Todos removed in the last 30 days can no longer be restored.",
  turnOffConfirmButton: "Turn off and delete",
  turnOffDone: "Keepr Cloud is off. Your online copy was deleted and AI apps were disconnected.",
  turnOffOffline: "Turning off. Your online copy will be deleted when Keepr can reach the internet.",
  onlineNotHere: (n: number) => `Saved online but not on this computer: ${n === 1 ? "1 deal" : `${n} deals`}.`,
  otherInstalls: (n: number, when: string) =>
    `Deals saved from another computer or an earlier install: ${n}, last saved ${when}.`,
  deleteThem: "Delete them",
  deleteOnlineConfirmTitle: "Delete these online deals?",
  deleteOnlineConfirm: "They are deleted from Keepr Cloud. Your deals on this computer are not changed.",
  deleteInstallsConfirm:
    "The online copies saved from your other computers or an earlier install are deleted. Your deals on this computer are not changed.",
  deleteButton: "Delete",
  forget: "Forget saving on this computer for the other Keepr Cloud",
  forgetConfirm: "This computer stops tracking what it saved to the other Keepr Cloud. Nothing online is deleted.",
  forgetButton: "Forget",
  aiAppsTitle: "AI apps",
  // ---- BACKLOG-4285: the AI apps block (Settings › Keepr Cloud). Never the word for the protocol in user text.
  aiAppsEyebrow: "Apps",
  appNames: { claude: "Claude", chatgpt: "ChatGPT", gemini: "Gemini" },
  connectApp: (n: string) => "Connect " + n,
  comingSoon: "Coming soon",
  checking: "Checking…",
  addressLabel: "Keepr address",
  copy: "Copy",
  copied: "Copied",
  openApp: (n: string) => "Open " + n,
  stepClaude: "In Claude, choose Add custom connector and paste the address.",
  // PROVISIONAL (plan risk 2): untraced until the owner's own connect.
  stepChatGpt: "In ChatGPT, open Settings, then Apps, and add a connector with the address.",
  waiting: (n: string) => "Waiting for " + n + "…",
  connected: "Connected",
  menuAria: (n: string) => n + " connection options",
  disconnect: "Disconnect",
  disconnectAria: (n: string) => "Disconnect " + n,
  disconnectConfirmTitle: (n: string) => "Disconnect " + n + "?",
  disconnectConfirm: (n: string) => n + " will no longer be able to read your deals. You can connect it again any time.",
  disconnectButton: "Disconnect",
  aiOff: "AI apps are not available yet.",
  // BACKLOG-4297 (CONN-D1): approved by the owner on 2026-12-25 (pm_comments 3eea3b15 on BACKLOG-4295).
  aiBrokerageOff: "Your brokerage has turned off AI app connections.",
  aiNeedsCloud: "Turn on Keepr Cloud to connect an AI app.",
  aiCloudNotReady: "Keepr Cloud needs attention above before you can connect an AI app.",
  aiUnreachable: "Could not check your AI apps. Try again later.",
  disconnectFailed: "Could not disconnect. Try again.",
  disconnectSupportSession: "Disconnect is not available during a support session.",
  manageOnWebsite: "Manage on the Keepr website",
  actionFailed: "That did not work. Try again.",

  // ---- BACKLOG-4263 PR-6
  installRemoved:
    "This computer's online copy was removed from another computer. Nothing from this computer is saved online until you save it again.",
  reclaim: "Save this computer's deals again",
  reclaimDone: "Saving this computer's deals again. If Keepr closes first, it finishes the next time Keepr opens.",
  parkedLocked: (n: number) =>
    n === 1
      ? "1 todo change from other devices or AI apps is waiting because its deal is locked. It applies if the deal is unlocked."
      : `${n} todo changes from other devices or AI apps are waiting because their deals are locked. They apply if the deals are unlocked.`,
  parkedOther: (n: number) =>
    `${n === 1 ? "1 todo change" : `${n} todo changes`} from other devices or AI apps could not be applied on this computer. Keepr tries again on its own.`,
  onlineOnly: (n: number) =>
    `Online only: ${n === 1 ? "1 deal" : `${n} deals`} you restored. AI apps can read them; they are not on this computer.`,
  removedTitle: "Removed in the last 30 days",
  removedRow: (address: string, when: string) => `${address} · deleted ${when}`,
  removedOnlineRow: (address: string, when: string) => `${address} · removed online ${when}`,
  noAddress: "Deal without an address",
  restore: "Restore",
  deleteForGood: "Delete for good",
  deleting: "Deleting…",
  deletingOffline: "Will finish deleting when Keepr is online.",
  rejectedRow: (address: string) => `${address} is marked Rejected on this computer. Choose Restore to Active on the deal to save it online again.`,
  removedFootnote:
    "Deleted deals are kept for 30 days, counted by this computer's clock. A backup made before a deal was deleted for good can still bring it back.",
  removedOnlineUnavailable: "Deals removed online show here when Keepr is online.",
  deleteForGoodTitle: "Delete this deal for good?",
  deleteForGoodConfirm:
    "It is erased now from Keepr Cloud and from this computer, with its todos and their history. This cannot be undone. A copy saved online before this computer was set up again is not erased.",
  restored: "Restored.",
  restoredSkipped: (n: number) =>
    `Restored. ${n === 1 ? "1 link" : `${n} links`} to emails or texts that no longer exist could not come back.`,
  restoredOtherDeal: "Restored. There is another deal at this address.",
  restoreRefused: {
    not_found: "Already restored.",
    not_owner: "This deal can't be restored from this account.",
    purge_owed: "This deal is being deleted for good.",
    deal_exists: "This deal is already back on this computer.",
    cloud_off: "Turn on Keepr Cloud to restore deals.",
    restore_failed: "This deal could not be restored on this computer. Try again.",
    signed_out: "Sign in to restore this deal.",
    archive_not_understood: "Update Keepr to restore this deal.",
    offline: "Restoring this deal needs an internet connection.",
    not_restorable: "This deal can no longer be restored.",
  } as Readonly<Record<string, string>>,
  deletedForGood: "Deleted for good.",
  // Delete for good, not_found: the deal was restored or already deleted (SR review 2, required 6)
  deleteNotListed: "This deal is no longer in this list.",
  restoredElsewhere: "This deal was restored elsewhere; it was not deleted.",

  // ---- BACKLOG-4263 P2: one computer per account. PLACEHOLDER wording for the founder (plan §5, P8); each says
  // what the app does today, truthfully.
  otherComputer: "Keepr Cloud is saving from another computer. Deals on this computer are not saved online.",
  // Plan §12.3 (lost computer) and P2 acceptance condition 4 (a reset or moved profile reads as a second computer).
  otherComputerHelp:
    "If that computer is lost, or this one was reset or moved, use this computer instead. To turn Keepr Cloud off, use this computer first.",
  // BACKLOG-4274: the line above the button on a second computer; the wording is approved.
  otherComputerTurnOn: 'To turn Keepr Cloud on here, click "Use this computer instead".',
  useThisComputer: "Use this computer instead",
  moveConfirmTitle: "Use this computer for Keepr Cloud?",
  // Coordinator condition C: says the move removes the other computer's emails, texts and files online and that its
  // deals stay online and stop updating.
  moveConfirm:
    "Keepr Cloud will save this computer's deals instead, and your other computer stops saving. " +
    "The emails, texts and files saved from your other computer are removed from Keepr Cloud: AI apps stop reading them at once, and an hourly cleanup erases them. " +
    "Deals saved from your other computer stay online and stop updating.",
  moveConfirmButton: "Use this computer",
  moveBusy: "Keepr Cloud moved a moment ago. Try again in a minute.",
  turnOffDropped: "Keepr Cloud moved to another computer before this computer could turn it off. Nothing was deleted online.",

  // ---- BACKLOG-4274: the "Sync now" button and the "last synced" label.
  syncNow: "Sync now",
  syncing: "Syncing…",
  synced: (ago: string) => `Synced ${ago}`,
  notSyncedYet: "Not synced yet",
  syncFailed: "Sync did not finish. Keepr will try again soon.",
  cannotSync: {
    off: "Turn on Keepr Cloud to sync.",
    needs_confirmation: 'Click "Save this computer\'s deals" first.',
    signed_out: "Sign in to sync.",
    offline: "No internet connection.",
    other_computer: "Keepr Cloud is saving from another computer.",
    install_removed: 'Click "Save this computer\'s deals again" first.',
    other_project: "This profile saves to a different Keepr Cloud.",
    turning_off: "Keepr Cloud is turning off.",
    update_needed: "Update Keepr to sync.",
    paused: "Keepr Cloud is paused.",
  },
} as const;
