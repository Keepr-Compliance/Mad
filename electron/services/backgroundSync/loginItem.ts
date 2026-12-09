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

export type LoginItemStatus = "not-registered" | "enabled" | "requires-approval" | "not-found";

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
  return s === "enabled" || s === "requires-approval" || s === "not-found" ? s : "not-registered";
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

/** The port for this call. Evaluated every time: nothing is cached at import. */
export function loginItemPort(env: LoginItemEnv = currentLoginItemEnv()): LoginItemPort {
  return portRefusal(env) === null ? realPort : recordingPort(env.userData);
}

// ------------------------------------------------------------ owner record O

function ownerFile(env: LoginItemEnv): string {
  return path.join(env.userData, OWNER_FILE);
}

export function hasOwnerRecord(env: LoginItemEnv = currentLoginItemEnv()): boolean {
  try {
    return fs.statSync(ownerFile(env)).isFile();
  } catch {
    return false;
  }
}

function writeOwner(env: LoginItemEnv): void {
  writeJsonAtomic(ownerFile(env), { v: 1, registeredAt: new Date().toISOString() });
}

function deleteOwner(env: LoginItemEnv): void {
  try {
    fs.rmSync(ownerFile(env), { force: true });
  } catch {
    /* gone already */
  }
}

// ------------------------------------------------------------ operations

export interface OpenAtLoginState {
  /** True only when macOS (or the recording port) reports the item enabled. requires-approval is not on. */
  on: boolean;
  status: LoginItemStatus;
  port: "real" | "recording";
}

/**
 * Reads what the system says now. Repair (review N3): an owner record with no
 * registered item means the person removed it in System Settings, or a crash hit
 * between two writes; the record is deleted. Never throws.
 */
export function readOpenAtLogin(given?: LoginItemEnv): OpenAtLoginState {
  try {
    const env = given ?? currentLoginItemEnv();
    const port = loginItemPort(env);
    const r = port.read();
    if ((r.status === "not-registered" || r.status === "not-found") && hasOwnerRecord(env)) deleteOwner(env);
    return { on: r.status === "enabled", status: r.status, port: port.kind };
  } catch {
    void logService.warn("[LoginItem] read failed", MODULE);
    return { on: false, status: "not-registered", port: "recording" };
  }
}

/** The person's switch (menu bar now; settings in P6). Returns what the system reports after the write. Never throws. */
export function setOpenAtLogin(on: boolean, given?: LoginItemEnv): OpenAtLoginState {
  try {
    const env = given ?? currentLoginItemEnv();
    const port = loginItemPort(env);
    if (on) {
      writeOwner(env);
      port.write(true);
      const r = port.read();
      if (r.status === "not-registered" || r.status === "not-found") deleteOwner(env);
      void logService.info("[LoginItem] switched on", MODULE, { port: port.kind, status: r.status });
      return { on: r.status === "enabled", status: r.status, port: port.kind };
    }
    port.write(false);
    const r = port.read();
    if (r.status !== "enabled") deleteOwner(env);
    void logService.info("[LoginItem] switched off", MODULE, { port: port.kind, status: r.status });
    return { on: r.status === "enabled", status: r.status, port: port.kind };
  } catch {
    void logService.warn("[LoginItem] switch failed", MODULE, { on });
    return { on: false, status: "not-registered", port: "recording" };
  }
}

export type RemovalCause = "turn_off" | "install_rebound" | "not_enabled" | "reset" | "cleanup";

/**
 * A turn-off path: removes the login item only when Keepr registered it (O present).
 * Off macOS it does nothing. Never throws.
 */
export function removeLoginItemKeeprAdded(cause: RemovalCause, given?: LoginItemEnv): void {
  try {
    if (process.platform !== "darwin" && given === undefined) return;
    const env = given ?? currentLoginItemEnv();
    if (env.platform !== "darwin") return;
    if (!hasOwnerRecord(env)) return;
    const r = setOpenAtLogin(false, env);
    void logService.info("[LoginItem] removed", MODULE, { cause, status: r.status });
  } catch {
    void logService.warn("[LoginItem] removal failed", MODULE, { cause });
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
