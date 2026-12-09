#!/usr/bin/env node
/**
 * BACKLOG-4274 P5c: checks for the QA-identity build (.github/workflows/qa-identity-build.yml).
 *
 * The QA build must read the TEST database, never production, and carry its own identity.
 * Nothing here prints a secret value: only variable names, booleans, counts and HTTP statuses.
 *
 * Modes (one per run):
 *   --settings        Refuse to start when QA_SUPABASE_URL, QA_SUPABASE_ANON_KEY or
 *                     QA_BROKER_PORTAL_URL is empty or points at production. Offline.
 *   --settings-live   GET <QA_SUPABASE_URL>/auth/v1/settings with QA_SUPABASE_ANON_KEY;
 *                     anything but 200 fails (the key does not belong to that project).
 *   --write-env       Run the --settings checks, then write ./.env.production for the QA
 *                     build from the QA settings and the OAuth client ids. No SENTRY_DSN.
 *   --bundle <app>    Check a packaged "Keepr QA.app": the database settings it ships, its
 *                     bundle identity, its URL scheme, its packed name, no update feed file,
 *                     and the QA release marker of this run.
 *
 * Exit 0 = pass; exit 1 = a check failed; exit 2 = bad usage.
 */
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

// Under Electron's node mode fs would read INSIDE *.asar; read raw bytes instead.
process.noAsar = true;

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const require = createRequire(import.meta.url);

/** The production project's ref. Public: it is in the tracked .env.production. */
export const PROD_REF = "nercleijfrxqcvfjskbc";
/** Production portal hosts: the apex and every subdomain are refused. */
const PROD_PORTAL_DOMAIN = "keeprcompliance.com";

export const SETTINGS = ["QA_SUPABASE_URL", "QA_SUPABASE_ANON_KEY", "QA_BROKER_PORTAL_URL"];
/** Keys of the QA .env.production, in order. SENTRY_DSN is deliberately absent. */
export const ENV_KEYS = [
  "SUPABASE_URL",
  "SUPABASE_ANON_KEY",
  "GOOGLE_CLIENT_ID",
  "GOOGLE_CLIENT_SECRET",
  "MICROSOFT_CLIENT_ID",
  "MICROSOFT_TENANT_ID",
  "BROKER_PORTAL_URL",
];
const MARKER = "build-info.json";
/**
 * The packaged app's own rule for its bundle id (electron/services/backgroundSync/releaseMarker.ts
 * BUNDLE_ID_PATTERN_SOURCE; a parity test keeps the two equal): the raw Info.plist text must have exactly one match.
 */
export const BUNDLE_ID_PATTERN_SOURCE = "<key>CFBundleIdentifier<\\/key>\\s*<string>([^<]+)<\\/string>";

/** An error's name and message on one line, for a report line. Never a value read from the bundle. */
export function errorText(e) {
  if (!(e instanceof Error)) return "unknown error";
  const code = typeof e.code === "string" ? ` ${e.code}` : "";
  return `${e.name}${code}: ${String(e.message).replace(/\s+/g, " ").slice(0, 200)}`;
}

export function qaIdentity() {
  const qa = require(path.join(ROOT, "electron-builder.qa.cjs"));
  return { appId: qa.appId, productName: qa.productName, name: qa.extraMetadata && qa.extraMetadata.name };
}

export function refOfUrl(url) {
  const m = /^https:\/\/([a-z0-9]{20})\.supabase\.co\/?$/.exec(String(url ?? ""));
  return m ? m[1] : null;
}

/** JWT payload claims, or null when the key is not a JWT. */
function jwtClaims(key) {
  const parts = String(key ?? "").split(".");
  if (parts.length !== 3) return null;
  try {
    const claims = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"));
    return claims && typeof claims === "object" ? claims : null;
  } catch {
    return null;
  }
}

