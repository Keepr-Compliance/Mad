/**
 * BACKLOG-4274 (L1): the IPC choke point for the window lock.
 *
 * `installIpcLockGate(ipcMain, deps)` replaces `handle`, `handleOnce`, `on` and
 * `once` on the given `ipcMain` so that every listener registered afterwards
 * is wrapped. While `deps.isLocked()` is true, a channel that the registry
 * (`ipcLockPolicy.ts`) does not mark "allow" is refused:
 *   - invoke (`handle`): the listener does not run; the call rejects with
 *     {@link WindowLockedError}. The lock is checked again when the listener's
 *     reply is ready, so a call that started before the lock and finishes
 *     after it gets the refusal, not its reply.
 *   - send (`on` / `once`): the listener does not run; the message is dropped.
 * A channel that is not in the registry is refused while locked.
 *
 * Listeners already registered when the gate installs are re-registered
 * through it (the "sweep"). `verifyIpcLockGateCoverage` reports any listener
 * or invoke handler on `ipcMain` that did not go through the gate.
 *
 * COMPOSITION WITH `wrapHandleForReplySize` (BACKLOG-3785): main.ts imports
 * this gate BEFORE the reply-size patch, so the reply-size patch captures this
 * gate's `handle` as its "original". A handler is therefore wrapped as
 * gate(replySize(handler)): the gate runs first, and a refused call never
 * reaches the reply-size telemetry.
 *
 * Nothing here logs request arguments or reply contents: refusal lines carry
 * the channel name only.
 */
import { isAllowedWhileLocked } from "./ipcLockPolicy";

/** The token every refusal carries. Electron passes only an error's MESSAGE to the renderer, so it is in the message. */
export const WINDOW_LOCKED_CODE = "KEEPR_LOCKED";
export const WINDOW_LOCKED_MESSAGE = `${WINDOW_LOCKED_CODE}: the Keepr window is locked`;

export class WindowLockedError extends Error {
  readonly code = WINDOW_LOCKED_CODE;
  constructor() {
    super(WINDOW_LOCKED_MESSAGE);
    this.name = "WindowLockedError";
  }
}

/** Whether a message (from main, or as the renderer sees it after Electron's prefix) is a lock refusal. */
export function isWindowLockedMessage(message: unknown): boolean {
  return typeof message === "string" && message.includes(WINDOW_LOCKED_CODE);
}

/**
 * Whether an error-report event is a lock refusal (main's own, or a renderer's
 * rejected invoke, which arrives in main's `beforeSend` too). Such events are
 * not errors and are not reported.
 */
