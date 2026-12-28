/**
 * BACKLOG-3363: which route an iPhone gets Apple Mobile Device Support from on
 * this PC, and whether Keepr may use Apple's installer at all.
 *
 * Two kinds of PC never get Apple's installer from Keepr:
 *  - the Microsoft Store build (BACKLOG-3927, Store policy 10.2.4.2);
 *  - Windows on ARM: that installer carries x64 drivers, which an ARM64 Windows
 *    kernel cannot load.
 * Both send the user to Apple's "Apple Devices" app in the Microsoft Store.
 *
 * Kept apart from `isStoreBuild()` on purpose: that one also switches off
 * self-update and the beta channel, which stay ON for the website build on ARM.
 */

import { app } from "electron";
import { isWindowsArm64 } from "../utils/windowsArm64";
import { isStoreBuild } from "./distributionChannelService";

/**
 * True when this PC is Windows on ARM. Keepr is an x64 build running under
 * emulation there, so `process.arch` says x64; the translation flag is what
 * answers.
 */
export function isHostWindowsArm64(): boolean {
  return isWindowsArm64(
    process.platform,
    process.arch,
    app?.runningUnderARM64Translation,
  );
}

/** May Keepr offer, download or run Apple's own driver installer on this PC? */
export function appleInstallerAllowed(): boolean {
  return !isStoreBuild() && !isHostWindowsArm64();
}
