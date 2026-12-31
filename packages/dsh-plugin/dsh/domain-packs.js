import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { resolveStateDir } from './diagnostics.js'

const PACK_ID_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/

export const BUILTIN_DOMAIN_PACKS = Object.freeze([
  Object.freeze({
    id: 'general',
    layer: 'builtin',
    labelZh: '通用',
    labelEn: 'General',
    descZh: '日常查资料、核对真假、了解多方观点',
    descEn: 'Multi-source search, fact verification and cross-lingual checks',
    searchArgs: { max_results: 12, depth: 'balanced', verify: 2 },
    promptHint: '先用 2 到 3 句话给出直接结论，再用清晰小标题展开关键依据、不同观点与延伸线索。',
    hotspotEngines: {
      zh: ['toutiao_hot', 'weibo_hot', 'zhihu_hot_app', 'douyin_hot', 'bilibili_hot'],
      en: ['hackernews', 'x_trending'],
    },
    hotspotKeywords: { zh: [], en: [] },
    intelDimensions: ['最新关键动态', '核心争议与立场', '后续关注节点'],
    entityKind: { zh: '专题实体', en: 'Entity' },
    entityDimensions: ['核心定位与背景', '近期关键进展', '外部评价与争议', '风险与待验证项'],
    samples: {
      zh: ['今日科技与 AI 行业重要进展', '核验近期热门公开数据的原始官方出处'],
      en: ['Major AI and engineering updates today', 'Verify primary sources behind recent tech claims'],
    },
    trackTemplates: [
      { id: 'track-primary-facts', title: '一手事实、官方出处与核心定义', querySuffix: '', rationale: 'Gather primary sources and official statements.', depends_on: [] },
      { id: 'track-data-cases', title: '关键数据、案例与最新动态', querySuffix: '数据 报告 案例 最新', rationale: 'Collect quantitative evidence, concrete examples, and recent updates.', depends_on: [] },
      { id: 'track-counter-risks', title: '质疑反例、局限与争议观点', querySuffix: '争议 风险 局限 问题 反例', rationale: 'Surface counter-evidence and disagreements.', depends_on: [] },
      { id: 'track-global-angle', title: '英文/国际一手视角对照', querySuffix: 'analysis report official', rationale: 'Cross-check against international primary sources.', depends_on: [] },
    ],
  }),
  Object.freeze({
    id: 'academic',
    layer: 'builtin',
    labelZh: '科研学术',
    labelEn: 'Academic',
    descZh: '找论文、理清研究方法、实验数据与争议',
    descEn: 'Literature surveys, benchmarks, ablations and open problems',
    searchArgs: { max_results: 14, intent: 'academic', depth: 'deep', mode: 'deep', verify: 3 },
    promptHint: '按「一、核心研究共识与结论」「二、代表论文与方法拆解」「三、数据集与实验基准」「四、复现局限与开放问题」组织，优先引用论文原文与会议出处。',
    hotspotEngines: { zh: ['zhihu_hot_app', 'bilibili_hot'], en: ['hackernews', 'arxiv'] },
    hotspotKeywords: {
      zh: ['论文', 'arxiv', '大模型', '综述', '基准', '开源模型', '顶会', '科研', 'Nature', 'Science', '算法'],
      en: ['arxiv', 'paper', 'benchmark', 'llm', 'research', 'dataset', 'icml', 'neurips', 'iclr', 'nature', 'science'],
    },
    intelDimensions: ['新发顶会/arXiv 论文', '基准与 SOTA 刷新', '复现争议与局限', '开源代码与数据集'],
    entityKind: { zh: '论文/方法', en: 'Paper / Method' },
    entityDimensions: ['问题定义与核心创新', '方法架构与关键公式', '数据集与实验对比', '复现成本与局限批评'],
    samples: {
      zh: ['推理时计算扩展方法最新研究综述与实验对比', '多智能体协作与检索增强生成前沿论文梳理'],
      en: ['Test-time compute scaling survey and benchmark comparison', 'Recent advances in multi-agent retrieval-augmented generation'],
    },
    trackTemplates: [
      { id: 'track-survey', title: '综述文献与奠基工作', querySuffix: 'survey review paper arxiv seminal', rationale: 'Anchor definitions, taxonomy, and foundational work.', intent: 'academic', engines_boost: ['arxiv', 'openalex', 'semantic_scholar', 'crossref'], depends_on: [] },
      { id: 'track-methods', title: '核心方法、数据集与实验基准', querySuffix: 'method benchmark dataset evaluation ablation', rationale: 'Extract methodological advances and metrics.', intent: 'academic', engines_boost: ['arxiv', 'openalex', 'semantic_scholar', 'crossref'], depends_on: [] },
      { id: 'track-critique', title: '复现争议、消融失效与局限批评', querySuffix: 'limitations critique reproducibility failure analysis', rationale: 'Surface disconfirming studies and caveats.', intent: 'academic', engines_boost: ['arxiv', 'openalex', 'semantic_scholar', 'crossref'], depends_on: [] },
      { id: 'track-frontier', title: '最新进展与开放问题', querySuffix: `state of the art ${new Date().getFullYear() - 1} ${new Date().getFullYear()} open problems future work`, rationale: 'Map recent breakthroughs and open questions.', intent: 'academic', engines_boost: ['arxiv', 'openalex', 'semantic_scholar', 'crossref'], depends_on: ['track-survey', 'track-methods', 'track-critique'] },
    ],
  }),
  Object.freeze({
    id: 'industry',
    layer: 'builtin',
    labelZh: '行业与公司',
    labelEn: 'Industry',
    descZh: '看市场规模、产业链、竞争格局与风险',
    descEn: 'Market sizing, value chain, competition and falsification gates',
    searchArgs: { max_results: 16, depth: 'deep', mode: 'deep', verify: 4 },
    promptHint: '按「一、核心判断与证伪条件」「二、市场规模与测算口径」「三、产业链与竞争格局」「四、风险与待验证项」组织，所有数字必须标明统计口径与时间窗。',
    hotspotEngines: { zh: ['toutiao_hot', 'zhihu_hot_app', 'weibo_hot'], en: ['hackernews', 'x_trending'] },
    hotspotKeywords: {
      zh: ['财报', '营收', '融资', '上市', 'IPO', '市值', '并购', '行业', '供应链', '政策', '关税', '降价', '市场份额'],
      en: ['earnings', 'revenue', 'ipo', 'acquisition', 'market', 'tariff', 'guidance', 'valuation', 'supply chain'],
    },
    intelDimensions: ['财报与业绩口径', '竞争格局与定价变化', '监管政策与供应链', '证伪信号与风险'],
    entityKind: { zh: '公司档案', en: 'Company' },
    entityDimensions: ['产品与技术演进', '商业化与定价策略', '关键客户与生态合作', '融资财报与风险'],
    samples: {
      zh: ['中国低空经济产业链与商业化进度深度行研', 'AI 算力液冷赛道市场规模、毛利率与竞争格局'],
      en: ['Data center liquid cooling value chain, margins and competitive landscape'],
    },
    trackTemplates: [
      { id: 'track-market-sizing', title: '市场规模、增速与测算口径', querySuffix: '市场规模 增速 渗透率 官方统计 统计局 行业协会 公告 年报 site:gov.cn OR site:stats.gov.cn', rationale: 'Establish verified market size, growth rate, measurement scope, and scenario assumptions from official statistics and filings.', engines_boost: ['nbs_stats', 'cninfo', 'anysearch', 'byted'], depends_on: [] },
      { id: 'track-value-chain', title: '产业链上下游、成本利润与瓶颈卡点', querySuffix: '产业链 上下游 成本结构 毛利率 产能瓶颈 代表企业 招股书 公告 官方披露 site:cninfo.com.cn OR site:gov.cn', rationale: 'Map upstream/midstream/downstream players, margin pools, bottlenecks, and substitution from official filings.', engines_boost: ['cninfo', 'anysearch', 'byted'], depends_on: [] },
      { id: 'track-competition-model', title: '竞争格局、代表玩家与商业模式', querySuffix: '竞争格局 市场份额 CR3 CR5 商业模式 盈利模式 护城河 定价权 公告 年报 官方披露 site:cninfo.com.cn OR site:gov.cn', rationale: 'Evaluate market concentration, leader share shifts, unit economics, and pricing power from official disclosures.', engines_boost: ['cninfo', 'anysearch', 'byted'], depends_on: [] },
      { id: 'track-drivers-trends', title: '政策环境、行业痛点、趋势阶段与证伪条件', querySuffix: '政策监管 驱动因素 行业痛点 技术路线 风险 证伪 政策文件 部委 官方公告 site:gov.cn OR site:flk.npc.gov.cn', rationale: 'Synthesize PEST constraints, demand/tech drivers, structural pain points, and falsification signals from official policy documents.', engines_boost: ['flk_law', 'anysearch', 'byted'], depends_on: ['track-market-sizing', 'track-value-chain', 'track-competition-model'] },
    ],
  }),
  Object.freeze({
    id: 'tech',
    layer: 'builtin',
    labelZh: '科技与开发',
    labelEn: 'Tech',
    descZh: '查技术原理、性能对比、选型与避坑',
    descEn: 'Architecture, benchmarks, production pitfalls and trade-offs',
    searchArgs: { max_results: 14, depth: 'balanced', verify: 3, socialSupplement: true },
    promptHint: '按「一、选型结论与适用边界」「二、架构原理与官方文档」「三、基准指标与生产踩坑」「四、替代方案与迁移成本」组织，优先官方文档与实测基准。',
    hotspotEngines: { zh: ['zhihu_hot_app', 'bilibili_hot'], en: ['hackernews', 'x_trending'] },
    hotspotKeywords: {
      zh: ['开源', 'GitHub', '发布', '架构', '数据库', '框架', 'Rust', 'Python', 'AI', 'Agent', 'MCP', '芯片', '漏洞'],
      en: ['release', 'github', 'open source', 'rust', 'python', 'database', 'kernel', 'benchmark', 'security', 'agent', 'mcp'],
    },
    intelDimensions: ['版本发布与破坏性变更', '基准测试与性能回归', '社区口碑与生产故障', '生态替代路线'],
    entityKind: { zh: '技术/产品', en: 'Tech / Product' },
    entityDimensions: ['核心架构与能力边界', '性能基准与资源开销', '社区生态与维护活跃度', '已知缺陷与替代方案'],
    samples: {
      zh: ['主流本地全文检索与向量数据库选型对比', '开源 Agent 沙箱隔离方案架构与安全边界评测'],
      en: ['Local full-text vs vector database benchmarks and architecture trade-offs'],
    },
    trackTemplates: [
      { id: 'track-architecture', title: '核心架构、实现原理与官方文档', querySuffix: 'architecture design implementation official documentation', rationale: 'Verify canonical design and official documentation.', engines_boost: ['octen', 'github', 'anysearch'], depends_on: [] },
      { id: 'track-benchmarks', title: '性能基准、量化指标与横向对比', querySuffix: 'benchmark latency throughput performance comparison', rationale: 'Collect reproducible quantitative benchmarks.', engines_boost: ['octen', 'anysearch', 'github'], depends_on: [] },
      { id: 'track-production', title: '生产实践、缺陷反例与边界限制', querySuffix: 'production issues limitations pitfalls postmortem', rationale: 'Surface failure modes and operational limits.', engines_boost: ['hackernews', 'github', 'octen'], depends_on: [] },
      { id: 'track-alternatives', title: '生态演进、替代路线与选型建议', querySuffix: `alternatives vs migration roadmap ${new Date().getFullYear()}`, rationale: 'Compare competing approaches and decision boundaries.', engines_boost: ['octen', 'anysearch', 'hackernews'], depends_on: ['track-architecture', 'track-benchmarks', 'track-production'] },
    ],
  }),
  Object.freeze({
    id: 'sports',
    layer: 'builtin',
    labelZh: '体育赛事',
    labelEn: 'Sports',
    descZh: '看赛程战报、球队数据、伤病与转会动态',
    descEn: 'Fixtures, tactical stats, injuries, transfers and matchups',
    searchArgs: { max_results: 14, intent: 'news', sort: 'newest', since: '14d', depth: 'balanced', verify: 3, socialSupplement: true },
    promptHint: '按「一、核心赛况与最新结论」「二、官方战报与高阶数据」「三、伤病/轮换/转会关键变量」「四、技战术对位与后续赛程」组织，严格区分官方公告与媒体流言。',
    hotspotEngines: { zh: ['weibo_hot', 'toutiao_hot', 'douyin_hot', 'bilibili_hot'], en: ['x_trending'] },
    hotspotKeywords: {
      zh: ['NBA', 'CBA', '英超', '欧冠', '西甲', '世界杯', '网球', 'F1', '乒乓球', '羽毛球', '转会', '伤病', '季后赛', '决赛', '战报'],
      en: ['nba', 'premier league', 'champions league', 'nfl', 'f1', 'atp', 'wta', 'transfer', 'injury', 'playoffs', 'match'],
    },
    intelDimensions: ['官方战报与积分排名', '伤病名单与轮换调整', '转会/签约流言核验', '技战术数据与赛程前瞻'],
    entityKind: { zh: '球队/球员', en: 'Team / Player' },
    entityDimensions: ['近期状态与战绩数据', '技战术特点与高阶指标', '伤病与阵容轮换风险', '历史交锋与赛程难度'],
    samples: {
      zh: ['NBA 本周争冠热门球队伤病报告与季后赛对位分析', '英超争冠与欧冠席位最新积分走势与关键伤停盘点'],
      en: ['NBA playoff race injury reports and tactical matchup analysis'],
    },
    trackTemplates: [
      { id: 'track-official-results', title: '官方战报、赛程积分与权威公告', querySuffix: '官方 战报 赛果 积分 公告 official standings result', rationale: 'Verify official match results, standings, and league announcements.', depends_on: [] },
      { id: 'track-tactical-stats', title: '高阶数据、技战术表现与效率对比', querySuffix: '数据 效率 战术 命中率 xG advanced stats tactical', rationale: 'Gather objective performance and tactical metrics.', depends_on: [] },
      { id: 'track-roster-injury', title: '伤病报告、停赛、转会与阵容轮换', querySuffix: '伤病 停赛 转会 轮换 injury report transfer lineup', rationale: 'Track verified roster availability and distinguish rumors from official news.', depends_on: [] },
      { id: 'track-matchup-outlook', title: '交锋历史、对位优劣与后续赛程展望', querySuffix: '交锋 对位 赛程 前瞻 head to head matchup schedule', rationale: 'Synthesize matchup edges and upcoming schedule impact.', depends_on: ['track-official-results', 'track-tactical-stats', 'track-roster-injury'] },
    ],
  }),
])

