import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { closeSync, existsSync, mkdirSync, openSync, readFileSync, realpathSync, renameSync, statSync, unlinkSync, writeFileSync } from 'node:fs'
import { connect as netConnect } from 'node:net'
import { homedir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { resolveStateDir } from './diagnostics.js'
const HERE = dirname(fileURLToPath(import.meta.url))
const MONOREPO_ROOT = join(HERE, '..', '..', '..')
const MONOREPO_ARGO_BIN = join(MONOREPO_ROOT, 'bin', 'argo')
const DAEMON_SUBS = new Set(['search', 'clarify', 'evidence', 'paths', 'doctor', 'stats', 'budget', 'cite', 'list-engines', '--list-engines', 'fetch', 'extract', 'preflight', 'seek', 'research', 'wide-research'])
const CLI_CACHEABLE_SUBS = new Set(['search', 'clarify', 'paths', 'stats', 'budget', 'list-engines', '--list-engines', 'seek', 'research', 'wide-research'])
const STATEFUL_RESEARCH_FLAGS = new Set(['--write-report', '--write-html', '--pointer-only', '--auto-note', '--allow-recompute', '--run-dir', '--archive-dir', '--archive-tag', '--archive-note', '--search-archive', 'merge', 'followup'])
const CLI_CACHE_TTL_MS = 60_000
const CLI_CACHE_MAX = 256
const cliResultCache = new Map()
const cliInflight = new Map()
export function clearCliCache() { cliResultCache.clear(); cliInflight.clear(); _basePassEnv = null; _baseEnvTs = 0; _cachedSockPointer = null; _cachedSockPath = null; _cachedSockTs = 0 }
let _cachedSockPointer = null
let _cachedSockPath = null
let _cachedSockTs = 0
const TRUTHY_FLAGS = new Set(['1', 'true', 'yes', 'on', 'y', 't'])
function isTruthyFlag(env, key) {
  const raw = Object.prototype.hasOwnProperty.call(env, key) ? env[key] : process.env[key]
  return TRUTHY_FLAGS.has(String(raw ?? '').trim().toLowerCase())
}
function resolveDaemonSockPath(env = {}) {
  if (process.platform === 'win32') return null; if (env.ARGO_BIN || process.env.ARGO_BIN) return null
  if (isTruthyFlag(env, 'ARGO_NO_DAEMON')) return null; if (!existsSync(MONOREPO_ARGO_BIN)) return null
  const now = Date.now()
  if (_cachedSockPath && (now - _cachedSockTs) < 2000 && !env.ARGO_STATE_DIR) return _cachedSockPath
  if (!_cachedSockPointer || env.ARGO_STATE_DIR) {
    try {
      const realRoot = realpathSync(MONOREPO_ROOT); const tag = createHash('sha1').update(realRoot).digest('hex').slice(0, 12); const root = (env.ARGO_STATE_DIR || process.env.ARGO_STATE_DIR || '').trim()
        || join((process.env.XDG_CACHE_HOME || '').trim() || join(homedir(), '.cache'), 'unified-search')
      const ptr = join(root, `.daemon_sock-${tag}`)
      if (!env.ARGO_STATE_DIR) _cachedSockPointer = ptr
      const sp = readFileSync(ptr, 'utf8').trim()
      if (sp && existsSync(sp)) { if (!env.ARGO_STATE_DIR) { _cachedSockPath = sp; _cachedSockTs = now }; return sp }
      return null
    } catch { return null }
  }
  try {
    const sp = readFileSync(_cachedSockPointer, 'utf8').trim()
    if (sp && existsSync(sp)) { _cachedSockPath = sp; _cachedSockTs = now; return sp }
    _cachedSockPath = null; return null
  } catch { _cachedSockPath = null; return null }
}
const ENV_KEY_RE = /^(?:ARGO_|UNIFIED_SEARCH_|(?:HTTP|HTTPS|NO|ALL)_PROXY$)|(?:_KEY|_TOKEN|_SECRET|_PASSWORD|_APIKEY)$/i
let _baseEnvTs = 0
let _basePassEnv = null
let _baseEnvSig = ''
function getBasePassEnv() {
  const now = Date.now()
  if (_basePassEnv !== null && (now - _baseEnvTs) < 1000) return { env: _basePassEnv, sig: _baseEnvSig }
  const out = {}
  const keys = []
  for (const k of Object.keys(process.env)) {
    const v = process.env[k]
    if (v != null && ENV_KEY_RE.test(k)) { out[k] = String(v); keys.push(k) }
  }
  keys.sort()
  _basePassEnv = out
  _baseEnvSig = keys.map(k => `${k}=${out[k]}`).join('\0')
  _baseEnvTs = now
  return { env: out, sig: _baseEnvSig }
}
function extractPassEnv(env = {}) {
  const { env: base } = getBasePassEnv()
  const extraKeys = Object.keys(env)
  if (extraKeys.length === 0) return base
  const passEnv = { ...base }
  for (const k of extraKeys) {
    const v = env[k]
    if (v != null && ENV_KEY_RE.test(k)) passEnv[k] = String(v)
  }
  return passEnv
}
function computeSeekStamp(args) {
  let dir = '.'
  for (let i = 1; i < args.length; i++) {
    if ((args[i] === '--path' || args[i] === '-p') && i + 1 < args.length) { dir = args[i + 1]; break }
    if (args[i].startsWith('--path=')) { dir = args[i].slice(7); break }
  }
  if (dir === '~') dir = homedir()
  else if (dir.startsWith('~/') || dir.startsWith('~\\')) dir = join(homedir(), dir.slice(2))
  let m1 = 0; let m2 = 0
  try { m1 = statSync(dir).mtimeMs } catch {}
  try { m2 = Math.max(m2, statSync(join(dir, '.git', 'index')).mtimeMs) } catch {}
  try { m2 = Math.max(m2, statSync(join(dir, '.git', 'HEAD')).mtimeMs) } catch {}
  return `${m1}:${m2}`
}
function computeCliCacheKey(args, env = {}) {
  const sub = args[0]
  if (!CLI_CACHEABLE_SUBS.has(sub)) return null
  for (let i = 1; i < args.length; i++) {
    const a = args[i]
    if (a === '--no-cache' || a === '--refresh' || a === '--live' || a === '-h' || a === '--help') return null
    if ((sub === 'research' || sub === 'wide-research') && (STATEFUL_RESEARCH_FLAGS.has(a) || a.startsWith('--run-dir=') || a.startsWith('--archive-dir=') || a.startsWith('--archive-tag=') || a.startsWith('--archive-note=') || a.startsWith('--search-archive='))) return null
  }
  if (isTruthyFlag(env, 'ARGO_NO_CACHE')) return null
  const extraKeys = Object.keys(env)
  const stamp = sub === 'seek' ? `\x02${computeSeekStamp(args)}` : ''
  if (extraKeys.length === 0) return `${args.join('\0')}\x01${getBasePassEnv().sig}${stamp}`
  const passEnv = extractPassEnv(env)
  const envSig = Object.keys(passEnv).sort().map(k => `${k}=${passEnv[k]}`).join('\0')
  return `${args.join('\0')}\x01${envSig}${stamp}`
}
function tryDaemonRpc(args, { env = {}, timeoutMs = 30000, signal = null, stdin = undefined } = {}) {
  let sub = args[0]; if (!DAEMON_SUBS.has(sub)) return Promise.resolve(null); let rest = args.slice(1)
  if (sub === 'list-engines' || sub === '--list-engines') { sub = 'search'; rest = ['--list-engines', ...rest] }
  if (rest.some(a => a === '-h' || a === '--help' || a === '--schema')) return Promise.resolve(null)
  const sockPath = resolveDaemonSockPath(env); if (!sockPath) return Promise.resolve(null)
  const passEnv = extractPassEnv(env)
  const wantsYaml = rest.some((a, idx) => a === '--explain' || a === '--yaml' || a === '--format=yaml' || (a === '--format' && rest[idx + 1] === 'yaml')); const defaults = (sub === 'search' || sub === 'clarify' || sub === 'stats' || sub === 'research') && !wantsYaml ? ['--json'] : []
  const payload = JSON.stringify({
    op: 'run', script: sub, args: [...defaults, ...rest],
    cwd: process.cwd(), env: passEnv, send_timeout: Math.ceil(timeoutMs / 1000) + 5,
    ...(typeof stdin === 'string' ? { stdin } : {}),
  }) + '\n'
  return new Promise((resolve) => {
    if (signal?.aborted) { resolve(null); return }
    let done = false; const chunks = []; const sock = netConnect(sockPath)
    const finish = (val) => {
      if (done) return; done = true; clearTimeout(timer)
      signal?.removeEventListener('abort', onAbort)
      sock.destroy(); resolve(val)
    }
    const timer = setTimeout(() => finish(null), timeoutMs); if (typeof timer.unref === 'function') timer.unref(); const onAbort = () => finish(null)
    signal?.addEventListener('abort', onAbort, { once: true })
    sock.on('error', () => { _cachedSockPath = null; finish(null) }); sock.on('connect', () => sock.write(payload))
    sock.on('data', (d) => {
      chunks.push(d)
      if (d.includes(10)) {
        try {
          const resp = JSON.parse(Buffer.concat(chunks).toString('utf8')); if (resp && resp.ok) finish(resp)
          else finish(null)
        } catch { finish(null) }
      }
    })
    sock.on('end', () => finish(null))
  })
}
const INSTALL_VENV_ARGO_BIN = join(homedir(), '.local', 'share', 'argo', '.venv', 'bin', 'argo')
const INSTALL_VENV_ARGO_BIN_WIN = join(
  process.env.LOCALAPPDATA || join(homedir(), 'AppData', 'Local'),
  'argo', '.venv', 'Scripts', 'argo.exe',
)
export const WATCH_STORE_FILE = join(homedir(), '.config', 'argo', 'workbench-watches.json')
export function mergedLaunchdPath(env = {}, platform = process.platform) {
  const basePath = env.PATH || env.Path || process.env.PATH || process.env.Path || ''; if (platform === 'win32') return basePath
  const extraPath = ['/opt/homebrew/bin', '/usr/local/bin', join(homedir(), '.local', 'bin')].join(':')
  return basePath ? `${extraPath}:${basePath}` : extraPath
}
export function resolveArgoBin(env = {}, platform = process.platform) {
  const explicit = env.ARGO_BIN || process.env.ARGO_BIN; if (explicit) return explicit; if (existsSync(MONOREPO_ARGO_BIN)) return MONOREPO_ARGO_BIN
  if (platform === 'win32' && existsSync(INSTALL_VENV_ARGO_BIN_WIN)) return INSTALL_VENV_ARGO_BIN_WIN; if (existsSync(INSTALL_VENV_ARGO_BIN)) return INSTALL_VENV_ARGO_BIN; return 'argo'
}
export function resolveSpawnCommand(bin, args = [], env = {}, platform = process.platform) {
  if (platform === 'win32' && (/[\\/]bin[\\/]argo$/i.test(bin) || /\.py$/i.test(bin))) {
    const py = env.ARGO_PYTHON || process.env.ARGO_PYTHON || 'python'
    return { cmd: py, argv: [bin, ...args] }
  }
  return { cmd: bin, argv: args }
}
export async function runArgoCli(args, { env = {}, stdin = null, timeoutMs = 30000, signal = null } = {}) {
  if (signal?.aborted) throw new Error('aborted')
  const stdinText = stdin === null || stdin === undefined ? null : (typeof stdin === 'string' ? stdin : JSON.stringify(stdin))
  const hasStdin = stdinText !== null
  const useCache = !hasStdin && !/** @type {Record<string, any>} */ (env).ARGO_BIN && !process.env.ARGO_BIN
  const ckey = useCache ? computeCliCacheKey(args, env) : null
  if (ckey !== null) {
    const hit = cliResultCache.get(ckey)
    if (hit !== undefined && (Date.now() - hit.ts) < CLI_CACHE_TTL_MS) {
      cliResultCache.delete(ckey); cliResultCache.set(ckey, hit)
      return structuredClone(hit.value)
    }
    if (!signal) {
      const inflight = cliInflight.get(ckey)
      if (inflight !== undefined) return inflight.then(v => structuredClone(v))
    }
  }
  let exitCode = 0
  const execPromise = (async () => {
    if (!hasStdin || String(args[0] || '') === 'evidence') {
      const rpc = await tryDaemonRpc(args, { env, timeoutMs, signal, stdin: stdinText ?? undefined })
      if (rpc) {
        exitCode = Number(rpc.exit_code || 0)
        const text = String(rpc.stdout || '').trim()
        if (rpc.exit_code && !text) throw new Error(String(rpc.stderr || '').trim() || `argo exit ${rpc.exit_code}`)
        try { return JSON.parse(text || '{}') } catch { throw new Error(`invalid json from argo ${args[0] || ''}`) }
      }
    }
    const mergedPath = mergedLaunchdPath(env)
    return new Promise((resolve, reject) => {
      if (signal?.aborted) { reject(new Error('aborted')); return }
      const bin = resolveArgoBin({ ...env, PATH: mergedPath })
      const { cmd, argv } = resolveSpawnCommand(bin, args, env)
      const child = spawn(cmd, argv, {
        env: { ...process.env, ...env, PATH: mergedPath },
        stdio: ['pipe', 'pipe', 'pipe'],
      })
      const MAX_CLI_BYTES = 8 * 1024 * 1024
      const out = []; const err = []
      let outBytes = 0; let errBytes = 0; let settled = false
      const killWithFallback = () => {
        try { child.kill('SIGTERM') } catch {}
        const kt = setTimeout(() => { try { child.kill('SIGKILL') } catch {} }, 2000)
        if (typeof kt.unref === 'function') kt.unref()
      }
      const finishErr = (error) => {
        if (settled) return
        settled = true
        clearTimeout(timer)
        signal?.removeEventListener('abort', onAbort)
        reject(error)
      }
      const timer = setTimeout(() => {
        killWithFallback()
        finishErr(new Error(`argo ${args[0] || ''} timeout (${timeoutMs}ms)`))
      }, timeoutMs)
      if (typeof timer.unref === 'function') timer.unref()
      const onAbort = () => { killWithFallback(); finishErr(new Error('aborted')) }
      signal?.addEventListener('abort', onAbort, { once: true })
      child.stdout.on('data', d => {
        outBytes += d.length
        if (outBytes > MAX_CLI_BYTES) {
          killWithFallback()
          finishErr(new Error(`argo ${args[0] || ''} stdout exceeded ${MAX_CLI_BYTES} bytes`))
          return
        }
        out.push(d)
      })
      child.stderr.on('data', d => {
        if (errBytes < 256 * 1024) {
          errBytes += d.length
          err.push(d)
        }
      })
      child.on('error', (e) => {
        finishErr(e)
      })
      child.on('close', (code) => {
        if (settled) return
        settled = true
        clearTimeout(timer)
        signal?.removeEventListener('abort', onAbort)
        exitCode = Number(code || 0)
        const text = Buffer.concat(out).toString('utf8').trim()
        if (code !== 0 && !text) {
          reject(new Error(Buffer.concat(err).toString('utf8').trim() || `argo exit ${code}`))
          return
        }
        try {
          resolve(JSON.parse(text || '{}'))
        } catch {
          reject(new Error(`invalid json from argo ${args[0] || ''}`))
        }
      })
      child.stdin.on('error', () => {})
      if (stdinText !== null) {
        child.stdin.end(stdinText)
      } else { child.stdin.end() }
    })
  })()
  if (ckey !== null) {
    if (!signal) cliInflight.set(ckey, execPromise)
    try {
      const value = await execPromise
      if (exitCode === 0) {
        cliResultCache.delete(ckey)
        if (cliResultCache.size >= CLI_CACHE_MAX) cliResultCache.delete(cliResultCache.keys().next().value)
        cliResultCache.set(ckey, { ts: Date.now(), value: structuredClone(value) })
      }
      return value
    } finally {
      if (!signal && cliInflight.get(ckey) === execPromise) cliInflight.delete(ckey)
    }
  }
  return execPromise
}
const staticAssetCache = new Map()
export function readStaticAssetCached(filePath) {
  const st = statSync(filePath); const hit = staticAssetCache.get(filePath)
  if (hit && hit.mtimeMs === st.mtimeMs && hit.size === st.size) { return hit.text }
  const text = readFileSync(filePath, 'utf8')
  staticAssetCache.set(filePath, { mtimeMs: st.mtimeMs, size: st.size, text })
  return text
}
export function loadWatches(file = WATCH_STORE_FILE) {
  try {
    const raw = readFileSync(file, 'utf8'); const parsed = JSON.parse(raw); return Array.isArray(parsed) ? parsed : []
  } catch { return [] }
}
export function saveWatches(items, file = WATCH_STORE_FILE) {
  try {
    mkdirSync(dirname(file), { recursive: true })
    const uniq = `${process.pid}.${Date.now()}.${Math.random().toString(36).slice(2, 6)}`
    const tmp = `${file}.tmp.${uniq}`
    writeFileSync(tmp, JSON.stringify(items, null, 2), 'utf8'); renameSync(tmp, file)
  } catch {  }
}
export function acquireStateFileLock(file, staleMs = 5 * 60 * 1000) {
  try {
    mkdirSync(dirname(file), { recursive: true })
    return { fd: openSync(file, 'wx'), lockFile: file }
  } catch (err) {
    if (err?.code !== 'EEXIST') return null
    try {
      if (Date.now() - statSync(file).mtimeMs > staleMs) {
        unlinkSync(file)
        return { fd: openSync(file, 'wx'), lockFile: file }
      }
    } catch {  }
    return null
  }
}
export function releaseStateFileLock(lock) {
  if (!lock) return
  try { closeSync(lock.fd) } catch {  }
  try { unlinkSync(lock.lockFile) } catch {  }
}
export function mutateWatches(mutator, file = WATCH_STORE_FILE) {
  const lock = acquireStateFileLock(`${file}.lock`)
  if (!lock) return null
  try {
    const next = mutator(loadWatches(file)); if (Array.isArray(next)) saveWatches(next, file); return Array.isArray(next) ? next : loadWatches(file)
  } finally { releaseStateFileLock(lock) }
}
export function breakerFilePath() { return join(resolveStateDir(), 'circuit_breaker.json') }
