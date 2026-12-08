/**
 * BACKLOG-4274 P5c: electron-builder configuration for the QA-identity build.
 *
 * Used only by .github/workflows/qa-identity-build.yml:
 *   npx electron-builder --config electron-builder.qa.cjs --mac --publish never
 *
 * A --config file REPLACES package.json "build"; it is not merged over it. So this
 * file starts from a copy of package.json "build" and assigns only the keys listed
 * below. Everything else (afterPack, afterSign, extraResources, directories,
 * files, asar, mac signing settings, protocols) is inherited by construction.
 * scripts/__tests__/qaIdentityBuild-4274.test.ts resolves both configurations with
 * electron-builder's own loader and asserts they differ in exactly that key list.
 *
 * The URL scheme is deliberately NOT changed: the QA build registers keepr://.
 */
const base = require("./package.json").build;

// The only top-level keys this file changes: appId, productName, extraMetadata,
// publish, mac (inside "mac", only "target").
// A deep copy (package.json is plain JSON), so package.json's own object is untouched.
const qa = JSON.parse(JSON.stringify(base));

qa.appId = "com.keeprcompliance.keepr.qa";
qa.productName = "Keepr QA";
// The packed package.json "name" decides the data folder, the log folder and the
// keychain item name at run time, before any app code runs.
qa.extraMetadata = { name: "keepr-qa" };
// No update feed: no app-update.yml is written.
qa.publish = null;
// Apple silicon only.
qa.mac.target = [
  { target: "dmg", arch: ["arm64"] },
  { target: "zip", arch: ["arm64"] },
];

module.exports = qa;