/** @type {Map<string, (typeof BUILTIN_DOMAIN_PACKS)[number]>} */
const BUILTIN_MAP = new Map(BUILTIN_DOMAIN_PACKS.map(p => [p.id, p]))

export function domainPacksFile(stateDir) {
  return join(stateDir || resolveStateDir(), 'domain-packs.json')
}

function cleanStrList(raw, limit = 16) {
  if (Array.isArray(raw)) return raw.map(x => String(x || '').trim()).filter(Boolean).slice(0, limit)
  if (typeof raw === 'string') return raw.split(/[,，\n]/).map(s => s.trim()).filter(Boolean).slice(0, limit)
  return []
}

function normalizeTrackTemplates(raw, fallbackTemplates) {
  if (!Array.isArray(raw) || raw.length === 0) return fallbackTemplates
  const out = []
  const seen = new Set()
  for (let i = 0; i < raw.length && out.length < 6; i++) {
    const item = raw[i]
    if (!item || typeof item !== 'object') continue
    const title = String(item.title || '').trim()
    if (!title) continue
    const rawId = String(item.id || `track-${i + 1}`).trim().toLowerCase().replace(/[^a-z0-9_-]/g, '-')
    const id = seen.has(rawId) ? `${rawId}-${i + 1}` : rawId
    seen.add(id)
    const boost = Array.isArray(item.engines_boost)
      ? item.engines_boost.map(s => String(s || '').trim()).filter(Boolean).slice(0, 6)
      : []
    const intent = typeof item.intent === 'string' && item.intent.trim() ? item.intent.trim().toLowerCase() : ''
    out.push({
      id,
      title,
      querySuffix: String(item.querySuffix || '').trim(),
      rationale: String(item.rationale || title).trim(),
      depends_on: Array.isArray(item.depends_on) ? item.depends_on.map(s => String(s || '').trim()).filter(Boolean) : [],
      ...(intent ? { intent } : {}),
      ...(boost.length ? { engines_boost: boost } : {}),
    })
  }
  return out.length > 0 ? out : fallbackTemplates
}

