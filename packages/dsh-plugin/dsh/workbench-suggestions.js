import { closeSync, mkdirSync, openSync, readdirSync, readFileSync, readSync, renameSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { resolveStateDir } from './diagnostics.js'
import { acquireStateFileLock, releaseStateFileLock } from './workbench-io.js'
const RECENT_CACHE_TTL_MS = 30 * 1000
const RECENT_TAIL_BYTES = 24576
const CJK_RE = /[\u4e00-\u9fff]/
const DEFAULT_REFRESH_TIME = '08:30'
const TIME_HHMM_RE = /^([01]\d|2[0-3]):([0-5]\d)$/
const HOTSPOT_ENGINES = {zh: ['toutiao_hot', 'weibo_hot', 'zhihu_hot_app', 'douyin_hot', 'bilibili_hot'], en: ['hackernews', 'x_trending'],}
const COLD_START_FALLBACK = {
  general: {zh: ['今日科技与 AI 行业重要进展', '近期值得关注的开源工具发布'], en: ['Major AI and engineering updates today', 'Notable open-source releases this week'],},
  hotspot: {zh: ['今日全网热议技术与财经事件梳理'], en: ['Top trending tech and market discussions today'],},
  verify: {zh: ['核验近期热点传闻的官方原始出处'], en: ['Fact-check trending claims against primary sources'],},
  research: {zh: ['选择一个主题展开多源深度调研'], en: ['Start a multi-source deep research topic'],},
  compare: {zh: ['对比两个候选技术或产品的优缺点与成本'], en: ['Compare two candidate tools on trade-offs and cost'],},
  academic: {zh: ['检索近期代表性论文与基准评测'], en: ['Survey recent benchmark papers on your topic'],},
  plugin: {zh: ['检索并对比目标插件的功能与社区评价'], en: ['Evaluate candidate plugins and community feedback'],},
  local: {zh: ['README', 'AGENTS'], en: ['README', 'AGENTS'],},
}
const STOP_WORDS = new Set(['the', 'and', 'for', 'with', 'from', 'that', 'this', 'what', 'how', 'why', 'are', 'was', '最新', '近期', '今天', '今日', '推荐', '对比', '分析', '如何', '怎么', '什么', '一下',])
const recentCache = { ts: 0, dir: '', zh: [], en: [], all: [] }
function hotspotStoreFile() { return join(resolveStateDir(), 'workbench-hotspots.json') }
export function normalizeRefreshTime(raw) { const s = String(raw || '').trim(); return TIME_HHMM_RE.test(s) ? s : null }
export function localDateKey(now = new Date()) {
  const y = now.getFullYear(); const m = String(now.getMonth() + 1).padStart(2, '0'); const d = String(now.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}
export function loadHotspotStore() {
  const empty = {refreshTime: DEFAULT_REFRESH_TIME, lastRefreshedDate: '', lastRefreshedAt: '', lastFailedAt: '', zh: [], en: [],}
  try {
    const raw = JSON.parse(readFileSync(hotspotStoreFile(), 'utf8')); if (!raw || typeof raw !== 'object') return empty
    return {
      refreshTime: normalizeRefreshTime(raw.refreshTime) || DEFAULT_REFRESH_TIME,
      lastRefreshedDate: typeof raw.lastRefreshedDate === 'string' ? raw.lastRefreshedDate : '',
      lastRefreshedAt: typeof raw.lastRefreshedAt === 'string' ? raw.lastRefreshedAt : '',
      lastFailedAt: typeof raw.lastFailedAt === 'string' ? raw.lastFailedAt : '',
      zh: Array.isArray(raw.zh) ? raw.zh.filter((x) => typeof x === 'string' && x.trim()) : [],
      en: Array.isArray(raw.en) ? raw.en.filter((x) => typeof x === 'string' && x.trim()) : [],
    }
  } catch { return empty }
}
export function saveHotspotStore(store) {
  const file = hotspotStoreFile()
  try {
    mkdirSync(dirname(file), { recursive: true })
    const tmp = `${file}.tmp.${process.pid}.${Date.now()}`
    writeFileSync(tmp, JSON.stringify(store, null, 2), 'utf8'); renameSync(tmp, file)
  } catch {  }
}
export function updateRefreshTime(rawTime) {
  const normalized = normalizeRefreshTime(rawTime); if (!normalized) return null; const store = loadHotspotStore(); store.refreshTime = normalized
  saveHotspotStore(store); return store
}
export function isDailyRefreshDue(store, now = new Date()) {
  const today = localDateKey(now); if (store?.lastRefreshedDate === today) return false; const target = normalizeRefreshTime(store?.refreshTime) || DEFAULT_REFRESH_TIME; const [hh, mm] = target.split(':').map(Number)
  const curMinutes = now.getHours() * 60 + now.getMinutes(); return curMinutes >= hh * 60 + mm
}
function cleanTitle(raw) {
  return String(raw || '')
    .replace(/https?:\/\/\S+/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 44)
}
export async function refreshDailyHotspots({ runCli = undefined, now = new Date() } = {}) {
  const store = loadHotspotStore(); if (typeof runCli !== 'function') return store
  const lock = acquireStateFileLock(`${hotspotStoreFile()}.lock`)
  if (!lock) {
    return { ...store, skipped: 'lock_busy' }
  }
  try {
    return await collectHotspots(store, runCli, now)
  } finally { releaseStateFileLock(lock) }
}
async function collectHotspots(store, runCli, now) {
  const nextZh = []; const nextEn = []; const seen = new Set()
  const collect = async (lang, engines, bucket) => {
    const query = lang === 'zh' ? '今日热榜' : 'trending'; const settled = await Promise.allSettled(engines.map((eng) => runCli(['search', query, '--engine', eng, '-n', '8', '--json', '--fields', 'agent'])),)
    const perEngine = []
    for (const res of settled) {
      if (res.status !== 'fulfilled' || !res.value) continue; const list = Array.isArray(res.value.results) ? res.value.results : []; const cleaned = []
      for (const item of list) { const title = cleanTitle(item?.title); if (title.length >= 5) cleaned.push(title) }
      if (cleaned.length > 0) perEngine.push(cleaned)
    }
    let idx = 0
    while (bucket.length < 16) {
      let progressed = false
      for (const list of perEngine) {
        if (idx >= list.length) continue; progressed = true; const title = list[idx]
        if (!seen.has(title)) { seen.add(title); bucket.push(title); if (bucket.length >= 16) break }
      }
      if (!progressed) break; idx += 1
    }
  }
  await Promise.all([collect('zh', HOTSPOT_ENGINES.zh, nextZh), collect('en', HOTSPOT_ENGINES.en, nextEn),])
  const updated = {refreshTime: store.refreshTime || DEFAULT_REFRESH_TIME, zh: nextZh.length > 0 ? nextZh : store.zh, en: nextEn.length > 0 ? nextEn : store.en,}
  if (nextZh.length + nextEn.length > 0) {
    updated.lastRefreshedDate = localDateKey(now); updated.lastRefreshedAt = now.toISOString()
  } else { updated.lastRefreshedDate = store.lastRefreshedDate; updated.lastRefreshedAt = store.lastRefreshedAt; updated.lastFailedAt = now.toISOString() }
  saveHotspotStore(updated); return updated
}
export function createHotspotRefresher({
  buildRunner = undefined,
  loadStore = loadHotspotStore,
  failRetryMs = 60 * 60 * 1000,
} = {}) {
  let inflight = null; const retryDue = (store) =>
    isDailyRefreshDue(store) &&
    !(store?.lastFailedAt && Number.isFinite(Date.parse(store.lastFailedAt)) &&
      Date.now() - Date.parse(store.lastFailedAt) < failRetryMs)
  const trigger = () => {
    if (inflight) return inflight
    inflight = (async () => {
      try {
        const runCli = typeof buildRunner === 'function' ? await buildRunner() : undefined
        return await refreshDailyHotspots({ runCli })
      } catch { return loadStore() }
      finally { inflight = null }
    })()
    return inflight
  }
  return { trigger, retryDue, isBusy: () => inflight !== null }
}
function readFileTailSync(filePath, maxBytes) {
  let fd
  try {
    const size = statSync(filePath).size; if (size <= 0) return ''; const len = Math.min(size, maxBytes); const buf = Buffer.allocUnsafe(len)
    fd = openSync(filePath, 'r'); const bytesRead = readSync(fd, buf, 0, len, size - len); return buf.subarray(0, bytesRead).toString('utf8')
  } finally {
    if (fd !== undefined) {
      try { closeSync(fd) } catch {  }
    }
  }
}
let legacyFeedCache = { path: '', mtimeMs: -1, size: -1, raw: null }
function readLegacyFeedHotspots(lang) {
  const out = []; const seen = new Set()
  try {
    const file = join(resolveStateDir(), 'feed_cache.json')
    const st = statSync(file)
    let raw = legacyFeedCache.raw
    if (legacyFeedCache.path !== file || legacyFeedCache.mtimeMs !== st.mtimeMs || legacyFeedCache.size !== st.size) {
      raw = JSON.parse(readFileSync(file, 'utf8'))
      legacyFeedCache = { path: file, mtimeMs: st.mtimeMs, size: st.size, raw }
    }
    const entries = Object.entries(raw && typeof raw === 'object' ? raw : {})
      .sort((a, b) => (b[1]?.ts || 0) - (a[1]?.ts || 0))
    for (const [, feed] of entries) {
      for (const item of (Array.isArray(feed?.items) ? feed.items : []).slice(0, 6)) {
        const title = cleanTitle(item?.title); if (title.length < 6 || seen.has(title)) continue; const isZh = CJK_RE.test(title); if ((lang === 'en' && isZh) || (lang === 'zh' && !isZh)) continue
        seen.add(title); out.push(title); if (out.length >= 8) return out
      }
    }
  } catch {  }
  return out
}
function readRecentQueries(lang, limit = 5) {
  const now = Date.now(); const dir = resolveStateDir()
  if (recentCache.dir === dir && now - recentCache.ts < RECENT_CACHE_TTL_MS) {
    return {list: (lang === 'en' ? recentCache.en : recentCache.zh).slice(0, limit), all: recentCache.all,}
  }
  const zh = []; const en = []; const all = []; const seen = new Set()
  try {
    const tail = readFileTailSync(join(dir, 'usage_log', 'query.jsonl'), RECENT_TAIL_BYTES)
    for (const line of tail.split('\n').reverse()) {
      if (!line.trim()) continue
      try {
        const row = JSON.parse(line); const q = cleanTitle(row?.query); if (q.length < 3 || q.length > 40 || (row?.count || 0) <= 0 || seen.has(q)) continue; seen.add(q)
        all.push(q)
        if (CJK_RE.test(q)) {
          if (zh.length < 10) zh.push(q)
        } else if (en.length < 10) { en.push(q) }
        if (zh.length >= 10 && en.length >= 10) break
      } catch {  }
    }
  } catch {  }
  Object.assign(recentCache, { ts: now, dir, zh, en, all })
  return { list: (lang === 'en' ? en : zh).slice(0, limit), all }
}
export function extractInterestTokens(queries = [], watches = []) {
  const freq = new Map()
  const addText = (text, weight) => {
    const raw = String(text || '').toLowerCase()
    for (const m of raw.match(/[a-z][a-z0-9_-]{2,}/g) || []) { if (!STOP_WORDS.has(m)) freq.set(m, (freq.get(m) || 0) + weight) }
    for (const m of raw.match(/[\u4e00-\u9fff]{2,4}/g) || []) { if (!STOP_WORDS.has(m)) freq.set(m, (freq.get(m) || 0) + weight) }
  }
  for (const w of watches) addText(w?.query || w, 3); for (const q of queries) addText(q, 1); return [...freq.entries()]
    .sort((a, b) => b[1] - a[1])
    .slice(0, 24)
    .map(([tok]) => tok)
}
export function rankHotspotsByInterest(hotspots, interestTokens) {
  if (!Array.isArray(hotspots) || hotspots.length === 0) return []
  if (!interestTokens.length) return hotspots.map((q) => ({ query: q, score: 0 }))
  return hotspots
    .map((q, idx) => {
      const low = q.toLowerCase(); let score = 0
      for (const tok of interestTokens) { if (low.includes(tok)) score += 1 }
      return { query: q, score, idx }
    })
    .sort((a, b) => (b.score - a.score) || (a.idx - b.idx))
}
function readLocalWorkspaceHints(cwd = process.cwd(), limit = 5) {
  try {
    const entries = readdirSync(cwd, { withFileTypes: true })
      .filter((e) => !e.name.startsWith('.') && e.name !== 'node_modules' && e.name !== '__pycache__')
      .map((e) => {
        try {
          return { name: e.name, mtime: statSync(join(cwd, e.name)).mtimeMs }
        } catch {
          return { name: e.name, mtime: 0 }
        }
      })
      .sort((a, b) => b.mtime - a.mtime)
      .slice(0, limit)
    return entries.map((e) => e.name)
  } catch { return [] }
}
export function buildSuggestions(mode = 'general', rawLang = 'zh', shuffle = false, options = {}) {
  const lang = String(rawLang || '').toLowerCase().startsWith('en') ? 'en' : 'zh'; const store = options.hotspotStore || loadHotspotStore(); const watches = Array.isArray(options.watches) ? options.watches : []
  const items = []; const seen = new Set()
  const push = (query, tag, source) => {
    const q = String(query || '').trim(); if (!q || seen.has(q)) return; seen.add(q)
    items.push({ query: q, tag, source })
  }
  const meta = {refreshTime: store.refreshTime || DEFAULT_REFRESH_TIME, lastRefreshedAt: store.lastRefreshedAt || '', lastRefreshedDate: store.lastRefreshedDate || '',}
  if (mode === 'local') {
    const localTag = lang === 'en' ? 'Workspace' : '工作区'; const dirs = readLocalWorkspaceHints(options.cwd, 5); for (const d of dirs) push(d, localTag, 'workspace')
    if (items.length < 3) { const fb = (COLD_START_FALLBACK.local[lang] || COLD_START_FALLBACK.local.zh); for (const q of fb) push(q, lang === 'en' ? 'Hint' : '引导', 'fallback') }
    return { ok: true, mode, lang, items: items.slice(0, 7), meta }
  }
  const { list: recentList, all: recentAll } = options.recentQueries
    ? { list: options.recentQueries, all: options.recentQueries }
    : readRecentQueries(lang, 4)
  const rawHotspots = (lang === 'en' ? store.en : store.zh); const hotspotPool = rawHotspots.length > 0 ? [...rawHotspots] : readLegacyFeedHotspots(lang); const interestTokens = extractInterestTokens(recentAll, watches)
  const rankedHotspots = rankHotspotsByInterest(hotspotPool, interestTokens)
  if (shuffle && rankedHotspots.length > 2) { const head = rankedHotspots.slice(0, 2); const rest = rankedHotspots.slice(2).sort(() => Math.random() - 0.5); rankedHotspots.splice(0, rankedHotspots.length, ...head, ...rest) }
  const relatedTag = lang === 'en' ? 'For You' : '相关热点'; const hotTag = lang === 'en' ? 'Hot' : '实时热点'; const watchTag = lang === 'en' ? 'Watch' : '我的追踪'; const recentTag = lang === 'en' ? 'Recent' : '近期常搜'
  const fallbackTag = lang === 'en' ? 'Guide' : '引导'
  for (const h of rankedHotspots.filter((x) => x.score > 0).slice(0, 3)) {push(h.query, relatedTag, 'hotspot-matched')}
  for (const w of watches.slice(0, 2)) { if (w?.query) push(w.query, watchTag, 'watch') }
  for (const h of rankedHotspots.filter((x) => x.score === 0).slice(0, 4)) { if (items.length >= 5) break; push(h.query, hotTag, 'hotspot') }
  for (const q of recentList) { if (items.length >= 7) break; push(q, recentTag, 'history') }
  if (items.length < 3) {
    const fbPool = COLD_START_FALLBACK[mode] || COLD_START_FALLBACK.general
    for (const q of fbPool[lang] || fbPool.zh) {push(q, fallbackTag, 'fallback')}
  }
  return { ok: true, mode, lang, items: items.slice(0, 7), meta }
}
export function buildRadarHotspots({ lang: rawLang = 'zh', domain = 'all', topics = [], domainPacks = [], hotspotStore = null } = {}) {
  const lang = String(rawLang || '').toLowerCase().startsWith('en') ? 'en' : 'zh'
  const store = hotspotStore || loadHotspotStore()
  const rawPool = lang === 'en' ? store.en : store.zh
  const pool = rawPool.length > 0 ? [...rawPool] : readLegacyFeedHotspots(lang)
  const packs = Array.isArray(domainPacks) ? domainPacks : []
  const activeTopics = Array.isArray(topics) ? topics.filter(t => t && t.enabled !== false) : []
  const classifyDomain = (title) => {
    const low = title.toLowerCase()
    let bestId = 'general'
    let bestHits = 0
    for (const pack of packs) {
      if (!pack || pack.id === 'general') continue
      const kws = [...(pack.hotspotKeywords?.zh || []), ...(pack.hotspotKeywords?.en || [])]
      let hits = 0
      for (const kw of kws) {
        if (kw && low.includes(String(kw).toLowerCase())) hits += 1
      }
      if (hits > bestHits) { bestHits = hits; bestId = pack.id }
    }
    return bestId
  }
  const matchTopics = (title) => {
    const low = title.toLowerCase()
    const matched = []
    for (const t of activeTopics) {
      const terms = [
        ...(Array.isArray(t.keywords) ? t.keywords : []),
        ...extractInterestTokens([t.query || t.title || ''], []),
      ]
      if (terms.some(tok => tok && low.includes(tok.toLowerCase()))) {
        matched.push({ id: t.id, title: t.title || t.query })
      }
    }
    return matched
  }
  const items = pool.map((title, idx) => {
    const itemDomain = classifyDomain(title)
    const matchedTopics = matchTopics(title)
    return {
      id: `hs_${idx + 1}`,
      title,
      domain: itemDomain,
      matchedTopics,
      score: matchedTopics.length * 3 + (itemDomain !== 'general' ? 1 : 0),
    }
  })
  const filtered = domain && domain !== 'all'
    ? items.filter(it => it.domain === domain || it.matchedTopics.length > 0)
    : items
  filtered.sort((a, b) => b.score - a.score)
  return {
    ok: true,
    lang,
    domain,
    items: filtered.slice(0, 24),
    totalPool: pool.length,
    meta: {
      refreshTime: store.refreshTime || DEFAULT_REFRESH_TIME,
      lastRefreshedAt: store.lastRefreshedAt || '',
      lastRefreshedDate: store.lastRefreshedDate || '',
    },
  }
}
