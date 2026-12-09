/**
 * @jest-environment node
 *
 * BACKLOG-4274 P5a PR B: the packaged app's reader of the release marker (review §2.1, must-fix MF-1).
 *
 * Fixtures are TRANSCRIBED from the installed release 2.48.0, read only on 2026-12-09:
 *   - /Applications/Keepr.app/Contents/Info.plist (XML), lines 7-8 and 11-12:
 *       <key>CFBundleExecutable</key> <string>Keepr</string>
 *       <key>CFBundleIdentifier</key> <string>com.keeprcompliance.keepr</string>
 *   - the executable: /Applications/Keepr.app/Contents/MacOS/Keepr
 *   - app.getName() of that release is "keepr" (its packed package.json, plan review §2). The reader does not read it.
 *   - the marker's shape: release.yml "Write release marker" ({release, appId, productName, runId}).
 * Real temp directories (Resources and its sibling Info.plist), so path handling is the platform's own.
 */
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { BUNDLE_ID_PATTERN_SOURCE, MARKER_FILE, bundleIdFromInfoPlist, readReleaseMarker, type ReleaseMarkerDeps } from "../releaseMarker";

const REL_PLIST = `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>CFBundleExecutable</key>
    <string>Keepr</string>
    <key>CFBundleIdentifier</key>
    <string>com.keeprcompliance.keepr</string>
  </dict>
</plist>
`;
const REL_EXE = "/Applications/Keepr.app/Contents/MacOS/Keepr";
const REL_MARKER = { release: true, appId: "com.keeprcompliance.keepr", productName: "Keepr", runId: "48174371629" };

const dirs: string[] = [];
afterAll(() => {
  for (const d of dirs) fs.rmSync(d, { recursive: true, force: true });
});

/** A bundle on disk: <tmp>/Keepr.app/Contents/{Info.plist, Resources/build-info.json}. */
function bundle(opts: { marker?: string | null; plist?: string | Buffer | null; markerDir?: boolean } = {}): string {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "rm4274-"));
  dirs.push(root);
  const contents = path.join(root, "Keepr.app", "Contents");
  const res = path.join(contents, "Resources");
  fs.mkdirSync(res, { recursive: true });
  const plist = opts.plist === undefined ? REL_PLIST : opts.plist;
  if (plist !== null) fs.writeFileSync(path.join(contents, "Info.plist"), plist);
  if (opts.markerDir) fs.mkdirSync(path.join(res, MARKER_FILE));
  else {
    const marker = opts.marker === undefined ? JSON.stringify(REL_MARKER) + "\n" : opts.marker;
    if (marker !== null) fs.writeFileSync(path.join(res, MARKER_FILE), marker);
  }
  return res;
}

function deps(resourcesPath: string, over: Partial<ReleaseMarkerDeps> = {}): ReleaseMarkerDeps {
  return {
    platform: "darwin",
    isPackaged: true,
    resourcesPath,
    exePath: REL_EXE,
    readText: (file) => fs.readFileSync(file, "utf8"),
    ...over,
  };
}

