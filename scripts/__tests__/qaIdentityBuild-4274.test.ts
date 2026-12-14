/**
 * @jest-environment node
 */

/**
 * BACKLOG-4274 P5c: the QA-identity build.
 *
 *   C-QA-1  .github/workflows/qa-identity-build.yml cannot publish: an allow-list of
 *           triggers, permissions, secrets, variables, actions, commands and repo scripts;
 *           one packager call with --publish never and the QA config; one job on the
 *           pinned macOS label. Every rule has a mutation below that must turn it red.
 *   C-QA-2  scripts/ci/check-qa-identity-build.mjs --bundle refuses a bundle that reads
 *           production (Resources/.env.production, every Resources file incl. app.asar).
 *   C-QA-3  electron-builder.qa.cjs, resolved by electron-builder's own loader, differs
 *           from package.json "build" in exactly the QA key list; the after-pack hook,
 *           notarisation hook, output folder and extra resources are inherited.
 *   C-QA-4  the QA identity: bundle id, product name, packed name, no update feed, arm64.
 *   C-QA-5  the QA build keeps the keepr URL scheme, in the config and in the bundle.
 *   C-QA-6  the workflow's QA marker step writes the QA identity read from the .cjs and
 *           this run's id; it fails with no file when GITHUB_RUN_ID is missing.
 *   SETTINGS  --settings refuses empty or production values before anything is signed;
 *           --write-env writes the QA env file; --settings-live needs HTTP 200.
 *
 * Nothing here packages, signs or reaches the network (the live check runs against a
 * loopback server).
 */

import { execFile, spawnSync } from "child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "fs";
import http from "http";
import os from "os";
import path from "path";
import { promisify } from "util";

const REPO = path.resolve(__dirname, "../..");
const WORKFLOW = path.join(REPO, ".github/workflows/qa-identity-build.yml");
const RELEASE = path.join(REPO, ".github/workflows/release.yml");
const SCRIPT = path.join(REPO, "scripts/ci/check-qa-identity-build.mjs");
const QA_CJS = path.join(REPO, "electron-builder.qa.cjs");
const MARKER = "build-info.json";
const MARKER_STEP = "Write QA release marker (BACKLOG-4274)";
const APP = "release/mac-arm64/Keepr QA.app";

// eslint-disable-next-line @typescript-eslint/no-var-requires
const pkg = require(path.join(REPO, "package.json"));
// eslint-disable-next-line @typescript-eslint/no-var-requires
const qaConfig = require(QA_CJS);
const RUNNER = JSON.parse(readFileSync(path.join(REPO, ".github/macos-runner.json"), "utf8"));

/** Public: the production ref is in the tracked .env.production. */
const PROD_REF = "nercleijfrxqcvfjskbc";
/** Invented. */
const TEST_REF = "qatestqatestqatestqa";
const OTHER_REF = "otherprojectotherpro";

const temps: string[] = [];
const tmp = (prefix: string) => {
  const d = mkdtempSync(path.join(os.tmpdir(), prefix));
  temps.push(d);
  return d;
};
afterAll(() => temps.forEach((d) => rmSync(d, { recursive: true, force: true })));

const workflowText = () => readFileSync(WORKFLOW, "utf8").replace(/\r\n/g, "\n");

/** Comment lines dropped, so an explanation never counts. */
function code(text: string): string {
  return text
    .split("\n")
    .filter((l) => !l.trimStart().startsWith("#"))
    .join("\n");
}

// ---------------------------------------------------------------------------
// C-QA-1: the allow-list
// ---------------------------------------------------------------------------

const ALLOWED_SECRETS = new Set([
  // signing and notarisation (as release.yml)
  "MACOS_CERTIFICATE",
  "MACOS_CERTIFICATE_PASSWORD",
  "APPLE_ID",
  "APPLE_APP_SPECIFIC_PASSWORD",
  "APPLE_TEAM_ID",
  // the test database
  "QA_SUPABASE_URL",
  "QA_SUPABASE_ANON_KEY",
  // mailbox sign-in client ids (as release.yml)
  "GOOGLE_CLIENT_ID",
  "GOOGLE_CLIENT_SECRET",
  "MICROSOFT_CLIENT_ID",
  "MICROSOFT_TENANT_ID",
]);
const ALLOWED_VARS = new Set(["QA_BROKER_PORTAL_URL"]);
const ALLOWED_USES = new Set([
  "actions/checkout@de0fac2e4500dabe0009e67214ff5f5447ce83dd",
  "actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020",
  "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
]);
const ALLOWED_SCRIPTS = new Set([
  "scripts/ci/check-qa-identity-build.mjs",
  "scripts/ci/check-macos-runner.mjs",
  "scripts/ci/ensure-electron-dist.js",
  "scripts/ci/check-offline-pass-keys.mjs",
  "scripts/ci/check-package-sanity.mjs",
  "scripts/ci/check-packaged-notices.mjs",
  "scripts/ci/check-packaged-secrets.mjs",
]);
const PACKAGER_LINE = "run: npx electron-builder --config electron-builder.qa.cjs --mac --publish never";

/** The text under a top-level `jobs:` line, up to the next top-level key. */
function jobsBlock(t: string): string | null {
  const at = t.indexOf("\njobs:\n");
  if (at === -1) return null;
  const rest = t.slice(at + 7);
  const next = rest.search(/^\S/m);
  return next === -1 ? rest : rest.slice(0, next);
}

function jobNames(t: string): string[] {
  const block = jobsBlock(t);
  return block === null ? [] : [...block.matchAll(/^ {2}([A-Za-z0-9_-]+):\s*$/gm)].map((m) => m[1]);
}

function stepNames(t: string): string[] {
  return [...t.matchAll(/^ {6}- name: (.+)$/gm)].map((m) => m[1].trim());
}

