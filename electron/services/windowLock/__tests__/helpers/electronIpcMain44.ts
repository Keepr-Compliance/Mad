/**
 * BACKLOG-4274: a stand-in for Electron's `ipcMain`, TRANSCRIBED from
 * electron/electron `lib/browser/ipc-main-impl.ts` at tag v44.9.3 (the repo's
 * Electron, `node_modules/electron/package.json` 44.9.3), read with
 * `gh api 'repos/electron/electron/contents/lib/browser/ipc-main-impl.ts?ref=v44.9.3'`.
 * The class body below is that file's, unchanged except for types.
 *
 * The dispatch helpers at the bottom follow `lib/browser/ipc-dispatch.ts` at the
 * same tag: an invoke finds the first target whose `_invokeHandlers` has the
 * channel and calls `handler(event, ...args)`; an error crosses to the renderer
 * as `error.toString()`, and `lib/renderer/api/ipc-renderer.ts` rethrows it as
 * `Error invoking remote method '<channel>': <that string>`. A send emits the
 * channel on `ipcMain` (and on the webContents / frame `ipc` emitters, which
 * this repo does not use — `ipcLockWiring-4274` keeps that at zero).
 */
import { EventEmitter } from "events";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Handler = (e: any, ...args: any[]) => unknown;

export class IpcMainImpl extends EventEmitter {
  // Electron: `private _invokeHandlers: Map<string, (e, ...args) => void> = new Map();`
  _invokeHandlers: Map<string, Handler> = new Map();

  constructor() {
    super();
    // Do not throw exception when channel name is "error".
    this.on("error", () => {});
  }

  handle = (method: string, fn: Handler): void => {
    if (this._invokeHandlers.has(method)) {
      throw new Error(`Attempted to register a second handler for '${method}'`);
    }
    if (typeof fn !== "function") {
      throw new TypeError(`Expected handler to be a function, but found type '${typeof fn}'`);
    }
    this._invokeHandlers.set(method, fn);
  };

  handleOnce = (method: string, fn: Handler): void => {
    this.handle(method, (e, ...args) => {
      this.removeHandler(method);
      return fn(e, ...args);
    });
  };

  removeHandler(method: string): void {
    this._invokeHandlers.delete(method);
  }
}

/** A renderer `ipcRenderer.invoke(channel, ...args)` as main sees it. */
export async function invoke(ipc: IpcMainImpl, channel: string, ...args: unknown[]): Promise<unknown> {
  const handler = ipc._invokeHandlers.get(channel);
  if (!handler) throw new Error(`No handler registered for '${channel}'`);
  return await handler({ sender: { id: 1 } }, ...args);
}

/** The message a renderer's rejected `ipcRenderer.invoke` carries, per ipc-dispatch.ts + ipc-renderer.ts. */
export async function rendererInvokeErrorMessage(ipc: IpcMainImpl, channel: string, ...args: unknown[]): Promise<string | null> {
  try {
    await invoke(ipc, channel, ...args);
    return null;
  } catch (error) {
    return `Error invoking remote method '${channel}': ${String(error)}`;
  }
}

/** A renderer `ipcRenderer.send(channel, ...args)` as main sees it. */
export function send(ipc: IpcMainImpl, channel: string, ...args: unknown[]): void {
  ipc.emit(channel, { sender: { id: 1 } }, ...args);
}