function loadUserPacksRaw(stateDir) {
  const file = domainPacksFile(stateDir)
  try {
    const parsed = JSON.parse(readFileSync(file, 'utf8'))
    return Array.isArray(parsed?.packs) ? parsed.packs : []
  } catch (err) {
    if (err && err.code === 'ENOENT') return []
    return []
  }
}

function saveUserPacksRaw(packs, stateDir) {
  const file = domainPacksFile(stateDir)
  mkdirSync(dirname(file), { recursive: true })
  const tmp = `${file}.tmp.${process.pid}.${Date.now()}`
  writeFileSync(tmp, JSON.stringify({ version: 1, updatedAt: new Date().toISOString(), packs }, null, 2), 'utf8')
  renameSync(tmp, file)
}

function mergePack(base, override) {
  const fallback = base || BUILTIN_MAP.get('general')
  return {
    id: override.id,
    layer: 'user',
    overridesBuiltin: Boolean(base),
    labelZh: String(override.labelZh || override.label || base?.labelZh || override.id).trim(),
    labelEn: String(override.labelEn || override.label || base?.labelEn || override.id).trim(),
    descZh: String(override.descZh || override.desc || base?.descZh || '用户自定义垂直研究领域包').trim(),
    descEn: String(override.descEn || override.desc || base?.descEn || 'User-defined vertical research domain pack').trim(),
    searchArgs: { ...(fallback.searchArgs || {}), ...(override.searchArgs && typeof override.searchArgs === 'object' ? override.searchArgs : {}) },
    promptHint: String(override.promptHint || fallback.promptHint).trim(),
    hotspotEngines: {
      zh: cleanStrList(override.hotspotEngines?.zh, 10).length ? cleanStrList(override.hotspotEngines?.zh, 10) : fallback.hotspotEngines.zh,
      en: cleanStrList(override.hotspotEngines?.en, 10).length ? cleanStrList(override.hotspotEngines?.en, 10) : fallback.hotspotEngines.en,
    },
    hotspotKeywords: {
      zh: cleanStrList(override.hotspotKeywords?.zh ?? override.keywords, 30).length
        ? cleanStrList(override.hotspotKeywords?.zh ?? override.keywords, 30)
        : (base?.hotspotKeywords?.zh || []),
      en: cleanStrList(override.hotspotKeywords?.en ?? override.keywordsEn, 30).length
        ? cleanStrList(override.hotspotKeywords?.en ?? override.keywordsEn, 30)
        : (base?.hotspotKeywords?.en || []),
    },
    intelDimensions: cleanStrList(override.intelDimensions, 8).length ? cleanStrList(override.intelDimensions, 8) : fallback.intelDimensions,
    entityKind: {
      zh: String(override.entityKind?.zh || override.entityKindZh || fallback.entityKind.zh).trim(),
      en: String(override.entityKind?.en || override.entityKindEn || fallback.entityKind.en).trim(),
    },
    entityDimensions: cleanStrList(override.entityDimensions, 8).length ? cleanStrList(override.entityDimensions, 8) : fallback.entityDimensions,
    samples: {
      zh: cleanStrList(override.samples?.zh, 6).length ? cleanStrList(override.samples?.zh, 6) : fallback.samples.zh,
      en: cleanStrList(override.samples?.en, 6).length ? cleanStrList(override.samples?.en, 6) : fallback.samples.en,
    },
    trackTemplates: normalizeTrackTemplates(override.trackTemplates, fallback.trackTemplates),
  }
}

