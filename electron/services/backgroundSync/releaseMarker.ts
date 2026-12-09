/**
 * BACKLOG-4274 P5a PR B: reads the release marker `build-info.json` that only
 * the release workflow (and, under its own identity, the QA-identity build)
 * writes into the packaged app's Resources folder.
 *
 * Contract (P5a plan review §2.1, which replaces the PR 3692 review §7):
 *   - not a release, before any file read, off macOS or in an unpackaged run;
 *   - the file parses to a plain object with `release === true` (strict);
 *   - `productName` (a string) equals the running executable's file name;
 *   - `appId` (a string) equals the running bundle's CFBundleIdentifier, read
 *     from `<Resources>/../Info.plist` as text with EXACTLY one match of
 *     {@link BUNDLE_ID_PATTERN}. A binary plist, zero or two matches: not a release.
 * `app.getName()` is NOT compared: a release's name is "keepr", its product name "Keepr".
 * Unknown keys are ignored; `runId` is for the log only. Never throws.
 */
import * as path from "path";

/** The reader's Info.plist rule. `scripts/ci/check-qa-identity-build.mjs` applies the same source. */
export const BUNDLE_ID_PATTERN_SOURCE = "<key>CFBundleIdentifier<\\/key>\\s*<string>([^<]+)<\\/string>";
export const MARKER_FILE = "build-info.json";

export interface ReleaseMarkerDeps {
  platform: string;
  isPackaged: boolean;
  /** process.resourcesPath */
  resourcesPath: string;
  /** app.getPath("exe") */
  exePath: string;
  /** Reads a UTF-8 text file; throws when it cannot. */
  readText: (file: string) => string;
}

export type ReleaseMarkerReading =
  | { release: true; appId: string; productName: string; runId: string | null }
  | { release: false; reason: ReleaseMarkerRefusal };

export type ReleaseMarkerRefusal =
  | "not_mac"
  | "not_packaged"
  | "unreadable"
  | "not_json"
  | "not_object"
  | "release_not_true"
  | "product_name"
  | "info_plist"
  | "app_id"
  | "error";

/** The bundle id in an XML Info.plist, or null unless exactly one match. */
export function bundleIdFromInfoPlist(text: string): string | null {
  const matches = [...text.matchAll(new RegExp(BUNDLE_ID_PATTERN_SOURCE, "g"))];
  return matches.length === 1 ? matches[0][1] : null;
}

export function readReleaseMarker(deps: ReleaseMarkerDeps): ReleaseMarkerReading {
  try {
    if (deps.platform !== "darwin") return { release: false, reason: "not_mac" };
    if (!deps.isPackaged) return { release: false, reason: "not_packaged" };
    let text: string;
    try {
      text = deps.readText(path.join(deps.resourcesPath, MARKER_FILE));
    } catch {
      return { release: false, reason: "unreadable" };
    }
    let parsed: unknown;
    try {
      parsed = JSON.parse(text);
    } catch {
      return { release: false, reason: "not_json" };
    }
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return { release: false, reason: "not_object" };
    const marker = parsed as Record<string, unknown>;
    if (marker.release !== true) return { release: false, reason: "release_not_true" };
    if (typeof marker.productName !== "string" || marker.productName !== path.basename(deps.exePath)) {
      return { release: false, reason: "product_name" };
    }
    let plist: string;
    try {
      plist = deps.readText(path.join(deps.resourcesPath, "..", "Info.plist"));
    } catch {
      return { release: false, reason: "info_plist" };
    }
    const bundleId = bundleIdFromInfoPlist(plist);
    if (bundleId === null) return { release: false, reason: "info_plist" };
    if (typeof marker.appId !== "string" || marker.appId !== bundleId) return { release: false, reason: "app_id" };
    return {
      release: true,
      appId: marker.appId,
      productName: marker.productName,
      runId: typeof marker.runId === "string" ? marker.runId : null,
    };
  } catch {
    return { release: false, reason: "error" };
  }
}
