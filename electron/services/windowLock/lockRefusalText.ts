/**
 * BACKLOG-4274 (F2): the owner-approved sentence shown when the window locked while a save box was open and the save
 * was refused. The wording is approved; pinned by `approvedDesktopWording-4274.test.ts`. A change here is a wording
 * change. No imports, so the pin test can load it without Electron.
 */
export const LOCK_REFUSED_SAVE_TEXT = "Not saved. Keepr locked while the save box was open." as const;
