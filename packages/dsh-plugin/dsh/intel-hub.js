import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import {
  buildEvidenceContext,
  buildFallbackSummary,
  buildSystemPrompt,
  callArgoSearch,
  MODES,
  streamLlmAnswer,
} from './workbench-search.js'
import { acquireStateFileLock, releaseStateFileLock } from './workbench-io.js'

import { getDomainPack } from './domain-packs.js'
const MAX_TOPICS = 30
const MAX_HISTORY = 15
const MAX_RUN_LOGS = 60
const MAX_SEEN_URLS = 200
const MAX_COMPANIES = 50
const MAX_COMPARISONS = 20

// 垂直模板：只预填主题字段（模式、域限定、维度、间隔），不新增实体类型。
// 域（domain）只透传给会消费该参数的引擎；不消费域参数的引擎沿用路由自动选源，
// 并在结果层标注实际命中来源。手动改任一字段即脱离模板（界面显示自定义，服务端只存字段）。
export const TOPIC_TEMPLATES = {
  general: { label: '通用追踪', mode: 'hotspot', domain: '', dimensions: [], intervalMinutes: 1440 },
  academic: { label: '科研学术', mode: 'academic', domain: 'academic', dimensions: ['新论文与预印本', '方法与实验结论', '引用与学术影响', '局限与争议'], intervalMinutes: 10080 },
  industry: { label: '商业行研', mode: 'research', domain: 'industry', dimensions: ['财报与业绩口径', '竞争格局与定价变化', '监管政策与供应链', '证伪信号与风险'], intervalMinutes: 1440 },
  tech: { label: '科技工程', mode: 'hotspot', domain: 'tech', dimensions: ['版本发布与变更', '基准与性能指标', '社区口碑与故障', '生态替代路线'], intervalMinutes: 1440 },
  sports: { label: '体育赛事', mode: 'hotspot', domain: 'sports', dimensions: ['官方战报与积分', '伤病与轮换名单', '转会签约核验', '技战术对位前瞻'], intervalMinutes: 720 },
  media: { label: '影音追踪', mode: 'hotspot', domain: 'video', dimensions: ['新作与更新', '口碑与评分变化', '播出与上线动态', '争议与热度'], intervalMinutes: 1440 },
  finance: { label: '财经追踪', mode: 'research', domain: 'finance', dimensions: ['业绩与财报', '公告与监管', '市场与资金流', '风险与事件'], intervalMinutes: 1440 },
  company: { label: '公司追踪', mode: 'research', domain: 'company', dimensions: ['产品与技术演进', '商业化与定价策略', '关键客户与生态合作', '融资、财报与风险动态'], intervalMinutes: 1440 },
  social: { label: '社媒舆情', mode: 'hotspot', domain: 'social', dimensions: ['核心结论与现状', '事件脉络', '各方立场与争议', '影响与后续'], intervalMinutes: 360 },
}

export function normalizeTopicMode(mode) {
  return MODES.has(mode) ? mode : 'hotspot'
}

export function normalizeTopicDomain(domain) {
  return String(domain || '').trim().replace(/\s+/g, '_').slice(0, 40)
}

function normalizeDimensions(dimensions) {
  if (!Array.isArray(dimensions)) return []
  return dimensions.map(d => String(d || '').trim()).filter(Boolean).slice(0, 8)
}

function nextRunAfter(intervalMinutes, from = Date.now()) {
  return new Date(from + Math.max(60, Math.min(43200, Number(intervalMinutes) || 1440)) * 60000).toISOString()
}

export const DEFAULT_DIGEST_PROMPT = [
  '请将以下多个追踪主题的最新情报汇总为一份高密度「每日情报总览」：',
  '1. 先用 3-5 条核心要点概括今日最值得关注的变化；',
  '2. 按主题分节列出新增动态，严禁编造未出现的事实，每条事实句末保留 [来源编号]；',
  '3. 若某主题本期无新增变化，一句话带过即可；',
  '4. 结尾给出「值得深挖的 2 个信号」。',
].join('\n')

