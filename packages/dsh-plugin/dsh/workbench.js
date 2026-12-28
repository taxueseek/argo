import { createHash } from 'node:crypto'
import { existsSync, readFileSync, renameSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { resolveArgoEnv } from './specs.js'
import { buildCrossLingualTracks, evaluateGates } from './wide-research.js'
import { industryWarningsFor } from './wide-research-industry.js'
import { buildDomainTracks, deleteUserDomainPack, getDomainPack, listDomainPacks, normalizeDomainPackId, upsertUserDomainPack } from './domain-packs.js'
import {
  annotateEvidenceTier,
  buildEvidenceContext,
  buildFallbackSummary,
  buildSystemPrompt,
  callArgoSearch,
  callLocalSeek,
  extractCitations,
  inspectLocalFile,
  mergeDedupCards,
  MODES,
  MODE_LABELS,
  resolveLocalSearchPath,
  runClarifyIfShort,
  runEvidenceScoring,
  saveNoteStudy,
  streamLlmAnswer,
} from './workbench-search.js'
import {buildRadarHotspots, buildSuggestions, createHotspotRefresher, loadHotspotStore, updateRefreshTime,} from './workbench-suggestions.js'
import { checkLoopbackAndOrigin, resolveAuthStatusWithBgVerify } from './route-guard.js'
import {deleteCustomSource, discoverHostMcpServers, listCustomSources, probeAndAdaptSource,} from './custom-sources.js'
import {acquireStateFileLock, breakerFilePath, loadWatches, mergedLaunchdPath, readStaticAssetCached, releaseStateFileLock, resolveArgoBin, runArgoCli,} from './workbench-io.js'
import { admitHostApiRequest, createNativeSessionManager } from './native-session.js'
import { createIntelHub, normalizeTopicDomain, TOPIC_TEMPLATES } from './intel-hub.js'
export { buildSearchCliArgs, summarizeTrackRuns } from './workbench-search.js'
const HERE = dirname(fileURLToPath(import.meta.url))
const CLIENT_FILE = join(HERE, 'workbench-client.js')
const INTEL_CLIENT_FILE = join(HERE, 'workbench-intel.js')
const MD_FILE = join(HERE, 'workbench-md.js')
const CACHE_TTL_MS = 5 * 60 * 1000
const MAX_CACHE_ENTRIES = 32
const MAX_DIAGNOSTICS = 20
// 主题为唯一真源（intel-hub state.json）；旧 watches 文件只在首次启动时迁移，迁移后重命名留痕。
function legacyWatchFile() {
  return process.env.ARGO_LEGACY_WATCHES_FILE || join(homedir(), '.config', 'argo', 'workbench-watches.json')
}
function maybeMigrateLegacyWatches(hub) {
  try {
    const file = legacyWatchFile()
    if (!existsSync(file)) return 0
    const legacy = loadWatches(file)
    if (!Array.isArray(legacy) || legacy.length === 0) return 0
    const out = hub.migrateLegacyWatches(legacy)
    try { renameSync(file, `${file}.migrated-${new Date().toISOString().replace(/[:.]/g, '-')}`) } catch { /* 留痕失败不阻断迁移结果 */ }
    return out?.migrated || 0
  } catch { return 0 }
}
function topicToWatchShape(topic) {
  return {
    id: topic.id,
    query: topic.query,
    title: topic.title,
    mode: topic.mode || 'hotspot',
    modeLabel: MODE_LABELS[topic.mode || 'hotspot'] || topic.mode || '热点分析',
    domain: topic.domain || '',
    dimensions: Array.isArray(topic.dimensions) ? topic.dimensions : [],
    template: topic.template || '',
    intervalMinutes: topic.intervalMinutes,
    enabled: topic.enabled !== false,
    createdAt: topic.createdAt,
    nextRunAt: topic.nextRunAt || null,
    lastRunAt: topic.lastRunAt || null,
    lastStatus: topic.lastStatus || 'pending',
    lastCardCount: topic.lastCardCount || 0,
    lastNewCount: topic.lastNewCount || 0,
    lastSummary: topic.lastSummary || '',
    lastCards: Array.isArray(topic.lastCards) ? topic.lastCards : [],
  }
}
function sendJson(res, status, data) {
  if (res.writableEnded) return
  if (res.headersSent) {
    sendSse(res, 'failure', data); if (!res.writableEnded) res.end()
    return
  }
  res.statusCode = status; res.setHeader('Content-Type', 'application/json; charset=utf-8'); res.setHeader('Cache-Control', 'no-store'); res.end(JSON.stringify(data))
}
function sendSse(res, event, data) {
  if (res.writableEnded || res.destroyed) return
  res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
}
async function readJsonBody(req, maxBytes = 256 * 1024) {
  const chunks = []; let size = 0
  for await (const chunk of req) { size += chunk.length; if (size > maxBytes) throw new Error('request body too large'); chunks.push(chunk) }
  const raw = Buffer.concat(chunks).toString('utf8').trim()
  return raw ? JSON.parse(raw) : {}
}
// 专业模式状态文件的解析序必须与 Python 端一致（sub-skills/argo-search/scripts/search.py
// 的 STATE_PATH）：ARGO_SEARCH_STATE > EGO_SEARCH_STATE > ARGO_SEARCH_STATE_DIR/pro-mode.json >
// EGO_SEARCH_STATE_DIR/pro-mode.json > <状态根>/argo-search/pro-mode.json（新目录不存在且
// 旧目录 ego-search 存在时跟随旧目录）。2026-12-18 之前这里只读旧环境名，默认路径还是
// <状态根>/ego-search.json——Python 写的是 pro-mode.json，默认安装下工作台永远读到「未开启」。
// 对拍测试：tests/test_ego_search_runtime.py::test_workbench_state_path_matches_python。
export function resolveProModeStatePath(env = process.env, home = homedir()) {
  const direct = env.ARGO_SEARCH_STATE || env.EGO_SEARCH_STATE
  if (direct) return String(direct)
  if (env.ARGO_SEARCH_STATE_DIR) return join(env.ARGO_SEARCH_STATE_DIR, 'pro-mode.json')
  const legacyDir = String(env.EGO_SEARCH_STATE_DIR || '').trim()
  if (legacyDir) return join(legacyDir.replace(/^~(?=$|\/)/, home), 'pro-mode.json')
  const xdg = String(env.XDG_STATE_HOME || '').trim()
  const base = xdg ? xdg.replace(/^~(?=$|\/)/, home) : join(home, '.local', 'state')
  const newDir = join(base, 'argo-search'), oldDir = join(base, 'ego-search')
  return join(existsSync(newDir) || !existsSync(oldDir) ? newDir : oldDir, 'pro-mode.json')
}
function readArgoSearchStatus() {
  const statePath = resolveProModeStatePath()
  try {
    const parsed = JSON.parse(readFileSync(statePath, 'utf8'))
    return { enabled: Boolean(parsed?.enabled), enabledAt: parsed?.enabled_at || null }
  } catch {
    return { enabled: false, enabledAt: null }
  }
}
function readBreakerSummary() {
  try {
    const raw = JSON.parse(readFileSync(breakerFilePath(), 'utf8'))
    const engines = raw?.engines && typeof raw.engines === 'object' ? raw.engines : {}
    const tripped = []; let total = 0
    for (const [name, info] of Object.entries(engines)) {
      if (!info || typeof info !== 'object') continue; total += 1
      if (info.state && info.state !== 'closed') {tripped.push({engine: name, state: info.state, opens: info.opens || 0, lastError: String(info.last_error || '').slice(0, 60),})}
    }
    tripped.sort((a, b) => (b.opens || 0) - (a.opens || 0))
    return { total, nonClosedCount: tripped.length, topTripped: tripped.slice(0, 8) }
  } catch {
    return { total: 0, nonClosedCount: 0, topTripped: [] }
  }
}
// 工作台提示词产出 [1]/[2] 引用号，evaluateGates/cite-rules 认 [S1]/[S2]；在副本上归一化以对齐键制。
// 只归一 1–2 位数字：`[2024]` 这类年份/方括号数字不是引用号，全量替换会被误判成悬空引用 S2024。
export function normalizeGateAnswer(text) {
  return String(text || '').replace(/\[(\d{1,2})\]/g, '[S$1]')
}
export function createWorkbenchHandler(ctx, config, getCredentials, options = {}) {
  const authVerifyCache = new Map(); const authVerifyInflight = new Set(); const cache = new Map(); const inflight = new Map()
  const diagnostics = []; let topicBusy = false
  const nativeSessions = createNativeSessionManager(ctx, config)
  let intelHub = null
  let legacyMigrated = false
  const getIntelHub = () => {
    if (!intelHub) {
      intelHub = createIntelHub(ctx, config, getCredentials, options.intelOptions || {})
      if (!legacyMigrated) { legacyMigrated = true; maybeMigrateLegacyWatches(intelHub) }
    }
    return intelHub
  }
  const getWatchItems = () => getIntelHub().getOverview({}).topics.map(topicToWatchShape)
  const assetEtags = new Map()
  const serveStaticJs = (req, res, filePath) => {
    const source = readStaticAssetCached(filePath)
    let entry = assetEtags.get(filePath)
    if (!entry || entry.source !== source) {
      const tag = `"${createHash('sha1').update(source).digest('hex').slice(0, 16)}"`
      entry = { source, tag }
      assetEtags.set(filePath, entry)
    }
    res.setHeader('ETag', entry.tag)
    res.setHeader('Cache-Control', 'no-cache')
    if (req?.headers?.['if-none-match'] === entry.tag) {
      res.statusCode = 304
      res.end()
      return
    }
    res.statusCode = 200
    res.setHeader('Content-Type', 'application/javascript; charset=utf-8')
    res.end(source)
  }
  const hotspotRefresher = createHotspotRefresher({
    buildRunner: async () => {
      const env = await resolveArgoEnv(config, { credentials: getCredentials?.() })
      return (cliArgs) => runArgoCli(cliArgs, { env, timeoutMs: 12000 })
    },
  })
  const triggerDailyHotspotRefresh = hotspotRefresher.trigger; const hotspotRetryDue = hotspotRefresher.retryDue
  // 调度只认主题：错峰打散（按 id 哈希偏移分钟数），失败按原间隔顺延，不在 60 秒内重试轰炸。
  const staggerMinutes = (id) => {
    let h = 0; for (const ch of String(id || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0
    return h % 10
  }
  const runDueTopic = async (topic) => {
    const hub = getIntelHub()
    const out = await hub.runTopic(topic.id)
    return out?.item || topic
  }
  const timer = setInterval(async () => {
    try {
      if (!hotspotRefresher.isBusy() && hotspotRetryDue(loadHotspotStore())) {triggerDailyHotspotRefresh()}
      if (topicBusy) return
      let hub
      try { hub = getIntelHub() } catch { return }
      const due = hub.listDueTopics(Date.now())
      if (!due.length) return
      // 错峰：到期不足 5 分钟的稍后一分钟再跑，避免整点齐发。
      const now = Date.now()
      const ready = due.filter(t => {
        const next = t.nextRunAt ? Date.parse(t.nextRunAt) : 0
        return !next || next + staggerMinutes(t.id) * 60000 <= now + 60000
      })
      const target = ready[0] || due[0]
      const execLock = acquireStateFileLock(`${join(hub.baseDir, 'state.json')}.exec.lock`)
      if (!execLock) return; topicBusy = true
      try { await runDueTopic(target) } finally { topicBusy = false; releaseStateFileLock(execLock) }
    } catch (err) {
      recordDiag({ kind: 'topic_timer', ok: false, error: err?.message || String(err) })
    }
  }, 60 * 1000)
  timer.unref?.()
  const recordDiag = (entry) => {
    diagnostics.unshift({ ...entry, ts: new Date().toISOString() })
    if (diagnostics.length > MAX_DIAGNOSTICS) diagnostics.length = MAX_DIAGNOSTICS
  }
  const getCached = (key) => {
    const hit = cache.get(key); if (!hit) return null
    if (Date.now() - hit.ts > CACHE_TTL_MS) { cache.delete(key); return null }
    return hit
  }
  const setCached = (key, value) => {
    if (cache.size >= MAX_CACHE_ENTRIES) { const oldest = cache.keys().next().value; if (oldest) cache.delete(oldest) }
    cache.set(key, { ...value, ts: Date.now() })
  }
  const workbenchHandler = async (req, res, peer) => {
    try {
      const url = new URL(req.url || '/', 'http://127.0.0.1')
      const path = url.pathname
      if (path === '/argo/workbench-client.js' && req.method === 'GET') {
        serveStaticJs(req, res, CLIENT_FILE)
        return
      }
      if (path === '/argo/workbench-intel.js' && req.method === 'GET') {
        serveStaticJs(req, res, INTEL_CLIENT_FILE)
        return
      }
      if (path === '/argo/workbench-md.js' && req.method === 'GET') {
        serveStaticJs(req, res, MD_FILE)
        return
      }
      if (path.startsWith('/argo/api/')) {
        const admission = admitHostApiRequest(ctx, req, peer)
        if (!admission.allowed) {
          sendJson(res, admission.statusCode, { error: 'unauthorized' })
          return
        }
        if (!checkLoopbackAndOrigin(ctx, req)) {
          sendJson(res, 403, { error: 'forbidden_origin' })
          return
        }
      }
      if (path === '/argo/api/auth-status' && req.method === 'GET') {
        const runCli = options.runAuthCli || (async (cliArgs) => {
          const env = await resolveArgoEnv(config, { credentials: getCredentials?.() })
          return runArgoCli(cliArgs, { env, timeoutMs: 8000 })
        })
        const items = await resolveAuthStatusWithBgVerify({runCli, verifyCache: authVerifyCache, inflight: authVerifyInflight, allowVerify: url.searchParams.get('verify') !== '0',})
        sendJson(res, 200, { ok: true, profiles: items })
        return
      }
      // 兼容层：/watches 只读写主题真源，返回旧形状（含 nextRunAt），旧界面无需改动。
      if (path === '/argo/api/watches' && req.method === 'GET') {
        sendJson(res, 200, { ok: true, items: getWatchItems(), templates: TOPIC_TEMPLATES })
        return
      }
      if (path === '/argo/api/watches' && req.method === 'POST') {
        const body = await readJsonBody(req); const query = String(body.query || '').trim()
        if (!query) { sendJson(res, 400, { error: 'missing_query' }); return }
        try {
          const out = getIntelHub().addTopic({
            title: String(body.title || query).trim() || query,
            query,
            requirements: String(body.requirements || ''),
            intervalMinutes: body.intervalMinutes,
            mode: body.template && !body.mode ? undefined : (MODES.has(body.mode) ? body.mode : 'general'),
            domain: body.domain !== undefined ? normalizeTopicDomain(body.domain) : undefined,
            dimensions: body.dimensions,
            template: String(body.template || ''),
          })
          sendJson(res, 200, { ok: true, item: topicToWatchShape(out.item), items: out.topics.map(topicToWatchShape) })
        } catch (err) {
          const status = err?.code === 'INTEL_BUSY' ? 409 : 400
          sendJson(res, status, { ok: false, error: err?.code || 'watch_create_failed', message: String(err?.message ?? err) })
        }
        return
      }
      if (path === '/argo/api/watches/run' && req.method === 'POST') {
        const body = await readJsonBody(req)
        const hub = getIntelHub()
        const target = hub.getOverview({}).topics.find(t => t.id === body.id)
        if (!target) { sendJson(res, 404, { error: 'watch_not_found' }); return }
        if (topicBusy) { sendJson(res, 409, { error: 'watch_busy' }); return }
        const execLock = acquireStateFileLock(`${join(hub.baseDir, 'state.json')}.exec.lock`)
        if (!execLock) { sendJson(res, 409, { error: 'watch_busy' }); return }
        topicBusy = true
        try {
          const updated = await hub.runTopic(String(body.id || ''))
          sendJson(res, 200, { ok: true, item: updated?.item ? topicToWatchShape(updated.item) : null, items: getWatchItems() })
        } finally { topicBusy = false; releaseStateFileLock(execLock) }
        return
      }
      if (path === '/argo/api/watches' && req.method === 'DELETE') {
        const hub = getIntelHub()
        const out = hub.deleteTopic(url.searchParams.get('id') || '')
        sendJson(res, 200, { ok: true, items: out.topics.map(topicToWatchShape) })
        return
      }
      if (path === '/argo/api/local-inspect' && req.method === 'POST') {
        const body = await readJsonBody(req); const filePath = String(body.path || body.filePath || '').trim()
        if (!filePath) { sendJson(res, 400, { error: 'missing_path' }); return }
        try {
          const env = await resolveArgoEnv(config, { credentials: getCredentials?.() })
          const out = await inspectLocalFile(env, {filePath, allowedRoot: resolveLocalSearchPath(config), symbol: body.symbol || '', lines: body.lines || '', runner: options.runInspectCli || runArgoCli,})
          const status = out?.error === 'path_outside_root' ? 403 : (out?.ok === false ? 400 : 200); sendJson(res, status, out)
        } catch (err) {
          sendJson(res, 500, { ok: false, error: String(err?.message ?? err) })
        }
        return
      }
      if (path === '/argo/api/note-study' && req.method === 'POST') {
        const body = await readJsonBody(req); const payload = body.payload || (body.results || body.url ? body : null)
        if (!payload) { sendJson(res, 400, { error: 'missing_payload' }); return }
        try {
          const env = await resolveArgoEnv(config, { credentials: getCredentials?.() })
          const out = await saveNoteStudy(env, {payload, title: body.title || '', runner: options.runNoteCli || runArgoCli,})
          sendJson(res, 200, { ok: true, ...out })
        } catch (err) {
          sendJson(res, 500, { ok: false, error: String(err?.message ?? err) })
        }
        return
      }
      if (path.startsWith('/argo/api/intel')) {
        const hub = getIntelHub()
        try {
          if (path === '/argo/api/intel/overview' && req.method === 'GET') {
            const hasLlm = Boolean(ctx.get?.('llm') && ctx.get?.('agentDefaultModel')?.currentSelection?.()?.model)
            sendJson(res, 200, hub.getOverview({ hasLlm }))
            return
          }
          if (path === '/argo/api/intel/topics' && req.method === 'POST') {
            const body = await readJsonBody(req)
            sendJson(res, 200, hub.addTopic(body))
            return
          }
          if (path === '/argo/api/intel/topics' && req.method === 'DELETE') {
            sendJson(res, 200, hub.deleteTopic(url.searchParams.get('id') || ''))
            return
          }
          if (path === '/argo/api/intel/topics/run' && req.method === 'POST') {
            if (topicBusy) { sendJson(res, 409, { ok: false, error: 'topic_busy' }); return }
            const execLock = acquireStateFileLock(`${join(hub.baseDir, 'state.json')}.exec.lock`)
            if (!execLock) { sendJson(res, 409, { ok: false, error: 'topic_busy' }); return }
            topicBusy = true
            try {
              const body = await readJsonBody(req)
              const out = body.retryFailed ? await hub.retryFailedTopics() : await hub.runTopic(String(body.id || ''))
              sendJson(res, 200, out)
            } finally {
              topicBusy = false
              releaseStateFileLock(execLock)
            }
            return
          }
          if (path === '/argo/api/intel/topics/toggle' && req.method === 'POST') {
            const body = await readJsonBody(req)
            sendJson(res, 200, hub.setTopicEnabled(String(body.id || ''), body.enabled !== false))
            return
          }
          if (path === '/argo/api/intel/templates' && req.method === 'GET') {
            sendJson(res, 200, { ok: true, templates: TOPIC_TEMPLATES })
            return
          }
          if (path === '/argo/api/intel/digest/prompt' && req.method === 'POST') {
            const body = await readJsonBody(req)
            sendJson(res, 200, hub.saveDigestPrompt(body.prompt))
            return
          }
          if (path === '/argo/api/intel/digest' && req.method === 'POST') {
            const body = await readJsonBody(req)
            let hotspots = Array.isArray(body.hotspots) ? body.hotspots : []
            const hasReady = hub.getOverview({}).topics.some(t => t.lastSummary)
            if (hotspots.length === 0 && hasReady && body.includeHotspots !== false) {
              const radar = buildRadarHotspots({
                lang: body.lang || 'zh',
                domain: body.domain || 'all',
                topics: hub.getOverview({}).topics,
                domainPacks: listDomainPacks(),
                hotspotStore: loadHotspotStore(),
              })
              hotspots = radar.items.slice(0, 8)
            }
            sendJson(res, 200, await hub.generateDigest({ ...body, hotspots }))
            return
          }
          if (path === '/argo/api/intel/companies' && req.method === 'POST') {
            const body = await readJsonBody(req)
            sendJson(res, 200, await hub.upsertCompany(body))
            return
          }
          if (path === '/argo/api/intel/companies/flags' && req.method === 'POST') {
            const body = await readJsonBody(req)
            sendJson(res, 200, hub.setCompanyFlags(String(body.id || ''), body))
            return
          }
          if (path === '/argo/api/intel/companies' && req.method === 'DELETE') {
            sendJson(res, 200, hub.deleteCompany(url.searchParams.get('id') || ''))
            return
          }
          if (path === '/argo/api/intel/compare' && req.method === 'POST') {
            const body = await readJsonBody(req)
            sendJson(res, 200, await hub.compareCompanies(body))
            return
          }
        } catch (err) {
          const code = err?.code
          const status = ['MISSING_QUERY', 'MISSING_COMPANY_NAME', 'NEED_TWO_COMPANIES', 'NO_READY_TOPICS'].includes(code)
            ? 400
            : (code === 'NOT_FOUND' || code === 'COMPANIES_NOT_FOUND' ? 404 : (code === 'INTEL_BUSY' || code === 'ENTITY_PROTECTED' ? 409 : 500))
          sendJson(res, status, { ok: false, error: code || 'intel_error', message: String(err?.message ?? err) })
          return
        }
      }
      if (path === '/argo/api/domain-packs') {
        try {
          if (req.method === 'GET') {
            sendJson(res, 200, { ok: true, packs: listDomainPacks() })
            return
          }
          if (req.method === 'POST') {
            const body = await readJsonBody(req)
            sendJson(res, 200, upsertUserDomainPack(body))
            return
          }
          if (req.method === 'DELETE') {
            sendJson(res, 200, deleteUserDomainPack(url.searchParams.get('id') || ''))
            return
          }
        } catch (err) {
          sendJson(res, 400, { ok: false, error: 'domain_pack_error', message: String(err?.message ?? err) })
          return
        }
      }
      if (path === '/argo/api/radar/hotspots' && req.method === 'GET') {
        const lang = url.searchParams.get('lang') || 'zh'
        const domain = url.searchParams.get('domain') || 'all'
        const store = loadHotspotStore()
        if (hotspotRetryDue(store)) triggerDailyHotspotRefresh()
        sendJson(res, 200, buildRadarHotspots({
          lang,
          domain,
          topics: getIntelHub().getOverview({}).topics,
          domainPacks: listDomainPacks(),
          hotspotStore: store,
        }))
        return
      }
      if (path === '/argo/api/native-session' && req.method === 'POST') {
        const body = await readJsonBody(req)
        try {
          const mode = MODES.has(body.mode) ? body.mode : 'general'
          const result = await nativeSessions.createSession({
            query: body.query,
            modeLabel: MODE_LABELS[mode] || mode,
            answer: body.answer,
            cards: body.cards,
            question: body.question,
            autoPrompt: body.autoPrompt,
          })
          sendJson(res, 200, result)
        } catch (err) {
          const code = err?.code
          const status = code === 'MISSING_QUERY' ? 400 : (code === 'NATIVE_SESSION_UNAVAILABLE' ? 503 : 500)
          sendJson(res, status, { ok: false, error: code || 'native_session_failed', message: String(err?.message ?? err) })
        }
        return
      }
      if (path === '/argo/api/health' && req.method === 'GET') {
        const hasLlm = Boolean(ctx.get?.('llm') && ctx.get?.('agentDefaultModel')?.currentSelection?.()?.model); const hs = loadHotspotStore()
        sendJson(res, 200, {
          ok: true,
          modes: Object.entries(MODE_LABELS).map(([id, label]) => ({ id, label })),
          hasLlm,
          nativeSession: nativeSessions.capabilities(),
          ...(() => { const s = readArgoSearchStatus(); return { egoSearch: s, argoSearch: s } })(),
          breaker: readBreakerSummary(),
          hotspotSchedule: { refreshTime: hs.refreshTime, lastRefreshedAt: hs.lastRefreshedAt },
        })
        return
      }
      if (path === '/argo/api/suggestions' && req.method === 'GET') {
        const reqMode = MODES.has(url.searchParams.get('mode')) ? url.searchParams.get('mode') : 'general'; const lang = url.searchParams.get('lang') || 'zh'; const shuffle = url.searchParams.get('shuffle') === '1'
        const store = loadHotspotStore(); if (hotspotRetryDue(store)) triggerDailyHotspotRefresh()
        sendJson(res, 200, buildSuggestions(reqMode, lang, shuffle, {watches: getWatchItems(), hotspotStore: store, cwd: resolveLocalSearchPath(config),}))
        return
      }
      if (path === '/argo/api/suggestions/config' && req.method === 'POST') {
        const body = await readJsonBody(req); let store = loadHotspotStore()
        if (body.refreshTime !== undefined) {
          const updated = updateRefreshTime(body.refreshTime)
          if (!updated) { sendJson(res, 400, { error: 'invalid_refresh_time' }); return }
          store = updated
        }
        if (body.refreshNow === true) {store = await triggerDailyHotspotRefresh()}
        sendJson(res, 200, {
          ok: true,
          refreshTime: store.refreshTime,
          lastRefreshedAt: store.lastRefreshedAt,
          hotspotCount: (store.zh?.length || 0) + (store.en?.length || 0),
          refreshing: hotspotRefresher.isBusy(),
          skipped: store.skipped || null,
        })
        return
      }
      if ((path === '/argo/api/argo-search' || path === '/argo/api/ego-search') && req.method === 'POST') {
        const body = await readJsonBody(req); const action = body.enabled ? 'enable' : 'disable'
        try {
          await runArgoCli(['argo-search', action], { timeoutMs: 8000 })
          const status = readArgoSearchStatus()
          sendJson(res, 200, { ok: true, egoSearch: status, argoSearch: status })
        } catch (err) {
          const status = readArgoSearchStatus()
          sendJson(res, 500, {ok: false, error: err instanceof Error ? err.message : String(err), egoSearch: status, argoSearch: status,})
        }
        return
      }
      if (path === '/argo/api/diagnostics' && req.method === 'GET') {
        sendJson(res, 200, { ok: true, items: diagnostics })
        return
      }
      if (path === '/argo/api/custom-sources' && req.method === 'GET') {
        try {
          const listed = await listCustomSources(); const userIds = (listed.engines || []).map((e) => e.engine_id)
          const hostMcps = discoverHostMcpServers({ existingUserIds: userIds })
          sendJson(res, 200, { ok: true, dir: listed.dir, engines: listed.engines || [], hostMcps })
        } catch (err) {
          sendJson(res, 500, { ok: false, error: err instanceof Error ? err.message : String(err) })
        }
        return
      }
      if (path === '/argo/api/custom-sources/probe' && req.method === 'POST') {
        const body = await readJsonBody(req)
        try {
          const result = await probeAndAdaptSource(body); sendJson(res, result.ok ? 200 : 422, result)
        } catch (err) {
          sendJson(res, 400, { ok: false, error: err instanceof Error ? err.message : String(err) })
        }
        return
      }
      if (path === '/argo/api/custom-sources/import-mcp' && req.method === 'POST') {
        const body = await readJsonBody(req)
        try {
          const result = await probeAndAdaptSource({
            kind: 'mcp',
            transport: body.transport || (body.command ? 'stdio' : 'http'),
            url: body.url || '',
            command: Array.isArray(body.command) ? body.command : undefined,
            tool: body.tool || '',
            headers: body.headers,
            engineId: body.engineId || body.suggestedEngineId || '',
            canary: body.canary || 'python',
            save: body.save !== false,
            overwrite: Boolean(body.overwrite),
          })
          sendJson(res, result.ok ? 200 : 422, result)
        } catch (err) {
          sendJson(res, 400, { ok: false, error: err instanceof Error ? err.message : String(err) })
        }
        return
      }
      if (path === '/argo/api/custom-sources/delete' && req.method === 'POST') {
        const body = await readJsonBody(req)
        try {
          const result = await deleteCustomSource(body.engineId || body.id || ''); sendJson(res, result.ok ? 200 : 404, result)
        } catch (err) {
          sendJson(res, 400, { ok: false, error: err instanceof Error ? err.message : String(err) })
        }
        return
      }
      if (path === '/argo/api/stream' && req.method === 'GET') {
        const query = (url.searchParams.get('q') || '').trim(); const rawMode = (url.searchParams.get('mode') || 'general').trim(); const mode = MODES.has(rawMode) ? rawMode : 'general'
        const rawDepth = (url.searchParams.get('depth') || '').trim().toLowerCase()
        const depth = ['search', 'deep', 'wide'].includes(rawDepth) ? rawDepth : (mode === 'research' ? 'wide' : (mode === 'verify' || mode === 'academic' ? 'deep' : 'search'))
        const rawDomain = (url.searchParams.get('domain') || '').trim().toLowerCase()
        const domainId = normalizeDomainPackId(rawDomain) || (mode === 'academic' ? 'academic' : 'general')
        const domainPack = getDomainPack(domainId)
        const rawScope = (url.searchParams.get('scope') || '').trim().toLowerCase()
        const scope = ['web', 'local', 'hybrid'].includes(rawScope) ? rawScope : (mode === 'local' ? 'local' : 'web')
        const effectiveMode = scope === 'local' ? 'local' : (depth === 'wide' ? 'research' : (depth === 'deep' && mode === 'general' ? 'verify' : mode))
        const refresh = url.searchParams.get('refresh') === '1'
        if (!query) {
          sendJson(res, 400, { error: 'missing_query' })
          return
        }
        res.statusCode = 200; res.setHeader('Content-Type', 'text/event-stream; charset=utf-8'); res.setHeader('Cache-Control', 'no-cache, no-transform'); res.setHeader('Connection', 'keep-alive')
        res.flushHeaders?.()
        const ac = new AbortController(); req.on('close', () => ac.abort()); const startedAt = Date.now()
        const cacheKey = `${effectiveMode}::${depth}::${domainId}::${scope}::${query.toLowerCase()}`
        try {
          const depthLabel = depth === 'wide' ? '广泛研究' : (depth === 'deep' ? '深度研究' : '快速搜索')
          sendSse(res, 'status', { stage: 'searching', message: `正在通过 Argo 检索（${depthLabel} · ${domainPack.labelZh}）…` })
          const researchTracks = (depth === 'wide' && scope !== 'local')
            ? (domainId === 'general' && rawDomain === '' ? buildCrossLingualTracks(query, 3) : buildDomainTracks(domainId, query, 4))
            : null
          sendSse(res, 'plan', {
            query,
            mode: effectiveMode,
            depth,
            domain: domainId,
            domainLabel: domainPack.labelZh,
            scope,
            modeLabel: `${depthLabel} · ${domainPack.labelZh}`,
            tracks: researchTracks ? researchTracks.map(t => t.title) : (scope === 'local' ? ['本机 FTS/rg 索引检索'] : ['智能路由检索', '证据梳理与引用']),
          })
          const credentials = typeof getCredentials === 'function' ? getCredentials() : undefined
          const env = await resolveArgoEnv(config, { credentials }).catch(() => ({}))
          const noCacheVal = (env && Object.prototype.hasOwnProperty.call(env, 'ARGO_NO_CACHE')) ? env.ARGO_NO_CACHE : process.env.ARGO_NO_CACHE
          const noCacheRaw = String(noCacheVal ?? '').trim().toLowerCase()
          const noCacheActive = refresh || ['1', 'true', 'yes', 'on', 'y', 't'].includes(noCacheRaw)
          const clarifyPromise = runClarifyIfShort(query, effectiveMode, env, ac.signal); let cards; let payload; let trackStats
          let cached = !noCacheActive ? getCached(cacheKey) : null
          let evidenceSummary = null; let cachedScored = false
          if (cached) {
            cards = cached.cards; payload = cached.payload; trackStats = cached.trackStats
            cachedScored = Object.prototype.hasOwnProperty.call(cached, 'evidenceSummary')
            evidenceSummary = cached.evidenceSummary || null
          } else {
            let pending = !noCacheActive ? inflight.get(cacheKey) : null
            if (!pending) {
              const searchSignal = noCacheActive ? ac.signal : new AbortController().signal
              const domainOverride = domainPack?.searchArgs?.intent ? { intent: domainPack.searchArgs.intent } : undefined
              pending = (async () => {
                if (scope === 'hybrid') {
                  const [webRes, locRes] = await Promise.all([
                    callArgoSearch(config, env, query, effectiveMode, noCacheActive, searchSignal, researchTracks, domainOverride),
                    callLocalSeek(config, env, query, 6, searchSignal),
                  ])
                  return {
                    payload: webRes.payload,
                    cards: mergeDedupCards([webRes.cards, locRes.cards], 16),
                    trackStats: webRes.trackStats,
                  }
                }
                return callArgoSearch(config, env, query, effectiveMode, noCacheActive, searchSignal, researchTracks, domainOverride)
              })().finally(() => inflight.delete(cacheKey))
              if (!noCacheActive) inflight.set(cacheKey, pending)
            }
            const resData = await pending; cards = resData.cards; payload = resData.payload; trackStats = resData.trackStats
          }
          const emitCards = () => sendSse(res, 'cards', {
            cards,
            funnel: payload?.funnel || null,
            engines: [...new Set(cards.map(c => c.source))],
            intentResolution: payload?.intent_resolution || null,
            warnings: Array.isArray(payload?.warnings) ? payload.warnings : [],
          })
          if (ac.signal.aborted) return
          const shouldScore = scope !== 'local' && cards.length > 0
          const firstPaint = cards.length > 0 && (shouldScore || Boolean(cached))
          if (firstPaint) emitCards()
          const clarify = await clarifyPromise; if (clarify) sendSse(res, 'clarify', clarify)
          let scoredNow = false
          if (shouldScore && !cachedScored) {
            sendSse(res, 'status', { stage: 'verifying', message: '正在核对来源可信度…' })
            const scored = await runEvidenceScoring(query, cards, env, ac.signal); cards = scored.cards; evidenceSummary = scored.evidenceSummary || null; scoredNow = true
          }
          if (evidenceSummary) sendSse(res, 'evidence', evidenceSummary)
          if (!cached || scoredNow) cards = annotateEvidenceTier(cards)
          if (!cached && !noCacheActive && cards.length > 0) setCached(cacheKey, { cards, payload, trackStats, evidenceSummary })
          if (!(firstPaint && !scoredNow)) emitCards()
          if (ac.signal.aborted) return
          sendSse(res, 'status', { stage: 'synthesizing', message: '正在结合检索证据生成结构化分析…' })
          const system = buildSystemPrompt(effectiveMode, domainPack); const evidence = buildEvidenceContext(cards); const userPrompt = cards.length > 0
            ? `问题：${query}\n\n以下是检索到的多源证据：\n\n${evidence}\n\n请严格依据上述证据回答，并在句末标注 [1]、[2] 等引用编号。`
            : `问题：${query}\n\n当前未检索到外部网页结果，请如实说明并给出可行的关键词调整建议。`
          const llmRes = await streamLlmAnswer(ctx, {system, messages: [{role: 'user', content: [{type: 'text', text: userPrompt}]}], signal: ac.signal, onDelta: (delta) => sendSse(res, 'answer', {delta}),})
          let finalText = llmRes.text || ''
          if (!llmRes.ok && finalText === '') {
            if (llmRes.reason !== 'no_model') {
              sendSse(res, 'answer-status', {
                status: 'fallback',
                message: `默认模型（${llmRes.model || 'unknown'}）暂不可用：${llmRes.message || llmRes.reason}，已自动切换为多源聚合直出视图`,
              })
            }
            finalText = buildFallbackSummary(query, effectiveMode, cards, llmRes)
            sendSse(res, 'answer', { delta: finalText })
          } else if (!llmRes.ok && llmRes.reason !== 'aborted') {
            sendSse(res, 'answer-status', {status: 'interrupted', message: llmRes.message || '模型输出中断，已保留已生成内容',})
          }
          const citations = extractCitations(finalText, cards); sendSse(res, 'citations', citations)
          if (depth === 'wide' || effectiveMode === 'research') {
            // scope=local 时 researchTracks 为 null，但卡片仍来自本机检索：至少算 1 条已完成轨，
            // 否则 evaluateGates 恒报 no_completed_tracks（2026-12-26 实测）。
            const total = (researchTracks || []).length || (cards.length > 0 ? 1 : 0)
            const stats = trackStats || {total, completed: cards.length > 0 ? total : 0, failed: 0,}
            const domainWarnings = industryWarningsFor(domainId, finalText, [], [])
            const gateAnswer = normalizeGateAnswer(finalText)
            const gate = evaluateGates({
              answer: gateAnswer,
              sources: cards.map((c, idx) => ({
                key: `S${idx + 1}`,
                url: c.url,
                title: c.title,
                domain: c.domain,
                confidence: c.verified ? 'high' : 'medium',
                claim: c.snippet || c.title || '',
                excerpt: c.snippet || '',
              })),
              tracks: researchTracks || [],
              extraWarnings: domainWarnings,
              stats: {sourceCount: cards.length, completedTracks: stats.completed, failedTracks: stats.failed,},
            })
            sendSse(res, 'gate', gate)
          }
          sendSse(res, 'done', {durationMs: Date.now() - startedAt, cardCount: cards.length, verifiedCount: cards.filter(c => c.verified).length, model: llmRes.model || 'none', usage: llmRes.usage || null,})
          recordDiag({
            query,
            mode,
            durationMs: Date.now() - startedAt,
            cardCount: cards.length,
            verifiedCount: cards.filter(c => c.verified).length,
            citedCount: citations.citedIndices.length,
            status: llmRes.ok ? 'ok' : (llmRes.reason || 'fallback'),
            usage: llmRes.usage || null,
          })
        } catch (err) {
          if (!ac.signal.aborted) {
            sendSse(res, 'failure', { message: String(err?.message ?? err) })
            recordDiag({query, mode, durationMs: Date.now() - startedAt, cardCount: 0, status: 'error', error: String(err?.message ?? err),})
          }
        } finally { if (!res.writableEnded) res.end() }
        return
      }
      if (path === '/argo/api/followup' && req.method === 'POST') {
        const body = await readJsonBody(req); const question = String(body.question || '').trim(); const cards = Array.isArray(body.cards)
          ? body.cards.filter(c => c && typeof c === 'object')
          : []
        const history = Array.isArray(body.history)
          ? body.history.filter(h => h && typeof h === 'object' && String(h.text || '').trim().length > 0)
          : []
        const mode = MODES.has(body.mode) ? body.mode : 'general'
        if (!question) {
          sendJson(res, 400, { error: 'missing_question' })
          return
        }
        res.statusCode = 200; res.setHeader('Content-Type', 'text/event-stream; charset=utf-8'); res.setHeader('Cache-Control', 'no-cache, no-transform'); res.setHeader('Connection', 'keep-alive')
        res.flushHeaders?.()
        const ac = new AbortController()
        const onClose = () => { if (!res.writableEnded) ac.abort() }
        if (typeof res.on === 'function') res.on('close', onClose)
        else if (typeof req.on === 'function') req.on('close', onClose)
        try {
          const evidence = buildEvidenceContext(cards)
          const messages = [
            {
              role: 'user',
              content: [{ type: 'text', text: `原始问题：${body.query || ''}\n\n已检索证据：\n${evidence}` }],
            },
            ...history.slice(-6).map(item => ({role: item.role === 'assistant' ? 'assistant' : 'user', content: [{type: 'text', text: String(item.text || '')}],})),
            {
              role: 'user',
              content: [{ type: 'text', text: `基于上述已检索证据继续追问：${question}\n请继续使用 [1]、[2] 引用编号；若当前证据未覆盖，请明确说明。` }],
            },
          ]
          const llmRes = await streamLlmAnswer(ctx, {system: buildSystemPrompt(mode), messages, signal: ac.signal, onDelta: (delta) => sendSse(res, 'answer', {delta}),})
          if (!llmRes.ok && !llmRes.text) {
            const msg = llmRes.reason === 'no_model'
              ? '当前宿主未配置默认模型，无法进行多轮追问推理。'
              : `默认模型（${llmRes.model || 'unknown'}）调用未完成：${llmRes.message || llmRes.reason}`
            sendSse(res, 'answer', { delta: msg })
          }
          sendSse(res, 'citations', extractCitations(llmRes.text || '', cards))
          sendSse(res, 'done', { ok: llmRes.ok })
        } catch (err) {
          if (!ac.signal.aborted) {sendSse(res, 'failure', {message: String(err?.message ?? err)})}
        } finally { if (!res.writableEnded) res.end() }
        return
      }
      sendJson(res, 404, { error: 'not_found', path })
    } catch (err) {
      sendJson(res, 500, { error: 'internal_error', message: String(err?.message ?? err) })
    }
  }
  workbenchHandler.dispose = () => clearInterval(timer); return workbenchHandler
}
export function registerArgoWorkbench(ctx, config, getCredentials, options = {}) {
  const attach = (targetCtx) => {
    let webServer
    try {
      webServer = targetCtx?.get?.('webServer') ?? targetCtx?.webServer
    } catch { return undefined }
    if (!webServer || typeof webServer.register !== 'function') return undefined; const handler = createWorkbenchHandler(targetCtx, config, getCredentials, options)
    const offs = [
      webServer.register({ kind: 'prefix', path: '/argo/api', auth: 'required', handler }),
      webServer.register({ kind: 'prefix', path: '/argo', handler }),
    ]
    return () => {
      handler.dispose?.()
      for (const off of offs) if (typeof off === 'function') off()
    }
  }
  if (typeof ctx?.inject === 'function') {
    try {
      ctx.inject(['webServer'], (subCtx) => { const off = attach(subCtx); if (off && typeof subCtx.effect === 'function') subCtx.effect(() => off) })
      return undefined
    } catch {
    }
  }
  const direct = attach(ctx); if (direct && typeof ctx?.effect === 'function') ctx.effect(() => direct); return direct
}
