/**
 * @jest-environment node
 *
 * BACKLOG-4274 (L1): the IPC gate's behaviour on an `ipcMain` transcribed from
 * Electron 44 (helpers/electronIpcMain44.ts).
 */
import { EventEmitter } from "events";
import { performance } from "perf_hooks";
import {
  installIpcLockGate,
  ipcLockRefusalCounts,
  isWindowLockRefusalEvent,
  resetIpcLockRefusalLog,
  verifyIpcLockGateCoverage,
  WINDOW_LOCKED_CODE,
  type GateTarget,
} from "../ipcLockGate";
import {
  ipcActivitySnapshot,
  resetIpcActivityForTests,
  wrapHandleForReplySize,
} from "../../ipcReplySize";
import { IpcMainImpl, invoke, rendererInvokeErrorMessage, send } from "./helpers/electronIpcMain44";

// A refused and an allowed channel of each kind, read from the registry (ipcLockPolicy.ts).
const REFUSED_INVOKE = "contacts:get-all";
const ALLOWED_INVOKE = "auth:open-in-browser";
const REFUSED_SEND = "session:user-activity";
const ALLOWED_SEND = "log:renderer";

function setup(): { ipc: IpcMainImpl; target: GateTarget; lock: (v: boolean) => void; lines: string[] } {
  const ipc = new IpcMainImpl();
  const target = ipc as unknown as GateTarget;
  let locked = false;
  const lines: string[] = [];
  installIpcLockGate(target, { isLocked: () => locked, log: (l) => lines.push(l) });
  return { ipc, target, lock: (v) => (locked = v), lines };
}

beforeEach(() => {
  resetIpcLockRefusalLog();
  resetIpcActivityForTests();
});

describe("unlocked: nothing changes", () => {
  it("invoke and send reach their listeners with the same arguments and reply", async () => {
    const { ipc } = setup();
    const handler = jest.fn(async (_e: unknown, a: number, b: string) => ({ a, b }));
    ipc.handle(REFUSED_INVOKE, handler);
    await expect(invoke(ipc, REFUSED_INVOKE, 1, "x")).resolves.toEqual({ a: 1, b: "x" });
    expect(handler).toHaveBeenCalledWith(expect.anything(), 1, "x");

    const listener = jest.fn();
    ipc.on(REFUSED_SEND, listener);
    send(ipc, REFUSED_SEND, 7);
    expect(listener).toHaveBeenCalledWith(expect.anything(), 7);
  });

  it("a handler's own error reaches the caller unchanged", async () => {
    const { ipc } = setup();
    ipc.handle(REFUSED_INVOKE, async () => {
      throw new Error("handler failed");
    });
    await expect(invoke(ipc, REFUSED_INVOKE)).rejects.toThrow("handler failed");
  });
});

describe("locked: refused channels never run", () => {
  it("a refused invoke rejects with the lock refusal and its handler body does not run", async () => {
    const { ipc, lock } = setup();
    const handler = jest.fn(async () => "data");
    ipc.handle(REFUSED_INVOKE, handler);
    lock(true);
    await expect(invoke(ipc, REFUSED_INVOKE)).rejects.toThrow(WINDOW_LOCKED_CODE);
    expect(handler).not.toHaveBeenCalled();
  });

  it("an allowed invoke still runs", async () => {
    const { ipc, lock } = setup();
    ipc.handle(ALLOWED_INVOKE, async () => "ok");
    lock(true);
    await expect(invoke(ipc, ALLOWED_INVOKE)).resolves.toBe("ok");
  });

  it("a refused send is dropped; an allowed send is delivered", () => {
    const { ipc, lock } = setup();
    const refused = jest.fn();
    const allowed = jest.fn();
    ipc.on(REFUSED_SEND, refused);
    ipc.on(ALLOWED_SEND, allowed);
    lock(true);
    send(ipc, REFUSED_SEND);
    send(ipc, ALLOWED_SEND);
    expect(refused).not.toHaveBeenCalled();
    expect(allowed).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["an unknown channel", "brand-new:channel"],
    ["a prefix of an allowed channel", "auth:"],
    ["an allowed channel with a suffix", "auth:open-in-browserX"],
    ["an allowed channel in upper case", ALLOWED_INVOKE.toUpperCase()],
    ["an allowed channel in mixed case", ALLOWED_INVOKE.charAt(0).toUpperCase() + ALLOWED_INVOKE.slice(1)],
    ["an allowed channel with a trailing space", `${ALLOWED_INVOKE} `],
    ["an allowed channel with a leading space", ` ${ALLOWED_INVOKE}`],
    ["an object-prototype name", "constructor"],
    ["another object-prototype name", "toString"],
    ["a push channel allowed only as a push", "update-error"],
    ["a send channel allowed only as a send", ALLOWED_SEND],
  ])("%s is refused as an invoke while locked", async (_label, channel) => {
    const { ipc, lock } = setup();
    const handler = jest.fn(async () => "data");
    ipc.handle(channel, handler);
    lock(true);
    await expect(invoke(ipc, channel)).rejects.toThrow(WINDOW_LOCKED_CODE);
    expect(handler).not.toHaveBeenCalled();
  });

  it("an invoke-allowed channel registered as a send is refused (kinds do not share allowances)", () => {
    const { ipc, lock } = setup();
    const listener = jest.fn();
    ipc.on(ALLOWED_INVOKE, listener);
    lock(true);
    send(ipc, ALLOWED_INVOKE);
    expect(listener).not.toHaveBeenCalled();
  });
});

