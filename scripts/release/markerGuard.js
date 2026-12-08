const fs = require('node:fs');
const path = require('node:path');

/**
 * BACKLOG-4274 P5b: refuse to package a release marker that this run did not write.
 *
 * build-info.json is copied into Resources by build.extraResources before afterPack runs. The
 * only legitimate writers are the marker steps of the release workflow and of the QA-identity
 * workflow (qa-identity-build.yml), each of which stamps its own GITHUB_RUN_ID. A file with any other run id (or none) is a stray copy from somewhere else and
 * must not ship, so the package fails.
 *
 *   file absent                              -> ok (local, ci.yml and package:qa* packages have none)
 *   file present, GITHUB_RUN_ID unset/empty  -> refuse
 *   file present, unparseable / not an object / runId not a string -> refuse
 *   file present, runId !== GITHUB_RUN_ID (exact string compare)   -> refuse
 *   file present, runId === GITHUB_RUN_ID    -> ok
 */
const MARKER_FILENAME = 'build-info.json';

/**
 * Pure decision. `text` is the file's contents, or null when the file is absent.
 * @param {string|null} text
 * @param {string|undefined} runIdEnv  process.env.GITHUB_RUN_ID
 * @returns {{ok: true} | {ok: false, error: string}}
 */
function checkReleaseMarker(text, runIdEnv) {
  if (text === null) return { ok: true };
  const hint = `Delete ${MARKER_FILENAME} from the checkout; it is written only by the release and QA-identity workflow steps.`;
  if (typeof runIdEnv !== 'string' || runIdEnv === '') {
    return { ok: false, error: `${MARKER_FILENAME} is present but GITHUB_RUN_ID is not set. ${hint}` };
  }
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { ok: false, error: `${MARKER_FILENAME} is present but is not valid JSON. ${hint}` };
  }
  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed) || typeof parsed.runId !== 'string') {
    return { ok: false, error: `${MARKER_FILENAME} is present but has no string runId. ${hint}` };
  }
  if (parsed.runId !== runIdEnv) {
    return {
      ok: false,
      error: `${MARKER_FILENAME} runId "${parsed.runId}" is not this run ("${runIdEnv}"). ${hint}`,
    };
  }
  return { ok: true };
}

/**
 * Thin file read for the afterPack hook. Throws on a refused marker. A read error other than
 * "does not exist" (a directory, no permission) is also refused: a marker that cannot be
 * inspected must not ship.
 * @param {string} resourcesDir  packager.getResourcesDir(appOutDir)
 * @param {NodeJS.ProcessEnv} env
 */
function assertNoForeignMarker(resourcesDir, env) {
  const file = path.join(resourcesDir, MARKER_FILENAME);
  let text = null;
  try {
    text = fs.readFileSync(file, 'utf8');
  } catch (err) {
    if (!err || err.code !== 'ENOENT') {
      throw new Error(`[afterPack] ${file} cannot be read (${err && err.code}); refusing to package.`);
    }
  }
  const result = checkReleaseMarker(text, env.GITHUB_RUN_ID);
  if (!result.ok) throw new Error(`[afterPack] ${result.error}`);
}

module.exports = { MARKER_FILENAME, checkReleaseMarker, assertNoForeignMarker };