describe("C-LOGIN-2: the reader accepts a real release and refuses everything else", () => {
  it("a release bundle with its own marker is a release (red under the old getName() contract: 'Keepr' !== 'keepr')", () => {
    expect(readReleaseMarker(deps(bundle()))).toEqual({
      release: true,
      appId: "com.keeprcompliance.keepr",
      productName: "Keepr",
      runId: "48174371629",
    });
  });

  it("the QA identity: a QA marker in a QA bundle is a release", () => {
    const plist = REL_PLIST.replace("<string>Keepr</string>", "<string>Keepr QA</string>").replace(
      "com.keeprcompliance.keepr</string>",
      "com.keeprcompliance.keepr.qa</string>",
    );
    const marker = { release: true, appId: "com.keeprcompliance.keepr.qa", productName: "Keepr QA", runId: "1" };
    const r = readReleaseMarker(deps(bundle({ plist, marker: JSON.stringify(marker) }), { exePath: "/Applications/Keepr QA.app/Contents/MacOS/Keepr QA" }));
    expect(r.release).toBe(true);
  });

  it("unknown keys are ignored; runId absent is still a release", () => {
    const r = readReleaseMarker(deps(bundle({ marker: JSON.stringify({ ...REL_MARKER, extra: 1, runId: undefined }) })));
    expect(r).toMatchObject({ release: true, runId: null });
  });

  const DAMAGED: Array<[string, string | null, string]> = [
    ["absent", null, "unreadable"],
    ["empty", "", "not_json"],
    ["truncated {", "{", "not_json"],
    ["an array", "[]", "not_object"],
    ["null", "null", "not_object"],
    ["a string", '"release"', "not_object"],
    ['release "true"', JSON.stringify({ ...REL_MARKER, release: "true" }), "release_not_true"],
    ["release 1", JSON.stringify({ ...REL_MARKER, release: 1 }), "release_not_true"],
    ["release false", JSON.stringify({ ...REL_MARKER, release: false }), "release_not_true"],
    ["no release key", JSON.stringify({ appId: REL_MARKER.appId, productName: "Keepr" }), "release_not_true"],
    ["productName missing", JSON.stringify({ release: true, appId: REL_MARKER.appId }), "product_name"],
    ["productName not a string", JSON.stringify({ ...REL_MARKER, productName: ["Keepr"] }), "product_name"],
    ["productName 'Keepr QA' in a Keepr bundle", JSON.stringify({ ...REL_MARKER, productName: "Keepr QA" }), "product_name"],
    ["productName 'keepr' (the app name, not the product name)", JSON.stringify({ ...REL_MARKER, productName: "keepr" }), "product_name"],
    ["appId of the QA build in a release bundle", JSON.stringify({ ...REL_MARKER, appId: "com.keeprcompliance.keepr.qa" }), "app_id"],
    ["appId missing", JSON.stringify({ release: true, productName: "Keepr" }), "app_id"],
    ["appId not a string", JSON.stringify({ ...REL_MARKER, appId: 7 }), "app_id"],
  ];
  it.each(DAMAGED)("not a release: marker %s", (_label, marker, reason) => {
    expect(readReleaseMarker(deps(bundle({ marker })))).toEqual({ release: false, reason });
  });

  it("not a release: a directory where the marker should be", () => {
    expect(readReleaseMarker(deps(bundle({ markerDir: true })))).toEqual({ release: false, reason: "unreadable" });
  });

  const PLISTS: Array<[string, string | Buffer | null]> = [
    ["absent", null],
    ["binary (bplist00)", Buffer.concat([Buffer.from("bplist00"), Buffer.from([0xd1, 0x01, 0x02, 0x5f, 0x10])])],
    ["no CFBundleIdentifier", REL_PLIST.replace("<key>CFBundleIdentifier</key>", "<key>CFBundleName</key>")],
    ["two CFBundleIdentifier matches", REL_PLIST.replace("</dict>", "<key>CFBundleIdentifier</key><string>com.keeprcompliance.keepr</string></dict>")],
  ];
  it.each(PLISTS)("not a release: Info.plist %s", (_label, plist) => {
    expect(readReleaseMarker(deps(bundle({ plist })))).toEqual({ release: false, reason: "info_plist" });
  });

  it("not a release: a bare Electron bundle (com.github.Electron) with a copied release marker", () => {
    const plist = REL_PLIST.replace("com.keeprcompliance.keepr</string>", "com.github.Electron</string>");
    expect(readReleaseMarker(deps(bundle({ plist })))).toEqual({ release: false, reason: "app_id" });
  });

  it("off macOS and unpackaged: no file is read at all", () => {
    const readText = jest.fn(() => {
      throw new Error("must not read");
    });
    expect(readReleaseMarker(deps(bundle(), { platform: "win32", readText }))).toEqual({ release: false, reason: "not_mac" });
    expect(readReleaseMarker(deps(bundle(), { isPackaged: false, readText }))).toEqual({ release: false, reason: "not_packaged" });
    expect(readText).not.toHaveBeenCalled();
  });

  it("never throws, whatever readText does", () => {
    const r = readReleaseMarker(
      deps("/nowhere", {
        readText: () => {
          throw Object.assign(new Error("EACCES"), { code: "EACCES" });
        },
      }),
    );
    expect(r).toEqual({ release: false, reason: "unreadable" });
  });
});

describe("the Info.plist rule", () => {
  it("one match on the transcribed release plist; null on zero and on two", () => {
    expect(bundleIdFromInfoPlist(REL_PLIST)).toBe("com.keeprcompliance.keepr");
    expect(bundleIdFromInfoPlist("<plist/>")).toBeNull();
    expect(bundleIdFromInfoPlist(REL_PLIST + REL_PLIST)).toBeNull();
  });

  it("parity: scripts/ci/check-qa-identity-build.mjs applies the same pattern to the QA bundle", () => {
    const mjs = fs.readFileSync(path.resolve(__dirname, "../../../../scripts/ci/check-qa-identity-build.mjs"), "utf8");
    const m = /export const BUNDLE_ID_PATTERN_SOURCE = (".*");/.exec(mjs);
    expect(m).not.toBeNull();
    expect(JSON.parse(m![1])).toBe(BUNDLE_ID_PATTERN_SOURCE);
  });
});