export function listDomainPacks(stateDir) {
  const userPacks = loadUserPacksRaw(stateDir)
  const userMap = new Map()
  for (const item of userPacks) {
    if (!item || typeof item !== 'object') continue
    const id = String(item.id || '').trim().toLowerCase()
    if (!PACK_ID_RE.test(id)) continue
    userMap.set(id, { ...item, id })
  }
  const result = []
  for (const builtin of BUILTIN_DOMAIN_PACKS) {
    if (userMap.has(builtin.id)) {
      result.push(mergePack(builtin, userMap.get(builtin.id)))
      userMap.delete(builtin.id)
    } else {
      result.push({ ...builtin, overridesBuiltin: false })
    }
  }
  for (const custom of userMap.values()) {
    result.push(mergePack(null, custom))
  }
  return result
}

export function getDomainPack(id, stateDir) {
  const key = String(id || '').trim().toLowerCase()
  const packs = listDomainPacks(stateDir)
  return packs.find(p => p.id === key) || packs.find(p => p.id === 'general')
}

export function normalizeDomainPackId(id, stateDir) {
  const key = String(id || '').trim().toLowerCase()
  if (!key) return ''
  const packs = listDomainPacks(stateDir)
  return packs.some(p => p.id === key) ? key : ''
}

export function buildDomainTracks(id, question, maximum = 4, stateDir) {
  const q = String(question || '').trim()
  if (!q) throw new Error('buildDomainTracks requires a non-empty question/topic.')
  const pack = getDomainPack(id, stateDir)
  const templates = Array.isArray(pack?.trackTemplates) && pack.trackTemplates.length
    ? pack.trackTemplates
    : BUILTIN_MAP.get('general').trackTemplates
  const tracks = templates.map(tpl => {
    const boost = Array.isArray(tpl.engines_boost)
      ? tpl.engines_boost.map(s => String(s || '').trim()).filter(Boolean).slice(0, 6)
      : []
    const intent = typeof tpl.intent === 'string' && tpl.intent.trim() ? tpl.intent.trim().toLowerCase() : ''
    return {
      id: tpl.id,
      title: tpl.title,
      question: tpl.querySuffix ? `${q} ${tpl.querySuffix}`.trim() : q,
      rationale: tpl.rationale || tpl.title,
      depends_on: Array.isArray(tpl.depends_on) ? [...tpl.depends_on] : [],
      ...(intent ? { intent } : {}),
      ...(boost.length ? { engines_boost: boost } : {}),
    }
  })
  const requested = Number.isFinite(maximum) ? maximum : tracks.length
  const cap = Math.max(1, Math.min(requested, tracks.length))
  return tracks.slice(0, cap)
}

