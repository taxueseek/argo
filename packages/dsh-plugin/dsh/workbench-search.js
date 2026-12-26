import { realpathSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path'
import { DEFAULTS, stripBoundary } from './runner.js'
import { runArgoCli } from './workbench-io.js'
import { boundedMap } from './wide-research-scheduler.js'
import { normalizeLlmMessages, validateMessage } from './message-contract.js'
export const CITATION_RULE = [
  '严格基于提供的检索证据回答，所有事实判断、数据与观点必须在句末使用方括号编号引用，例如 [1] 或 [2][3]。',
  '严禁编造未出现在证据中的数字、链接或来源；如果证据不足或存在冲突，直接指出并并列呈现不同来源。',
  '使用清晰的中文 Markdown 结构（小标题、要点列表或对比表格），先给核心结论，再展开细节。',
].join('\n')
export const MODE_SPECS = {
  general: { label: '全网搜索', searchArgs: { max_results: 12, verify: 2, depth: 'balanced' }, prompt: '当前模式为「全网搜索」：先用 2 到 3 句话给出直接结论，再用清晰小标题展开关键依据与延伸信息。' },
  hotspot: { label: '热点分析', searchArgs: { max_results: 14, intent: 'news', sort: 'newest', since: '14d', depth: 'balanced', verify: 2 }, socialSupplement: true, prompt: '当前模式为「热点分析」：按「一、核心结论与现状」「二、事件脉络」「三、核心争议与各方立场」「四、影响与后续关注点」组织输出。' },
  verify: { label: '真假核验', searchArgs: { max_results: 12, verify: 5, depth: 'deep', mode: 'deep' }, prompt: '当前模式为「真假核验」：按「一、核验结论（明确给出可信度判断：可信 / 存疑 / 失实 / 证据不足）」「二、关键证据链（优先引用已核验正文）」「三、冲突点与核验边界」组织输出。' },
  research: { label: '深度研究', searchArgs: { max_results: 16, verify: 5, depth: 'deep', mode: 'deep' }, prompt: '当前模式为「深度研究」：按「一、执行摘要」「二、多维拆解与关键发现」「三、数据与案例支撑」「四、风险、局限与待验证项」组织详尽研究报告。' },
  compare: { label: '选型对比', searchArgs: { max_results: 14, verify: 3, depth: 'balanced' }, prompt: '当前模式为「选型对比」：按「一、选型结论与推荐」「二、核心维度对比表（Markdown 表格）」「三、各自优缺点与适用人群」「四、替代方案与踩坑提示」组织输出。' },
  academic: { label: '学术文献', searchArgs: { max_results: 14, intent: 'academic', depth: 'deep', mode: 'deep', verify: 3 }, prompt: '当前模式为「学术文献」：按「一、核心研究结论与共识」「二、代表性论文与方法拆解」「三、实验证据与关键数据」「四、局限性与延伸方向」组织输出。' },
  plugin: { label: '插件评测', searchArgs: { max_results: 14, verify: 3, depth: 'balanced' }, socialSupplement: true, prompt: '当前模式为「插件评测」：按「一、是否值得安装（结论）」「二、核心能力与亮点」「三、社区真实反馈与局限」「四、替代方案与安装配置注意」组织输出。' },
  local: { label: '本机检索', searchArgs: { max_results: 16 }, prompt: '当前模式为「本机检索」：基于本机文件与代码命中证据回答，标明文件路径、行号与上下文关联，禁止编造未命中的本地文件。' },
}
export const MODES = new Set(Object.keys(MODE_SPECS))
export const MODE_LABELS = Object.fromEntries(Object.entries(MODE_SPECS).map(([k, v]) => [k, v.label]))
function extractDomain(url) {
  try {
    return new URL(url).hostname.replace(/^www\./i, '')
  } catch { return '' }
}
export function normalizeCandidates(payload) {
  const rawList = Array.isArray(payload?.results) ? payload.results : []; const seen = new Set(); const cards = []
  for (const item of rawList) {
    if (!item || typeof item.url !== 'string' || !item.url.startsWith('http')) continue; const key = item.url.trim(); if (seen.has(key)) continue; seen.add(key)
    const index = cards.length + 1; const title = stripBoundary(item.title) || key; const snippet = stripBoundary(item.snippet || item.content || '') || ''
    const verifiedText = stripBoundary(item.verified_excerpt || item.fetched_excerpt || (item.has_fetched_evidence ? item.summary : '') || '') || ''; const source = item.engine || item.source || item.provider || 'web'
    cards.push({
      id: `c${index}`,
      index,
      title,
      url: key,
      domain: extractDomain(key),
      source,
      snippet,
      verifiedText,
      verified: Boolean(item.verified || verifiedText || item.has_fetched_evidence),
      credibility: typeof item.credibility_fast === 'number'
        ? item.credibility_fast
        : (typeof item.credibility === 'number' ? item.credibility : null),
      publishedAt: item.published_at || item.publishedAt || item.date || '',
      syndicatedCount: typeof item.syndicated_count === 'number' && item.syndicated_count > 1 ? item.syndicated_count : null,
      alsoSeenOn: Array.isArray(item.also_seen_on) ? item.also_seen_on.slice(0, 4) : [],
    })
    if (cards.length >= 16) break
  }
  return cards
}
export function annotateEvidenceTier(cards) {
  if (!Array.isArray(cards)) return []
  const domains = new Set(cards.map(c => c?.domain).filter(Boolean))
  return cards.map((c) => {
    if (!c || typeof c !== 'object') return c
    let evidenceTier = 'unverified'
    if (c.verified || (typeof c.credibility === 'number' && c.credibility >= 0.75)) {
      evidenceTier = 'verified'
    } else if (domains.size >= 2 && (typeof c.credibility === 'number' ? c.credibility >= 0.45 : Boolean(c.snippet))) {
      evidenceTier = 'inferred'
    }
    return { ...c, evidenceTier }
  })
}
export function buildSystemPrompt(mode, domainPack = null) {
  const spec = MODE_SPECS[mode] || MODE_SPECS.general
  const domainHint = domainPack && domainPack.id !== 'general' && domainPack.promptHint
    ? `\n当前垂直领域包「${domainPack.labelZh || domainPack.id}」口径：${domainPack.promptHint}`
    : ''
  return `${CITATION_RULE}\n${spec.prompt}${domainHint}`
}
export function normalizeLocalCards(payload) {
  const rawList = Array.isArray(payload?.matches)
    ? payload.matches
    : (Array.isArray(payload?.results) ? payload.results : [])
  const seen = new Set(); const cards = []
  for (const item of rawList) {
    const filePath = String(item?.path || item?.file || item?.url || '').trim(); if (!filePath) continue
    const line = item?.line ? `:${item.line}` : ''
    const dedupKey = `${filePath}${line}`
    if (seen.has(dedupKey)) continue; seen.add(dedupKey); const index = cards.length + 1
    const snippet = stripBoundary(item?.snippet || item?.text || item?.preview || (Array.isArray(item?.lines) ? item.lines.join('\n') : '')) || ''
    cards.push({
      id: `c${index}`,
      index,
      title: `${filePath.split('/').slice(-2).join('/')}${line}`,
      url: filePath.startsWith('file://') ? filePath : `file://${filePath}`,
      domain: 'local-seek',
      source: 'local-seek',
      snippet,
      verifiedText: '',
      verified: true,
      credibility: 1,
      publishedAt: item?.mtime || '',
    })
    if (cards.length >= 16) break
  }
  return cards
}
export function buildEvidenceContext(cards, maxChars = 14000) {
  const lines = []; let used = 0
  for (const c of cards) {
    if (!c || typeof c !== 'object') continue; const body = c.verifiedText || c.snippet || '(无摘要)'
    const block = [
      `[${c.index}] 标题：${c.title}`,
      `来源：${c.source} (${c.domain})${c.publishedAt ? ` · 时间：${c.publishedAt}` : ''}${c.verified ? ' · [已核验正文]' : ''}${c.syndicatedCount > 1 ? ` · [已折叠 ${c.syndicatedCount - 1} 条同源转载]` : ''}`,
      `链接：${c.url}`,
      `内容：${body.slice(0, 900)}`,
    ].join('\n')
    if (used + block.length > maxChars) break; lines.push(block); used += block.length
  }
  return lines.join('\n\n')
}
export function buildFallbackSummary(query, mode, cards, failure = null) {
  const label = MODE_LABELS[mode] || '全网综合'
  if (cards.length === 0) {
    return `### 未检索到相关结果\n\n针对「${query}」在 **${label}** 模式下未命中有效网页结果，建议精简关键词或点击右上角「强制刷新」重试。`
  }
  const rows = cards.slice(0, 8).map((c) => {
    const text = (c.verifiedText || c.snippet || '').slice(0, 180).replace(/\n+/g, ' ')
    return `- **${c.title}** [${c.index}]（${c.domain || c.source}）\n  ${text || '点击右侧卡片查看原文'}`
  })
  const hasRealFailure = failure && failure.reason && failure.reason !== 'no_model'; const header = hasRealFailure
    ? `### ${label} · 聚合检索结果（模型调用未完成，已切回直出视图）\n\n默认模型（\`${failure.model || 'unknown'}\`）暂不可用：${failure.message || failure.reason}。已为你整理最相关的 ${cards.length} 条多源证据，可直接在右侧核对原文：`
    : `### ${label} · 聚合检索结果（零模型直出模式）\n\n当前宿主未配置可用默认模型，已为你整理最相关的 ${cards.length} 条多源证据，可直接在右侧核对原文：`
  return `${header}\n\n${rows.join('\n\n')}`
}
const HOT_LIST_QUERY_RE = /(热搜|热榜|热搜榜|实时热搜|今日热搜|今天热搜|微博热搜|百度热搜|B站热搜|bilibili热搜|头条热榜|抖音热榜|知乎热榜|知乎热搜|热门话题|trending now|hot search|top trends)/i
export function isHotListQuery(query) { return HOT_LIST_QUERY_RE.test(String(query || '')) }
function normalizeCardTitleKey(title) {
  const s = String(title || '').replace(/\s*[-_|｜—·]\s*[^-_｜|—·]{2,20}$/, '').replace(/^(快讯|重磅|独家|突发|热议)\s*[|｜:：!！]\s*/, '')
  const clean = s.toLowerCase().replace(/[\s\p{P}\p{S}]+/gu, '')
  return clean.length >= 12 ? clean : ''
}
export function mergeDedupCards(lists, maxCards = 16) {
  const nonEmpty = (lists || []).filter(l => Array.isArray(l) && l.length > 0); if (nonEmpty.length === 0) return []; const reservedTail = nonEmpty.length === 2 ? Math.min(4, nonEmpty[1].length) : 0
  const primaryCap = reservedTail > 0 ? Math.max(1, maxCards - reservedTail) : maxCards; const seen = new Set(); const seenTitles = new Map(); const merged = []
  const pushFrom = (list, limit) => {
    for (const card of list) {
      if (!card?.url || seen.has(card.url)) continue; seen.add(card.url)
      const tk = normalizeCardTitleKey(card.title)
      if (tk && seenTitles.has(tk)) {
        const rep = seenTitles.get(tk)
        rep.syndicatedCount = (rep.syndicatedCount || 1) + 1
        if (card.domain && card.domain !== rep.domain && !rep.alsoSeenOn.includes(card.domain) && rep.alsoSeenOn.length < 4) rep.alsoSeenOn.push(card.domain)
        continue
      }
      const outCard = { ...card, alsoSeenOn: Array.isArray(card.alsoSeenOn) ? [...card.alsoSeenOn] : [], id: `c${merged.length + 1}`, index: merged.length + 1 }
      if (tk) seenTitles.set(tk, outCard)
      merged.push(outCard)
      if (merged.length >= limit) return
    }
  }
  if (reservedTail > 0) { pushFrom(nonEmpty[0], primaryCap); pushFrom(nonEmpty[1], maxCards); if (merged.length < maxCards) pushFrom(nonEmpty[0], maxCards); return merged }
  for (const list of nonEmpty) { pushFrom(list, maxCards); if (merged.length >= maxCards) return merged }
  return merged
}
export function resolveLocalSearchPath(config) { return config?.localSearchPath || process.env.ARGO_LOCAL_SEARCH_PATH || join(homedir(), 'Documents') }
export function summarizeTrackRuns(trackRuns) {
  const total = trackRuns.length; const failed = trackRuns.filter(r => r.payload === null || r.payload === undefined
    || (Array.isArray(r.payload.errors) && r.payload.errors.length > 0)).length
  return { total, completed: total - failed, failed }
}
export async function callLocalSeek(config, env, query, maxResults = 16, signal) {
  const searchPath = resolveLocalSearchPath(config)
  try {
    const payload = await runArgoCli(
      ['seek', '--path', searchPath, '--json', '--max', String(Math.min(20, Math.max(1, maxResults))), '--', query],
      { env, timeoutMs: 15000, signal },
    )
    return { payload, cards: normalizeLocalCards(payload) }
  } catch (err) {
    return { payload: { errors: [String(err?.message ?? err)] }, cards: [] }
  }
}
export async function callArgoSearch(config, env, query, mode, refresh, signal, tracks = null, searchOverrides = undefined) {
  if (mode === 'local') { return callLocalSeek(config, env, query, MODE_SPECS.local.searchArgs.max_results, signal) }
  const domainOverride = {}
  if (searchOverrides && typeof searchOverrides.domain === 'string' && searchOverrides.domain.trim()) {
    domainOverride.domain = searchOverrides.domain.trim()
  }
  if (searchOverrides && typeof searchOverrides.intent === 'string' && searchOverrides.intent.trim()) {
    domainOverride.intent = searchOverrides.intent.trim()
  }
  const timeoutMs = mode === 'research'
    ? Math.max(config.searchTimeoutMs ?? 60000, 90000)
    : (config.searchTimeoutMs ?? DEFAULTS.searchTimeoutMs)
  if (mode === 'research' && Array.isArray(tracks) && tracks.length > 1) {
    const trackRuns = await boundedMap(tracks, 3, async (track) => {
      const cliArgs = buildSearchCliArgs(track.question || query, 'research', refresh, { max_results: 10, verify: 3, ...domainOverride })
      try {
        const payload = await runArgoCli(cliArgs, { env, timeoutMs, signal })
        return { payload, cards: normalizeCandidates(payload) }
      } catch (err) {
        return { payload: null, error: String(err?.message ?? err), cards: [] }
      }
    })
    return {
      payload: trackRuns[0]?.payload || {},
      cards: mergeDedupCards(trackRuns.map(r => r.cards), 16),
      trackStats: summarizeTrackRuns(trackRuns),
    }
  }
  const primaryTask = runArgoCli(buildSearchCliArgs(query, mode, refresh, domainOverride), { env, timeoutMs, signal })
    .then(payload => ({ payload, cards: normalizeCandidates(payload) }))
  const needSocial = Boolean(MODE_SPECS[mode]?.socialSupplement) && !(mode === 'hotspot' && isHotListQuery(query)); const socialTask = needSocial
    ? runArgoCli(buildSearchCliArgs(query, 'general', refresh, { ...domainOverride, intent: 'social', max_results: 6, verify: 0 }), { env, timeoutMs: Math.min(timeoutMs, 15000), signal })
        .then(payload => normalizeCandidates(payload))
        .catch(() => [])
    : Promise.resolve([])
  const [primary, socialCards] = await Promise.all([primaryTask, socialTask]); let combined = mergeDedupCards([primary.cards, socialCards], 16)
  if (mode === 'plugin' && combined.length < 6) {
    const fallbackPayload = await runArgoCli(
      buildSearchCliArgs(`${query} 评测 替代`, 'general', refresh, { verify: 2 }),
      { env, timeoutMs, signal },
    ).catch(() => ({}))
    combined = mergeDedupCards([combined, normalizeCandidates(fallbackPayload)], 16)
  }
  return { payload: primary.payload, cards: combined, trackStats: summarizeTrackRuns([{ payload: primary.payload }]) }
}
export async function runClarifyIfShort(query, mode, env, signal) {
  if (mode === 'local' || query.length > 18) return null
  try {
    const data = await runArgoCli(['clarify', '--json', '--', query], { env, timeoutMs: 3000, signal })
    if (!data || (!data.ambiguities?.length && !data.routing?.explanation)) return null
    return {
      ambiguities: data.ambiguities || [],
      explanation: data.routing?.explanation || '',
      recommendedStrategy: data.recommended_strategy || '',
    }
  } catch { return null }
}
export function mergeEvidenceScores(cards, scored) {
  const byUrl = new Map()
  for (const item of Array.isArray(scored) ? scored : []) {
    const key = typeof item?.url === 'string' ? item.url.trim() : ''
    if (key && !byUrl.has(key)) byUrl.set(key, item)
  }
  return cards.map((c) => {
    const ev = byUrl.get(String(c?.url || '').trim())?.credibility
    if (!ev) return c
    return {
      ...c,
      credibility: typeof ev.final === 'number' ? ev.final : c.credibility,
      authorityTier: ev.authority?.tier || null,
      authorityReason: ev.authority?.reason || '',
    }
  })
}
export async function runEvidenceScoring(query, cards, env, signal) {
  if (!cards.length) return { cards, evidenceSummary: null }
  try {
    const payload = await runArgoCli(
      ['evidence', '--stdin', '--json', '--', query],
      {
        env,
        stdin: {
          results: cards.map(c => ({
            title: c.title,
            url: c.url,
            source: c.source,
            snippet: c.verifiedText || c.snippet,
            published_at: c.publishedAt,
          })),
        },
        timeoutMs: 5000,
        signal,
      },
    )
    const scored = Array.isArray(payload?.results) ? payload.results : []
    const enriched = mergeEvidenceScores(cards, scored)
    return {
      cards: enriched,
      evidenceSummary: {
        crossValidation: payload?.cross_validation || null,
        summary: payload?.summary || null,
      },
    }
  } catch {
    return { cards, evidenceSummary: null }
  }
}
export async function streamLlmAnswer(ctx, { system, messages, signal, onDelta }) {
  const llm = ctx.get?.('llm'); const modelService = ctx.get?.('agentDefaultModel')
  if (!llm || !modelService) return { ok: false, reason: 'no_model' }
  let selection
  try {
    selection = modelService.currentSelection?.()
  } catch { selection = null }
  if (!selection?.provider || !selection?.model) {
    return { ok: false, reason: 'no_model' }
  }
  let text = ''; let usage = null; let finish = null
  try {
    const normalizedMessages = normalizeLlmMessages(messages, selection); normalizedMessages.forEach(validateMessage)
    const stream = llm.stream({
      provider: selection.provider,
      model: selection.model,
      ...(selection.reasoningEffort ? { reasoningEffort: selection.reasoningEffort } : {}),
      signal,
      system,
      messages: normalizedMessages,
    })
    for await (const chunk of stream) {
      if (signal?.aborted) break
      if (chunk?.type === 'text-delta' && typeof chunk.text === 'string') {
        text += chunk.text; onDelta(chunk.text)
      } else if (chunk?.type === 'usage') {
        usage = chunk.usage
      } else if (chunk?.type === 'finish') {
        finish = chunk.reason
      } else if (chunk?.type === 'error') {
        const msg = chunk.error?.message || chunk.message || 'model stream error'
        return { ok: false, reason: 'error', message: String(msg), text, model: `${selection.provider}/${selection.model}` }
      }
    }
    if (finish && finish.kind !== 'stop') {
      const msg = finish.failure?.message || finish.failure?.code || `finish=${finish.kind}`
      console.warn(`[argo-workbench] llm finish=${finish.kind} model=${selection.provider}/${selection.model} msg=${msg}`)
      return { ok: false, reason: finish.kind, message: String(msg), text, usage, finish, model: `${selection.provider}/${selection.model}` }
    }
    return { ok: true, text, usage, finish, model: `${selection.provider}/${selection.model}` }
  } catch (err) {
    return {
      ok: false,
      reason: err?.name === 'AbortError' ? 'aborted' : 'error',
      message: String(err?.message ?? err),
      text,
      model: `${selection.provider}/${selection.model}`,
    }
  }
}
export function extractCitations(text, cards) {
  const used = new Set(); const re = /\[(\d+)\]/g; let m
  while ((m = re.exec(text)) !== null) { const n = Number(m[1]); if (n >= 1 && n <= cards.length) used.add(n) }
  return {
    citedIndices: [...used].sort((a, b) => a - b),
    totalCards: cards.length,
  }
}
export function buildSearchCliArgs(query, mode, refresh = false, overrides = {}) {
  const spec = MODE_SPECS[mode] || MODE_SPECS.general
  const baseArgs = { ...spec.searchArgs }
  if (mode === 'hotspot' && isHotListQuery(query)) {
    delete baseArgs.intent
    delete baseArgs.since
  }
  const merged = { ...baseArgs, ...overrides }
  const args = ['search', '--json']; if (merged.envelope) args.push('--envelope'); if (merged.max_results) args.push('-n', String(merged.max_results)); if (merged.depth) args.push('--depth', String(merged.depth))
  if (merged.mode) args.push('--mode', String(merged.mode)); if (merged.intent) args.push('--intent', String(merged.intent)); if (merged.domain) args.push('--domain', String(merged.domain))
  if (merged.since) args.push('--since', String(merged.since)); if (merged.sort) args.push('--sort', String(merged.sort)); if (merged.verify) args.push('--verify', String(merged.verify))
  if (refresh) args.push('--no-cache'); args.push('--', query); return args
}
function _safeRealpath(p) {
  const abs = resolve(p)
  try {
    return realpathSync(abs)
  } catch {
    const parent = dirname(abs)
    if (parent && parent !== abs) {
      try {
        return join(realpathSync(parent), relative(parent, abs))
      } catch { /* ignore */ }
    }
    return abs
  }
}
export function isPathWithinRoot(targetPath, allowedRoot) {
  if (!targetPath || !allowedRoot) return false; const rootReal = _safeRealpath(allowedRoot); const resolvedTarget = isAbsolute(targetPath) ? targetPath : join(rootReal, targetPath)
  const targetReal = _safeRealpath(resolvedTarget); const rel = relative(rootReal, targetReal); return rel === '' || (!rel.startsWith('..' + sep) && rel !== '..' && !isAbsolute(rel))
}
export async function inspectLocalFile(
  env,
  { filePath = '', allowedRoot = '', symbol = '', lines = '', signal = null, runner = runArgoCli } = {},
) {
  const target = String(filePath || '').replace(/^file:\/\//, '').trim()
  if (!target || target.includes('\0')) return { ok: false, error: 'invalid_path' }
  const root = String(allowedRoot || '').trim() || resolveLocalSearchPath({})
  if (!isPathWithinRoot(target, root)) {
    return { ok: false, error: 'path_outside_root' }
  }
  const resolvedTarget = isAbsolute(target) ? resolve(target) : resolve(root, target); const cliArgs = ['seek', '--json']
  if (symbol && String(symbol).trim()) {
    cliArgs.push('--symbol-body', String(symbol).trim())
  } else if (lines && String(lines).trim()) {
    cliArgs.push('--lines', String(lines).trim())
  } else { cliArgs.push('--outline') }
  cliArgs.push('--', resolvedTarget)
  return runner(cliArgs, { env, timeoutMs: 8000, signal })
}
export async function saveNoteStudy(env, { payload = null, title = '', signal = null, runner = runArgoCli } = {}) {
  if (!payload || typeof payload !== 'object') return { ok: false, error: 'missing_payload' }
  const cliArgs = ['note', 'study', '--from-json']; if (title && String(title).trim()) cliArgs.push('--title', String(title).trim())
  return runner(cliArgs, { env, stdin: payload, timeoutMs: 10000, signal })
}
