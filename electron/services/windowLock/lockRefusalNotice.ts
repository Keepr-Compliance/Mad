/**
 * BACKLOG-4274 (F2): tell the person that a save was refused because the window locked while the save box was open.
 *
 * Called by a save handler ONLY on its lock-count branch (the save box returned a path, and the window was locked while
 * it was open). Never on a Cancel, and never for Restore (an open box: "Not saved" would be false there).
 *
 * Shown from the main process as a system message box parented to the window, so it appears over the lock screen: the
 * window reloads on lock and on unlock, so no renderer screen can show it.
 *
 * The box carries the approved sentence only: no title, no detail, no buttons (the system's own "OK"), so a locked
 * window reveals no file name, path, deal or account.
 *
 * Fire-and-forget: the handler does not wait for the box. Its answer to the renderer stays what it was, the refusal is
 * already final (the handler returns before any write, and nothing runs when the box is dismissed), and an unanswered
 * box cannot hold the handler or the lock open. Never throws.
 */
import { dialog, BrowserWindow } from "electron";
import { LOCK_REFUSED_SAVE_TEXT } from "./lockRefusalText";

export function showSaveRefusedByLock(win: BrowserWindow | null | undefined): void {
  try {
    const options = { message: LOCK_REFUSED_SAVE_TEXT };
    const parent = win && !win.isDestroyed() ? win : null;
    const shown = parent ? dialog.showMessageBox(parent, options) : dialog.showMessageBox(options);
    void Promise.resolve(shown).catch(() => undefined);
  } catch {
    // A notice that cannot be shown changes nothing: the save is refused either way.
  }
}
