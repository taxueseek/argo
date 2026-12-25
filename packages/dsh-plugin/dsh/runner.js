import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { createRequire } from 'node:module'
import { homedir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { NATIVE_TOOLS as NATIVE_TOOL_SPECS } from './native-tools.mjs'
const require = createRequire(import.meta.url)
function resolvePluginVersion() {
  try {
    const pkg = require('../package.json'); if (typeof pkg?.version === 'string' && pkg.version !== '') return pkg.version
  } catch {  }
  return '0.0.0-unknown'
}
export const PLUGIN_VERSION = resolvePluginVersion()
export const MCP_CHILD_TOOLS = Object.keys(NATIVE_TOOL_SPECS).map(name => `mcp__argo__${name}`)
export const DEFAULT_CHILD_TOOLS = Object.freeze([
  ...MCP_CHILD_TOOLS,
  'argo_search',
  'argo_fetch',
  'web_search',
  'web_fetch',
])
export const DEFAULT_NATIVE_TOOLS = Object.freeze([
  'argo_search',
  'argo_fetch',
  'argo_code',
  'argo_evidence',
  'argo_clarify',
  'argo_crawl',
])
export const DEFAULTS = Object.freeze({
  toolName: 'wide_research',
  provider: 'spawn',
  defaultWorkers: 6,
  maxWorkers: 9,
  maxTracks: 9,
  maxSourcesPerTrack: 5,
  workerMaxTokens: 5_000,
  synthesisMaxTokens: 7_000,
  childToolDeny: [],
  childToolAllow: [...DEFAULT_CHILD_TOOLS],
  searchProviderEnabled: true,
  nativeTools: DEFAULT_NATIVE_TOOLS,
  nativeTimeoutMs: 60_000,
  nativeMaxChars: 24_000,
  searchProviderId: 'argo',
  fetchProviderEnabled: true,
  fetchProviderId: 'argo',
  fetchTimeoutMs: 25_000,
  fetchMaxChars: 50_000,
  selectionPill: true,
  sidebarEntry: true,
  searchCommand: process.env.ARGO_SEARCH_PYTHON || 'npx',
  searchArgs: process.env.ARGO_SEARCH_MCP_SERVER
    ? [process.env.ARGO_SEARCH_MCP_SERVER]
    : ['-y', 'github:taxueseek/argo'],
  searchTimeoutMs: 30_000,
  searchIdleMs: 60_000,
  searchConcurrency: 3,
  reportDir: join(homedir(), '.dsh-research'),
  // <generated:keyrefs> 由 scripts/sync_backends.py 从引擎声明生成，勿手改
  keyRefs: [
    'DEEPSEEK_API_KEY',
    'ARGO_YUANBAO_API_KEY',
    'TAVILY_API_KEY',
    'EXA_API_KEY',
    'BOCHA_API_KEY',
    'BRAVE_API_KEY',
    'TINYFISH_API_KEY',
    'ANYSEARCH_API_KEY',
    'ARGO_GROK_API_KEY',
    'ARGO_PIXIV_REFRESH_TOKEN',
    'CONTEXT_DEV_API_KEY',
    'EASTMONEY_APIKEY',
    'EPOCHAL_API_KEY',
    'FELO_API_KEY',
    'FIRECRAWL_API_KEY',
    'FOURGET_URL',
    'GEMINI_API_KEY',
    'GITHUB_TOKEN',
    'HELVE_API_KEY',
    'KEENABLE_API_KEY',
    'METASO_API_KEY',
    'OCTEN_API_KEY',
    'OPENCORPORATES_API_TOKEN',
    'PARALLEL_API_KEY',
    'QWEATHER_KEY',
    'SAUCENAO_API_KEY',
    'SCIVERSE_API_TOKEN',
    'SEARXNG_URL',
    'SELTZ_API_KEY',
    'SERPAPI_API_KEY',
    'TYPESAFE_API_KEY',
    'UNPAYWALL_EMAIL',
    'WEB_SEARCH_API_KEY',
    'WEREAD_API_KEY',
    'WOLFRAM_APPID',
    'XAI_API_KEY',
    'YDC_API_KEY',
    'ZHIHU_ACCESS_SECRET',
  ],
  // </generated:keyrefs>
  argoEnv: [],
})
const text = (value) => [{ type: 'text', text: value }]
const clip = (value, maximum) => value.length <= maximum ? value : `${value.slice(0, maximum - 1)}…`
const clamp = (value, fallback, minimum, maximum) => Number.isFinite(value)
  ? Math.max(minimum, Math.min(maximum, Math.floor(value)))
  : fallback
export function argoAborted() { const err = new Error('argo search aborted'); err.code = 'WEB_ABORTED'; return err }
export function argoToolError(message) { const err = new Error(message); err.code = 'ARGO_TOOL_ERROR'; return err }
export const stripBoundary = (v) => typeof v === 'string'
  ? v.replace(/<\s*\/?\s*untrusted-web-content\b[^>]*>/gi, '')
  : v
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$/
function mapPublishedAt(value) {
  const text = typeof value === 'string' ? value.trim() : ''
  return text !== '' && ISO_DATE_RE.test(text) ? text.replace(' ', 'T') : undefined
}
function textList(value) {
  if (Array.isArray(value)) return value.filter(item => typeof item === 'string' && item !== '')
  return typeof value === 'string' && value !== '' ? [value] : []
}
export function buildWebSearchContent(payload, sourceCount = 0) {
  const parts = []
  if (sourceCount > 0) parts.push(`${sourceCount} 条来源`)
  const engines = textList(payload?.engines_used ?? payload?.engines ?? payload?.engine)
  if (engines.length > 0) parts.push(`引擎：${engines.slice(0, 4).join('、')}`)
  const loop = payload?.evidence_loop && typeof payload.evidence_loop === 'object' ? payload.evidence_loop : null
  const verified = Number(loop?.verified_count) || 0
  const pending = Number(loop?.pending_count) || 0
  if (verified > 0) parts.push(`已核验 ${verified} 条`)
  if (pending > 0) parts.push(`待核验 ${pending} 条`)
  if (payload?.fetch_required) parts.push('关键结论需抓取全文核对')
  const folded = Number(payload?.syndication_folded) || 0
  if (folded > 0) parts.push(`已合并 ${folded} 条同源通稿`)
  if (parts.length === 0) return undefined
  return `Argo 多源检索：${parts.join('；')}。以下来源按相关度排序，高价值结论请核对原文。`
}
export function mapArgoToWebResult(payload, query) {
  const results = Array.isArray(payload?.results)
    ? payload.results.filter(r => r && typeof r.url === 'string' && r.url !== '')
    : []
  const sources = results.map(r => {
    const source = { url: r.url }
    const title = stripBoundary(r.title); const snippet = stripBoundary(r.snippet); if (typeof title === 'string' && title !== '') source.title = title
    if (typeof snippet === 'string' && snippet !== '') source.snippet = snippet
    const publishedAt = mapPublishedAt(r.published_at)
    if (publishedAt !== undefined) source.publishedAt = publishedAt
    return source
  })
  const content = buildWebSearchContent(payload, sources.length)
  return { ...(content !== undefined ? { content } : {}), sources, truncated: false, engine: payload?.engine ?? 'argo' }
}
let activeEnvResolver = null
export function setEnvResolver(fn) { activeEnvResolver = fn }
export function resetEnvResolver() { activeEnvResolver = null }
export async function resolveEnv(options = {}, config = undefined) {
  if (typeof activeEnvResolver === 'function') { return activeEnvResolver(options, config) }
  return undefined
}
export const mcpPool = []
// 让在途请求自然结束；下一次获取连接时重新解析凭证，不把密钥放进池标识。
let credentialRevision = 0
export function invalidateMcpCredentials() { credentialRevision += 1 }
export function dropFromPool(conn) { const index = mcpPool.indexOf(conn); if (index >= 0) mcpPool.splice(index, 1) }
function computeConfigKey(options = {}) {
  return JSON.stringify([options.command, options.args, options.config?.argoEnv, options.config?.keyRefs, credentialRevision])
}
export function createMcpConnection(options) {
  const { command, args, idleMs, env, envResolver } = options
  const configKey = options.configKey ?? computeConfigKey(options); let proc = null; let initPromise = null; let buffer = ''
  let nextId = 1; let idleTimer = null; let disposed = false
  let claims = 0; const pending = new Map()
  const touchIdle = () => {
    if (idleTimer !== null) clearTimeout(idleTimer)
    if (idleMs > 0) {
      idleTimer = setTimeout(() => {
        if (pending.size > 0 || claims > 0) { touchIdle(); return }
        close()
      }, idleMs)
      if (idleTimer.unref) idleTimer.unref()
    }
  }
  const close = () => {
    if (disposed) return; disposed = true; initPromise = null; if (idleTimer !== null) clearTimeout(idleTimer)
    if (proc !== null) {
      try { proc.kill() } catch {  }
      proc = null
    }
    const err = new Error('argo MCP connection closed'); for (const entry of pending.values()) entry.rej(err); pending.clear(); dropFromPool(conn)
  }
  const send = (method, params, timeoutMs = 0) => {
    touchIdle()
    return new Promise((res, rej) => {
      if (proc === null || proc.stdin.destroyed) {
        rej(new Error('argo MCP process not running'))
        return
      }
      const id = nextId; nextId += 1
      const entry = { res, rej }
      pending.set(id, entry); let reqTimer = null
      if (timeoutMs > 0) {
        reqTimer = setTimeout(() => {
          pending.delete(id)
          const err = new Error(`argo MCP request timed out after ${timeoutMs}ms: ${method}`)
          err.code = 'ARGO_TIMEOUT'; rej(err)
          if (pending.size === 0 || method === 'initialize') close()
        }, timeoutMs)
        if (reqTimer.unref) reqTimer.unref()
      }
      const settle = (fn, value) => { if (reqTimer !== null) clearTimeout(reqTimer); fn(value) }
      entry.res = (v) => settle(res, v); entry.rej = (e) => settle(rej, e)
      Promise.resolve().then(() => {
        if (!pending.has(id)) return
        if (proc === null || proc.stdin.destroyed) { pending.delete(id); entry.rej(new Error('argo MCP process not running')); return }
        try {
          proc.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method, params }) + '\n')
        } catch (err) { pending.delete(id); entry.rej(err) }
      })
    })
  }
  const conn = {
    configKey,
    initialize: (timeoutMs = 0) => {
      if (initPromise !== null) return initPromise
      initPromise = (async () => {
        const spawnEnv = env !== undefined ? env : (typeof envResolver === 'function' ? await envResolver() : undefined); if (disposed) throw argoAborted()
        const winShell = process.platform === 'win32' && /(?:^|[\\/])(?:npx|npm)(?:\.cmd)?$|\.cmd$|\.bat$/i.test(String(command))
        proc = spawn(command, args, {
          stdio: ['pipe', 'pipe', 'pipe'],
          env: spawnEnv ?? process.env,
          ...(winShell ? { shell: true } : {}),
        })
        proc.on('error', () => close()); proc.on('exit', () => close())
        proc.stdin.on('error', () => close())
        proc.stderr.on('data', () => {  })
        proc.stdout.setEncoding('utf8')
        proc.stdout.on('data', (chunk) => {
          buffer += chunk; let nl
          while ((nl = buffer.indexOf('\n')) >= 0) {
            const line = buffer.slice(0, nl).trim(); buffer = buffer.slice(nl + 1); if (line === '') continue; let msg
            try {
              msg = JSON.parse(line)
            } catch { continue }
            const entry = pending.get(msg.id); if (entry === undefined) continue; pending.delete(msg.id); if (msg.error !== undefined) entry.rej(new Error(msg.error.message ?? 'argo MCP error'))
            else entry.res(msg.result)
          }
        })
        await new Promise((res, rej) => { proc.once('spawn', res); proc.once('error', rej) })
        const init = await send('initialize', {
          protocolVersion: '2025-06-18',
          capabilities: {},
          clientInfo: { name: 'argo-dsh', version: PLUGIN_VERSION }
        }, timeoutMs)
        conn.notify('notifications/initialized', {})
        return init
      })()
      return initPromise
    },
    request: (method, params, timeoutMs = 0) => { const p = send(method, params, timeoutMs); if (claims > 0) claims -= 1; return p },
    claim: () => { claims += 1; touchIdle() },
    release: () => { if (claims > 0) claims -= 1; touchIdle() },
    load: () => pending.size + claims,
    hasProcess: () => proc !== null,
    notify: (method, params) => {
      if (proc !== null && !proc.stdin.destroyed) {
        try {
          proc.stdin.write(JSON.stringify({ jsonrpc: '2.0', method, params }) + '\n')
        } catch {  }
      }
    },
    close,
    dispose: close,
  }
  return conn
}
export function initializeWithSignal(conn, initMs, signal, opts = {}) {
  const shared = Boolean(opts?.shared)
  const onCancel = () => { if (!shared) conn.close() }
  if (signal?.aborted) { onCancel(); return Promise.reject(argoAborted()) }
  if (signal === undefined) return conn.initialize(initMs)
  return new Promise((resolve, reject) => {
    const onAbort = () => { onCancel(); reject(argoAborted()) }
    signal.addEventListener('abort', onAbort, { once: true })
    conn.initialize(initMs).then(
      (value) => { signal.removeEventListener('abort', onAbort); resolve(value) },
      (err) => { signal.removeEventListener('abort', onAbort); reject(err) },
    )
  })
}
export async function acquireMcp(options, signal) {
  const max = Math.max(1, Number(options.max) || DEFAULTS.searchConcurrency); const initMs = Math.max(0, Number(options.initMs) || 0); const targetConfigKey = computeConfigKey(options)
  for (const entry of [...mcpPool]) {
    if (entry.load() === 0 && entry.configKey !== undefined && entry.configKey !== targetConfigKey) { dropFromPool(entry); entry.close() }
  }
  const idle = mcpPool.find(entry => entry.load() === 0 && (entry.configKey === undefined || entry.configKey === targetConfigKey))
  if (idle !== undefined) {
    idle.claim()
    try {
      await initializeWithSignal(idle, initMs, signal)
      return idle
    } catch (err) { dropFromPool(idle); idle.close(); if (mcpPool.length >= max) throw err }
  }
  const envCfg = (options.config && ('keyRefs' in options.config || 'argoEnv' in options.config))
    ? options.config
    : undefined
  if (mcpPool.length < max) {
    const conn = createMcpConnection({
      ...options,
      envResolver: () => resolveEnv(options, envCfg),
      configKey: targetConfigKey,
    })
    mcpPool.push(conn); conn.claim()
    try {
      await initializeWithSignal(conn, initMs, signal)
    } catch (err) { dropFromPool(conn); conn.close(); throw err }
    return conn
  }
  const matching = mcpPool.filter(entry => entry.configKey === undefined || entry.configKey === targetConfigKey)
  if (matching.length === 0) {
    const conn = createMcpConnection({
      ...options,
      envResolver: () => resolveEnv(options, envCfg),
      configKey: targetConfigKey,
    })
    mcpPool.push(conn); conn.claim()
    try {
      await initializeWithSignal(conn, initMs, signal)
    } catch (err) { dropFromPool(conn); conn.close(); throw err }
    return conn
  }
  const least = matching.reduce((a, b) => (a.load() <= b.load() ? a : b)); least.claim()
  try {
    await initializeWithSignal(least, initMs, signal, { shared: true })
  } catch (err) {
    least.release()
    if (least.load() === 0) { dropFromPool(least); least.close() }
    throw err
  }
  return least
}
export function disposeSharedMcp() {
  for (const conn of [...mcpPool]) {
    try {
      if (typeof conn.dispose === 'function') conn.dispose()
      else conn.close()
    } catch {  }
  }
  mcpPool.length = 0
}
export function classifyFetchError(err, url) {
  const raw = String(err?.message ?? err ?? ''); const lower = raw.toLowerCase()
  const prefix = (label, hint) => {
    const e = new Error(`argo fetch ${label}: ${hint} (url=${url})`)
    e.code = `ARGO_FETCH_${label.toUpperCase().replace(/-/g, '_')}`
    return e
  }
  if (err?.code === 'WEB_ABORTED' || /abort/i.test(raw)) { return prefix('aborted', 'cancelled by caller') }
  if (err?.code === 'ARGO_TIMEOUT' || /timed out|timeout/i.test(lower)) { return prefix('timeout', 'the page took too long; try a more specific URL or retry') }
  if (/blocked|forbidden|403|robots|captcha|cloudflare|denied/i.test(lower)) { return prefix('blocked', 'the source refused automated access; use a search result URL instead') }
  if (/no readable|no content|nothing extracted|no results|empty/i.test(lower)) { return prefix('empty', 'no readable content was extracted from the page') }
  const e = new Error(`argo fetch failed: ${clip(raw, 300)} (url=${url})`)
  e.code = 'ARGO_FETCH_FAILED'; return e
}
export function mapArgoToWebFetch(payload, requestUrl, maxChars) {
  const url = typeof payload?.url === 'string' && payload.url !== '' ? payload.url : requestUrl; const content = typeof payload?.content === 'string' ? stripBoundary(payload.content) : ''
  const clipped = content.length > maxChars
  return {
    url,
    statusCode: 200,
    body: { kind: 'text', content: clipped ? content.slice(0, maxChars) : content },
    truncated: Boolean(payload?.truncated) || clipped,
  }
}
export async function fetchViaArgo(url, signal, options = {}, deps = {}) {
  const command = options.command ?? DEFAULTS.searchCommand; const args = options.args ?? DEFAULTS.searchArgs; const timeoutMs = options.timeoutMs ?? DEFAULTS.fetchTimeoutMs
  const maxChars = clamp(options.maxChars ?? DEFAULTS.fetchMaxChars,
    DEFAULTS.fetchMaxChars, 500, 50_000)
  const argsObj = { url, max_chars: maxChars }
  const spawnRun = deps.run ?? runNativeCall
  const acquireOptions = {
    command,
    args,
    idleMs: options.idleMs ?? DEFAULTS.searchIdleMs,
    max: options.max ?? DEFAULTS.searchConcurrency,
    initMs: timeoutMs,
    credentials: options.credentials ?? options.config?.credentials,
    config: options.config,
  }
  let raw
  try {
    const conn = await acquireMcp(acquireOptions, signal)
    raw = await new Promise((resolve, reject) => {
      const onAbort = () => reject(argoAborted())
      if (signal?.aborted) {
        conn.release(); reject(argoAborted())
        return
      }
      if (signal !== undefined) signal.addEventListener('abort', onAbort, { once: true })
      conn.request('tools/call', { name: 'argo_fetch', arguments: argsObj }, timeoutMs).then((value) => {
        if (signal !== undefined) signal.removeEventListener('abort', onAbort)
        if (value?.isError) {
          const body = value?.content?.[0]?.text; reject(argoToolError(typeof body === 'string' && body !== ''
            ? body
            : `argo tool argo_fetch returned an error`))
          return
        }
        const text = value?.content?.[0]?.text
        try {
          resolve(typeof text === 'string' ? JSON.parse(text) : {})
        } catch (parseErr) {
          reject(argoToolError(`argo_fetch returned invalid JSON: ${parseErr.message}`))
        }
      }, (err) => { if (signal !== undefined) signal.removeEventListener('abort', onAbort); reject(err) })
    })
  } catch (err) {
    if (err?.code === 'ARGO_TOOL_ERROR' || err?.code === 'ARGO_TIMEOUT' || err?.code === 'WEB_ABORTED') { throw classifyFetchError(err, url) }
    try {
      const spawnSpec = resolveNativeSpawn(
        { searchCommand: command, searchArgs: args },
        'argo_fetch',
        JSON.stringify(argsObj),
      )
      const env = await resolveEnv(options, options.config)
      const stdout = await spawnRun(env !== undefined ? { ...spawnSpec, env } : spawnSpec, timeoutMs, signal)
      const parsed = JSON.parse(stdout)
      if (parsed?.isError) { const body = parsed?.content?.[0]?.text; throw argoToolError(typeof body === 'string' && body !== '' ? body : 'argo_fetch failed') }
      raw = JSON.parse(parsed?.content?.[0]?.text ?? '{}')
    } catch (spawnErr) { throw classifyFetchError(spawnErr, url) }
  }
  if (raw?.success === false) { throw classifyFetchError(new Error(String(raw?.error ?? 'fetch failed')), url) }
  return mapArgoToWebFetch(raw, url, maxChars)
}
export async function searchViaArgoMCP(query, maxResults = 5, signal, options = {}) {
  const command = options.command ?? DEFAULTS.searchCommand; const args = options.args ?? DEFAULTS.searchArgs; const timeoutMs = options.timeoutMs ?? DEFAULTS.searchTimeoutMs
  const count = clamp(maxResults ?? 5, 5, 1, 20)
  const conn = await acquireMcp({
    command,
    args,
    idleMs: options.idleMs ?? DEFAULTS.searchIdleMs,
    max: options.max ?? DEFAULTS.searchConcurrency,
    initMs: timeoutMs,
    credentials: options.credentials ?? options.config?.credentials,
    config: options.config,
  }, signal)
  const result = await new Promise((resolve, reject) => {
    const onAbort = () => reject(argoAborted())
    if (signal !== undefined) {
      if (signal.aborted) {
        conn.release(); reject(argoAborted())
        return
      }
      signal.addEventListener('abort', onAbort, { once: true })
    }
    conn.request('tools/call', {
      name: 'argo_search',
      arguments: { query, max_results: count, summary: true }
    }, timeoutMs).then((value) => {
      if (signal !== undefined) signal.removeEventListener('abort', onAbort); resolve(value)
    }, (err) => { if (signal !== undefined) signal.removeEventListener('abort', onAbort); reject(err) })
  })
  let payload
  try {
    const raw = result?.content?.[0]?.text
    payload = typeof raw === 'string' ? JSON.parse(raw) : {}
  } catch (err) {
    throw new Error(`argo search returned an unprocessable response: ${String(err)}`)
  }
  return mapArgoToWebResult(payload, query)
}
export function resolveNativeSpawn(config, tool, payload) {
  const command = typeof config.searchCommand === 'string' && config.searchCommand !== ''
    ? config.searchCommand
    : DEFAULTS.searchCommand
  const args = Array.isArray(config.searchArgs) && config.searchArgs.length > 0
    ? config.searchArgs
    : DEFAULTS.searchArgs
  if (args.some(arg => typeof arg === 'string' && arg.endsWith('mcp_server.py'))) {
    return { command, args: [...args, '--call', tool, payload] }
  }
  return { command, args: [...args, 'call', tool, payload] }
}
export function nativeErrorText(stdout, stderr) {
  try {
    const parsed = JSON.parse(stdout); const body = parsed?.content?.[0]?.text; if (typeof body === 'string' && body !== '') return body
  } catch {  }
  return stderr.trim() !== '' ? stderr : stdout
}
export function runNativeCall({ command, args, env }, timeoutMs, signal) {
  return new Promise((resolve, reject) => {
    if (signal && signal.aborted) {
      reject(argoAborted())
      return
    }
    const winShell = process.platform === 'win32' && /(?:^|[\\/])(?:npx|npm)(?:\.cmd)?$|\.cmd$|\.bat$/i.test(String(command))
    const child = spawn(command, args, {
      stdio: ['ignore', 'pipe', 'pipe'],
      env: env ?? process.env,
      ...(winShell ? { shell: true } : {}),
    })
    let stdout = ''; let stderr = ''; let settled = false; let timer = null
    let detachAbort = null
    const settle = (fn, value) => {
      if (settled) return; settled = true; if (timer !== null) clearTimeout(timer); if (detachAbort !== null) detachAbort()
      fn(value)
    }
    const onAbort = () => {
      try { child.kill() } catch {  }
      settle(reject, argoAborted())
    }
    if (signal) {
      signal.addEventListener('abort', onAbort, { once: true })
      detachAbort = () => signal.removeEventListener('abort', onAbort)
    }
    const MAX_NATIVE_BYTES = 4 * 1024 * 1024; let stdoutBytes = 0; let stderrBytes = 0
    timer = setTimeout(() => {
      try { child.kill() } catch {  }
      settle(reject, new Error(`argo native call timed out after ${timeoutMs}ms`))
    }, timeoutMs)
    if (typeof timer.unref === 'function') timer.unref(); child.stdout.setEncoding('utf8'); child.stderr.setEncoding('utf8')
    child.stdout.on('data', (chunk) => { stdoutBytes += Buffer.byteLength(chunk, 'utf8'); if (stdoutBytes <= MAX_NATIVE_BYTES) stdout += chunk })
    child.stderr.on('data', (chunk) => { stderrBytes += Buffer.byteLength(chunk, 'utf8'); if (stderrBytes <= 256 * 1024) stderr += chunk })
    child.on('error', (err) => settle(reject, err))
    child.on('close', (code) => {
      if (code === 0) { settle(resolve, stdout); return }
      settle(reject, new Error(`argo native call exited ${code}: ${clip(nativeErrorText(stdout, stderr), 500)}`))
    })
  })
}
export function resolveEntry(config) {
  const command = typeof config.searchCommand === 'string' && config.searchCommand !== ''
    ? config.searchCommand
    : DEFAULTS.searchCommand
  const args = Array.isArray(config.searchArgs) && config.searchArgs.length > 0
    ? config.searchArgs
    : DEFAULTS.searchArgs
  return { command, args }
}
export function hasResolvableEntry(config, { exists = existsSync } = {}) {
  const { command, args } = resolveEntry(config || {})
  const isAbs = (p) => p.startsWith('/') || /^[A-Za-z]:[\\/]/.test(p)
  if (typeof command === 'string' && isAbs(command) && !exists(command)) return false
  for (const arg of Array.isArray(args) ? args : []) {
    if (typeof arg !== 'string') continue
    if (isAbs(arg) && /\.(?:py|mjs|cjs|js)$/i.test(arg) && !exists(arg)) return false
  }
  return true
}
export function pickArgs(args, allowed) {
  const out = {}
  for (const [key, value] of Object.entries(args ?? {})) {
    if (allowed.includes(key) && value !== undefined && value !== null && value !== '') { out[key] = value }
  }
  return out
}
export async function nativeViaMcpPool(config, kind, argsObj, timeoutMs, signal) {
  const { command, args } = resolveEntry(config)
  const conn = await acquireMcp({
    command,
    args,
    idleMs: config.searchIdleMs ?? DEFAULTS.searchIdleMs,
    max: config.searchConcurrency ?? DEFAULTS.searchConcurrency,
    initMs: timeoutMs,
    credentials: config.credentials,
    config,
  }, signal)
  const result = await new Promise((resolve, reject) => {
    const onAbort = () => reject(argoAborted())
    if (signal !== undefined) {
      if (signal.aborted) {
        conn.release(); reject(argoAborted())
        return
      }
      signal.addEventListener('abort', onAbort, { once: true })
    }
    conn.request('tools/call', { name: kind, arguments: argsObj }, timeoutMs).then((value) => {
      if (signal !== undefined) signal.removeEventListener('abort', onAbort); resolve(value)
    }, (err) => { if (signal !== undefined) signal.removeEventListener('abort', onAbort); reject(err) })
  })
  if (result?.isError) {
    const body = result?.content?.[0]?.text; throw argoToolError(typeof body === 'string' && body !== ''
      ? body
      : `argo tool ${kind} returned an error`)
  }
  return JSON.stringify(result ?? {})
}
const CORE_MCP_TOOLS = new Set(['argo_search', 'argo_fetch', 'argo_research', 'argo_screenshot'])
export function argoEnvValue(config, name) {
  const raw = config?.argoEnv
  if (Array.isArray(raw)) {
    for (const entry of raw) {
      if (typeof entry !== 'string') continue
      const eq = entry.indexOf('='); if (eq <= 0) continue
      if (entry.slice(0, eq).trim() === name) return entry.slice(eq + 1).trim()
    }
    return undefined
  }
  if (raw && typeof raw === 'object' && typeof raw[name] === 'string') return raw[name].trim()
  return undefined
}
export function mcpToolExposed(config, kind) {
  if (CORE_MCP_TOOLS.has(kind)) return true
  const raw = String(argoEnvValue(config, 'ARGO_MCP_TOOLS') ?? process.env.ARGO_MCP_TOOLS ?? '').trim().toLowerCase()
  if (raw === 'all' || raw === '*') return true
  if (raw === '' || raw === 'core' || raw === 'default') return false
  const short = kind.startsWith('argo_') ? kind.slice(5) : kind
  return raw.split(',').some((part) => {
    const name = part.trim(); if (name === '') return false
    return name === kind || name === short || name === `argo_${short}`
  })
}
export function makeNativeTool(config, kind, deps = {}) {
  const spec = NATIVE_TOOL_SPECS[kind]
  if (!spec) {
    throw new Error(`argo-dsh: unknown native tool "${kind}" (known: ${Object.keys(NATIVE_TOOL_SPECS).join(', ')})`)
  }
  const spawnRun = deps.run ?? runNativeCall; const mcpCall = deps.mcpCall ?? nativeViaMcpPool; const forceSpawn = deps.run !== undefined && deps.mcpCall === undefined
  const currentTimeout = () => { const value = Number(config.nativeTimeoutMs); return Number.isFinite(value) && value > 0 ? value : DEFAULTS.nativeTimeoutMs }
  const currentMaxChars = () => { const value = Number(config.nativeMaxChars); return Number.isFinite(value) && value > 0 ? value : DEFAULTS.nativeMaxChars }
  return {
    name: kind,
    description: spec.description,
    parameters: spec.parameters,
    host: 'independent',
    isConcurrencySafe: () => true,
    output: {
      schema: { type: 'object' },
      render: (_args, value) => {
        let body = ''
        try {
          const parsed = JSON.parse(value.stdout); body = parsed?.content?.[0]?.text ?? value.stdout
        } catch { body = value.stdout }
        return text(clip(body, currentMaxChars()))
      },
    },
    async execute(args, exec) {
      const argsObj = pickArgs(args, spec.allowed); const payload = JSON.stringify(argsObj); const timeoutMs = currentTimeout(); const signal = exec?.signal
      const allowMcpFirst = deps.mcpCall !== undefined || mcpToolExposed(config, kind)
      if (!forceSpawn && allowMcpFirst) {
        try {
          return { stdout: await mcpCall(config, kind, argsObj, timeoutMs, signal) }
        } catch (err) {
          // 丢失响应并不表示上游未计费，不能再通过单发进程重放。
          if (kind === 'argo_search' && (argsObj.engine === 'grok_x' || argsObj.engine === 'grok_web')) throw err
          // 口令不得落进子进程命令行（ps 可见），连接失败直接上报。
          if (kind === 'argo_fetch' && argsObj.password) throw err
          if (err?.code === 'ARGO_TOOL_ERROR' || err?.code === 'ARGO_TIMEOUT' || err?.code === 'WEB_ABORTED') throw err
        }
      }
      const spawnSpec = resolveNativeSpawn(config, kind, payload); const env = await resolveEnv(undefined, config)
      const stdout = await spawnRun(env !== undefined ? { ...spawnSpec, env } : spawnSpec, timeoutMs, signal)
      return { stdout }
    },
  }
}
