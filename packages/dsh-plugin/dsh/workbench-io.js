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
const DAEMON_SUBS = new Set(['search', 'clarify', 'paths', 'doctor', 'stats', 'budget', 'cite'])
let _cachedSockPointer = null
function resolveDaemonSockPath(env = {}) {
  if (process.platform === 'win32') return null; if (env.ARGO_BIN || process.env.ARGO_BIN) return null; const noD = String(env.ARGO_NO_DAEMON || process.env.ARGO_NO_DAEMON || '').trim().toLowerCase()
  if (noD === '1' || noD === 'true' || noD === 'yes') return null; if (!existsSync(MONOREPO_ARGO_BIN)) return null
  if (!_cachedSockPointer) {
    try {
      const realRoot = realpathSync(MONOREPO_ROOT); const tag = createHash('sha1').update(realRoot).digest('hex').slice(0, 12); const root = (env.ARGO_STATE_DIR || process.env.ARGO_STATE_DIR || '').trim()
        || join((process.env.XDG_CACHE_HOME || '').trim() || join(homedir(), '.cache'), 'unified-search')
      _cachedSockPointer = join(root, `.daemon_sock-${tag}`)
    } catch { return null }
  }
  try {
    const sp = readFileSync(_cachedSockPointer, 'utf8').trim(); return sp && existsSync(sp) ? sp : null
  } catch { return null }
}
function tryDaemonRpc(args, { env = {}, timeoutMs = 30000, signal = null } = {}) {
  const sub = args[0]; if (!DAEMON_SUBS.has(sub)) return Promise.resolve(null); const rest = args.slice(1); if (rest.some(a => a === '-h' || a === '--help' || a === '--schema')) return Promise.resolve(null)
  const sockPath = resolveDaemonSockPath(env); if (!sockPath) return Promise.resolve(null)
  const passEnv = {}
  for (const [k, v] of Object.entries({ ...process.env, ...env })) {
    if (v != null && (k.startsWith('ARGO_') || k.startsWith('UNIFIED_SEARCH_') || /^(HTTP|HTTPS|NO|ALL)_PROXY$/i.test(k))) { passEnv[k] = String(v) }
  }
  const wantsYaml = rest.some(a => a === '--explain' || a === '--yaml' || a === '--format=yaml'); const defaults = (sub === 'search' || sub === 'clarify' || sub === 'stats') && !wantsYaml ? ['--json'] : []
  const payload = JSON.stringify({
    op: 'run', script: sub, args: [...defaults, ...rest],
    cwd: process.cwd(), env: passEnv, send_timeout: Math.ceil(timeoutMs / 1000) + 5,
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
    sock.on('error', () => finish(null)); sock.on('connect', () => sock.write(payload))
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
  if (stdin === null || stdin === undefined) {
    const rpc = await tryDaemonRpc(args, { env, timeoutMs, signal })
    if (rpc) {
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
    const out = []; const err = []
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      child.kill('SIGTERM')
      reject(new Error(`argo ${args[0] || ''} timeout (${timeoutMs}ms)`))
    }, timeoutMs)
    if (typeof timer.unref === 'function') timer.unref()
    const onAbort = () => { clearTimeout(timer); child.kill('SIGTERM'); reject(new Error('aborted')) }
    signal?.addEventListener('abort', onAbort, { once: true })
    child.stdout.on('data', d => out.push(d)); child.stderr.on('data', d => err.push(d))
    child.on('error', (e) => {
      clearTimeout(timer)
      signal?.removeEventListener('abort', onAbort)
      reject(e)
    })
    child.on('close', (code) => {
      clearTimeout(timer)
      signal?.removeEventListener('abort', onAbort)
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
    if (stdin !== null && stdin !== undefined) {
      child.stdin.end(typeof stdin === 'string' ? stdin : JSON.stringify(stdin))
    } else { child.stdin.end() }
  })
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