/** Problems with an anon key for the project `ref`. Never includes the key. */
function keyProblems(key, ref, label) {
  const errs = [];
  const k = String(key ?? "");
  if (k.startsWith("sb_secret_")) errs.push(`${label} is a secret key, not the public key`);
  const claims = jwtClaims(k);
  if (claims) {
    if (claims.role !== "anon") errs.push(`${label} is not an anon-role key`);
    if (typeof claims.ref === "string" && claims.ref !== ref) errs.push(`${label} belongs to another project`);
  }
  return errs;
}

function portalProblems(url, label) {
  let host = null;
  try {
    const u = new URL(String(url ?? ""));
    if (u.protocol === "https:") host = u.hostname.toLowerCase();
  } catch {
    /* handled below */
  }
  if (!host) return [`${label} is not an https URL`];
  if (host === PROD_PORTAL_DOMAIN || host.endsWith(`.${PROD_PORTAL_DOMAIN}`)) return [`${label} is a production portal host`];
  return [];
}

function lineProblems(env, names) {
  return names.filter((n) => /[\r\n]/.test(String(env[n] ?? ""))).map((n) => `${n} contains a line break`);
}

/** --settings: the three QA settings are present and do not point at production. */
export function checkSettings(env) {
  const missing = SETTINGS.filter((n) => String(env[n] ?? "").trim() === "");
  if (missing.length) {
    return missing.map((n) => `${n} is empty or not set. Set it in the repository's Actions settings before dispatching.`);
  }
  const errs = lineProblems(env, SETTINGS);
  const ref = refOfUrl(env.QA_SUPABASE_URL);
  if (!ref) errs.push("QA_SUPABASE_URL is not a https://<project>.supabase.co address");
  else if (ref === PROD_REF) errs.push("QA_SUPABASE_URL is the production project");
  if (ref) errs.push(...keyProblems(env.QA_SUPABASE_ANON_KEY, ref, "QA_SUPABASE_ANON_KEY"));
  errs.push(...portalProblems(env.QA_BROKER_PORTAL_URL, "QA_BROKER_PORTAL_URL"));
  return errs;
}

/** --settings-live: the key is accepted by that project. Returns the HTTP status. */
export async function liveStatus(env, fetchImpl = fetch) {
  const base = String(env.QA_SUPABASE_URL ?? "").replace(/\/+$/, "");
  const key = String(env.QA_SUPABASE_ANON_KEY ?? "");
  const res = await fetchImpl(`${base}/auth/v1/settings`, { headers: { apikey: key, Authorization: `Bearer ${key}` } });
  return res.status;
}

/** --write-env: the text of the QA .env.production. Throws on a refused setting. */
export function qaEnvText(env) {
  const errs = checkSettings(env);
  errs.push(...lineProblems(env, ENV_KEYS.slice(2)));
  if (errs.length) throw new Error(errs.join("\n"));
  const values = {
    SUPABASE_URL: env.QA_SUPABASE_URL,
    SUPABASE_ANON_KEY: env.QA_SUPABASE_ANON_KEY,
    GOOGLE_CLIENT_ID: env.GOOGLE_CLIENT_ID ?? "",
    GOOGLE_CLIENT_SECRET: env.GOOGLE_CLIENT_SECRET ?? "",
    MICROSOFT_CLIENT_ID: env.MICROSOFT_CLIENT_ID ?? "",
    MICROSOFT_TENANT_ID: env.MICROSOFT_TENANT_ID ?? "",
    BROKER_PORTAL_URL: env.QA_BROKER_PORTAL_URL,
  };
  const text = ENV_KEYS.map((k) => `${k}=${values[k]}`).join("\n") + "\n";
  if (text.includes("${")) throw new Error(".env.production would contain an unresolved placeholder");
  return text;
}

function parseEnv(text) {
  const out = {};
  const dup = [];
  for (const line of text.split(/\r?\n/)) {
    const i = line.indexOf("=");
    if (i <= 0 || line.trimStart().startsWith("#")) continue;
    const k = line.slice(0, i).trim();
    if (k in out) dup.push(k);
    out[k] = line.slice(i + 1);
  }
  return { env: out, dup };
}

