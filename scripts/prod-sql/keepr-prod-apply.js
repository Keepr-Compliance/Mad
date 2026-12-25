'use strict';
/*
 * keepr-prod-apply.js (BACKLOG-4272): sends the files of RELEASE-LIST.txt to the production project, one per call.
 *
 *   arm <list-md5> <commit> <notice-row-8hex> [hours]   write the arm (default 8 h, cap 12 h)
 *   next                                                 send the next listed entry without an ok result
 *   state                                                send list entry 1 (the session probe) as a logged state read
 *   resolve <seq> applied|not-applied --read <file>      record a state read for an entry with no known result
 *   resolve <seq> --read <file>                          after a 55P03 / 40P01 refusal: allow one re-send
 *   accept <seq> --notice <notice-row-8hex>              count a refused read entry as done (never an apply, a lock refusal or an
 *                                                        unknown result); like resolve it needs no arm and sends nothing
 *
 * Check order: environment, arm, checkout, list and md5, keychain, send. Each send writes NNN.A.intent before the call,
 * then NNN.A.answer (raw body) and NNN.A.result, all fsynced, under ~/Library/Logs/keepr-prod-apply/release-4272/.
 * accept writes NNN.A.accepted there; it counts only while A is the last attempt and the list names the same path and md5
 * as a read at that seq.
 * Apply entries are sent as APPLY_PREFIX + file bytes, read entries as READ_PREFIX + file bytes, as one body.
 * Any result other than ok deletes the arm. Exit codes: 0 ok, 1 refused before sending, 2 refused by the database,
 * 3 unknown. Usage and the sitting procedure live in the runbook.
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const https = require('https');
const crypto = require('crypto');
const { execFileSync } = require('child_process');

const PROD_REF = 'nercleijfrxqcvfjskbc';
const API_HOST = 'api.supabase.com';
const QUERY_PATH = `/v1/projects/${PROD_REF}/database/query`;
const APPLY_PREFIX = "SET LOCAL lock_timeout = '3s';\n";
const READ_PREFIX = 'SET TRANSACTION READ ONLY;\n';
const TIMEOUT_MS = 170000;
const ARM_REL = 'Library/Application Support/keepr-prod-apply/arm.json';
const LOG_REL = 'Library/Logs/keepr-prod-apply/release-4272';
const LIST_REL = 'supabase/tests/backlog-4272-release/RELEASE-LIST.txt';
const REFUSE_ENV = ['JEST_WORKER_ID', 'CI', 'NODE_OPTIONS', 'NODE_TLS_REJECT_UNAUTHORIZED', 'NODE_EXTRA_CA_CERTS', 'NODE_USE_ENV_PROXY'];
const RESEND_SQLSTATES = ['55P03', '40P01'];

const md5 = (b) => crypto.createHash('md5').update(b).digest('hex');
const pad = (n) => String(n).padStart(3, '0');
class Refusal extends Error {}
const refuse = (msg) => { throw new Refusal(msg); };

function writeDurable(file, data) {
  const buf = Buffer.isBuffer(data) ? data : Buffer.from(data, 'utf8');
  const fd = fs.openSync(file, 'wx', 0o600);
  try {
    for (let off = 0; off < buf.length;) off += fs.writeSync(fd, buf, off, buf.length - off);
    fs.fsyncSync(fd);
  } finally { fs.closeSync(fd); }
}

// HTTP 400 with {"message":"Failed to run sql query: ERROR:  <SQLSTATE>: <text>\n"} is refused; every other non-2xx is unknown.
function classify(status, body) {
  if (status >= 200 && status < 300) return { cls: 'ok' };
  if (status === 400) {
    try {
      const m = JSON.parse(body.toString('utf8')).message;
      const hit = typeof m === 'string' && /^Failed to run sql query: ERROR: {2}([0-9A-Z]{5}): /.exec(m);
      if (hit) return { cls: 'refused', sqlstate: hit[1] };
    } catch (e) { /* not JSON: unknown */ }
  }
  return { cls: 'unknown' };
}

