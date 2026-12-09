/**
 * BACKLOG-4274 P5b: the release marker `build-info.json`.
 *
 * The packaged app treats itself as a release build only when
 * Contents/Resources/build-info.json says `release: true`. This suite pins who
 * may write that file:
 *
 *   STEP      release.yml's macOS job has exactly one "Write release marker"
 *             step, after the production env file and before packaging, with
 *             no `if:`; nothing else in release.yml names the file or writes
 *             `release: true`.
 *   SHAPE     the step's own script, run as the runner runs it (`node {0}`),
 *             writes {release, appId, productName, runId} and nothing else,
 *             and fails with no file when GITHUB_RUN_ID is missing.
 *   PACKAGE   build.extraResources ships the file to Resources/build-info.json;
 *             electron-builder's own matcher + copy (no packaging) copies it
 *             when present and skips it without throwing when absent.
 *   GUARD     scripts/afterPack.js refuses a package whose Resources marker was
 *             not written by this run (runId differs from GITHUB_RUN_ID).
 *   TRACKED   git does not track build-info.json anywhere, and ignores it.
 *   WRITERS   no other tracked or untracked-unignored text file writes
 *             `release: true` or names build-info.json (allow-list below).
 *
 * WRITERS does not see: values computed at run time (`{["rel"+"ease"]: !0}`),
 * binary files, files over 2 MB, Markdown, ignored files (including a stale
 * build-info.json left in a working tree), and anything outside this checkout.
 */
import { execFileSync, spawnSync } from "child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "fs";
import os from "os";
import path from "path";

const REPO = path.resolve(__dirname, "../../../..");
const RELEASE_YML = ".github/workflows/release.yml";
const SELF = path.relative(REPO, __filename).split(path.sep).join("/");
const MARKER = "build-info.json";
const STEP_NAME = "Write release marker (BACKLOG-4274)";

/**
 * Files allowed to write `release: true` or name build-info.json.
 * Adding a path here is the review point: P5a's reader and P5c's QA workflow
 * are expected to add themselves.
 */
const ALLOWED = new Set<string>([
  RELEASE_YML,
  SELF,
  // afterPack refuses a package whose marker this run did not write (P5b fix-up, SF0).
  "scripts/afterPack.js",
  "scripts/release/markerGuard.js",
  // P5c: the QA-identity build writes its own marker (QA appId/productName, its run id).
  ".github/workflows/qa-identity-build.yml",
  "scripts/ci/check-qa-identity-build.mjs",
  "scripts/__tests__/qaIdentityBuild-4274.test.ts",
  // P5a PR B: the packaged app's reader of the marker, and its tests (fixtures with release: true).
  "electron/services/backgroundSync/releaseMarker.ts",
  "electron/services/backgroundSync/__tests__/releaseMarkerReader-4274.test.ts",
  "electron/services/backgroundSync/__tests__/loginItem-4274.test.ts",
]);

