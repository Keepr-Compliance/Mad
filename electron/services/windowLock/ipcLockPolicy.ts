/**
 * BACKLOG-4274 (L1): the window-lock door registry.
 *
 * Every IPC channel the renderer can reach is classified in
 * `ipcLockRegistry.json` (data only, read here), per kind:
 *   - INVOKE_CHANNELS: renderer `ipcRenderer.invoke` -> main `ipcMain.handle`
 *   - SEND_CHANNELS:   renderer `ipcRenderer.send`   -> main `ipcMain.on`
 *   - PUSH_CHANNELS:   main `webContents.send`       -> renderer `ipcRenderer.on`
 *
 * "allow" = served while the window is locked. "refuse" = refused while locked.
 * A channel that is NOT listed is refused while locked (default deny), so a
 * channel added later is refused until someone classifies it in the JSON file.
 *
 * The set of keys is checked against the preload by EXECUTING it
 * (`ipcLockRegistry-4274.test.ts`): a channel the preload reaches that is not
 * listed, or a listed channel the preload no longer reaches, fails that test.
 * The six `sentry-ipc.*` sends come from `@sentry/electron/preload`
 * (`hookupIpc`, called from `electron/preload.ts`), executed by file path
 * because jest maps the package name to a mock.
 *
 * Lookups are exact-match `Set.has` (never a prefix, never an object-literal
 * lookup that would answer for `constructor` or `toString`).
 */

import registryJson from "./ipcLockRegistry.json";

export type LockClass = "allow" | "refuse";
export type ChannelKind = "invoke" | "send" | "push";

const RAW: Readonly<Record<ChannelKind, Readonly<Record<string, unknown>>>> = registryJson;

/** Only the exact value "allow" allows; anything else in the file reads as "refuse". */
function classes(table: Readonly<Record<string, unknown>>): Readonly<Record<string, LockClass>> {
  const out: Record<string, LockClass> = Object.create(null);
  for (const channel of Object.keys(table)) out[channel] = table[channel] === "allow" ? "allow" : "refuse";
  return Object.freeze(out);
}

const INVOKE_CHANNELS = classes(RAW.invoke);
const SEND_CHANNELS = classes(RAW.send);
const PUSH_CHANNELS = classes(RAW.push);

const REGISTRY: Readonly<Record<ChannelKind, Readonly<Record<string, LockClass>>>> = Object.freeze({
  invoke: INVOKE_CHANNELS,
  send: SEND_CHANNELS,
  push: PUSH_CHANNELS,
});

function allowSet(table: Readonly<Record<string, LockClass>>): ReadonlySet<string> {
  return new Set(Object.keys(table).filter((channel) => table[channel] === "allow"));
}

const ALLOWED: Readonly<Record<ChannelKind, ReadonlySet<string>>> = Object.freeze({
  invoke: allowSet(INVOKE_CHANNELS),
  send: allowSet(SEND_CHANNELS),
  push: allowSet(PUSH_CHANNELS),
});

/** Whether `channel` of `kind` is served while the window is locked. Unknown → false. */
export function isAllowedWhileLocked(kind: ChannelKind, channel: string): boolean {
  return typeof channel === "string" && ALLOWED[kind].has(channel);
}

/** The full registry, for the registry test. */
export function lockRegistry(): Readonly<Record<ChannelKind, Readonly<Record<string, LockClass>>>> {
  return REGISTRY;
}