function readList(repo) {
  const buf = fs.readFileSync(path.join(repo, LIST_REL));
  const entries = buf.toString('utf8').split('\n').filter((l) => l && !l.startsWith('#')).map((l, i) => {
    const [seq, kind, p, m, bytes] = l.split('|');
    if (Number(seq) !== i + 1 || !['apply', 'read'].includes(kind) || !/^[0-9a-f]{32}$/.test(m)) refuse(`refused: list line ${i + 1} malformed`);
    return { seq: i + 1, kind, path: p, md5: m, bytes: Number(bytes) };
  });
  return { md5: md5(buf), entries };
}

function readAttempts(dir) {
  const by = new Map();
  for (const f of fs.existsSync(dir) ? fs.readdirSync(dir) : []) {
    const hit = /^(\d{3})\.(\d+)\.(intent|result|resolved|accepted)$/.exec(f);
    if (!hit) continue;
    const seq = Number(hit[1]);
    if (!by.has(seq)) by.set(seq, new Map());
    const a = by.get(seq).get(Number(hit[2])) || { n: Number(hit[2]) };
    const text = fs.readFileSync(path.join(dir, f), 'utf8');
    try { a[hit[3]] = JSON.parse(text); } catch (e) {
      if (hit[3] === 'accepted') refuse(`refused: the record ${f} cannot be read (${e.message})`);
      throw e;
    }
    by.get(seq).set(a.n, a);
  }
  return (seq) => [...(by.get(seq) || new Map()).values()].sort((x, y) => x.n - y.n);
}

// The accepted record of a list entry, or null. Only the record of the last attempt counts, and never for an apply.
function acceptedOf(attemptsOf, e) {
  const r = attemptsOf(e.seq).slice(-1).map((a) => a.accepted).find((x) => x);
  if (!r || r.seq !== e.seq) return null;
  if (e.kind !== 'read' || r.kind !== e.kind) return null;
  if (r.path !== e.path) return null;
  if (r.file_md5 !== e.md5) return null;
  return r;
}

const isDone = (attemptsOf, e) => attemptsOf(e.seq).some((a) => a.intent && a.intent.path === e.path && a.intent.file_md5 === e.md5
  && ((a.result && a.result.cls === 'ok') || (a.resolved && a.resolved.verdict === 'applied'))) || acceptedOf(attemptsOf, e) !== null;

