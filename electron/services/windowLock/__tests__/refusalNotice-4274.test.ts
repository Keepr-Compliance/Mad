/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L3b): the gate tells the asking window when it refused a
 * request because the window is locked — and only then.
 *
 * G1  a refused invoke (at entry and at reply) calls onRefused with the event;
 * G2  a refused send calls onRefused;
 * G3  not locked: never called, whatever the handler does (including an
 *     error whose message contains KEEPR_LOCKED);
 * G4  locked, an ALLOWED channel whose handler fails: not called; the
 *     handler's own error reaches the caller;
 * G5  onRefused throwing does not change the refusal;
 * N1  noticeRefusalTo sends `lock:refused`, no payload, to event.sender;
 *     nothing for a missing or destroyed sender; never throws;
 * W1  the production install passes onRefused -> noticeRefusalTo.
 */
import fs from "fs";
import path from "path";
import { gateInvokeListener, gateSendListener, WINDOW_LOCKED_MESSAGE, type GateDeps } from "../ipcLockGate";
import { noticeRefusalTo } from "../refusalNotice";
import { LOCK_REFUSED_CHANNEL } from "../../../types/ipc/window-api-lock";

const REFUSED_INVOKE = "transactions:get-all"; // "refuse" in ipcLockRegistry.json
const ALLOWED_INVOKE = "lock:get-state"; // "allow"
const REFUSED_SEND = "sync:renderer-tick"; // "refuse" (send)

function deps(locked: { value: boolean }, onRefused = jest.fn()): GateDeps & { onRefused: jest.Mock } {
  return { isLocked: () => locked.value, log: () => undefined, onRefused };
}

describe("the gate's onRefused", () => {
  it("G1 a refused invoke at entry calls onRefused with the event; the handler does not run", async () => {
    const locked = { value: true };
    const d = deps(locked);
    const handler = jest.fn(async () => "data");
    const event = { sender: { id: 7 } };
    await expect(gateInvokeListener(REFUSED_INVOKE, handler, d)(event)).rejects.toThrow(WINDOW_LOCKED_MESSAGE);
    expect(handler).not.toHaveBeenCalled();
    expect(d.onRefused).toHaveBeenCalledTimes(1);
    expect(d.onRefused).toHaveBeenCalledWith(event);
  });

  it("G1 a reply refused because the lock was set while the handler ran calls onRefused", async () => {
    const locked = { value: false };
    const d = deps(locked);
    const event = { sender: { id: 7 } };
    const handler = jest.fn(async () => {
      locked.value = true;
      return "data";
    });
    await expect(gateInvokeListener(REFUSED_INVOKE, handler, d)(event)).rejects.toThrow(WINDOW_LOCKED_MESSAGE);
    expect(d.onRefused).toHaveBeenCalledWith(event);
  });

  it("G2 a refused send calls onRefused", () => {
    const d = deps({ value: true });
    const event = { sender: { id: 7 } };
    const listener = jest.fn();
    gateSendListener(REFUSED_SEND, listener, d)(event);
    expect(listener).not.toHaveBeenCalled();
    expect(d.onRefused).toHaveBeenCalledWith(event);
  });

  it("G3 not locked: never called, including for an error whose message contains KEEPR_LOCKED", async () => {
    const d = deps({ value: false });
    const event = { sender: { id: 7 } };
    await expect(gateInvokeListener(REFUSED_INVOKE, async () => "data", d)(event)).resolves.toBe("data");
    await expect(
      gateInvokeListener(REFUSED_INVOKE, async () => {
        throw new Error("KEEPR_LOCKED in an unrelated message");
      }, d)(event),
    ).rejects.toThrow("unrelated");
    gateSendListener(REFUSED_SEND, jest.fn(), d)(event);
    expect(d.onRefused).not.toHaveBeenCalled();
  });

  it("G4 locked, an allowed channel whose handler fails: not called; the handler's error passes", async () => {
    const d = deps({ value: true });
    await expect(
      gateInvokeListener(ALLOWED_INVOKE, async () => {
        throw new Error("boom");
      }, d)({ sender: { id: 7 } }),
    ).rejects.toThrow("boom");
    expect(d.onRefused).not.toHaveBeenCalled();
  });

  it("G5 onRefused throwing does not change the refusal", async () => {
    const d = deps({ value: true }, jest.fn(() => {
      throw new Error("send failed");
    }));
    await expect(gateInvokeListener(REFUSED_INVOKE, async () => "data", d)({})).rejects.toThrow(WINDOW_LOCKED_MESSAGE);
  });
});

describe("noticeRefusalTo", () => {
  it("N1 sends lock:refused with no payload to the asking window, once per refusal", () => {
    const send = jest.fn();
    expect(LOCK_REFUSED_CHANNEL).toBe("lock:refused");
    expect(noticeRefusalTo({ sender: { send, isDestroyed: () => false } })).toBe(true);
    expect(noticeRefusalTo({ sender: { send, isDestroyed: () => false } })).toBe(true);
    expect(send).toHaveBeenCalledTimes(2);
    expect(send).toHaveBeenNthCalledWith(1, "lock:refused");
    expect(send.mock.calls[0]).toHaveLength(1);
  });

  it("N1 nothing for a missing or destroyed sender; never throws", () => {
    const send = jest.fn();
    expect(noticeRefusalTo(undefined)).toBe(false);
    expect(noticeRefusalTo({})).toBe(false);
    expect(noticeRefusalTo({ sender: { id: 1 } })).toBe(false);
    expect(noticeRefusalTo({ sender: { send, isDestroyed: () => true } })).toBe(false);
    expect(send).not.toHaveBeenCalled();
    expect(
      noticeRefusalTo({
        sender: {
          send: () => {
            throw new Error("gone");
          },
        },
      }),
    ).toBe(false);
  });
});

describe("W1 production wiring", () => {
  it("installIpcLockGate.ts passes onRefused -> noticeRefusalTo to the gate", () => {
    const text = fs.readFileSync(path.resolve(__dirname, "../../../bootstrap/installIpcLockGate.ts"), "utf8");
    const install = text.slice(text.indexOf("installIpcLockGate(target, {"), text.indexOf("});", text.indexOf("installIpcLockGate(target, {")));
    expect(install.replace(/\/\/[^\n]*/g, "").replace(/\s+/g, " ")).toContain("onRefused: (event) => { noticeRefusalTo(event); },");
  });
});