describe("C-DOOR-5 (MF-2): a reply ready after the lock is refused", () => {
  it("a handler that started before the lock and resolves after it delivers the refusal, not its data", async () => {
    const { ipc, lock } = setup();
    let release: (v: string) => void = () => undefined;
    ipc.handle(REFUSED_INVOKE, () => new Promise<string>((r) => (release = r)));
    const pending = invoke(ipc, REFUSED_INVOKE);
    lock(true);
    release("person data");
    await expect(pending).rejects.toThrow(WINDOW_LOCKED_CODE);
  });

  it("a handler that throws after the lock delivers the refusal, not its error text", async () => {
    const { ipc, lock } = setup();
    let fail: (e: Error) => void = () => undefined;
    ipc.handle(REFUSED_INVOKE, () => new Promise((_r, rej) => (fail = rej)));
    const pending = invoke(ipc, REFUSED_INVOKE);
    lock(true);
    fail(new Error("contains a name"));
    await expect(pending).rejects.toThrow(WINDOW_LOCKED_CODE);
  });

  it("an allowed channel's late reply is still delivered", async () => {
    const { ipc, lock } = setup();
    let release: (v: string) => void = () => undefined;
    ipc.handle(ALLOWED_INVOKE, () => new Promise<string>((r) => (release = r)));
    const pending = invoke(ipc, ALLOWED_INVOKE);
    lock(true);
    release("ok");
    await expect(pending).resolves.toBe("ok");
  });
});