async function run(opts) {
  for (const k of ['argv', 'env', 'post', 'readToken', 'root', 'now', 'git', 'repo']) {
    if (opts[k] === undefined) throw new Error(`run(): ${k} is required`);
  }
  const { argv, env, post, readToken, root, now, git, repo } = opts;
  const print = opts.print || ((s) => process.stdout.write(`${s}\n`));
  const armFile = path.join(root, ARM_REL);
  const dir = path.join(root, LOG_REL);
  let sent = false;
  try {
    for (const name of REFUSE_ENV) if (env[name] !== undefined) refuse(`refused: environment variable ${name} is set`);
    const [cmd, ...args] = argv;
    if (cmd === 'arm') {
      const [listMd5, commit, notice, hoursArg] = args;
      const hours = hoursArg === undefined ? 8 : Number(hoursArg);
      if (!/^[0-9a-f]{32}$/.test(listMd5 || '') || !/^[0-9a-f]{40}$/.test(commit || '') || !/^[0-9a-f]{8}$/.test(notice || '')
        || !Number.isInteger(hours) || hours < 1 || hours > 12) refuse('refused: usage arm <list-md5> <commit> <notice-row-8hex> [hours 1-12]');
      if (fs.existsSync(armFile)) refuse('refused: an arm already exists');
      if (readList(repo).md5 !== listMd5) refuse('refused: list md5 differs from the list file');
      fs.mkdirSync(path.dirname(armFile), { recursive: true, mode: 0o700 });
      writeDurable(armFile, JSON.stringify({ list_md5: listMd5, commit, notice, created: now(), expires: now() + hours * 3600000 }));
      print(`PRODUCTION armed: list ${listMd5} commit ${commit} for ${hours} h`);
      return 0;
    }
    if (cmd === 'resolve') return resolve(args, dir, readList(repo), now, print);
    if (cmd === 'accept') return accept(args, dir, readList(repo), now, print);
    if (cmd !== 'next' && cmd !== 'state') refuse('refused: usage arm | next | state | resolve | accept');
    // arm
    if (!fs.existsSync(armFile)) refuse('refused: no arm');
    const arm = JSON.parse(fs.readFileSync(armFile, 'utf8'));
    if (now() >= arm.expires) { fs.rmSync(armFile, { force: true }); refuse('refused: the arm has expired (deleted)'); }
    // checkout
    if (git(['rev-parse', 'HEAD'], repo).trim() !== arm.commit) refuse('refused: HEAD is not the armed commit');
    if (git(['status', '--porcelain'], repo).trim() !== '') refuse('refused: the checkout has changes');
    if (path.resolve(git(['rev-parse', '--show-toplevel'], repo).trim()) !== path.resolve(repo)) refuse('refused: not the checkout root');
    // list and md5
    const list = readList(repo);
    if (list.md5 !== arm.list_md5) refuse('refused: list md5 differs from the arm');
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
    const lockFile = path.join(dir, 'lock');
    try { fs.closeSync(fs.openSync(lockFile, 'wx', 0o600)); } catch (e) { refuse('refused: another run holds the lock (a stale lock is removed by hand)'); }
    try {
      const attemptsOf = readAttempts(dir);
      const done = (e) => isDone(attemptsOf, e);
      let entry;
      let tag;
      if (cmd === 'state') {
        entry = list.entries[0];
        if (!entry || entry.kind !== 'read' || !entry.path.endsWith('/probe-session.sql')) refuse('refused: entry 1 is not the session probe');
        tag = `state-${now()}`;
        for (const e of list.entries) {
          const r = acceptedOf(attemptsOf, e);
          if (r) print(`PRODUCTION entry ${pad(e.seq)} accepted, not ok: attempt ${r.attempt} refused ${r.sqlstate}, notice row ${r.notice}`);
        }
      } else {
        entry = list.entries.find((e) => !done(e));
        if (!entry) {
          fs.rmSync(armFile, { force: true });
          if (list.entries.some((e) => acceptedOf(attemptsOf, e))) refuse('refused: every entry is ok or accepted (arm deleted)');
          refuse('refused: every entry has an ok result (arm deleted)');
        }
        const last = attemptsOf(entry.seq).pop();
        if (last && !last.resolved) {
          if (!last.result) fs.rmSync(armFile, { force: true });
          if (!last.result || last.result.cls === 'unknown') refuse(`refused: entry ${pad(entry.seq)} has no known result; state read and resolve first`);
          if (last.result.cls !== 'ok' && last.result.time >= arm.created) refuse(`refused: entry ${pad(entry.seq)} was refused under this arm; resolve or a new arm first`);
        }
        tag = `${pad(entry.seq)}.${last ? last.n + 1 : 1}`;
      }
      const buf = fs.readFileSync(path.join(repo, entry.path));
      const fileMd5 = md5(buf);
      if (fileMd5 !== entry.md5 || buf.length !== entry.bytes) refuse(`refused: ${entry.path} md5 ${fileMd5} is not the listed ${entry.md5}`);
      const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(buf);
      const prefix = entry.kind === 'apply' ? APPLY_PREFIX : READ_PREFIX;
      const query = prefix + text;
      const sentBuf = Buffer.from(query, 'utf8');
      if (!sentBuf.equals(Buffer.concat([Buffer.from(prefix, 'utf8'), buf]))) refuse(`refused: ${entry.path} does not re-encode to its bytes`);
      const sentMd5 = md5(sentBuf);
      const token = await readToken();
      print(`PRODUCTION ${PROD_REF} ${tag} ${entry.kind} ${entry.path} file-md5 ${fileMd5} sent-md5 ${sentMd5}`);
      const started = now();
      writeDurable(path.join(dir, `${tag}.intent`), JSON.stringify({ time: started, seq: entry.seq, kind: entry.kind, path: entry.path,
        file_md5: fileMd5, sent_md5: sentMd5, commit: arm.commit, list_md5: list.md5 }));
      sent = true;
      let res;
      let error = null;
      let timer;
      const timeout = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('client timeout')), TIMEOUT_MS); });
      try {
        res = await Promise.race([post({ host: API_HOST, path: QUERY_PATH, token, body: JSON.stringify({ query }), timeoutMs: TIMEOUT_MS }), timeout]);
      } catch (e) { error = String((e && (e.code || e.message)) || e); } finally { clearTimeout(timer); }
      const answer = res && Buffer.isBuffer(res.body) ? res.body : Buffer.alloc(0);
      writeDurable(path.join(dir, `${tag}.answer`), answer);
      const c = res && !error ? classify(res.status, answer) : { cls: 'unknown' };
      const firstLock = c.cls === 'refused' && RESEND_SQLSTATES.includes(c.sqlstate) && cmd === 'next'
        && !attemptsOf(entry.seq).some((a) => a.result && a.result.time >= arm.created && RESEND_SQLSTATES.includes(a.result.sqlstate));
      writeDurable(path.join(dir, `${tag}.result`), JSON.stringify({ time: now(), status: res ? res.status : null, cls: c.cls,
        sqlstate: c.sqlstate || null, elapsed_ms: now() - started, error }));
      print(answer.toString('utf8'));
      if (c.cls !== 'ok' && !firstLock) fs.rmSync(armFile, { force: true });
      if (c.cls === 'ok' && cmd === 'next' && list.entries.every((e) => e === entry || done(e))) fs.rmSync(armFile, { force: true });
      print(`PRODUCTION ${tag} result ${c.cls}${c.sqlstate ? ` ${c.sqlstate}` : ''}${error ? ` (${error})` : ''}${c.cls !== 'ok' && !firstLock ? '; arm deleted' : ''}`);
      return { ok: 0, refused: 2, unknown: 3 }[c.cls];
    } finally { fs.rmSync(lockFile, { force: true }); }
  } catch (e) {
    print(e instanceof Refusal ? e.message : `error: ${e && e.message}`);
    return sent ? 3 : 1;
  }
}