export const DEFAULT_COMPANY_DIMENSIONS = [
  '产品与技术演进',
  '商业化与定价策略',
  '关键客户与生态合作',
  '融资、财报与风险动态',
]

function normalizeUrl(url) {
  return String(url || '').trim().replace(/#.*$/, '').replace(/\/+$/, '').toLowerCase()
}

function slugify(name) {
  const clean = String(name || '').trim().toLowerCase().replace(/[^a-z0-9\u4e00-\u9fff]+/g, '-').replace(/^-+|-+$/g, '')
  return clean.slice(0, 48) || `item-${Date.now().toString(36)}`
}

function defaultIntelDir() {
  const base = process.env.ARGO_STATE_DIR || join(process.env.XDG_STATE_HOME || join(homedir(), '.local', 'state'), 'argo')
  return join(base, 'intel')
}

function emptyState() {
  return {
    version: 1,
    digestPrompt: DEFAULT_DIGEST_PROMPT,
    topics: [],
    digests: [],
    companies: [],
    comparisons: [],
    runLogs: [],
  }
}

export function createIntelHub(ctx, config, getCredentials, options = {}) {
  const baseDir = options.baseDir || defaultIntelDir()
  const stateFile = join(baseDir, 'state.json')
  const lockFile = `${stateFile}.lock`
  const reportsDir = join(baseDir, 'reports')

  const searchFn = options.searchFn || (async (query, mode, env, signal, overrides) => callArgoSearch(config, env, query, mode, true, signal, null, overrides))
  const llmFn = options.llmFn || (async (params) => streamLlmAnswer(ctx, params))
  const envFn = options.envFn || (async () => {
    const { resolveArgoEnv } = await import('./specs.js')
    return resolveArgoEnv(config, { credentials: getCredentials?.() })
  })

  function ensureDirs() {
    mkdirSync(join(reportsDir, 'companies'), { recursive: true })
    mkdirSync(join(reportsDir, 'digests'), { recursive: true })
    mkdirSync(join(reportsDir, 'comparisons'), { recursive: true })
  }

  function loadState() {
    try {
      if (!existsSync(stateFile)) return emptyState()
      const parsed = JSON.parse(readFileSync(stateFile, 'utf8'))
      return {
        ...emptyState(),
        ...(parsed && typeof parsed === 'object' ? parsed : {}),
        topics: Array.isArray(parsed?.topics) ? parsed.topics : [],
        digests: Array.isArray(parsed?.digests) ? parsed.digests : [],
        companies: Array.isArray(parsed?.companies) ? parsed.companies : [],
        comparisons: Array.isArray(parsed?.comparisons) ? parsed.comparisons : [],
        runLogs: Array.isArray(parsed?.runLogs) ? parsed.runLogs : [],
        digestPrompt: typeof parsed?.digestPrompt === 'string' && parsed.digestPrompt.trim() ? parsed.digestPrompt : DEFAULT_DIGEST_PROMPT,
      }
    } catch {
      return emptyState()
    }
  }

  function mutateState(mutator) {
    ensureDirs()
    const lock = acquireStateFileLock(lockFile)
    if (!lock) {
      throw Object.assign(new Error('intel_busy'), { code: 'INTEL_BUSY' })
    }
    try {
      const state = loadState()
      const next = mutator(state) || state
      const tmp = `${stateFile}.${process.pid}.${Date.now()}.tmp`
      writeFileSync(tmp, JSON.stringify(next, null, 2), 'utf8')
      renameSync(tmp, stateFile)
      return next
    } finally {
      releaseStateFileLock(lock)
    }
  }

  function writeMarkdownArchive(subdir, filename, content) {
    ensureDirs()
    const fullPath = join(reportsDir, subdir, filename)
    writeFileSync(fullPath, content, 'utf8')
    return fullPath
  }

  function getOverview({ hasLlm = false } = {}) {
    const state = loadState()
    const hasTracking = state.topics.length > 0 || state.companies.length > 0
    const hasDigest = state.digests.length > 0
    const onboarding = [
      { id: 'engine', label: '检索引擎就绪（免密源开箱可用）', done: true },
      { id: 'model', label: '宿主默认模型已配置', done: Boolean(hasLlm) },
      { id: 'track', label: '创建首个追踪主题或公司档案', done: hasTracking },
      { id: 'digest', label: '生成首份汇总日报或友商对比', done: hasDigest || state.comparisons.length > 0 },
    ]
    return {
      ok: true,
      baseDir,
      digestPrompt: state.digestPrompt,
      topics: state.topics,
      digests: state.digests,
      companies: state.companies,
      comparisons: state.comparisons,
      runLogs: Array.isArray(state.runLogs) ? state.runLogs : [],
      onboarding: {
        doneCount: onboarding.filter(s => s.done).length,
        total: onboarding.length,
        steps: onboarding,
      },
    }
  }

  function addTopic({ title, query, requirements = '', intervalMinutes, mode, domain, dimensions, template, keywords, notifyOnChangeOnly = true, enabled = true }) {
    const cleanQuery = String(query || title || '').trim()
    const cleanTitle = String(title || cleanQuery).trim().slice(0, 60)
    if (!cleanQuery) throw Object.assign(new Error('missing_query'), { code: 'MISSING_QUERY' })
    const tpl = TOPIC_TEMPLATES[template] || null
    const pack = !tpl && domain ? getDomainPack(domain) : null
    const mins = Math.max(60, Math.min(43200, Number(intervalMinutes) || tpl?.intervalMinutes || 1440))
    const kwList = Array.isArray(keywords)
      ? keywords.map(k => String(k || '').trim()).filter(Boolean).slice(0, 12)
      : (typeof keywords === 'string' ? keywords.split(/[,，\s]+/).map(s => s.trim()).filter(Boolean).slice(0, 12) : [])
    const item = {
      id: `tp_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
      title: cleanTitle,
      query: cleanQuery,
      keywords: kwList,
      requirements: String(requirements || '').trim().slice(0, 400),
      mode: normalizeTopicMode(mode || tpl?.mode),
      domain: normalizeTopicDomain(domain !== undefined ? domain : tpl?.domain),
      dimensions: normalizeDimensions(dimensions !== undefined ? dimensions : (tpl?.dimensions || pack?.intelDimensions)),
      template: tpl ? template : '',
      intervalMinutes: mins,
      notifyOnChangeOnly: notifyOnChangeOnly !== false,
      enabled: enabled !== false,
      createdAt: new Date().toISOString(),
      nextRunAt: nextRunAfter(mins),
      lastRunAt: null,
      lastStatus: 'pending',
      changeStatus: 'pending',
      lastBlocker: '',
      lastNewCount: 0,
      lastCardCount: 0,
      lastSummary: '',
      lastCards: [],
      seenUrls: [],
      history: [],
    }
    const state = mutateState((s) => {
      s.topics.unshift(item)
      if (s.topics.length > MAX_TOPICS) s.topics.length = MAX_TOPICS
      return s
    })
    return { ok: true, item, topics: state.topics }
  }

  function deleteTopic(id) {
    const cleanId = String(id || '').trim()
    const state = mutateState((s) => {
      s.topics = s.topics.filter(t => t.id !== cleanId)
      return s
    })
    return { ok: true, topics: state.topics }
  }

  async function runTopic(id) {
    const stateBefore = loadState()
    const target = stateBefore.topics.find(t => t.id === id)
    if (!target) throw Object.assign(new Error('topic_not_found'), { code: 'NOT_FOUND' })
    const started = Date.now()
    const env = await envFn().catch(() => ({}))
    const seenSet = new Set(Array.isArray(target.seenUrls) ? target.seenUrls : [])
    const topicMode = normalizeTopicMode(target.mode)
    const topicDomain = normalizeTopicDomain(target.domain)
    const topicDimensions = normalizeDimensions(target.dimensions)
    try {
      const runSearch = typeof searchFn === 'function'
        ? (q, m, e, s) => searchFn(q, m, e, s, topicDomain ? { domain: topicDomain } : undefined)
        : null
      const { cards = [] } = await runSearch(target.query, topicMode, env, AbortSignal.timeout(45000))
      const newCards = cards.filter(c => {
        const key = normalizeUrl(c?.url)
        return key && !seenSet.has(key)
      })
      const isSubsequentNoChange = Boolean(target.lastRunAt) && newCards.length === 0 && target.notifyOnChangeOnly !== false
      const activeCards = newCards.length > 0 ? newCards : cards
      let summary = target.lastSummary || ''
      if (!isSubsequentNoChange) {
        if (activeCards.length > 0) {
          const evidence = buildEvidenceContext(activeCards, 9000)
          const prompt = [
            `主题追踪：${target.title}（检索词：${target.query}）`,
            topicDimensions.length ? `追踪维度：${topicDimensions.join('、')}` : '',
            topicDomain ? `垂直域限定：${topicDomain}（引擎不支持域参数时按路由自动选源，以实际命中来源为准）` : '',
            target.requirements ? `定制要求：${target.requirements}` : '',
            `本期共检索 ${cards.length} 条来源，其中新增未见过来源 ${newCards.length} 条。`,
            '',
            '最新检索证据：',
            evidence,
            '',
            '请输出简洁的结构化本期追踪快报（重点突出新增变化），句末保留 [1]、[2] 引用编号；禁止编造证据外事实。',
          ].filter(Boolean).join('\n')
          const llmRes = await llmFn({
            system: buildSystemPrompt(topicMode),
            messages: [{ role: 'user', content: [{ type: 'text', text: prompt }] }],
            signal: AbortSignal.timeout(35000),
            onDelta: () => {},
          })
          summary = llmRes.text || buildFallbackSummary(target.query, 'hotspot', activeCards, llmRes)
        } else {
          summary = '本期未检索到新动态。'
        }
      }

      const nextSeen = [...new Set([...cards.map(c => normalizeUrl(c?.url)).filter(Boolean), ...seenSet])].slice(0, MAX_SEEN_URLS)
      const runAt = new Date().toISOString()
      const durationMs = Date.now() - started
      const changeStatus = isSubsequentNoChange ? 'unchanged' : (newCards.length > 0 || !target.lastRunAt ? 'changed' : 'unchanged')
      const state = mutateState((s) => {
        const idx = s.topics.findIndex(t => t.id === id)
        if (idx >= 0) {
          const cur = s.topics[idx]
          const prevHistory = Array.isArray(cur.history) ? cur.history : []
          const prevEntry = prevHistory[0] || null
          const nextHistory = isSubsequentNoChange
            ? prevHistory
            : [{
                id: `hr_${Date.now().toString(36)}`,
                runAt,
                newCount: newCards.length,
                cardCount: cards.length,
                summary,
                changeStatus,
                supersedes: prevEntry?.id || null,
                durationMs,
              }, ...prevHistory].slice(0, MAX_HISTORY)
          s.topics[idx] = {
            ...cur,
            lastRunAt: runAt,
            nextRunAt: nextRunAfter(cur.intervalMinutes),
            lastStatus: 'ok',
            changeStatus,
            lastBlocker: '',
            lastNewCount: newCards.length,
            lastCardCount: cards.length,
            lastSummary: summary,
            lastCards: isSubsequentNoChange ? (cur.lastCards || []) : activeCards.slice(0, 12),
            seenUrls: nextSeen,
            history: nextHistory,
          }
        }
        const logs = Array.isArray(s.runLogs) ? s.runLogs : []
        logs.unshift({
          runAt,
          topicId: id,
          topicTitle: target.title,
          domain: topicDomain || 'general',
          status: changeStatus,
          newCount: newCards.length,
          cardCount: cards.length,
          blocker: '',
          durationMs,
        })
        s.runLogs = logs.slice(0, MAX_RUN_LOGS)
        return s
      })
      return { ok: true, changeStatus, item: state.topics.find(t => t.id === id), topics: state.topics }
    } catch (err) {
      const msg = String(err?.message ?? err)
      const runAt = new Date().toISOString()
      const durationMs = Date.now() - started
      const state = mutateState((s) => {
        const idx = s.topics.findIndex(t => t.id === id)
        if (idx >= 0) {
          const cur = s.topics[idx]
          s.topics[idx] = {
            ...cur,
            lastRunAt: runAt,
            nextRunAt: nextRunAfter(cur.intervalMinutes),
            lastStatus: `error: ${msg}`,
            changeStatus: 'failed',
            lastBlocker: msg,
          }
        }
        const logs = Array.isArray(s.runLogs) ? s.runLogs : []
        logs.unshift({
          runAt,
          topicId: id,
          topicTitle: target.title,
          domain: topicDomain || 'general',
          status: 'failed',
          newCount: 0,
          cardCount: 0,
          blocker: msg,
          durationMs,
        })
        s.runLogs = logs.slice(0, MAX_RUN_LOGS)
        return s
      })
      return { ok: false, error: msg, changeStatus: 'failed', item: state.topics.find(t => t.id === id), topics: state.topics }
    }
  }

  async function retryFailedTopics() {
    const state = loadState()
    const targets = state.topics.filter(t => !t.lastRunAt || String(t.lastStatus || '').startsWith('error'))
    const results = []
    for (const t of targets) {
      results.push(await runTopic(t.id))
    }
    return { ok: true, retried: results.length, topics: loadState().topics }
  }

  function saveDigestPrompt(prompt) {
    const clean = String(prompt || '').trim()
    const nextPrompt = clean || DEFAULT_DIGEST_PROMPT
    const state = mutateState((s) => { s.digestPrompt = nextPrompt; return s })
    return { ok: true, digestPrompt: state.digestPrompt }
  }

  async function generateDigest({ customPrompt = '', hotspots = [] } = {}) {
    const state = loadState()
    const readyTopics = state.topics.filter(t => t.lastSummary)
    const cleanHotspots = Array.isArray(hotspots)
      ? hotspots.map(h => (typeof h === 'string' ? h.trim() : String(h?.title || '').trim())).filter(Boolean).slice(0, 10)
      : []
    if (readyTopics.length === 0 && cleanHotspots.length === 0) {
      throw Object.assign(new Error('暂无已运行并产出摘要的主题，请先启动至少一个主题追踪'), { code: 'NO_READY_TOPICS' })
    }
    const promptTpl = String(customPrompt || state.digestPrompt || DEFAULT_DIGEST_PROMPT).trim()
    const sections = []
    if (readyTopics.length > 0) {
      sections.push(readyTopics.map((t, idx) => [
        `## 关注主题 ${idx + 1}：${t.title}`,
        `- 领域：${t.domain || 'general'} · 最近运行：${t.lastRunAt || '未知'} · 状态：${t.changeStatus || t.lastStatus} · 新增 ${t.lastNewCount || 0} / 总来源 ${t.lastCardCount || 0}`,
        t.lastSummary,
      ].join('\n')).join('\n\n'))
    }
    if (cleanHotspots.length > 0) {
      sections.push(['## 今日雷达热点信号', ...cleanHotspots.map((h, i) => `${i + 1}. ${h}`)].join('\n'))
    }
    const corpus = sections.join('\n\n')

    const llmRes = await llmFn({
      system: buildSystemPrompt('research'),
      messages: [{ role: 'user', content: [{ type: 'text', text: `${promptTpl}\n\n以下是各主题本期最新追踪结果：\n\n${corpus}` }] }],
      signal: AbortSignal.timeout(45000),
      onDelta: () => {},
    })
    const content = llmRes.text || `# 每日情报汇总\n\n${corpus}`
    const id = `dg_${Date.now().toString(36)}`
    const createdAt = new Date().toISOString()
    const archivePath = writeMarkdownArchive('digests', `${id}.md`, `# 每日情报汇总 (${createdAt.slice(0, 10)})\n\n${content}\n`)
    const entry = {
      id,
      createdAt,
      topicCount: readyTopics.length,
      topicTitles: readyTopics.map(t => t.title),
      content,
      archivePath,
    }
    const nextState = mutateState((s) => {
      s.digests.unshift(entry)
      if (s.digests.length > MAX_HISTORY) s.digests.length = MAX_HISTORY
      return s
    })
    return { ok: true, item: entry, digests: nextState.digests }
  }

  async function upsertCompany({ name, focus = '', domain, dimensions }) {
    const cleanName = String(name || '').trim()
    if (!cleanName) throw Object.assign(new Error('missing_company_name'), { code: 'MISSING_COMPANY_NAME' })
    const slug = slugify(cleanName)
    const existing = loadState().companies.find(c => c.slug === slug)
    const resolvedDomain = normalizeTopicDomain(domain || existing?.domain || 'industry') || 'industry'
    const pack = getDomainPack(resolvedDomain)
    const entityKind = pack?.entityKind?.zh || '公司档案'
    const dims = Array.isArray(dimensions) && dimensions.length > 0
      ? dimensions.map(d => String(d || '').trim()).filter(Boolean)
      : (pack?.entityDimensions?.length ? pack.entityDimensions : DEFAULT_COMPANY_DIMENSIONS)
    const query = focus ? `${cleanName} ${focus}` : `${cleanName} ${dims.slice(0, 2).join(' ')} 最新动态`
    const env = await envFn().catch(() => ({}))
    const { cards = [] } = await searchFn(query, 'research', env, AbortSignal.timeout(45000))
    const evidence = buildEvidenceContext(cards, 10000)

    const prompt = [
      `请为${entityKind}「${cleanName}」整理/增量更新结构化全量信息档案。`,
      `覆盖维度：${dims.join('、')}`,
      existing?.summary ? `\n历史档案摘要（请增量合并，保留有效事实并标注新变化）：\n${existing.summary.slice(0, 2000)}` : '',
      `\n最新检索证据：\n${evidence}`,
      '\n要求：按维度分节，每条事实保留 [1]、[2] 来源编号与日期；证据未覆盖的维度明确标注「暂无公开实证」，严禁编造。',
    ].filter(Boolean).join('\n')

    const llmRes = await llmFn({
      system: buildSystemPrompt('research'),
      messages: [{ role: 'user', content: [{ type: 'text', text: prompt }] }],
      signal: AbortSignal.timeout(45000),
      onDelta: () => {},
    })
    const summary = llmRes.text || buildFallbackSummary(query, 'research', cards, llmRes)
    const updatedAt = new Date().toISOString()
    const mdDoc = [
      `# ${cleanName} · 全量信息档案`,
      '',
      `- 更新时间：${updatedAt}`,
      `- 覆盖维度：${dims.join('、')}`,
      `- 来源条数：${cards.length}`,
      '',
      summary,
      '',
      '## 来源账本',
      ...cards.slice(0, 15).map((c, i) => `- [${c.index ?? i + 1}] [${c.title || c.url}](${c.url}) (${c.source || 'web'})`),
    ].join('\n')
    const archivePath = writeMarkdownArchive('companies', `${slug}.md`, mdDoc)

    const record = {
      id: existing?.id || `co_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`,
      slug,
      name: cleanName,
      domain: resolvedDomain,
      entityKind,
      focus: String(focus || '').trim(),
      dimensions: dims,
      pinned: Boolean(existing?.pinned),
      archived: Boolean(existing?.archived),
      updatedAt,
      revision: (existing?.revision || 0) + 1,
      cardCount: cards.length,
      summary,
      cards: cards.slice(0, 15),
      archivePath,
    }
    const nextState = mutateState((s) => {
      const idx = s.companies.findIndex(c => c.slug === slug)
      if (idx >= 0) s.companies[idx] = record
      else s.companies.unshift(record)
      if (s.companies.length > MAX_COMPANIES) s.companies.length = MAX_COMPANIES
      return s
    })
    return { ok: true, item: record, companies: nextState.companies }
  }

  /** @param {{ pinned?: boolean, archived?: boolean }} [flags] */
  function setCompanyFlags(id, flags = {}) {
    const { pinned, archived } = flags
    const cleanId = String(id || '').trim()
    const state = mutateState((s) => {
      const idx = s.companies.findIndex(c => c.id === cleanId)
      if (idx < 0) throw Object.assign(new Error('entity_not_found'), { code: 'NOT_FOUND' })
      const cur = s.companies[idx]
      s.companies[idx] = {
        ...cur,
        ...(pinned !== undefined ? { pinned: Boolean(pinned) } : {}),
        ...(archived !== undefined ? { archived: Boolean(archived) } : {}),
      }
      return s
    })
    return { ok: true, item: state.companies.find(c => c.id === cleanId), companies: state.companies }
  }

  function deleteCompany(id) {
    const cleanId = String(id || '').trim()
    const state = mutateState((s) => {
      const target = s.companies.find(c => c.id === cleanId)
      if (target?.pinned) {
        throw Object.assign(new Error('已置顶保护的档案不可直接删除，请先取消置顶'), { code: 'ENTITY_PROTECTED' })
      }
      s.companies = s.companies.filter(c => c.id !== cleanId)
      return s
    })
    return { ok: true, companies: state.companies }
  }

  async function compareCompanies({ companyIds = [], dimensions = DEFAULT_COMPANY_DIMENSIONS, customPrompt = '' }) {
    const ids = Array.isArray(companyIds) ? [...new Set(companyIds.map(String).filter(Boolean))] : []
    if (ids.length < 2) {
      throw Object.assign(new Error('友商对比至少需要选择 2 家已建档公司'), { code: 'NEED_TWO_COMPANIES' })
    }
    const state = loadState()
    const selected = ids.map(id => state.companies.find(c => c.id === id)).filter(Boolean)
    if (selected.length < 2) {
      throw Object.assign(new Error('所选公司中有效档案不足 2 家'), { code: 'COMPANIES_NOT_FOUND' })
    }
    const dims = Array.isArray(dimensions) && dimensions.length > 0
      ? dimensions.map(d => String(d || '').trim()).filter(Boolean)
      : DEFAULT_COMPANY_DIMENSIONS

    const dossier = selected.map(c => [
      `### 公司：${c.name}（更新于 ${c.updatedAt}，来源 ${c.cardCount} 条）`,
      c.summary.slice(0, 3500),
    ].join('\n')).join('\n\n---\n\n')

    const prompt = [
      `请基于以下 ${selected.length} 家公司的已核验全量信息档案，生成结构化「友商横向对比分析报告」：`,
      `对比公司：${selected.map(c => c.name).join(' vs ')}`,
      `对比维度：${dims.join('、')}`,
      customPrompt ? `补充分析要求：${customPrompt}` : '',
      '',
      dossier,
      '',
      '要求：1）先给 Markdown 横向对比矩阵表；2）按维度提炼核心差异与护城河；3）标注资料不足的维度，严禁臆造；4）给出可执行结论。',
    ].filter(Boolean).join('\n')

    const llmRes = await llmFn({
      system: buildSystemPrompt('compare'),
      messages: [{ role: 'user', content: [{ type: 'text', text: prompt }] }],
      signal: AbortSignal.timeout(45000),
      onDelta: () => {},
    })
    const content = llmRes.text || `# 友商对比：${selected.map(c => c.name).join(' vs ')}\n\n${dossier}`
    const id = `cmp_${Date.now().toString(36)}`
    const createdAt = new Date().toISOString()
    const title = `${selected.map(c => c.name).join(' vs ')}`
    const archivePath = writeMarkdownArchive('comparisons', `${id}.md`, `# 友商对比分析：${title}\n\n${content}\n`)
    const report = {
      id,
      title,
      companyIds: selected.map(c => c.id),
      companyNames: selected.map(c => c.name),
      dimensions: dims,
      createdAt,
      content,
      archivePath,
    }
    const nextState = mutateState((s) => {
      s.comparisons.unshift(report)
      if (s.comparisons.length > MAX_COMPARISONS) s.comparisons.length = MAX_COMPARISONS
      return s
    })
    return { ok: true, item: report, comparisons: nextState.comparisons }
  }

  function setTopicEnabled(id, enabled) {
    const cleanId = String(id || '').trim()
    const state = mutateState((s) => {
      const idx = s.topics.findIndex(t => t.id === cleanId)
      if (idx >= 0) {
        const cur = s.topics[idx]
        const next = { ...cur, enabled: Boolean(enabled) }
        if (next.enabled && (!next.nextRunAt || Date.parse(next.nextRunAt) <= Date.now())) {
          next.nextRunAt = nextRunAfter(next.intervalMinutes)
        }
        s.topics[idx] = next
      }
      return s
    })
    return { ok: true, item: state.topics.find(t => t.id === cleanId), topics: state.topics }
  }

  function listDueTopics(now = Date.now()) {
    return loadState().topics.filter(t => t.enabled !== false && (!t.nextRunAt || Date.parse(t.nextRunAt) <= now))
  }

  // 旧 watches 迁移：以查询加模式去重，只迁入尚未成为主题者；原文件迁移后重命名留痕，不删。
  function migrateLegacyWatches(legacyItems = []) {
    const items = Array.isArray(legacyItems) ? legacyItems : []
    if (!items.length) return { migrated: 0, topics: loadState().topics }
    const state = mutateState((s) => {
      const known = new Set(s.topics.map(t => `${String(t.query || '').trim()}::${normalizeTopicMode(t.mode)}`))
      for (const w of items) {
        const query = String(w?.query || '').trim()
        if (!query) continue
        const mode = normalizeTopicMode(w?.mode)
        const key = `${query}::${mode}`
        if (known.has(key)) continue
        known.add(key)
        const mins = Math.max(60, Math.min(43200, Number(w?.intervalMinutes) || 1440))
        s.topics.unshift({
          id: `tp_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
          title: query.slice(0, 60),
          query,
          requirements: '',
          mode,
          domain: normalizeTopicDomain(w?.domain),
          dimensions: normalizeDimensions(w?.dimensions),
          template: '',
          intervalMinutes: mins,
          enabled: w?.enabled !== false,
          createdAt: w?.createdAt || new Date().toISOString(),
          nextRunAt: w?.nextRunAt || nextRunAfter(mins),
          lastRunAt: w?.lastRunAt || null,
          lastStatus: w?.lastStatus || 'pending',
          lastNewCount: 0,
          lastCardCount: Number(w?.lastCardCount || 0),
          lastSummary: String(w?.lastSummary || ''),
          lastCards: Array.isArray(w?.lastCards) ? w.lastCards : [],
          seenUrls: Array.isArray(w?.seenUrls) ? w.seenUrls : (Array.isArray(w?.lastCards) ? w.lastCards.map(c => normalizeUrl(c?.url)).filter(Boolean) : []),
          history: [],
        })
      }
      if (s.topics.length > MAX_TOPICS) s.topics.length = MAX_TOPICS
      return s
    })
    return { migrated: items.length, topics: state.topics }
  }

  return {
    getOverview,
    addTopic,
    deleteTopic,
    setTopicEnabled,
    listDueTopics,
    migrateLegacyWatches,
    runTopic,
    retryFailedTopics,
    saveDigestPrompt,
    generateDigest,
    upsertCompany,
    setCompanyFlags,
    deleteCompany,
    compareCompanies,
    stateFile,
    baseDir,
  }
}