function readInfoPlist(app) {
  const plist = require("plist");
  return plist.parse(fs.readFileSync(path.join(app, "Contents", "Info.plist"), "utf8"));
}

function readPackedPackageJson(asarPath) {
  const asar = require("@electron/asar");
  return JSON.parse(asar.extractFile(asarPath, "package.json").toString("utf8"));
}

function listFiles(dir) {
  const out = [];
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) out.push(...listFiles(p));
    else if (e.isFile()) out.push(p);
  }
  return out;
}

/**
 * --bundle: problems with a packaged QA app. `env` supplies QA_SUPABASE_URL (the expected
 * project) and GITHUB_RUN_ID (the expected marker run id).
 */
export function checkBundle(app, env) {
  const errs = [];
  const id = qaIdentity();
  const expectedRef = refOfUrl(env.QA_SUPABASE_URL);
  if (!expectedRef || expectedRef === PROD_REF) errs.push("expected project (QA_SUPABASE_URL) is missing or production");
  const res = path.join(app, "Contents", "Resources");
  if (!fs.existsSync(res)) return errs.concat(`no ${path.join("Contents", "Resources")} in the app`);

  // 1. Database settings: Resources/.env.production (shipped by build.extraResources, outside app.asar).
  const envPath = path.join(res, ".env.production");
  if (!fs.existsSync(envPath)) {
    errs.push("no Resources/.env.production");
  } else {
    const text = fs.readFileSync(envPath, "utf8");
    const { env: shipped, dup } = parseEnv(text);
    if (dup.length) errs.push(`.env.production repeats ${dup.join(", ")}`);
    const ref = refOfUrl(shipped.SUPABASE_URL);
    if (ref !== expectedRef) errs.push("SUPABASE_URL is not the expected test project");
    errs.push(...keyProblems(shipped.SUPABASE_ANON_KEY, expectedRef, "SUPABASE_ANON_KEY"));
    if (String(shipped.SUPABASE_ANON_KEY ?? "") === "") errs.push("SUPABASE_ANON_KEY is empty");
    errs.push(...portalProblems(shipped.BROKER_PORTAL_URL, "BROKER_PORTAL_URL"));
    if (String(shipped.SENTRY_DSN ?? "") !== "") errs.push("SENTRY_DSN is set");
  }

  // 2. No production project ref in any file under Resources (app.asar included).
  for (const file of listFiles(res)) {
    if (fs.readFileSync(file).includes(PROD_REF)) errs.push(`${path.relative(res, file)} contains the production project`);
  }

  // 3. No update feed file.
  if (fs.existsSync(path.join(res, "app-update.yml"))) errs.push("Resources/app-update.yml exists (update feed)");

  // 4. Bundle identity and URL scheme.
  let info = null;
  try {
    info = readInfoPlist(app);
  } catch (e) {
    errs.push(`Contents/Info.plist cannot be read (${errorText(e)})`);
  }
  if (info) {
    if (info.CFBundleIdentifier !== id.appId) errs.push("CFBundleIdentifier is not the QA bundle id");
    if (info.CFBundleExecutable !== id.productName) errs.push("CFBundleExecutable is not the QA product name");
    const schemes = (Array.isArray(info.CFBundleURLTypes) ? info.CFBundleURLTypes : []).flatMap((t) =>
      Array.isArray(t && t.CFBundleURLSchemes) ? t.CFBundleURLSchemes : [],
    );
    if (JSON.stringify(schemes) !== JSON.stringify(["keepr"])) errs.push(`URL schemes are [${schemes.join(", ")}], expected [keepr]`);
  }

  // 5. Packed package.json name (decides data folder, logs and keychain item).
  const asarPath = path.join(res, "app.asar");
  let packed = null;
  let readError = null;
  // One retry: a single failed read of a file that was just written has been seen once on a Windows runner.
  for (let attempt = 0; attempt < 2 && packed === null; attempt++) {
    try {
      packed = readPackedPackageJson(asarPath);
    } catch (e) {
      readError = e;
    }
  }
  if (packed !== null) {
    if (packed.name !== id.name) errs.push("packed package.json name is not the QA name");
    if ("productName" in packed) errs.push("packed package.json has a productName");
  } else {
    errs.push(`app.asar package.json cannot be read (${errorText(readError)})`);
  }

  // 6. The QA release marker written by this run.
  const markerPath = path.join(res, MARKER);
  const expected = { release: true, appId: id.appId, productName: id.productName, runId: String(env.GITHUB_RUN_ID ?? "") };
  if (!env.GITHUB_RUN_ID) errs.push("GITHUB_RUN_ID is not set");
  let marker = null;
  try {
    marker = JSON.parse(fs.readFileSync(markerPath, "utf8"));
    if (JSON.stringify(marker) !== JSON.stringify(expected)) errs.push(`Resources/${MARKER} is not this run's QA marker`);
  } catch (e) {
    errs.push(`Resources/${MARKER} is missing or unreadable (${errorText(e)})`);
  }

  // 7. The packaged app's own reader would accept this bundle (BACKLOG-4274 P5a PR B, review §2.1): exactly one
  //    CFBundleIdentifier match in the raw Info.plist text equal to the marker's appId, and the marker's productName
  //    equal to the executable name. Otherwise the QA build never registers its login item.
  if (marker && typeof marker === "object") {
    let plistText = null;
    try {
      plistText = fs.readFileSync(path.join(app, "Contents", "Info.plist"), "utf8");
    } catch (e) {
      errs.push(`reader: Contents/Info.plist cannot be read as text (${errorText(e)})`);
    }
    if (plistText !== null) {
      const ids = [...plistText.matchAll(new RegExp(BUNDLE_ID_PATTERN_SOURCE, "g"))].map((m) => m[1]);
      if (ids.length !== 1) errs.push(`reader: Info.plist has ${ids.length} CFBundleIdentifier matches, expected 1`);
      else if (ids[0] !== marker.appId) errs.push("reader: the marker's appId is not the bundle's CFBundleIdentifier");
    }
    if (info && marker.productName !== info.CFBundleExecutable) {
      errs.push("reader: the marker's productName is not the executable name");
    }
  }
  return errs;
}