/** `release: true`, quoted or unquoted key; `prerelease: true` does not match. */
const RELEASE_TRUE = /(^|[^A-Za-z0-9_$])["']?release["']?\s*:\s*true\b/m;

const pkg = JSON.parse(readFileSync(path.join(REPO, "package.json"), "utf8"));

function workflowText(): string {
  return readFileSync(path.join(REPO, RELEASE_YML), "utf8").replace(/\r\n/g, "\n");
}

/** Comment lines are dropped so an explanation never counts as a writer. */
function code(text: string): string {
  return text
    .split("\n")
    .filter((l) => !l.trimStart().startsWith("#"))
    .join("\n");
}

function jobText(text: string, job: string): string {
  const start = text.indexOf(`\n  ${job}:\n`);
  expect(start).toBeGreaterThan(-1);
  const rest = text.slice(start + 1);
  const next = rest.slice(1).search(/\n {2}[a-z][a-z0-9-]*:\n/);
  return next === -1 ? rest : rest.slice(0, next + 1);
}

interface Step {
  name: string;
  body: string;
}

function steps(job: string): Step[] {
  return job
    .split("\n      - name: ")
    .slice(1)
    .map((chunk) => ({ name: chunk.split("\n")[0].trim(), body: chunk }));
}

function markerStep(): Step {
  const found = steps(jobText(workflowText(), "release-macos")).filter((s) => s.name === STEP_NAME);
  expect(found).toHaveLength(1);
  return found[0];
}

/** The `run: |` block of a step, de-indented. */
function runScript(step: Step): string {
  const lines = step.body.split("\n");
  const at = lines.findIndex((l) => l.trim() === "run: |");
  expect(at).toBeGreaterThan(-1);
  const out: string[] = [];
  for (const line of lines.slice(at + 1)) {
    if (line.length > 0 && !line.startsWith("          ")) break;
    out.push(line.slice(10));
  }
  return out.join("\n");
}

describe("BACKLOG-4274 P5b release marker", () => {
  describe("STEP: release.yml", () => {
    it("the macOS job writes the marker once, after the env file step and before packaging, unconditionally", () => {
      const names = steps(jobText(workflowText(), "release-macos")).map((s) => s.name);
      const marker = names.indexOf(STEP_NAME);
      const envFile = names.indexOf("Create production environment file");
      const pack = names.indexOf("Package and Sign macOS App");
      expect(names.filter((n) => n === STEP_NAME)).toHaveLength(1);
      expect(envFile).toBeGreaterThan(-1);
      expect(pack).toBeGreaterThan(-1);
      expect(marker).toBeGreaterThan(envFile);
      expect(marker).toBeLessThan(pack);

      const body = code(markerStep().body);
      expect(body).not.toMatch(/^\s*if:/m);
      expect(body).toMatch(/^\s*shell: node \{0\}$/m);
    });

    it("the step has no working-directory or continue-on-error, and the job has no defaults", () => {
      const body = code(markerStep().body);
      expect(body).not.toMatch(/^\s*working-directory:/m);
      expect(body).not.toMatch(/^\s*continue-on-error:/m);
      expect(code(jobText(workflowText(), "release-macos"))).not.toMatch(/^ {4}defaults:/m);
      expect(code(workflowText())).not.toMatch(/^defaults:/m);
    });

    it("nothing else in release.yml names the marker or writes release: true", () => {
      const text = workflowText();
      const step = markerStep().body;
      const without = code(text.replace(step, ""));
      expect(text.split(step)).toHaveLength(2);
      expect(without).not.toContain(MARKER);
      expect(without).not.toMatch(RELEASE_TRUE);
      // ...and the step itself does both (so the two checks above are not vacuous).
      expect(code(step)).toContain(MARKER);
      expect(code(step)).toMatch(RELEASE_TRUE);
      // The Windows job gets no marker.
      expect(code(jobText(text, "release-windows"))).not.toContain(MARKER);
    });
  });

  describe("SHAPE: the step's own script", () => {
    let cwd: string;
    let scriptDir: string;
    beforeEach(() => {
      cwd = mkdtempSync(path.join(os.tmpdir(), "marker-cwd-"));
      scriptDir = mkdtempSync(path.join(os.tmpdir(), "marker-script-"));
      writeFileSync(path.join(cwd, "package.json"), readFileSync(path.join(REPO, "package.json")));
    });
    afterEach(() => {
      rmSync(cwd, { recursive: true, force: true });
      rmSync(scriptDir, { recursive: true, force: true });
    });

    /** As the runner does for `shell: node {0}`: script in a temp file, cwd = checkout. */
    function runStep(runId: string | undefined, ref?: string) {
      const script = path.join(scriptDir, "step");
      writeFileSync(script, runScript(markerStep()));
      const env: NodeJS.ProcessEnv = { ...process.env };
      delete env.GITHUB_RUN_ID;
      delete env.GITHUB_REF;
      if (runId !== undefined) env.GITHUB_RUN_ID = runId;
      if (ref !== undefined) env.GITHUB_REF = ref;
      return spawnSync(process.execPath, [script], { cwd, env, encoding: "utf8" });
    }

    it("writes exactly {release: true, appId, productName, runId} from package.json and the run id", () => {
      const r = runStep("424242");
      expect(r.stderr).toBe("");
      expect(r.status).toBe(0);
      const written = JSON.parse(readFileSync(path.join(cwd, MARKER), "utf8"));
      expect(written).toStrictEqual({
        release: true,
        appId: pkg.build.appId,
        productName: pkg.build.productName,
        runId: "424242",
      });
      expect(Object.keys(written)).toEqual(["release", "appId", "productName", "runId"]);
      expect(pkg.build.appId).toBe("com.keeprcompliance.keepr");
      expect(pkg.build.productName).toBe("Keepr");
    });

    it.each([
      "refs/heads/main",
      "refs/heads/beta/9.9.9-beta.1",
      "refs/heads/rehearsal/x",
      "refs/heads/test/x",
    ])("writes the same marker, release: true, for ref %s", (ref) => {
      const r = runStep("424242", ref);
      expect(r.stderr).toBe("");
      expect(r.status).toBe(0);
      expect(JSON.parse(readFileSync(path.join(cwd, MARKER), "utf8"))).toStrictEqual({
        release: true,
        appId: pkg.build.appId,
        productName: pkg.build.productName,
        runId: "424242",
      });
    });

    it("fails and writes nothing when GITHUB_RUN_ID is missing", () => {
      const r = runStep(undefined);
      expect(r.status).not.toBe(0);
      expect(existsSync(path.join(cwd, MARKER))).toBe(false);
    });
  });

  describe("PACKAGE: build.extraResources", () => {
    type Entry = string | { from: string; to?: string; filter?: string[] };
    const named = (list: Entry[] | undefined) =>
      (list ?? []).filter((e) => (typeof e === "string" ? e : e.from).includes(MARKER));

    it("one top-level entry copies build-info.json to Resources/build-info.json; no other build list names it", () => {
      expect(named(pkg.build.extraResources)).toStrictEqual([{ from: MARKER, to: MARKER }]);
      expect(named(pkg.build.mac?.extraResources)).toEqual([]);
      expect(named(pkg.build.win?.extraResources)).toEqual([]);
      expect(JSON.stringify(pkg.build.files)).not.toContain(MARKER);
      expect(JSON.stringify(pkg.build.extraFiles ?? [])).not.toContain(MARKER);
    });

    // electron-builder's own matcher and copy (app-builder-lib/out/fileMatcher.js
    // getFileMatchers + copyFiles), fed the real entry. Full packaging is NOT run.
    const temps: string[] = [];
    afterAll(() => temps.forEach((d) => rmSync(d, { recursive: true, force: true })));

    async function copyWith(present: boolean) {
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      const { getFileMatchers, copyFiles } = require("app-builder-lib/out/fileMatcher");
      const project = mkdtempSync(path.join(os.tmpdir(), "marker-project-"));
      const out = mkdtempSync(path.join(os.tmpdir(), "marker-out-"));
      temps.push(project, out);
      const resources = path.join(out, "Resources");
      mkdirSync(resources);
      if (present) writeFileSync(path.join(project, MARKER), '{"release":true}\n');
      const matchers = getFileMatchers({ extraResources: named(pkg.build.extraResources) }, "extraResources", resources, {
        defaultSrc: project,
        macroExpander: (s: string) => s,
        customBuildOptions: {},
        globalOutDir: path.join(project, "release"),
      });
      expect(matchers).toHaveLength(1);
      await copyFiles(matchers, null);
      return path.join(resources, MARKER);
    }

    it("electron-builder's copy places the file when present", async () => {
      const out = await copyWith(true);
      expect(readFileSync(out, "utf8")).toBe('{"release":true}\n');
    });

    it("electron-builder's copy skips a missing file without throwing", async () => {
      const out = await copyWith(false);
      expect(existsSync(out)).toBe(false);
    });
  });

  describe("GUARD: afterPack refuses a marker this run did not write", () => {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const guard = require("../../../../scripts/release/markerGuard");
    const ok = { ok: true };
    const refused = expect.objectContaining({ ok: false, error: expect.stringContaining(MARKER) });
    const file = (runId: unknown) => JSON.stringify({ runId }) + "\n";

    it("file written by this run passes; absent file passes in CI and locally", () => {
      expect(guard.checkReleaseMarker(file("424242"), "424242")).toEqual(ok);
      expect(guard.checkReleaseMarker(null, "424242")).toEqual(ok);
      expect(guard.checkReleaseMarker(null, undefined)).toEqual(ok);
      expect(guard.checkReleaseMarker(null, "")).toEqual(ok);
    });

    it("file from another run, or with GITHUB_RUN_ID unset or empty, is refused", () => {
      expect(guard.checkReleaseMarker(file("111"), "424242")).toEqual(refused);
      expect(guard.checkReleaseMarker(file("424242"), undefined)).toEqual(refused);
      expect(guard.checkReleaseMarker(file("424242"), "")).toEqual(refused);
    });

    it("an unparseable, empty, non-object or runId-less file is refused", () => {
      for (const text of ["", "{", "not json", "null", "[]", "7", '"x"', "{}", '{"release":true}']) {
        expect({ text, r: guard.checkReleaseMarker(text, "424242") }).toEqual({ text, r: refused });
      }
    });

    it("runId is compared as an exact string: a number or a padded id is refused", () => {
      expect(guard.checkReleaseMarker(file(424242), "424242")).toEqual(refused);
      expect(guard.checkReleaseMarker(file("0424242"), "424242")).toEqual(refused);
      expect(guard.checkReleaseMarker(file("424242 "), "424242")).toEqual(refused);
      expect(guard.checkReleaseMarker(file("42"), "424242")).toEqual(refused);
    });

    describe("assertNoForeignMarker reads the Resources directory", () => {
      const dirs: string[] = [];
      afterAll(() => dirs.forEach((d) => rmSync(d, { recursive: true, force: true })));
      const resources = (content?: string) => {
        const d = mkdtempSync(path.join(os.tmpdir(), "marker-guard-"));
        dirs.push(d);
        if (content !== undefined) writeFileSync(path.join(d, MARKER), content);
        return d;
      };

      it("passes with no file and with this run's file; throws on a stray or damaged file", () => {
        expect(() => guard.assertNoForeignMarker(resources(), {})).not.toThrow();
        expect(() => guard.assertNoForeignMarker(resources(), { GITHUB_RUN_ID: "5" })).not.toThrow();
        expect(() => guard.assertNoForeignMarker(resources(file("5")), { GITHUB_RUN_ID: "5" })).not.toThrow();
        expect(() => guard.assertNoForeignMarker(resources(file("5")), {})).toThrow(/GITHUB_RUN_ID is not set/);
        expect(() => guard.assertNoForeignMarker(resources(file("4")), { GITHUB_RUN_ID: "5" })).toThrow(/not this run/);
        expect(() => guard.assertNoForeignMarker(resources("{"), { GITHUB_RUN_ID: "5" })).toThrow(/not valid JSON/);
      });

      it("a marker path that cannot be read as a file (a directory) is refused", () => {
        const d = resources();
        mkdirSync(path.join(d, MARKER));
        expect(() => guard.assertNoForeignMarker(d, { GITHUB_RUN_ID: "5" })).toThrow(/cannot be read/);
      });
    });

    it("afterPack.js calls the guard on the packager's resources dir, before any existing step", () => {
      const src = readFileSync(path.join(REPO, "scripts/afterPack.js"), "utf8");
      const call = src.indexOf("assertNoForeignMarker(context.packager.getResourcesDir(context.appOutDir), process.env)");
      expect(call).toBeGreaterThan(-1);
      expect(src.split("assertNoForeignMarker(")).toHaveLength(2); // exactly one call
      expect(call).toBeLessThan(src.indexOf("placePinnedTools(context"));
      expect(call).toBeLessThan(src.indexOf("resolveFuseGate(process.env"));
    });
  });

  describe("TRACKED: git", () => {
    it("build-info.json is not tracked anywhere", () => {
      const tracked = execFileSync("git", ["ls-files", "-z"], { cwd: REPO, encoding: "utf8" })
        .split("\0")
        .filter(Boolean);
      expect(tracked.length).toBeGreaterThan(1000);
      expect(tracked.filter((f) => path.posix.basename(f) === MARKER)).toEqual([]);
    });

    it("build-info.json is ignored at the root and below", () => {
      for (const p of [MARKER, `electron/${MARKER}`]) {
        const r = spawnSync("git", ["check-ignore", "-q", "--no-index", p], { cwd: REPO });
        expect({ p, status: r.status }).toEqual({ p, status: 0 });
      }
    });
  });

  describe("WRITERS: no local writer", () => {
    function candidates(): string[] {
      return execFileSync("git", ["ls-files", "-z", "--cached", "--others", "--exclude-standard"], {
        cwd: REPO,
        encoding: "utf8",
        maxBuffer: 64 * 1024 * 1024,
      })
        .split("\0")
        .filter(Boolean);
    }

    it("no file outside the allow-list writes release: true or names build-info.json", () => {
      const hits: string[] = [];
      let scanned = 0;
      const seen = new Set<string>();
      for (const rel of candidates()) {
        if (ALLOWED.has(rel) || rel.endsWith(".md") || rel === ".gitignore") continue;
        const abs = path.join(REPO, rel);
        let st;
        try {
          st = statSync(abs);
        } catch {
          continue; // deleted in the working tree
        }
        if (!st.isFile() || st.size > 2 * 1024 * 1024) continue;
        const buf = readFileSync(abs);
        if (buf.subarray(0, 8000).includes(0)) continue; // binary
        let text = buf.toString("utf8");
        if (rel === "package.json") {
          // build.extraResources names the file legitimately; scripts must not.
          if (RELEASE_TRUE.test(text)) hits.push(`${rel}: release: true`);
          text = Object.values(JSON.parse(readFileSync(abs, "utf8")).scripts as Record<string, string>).join("\n");
          if (text.includes(MARKER)) hits.push(`${rel} scripts: names ${MARKER}`);
          scanned++;
          seen.add(rel);
          continue;
        }
        if (RELEASE_TRUE.test(text)) hits.push(`${rel}: release: true`);
        if (text.includes(MARKER)) hits.push(`${rel}: names ${MARKER}`);
        scanned++;
        seen.add(rel);
      }
      expect(hits).toEqual([]);
      // Not vacuous: the scan really read the packaging entry points.
      expect(scanned).toBeGreaterThan(1000);
      for (const must of ["package.json", ".github/workflows/ci.yml", "scripts/afterPack.fuse-gate.js", "electron/main.ts"]) {
        expect(seen.has(must)).toBe(true);
      }
    });

    it("the pattern matches the writer shapes it must catch and ignores prerelease", () => {
      for (const s of ['{"release": true}', "{release:true}", "{ 'release' : true }", "x = { release: true, a: 1 }"]) {
        expect({ s, hit: RELEASE_TRUE.test(s) }).toEqual({ s, hit: true });
      }
      for (const s of ["prerelease: true", "isPrerelease: true", "release: false", "release === true"]) {
        expect({ s, hit: RELEASE_TRUE.test(s) }).toEqual({ s, hit: false });
      }
    });
  });
});
