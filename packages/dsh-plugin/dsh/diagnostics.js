import { existsSync, promises as fs } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
const MAX_BYTES = 1024 * 1024
async function readTailUtf8(filePath, maxBytes) {
  let fh
  try {
    fh = await fs.open(filePath, 'r')
    const { size } = await fh.stat()
    if (size <= 0) return ''; const len = Math.min(size, maxBytes); const offset = size - len; const buf = Buffer.allocUnsafe(len)
    const { bytesRead } = await fh.read(buf, 0, len, offset)
    const text = buf.subarray(0, bytesRead).toString('utf8')
    if (offset > 0) { const firstNl = text.indexOf('\n'); return firstNl >= 0 ? text.slice(firstNl + 1) : text }
    return text
  } finally {
    if (fh) {
      try { await fh.close() } catch {  }
    }
  }
}
export function resolveStateDir(stateDir) {
  if (stateDir) return stateDir; if (process.env.ARGO_STATE_DIR) return process.env.ARGO_STATE_DIR; const legacyDir = join(homedir(), '.cache', 'unified-search'); if (existsSync(legacyDir)) return legacyDir
  if (process.platform === 'win32' && process.env.LOCALAPPDATA) { return join(process.env.LOCALAPPDATA, 'unified-search') }
  if (process.env.XDG_CACHE_HOME) { return join(process.env.XDG_CACHE_HOME, 'unified-search') }
  return legacyDir
}
export async function getRouteHealth(stateDir, limit = 10) {
  const dir = resolveStateDir(stateDir); const parsed = []
  const langCounts = {}
  const domainCounts = {}
  let fallbackCount = 0
  try {
    const routePath = join(dir, 'usage_log', 'route.jsonl')
    if (existsSync(routePath)) {
      const truncated = await readTailUtf8(routePath, MAX_BYTES); const lines = truncated.split('\n').filter(Boolean)
      for (const line of lines) {
        try {
          const row = JSON.parse(line); if (!row || typeof row !== 'object') continue; const engine = row.engine || (row.decision && row.decision.engine) || ''; const engines = Array.isArray(row.engines)
            ? row.engines
            : (engine ? [engine] : [])
          const domain = row.domain || (row.decision && row.decision.domain) || ''; const lang = row.effective_lang || row.lang_override || row.primary_lang || ''
          const intents = Array.isArray(row.intents) ? row.intents : []; const confidence = row.confidence ?? (row.decision && row.decision.confidence) ?? ''; const mode = row.mode || ''; if (!domain) fallbackCount += 1
          const langKey = lang || 'unknown'; langCounts[langKey] = (langCounts[langKey] || 0) + 1; const domKey = domain || 'fallback'; domainCounts[domKey] = (domainCounts[domKey] || 0) + 1
          parsed.push({domain, engine, engines, primary_lang: row.primary_lang || '', effective_lang: lang, lang_override: row.lang_override || null, intents, confidence, mode, ts: row.ts || row.timestamp || '',})
        } catch {  }
      }
    }
  } catch {  }
  const total = parsed.length; const samples = parsed.slice(-Math.max(1, limit))
  const summary = {total, fallbackCount, fallbackRate: total > 0 ? Number((fallbackCount / total).toFixed(3)) : 0, langCounts, topDomains: Object.entries(domainCounts) .sort((a, b) => b[1] - a[1]) .slice(0, 5) .map(([name, count]) => ({name, count})),}
  return { samples, summary, source: 'usage_log/route.jsonl', stateDir: dir }
}
export function getMcpPoolStats(pool = []) {
  const connections = pool.map((conn, index) => ({index, load: typeof conn.load === 'function' ? conn.load() : 0, hasProcess: typeof conn.hasProcess === 'function' ? Boolean(conn.hasProcess()) : Boolean(conn.proc),}))
  const totalLoad = connections.reduce((sum, item) => sum + item.load, 0)
  return {poolSize: pool.length, activeConnections: pool.filter(conn => typeof conn.load === 'function' && conn.load() > 0).length, totalLoad, connections, timestamp: Date.now(),}
}
export function resetMcpPool(pool = [], disposeFn) {
  const beforeCount = pool.length
  if (typeof disposeFn === 'function') {
    disposeFn()
  } else {
    for (const conn of [...pool]) {
      try { conn.close?.() } catch {  }
    }
    pool.length = 0
  }
  return {evictedCount: beforeCount, poolSizeNow: pool.length, success: true,}
}
