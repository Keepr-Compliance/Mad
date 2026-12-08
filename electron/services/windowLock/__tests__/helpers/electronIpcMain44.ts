/**
 * BACKLOG-4274: a stand-in for Electron's `ipcMain`, TRANSCRIBED from
 * electron/electron `lib/browser/ipc-main-impl.ts` at tag v44.9.3 (the repo's
 * Electron, `node_modules/electron/package.json` 44.9.3), read with
 * `gh api 'repos/electron/electron/contents/lib/browser/ipc-main-impl.ts?ref=v44.9.3'`.
 * The class body below is that file's, unchanged except for types. The two
 * dispatch helpers at the bottom stand in for Electron's renderer → main
 * routing (an invoke calls the stored handler; a send emits the channel).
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

/** A renderer `ipcRenderer.send(channel, ...args)` as main sees it. */
export function send(ipc: IpcMainImpl, channel: string, ...args: unknown[]): void {
  ipc.emit(channel, { sender: { id: 1 } }, ...args);
}