function resolve(args, dir, list, now, print) {
  const seq = Number(args[0]);
  const verdict = ['applied', 'not-applied'].includes(args[1]) ? args[1] : null;
  const readArg = args[args.indexOf('--read') + 1];
  if (!list.entries[seq - 1] || args.indexOf('--read') < 1 || !readArg) refuse('refused: usage resolve <seq> [applied|not-applied] --read <answer>');
  const last = readAttempts(dir)(seq).pop();
  if (!last || last.resolved || (last.result && last.result.cls === 'ok')) refuse(`refused: entry ${pad(seq)} has nothing to resolve`);
  const lockRefusal = last.result && last.result.cls === 'refused' && RESEND_SQLSTATES.includes(last.result.sqlstate);
  if (!lockRefusal && !verdict) refuse('refused: say applied or not-applied');
  if (list.entries[seq - 1].kind === 'read' && verdict === 'applied') refuse('refused: a read changes nothing; say not-applied');
  if (lockRefusal && verdict === 'applied') refuse('refused: a refused call was rolled back; it cannot be applied');
  if (last.result && last.result.cls === 'refused' && !lockRefusal) refuse('refused: a refusal needs the owner and a new arm, not resolve');
  const hit = /^(state-\d+)\.answer$/.exec(path.basename(readArg));
  if (!hit || path.resolve(path.dirname(readArg)) !== path.resolve(dir)) refuse('refused: --read must name a state-*.answer of this sitting');
  const rr = path.join(dir, `${hit[1]}.result`);
  const r = fs.existsSync(rr) ? JSON.parse(fs.readFileSync(rr, 'utf8')) : null;
  if (!r || r.cls !== 'ok' || r.time <= (last.result ? last.result.time : last.intent.time)) refuse('refused: the state read must be ok and logged after the attempt');
  writeDurable(path.join(dir, `${pad(seq)}.${last.n}.resolved`), JSON.stringify({ time: now(), verdict: verdict || 'not-applied', read: path.basename(readArg) }));
  print(`PRODUCTION resolved entry ${pad(seq)} attempt ${last.n}: ${verdict || 'not-applied'}`);
  return 0;
}

