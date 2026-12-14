/**
 * BACKLOG-4274 P5a PR B: "open Keepr at login" (macOS).
 *
 * The ONLY file that calls `app.setLoginItemSettings` (pinned by menuBarAssets-4274).
 *
 * The port is chosen at every call, never once at import. It is the REAL macOS
 * login item only when ALL hold (plan C guard + must-fix M6 + review §2.1):
 *   1. process.platform === "darwin";
 *   2. app.isPackaged;
 *   3. KEEPR_USER_DATA_DIR is unset;
 *   4. no --user-data-dir switch;
 *   5. the running executable is under /Applications/;
 *   6. the release marker reads as a release (releaseMarker.ts).
 * Otherwise it is a RECORDING port: `<userData>/login-item.json`, so a dev or
 * locally packaged build exercises the switch without touching macOS.
 *
 * Owner record O (`<userData>/login-item-owner.json`): "Keepr registered the
 * login item through its own switch". Removal paths remove only what Keepr
 * added, so an item the person added by hand in System Settings is never
 * touched. Order of writes:
 *   on:  write O -> register -> read back; not registered -> delete O.
 *   off: unregister -> read back -> delete O (only once macOS no longer reports it enabled).
 */
import * as fs from "fs";
import * as path from "path";
import { app } from "electron";
import { USER_DATA_ENV_VAR, hasUserDataDirSwitch } from "../../bootstrap/appDataPaths";
import logService from "../logService";
import { readReleaseMarker, type ReleaseMarkerReading } from "./releaseMarker";

const MODULE = "LoginItem";
export const OWNER_FILE = "login-item-owner.json";
export const RECORDING_FILE = "login-item.json";
/** The recording port's own owner record (never the real one). */
export const RECORDING_OWNER_FILE = "login-item-owner.recording.json";

/**
 * The four values Electron 44 documents (electron.d.ts 44.9.3 :22868), plus "unknown" for any other or missing value
 * (e.g. after an Electron upgrade). "unknown" keeps Keepr's owner record, shows no tick and asks nothing.
 */
export type LoginItemStatus = "not-registered" | "enabled" | "requires-approval" | "not-found" | "unknown";

/** Only these two mean "macOS has no such item": the only statuses that let Keepr forget it added one. */
function isGone(status: LoginItemStatus): boolean {
  return status === "not-registered" || status === "not-found";
}

export interface LoginItemReading {
  openAtLogin: boolean;
  status: LoginItemStatus;
}

export interface LoginItemPort {
  kind: "real" | "recording";
  read(): LoginItemReading;
  write(openAtLogin: boolean): void;
}

export interface LoginItemEnv {
  platform: string;
  isPackaged: boolean;
  exePath: string;
  userDataDirEnv: string | undefined;
  userDataDirSwitch: boolean;
  userData: string;
  marker: () => ReleaseMarkerReading;
}

export type PortRefusal =
  | "not_mac"
  | "not_packaged"
  | "user_data_dir_env"
  | "user_data_dir_switch"
  | "not_in_applications"
  | "no_release_marker";

/** The environment of this process, read now. */
export function currentLoginItemEnv(): LoginItemEnv {
  return {
    platform: process.platform,
    isPackaged: app.isPackaged,
    exePath: app.getPath("exe"),
    userDataDirEnv: process.env[USER_DATA_ENV_VAR],
    userDataDirSwitch: hasUserDataDirSwitch(),
    userData: app.getPath("userData"),
    marker: () =>
      readReleaseMarker({
        platform: process.platform,
        isPackaged: app.isPackaged,
        resourcesPath: process.resourcesPath,
        exePath: app.getPath("exe"),
        readText: (file) => fs.readFileSync(file, "utf8"),
      }),
  };
}

/** Why this process may not touch the real login item, or null when it may. Checks run in order; the marker last. */
export function portRefusal(env: LoginItemEnv): PortRefusal | null {
  if (env.platform !== "darwin") return "not_mac";
  if (!env.isPackaged) return "not_packaged";
  if (env.userDataDirEnv !== undefined && env.userDataDirEnv !== "") return "user_data_dir_env";
  if (env.userDataDirSwitch) return "user_data_dir_switch";
  if (!env.exePath.startsWith("/Applications/")) return "not_in_applications";
  if (!env.marker().release) return "no_release_marker";
  return null;
}

function normalizeStatus(s: unknown): LoginItemStatus {
  return s === "enabled" || s === "requires-approval" || s === "not-found" || s === "not-registered" ? s : "unknown";
}