export function isWindowLockRefusalEvent(event: unknown): boolean {
  if (!event || typeof event !== "object") return false;
  const e = event as { message?: unknown; exception?: { values?: Array<{ value?: unknown; type?: unknown }> } };
  if (isWindowLockedMessage(e.message)) return true;
  const values = e.exception?.values;
  if (!Array.isArray(values)) return false;
  return values.some((v) => isWindowLockedMessage(v?.value) || v?.type === "WindowLockedError");
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- IPC listeners take any arguments
type AnyListener = (...args: any[]) => unknown;

/** The part of Electron's `ipcMain` the gate touches. */
export interface GateTarget {
  handle(channel: string, listener: AnyListener): void;
  handleOnce(channel: string, listener: AnyListener): void;
  removeHandler(channel: string): void;
  on(channel: string, listener: AnyListener): unknown;
  once(channel: string, listener: AnyListener): unknown;
  removeListener(channel: string, listener: AnyListener): unknown;
  eventNames(): Array<string | symbol>;
  rawListeners(channel: string | symbol): Function[];
}

export interface GateDeps {
  isLocked: () => boolean;
  log: (line: string) => void;
  /**
   * BACKLOG-4274 (L3b): called on every refusal with the request's event
   * (`event.sender` is the window that asked). Never called while not locked.
   */
  onRefused?: (event: unknown) => void;
}

export interface GateInstallResult {
  /** Channels whose listeners were registered before the gate and were re-registered through it. */
  swept: string[];
  /** False when Electron's invoke-handler table could not be read (its handlers then could not be swept). */
  invokeHandlersReadable: boolean;
}

export interface GateCoverage {
  /** "on:<channel>" / "invoke:<channel>" entries that did not go through the gate. */
  ungated: string[];
  /** False when Electron's invoke-handler table could not be read: invoke coverage is then UNKNOWN, not clean. */
  invokeHandlersReadable: boolean;
}

const GATED = new WeakSet<Function>();
const INSTALLED = Symbol.for("keepr.ipcLockGate.installed");
const refusalCounts = new Map<string, number>();

function isGated(fn: unknown): boolean {
  if (typeof fn !== "function") return false;
  if (GATED.has(fn)) return true;
  const inner = (fn as { listener?: unknown }).listener;
  return typeof inner === "function" && GATED.has(inner);
}

function noteRefusal(deps: GateDeps, channel: string, at: "entry" | "reply" | "message", event?: unknown): void {
  try {
    deps.onRefused?.(event);
  } catch {
    // Telling the window never changes a refusal.
  }
  try {
    const seen = refusalCounts.get(channel);
    if (seen === undefined) {
      refusalCounts.set(channel, 0);
      deps.log(`[IpcLockGate] refused while locked: channel=${channel} at=${at}; further refusals on this channel are counted`);
    } else {
      refusalCounts.set(channel, seen + 1);
    }
  } catch {
    // Logging never changes a refusal.
  }
}

/** Refusals counted since the last reset (channel → refusals after the first). Test and lock-piece seam. */
export function ipcLockRefusalCounts(): ReadonlyMap<string, number> {
  return refusalCounts;
}

/** Forget the per-channel refusal log state (the lock piece calls this when the window locks). */
export function resetIpcLockRefusalLog(): void {
  refusalCounts.clear();
}

/** Wrap an invoke listener. The registry answer is computed once, at registration. */
export function gateInvokeListener(channel: string, listener: AnyListener, deps: GateDeps): AnyListener {
  if (isGated(listener)) return listener;
  const allowed = isAllowedWhileLocked("invoke", channel);
  const gated = async function (this: unknown, ...args: unknown[]): Promise<unknown> {
    if (!allowed && deps.isLocked()) {
      noteRefusal(deps, channel, "entry", args[0]);
      throw new WindowLockedError();
    }
    let result: unknown;
    try {
      result = await listener.apply(this, args);
    } catch (error) {
      if (!allowed && deps.isLocked()) {
        noteRefusal(deps, channel, "reply", args[0]);
        throw new WindowLockedError();
      }
      throw error;
    }
    if (!allowed && deps.isLocked()) {
      noteRefusal(deps, channel, "reply", args[0]);
      throw new WindowLockedError();
    }
    return result;
  };
  GATED.add(gated);
  return gated;
}

/** Wrap a send listener. `.listener` points at the original so `removeListener(channel, original)` still finds it. */
export function gateSendListener(channel: string, listener: AnyListener, deps: GateDeps): AnyListener {
  if (isGated(listener)) return listener;
  const allowed = isAllowedWhileLocked("send", channel);
  const gated = function (this: unknown, ...args: unknown[]): unknown {
    if (!allowed && deps.isLocked()) {
      noteRefusal(deps, channel, "message", args[0]);
      return undefined;
    }
    return listener.apply(this, args);
  };
  (gated as AnyListener & { listener?: AnyListener }).listener = listener;
  GATED.add(gated);
  return gated;
}

/** Read Electron's private invoke-handler table, or null when it is not a Map (then nothing is assumed). */
function invokeHandlerTable(target: GateTarget): Map<string, Function> | null {
  try {
    const table = (target as unknown as { _invokeHandlers?: unknown })._invokeHandlers;
    return table instanceof Map ? (table as Map<string, Function>) : null;
  } catch {
    return null;
  }
}

/** Patch `target`. Idempotent. */
export function installIpcLockGate(target: GateTarget, deps: GateDeps): GateInstallResult {
  const marked = target as GateTarget & { [INSTALLED]?: GateInstallResult };
  if (marked[INSTALLED]) return marked[INSTALLED];

  const originalHandle = target.handle.bind(target);
  const originalOn = target.on.bind(target);

  const handle = (channel: string, listener: AnyListener): void => {
    originalHandle(channel, gateInvokeListener(channel, listener, deps));
  };
  const on = (channel: string, listener: AnyListener): unknown => {
    originalOn(channel, gateSendListener(channel, listener, deps));
    return target;
  };
  // Implemented here rather than delegated to Electron's / Node's own, so the
  // wrapping does not depend on how they call back into `handle` / `on`.
  const handleOnce = (channel: string, listener: AnyListener): void => {
    const once = function (this: unknown, ...args: unknown[]): unknown {
      target.removeHandler(channel);
      return listener.apply(this, args);
    };
    target.handle(channel, once);
  };
  const once = (channel: string, listener: AnyListener): unknown => {
    const gated = gateSendListener(channel, listener, deps);
    const wrapper = function (this: unknown, ...args: unknown[]): unknown {
      // A refused message does not use up a `once` listener.
      if (!isAllowedWhileLocked("send", channel) && deps.isLocked()) {
        noteRefusal(deps, channel, "message", args[0]);
        return undefined;
      }
      target.removeListener(channel, wrapper);
      return gated.apply(this, args);
    };
    (wrapper as AnyListener & { listener?: AnyListener }).listener = listener;
    GATED.add(wrapper);
    originalOn(channel, wrapper);
    return target;
  };

  target.handle = handle;
  target.on = on;
  target.handleOnce = handleOnce;
  target.once = once;

  // The sweep: re-register, through the gate, what was registered before it.
  const swept: string[] = [];
  for (const name of target.eventNames()) {
    if (typeof name !== "string") continue;
    for (const raw of target.rawListeners(name)) {
      if (isGated(raw)) continue;
      const onceOriginal = (raw as { listener?: unknown }).listener;
      target.removeListener(name, raw as AnyListener);
      if (typeof onceOriginal === "function") once(name, onceOriginal as AnyListener);
      else on(name, raw as AnyListener);
      swept.push(`on:${name}`);
    }
  }
  const table = invokeHandlerTable(target);
  if (table) {
    for (const [name, fn] of Array.from(table.entries())) {
      if (isGated(fn)) continue;
      target.removeHandler(name);
      originalHandle(name, gateInvokeListener(name, fn as AnyListener, deps));
      swept.push(`invoke:${name}`);
    }
  }

  const result: GateInstallResult = { swept, invokeHandlersReadable: table !== null };
  marked[INSTALLED] = result;
  try {
    deps.log(
      `[IpcLockGate] installed; registered before the gate and re-registered through it: ${swept.length ? swept.join(", ") : "none"}` +
        (table ? "" : "; invoke handler table unreadable, pre-existing invoke handlers NOT swept"),
    );
  } catch {
    // Logging never stops installation.
  }
  return result;
}

/**
 * Every listener and invoke handler on `target` that did not go through the
 * gate. Never throws. Channel names only.
 */
export function verifyIpcLockGateCoverage(target: GateTarget): GateCoverage {
  const ungated: string[] = [];
  let invokeHandlersReadable = false;
  try {
    for (const name of target.eventNames()) {
      for (const raw of target.rawListeners(name)) {
        if (!isGated(raw)) ungated.push(`on:${String(name)}`);
      }
    }
    const table = invokeHandlerTable(target);
    if (table) {
      invokeHandlersReadable = true;
      table.forEach((fn, name) => {
        if (!isGated(fn)) ungated.push(`invoke:${name}`);
      });
    }
  } catch {
    ungated.push("coverage-check-failed");
  }
  return { ungated, invokeHandlersReadable };
}