export function upsertUserDomainPack(input, stateDir) {
  if (!input || typeof input !== 'object') throw new Error('领域包配置无效')
  const id = String(input.id || '').trim().toLowerCase()
  if (!PACK_ID_RE.test(id)) throw new Error('领域包 ID 须为 1–32 位小写字母、数字、连字符或下划线')
  const labelZh = String(input.labelZh || input.label || '').trim()
  if (!labelZh) throw new Error('请填写领域包中文名称')
  const current = loadUserPacksRaw(stateDir).filter(p => String(p?.id || '').trim().toLowerCase() !== id)
  const normalized = {
    id,
    labelZh,
    labelEn: String(input.labelEn || labelZh).trim(),
    descZh: String(input.descZh || input.desc || '').trim(),
    descEn: String(input.descEn || input.descZh || input.desc || '').trim(),
    searchArgs: input.searchArgs && typeof input.searchArgs === 'object' ? input.searchArgs : undefined,
    promptHint: String(input.promptHint || '').trim() || undefined,
    hotspotKeywords: {
      zh: cleanStrList(input.hotspotKeywords?.zh ?? input.keywords, 30),
      en: cleanStrList(input.hotspotKeywords?.en ?? input.keywordsEn, 30),
    },
    intelDimensions: cleanStrList(input.intelDimensions, 8),
    entityKind: {
      zh: String(input.entityKind?.zh || input.entityKindZh || '').trim(),
      en: String(input.entityKind?.en || input.entityKindEn || '').trim(),
    },
    entityDimensions: cleanStrList(input.entityDimensions, 8),
    samples: {
      zh: cleanStrList(input.samples?.zh, 6),
      en: cleanStrList(input.samples?.en, 6),
    },
    trackTemplates: Array.isArray(input.trackTemplates) ? input.trackTemplates : undefined,
  }
  current.push(normalized)
  saveUserPacksRaw(current, stateDir)
  return { ok: true, pack: getDomainPack(id, stateDir), packs: listDomainPacks(stateDir) }
}

export function deleteUserDomainPack(id, stateDir) {
  const key = String(id || '').trim().toLowerCase()
  if (!key) throw new Error('缺少领域包 ID')
  const current = loadUserPacksRaw(stateDir)
  const next = current.filter(p => String(p?.id || '').trim().toLowerCase() !== key)
  if (next.length === current.length) {
    throw new Error(BUILTIN_MAP.has(key) ? '内置领域包不可删除（仅可删除用户覆盖层）' : `未找到自定义领域包：${key}`)
  }
  saveUserPacksRaw(next, stateDir)
  return { ok: true, restoredBuiltin: BUILTIN_MAP.has(key), packs: listDomainPacks(stateDir) }
}
