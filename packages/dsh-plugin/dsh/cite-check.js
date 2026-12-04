/*
 * cite-check.js — 插件侧引用核对。规则从 ./cite-rules.json 单一真源加载，
 * 与 scripts/cite_bind.py 共用同一套正则、单位表与归一化契约，消除双端手工镜像漂移。
 * 字符 3-gram 转载聚类仍只在 Python merge。
 */
import { readFileSync } from 'node:fs'

const RULES = JSON.parse(readFileSync(new URL('./cite-rules.json', import.meta.url), 'utf8'))

const MARKER_RE = new RegExp(RULES.marker_re, 'gi')
const UNPARSED_RE = new RegExp(RULES.unparsed_cite_re, 'gi')
const MARKER_RANGE_RE = new RegExp(RULES.marker_range_re, 'gi')
const SENTENCE_SPLIT_RE = new RegExp(RULES.sentence_split_re, 'i')
const NUMBER_RE = new RegExp(RULES.number_re, 'gi')
const MAGNITUDE_WORDS = RULES.magnitude_words
const QUOTE_RE = new RegExp(RULES.quote_re, 'g')
const LABEL_RE = new RegExp(RULES.label_context_re, 'i')
const UNICODE_MINUS_RE = new RegExp(RULES.unicode_minus_re, 'g')
const PERCENT_WORD_RE = new RegExp(RULES.percent_word_re, 'gi')
const THOUSANDS_RE = new RegExp(RULES.thousands_re, 'g')
const RANGE_SPACE_RE = new RegExp(RULES.range_space_re, 'g')
const SIGN_SPACE_RE = new RegExp(RULES.sign_space_re, 'g')
const CURRENCY_SIGN_RE = new RegExp(RULES.currency_sign_re, 'g')
const COMPACT_SUFFIX_START_RE = new RegExp(`^${RULES.compact_suffix_re}`, 'i')
const COMPACT_SUFFIX_RE = new RegExp(RULES.compact_suffix_re, 'i')
const LAYOUT_UNITS = RULES.numeric_units
const LAYOUT_RE = new RegExp(
  `(?<=[$¥￥€£])[ \\t]+(?=[0-9+-])|(?<=[0-9$¥￥€£])[ \\t]+(?=[${LAYOUT_UNITS}])|(?<=[${LAYOUT_UNITS}])[ \\t]+(?=[${LAYOUT_UNITS}])`,
  'g',
)
const MAGNITUDE = new Set(RULES.magnitude_tail)
const EXACT_MIN = RULES.exact_min_chars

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
    .replace(UNICODE_MINUS_RE, '-')
    .replace(PERCENT_WORD_RE, '%')
    .replace(THOUSANDS_RE, '')
    .replace(RANGE_SPACE_RE, '$1')
    .replace(SIGN_SPACE_RE, '$1')
    .replace(LAYOUT_RE, '')
    .replace(CURRENCY_SIGN_RE, '$2$1')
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
  if (COMPACT_SUFFIX_START_RE.test(body.slice(afterAt)) && !COMPACT_SUFFIX_RE.test(probe.slice(-3))) return true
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
  const normalizedSourceCache = new Map()
  const normalizedSourceText = (source) => {
    let cached = normalizedSourceCache.get(source)
    if (cached === undefined) {
      cached = normalizeNumeric(sourceText(source))
      normalizedSourceCache.set(source, cached)
    }
    return cached
  }
  for (const source of sources || []) {
    const key = String(source?.key || '').toUpperCase()
    if (key) byKey.set(key, source)
  }
  const numericMisses = []
  const quoteMisses = []
  for (const sentence of text.split(SENTENCE_SPLIT_RE).map(item => item.trim()).filter(Boolean)) {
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
    const body = resolved.length === 1 ? normalizedSourceText(resolved[0]) : resolved.map(normalizedSourceText).join('\n')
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
