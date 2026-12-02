/*
 * cite-check.js — 插件侧引用核对。覆盖已经实测会放行的几类：
 * 数字的负号、量级词、区间、引号逐字，以及去空白后逐字相同的正文。
 * 字符 3-gram 转载聚类仍只在 Python merge。
 */

// 与 Python cite_bind._MARKER_RE / _UNPARSED_CITE_RE 保持镜像：包裹符只是排版差异，
// (S1, S2)、（S1）、【S1，S2】里的键同样对账本核验；纯数字方括号 [1]、[^1]、[1-3] 记 unsupported。
const MARKER_RE = /[\[【(（]\s*([SN]\s?\d+(?:\s*[,，/、;；&＆\-–—]\s*[SN]\s?\d+)*)\s*[\]】)）]/gi
const UNPARSED_RE = /\[\s*\^?\d+(?:\s*[,，;；/、\-–—]\s*\^?\d+)*\s*\]/gi
const MARKER_RANGE_RE = /([SN])\s?(\d+)(?:\s*[-–—]\s*([SN])\s?(\d+))?/gi
const NUMBER_RE = /(?:(?<!\d)[+-])?(?:[$¥￥€£]\s*)?(?:(?<!\d)[+-])?\d[\d,]*(?:\.\d+)*(?:[-–—]\d[\d,]*(?:\.\d+)*)?(?:\s*(?:%|％|亿|万|千|万分之|个百分点|pp|bps|倍|人|元|美元|件|次|年|月|日|季度|Q[1-4]|million|billion|trillion|thousand|bn|mn|[mbk]\b))?/gi
const MAGNITUDE_WORDS = ['million', 'billion', 'trillion', 'thousand']
const QUOTE_RE = /「([^」]{2,})」|“([^”]{2,})”|"([^"]{2,})"/g
const LABEL_RE = /(?:step|version|v|gpt|claude|ieee|iso|rfc|http|https|第|章节|页|图|表|条|款|项|公司|型号|编号|code|model|api|sdk|python|node|java|chrome|windows|ios|android)\s*[-#]?\s*$/i
const LAYOUT_UNITS = '%％亿万千百bpspp倍人元美元件次年月日季度Q'
const LAYOUT_RE = new RegExp(
  `(?<=[$¥￥€£])[ \\t]+(?=[0-9+-])|(?<=[0-9$¥￥€£])[ \\t]+(?=[${LAYOUT_UNITS}])|(?<=[${LAYOUT_UNITS}])[ \\t]+(?=[${LAYOUT_UNITS}])`,
  'g',
)
const MAGNITUDE = new Set(['%', '％', '亿', '万', '千', '倍'])
const EXACT_MIN = 8

function expandGroupKeys(group) {
  const keys = []
  MARKER_RANGE_RE.lastIndex = 0
  for (const m of group.matchAll(MARKER_RANGE_RE)) {
    const p1 = m[1].toUpperCase()
    const n1 = Number(m[2])
    if (m[3] && m[4]) {
      const p2 = m[3].toUpperCase()
      const n2 = Number(m[4])
      if (p1 === p2 && n2 > n1 && n2 - n1 <= 20) {
        for (let k = n1; k <= n2; k += 1) keys.push(`${p1}${k}`)
      } else {
        keys.push(`${p1}${n1}`, `${p2}${n2}`)
      }
    } else {
      keys.push(`${p1}${n1}`)
    }
  }
  return keys
}

function normalizeNumeric(text) {
  LAYOUT_RE.lastIndex = 0
  return text
    .normalize('NFKC')
    .replace(/[−﹣](?=[$¥￥€£\d])/g, '-')
    // 18 percent / 18 per cent / 18 pct 与 18% 同一个数；1,000 与 1000 同一个数（与 Python 镜像）
    .replace(/(?<=\d)[ \t]*(?:-[ \t]*)?(?:percent|per[ \t]+cent|pct)\b/gi, '%')
    .replace(/(?<=\d),(?=\d{3}(?!\d))/g, '')
    .replace(/(?<=\d)\s*([-–—])\s*(?=\d)/g, '$1')
    .replace(/(?<!\d)([+-])[ \t]+(?=[$¥￥€£\d])/g, '$1')
    .replace(LAYOUT_RE, '')
    .replace(/([$¥￥€£])([+-])(?=\d)/g, '$2$1')
}

function sourceText(source) {
  const claim = String(source?.claim || '')
  const excerpt = String(source?.excerpt || '')
  if (!excerpt || excerpt === 'No excerpt supplied.') return claim
  return `${claim}\n${excerpt}`
}

function isLabel(sentence, start, end, token) {
  if (LABEL_RE.test(sentence.slice(Math.max(0, start - 24), start))) return true
  return /^\d$/.test(token) && /[\s个项条份页章节]/.test(sentence.slice(end, end + 2))
}

function magnitudeExtension(body, probe, after, afterAt) {
  if (MAGNITUDE.has(after) && !MAGNITUDE.has(probe[probe.length - 1])) return true
  if (/[A-Za-z]/.test(after) && /(?:bn|mn|[mbk])$/i.test(probe)) return true
  const rest = body.slice(after === ' ' ? afterAt + 1 : afterAt)
  const restLower = rest.toLowerCase()
  const probeLower = probe.toLowerCase()
  for (const word of MAGNITUDE_WORDS) {
    if (restLower.startsWith(word) && !probeLower.endsWith(word)) {
      const tail = rest[word.length]
      if (!tail || !/[A-Za-z]/.test(tail)) return true
    }
  }
  if (/^(?:bn|mn|[mbk])(?![A-Za-z])/i.test(body.slice(afterAt)) && !/(?:bn|mn|[mbk])(?![A-Za-z])/i.test(probe.slice(-3))) return true
  return '-–—'.includes(after) && afterAt + 1 < body.length && /\d/.test(body[afterAt + 1]) && !/\d[-–—]\d/.test(probe)
}

function containsNumber(body, token) {
  const requireMinus = token.startsWith('-')
  const probe = token.startsWith('+') || token.startsWith('-') ? token.slice(1) : token
  if (!probe) return false
  const bodyLower = body.toLowerCase()
  const probeLower = probe.toLowerCase()
  let start = 0
  while (start <= body.length) {
    const index = bodyLower.indexOf(probeLower, start)
    if (index < 0) return false
    const before = index ? body[index - 1] : ''
    const afterAt = index + probe.length
    const after = afterAt < body.length ? body[afterAt] : ''
    const longerBefore = /\d/.test(before) || ((before === '.' || before === ',') && index >= 2 && /\d/.test(body[index - 2]))
    const longerAfter = /\d/.test(after) || ((after === '.' || after === ',') && afterAt + 1 < body.length && /\d/.test(body[afterAt + 1]))
    const rangeHyphen = before === '-' && index >= 2 && /\d/.test(body[index - 2])
    const minusBefore = before === '-' && !rangeHyphen
    const magnitude = magnitudeExtension(body, probe, after, afterAt)
    const signOk = requireMinus ? minusBefore : !minusBefore
    if (!longerBefore && !longerAfter && !magnitude && signOk) return true
    start = index + 1
  }
  return false
}

function anchorMisses(text, sources) {
  MARKER_RE.lastIndex = 0
  UNPARSED_RE.lastIndex = 0
  NUMBER_RE.lastIndex = 0
  const byKey = new Map()
  for (const source of sources || []) {
    const key = String(source?.key || '').toUpperCase()
    if (key) byKey.set(key, source)
  }
  const numericMisses = []
  const quoteMisses = []
  // 分号落在引用组内部（[S1; S2]、[S1; S2; S3]）时不切，与 Python _sentences 镜像
  for (const sentence of text.split(/(?<=[。！？!?\n])|(?<=[;；])(?!\s*(?:[SN]\s?|\^)?\d+(?:\s*[,，/、;；&＆\-–—]\s*(?:[SN]\s?|\^)?\d+)*\s*[\]】)）])/i).map(item => item.trim()).filter(Boolean)) {
    const resolved = []
    for (const group of sentence.matchAll(MARKER_RE)) {
      for (const key of expandGroupKeys(group[1])) {
        const source = byKey.get(key)
        if (source && !resolved.includes(source)) resolved.push(source)
      }
    }
    if (!resolved.length) continue
    UNPARSED_RE.lastIndex = 0
    MARKER_RE.lastIndex = 0
    const stripped = normalizeNumeric(sentence.replace(UNPARSED_RE, '').replace(MARKER_RE, ''))
    const body = normalizeNumeric(resolved.map(sourceText).join('\n'))
    if (!body.trim()) continue
    const seen = new Set()
    NUMBER_RE.lastIndex = 0
    for (const match of stripped.matchAll(NUMBER_RE)) {
      const token = match[0].trim()
      if (!token || seen.has(token) || isLabel(stripped, match.index, match.index + match[0].length, token)) continue
      seen.add(token)
      if (!containsNumber(body, token)) numericMisses.push(token)
      if (seen.size >= 6) break
    }
    QUOTE_RE.lastIndex = 0
    const quoteBody = body.replace(/\s+/g, ' ')
    const seenQuotes = new Set()
    for (const match of stripped.matchAll(QUOTE_RE)) {
      const quote = (match.slice(1).find(Boolean) || '').replace(/\s+/g, ' ')
      if (!quote || seenQuotes.has(quote)) continue
      seenQuotes.add(quote)
      if (!quoteBody.includes(quote)) quoteMisses.push(quote)
      if (seenQuotes.size >= 6) break
    }
  }
  return { numericMisses, quoteMisses }
}

