import { existsSync, readFileSync, realpathSync, statSync } from 'node:fs'
import { writeFile } from 'node:fs/promises'
import { dirname, basename, extname, isAbsolute, join, relative, resolve, sep } from 'node:path'
import { BUILTIN_DOMAIN_PACKS, buildDomainTracks, normalizeDomainPackId } from './domain-packs.js'
const FALSIFICATION_RE = /(?:证伪|不成立|失效条件|falsif|disconfirm|前提条件|敏感性|悲观|基准|乐观|情景)/i
const QUANT_RE = /\d+(?:\.\d+)?\s*(?:%|亿|万|美元|元|bn|mn|billion|million)/i
const QUANT_BASIS_RE = /(?:口径|时间窗|假设|推算|估算|年报|统计局|出厂价|终端价|GMV|CAGR|营收|出货量|scope|assumption|estimate)/i
export const INDUSTRY_PROTOCOL_REF = 'references/domain-industry.md'
/** @type {Set<string>} */
export const VALID_PRESETS = new Set(BUILTIN_DOMAIN_PACKS.map(p => p.id))
export function normalizePreset(value) {
  const k = String(value || '').trim().toLowerCase()
  if (!k) return ''
  if (VALID_PRESETS.has(k)) return k
  return normalizeDomainPackId(k)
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
  return buildDomainTracks('industry', q, maximum)
}
export function buildPresetTracks(preset, question, maximum = 4) {
  const k = normalizePreset(preset) || 'general'
  const q = String(question || '').trim()
  if (!q) throw new Error('buildPresetTracks requires a non-empty question/topic.')
  return buildDomainTracks(k, q, maximum)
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
const IMAGE_MIME_TYPES = Object.freeze({
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.gif': 'image/gif',
  '.svg': 'image/svg+xml',
})
const MAX_INLINE_IMAGE_BYTES = 16 * 1024 * 1024
const IMG_LINE_RE = /^!\[([^\]]*)\]\(([^\s]+?)(?:\s+"([^"]*)")?\)$/
const URL_SCHEME_RE = /^[a-zA-Z][a-zA-Z0-9+.-]*:/
const SOURCE_CAPTION_RE = /^\*([^*]+)\*$/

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
  escaped = escaped.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
  escaped = escaped.replace(/(?<!\*)\*([^*\n]+)\*(?!\*)/g, '<em>$1</em>')
  escaped = escaped.replace(/(?<!\!)\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
  escaped = escaped.replace(/\[(S\d+(?:\s*[,，-]\s*S?\d+)*)\]/g, '<span class="cite">[$1]</span>')
  return escaped
}
/**
 * @param {string} src
 * @param {string | null} baseDir
 * @returns {[string | null, string | null]}
 */
function resolveInlineImage(src, baseDir) {
  const rawSrc = String(src || '').trim()
  if (!rawSrc) return [null, 'empty_src']
  if (rawSrc.startsWith('https://') || rawSrc.startsWith('http://')) return [rawSrc, null]
  if (URL_SCHEME_RE.test(rawSrc)) return [null, 'blocked_scheme']
  if (!baseDir) return [null, 'no_base_dir']
  if (rawSrc.startsWith('/') || rawSrc.startsWith('\\') || isAbsolute(rawSrc)) return [null, 'absolute_path_blocked']
  const baseRoot = existsSync(baseDir) ? realpathSync(baseDir) : resolve(baseDir)
  const joined = resolve(baseRoot, rawSrc)
  const candidate = existsSync(joined) ? realpathSync(joined) : joined
  const rel = relative(baseRoot, candidate)
  if (rel === '..' || rel.startsWith(`..${sep}`) || isAbsolute(rel)) return [null, 'outside_base_dir']
  if (!existsSync(candidate) || !statSync(candidate).isFile()) return [null, 'missing_file']
  const mime = IMAGE_MIME_TYPES[extname(candidate).toLowerCase()]
  if (!mime) return [null, 'unsupported_type']
  const raw = readFileSync(candidate)
  if (raw.length > MAX_INLINE_IMAGE_BYTES) return [null, 'too_large']
  return [`data:${mime};base64,${raw.toString('base64')}`, null]
}
/**
 * @param {string} alt
 * @param {string} src
 * @param {string} sourceNote
 * @param {string | null} baseDir
 * @param {string} [title]
 */