const realPort: LoginItemPort = {
  kind: "real",
  read() {
    const s = app.getLoginItemSettings({ type: "mainAppService" });
    return { openAtLogin: s.openAtLogin === true, status: normalizeStatus(s.status) };
  },
  write(openAtLogin) {
    app.setLoginItemSettings({ openAtLogin, type: "mainAppService" });
  },
};

function writeJsonAtomic(file: string, value: unknown): void {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(value) + "\n");
  fs.renameSync(tmp, file);
}

function recordingPort(userData: string): LoginItemPort {
  const file = path.join(userData, RECORDING_FILE);
  return {
    kind: "recording",
    read() {
      try {
        const v = JSON.parse(fs.readFileSync(file, "utf8")) as { openAtLogin?: unknown };
        const on = v !== null && typeof v === "object" && v.openAtLogin === true;
        return { openAtLogin: on, status: on ? "enabled" : "not-registered" };
      } catch {
        return { openAtLogin: false, status: "not-registered" };
      }
    },
    write(openAtLogin) {
      writeJsonAtomic(file, { v: 1, openAtLogin });
    },
  };
}

/**
 * What this run may do with the login item (PR 3715 review must-fix 1-2; lane decision on the tracker):
 *   real      — the macOS login item (every check passed);
 *   recording — a run whose profile is its own (unpackaged dev run, KEEPR_USER_DATA_DIR, --user-data-dir): the
 *               recording file and a recording owner record, so the code path is exercisable;
 *   none      — off macOS, or a PACKAGED run refused for its location or marker. A packaged run uses the installed
 *               app's own profile, so it shows no item, asks nothing and writes none of the login-item files.
 */
export type LoginItemMode = "real" | "recording" | "none";

export function loginItemMode(env: LoginItemEnv): LoginItemMode {
  const refusal = portRefusal(env);
  if (refusal === null) return "real";
  if (refusal === "not_packaged" || refusal === "user_data_dir_env" || refusal === "user_data_dir_switch") return "recording";
  return "none";
}

/** The port for this call, or null when this run may not touch any login item. Evaluated every time. */
export function loginItemPort(env: LoginItemEnv = currentLoginItemEnv()): LoginItemPort | null {
  const mode = loginItemMode(env);
  return mode === "real" ? realPort : mode === "recording" ? recordingPort(env.userData) : null;
}

// ------------------------------------------------------------ owner record O

/** The real port's owner record; a recording port keeps its own, so it can never touch the real one. */
function ownerFile(env: LoginItemEnv, kind: "real" | "recording"): string {
  return path.join(env.userData, kind === "real" ? OWNER_FILE : RECORDING_OWNER_FILE);
}

interface OwnerRecord {
  /** The Keepr account that switched it on, or null when not known (an older record). */
  addedBy: string | null;
}

function readOwner(env: LoginItemEnv, kind: "real" | "recording"): OwnerRecord | null {
  let text: string;
  try {
    text = fs.readFileSync(ownerFile(env, kind), "utf8");
  } catch {
    return null;
  }
  try {
    const v = JSON.parse(text) as { addedBy?: unknown };
    return { addedBy: v && typeof v === "object" && typeof v.addedBy === "string" ? v.addedBy : null };
  } catch {
    return { addedBy: null };
  }
}

/** Whether Keepr's owner record exists for this run's port (none: false). */
export function hasOwnerRecord(env: LoginItemEnv = currentLoginItemEnv()): boolean {
  const port = loginItemPort(env);
  return port !== null && readOwner(env, port.kind) !== null;
}

function writeOwner(env: LoginItemEnv, kind: "real" | "recording", addedBy: string | null): void {
  writeJsonAtomic(ownerFile(env, kind), { v: 2, registeredAt: new Date().toISOString(), addedBy });
}

function deleteOwner(env: LoginItemEnv, kind: "real" | "recording"): void {
  try {
    fs.rmSync(ownerFile(env, kind), { force: true });
  } catch {
    /* gone already */
  }
}

// ------------------------------------------------------------ operations

export interface OpenAtLoginState {
  /** True only when the system reports "enabled". requires-approval, not-registered and not-found are not on. */
  on: boolean;
  status: LoginItemStatus | "unavailable";
  port: "real" | "recording" | "none";
}

const UNAVAILABLE: OpenAtLoginState = { on: false, status: "unavailable", port: "none" };