describe("registration paths", () => {
  it("removeHandler followed by a fresh handle is still gated", async () => {
    const { ipc, lock } = setup();
    ipc.handle(REFUSED_INVOKE, async () => 1);
    ipc.removeHandler(REFUSED_INVOKE);
    const again = jest.fn(async () => 2);
    ipc.handle(REFUSED_INVOKE, again);
    lock(true);
    await expect(invoke(ipc, REFUSED_INVOKE)).rejects.toThrow(WINDOW_LOCKED_CODE);
    expect(again).not.toHaveBeenCalled();
  });

  it("handleOnce is gated, and a refused call does not use it up", async () => {
    const { ipc, lock } = setup();
    const handler = jest.fn(async () => "once");
    ipc.handleOnce(REFUSED_INVOKE, handler);
    lock(true);
    await expect(invoke(ipc, REFUSED_INVOKE)).rejects.toThrow(WINDOW_LOCKED_CODE);
    lock(false);
    await expect(invoke(ipc, REFUSED_INVOKE)).resolves.toBe("once");
    await expect(invoke(ipc, REFUSED_INVOKE)).rejects.toThrow("No handler registered");
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("once is gated, and a refused message does not use it up", () => {
    const { ipc, lock } = setup();
    const listener = jest.fn();
    ipc.once(REFUSED_SEND, listener);
    lock(true);
    send(ipc, REFUSED_SEND);
    lock(false);
    send(ipc, REFUSED_SEND);
    send(ipc, REFUSED_SEND);
    expect(listener).toHaveBeenCalledTimes(1);
  });

  it("removeListener / removeAllListeners with the ORIGINAL listener still remove it", () => {
    const { ipc } = setup();
    const a = jest.fn();
    const b = jest.fn();
    ipc.on(REFUSED_SEND, a);
    ipc.once(REFUSED_SEND, b);
    ipc.removeListener(REFUSED_SEND, a);
    ipc.removeListener(REFUSED_SEND, b);
    send(ipc, REFUSED_SEND);
    expect(a).not.toHaveBeenCalled();
    expect(b).not.toHaveBeenCalled();
    ipc.on(REFUSED_SEND, a);
    ipc.removeAllListeners(REFUSED_SEND);
    send(ipc, REFUSED_SEND);
    expect(a).not.toHaveBeenCalled();
  });

  it("installing twice wraps once", async () => {
    const ipc = new IpcMainImpl();
    const target = ipc as unknown as GateTarget;
    let locked = false;
    const deps = { isLocked: () => locked, log: () => undefined };
    installIpcLockGate(target, deps);
    installIpcLockGate(target, deps);
    const handler = jest.fn(async () => "x");
    ipc.handle(REFUSED_INVOKE, handler);
    locked = true;
    await expect(invoke(ipc, REFUSED_INVOKE)).rejects.toThrow(WINDOW_LOCKED_CODE);
    expect(handler).not.toHaveBeenCalled();
  });
});

describe("MF-3: listeners registered BEFORE the gate (the sweep) and the run-time coverage check", () => {
  it("listeners and handlers that exist at install are re-registered through the gate", async () => {
    const ipc = new IpcMainImpl();
    const early = jest.fn();
    const earlyHandler = jest.fn(async () => "early");
    ipc.on("sentry-ipc.envelope", early);
    ipc.on("__ELECTRON_LOG__", early);
    ipc.handle("__ELECTRON_LOG__", earlyHandler);
    let locked = false;
    const lines: string[] = [];
    const result = installIpcLockGate(ipc as unknown as GateTarget, { isLocked: () => locked, log: (l) => lines.push(l) });
    expect(result.invokeHandlersReadable).toBe(true);
    expect(result.swept).toEqual(
      expect.arrayContaining(["on:error", "on:sentry-ipc.envelope", "on:__ELECTRON_LOG__", "invoke:__ELECTRON_LOG__"]),
    );
    expect(verifyIpcLockGateCoverage(ipc as unknown as GateTarget)).toEqual({ ungated: [], invokeHandlersReadable: true });

    locked = true;
    send(ipc, "__ELECTRON_LOG__");
    send(ipc, "sentry-ipc.envelope"); // allowed: a sink
    await expect(invoke(ipc, "__ELECTRON_LOG__")).rejects.toThrow(WINDOW_LOCKED_CODE);
    expect(earlyHandler).not.toHaveBeenCalled();
    expect(early).toHaveBeenCalledTimes(1);
    // An emit of "error" with no listener would throw; the swept no-op is still registered.
    expect(() => ipc.emit("error", new Error("x"))).not.toThrow();
  });

  it("a listener or handler that bypasses the gate is reported by channel", () => {
    const { ipc, target } = setup();
    ipc.on(REFUSED_SEND, () => undefined);
    ipc.handle(REFUSED_INVOKE, async () => 1);
    expect(verifyIpcLockGateCoverage(target).ungated).toEqual([]);
    EventEmitter.prototype.on.call(ipc, "bypass:send", () => undefined);
    ipc._invokeHandlers.set("bypass:invoke", async () => 1);
    expect(verifyIpcLockGateCoverage(target)).toEqual({
      ungated: ["on:bypass:send", "invoke:bypass:invoke"],
      invokeHandlersReadable: true,
    });
  });

  it("an unreadable invoke table is reported as UNKNOWN, never as clean", () => {
    const { ipc, target } = setup();
    (ipc as unknown as { _invokeHandlers: unknown })._invokeHandlers = undefined;
    expect(verifyIpcLockGateCoverage(target)).toEqual({ ungated: [], invokeHandlersReadable: false });
  });
});

describe("refusal logging", () => {
  it("logs the channel name once per channel and never the arguments", async () => {
    const { ipc, lock, lines } = setup();
    ipc.handle(REFUSED_INVOKE, async () => "x");
    ipc.on(REFUSED_SEND, () => undefined);
    lock(true);
    for (let i = 0; i < 3; i += 1) {
      await expect(invoke(ipc, REFUSED_INVOKE, "SECRET-ARG")).rejects.toThrow();
      send(ipc, REFUSED_SEND, "SECRET-ARG");
    }
    const refusals = lines.filter((l) => l.includes("refused while locked"));
    expect(refusals).toHaveLength(2);
    expect(lines.join("\n")).not.toContain("SECRET-ARG");
    expect(ipcLockRefusalCounts().get(REFUSED_INVOKE)).toBe(2);
  });
});

describe("composition with the reply-size patch (BACKLOG-3785): the gate is the outer wrapper", () => {
  it("gate installed first: a refused call never reaches the reply-size telemetry; an allowed call does", async () => {
    const ipc = new IpcMainImpl();
    let locked = false;
    installIpcLockGate(ipc as unknown as GateTarget, { isLocked: () => locked, log: () => undefined });
    wrapHandleForReplySize(ipc as unknown as Parameters<typeof wrapHandleForReplySize>[0], {
      phase: () => null,
      now: () => 0,
      log: () => undefined,
    });
    ipc.handle(REFUSED_INVOKE, async () => "x");
    ipc.handle(ALLOWED_INVOKE, async () => "y");
    expect(verifyIpcLockGateCoverage(ipc as unknown as GateTarget).ungated).toEqual([]);
    locked = true;
    await expect(invoke(ipc, REFUSED_INVOKE)).rejects.toThrow(WINDOW_LOCKED_CODE);
    expect(ipcActivitySnapshot(10).lastChannel).toBeNull();
    await invoke(ipc, ALLOWED_INVOKE);
    expect(ipcActivitySnapshot(10).lastChannel).toBe(ALLOWED_INVOKE);
  });

  it("the other order is detectable: the coverage check reports the reply-size wrapper as ungated", () => {
    const ipc = new IpcMainImpl();
    wrapHandleForReplySize(ipc as unknown as Parameters<typeof wrapHandleForReplySize>[0], {
      phase: () => null,
      now: () => 0,
      log: () => undefined,
    });
    installIpcLockGate(ipc as unknown as GateTarget, { isLocked: () => false, log: () => undefined });
    ipc.handle(REFUSED_INVOKE, async () => "x");
    expect(verifyIpcLockGateCoverage(ipc as unknown as GateTarget).ungated).toEqual([`invoke:${REFUSED_INVOKE}`]);
  });
});

describe("MF-16: lock refusals are recognised as such for error reporting", () => {
  it.each([
    [{ exception: { values: [{ type: "WindowLockedError", value: "KEEPR_LOCKED: the Keepr window is locked" }] } }, true],
    [
      {
        exception: {
          values: [{ type: "Error", value: "Error invoking remote method 'contacts:get-all': WindowLockedError: KEEPR_LOCKED: the Keepr window is locked" }],
        },
      },
      true,
    ],
    [{ message: "KEEPR_LOCKED: the Keepr window is locked" }, true],
    [{ exception: { values: [{ type: "Error", value: "database is locked" }] } }, false],
    [{ message: "something else" }, false],
    [null, false],
  ])("%j → %s", (event, expected) => {
    expect(isWindowLockRefusalEvent(event)).toBe(expected);
  });

  it("the message a renderer receives for a refusal (built as Electron 44 builds it) is recognised", async () => {
    const { ipc, lock } = setup();
    ipc.handle(REFUSED_INVOKE, async () => "x");
    lock(true);
    const message = await rendererInvokeErrorMessage(ipc, REFUSED_INVOKE);
    expect(message).toBe(`Error invoking remote method '${REFUSED_INVOKE}': WindowLockedError: KEEPR_LOCKED: the Keepr window is locked`);
    expect(isWindowLockRefusalEvent({ exception: { values: [{ type: "Error", value: message }] } })).toBe(true);
  });
});

describe("performance (a number for the hand-over, no threshold)", () => {
  it("measures the per-invoke overhead of the gate, unlocked", async () => {
    const N = 200_000;
    const raw = async (_e: unknown, n: number) => n;
    const { ipc } = setup();
    ipc.handle(REFUSED_INVOKE, raw);
    const gated = ipc._invokeHandlers.get(REFUSED_INVOKE)!;
    const event = { sender: { id: 1 } };
    for (let i = 0; i < 10_000; i += 1) {
      await raw(event, i);
      await gated(event, i);
    }
    let t0 = performance.now();
    for (let i = 0; i < N; i += 1) await raw(event, i);
    const rawMs = performance.now() - t0;
    t0 = performance.now();
    for (let i = 0; i < N; i += 1) await gated(event, i);
    const gatedMs = performance.now() - t0;
    const perCallNs = ((gatedMs - rawMs) / N) * 1e6;
    process.stdout.write(`[4274 perf] N=${N} raw=${rawMs.toFixed(1)}ms gated=${gatedMs.toFixed(1)}ms overhead/call=${perCallNs.toFixed(0)}ns` + "\n"); // tests/setup.js silences console
    expect(Number.isFinite(perCallNs)).toBe(true);
  });
});