function renderFigureHtml(alt, src, sourceNote, baseDir, title = '') {
  const [resolvedSrc, err] = resolveInlineImage(src, baseDir)
  const safeAlt = escapeHtml(alt || '')
  if (err || !resolvedSrc) {
    const label = escapeHtml(alt || basename(src) || 'image')
    return `<figure class="figure-missing"><figcaption>图片未内联（${escapeHtml(err || 'invalid')}）：${label}</figcaption></figure>`
  }
  const safeSrc = escapeHtml(resolvedSrc)
  const titleAttr = title ? ` title="${escapeHtml(title)}"` : ''
  const capParts = []
  if (alt) capParts.push(`<span class="fig-title">${inlineMdToHtml(alt)}</span>`)
  if (sourceNote) capParts.push(`<span class="fig-src">${inlineMdToHtml(sourceNote)}</span>`)
  const captionHtml = capParts.length ? `<figcaption>${capParts.join('')}</figcaption>` : ''
  return `<figure><img src="${safeSrc}" alt="${safeAlt}"${titleAttr} loading="lazy">${captionHtml}</figure>`
}
/**
 * @param {string} question
 * @param {string} markdownText
 * @param {{ baseDir?: string | null }} [options]
 */
export function renderHtmlReport(question, markdownText, options = {}) {
  const rawText = String(markdownText || '')
  const lines = rawText ? rawText.replace(/\r?\n$/, '').split(/\r?\n/) : []
  const bodyParts = []
  /** @type {Array<[number, string, string]>} */
  const tocItems = []
  let inList = false
  let inOl = false
  let inTable = false
  let inCode = false
  /** @type {string[]} */
  let codeLines = []
  let hIdx = 0
  const resolvedBase = options && options.baseDir ? String(options.baseDir) : null
  const closeBlocks = () => {
    if (inList) { bodyParts.push('</ul>'); inList = false }
    if (inOl) { bodyParts.push('</ol>'); inOl = false }
    if (inTable) { bodyParts.push('</tbody></table></div>'); inTable = false }
  }
  for (let idx = 0; idx < lines.length; idx += 1) {
    const raw = lines[idx]
    const stripped = raw.replace(/\s+$/g, '').trim()
    if (inCode) {
      if (stripped.startsWith('```')) {
        bodyParts.push(`<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`)
        codeLines = []
        inCode = false
      } else {
        codeLines.push(raw)
      }
      continue
    }
    if (stripped.startsWith('```')) {
      closeBlocks()
      inCode = true
      codeLines = []
      continue
    }
    if (!stripped) {
      closeBlocks()
      continue
    }
    const im = IMG_LINE_RE.exec(stripped)
    if (im) {
      closeBlocks()
      const altText = im[1].trim()
      const imgSrc = im[2].trim()
      const imgTitle = (im[3] || '').trim()
      let sourceNote = ''
      if (idx + 1 < lines.length) {
        const nextStripped = lines[idx + 1].replace(/\s+$/g, '').trim()
        const sm = SOURCE_CAPTION_RE.exec(nextStripped)
        if (sm) {
          sourceNote = sm[1].trim()
          idx += 1
        }
      }
      bodyParts.push(renderFigureHtml(altText, imgSrc, sourceNote, resolvedBase, imgTitle))
      continue
    }
    const heading = /^(#{1,4})\s+(.*)$/.exec(stripped)
    if (heading) {
      closeBlocks()
      const level = heading[1].length
      const title = heading[2].trim()
      hIdx += 1
      const anchor = `sec-${hIdx}`
      if (level === 2 || level === 3) tocItems.push([level, anchor, title])
      bodyParts.push(`<h${level} id="${anchor}">${inlineMdToHtml(title)}</h${level}>`)
      continue
    }
    if (stripped.startsWith('|') && stripped.endsWith('|')) {
      if (inList) { bodyParts.push('</ul>'); inList = false }
      if (inOl) { bodyParts.push('</ol>'); inOl = false }
      const cells = stripped.replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim())
      if (cells.every(cell => /^:?-{2,}:?$/.test(cell))) continue
      if (!inTable) {
        inTable = true
        bodyParts.push('<div class="table-wrap"><table><thead><tr>')
        for (const cell of cells) bodyParts.push(`<th>${inlineMdToHtml(cell)}</th>`)
        bodyParts.push('</tr></thead><tbody>')
      } else {
        bodyParts.push(`<tr>${cells.map(cell => `<td>${inlineMdToHtml(cell)}</td>`).join('')}</tr>`)
      }
      continue
    }
    if (inTable) closeBlocks()
    const item = /^[-*]\s+(.*)$/.exec(stripped)
    if (item) {
      if (inOl) { bodyParts.push('</ol>'); inOl = false }
      if (!inList) { bodyParts.push('<ul>'); inList = true }
      bodyParts.push(`<li>${inlineMdToHtml(item[1])}</li>`)
      continue
    }
    const olItem = /^\d+\.\s+(.*)$/.exec(stripped)
    if (olItem) {
      if (inList) { bodyParts.push('</ul>'); inList = false }
      if (!inOl) { bodyParts.push('<ol>'); inOl = true }
      bodyParts.push(`<li>${inlineMdToHtml(olItem[1])}</li>`)
      continue
    }
    if (inList) { bodyParts.push('</ul>'); inList = false }
    if (inOl) { bodyParts.push('</ol>'); inOl = false }
    if (stripped.startsWith('>')) {
      bodyParts.push(`<blockquote>${inlineMdToHtml(stripped.replace(/^>+/, '').trim())}</blockquote>`)
    } else {
      bodyParts.push(`<p>${inlineMdToHtml(stripped)}</p>`)
    }
  }
  if (inCode) {
    bodyParts.push(`<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`)
  }
  closeBlocks()
  const tocHtml = tocItems.map(([level, anchor, title]) => `<a class="toc-l${level}" href="#${anchor}">${escapeHtml(title)}</a>`).join('')
  const tocBlock = tocHtml || '<span class="toc-empty">无章节目录</span>'
  const docTitle = escapeHtml(question || 'Wide Research Report')
  return [
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width,initial-scale=1">',
    `<title>${docTitle}</title>`,
    '<style>',
    "body{margin:0;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Segoe UI',sans-serif;",
    'color:#111111;background:#ffffff;font-size:15px;line-height:1.72}',
    '.layout{display:grid;grid-template-columns:232px minmax(0,1fr);max-width:1160px;margin:0 auto;min-height:100vh}',
    'aside{background:#ffffff;border-right:1px solid #d8dce0;padding:28px 18px;position:sticky;top:0;height:100vh;overflow:auto;box-sizing:border-box}',
    'aside h2{font-size:13px;font-weight:600;color:#575b5f;margin:0 0 12px;letter-spacing:0}',
    'aside a{display:block;text-decoration:none;color:#111111;font-size:13px;padding:4px 6px;border-radius:3px}',
    'aside a:hover{color:#1d4ed8;background:#f5f5f7}',
    'aside a.toc-l3{padding-left:16px;font-size:13px;color:#575b5f}',
    '.toc-empty{font-size:13px;color:#575b5f}',
    'main{padding:36px 48px 56px;background:#ffffff;min-width:0}',
    'main p,main ul,main ol,main blockquote{max-width:65ch}',
    'h1{font-size:26px;line-height:1.25;letter-spacing:-0.02em;margin:0 0 18px;padding-bottom:12px;border-bottom:1px solid #d8dce0;color:#111111}',
    'h2{font-size:20px;line-height:1.35;letter-spacing:-0.01em;margin:32px 0 12px;color:#111111}',
    'h3{font-size:15px;font-weight:600;line-height:1.45;margin:22px 0 8px;color:#111111}',
    'p{margin:0 0 14px}ul,ol{margin:0 0 16px;padding-left:20px}li{margin:4px 0}',
    'a{color:#1d4ed8;text-underline-offset:2px}',
    'blockquote{margin:16px 0;padding:4px 0 4px 14px;border-left:2px solid #1d4ed8;color:#575b5f;background:transparent}',
    '.cite{font-size:13px;color:#1d4ed8;font-weight:500;font-variant-numeric:tabular-nums}',
    '.table-wrap{overflow-x:auto;margin:18px 0}',
    'table{width:100%;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}',
    'th,td{border-bottom:1px solid #d8dce0;padding:8px 10px;text-align:left;vertical-align:top}',
    'th{font-weight:600;color:#111111;border-bottom:1px solid #111111;background:transparent}',
    'code{background:#f5f5f7;padding:1px 4px;border-radius:3px;font-size:90%;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}',
    'pre{margin:16px 0;padding:12px 14px;background:#f5f5f7;border:1px solid #d8dce0;border-radius:4px;overflow-x:auto;font-size:13px;line-height:1.55}',
    'pre code{background:transparent;padding:0;font-size:100%}',
    'figure{margin:24px 0;padding:0;background:#ffffff}',
    'figure img{display:block;max-width:100%;height:auto;margin:0 auto}',
    'figcaption{margin-top:8px;font-size:13px;color:#575b5f;display:flex;flex-wrap:wrap;gap:6px 14px;justify-content:space-between}',
    '.fig-title{color:#111111;font-weight:500}.fig-src{color:#575b5f;font-style:italic}',
    '.figure-missing{padding:10px 12px;border:1px dashed #d8dce0;color:#575b5f;font-size:13px}',
    '@media(max-width:860px){.layout{grid-template-columns:1fr}aside{position:static;height:auto;border-right:none;border-bottom:1px solid #d8dce0;padding:18px 20px}main{padding:24px 20px}}',
    '@media print{aside{display:none}.layout{display:block}main{padding:0}}',
    '</style></head><body><div class="layout">',
    `<aside><h2>目录</h2>${tocBlock}</aside>`,
    `<main>${bodyParts.join('')}</main></div></body></html>`,
  ].join('')
}
export async function persistHtmlReport(mdPath, question, markdownText) {
  const file = basename(mdPath); const dot = file.lastIndexOf('.'); const stem = dot > 0 ? file.slice(0, dot) : file
  const dir = dirname(mdPath)
  const target = join(dir, `${stem}.html`)
  await writeFile(target, renderHtmlReport(question, markdownText, { baseDir: dir }), 'utf8')
  return target
}