/** Every rule C-QA-1 enforces. Returns the broken rules; [] = the file cannot publish. */
function checkWorkflow(text: string): string[] {
  const t = code(text.replace(/\r\n/g, "\n"));
  const errs: string[] = [];

  // Trigger and token permissions.
  const on = t.match(/^on:\n((?: {2}.*\n)+)/m);
  if (!on || on[1].trim() !== "workflow_dispatch:") errs.push("trigger is not exactly workflow_dispatch (no inputs)");
  if (/^on:[ \t]*\S/m.test(t)) errs.push("trigger given inline");
  if (!/^permissions:\n {2}contents: read\n(?! {2})/m.test(t)) errs.push("top-level permissions are not exactly contents: read");
  if (/^ {4,}permissions:/m.test(t)) errs.push("job- or step-level permissions present");

  // Secrets: every mention must be exactly secrets.<ALLOWED>. Catches secrets['X'],
  // toJSON(secrets) and secrets: inherit.
  for (const m of t.matchAll(/(?<![\w./-])secrets\b(\.[A-Za-z0-9_]+)?/g)) {
    const name = m[1] ? m[1].slice(1) : null;
    if (!name || !ALLOWED_SECRETS.has(name)) errs.push(`secret reference not allowed: ${m[0]}`);
  }
  for (const m of t.matchAll(/(?<![\w./-])vars\b(\.[A-Za-z0-9_]+)?/g)) {
    const name = m[1] ? m[1].slice(1) : null;
    if (!name || !ALLOWED_VARS.has(name)) errs.push(`variable reference not allowed: ${m[0]}`);
  }
  if (/\bgithub\.token\b|GITHUB_TOKEN|GH_TOKEN|\bCSC_LINK\b|SENTRY_/.test(t)) errs.push("token, CSC_LINK or Sentry name present");

  // Structure: one job, no environment, no reusable workflow, pinned runner.
  const jobs = jobNames(t);
  // R1: every two-space line under jobs: is a bare job name (nothing after the colon).
  for (const m of (jobsBlock(t) ?? "").matchAll(/^ {2}(?! )(.*)$/gm)) {
    if (!/^[A-Za-z0-9_-]+:$/.test(m[1])) errs.push(`job line is not a bare job name: ${m[1]}`);
  }
  if (jobs.length !== 1) errs.push(`expected exactly one job, found ${jobs.length}`);
  if (/^\s*environment:/m.test(t)) errs.push("environment: present");
  if (/^ {4}uses:/m.test(t)) errs.push("job-level uses: (reusable workflow) present");
  if (/^ {4}(continue-on-error|if):/m.test(t)) errs.push("job-level if/continue-on-error present");
  if (/^\s*continue-on-error:/m.test(t)) errs.push("continue-on-error present");
  const runsOn = [...t.matchAll(/^\s*runs-on:\s*(.+?)\s*$/gm)].map((m) => m[1].replace(/^["']|["']$/g, ""));
  if (runsOn.length !== 1 || runsOn[0] !== RUNNER.label) errs.push(`runs-on is not exactly ${RUNNER.label}`);
  if (/^ {4}strategy:/m.test(t)) errs.push("matrix strategy present");

  // R2: no one-line (flow) mapping or sequence values. R3: no anchors, aliases or merge keys.
  if (/:[ \t]*[[{]|^[ \t]*(?:-[ \t]+)?[[{]/m.test(t)) errs.push("flow-style mapping or sequence present");
  if (/(?:^|[:,-])[ \t]*[&*][A-Za-z_][\w-]*/m.test(t) || /^[ \t]*(?:-[ \t]+)?<<[ \t]*:/m.test(t)) errs.push("YAML anchor, alias or merge key present");

  // Actions: pinned set only.
  for (const m of t.matchAll(/uses:\s*([^\s#]+)/g)) {
    if (!ALLOWED_USES.has(m[1])) errs.push(`action not allowed: ${m[1]}`);
  }

  // Packager: exactly one invocation, exactly the QA config and --publish never.
  const builderCalls = [...t.matchAll(/electron-builder(?![.-])/g)].length;
  if (builderCalls !== 1) errs.push(`expected exactly one electron-builder invocation, found ${builderCalls}`);
  if (t.split("\n").filter((l) => l.trim() === PACKAGER_LINE).length !== 1) errs.push("packager line is not exactly the QA command");
  if (/app-builder|node_modules\/\.bin|electron-forge/.test(t)) errs.push("indirect packager call");
  for (const m of t.matchAll(/\bnpx\b[^\n]*/g)) {
    if (`run: ${m[0]}` !== PACKAGER_LINE) errs.push(`npx call not allowed: ${m[0].trim()}`);
  }
  for (const m of t.matchAll(/\bnpm\b([^\n]*)/g)) {
    const rest = m[1].trim();
    if (rest !== "install" && rest !== "run build") errs.push(`npm call not allowed: npm ${rest}`);
  }

  // Repo scripts: every node invocation and every scripts/ path is on the fixed list.
  for (const m of t.matchAll(/\bscripts\/[A-Za-z0-9_./-]+/g)) {
    if (!ALLOWED_SCRIPTS.has(m[0])) errs.push(`repo script not allowed: ${m[0]}`);
  }
  for (const m of t.matchAll(/\bnode\s+(\S+)/g)) {
    if (m[1] === "{0}") continue;
    if (!ALLOWED_SCRIPTS.has(m[1])) errs.push(`node call not allowed: node ${m[1]}`);
  }
  const nodeShells = [...t.matchAll(/^\s*shell:\s*(.+)$/gm)].map((m) => m[1].trim());
  if (nodeShells.length !== 1 || nodeShells[0] !== "node {0}") errs.push("expected exactly one shell: node {0} step (the marker)");

  // Anything that reaches a feed or a release.
  if (/(^|[\s;|&("'])gh\s/m.test(t)) errs.push("gh command present");
  if (/\b(curl|wget)\b/.test(t)) errs.push("curl/wget present");
  if (/keepr-releases|keepr-feed|publish-feed|SCRATCH_FEED|feed-preflight|KEEPR_QA_BUILD|latest-mac\.yml|\.blockmap/.test(t)) {
    errs.push("feed, update-metadata or QA-fuse name present");
  }
  if (/\bKeepr\.app\b/.test(t)) errs.push("production app path Keepr.app present");

  // One artifact, kept 7 days.
  const uploads = [...t.matchAll(/uses:\s*actions\/upload-artifact@/g)].length;
  if (uploads !== 1) errs.push(`expected exactly one artifact upload, found ${uploads}`);
  if (!/^\s*retention-days: 7$/m.test(t)) errs.push("artifact retention is not 7 days");
  if (!/^\s*name: keepr-qa-macos$/m.test(t)) errs.push("artifact is not named keepr-qa-macos");

  // Step order: refuse missing settings before install and signing; env file after the build;
  // marker before packaging; bundle check after packaging and before the upload.
  const names = stepNames(t);
  const at = (n: string) => names.indexOf(n);
  const order = [
    "Refuse to start without the QA database settings",
    "Install dependencies",
    "Build application",
    "Import Apple Certificate",
    "Write QA environment file",
    MARKER_STEP,
    "Package, sign and notarise (QA identity, never published)",
    "Verify the QA bundle",
    "Upload the QA build",
  ];
  const idx = order.map(at);
  if (idx.some((i) => i === -1)) errs.push(`missing step(s): ${order.filter((_, k) => idx[k] === -1).join(", ")}`);
  else if (idx.some((i, k) => k > 0 && i <= idx[k - 1])) errs.push("steps out of order");
  if (names.filter((n) => n === MARKER_STEP).length !== 1) errs.push("marker step is not present exactly once");
  return errs;
}

describe("BACKLOG-4274 P5c QA-identity build", () => {
  describe("C-QA-1: the workflow cannot publish", () => {
    it("the workflow passes every rule", () => {
      expect(checkWorkflow(workflowText())).toEqual([]);
    });

    it("release.yml (a publishing workflow) fails it", () => {
      expect(checkWorkflow(readFileSync(RELEASE, "utf8")).length).toBeGreaterThan(5);
    });

    it("runs-on is the label in .github/macos-runner.json, and check-macos-runner accepts the file", () => {
      expect(code(workflowText())).toMatch(new RegExp(`^ {4}runs-on: ${RUNNER.label}$`, "m"));
      const r = spawnSync(process.execPath, [path.join(REPO, "scripts/ci/check-macos-runner.mjs"), "--workflows", "--workflow", WORKFLOW], {
        encoding: "utf8",
      });
      expect(r.stdout).toMatch(new RegExp(`OK — 1 macOS runs-on use ${RUNNER.label}`));
      expect(r.status).toBe(0);
    });

    const UPLOAD = "      - name: Upload the QA build\n";
    const extraStep = (body: string) => `      - name: Extra\n${body}${UPLOAD}`;
    // [label, find, replace]: each mutation must change the text and must break a rule.
    const MUTATIONS: Array<[string, string, string]> = [
      ["a gh release upload step", UPLOAD, extraStep("        run: gh release upload v1 release/x.zip\n")],
      ["--publish always", PACKAGER_LINE, PACKAGER_LINE.replace("--publish never", "--publish always")],
      ["-p always after --publish never", PACKAGER_LINE, `${PACKAGER_LINE} -p always`],
      ["secrets.PUBLIC_RELEASE_TOKEN", "QA_SUPABASE_URL: ${{ secrets.QA_SUPABASE_URL }}\n        run: node scripts/ci/check-qa-identity-build.mjs --bundle", "QA_SUPABASE_URL: ${{ secrets.QA_SUPABASE_URL }}\n          T: ${{ secrets.PUBLIC_RELEASE_TOKEN }}\n        run: node scripts/ci/check-qa-identity-build.mjs --bundle"],
      ["secrets['PUBLIC_RELEASE_TOKEN'] (bracket form)", "APPLE_TEAM_ID: ${{ secrets.APPLE_TEAM_ID }}", "APPLE_TEAM_ID: ${{ secrets.APPLE_TEAM_ID }}\n          T: ${{ secrets['PUBLIC_RELEASE_TOKEN'] }}"],
      ["toJSON(secrets)", "APPLE_TEAM_ID: ${{ secrets.APPLE_TEAM_ID }}", "APPLE_TEAM_ID: ${{ secrets.APPLE_TEAM_ID }}\n          ALL: ${{ toJSON(secrets) }}"],
      ["SENTRY_AUTH_TOKEN passed", "APPLE_TEAM_ID: ${{ secrets.APPLE_TEAM_ID }}", "APPLE_TEAM_ID: ${{ secrets.APPLE_TEAM_ID }}\n          SENTRY_AUTH_TOKEN: ${{ secrets.SENTRY_AUTH_TOKEN }}"],
      ["GH_TOKEN from github.token", "APPLE_TEAM_ID: ${{ secrets.APPLE_TEAM_ID }}", "APPLE_TEAM_ID: ${{ secrets.APPLE_TEAM_ID }}\n          GH_TOKEN: ${{ github.token }}"],
      ["production database secret", "QA_SUPABASE_URL: ${{ secrets.QA_SUPABASE_URL }}\n        run: node scripts/ci/check-qa-identity-build.mjs --bundle", "QA_SUPABASE_URL: ${{ secrets.SUPABASE_URL }}\n        run: node scripts/ci/check-qa-identity-build.mjs --bundle"],
      ["another variable", "${{ vars.QA_BROKER_PORTAL_URL }}\n        run: node scripts/ci/check-qa-identity-build.mjs --settings\n", "${{ vars.SCRATCH_REPO }}\n        run: node scripts/ci/check-qa-identity-build.mjs --settings\n"],
      ["packaging through npm run package", PACKAGER_LINE, "run: npm run package"],
      ["packaging through npm run package:qa", PACKAGER_LINE, "run: npm run package:qa"],
      ["an extra npm run package step", UPLOAD, extraStep("        run: npm run package\n")],
      ["a second packager call through another runner", UPLOAD, extraStep("        run: pnpm exec electron-builder --mac\n")],
      ["a second electron-builder invocation", UPLOAD, extraStep("        run: npx electron-builder --config electron-builder.qa.cjs --mac --publish never\n")],
      ["--config dropped (production identity)", PACKAGER_LINE, PACKAGER_LINE.replace("--config electron-builder.qa.cjs ", "")],
      ["packager via node_modules/.bin", PACKAGER_LINE, "run: node_modules/.bin/electron-builder --config electron-builder.qa.cjs --mac --publish never"],
      ["a repo script outside the list", UPLOAD, extraStep("        run: node scripts/qa/harness/run.js\n")],
      ["node -e", UPLOAD, extraStep("        run: node -e \"1\"\n")],
      ["an unpinned action", "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02", "actions/upload-artifact@v4"],
      ["KEEPR_QA_BUILD=1", PACKAGER_LINE, "run: KEEPR_QA_BUILD=1 npx electron-builder --config electron-builder.qa.cjs --mac --publish never"],
      ["permissions contents: write", "  contents: read\n", "  contents: write\n"],
      ["job-level permissions", "    timeout-minutes: 60\n", "    timeout-minutes: 60\n    permissions:\n      contents: write\n"],
      ["a push trigger", "on:\n  workflow_dispatch:\n", "on:\n  workflow_dispatch:\n  push:\n    branches: [main]\n"],
      ["environment:", "    timeout-minutes: 60\n", "    timeout-minutes: 60\n    environment: feed-beta\n"],
      ["secrets: inherit", "    timeout-minutes: 60\n", "    timeout-minutes: 60\n    secrets: inherit\n"],
      ["a job-level uses: (reusable workflow)", "jobs:\n", "jobs:\n  feed:\n    uses: ./.github/workflows/release.yml\n"],
      ["a second job written in one-line style", "          retention-days: 7\n", "          retention-days: 7\n  extra: {runs-on: ubuntu-latest, steps: [{run: \"gh api user\"}]}\n"],
      ["a quoted gh command in a step", UPLOAD, extraStep("        run: \"gh api user\"\n")],
      ["a job line with a value after the colon", "jobs:\n", "jobs:\n  extra: other\n"],
      ["a YAML anchor", "    timeout-minutes: 60\n", "    timeout-minutes: &t 60\n"],
      ["a YAML alias", "    timeout-minutes: 60\n", "    timeout-minutes: 60\n    spare: *t\n"],
      ["a YAML merge key", "    timeout-minutes: 60\n", "    timeout-minutes: 60\n    <<: t\n"],
      ["a flow-style sequence value", "    timeout-minutes: 60\n", "    timeout-minutes: 60\n    spare: [a, b]\n"],
      ["a second job", "jobs:\n", "jobs:\n  other:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo\n"],
      ["the Keepr.app literal", `"${APP}"\n\n      - name: Verify the package ships`, `"${APP}" release/mac/Keepr.app\n\n      - name: Verify the package ships`],
      ["runs-on not the recorded label", "    runs-on: macos-26\n", "    runs-on: macos-15\n"],
      ["runs-on macos-latest", "    runs-on: macos-26\n", "    runs-on: macos-latest\n"],
      ["continue-on-error on the bundle check", "      - name: Verify the QA bundle\n", "      - name: Verify the QA bundle\n        continue-on-error: true\n"],
      ["settings check moved after signing", "      - name: Refuse to start without the QA database settings\n", "      - name: Refuse to start without the QA database settings (late)\n"],
      ["marker step removed", `      - name: ${MARKER_STEP}\n`, "      - name: Write marker\n"],
      ["retention 30 days", "retention-days: 7", "retention-days: 30"],
      ["update metadata uploaded", "            release/*.zip\n", "            release/*.zip\n            release/latest-mac.yml\n"],
      ["curl upload", UPLOAD, extraStep("        run: curl -T release/x.zip https://example.invalid\n")],
    ];

    it.each(MUTATIONS)("goes red on: %s", (_label, find, replace) => {
      const base = workflowText();
      expect(base.split(find)).toHaveLength(2); // the mutation applies exactly once
      const mutated = base.replace(find, replace);
      expect(mutated).not.toBe(base);
      expect(checkWorkflow(mutated)).not.toEqual([]);
    });
  });

  // -------------------------------------------------------------------------
  // C-QA-3 / C-QA-4 / C-QA-5: the configuration
  // -------------------------------------------------------------------------
  describe("C-QA-3/4/5: electron-builder.qa.cjs, resolved by electron-builder's own loader", () => {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const { getConfig, validateConfiguration } = require("app-builder-lib/out/util/config/config");
    const QA_KEYS = ["appId", "extraMetadata", "mac", "productName", "publish"];
    const differs = (a: Record<string, unknown>, b: Record<string, unknown>) =>
      Object.keys({ ...a, ...b })
        .filter((k) => JSON.stringify(a[k]) !== JSON.stringify(b[k]))
        .sort();
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    type Cfg = any;
    const resolve = (configPath: string | null): Promise<Cfg> => getConfig(REPO, configPath, null);
    let base: Cfg;
    let qa: Cfg;
    beforeAll(async () => {
      base = await resolve(null);
      qa = await resolve(QA_CJS);
    });

    /** A variant .cjs in a temp dir, resolved the same way. Reads package.json from disk. */
    async function variant(body: string): Promise<Cfg> {
      const file = path.join(tmp("qa-cjs-"), "variant.cjs");
      const read = `JSON.parse(require("fs").readFileSync(${JSON.stringify(path.join(REPO, "package.json"))}, "utf8")).build`;
      writeFileSync(file, `const base = ${read};\n${body}\n`);
      return resolve(file);
    }

    it("C-QA-3: differs from package.json build in exactly the QA keys, and inside mac only in target", () => {
      expect(differs(base, qa)).toEqual(QA_KEYS);
      expect(differs(base.mac, qa.mac)).toEqual(["target"]);
    });

    it("C-QA-3: after-pack hook, notarisation hook, output folder, files and extra resources are inherited", () => {
      expect(qa.afterPack).toBe("scripts/afterPack.js");
      expect(qa.afterSign).toBe("scripts/notarize.js");
      expect(qa.directories).toEqual({ buildResources: "build", output: "release" });
      expect(qa.files).toEqual(base.files);
      expect(qa.asar).toBe(true);
      expect(qa.extraResources).toEqual(base.extraResources);
      expect(qa.extraResources).toContainEqual({ from: MARKER, to: MARKER });
      // The loader normalises a bare string entry to {filter: [...]}.
      expect(qa.extraResources).toContainEqual({ filter: [".env.production"] });
      expect(qa.mac.hardenedRuntime).toBe(true);
      expect(qa.mac.entitlements).toBe(base.mac.entitlements);
    });

    it("C-QA-3: electron-builder's schema accepts the QA config", async () => {
      await expect(validateConfiguration(qa, { isEnabled: false, add: () => undefined })).resolves.toBeUndefined();
    });

    it("C-QA-3: check-package-sanity --config accepts {build: qa}", () => {
      const file = path.join(tmp("qa-sanity-"), "qa-build.json");
      writeFileSync(file, JSON.stringify({ build: qa }));
      const r = spawnSync(process.execPath, [path.join(REPO, "scripts/ci/check-package-sanity.mjs"), "--config", file], { encoding: "utf8" });
      expect(r.stdout).toContain('keeps the packager\'s output ("release/")');
      expect(r.status).toBe(0);
    });

    it.each([
      ["a hand-written subset that drops afterPack", "const qa = { ...base, appId: 'x.qa', productName: 'Keepr QA', extraMetadata: { name: 'keepr-qa' }, publish: null, mac: { ...base.mac, target: [] } };\ndelete qa.afterPack;\nmodule.exports = qa;"],
      ["directories dropped", "const qa = structuredClone(base);\nObject.assign(qa, { appId: 'x.qa', productName: 'Keepr QA', extraMetadata: { name: 'keepr-qa' }, publish: null });\nqa.mac.target = [];\ndelete qa.directories;\nmodule.exports = qa;"],
      ["protocols changed", "const qa = structuredClone(base);\nObject.assign(qa, { appId: 'x.qa', productName: 'Keepr QA', extraMetadata: { name: 'keepr-qa' }, publish: null });\nqa.mac.target = [];\nqa.protocols = [{ name: 'Keepr QA', schemes: ['keepr-qa'] }];\nmodule.exports = qa;"],
      ["a mac key other than target changed", "const qa = structuredClone(base);\nObject.assign(qa, { appId: 'x.qa', productName: 'Keepr QA', extraMetadata: { name: 'keepr-qa' }, publish: null });\nqa.mac.target = [];\nqa.mac.hardenedRuntime = false;\nmodule.exports = qa;"],
    ])("C-QA-3 goes red on a variant: %s", async (_label, body) => {
      const v = await variant(body);
      const sameKeys = JSON.stringify(differs(base, v)) === JSON.stringify(QA_KEYS);
      const sameMac = JSON.stringify(differs(base.mac, v.mac)) === JSON.stringify(["target"]);
      expect(sameKeys && sameMac).toBe(false);
    });

    it("C-QA-4: the QA identity (own bundle id, product name, packed name; no update feed; arm64 only)", () => {
      expect(qa.appId).toBe("com.keeprcompliance.keepr.qa");
      expect(qa.appId).not.toBe(base.appId);
      expect(qa.productName).toBe("Keepr QA");
      expect(qa.extraMetadata).toEqual({ name: "keepr-qa" });
      expect(qa.extraMetadata.name).not.toBe(pkg.name);
      expect(qa.publish).toBeNull();
      expect(qa.mac.target).toEqual([
        { target: "dmg", arch: ["arm64"] },
        { target: "zip", arch: ["arm64"] },
      ]);
      // The file itself carries the same values the loader returned.
      expect(qaConfig.appId).toBe(qa.appId);
      expect(qaConfig.productName).toBe(qa.productName);
    });

    it("C-QA-4: package.json build is unchanged by loading the QA config", () => {
      expect(base.appId).toBe("com.keeprcompliance.keepr");
      expect(base.productName).toBe("Keepr");
      expect(base.publish).toEqual(pkg.build.publish);
      expect(pkg.build.extraMetadata).toBeUndefined();
    });

    it("C-QA-5: the QA build keeps the keepr URL scheme (only keepr)", () => {
      expect(qa.protocols).toEqual(base.protocols);
      expect(qa.protocols.flatMap((p: { schemes: string[] }) => p.schemes)).toEqual(["keepr"]);
    });
  });

  // -------------------------------------------------------------------------
  // C-QA-6: the marker step
  // -------------------------------------------------------------------------
  describe("C-QA-6: the QA marker step", () => {
    function markerScript(): string {
      const text = workflowText();
      const start = text.indexOf(`      - name: ${MARKER_STEP}\n`);
      expect(start).toBeGreaterThan(-1);
      const rest = text.slice(start + 1);
      const end = rest.indexOf("\n      - name: ");
      const body = rest.slice(0, end);
      expect(code(body)).not.toMatch(/^\s*(if|continue-on-error|working-directory):/m);
      expect(body).toMatch(/^\s*shell: node \{0\}$/m);
      const lines = body.split("\n");
      const at = lines.findIndex((l) => l.trim() === "run: |");
      expect(at).toBeGreaterThan(-1);
      const out: string[] = [];
      for (const line of lines.slice(at + 1)) {
        if (line.length > 0 && !line.startsWith("          ")) break;
        out.push(line.slice(10));
      }
      return out.join("\n");
    }

    /** As the runner does for `shell: node {0}`: script in a temp file, cwd = checkout. */
    function runStep(runId: string | undefined) {
      const cwd = tmp("qa-marker-cwd-");
      const scriptDir = tmp("qa-marker-script-");
      writeFileSync(path.join(cwd, "package.json"), readFileSync(path.join(REPO, "package.json")));
      writeFileSync(path.join(cwd, "electron-builder.qa.cjs"), readFileSync(QA_CJS));
      const script = path.join(scriptDir, "step");
      writeFileSync(script, markerScript());
      const env: NodeJS.ProcessEnv = { ...process.env };
      delete env.GITHUB_RUN_ID;
      if (runId !== undefined) env.GITHUB_RUN_ID = runId;
      return { cwd, r: spawnSync(process.execPath, [script], { cwd, env, encoding: "utf8" }) };
    }

    it("writes exactly {release: true, appId, productName, runId} with the QA identity", () => {
      const { cwd, r } = runStep("515151");
      expect(r.stderr).toBe("");
      expect(r.status).toBe(0);
      const written = JSON.parse(readFileSync(path.join(cwd, MARKER), "utf8"));
      expect(written).toStrictEqual({
        release: true,
        appId: "com.keeprcompliance.keepr.qa",
        productName: "Keepr QA",
        runId: "515151",
      });
      expect(Object.keys(written)).toEqual(["release", "appId", "productName", "runId"]);
    });

    it("fails and writes nothing when GITHUB_RUN_ID is missing", () => {
      const { cwd, r } = runStep(undefined);
      expect(r.status).not.toBe(0);
      expect(existsSync(path.join(cwd, MARKER))).toBe(false);
    });

    it("the after-pack guard accepts this run's QA marker and refuses another run's", () => {
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      const guard = require(path.join(REPO, "scripts/release/markerGuard"));
      const { cwd } = runStep("515151");
      const text = readFileSync(path.join(cwd, MARKER), "utf8");
      expect(guard.checkReleaseMarker(text, "515151")).toEqual({ ok: true });
      expect(guard.checkReleaseMarker(text, "515152").ok).toBe(false);
    });
  });

  // -------------------------------------------------------------------------
  // SETTINGS: refuse before anything is signed
  // -------------------------------------------------------------------------
  const jwt = (claims: Record<string, unknown>) =>
    ["e30", Buffer.from(JSON.stringify(claims)).toString("base64url"), "sig"].join(".");
  const GOOD = {
    QA_SUPABASE_URL: `https://${TEST_REF}.supabase.co`,
    QA_SUPABASE_ANON_KEY: jwt({ iss: "supabase", ref: TEST_REF, role: "anon" }),
    QA_BROKER_PORTAL_URL: "https://portal-git-int-qa.example.vercel.app",
  };
  const cleanEnv = (over: Record<string, string | undefined>): NodeJS.ProcessEnv => {
    const env: NodeJS.ProcessEnv = { ...process.env };
    for (const k of ["QA_SUPABASE_URL", "QA_SUPABASE_ANON_KEY", "QA_BROKER_PORTAL_URL", "GITHUB_RUN_ID"]) delete env[k];
    for (const [k, v] of Object.entries(over)) if (v !== undefined) env[k] = v;
    return env;
  };
  const cli = (args: string[], over: Record<string, string | undefined>, cwd = REPO) =>
    spawnSync(process.execPath, [SCRIPT, ...args], { cwd, env: cleanEnv(over), encoding: "utf8" });

  describe("SETTINGS: --settings refuses empty or production values", () => {
    it("accepts the test project, its anon key and a non-production portal", () => {
      const r = cli(["--settings"], GOOD);
      expect(r.stdout).toContain("--settings: OK");
      expect(r.status).toBe(0);
    });

    it.each(["QA_SUPABASE_URL", "QA_SUPABASE_ANON_KEY", "QA_BROKER_PORTAL_URL"])("fails with a clear message when %s is empty", (name) => {
      for (const value of [undefined, "", "  "]) {
        const r = cli(["--settings"], { ...GOOD, [name]: value });
        expect({ value, status: r.status }).toEqual({ value, status: 1 });
        expect(r.stdout).toContain(`${name} is empty or not set`);
      }
    });

    it.each([
      ["the production project", { QA_SUPABASE_URL: `https://${PROD_REF}.supabase.co`, QA_SUPABASE_ANON_KEY: jwt({ ref: PROD_REF, role: "anon" }) }, "production project"],
      ["a non-Supabase address", { QA_SUPABASE_URL: "https://example.com" }, "is not a https://"],
      ["a key of another project", { QA_SUPABASE_ANON_KEY: jwt({ ref: OTHER_REF, role: "anon" }) }, "another project"],
      ["the production key with the test URL", { QA_SUPABASE_ANON_KEY: jwt({ ref: PROD_REF, role: "anon" }) }, "another project"],
      ["a service-role key", { QA_SUPABASE_ANON_KEY: jwt({ ref: TEST_REF, role: "service_role" }) }, "not an anon-role key"],
      ["a secret key", { QA_SUPABASE_ANON_KEY: "sb_secret_x" }, "secret key"],
      ["the production portal", { QA_BROKER_PORTAL_URL: "https://app.keeprcompliance.com" }, "production portal host"],
      ["the production apex", { QA_BROKER_PORTAL_URL: "https://keeprcompliance.com/x" }, "production portal host"],
      ["a non-https portal", { QA_BROKER_PORTAL_URL: "http://portal.example.com" }, "not an https URL"],
      ["a value with a line break", { QA_BROKER_PORTAL_URL: "https://a.example.com\nSUPABASE_URL=x" }, "line break"],
    ])("fails on %s, printing no value", (_label, over, message) => {
      const env = { ...GOOD, ...over };
      const r = cli(["--settings"], env);
      expect(r.status).toBe(1);
      expect(r.stdout).toContain(message);
      for (const v of Object.values(env)) expect(r.stdout + r.stderr).not.toContain(v.split(".")[1] ?? v);
    });
  });

  describe("SETTINGS: --write-env", () => {
    it("writes the QA env file: test project, test portal, OAuth ids, no SENTRY_DSN", () => {
      const cwd = tmp("qa-env-");
      const r = cli(["--write-env"], { ...GOOD, GOOGLE_CLIENT_ID: "g", GOOGLE_CLIENT_SECRET: "s", MICROSOFT_CLIENT_ID: "m", MICROSOFT_TENANT_ID: "t" }, cwd);
      expect(r.status).toBe(0);
      expect(readFileSync(path.join(cwd, ".env.production"), "utf8")).toBe(
        [
          `SUPABASE_URL=${GOOD.QA_SUPABASE_URL}`,
          `SUPABASE_ANON_KEY=${GOOD.QA_SUPABASE_ANON_KEY}`,
          "GOOGLE_CLIENT_ID=g",
          "GOOGLE_CLIENT_SECRET=s",
          "MICROSOFT_CLIENT_ID=m",
          "MICROSOFT_TENANT_ID=t",
          `BROKER_PORTAL_URL=${GOOD.QA_BROKER_PORTAL_URL}`,
        ].join("\n") + "\n",
      );
      expect(r.stdout).not.toContain(GOOD.QA_SUPABASE_ANON_KEY);
    });

    it("refuses and writes nothing when a QA setting is missing or production", () => {
      for (const over of [{ QA_SUPABASE_ANON_KEY: undefined }, { QA_SUPABASE_URL: `https://${PROD_REF}.supabase.co` }]) {
        const cwd = tmp("qa-env-");
        const r = cli(["--write-env"], { ...GOOD, ...over }, cwd);
        expect(r.status).toBe(1);
        expect(existsSync(path.join(cwd, ".env.production"))).toBe(false);
      }
    });
  });

  describe("SETTINGS: --settings-live (loopback server, no network)", () => {
    const execFileP = promisify(execFile);
    async function withServer(status: number, fn: (url: string, seen: string[]) => Promise<void>) {
      const seen: string[] = [];
      const server = http.createServer((req, res) => {
        seen.push(`${req.url} key=${req.headers.apikey === GOOD.QA_SUPABASE_ANON_KEY}`);
        res.statusCode = status;
        res.end("{}");
      });
      await new Promise<void>((r) => server.listen(0, "127.0.0.1", () => r()));
      const port = (server.address() as { port: number }).port;
      try {
        await fn(`http://127.0.0.1:${port}`, seen);
      } finally {
        await new Promise<void>((r) => server.close(() => r()));
      }
    }
    const live = (url: string) =>
      execFileP(process.execPath, [SCRIPT, "--settings-live"], { env: cleanEnv({ ...GOOD, QA_SUPABASE_URL: url }), encoding: "utf8" }).then(
        (r) => ({ code: 0, stdout: r.stdout }),
        (e: { code: number; stdout: string }) => ({ code: e.code, stdout: e.stdout }),
      );

    it("passes on 200 and sends the key to /auth/v1/settings", async () => {
      await withServer(200, async (url, seen) => {
        const r = await live(url);
        expect(r.stdout).toContain("auth settings status: 200");
        expect(r.code).toBe(0);
        expect(seen).toEqual(["/auth/v1/settings key=true"]);
      });
    });

    it("fails on 401 (the key does not belong to that project)", async () => {
      await withServer(401, async (url) => {
        const r = await live(url);
        expect(r.stdout).toContain("HTTP 401");
        expect(r.code).toBe(1);
      });
    });
  });

  // -------------------------------------------------------------------------
  // C-QA-2 + bundle identity: --bundle on fixture apps
  // -------------------------------------------------------------------------
  describe("C-QA-2: --bundle on a packaged app", () => {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const plist = require("plist");
    // Absolute path: jest maps "@electron/*" to the electron/ source folder.
    const ASAR_MODULE = path.join(REPO, "node_modules", "@electron", "asar");
    const RUN = "777";

    /**
     * Pack in a child process and return once it has exited. @electron/asar's createPackage
     * resolves on `out.end()` without waiting for the write stream to finish, and the
     * checker below runs under spawnSync, which blocks this process's event loop: a
     * package.json chunk still queued at that moment reaches the disk only after the
     * checker has read zeros. A child process exits only after its writes are done, as
     * the packager's process has exited before the workflow's bundle check runs.
     */
    function packAsar(src: string, dest: string): void {
      const r = spawnSync(
        process.execPath,
        ["-e", "require(process.argv[1]).createPackage(process.argv[2], process.argv[3]).catch((e) => { console.error(e); process.exit(1); })", ASAR_MODULE, src, dest],
        { encoding: "utf8" },
      );
      if (r.status !== 0) throw new Error(`asar pack failed (status ${r.status}, signal ${r.signal}, error ${r.error}): ${r.stderr}`);
    }

    interface Fixture {
      env?: Record<string, string> | null;
      envRaw?: string;
      info?: Record<string, unknown>;
      packed?: Record<string, unknown>;
      asarExtra?: string;
      marker?: Record<string, unknown> | null;
      appUpdate?: boolean;
      /** Raw Info.plist bytes instead of a built XML plist (P5a PR B). */
      infoRaw?: Buffer;
      /** Raw app.asar bytes instead of a real archive (P5a PR B). */
      asarRaw?: Buffer;
    }
    const GOOD_ENV = {
      SUPABASE_URL: GOOD.QA_SUPABASE_URL,
      SUPABASE_ANON_KEY: GOOD.QA_SUPABASE_ANON_KEY,
      GOOGLE_CLIENT_ID: "g",
      GOOGLE_CLIENT_SECRET: "s",
      MICROSOFT_CLIENT_ID: "m",
      MICROSOFT_TENANT_ID: "t",
      BROKER_PORTAL_URL: GOOD.QA_BROKER_PORTAL_URL,
    };
    const GOOD_INFO = {
      CFBundleIdentifier: "com.keeprcompliance.keepr.qa",
      CFBundleExecutable: "Keepr QA",
      CFBundleURLTypes: [{ CFBundleURLName: "Keepr", CFBundleURLSchemes: ["keepr"] }],
    };
    const GOOD_MARKER = { release: true, appId: "com.keeprcompliance.keepr.qa", productName: "Keepr QA", runId: RUN };

    async function makeApp(f: Fixture): Promise<string> {
      const app = path.join(tmp("qa-bundle-"), "Keepr QA.app");
      const res = path.join(app, "Contents", "Resources");
      mkdirSync(res, { recursive: true });
      writeFileSync(path.join(app, "Contents", "Info.plist"), f.infoRaw ?? plist.build(f.info ?? GOOD_INFO));
      const env = f.env === undefined ? GOOD_ENV : f.env;
      if (f.envRaw !== undefined) writeFileSync(path.join(res, ".env.production"), f.envRaw);
      else if (env !== null) writeFileSync(path.join(res, ".env.production"), Object.entries(env).map(([k, v]) => `${k}=${v}`).join("\n") + "\n");
      const src = tmp("qa-asar-src-");
      writeFileSync(path.join(src, "package.json"), JSON.stringify(f.packed ?? { name: "keepr-qa", version: "2.48.0", main: "dist-electron/main.js" }));
      writeFileSync(path.join(src, "main.js"), `module.exports = ${JSON.stringify(f.asarExtra ?? "x")};\n`);
      if (f.asarRaw) {
        // Under Electron's node mode (the pre-push runner), fs treats *.asar as an archive; write the raw bytes as a file.
        const proc = process as NodeJS.Process & { noAsar?: boolean };
        const prev = proc.noAsar;
        proc.noAsar = true;
        try {
          writeFileSync(path.join(res, "app.asar"), f.asarRaw);
        } finally {
          proc.noAsar = prev;
        }
      } else packAsar(src, path.join(res, "app.asar"));
      const marker = f.marker === undefined ? GOOD_MARKER : f.marker;
      if (marker !== null) writeFileSync(path.join(res, MARKER), JSON.stringify(marker) + "\n");
      if (f.appUpdate) writeFileSync(path.join(res, "app-update.yml"), "provider: github\n");
      return app;
    }
    const bundle = (app: string, over: Record<string, string | undefined> = {}) =>
      cli(["--bundle", app], { QA_SUPABASE_URL: GOOD.QA_SUPABASE_URL, GITHUB_RUN_ID: RUN, ...over });

    it("a correct QA bundle passes", async () => {
      const r = bundle(await makeApp({}));
      expect(r.stdout).toContain("--bundle: OK");
      expect(r.status).toBe(0);
    });

    const prodKey = jwt({ ref: PROD_REF, role: "anon" });
    const CASES: Array<[string, Fixture, Record<string, string | undefined>, string]> = [
      ["production URL", { env: { ...GOOD_ENV, SUPABASE_URL: `https://${PROD_REF}.supabase.co` } }, {}, "not the expected test project"],
      ["test URL, production key", { env: { ...GOOD_ENV, SUPABASE_ANON_KEY: prodKey } }, {}, "another project"],
      ["service-role key shipped", { env: { ...GOOD_ENV, SUPABASE_ANON_KEY: jwt({ ref: TEST_REF, role: "service_role" }) } }, {}, "not an anon-role key"],
      ["production portal", { env: { ...GOOD_ENV, BROKER_PORTAL_URL: "https://app.keeprcompliance.com" } }, {}, "production portal host"],
      ["portal missing (the app falls back to production)", { env: (({ BROKER_PORTAL_URL: _p, ...r }) => r)(GOOD_ENV) }, {}, "BROKER_PORTAL_URL is not an https URL"],
      ["no env file", { env: null }, {}, "no Resources/.env.production"],
      ["production line ahead of the test line", { envRaw: `SUPABASE_URL=https://${PROD_REF}.supabase.co\n` + Object.entries(GOOD_ENV).map(([k, v]) => `${k}=${v}`).join("\n") + "\n" }, {}, "repeats SUPABASE_URL"],
      ["error-reporting address present", { env: { ...GOOD_ENV, SENTRY_DSN: "https://x@o.ingest.example/1" } }, {}, "SENTRY_DSN is set"],
      ["production ref inside app.asar", { asarExtra: `https://${PROD_REF}.supabase.co` }, {}, "app.asar contains the production project"],
      ["expected project is production (secret mis-set)", { env: { ...GOOD_ENV, SUPABASE_URL: `https://${PROD_REF}.supabase.co`, SUPABASE_ANON_KEY: prodKey } }, { QA_SUPABASE_URL: `https://${PROD_REF}.supabase.co` }, "missing or production"],
      ["expected project missing", {}, { QA_SUPABASE_URL: undefined }, "missing or production"],
      ["production bundle id", { info: { ...GOOD_INFO, CFBundleIdentifier: "com.keeprcompliance.keepr" } }, {}, "CFBundleIdentifier"],
      ["production executable name", { info: { ...GOOD_INFO, CFBundleExecutable: "Keepr" } }, {}, "CFBundleExecutable"],
      ["scheme keepr-qa only", { info: { ...GOOD_INFO, CFBundleURLTypes: [{ CFBundleURLSchemes: ["keepr-qa"] }] } }, {}, "URL schemes"],
      ["a second scheme", { info: { ...GOOD_INFO, CFBundleURLTypes: [{ CFBundleURLSchemes: ["keepr", "keepr-qa"] }] } }, {}, "URL schemes"],
      ["no scheme", { info: { CFBundleIdentifier: GOOD_INFO.CFBundleIdentifier, CFBundleExecutable: "Keepr QA" } }, {}, "URL schemes"],
      ["packed name keepr (shares the installed app's folders and keychain item)", { packed: { name: "keepr", version: "2.48.0" } }, {}, "packed package.json name"],
      ["packed productName", { packed: { name: "keepr-qa", productName: "Keepr QA" } }, {}, "has a productName"],
      ["update feed file present", { appUpdate: true }, {}, "app-update.yml"],
      ["no marker", { marker: null }, {}, "missing or unreadable"],
      ["marker from another run", { marker: { ...GOOD_MARKER, runId: "778" } }, {}, "not this run's QA marker"],
      ["production marker", { marker: { ...GOOD_MARKER, appId: "com.keeprcompliance.keepr", productName: "Keepr" } }, {}, "not this run's QA marker"],
      ["GITHUB_RUN_ID unset", {}, { GITHUB_RUN_ID: undefined }, "GITHUB_RUN_ID is not set"],
      // P5a PR B: the packaged app's own reader (releaseMarker.ts) must accept the bundle.
      [
        "reader: a second CFBundleIdentifier in Info.plist",
        { info: { ...GOOD_INFO, CFBundleDocumentTypes: [{ CFBundleIdentifier: "com.keeprcompliance.keepr.qa" }] } },
        {},
        "reader: Info.plist has 2 CFBundleIdentifier matches",
      ],
      [
        "reader: a binary Info.plist",
        { infoRaw: Buffer.concat([Buffer.from("bplist00"), Buffer.from([0xd1, 0x01, 0x02])]) },
        {},
        "reader: Info.plist has 0 CFBundleIdentifier matches",
      ],
    ];

    it("a corrupt app.asar fails loudly: the report keeps the error's name and message", async () => {
      const r = bundle(await makeApp({ asarRaw: Buffer.from("not an asar archive") }));
      expect(r.status).toBe(1);
      expect(r.stdout).toMatch(/app\.asar package\.json cannot be read \([A-Za-z]*Error[^)]*: \S/);
    });

    it("an unreadable marker fails loudly with the error's name", async () => {
      const r = bundle(await makeApp({ marker: null }));
      expect(r.stdout).toMatch(/build-info\.json is missing or unreadable \(Error ENOENT: /);
    });

    it.each(CASES)("goes red on: %s", async (_label, fixture, over, message) => {
      const r = bundle(await makeApp(fixture), over);
      expect(r.status).toBe(1);
      expect(r.stdout).toContain(message);
      expect(r.stdout + r.stderr).not.toContain(GOOD.QA_SUPABASE_ANON_KEY);
    });
  });
});
