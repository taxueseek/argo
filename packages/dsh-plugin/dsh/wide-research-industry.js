import { writeFile } from 'node:fs/promises'
import { dirname, basename, join } from 'node:path'
const FALSIFICATION_RE = /(?:证伪|不成立|失效条件|falsif|disconfirm|前提条件|敏感性|悲观|基准|乐观|情景)/i
const QUANT_RE = /\d+(?:\.\d+)?\s*(?:%|亿|万|美元|元|bn|mn|billion|million)/i
const QUANT_BASIS_RE = /(?:口径|时间窗|假设|推算|估算|年报|统计局|出厂价|终端价|GMV|CAGR|营收|出货量|scope|assumption|estimate)/i
export const INDUSTRY_PROTOCOL_REF = 'references/domain-industry.md'
export const VALID_PRESETS = new Set(['industry', 'tech', 'academic', 'general'])
export function normalizePreset(value) {
  const k = String(value || '').trim().toLowerCase()
  return VALID_PRESETS.has(k) ? k : ''
}
export function buildPlanPrompt({ question, scope, perspective, maxTracks }) {
  return [
    'You are the planning stage of an evidence-first wide research workflow.',
    `Research question: ${question}`,
    `Scope: ${scope}`,
    `Perspective: ${perspective}`,
    `Create between 2 and ${maxTracks} independent, complementary research tracks.`,
    'Each track needs a concise stable id, title, specific research question, and rationale.',
    'Avoid overlapping tracks. Do not answer the research question yourself.',
    'When a track cannot be researched before another track has established a definition, baseline, or shared fact, list that prerequisite in its depends_on array (default: empty = parallel).',
    'Return only JSON conforming to the output schema.',
  ].join('\n')
}
export function buildIndustryTracks(question, maximum = 4) {
  const q = String(question || '').trim(); if (!q) throw new Error('buildIndustryTracks requires a non-empty question/topic.')
  const tracks = [
    {
      id: 'track-market-sizing',
      title: '市场规模、增速与测算口径',
      question: `${q} 市场规模 增速 渗透率 统计口径 年报 行业协会`,
      rationale: 'Establish verified market size, growth rate, measurement scope, and scenario assumptions.',
      depends_on: [],
    },
    {
      id: 'track-value-chain',
      title: '产业链上下游、成本利润与瓶颈卡点',
      question: `${q} 产业链 上下游 成本结构 毛利率 产能瓶颈 国产替代 代表企业`,
      rationale: 'Map upstream/midstream/downstream players, margin pools, bottlenecks, and substitution.',
      depends_on: [],
    },
    {
      id: 'track-competition-model',
      title: '竞争格局、代表玩家与商业模式',
      question: `${q} 竞争格局 市场份额 CR3 CR5 商业模式 盈利模式 护城河 定价权`,
      rationale: 'Evaluate market concentration, leader share shifts, unit economics, and pricing power.',
      depends_on: [],
    },
    {
      id: 'track-drivers-trends',
      title: '政策环境、行业痛点、趋势阶段与证伪条件',
      question: `${q} 政策监管 驱动因素 行业痛点 技术路线 风险 证伪`,
      rationale: 'Synthesize PEST constraints, demand/tech drivers, structural pain points, and falsification signals.',
      depends_on: ['track-market-sizing', 'track-value-chain', 'track-competition-model'],
    },
  ]
  const requested = Number.isFinite(maximum) ? maximum : tracks.length; const cap = Math.max(1, Math.min(requested, tracks.length)); return tracks.slice(0, cap)
}
export function buildPresetTracks(preset, question, maximum = 4) {
  const k = normalizePreset(preset)
  if (k === 'industry') return buildIndustryTracks(question, maximum)
  const q = String(question || '').trim()
  if (!q) throw new Error('buildPresetTracks requires a non-empty question/topic.')
  let tracks
  if (k === 'tech') {
    tracks = [
      { id: 'track-architecture', title: '核心架构、实现原理与官方文档', question: `${q} architecture design implementation official documentation`, rationale: 'Verify canonical design and official documentation.', depends_on: [] },
      { id: 'track-benchmarks', title: '性能基准、量化指标与横向对比', question: `${q} benchmark latency throughput performance comparison`, rationale: 'Collect reproducible quantitative benchmarks.', depends_on: [] },
      { id: 'track-production', title: '生产实践、缺陷反例与边界限制', question: `${q} production issues limitations pitfalls postmortem`, rationale: 'Surface failure modes and operational limits.', depends_on: [] },
      { id: 'track-alternatives', title: '生态演进、替代路线与选型建议', question: `${q} alternatives vs migration roadmap 2026`, rationale: 'Compare competing approaches and decision boundaries.', depends_on: ['track-architecture', 'track-benchmarks', 'track-production'] },
    ]
  } else if (k === 'academic') {
    tracks = [
      { id: 'track-survey', title: '综述文献与奠基工作', question: `${q} survey review paper arxiv seminal`, rationale: 'Anchor definitions, taxonomy, and foundational work.', depends_on: [] },
      { id: 'track-methods', title: '核心方法、数据集与实验基准', question: `${q} method benchmark dataset evaluation ablation`, rationale: 'Extract methodological advances and metrics.', depends_on: [] },
      { id: 'track-critique', title: '复现争议、消融失效与局限批评', question: `${q} limitations critique reproducibility failure analysis`, rationale: 'Surface disconfirming studies and caveats.', depends_on: [] },
      { id: 'track-frontier', title: '最新进展与开放问题', question: `${q} state of the art 2025 2026 open problems future work`, rationale: 'Map recent breakthroughs and open questions.', depends_on: ['track-survey', 'track-methods', 'track-critique'] },
    ]
  } else {
    tracks = [
      { id: 'track-primary-facts', title: '一手事实、官方出处与核心定义', question: `${q}`, rationale: 'Gather primary sources and official statements.', depends_on: [] },
      { id: 'track-data-cases', title: '关键数据、案例与最新动态', question: `${q} 数据 报告 案例 最新`, rationale: 'Collect quantitative evidence and recent updates.', depends_on: [] },
      { id: 'track-counter-risks', title: '质疑反例、局限与争议观点', question: `${q} 争议 风险 局限 问题 反例`, rationale: 'Surface counter-evidence and disagreements.', depends_on: [] },
      { id: 'track-global-angle', title: '英文/国际一手视角对照', question: `${q} analysis report official`, rationale: 'Cross-check against international primary sources.', depends_on: [] },
    ]
  }
  const requested = Number.isFinite(maximum) ? maximum : tracks.length
  return tracks.slice(0, Math.max(1, Math.min(requested, tracks.length)))
}
export function auditIndustryReport(answer, caveats, unanswered) {
  const warnings = []; const combined = [answer || '', ...(caveats || []), ...(unanswered || [])].join('\n'); if (!combined.trim()) return warnings
  if (!FALSIFICATION_RE.test(combined)) {
    warnings.push({
      id: 'industry_missing_falsification',
      detail: 'Industry report lacks explicit falsification signals, scenario bounds, or invalidation conditions; cap conclusion strength at medium.',
    })
  }
  const hasQuant = QUANT_RE.test(answer || ''); const hasQuantBasis = QUANT_BASIS_RE.test(combined)
  if (hasQuant && !hasQuantBasis) {
    warnings.push({
      id: 'industry_missing_quant_basis',
      detail: 'Industry report cites quantitative figures without stating measurement scope, time window, or separating verified facts from assumptions.',
    })
  }
  return warnings
}
export function industryWarningsFor(preset, answer, caveats, unanswered) { if (normalizePreset(preset) !== 'industry') return []; return auditIndustryReport(answer, caveats, unanswered) }
function escapeHtml(text) {
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#x27;')
}
function inlineMdToHtml(text) {
  let escaped = escapeHtml(text)
  escaped = escaped.replace(/`([^`]+)`/g, '<code>$1</code>')
  escaped = escaped.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>'); escaped = escaped.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
  escaped = escaped.replace(/\[(S\d+(?:\s*[,，-]\s*S?\d+)*)\]/g, '<span class="cite">[$1]</span>'); return escaped
}
export function renderHtmlReport(question, markdownText) {
  const lines = String(markdownText || '').split(/\r?\n/); const bodyParts = []; const tocItems = []; let inList = false
  let inTable = false; let hIdx = 0
  const closeBlocks = () => {
    if (inList) { bodyParts.push('</ul>'); inList = false }
    if (inTable) { bodyParts.push('</tbody></table></div>'); inTable = false }
  }
  for (const raw of lines) {
    const stripped = raw.replace(/\s+$/g, '').trim()
    if (!stripped) {
      closeBlocks()
      continue
    }
    const heading = /^(#{1,4})\s+(.*)$/.exec(stripped)
    if (heading) {
      closeBlocks(); const level = heading[1].length; const title = heading[2].trim(); hIdx += 1
      const anchor = `sec-${hIdx}`
      if (level === 2 || level === 3) tocItems.push([level, anchor, title])
      bodyParts.push(`<h${level} id="${anchor}">${inlineMdToHtml(title)}</h${level}>`)
      continue
    }
    if (stripped.startsWith('|') && stripped.endsWith('|')) {
      if (inList) { bodyParts.push('</ul>'); inList = false }
      const cells = stripped.replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim())
      if (cells.every(cell => /^:?-{2,}:?$/.test(cell))) continue
      if (!inTable) {
        inTable = true; bodyParts.push('<div class="table-wrap"><table><thead><tr>')
        for (const cell of cells) bodyParts.push(`<th>${inlineMdToHtml(cell)}</th>`)
        bodyParts.push('</tr></thead><tbody>')
      } else {
        bodyParts.push(`<tr>${cells.map(cell => `<td>${inlineMdToHtml(cell)}</td>`).join('')}</tr>`)
      }
      continue
    }
    if (inTable) closeBlocks(); const item = /^[-*]\s+(.*)$/.exec(stripped)
    if (item) {
      if (!inList) { bodyParts.push('<ul>'); inList = true }
      bodyParts.push(`<li>${inlineMdToHtml(item[1])}</li>`)
      continue
    }
    if (inList) { bodyParts.push('</ul>'); inList = false }
    if (stripped.startsWith('>')) {
      bodyParts.push(`<blockquote>${inlineMdToHtml(stripped.replace(/^>+/, '').trim())}</blockquote>`)
    } else {
      bodyParts.push(`<p>${inlineMdToHtml(stripped)}</p>`)
    }
  }
  closeBlocks()
  const tocHtml = tocItems.map(([level, anchor, title]) => `<a class="toc-l${level}" href="#${anchor}">${escapeHtml(title)}</a>`).join('')
  const tocBlock = tocHtml || '<span style="font-size:12px;color:#9ca3af">无章节目录</span>'; const docTitle = escapeHtml(question || 'Wide Research Report')
  return [
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width,initial-scale=1">',
    `<title>${docTitle}</title>`,
    '<style>',
    "body{margin:0;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Segoe UI',sans-serif;",
    'color:#1f2937;background:#f8fafc;line-height:1.7}',
    '.layout{display:grid;grid-template-columns:240px 1fr;max-width:1200px;margin:0 auto;min-height:100vh}',
    'aside{background:#fff;border-right:1px solid #e5e7eb;padding:20px 16px;position:sticky;top:0;height:100vh;overflow:auto}',
    'aside h2{font-size:13px;text-transform:uppercase;color:#6b7280;margin:0 0 12px}',
    'aside a{display:block;text-decoration:none;color:#374151;font-size:13px;padding:4px 6px;border-radius:4px}',
    'aside a:hover{background:#eff6ff;color:#1d4ed8}',
    'aside a.toc-l3{padding-left:18px;font-size:12px;color:#6b7280}',
    'main{padding:32px 44px;background:#fff;max-width:900px}',
    'h1{font-size:26px;margin-top:0;border-bottom:2px solid #e5e7eb;padding-bottom:10px}',
    'h2{font-size:20px;margin-top:28px;color:#111827}',
    'h3{font-size:16px;margin-top:20px;color:#1f2937}',
    'blockquote{margin:12px 0;padding:10px 14px;border-left:3px solid #2563eb;background:#eff6ff;color:#1e3a8a}',
    '.cite{font-size:12px;color:#1d4ed8;background:#dbeafe;padding:1px 5px;border-radius:4px;font-weight:600}',
    '.table-wrap{overflow-x:auto;margin:14px 0}',
    'table{width:100%;border-collapse:collapse;font-size:14px}',
    'th,td{border:1px solid #e5e7eb;padding:8px 10px;text-align:left}',
    'th{background:#f3f4f6;font-weight:600}',
    'code{background:#f3f4f6;padding:1px 4px;border-radius:3px;font-size:90%}',
    '@media(max-width:860px){.layout{grid-template-columns:1fr}aside{position:static;height:auto;border-right:none;border-bottom:1px solid #e5e7eb}main{padding:20px}}',
    '</style></head><body><div class="layout">',
    `<aside><h2>目录</h2>${tocBlock}</aside>`,
    `<main>${bodyParts.join('')}</main></div></body></html>`,
  ].join('')
}
export async function persistHtmlReport(mdPath, question, markdownText) {
  const file = basename(mdPath); const dot = file.lastIndexOf('.'); const stem = dot > 0 ? file.slice(0, dot) : file
  const target = join(dirname(mdPath), `${stem}.html`)
  await writeFile(target, renderHtmlReport(question, markdownText), 'utf8')
  return target
}
