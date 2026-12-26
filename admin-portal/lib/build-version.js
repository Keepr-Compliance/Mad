/**
 * BACKLOG-4307: the release version and short commit of this build, read once
 * by next.config.mjs and inlined into the client bundle.
 */
const fs = require('node:fs');

function buildVersionEnv(packageJsonPath, commitSha) {
  const { version } = JSON.parse(fs.readFileSync(packageJsonPath, 'utf8'));
  return {
    NEXT_PUBLIC_APP_VERSION: version,
    NEXT_PUBLIC_APP_COMMIT: commitSha ? commitSha.slice(0, 7) : '',
  };
}

module.exports = { buildVersionEnv };