function report(errs, what) {
  if (errs.length) {
    for (const e of errs) console.log(`::error::${e}`);
    console.log(`check-qa-identity-build ${what}: FAILED (${errs.length} problem(s))`);
    process.exit(1);
  }
  console.log(`check-qa-identity-build ${what}: OK`);
}

async function main() {
  const argv = process.argv.slice(2);
  const mode = argv[0];
  if (mode === "--settings") {
    report(checkSettings(process.env), "--settings");
  } else if (mode === "--settings-live") {
    // Runs after --settings in the workflow, which has already refused empty or production values.
    const missing = SETTINGS.slice(0, 2).filter((n) => String(process.env[n] ?? "").trim() === "");
    if (missing.length) report(missing.map((n) => `${n} is empty or not set`), "--settings-live");
    let status;
    try {
      status = await liveStatus(process.env);
    } catch (e) {
      report([`request failed: ${e instanceof Error ? e.name : "error"}`], "--settings-live");
    }
    console.log(`auth settings status: ${status}`);
    report(status === 200 ? [] : [`the test project refused the key (HTTP ${status})`], "--settings-live");
  } else if (mode === "--write-env") {
    let text;
    try {
      text = qaEnvText(process.env);
    } catch (e) {
      report(String(e.message).split("\n"), "--write-env");
    }
    fs.writeFileSync(path.join(process.cwd(), ".env.production"), text);
    console.log(`.env.production written: ${text.trim().split("\n").length} lines; keys ${ENV_KEYS.join(", ")}`);
  } else if (mode === "--bundle" && argv[1]) {
    report(checkBundle(path.resolve(argv[1]), process.env), "--bundle");
  } else {
    console.log("usage: check-qa-identity-build.mjs --settings | --settings-live | --write-env | --bundle <app>");
    process.exit(2);
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