/** Whether this run offers the login item at all (menu item, question). Never throws. */
export function loginItemAvailable(given?: LoginItemEnv): boolean {
  try {
    return loginItemPort(given ?? currentLoginItemEnv()) !== null;
  } catch {
    return false;
  }
}

/**
 * Reads what the system says now. Repair (review N3): this port's owner record with no registered item means the
 * person removed it in System Settings, or a crash hit between two writes; the record is deleted. A run with no port
 * reads "unavailable" and touches nothing. Never throws.
 */
export function readOpenAtLogin(given?: LoginItemEnv): OpenAtLoginState {
  try {
    const env = given ?? currentLoginItemEnv();
    const port = loginItemPort(env);
    if (!port) return UNAVAILABLE;
    const r = port.read();
    if (isGone(r.status) && readOwner(env, port.kind)) deleteOwner(env, port.kind);
    return { on: r.status === "enabled", status: r.status, port: port.kind };
  } catch {
    void logService.warn("[LoginItem] read failed", MODULE);
    return UNAVAILABLE;
  }
}

/**
 * The person's switch (menu bar now; settings in P6). Returns what the system reports after the write; `addedBy` is
 * the Keepr account switching it on. A run with no port does nothing. Never throws.
 */
export function setOpenAtLogin(on: boolean, given?: LoginItemEnv, addedBy: string | null = null): OpenAtLoginState {
  try {
    const env = given ?? currentLoginItemEnv();
    const port = loginItemPort(env);
    if (!port) return UNAVAILABLE;
    if (on) {
      writeOwner(env, port.kind, addedBy);
      port.write(true);
      const r = port.read();
      if (isGone(r.status)) deleteOwner(env, port.kind);
      void logService.info("[LoginItem] switched on", MODULE, { port: port.kind, status: r.status });
      return { on: r.status === "enabled", status: r.status, port: port.kind };
    }
    port.write(false);
    const r = port.read();
    if (isGone(r.status)) deleteOwner(env, port.kind);
    void logService.info("[LoginItem] switched off", MODULE, { port: port.kind, status: r.status });
    return { on: r.status === "enabled", status: r.status, port: port.kind };
  } catch {
    void logService.warn("[LoginItem] switch failed", MODULE, { on });
    return UNAVAILABLE;
  }
}

export type RemovalCause = "turn_off" | "install_rebound" | "not_enabled" | "reset" | "cleanup";

/**
 * A turn-off path: removes the login item only when Keepr registered it (owner record present for this run's port).
 * `forUser`: the Keepr account whose Keepr Cloud was turned off; an item another account switched on is kept (PR
 * 3715 SF-3). null = every account (install rebind, reset, cleanup). An owner record without an account (older
 * record) matches any. A run with no port does nothing, so the installed copy can still remove what it added.
 * Returns whether an item was removed. Never throws.
 */
export function removeLoginItemKeeprAdded(cause: RemovalCause, forUser: string | null = null, given?: LoginItemEnv): boolean {
  try {
    if (process.platform !== "darwin" && given === undefined) return false;
    const env = given ?? currentLoginItemEnv();
    if (env.platform !== "darwin") return false;
    const port = loginItemPort(env);
    if (!port) return false;
    const owner = readOwner(env, port.kind);
    if (!owner) return false;
    if (forUser !== null && owner.addedBy !== null && owner.addedBy !== forUser) {
      void logService.info("[LoginItem] kept: switched on by another account", MODULE, { cause });
      return false;
    }
    const r = setOpenAtLogin(false, env);
    void logService.info("[LoginItem] removed", MODULE, { cause, status: r.status });
    return isGone(r.status as LoginItemStatus);
  } catch {
    void logService.warn("[LoginItem] removal failed", MODULE, { cause });
    return false;
  }
}

/**
 * Review MF-8: one start-time line for the real-build measurement (packaged macOS only).
 * Reads only; never registers anything.
 */
export function logLoginItemAtStart(given?: LoginItemEnv): void {
  try {
    const env = given ?? currentLoginItemEnv();
    if (env.platform !== "darwin" || !env.isPackaged) return;
    const s = app.getLoginItemSettings({ type: "mainAppService" });
    void logService.info("[LoginItem] at start", MODULE, {
      openAtLogin: s.openAtLogin === true,
      wasOpenedAtLogin: s.wasOpenedAtLogin === true,
      status: normalizeStatus(s.status),
      port: portRefusal(env) ?? "real",
      owner: hasOwnerRecord(env),
    });
  } catch {
    void logService.warn("[LoginItem] start read failed", MODULE);
  }
}