function accept(args, dir, list, now, print) {
  const [seqArg, flag, notice] = args;
  const entry = /^\d{1,3}$/.test(seqArg || '') ? list.entries[Number(seqArg) - 1] : undefined;
  if (!entry || args.length !== 3 || flag !== '--notice' || !/^[0-9a-f]{8}$/.test(notice)) refuse('refused: usage accept <seq> --notice <notice-row-8hex>');
  const id = pad(entry.seq);
  if (entry.kind !== 'read') refuse(`refused: entry ${id} is an ${entry.kind}; only a read can be accepted`);
  const sameFile = (a) => a.intent && a.intent.path === entry.path && a.intent.file_md5 === entry.md5;
  const attemptsOf = readAttempts(dir);
  const attempts = attemptsOf(entry.seq);
  if (attempts.some((a) => sameFile(a) && a.result && a.result.cls === 'ok')) refuse(`refused: entry ${id} already has an ok result`);
  const last = attempts.pop();
  if (!last) refuse(`refused: entry ${id} has no attempt to accept`);
  if (!sameFile(last)) refuse(`refused: the last attempt of entry ${id} sent another file than the list names`);
  if (last.intent.kind !== 'read') refuse(`refused: the last attempt of entry ${id} was sent as an ${last.intent.kind}; only a read can be accepted`);
  const result = last.result || { cls: 'unknown' };
  if (result.cls !== 'refused') refuse(`refused: entry ${id} has no known result; state read and resolve first`);
  if (RESEND_SQLSTATES.includes(result.sqlstate)) refuse(`refused: entry ${id} was refused on a lock (${result.sqlstate}); resolve and re-send it`);
  const tag = `${id}.${last.n}`;
  if (last.accepted !== undefined) refuse(`refused: ${tag}.accepted already exists`);
  // Everything that can fail is read before the record is written.
  const message = JSON.parse(fs.readFileSync(path.join(dir, `${tag}.answer`), 'utf8')).message.trim();
  const after = list.entries.find((e) => e !== entry && !isDone(attemptsOf, e));
  writeDurable(path.join(dir, `${tag}.accepted`), JSON.stringify({ time: now(), seq: entry.seq, kind: entry.kind, path: entry.path,
    file_md5: entry.md5, notice, attempt: last.n, sqlstate: result.sqlstate, list_md5: list.md5 }));
  print(`PRODUCTION accepted entry ${id} attempt ${last.n} (refused ${result.sqlstate}), notice row ${notice}`);
  print(`PRODUCTION refused answer ${result.sqlstate}: ${message}`);
  print(after ? `PRODUCTION next entry ${pad(after.seq)} ${after.kind} ${after.path}` : 'PRODUCTION no entry left to send');
  return 0;
}

function httpsPost({ host, path: p, token, body, timeoutMs }) {
  return new Promise((resolveP, reject) => {
    const req = https.request({ host, path: p, method: 'POST', timeout: timeoutMs, headers: {
      Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolveP({ status: res.statusCode, body: Buffer.concat(chunks) }));
      res.on('error', reject);
    });
    req.on('timeout', () => req.destroy(new Error('socket timeout')));
    req.on('error', reject);
    req.end(body);
  });
}

function readKeychainToken() {
  const raw = execFileSync('/usr/bin/security', ['find-generic-password', '-s', 'Supabase CLI', '-w'],
    { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
  const p = 'go-keyring-base64:';
  return raw.startsWith(p) ? Buffer.from(raw.slice(p.length), 'base64').toString('utf8') : raw;
}

async function main() {
  process.exitCode = await run({ argv: process.argv.slice(2), env: process.env, post: httpsPost, readToken: readKeychainToken,
    root: os.homedir(), now: Date.now, git: (a, cwd) => execFileSync('git', a, { cwd, encoding: 'utf8' }),
    repo: path.resolve(__dirname, '..', '..') });
}

if (require.main === module) main();

module.exports = { run, httpsPost, classify, PROD_REF, API_HOST, QUERY_PATH, APPLY_PREFIX, READ_PREFIX, TIMEOUT_MS, ARM_REL, LOG_REL, LIST_REL, REFUSE_ENV };
