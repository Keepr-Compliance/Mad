/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L1): the window-lock state starts "not locked".
 * Every test loads the modules fresh and reads before anything sets the state.
 */
import { invoke } from "./helpers/electronIpcMain44";
import type { IpcMainImpl } from "./helpers/electronIpcMain44";

jest.mock("electron", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { IpcMainImpl: Impl } = require("./helpers/electronIpcMain44");
  return { ipcMain: new Impl(), shell: { openExternal: jest.fn() } };
});

describe("the lock state before anything sets it", () => {
  it("reads as not locked", () => {
    jest.isolateModules(() => {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const state = require("../lockState") as typeof import("../lockState");
      expect(state.isWindowLocked()).toBe(false);
      expect(state.windowLockState()).toEqual({ locked: false });
    });
  });

  it("a channel that is refused while locked is answered by the real bootstrap gate before any set", async () => {
    let ipcMainFresh: IpcMainImpl | undefined;
    jest.isolateModules(() => {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      require("../../../bootstrap/installIpcLockGate");
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      ipcMainFresh = (require("electron") as { ipcMain: IpcMainImpl }).ipcMain;
    });
    const handler = jest.fn(async () => "data");
    ipcMainFresh!.handle("contacts:get-all", handler);
    await expect(invoke(ipcMainFresh!, "contacts:get-all")).resolves.toBe("data");
    expect(handler).toHaveBeenCalledTimes(1);
  });
});