export function scanCitations(text, sources) {
  MARKER_RE.lastIndex = 0
  UNPARSED_RE.lastIndex = 0
  const ledgerKeys = new Set((sources || []).map(source => String(source?.key || '').toUpperCase()).filter(Boolean))
  const stripped = String(text || '').replace(/```[\s\S]*?```|`[^`\n]*`/g, ' ')
  const dangling = new Set()
  let markerCount = 0
  for (const group of stripped.matchAll(MARKER_RE)) {
    markerCount += 1
    for (const key of expandGroupKeys(group[1])) {
      if (!ledgerKeys.has(key)) dangling.add(key)
    }
  }
  return {
    dangling,
    markerCount,
    unsupported: [...stripped.matchAll(UNPARSED_RE)],
    ...(ledgerKeys.size ? anchorMisses(stripped, sources) : { numericMisses: [], quoteMisses: [] }),
  }
}

export function exactIndependentCount(sources) {
  const groups = new Map()
  let solos = 0
  for (const source of sources || []) {
    if (!String(source?.key || '').trim()) continue
    const key = sourceText(source).trim().normalize('NFKC').replace(/\s+/g, '').toLowerCase()
    if (key.length < EXACT_MIN) {
      solos += 1
      continue
    }
    const bucket = groups.get(key) || []
    bucket.push(source.key)
    groups.set(key, bucket)
  }
  return groups.size + solos
}
